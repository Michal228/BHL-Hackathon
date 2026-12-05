"""Lossless text coding with a shared, immutable SEDNO v1 model."""

import hashlib
import json
from bisect import bisect_right
from functools import lru_cache
from itertools import accumulate
from pathlib import Path

from .bits import BitReader, BitWriter

_TOP = (1 << 32) - 1
_HALF = 1 << 31
_QUARTER = 1 << 30
_THREE_QUARTERS = _HALF + _QUARTER
_END = 256
MAX_TEXT_BYTES = 1 << 20


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate model key: {key!r}")
        result[key] = value
    return result


def _counts(value):
    if not isinstance(value, dict) or any(
        type(count) is not int or count < 1 for count in value.values()
    ):
        raise ValueError("model counts must be positive integers")
    return value


class _Model:
    def __init__(self, value):
        if (
            not isinstance(value, dict)
            or set(value) != {"version", "word_unigram", "word_bigram", "byte_contexts"}
            or type(value["version"]) is not int
            or value["version"] != 1
        ):
            raise ValueError("expected arithmetic model v1")
        base = _counts(value["word_unigram"])
        if any(word.split() != [word] or not word for word in base):
            raise ValueError("invalid vocabulary word")
        self.words = tuple(sorted(base, key=lambda word: word.encode("utf-8")))
        self.word_ids = {word: index for index, word in enumerate(self.words)}
        self.escape = len(self.words)
        self._base = tuple(base[word] for word in self.words)
        base_total = sum(self._base) + 1
        if base_total >= _QUARTER:
            raise ValueError("word distribution too large")

        self._bigrams = value["word_bigram"]
        if not isinstance(self._bigrams, dict):
            raise ValueError("invalid word_bigram table")
        for context, row in self._bigrams.items():
            row = _counts(row)
            if (context and context not in base) or row.keys() - base.keys():
                raise ValueError("unknown word in bigram table")
            if base_total + 8 * sum(row.values()) >= _QUARTER:
                raise ValueError("bigram distribution too large")

        rows = value["byte_contexts"]
        if not isinstance(rows, dict) or "" not in rows:
            raise ValueError("the global byte distribution is required")
        self.byte_tables = {}
        byte_symbols = {str(symbol) for symbol in range(_END + 1)}
        for context, row in rows.items():
            raw_context = bytes.fromhex(context)
            if len(raw_context) > 2 or raw_context.hex() != context:
                raise ValueError("invalid byte context")
            row = _counts(row)
            if row.keys() - byte_symbols:
                raise ValueError("invalid byte symbol")
            frequencies = [row.get(str(symbol), 1) for symbol in range(_END + 1)]
            if sum(frequencies) >= _QUARTER:
                raise ValueError("byte distribution too large")
            self.byte_tables[raw_context] = tuple(accumulate(frequencies, initial=0))

    @lru_cache(maxsize=128)
    def _word_table(self, context):
        row = self._bigrams.get(context, {})
        frequencies = [
            count + 8 * row.get(word, 0) for word, count in zip(self.words, self._base)
        ]
        return tuple(accumulate([*frequencies, 1], initial=0))

    def word_table(self, previous):
        return self._word_table(previous if previous in self._bigrams else None)

    def byte_table(self, context):
        while context not in self.byte_tables:
            context = context[1:]
        return self.byte_tables[context]


_model: _Model | None = None


def configure_model(path: str | Path, expected_sha: str) -> None:
    """Load a verified model. A failed load leaves the current model intact."""
    data = Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest() != expected_sha.lower():
        raise ValueError("arithmetic model SHA-256 mismatch")
    model = _Model(json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object))
    global _model
    _model = model


def _configured_model() -> _Model:
    if _model is None:
        raise RuntimeError("configure the arithmetic model first")
    return _model


class _Interval:
    def __init__(self):
        self.low = 0
        self.high = _TOP

    def narrow(self, table, symbol):
        size = self.high - self.low + 1
        self.high = self.low + size * table[symbol + 1] // table[-1] - 1
        self.low += size * table[symbol] // table[-1]

    def shifts(self):
        while True:
            if self.high < _HALF:
                offset = 0
            elif self.low >= _HALF:
                offset = _HALF
            elif self.low >= _QUARTER and self.high < _THREE_QUARTERS:
                offset = _QUARTER
            else:
                return
            self.low = 2 * (self.low - offset)
            self.high = 2 * (self.high - offset) + 1
            yield offset


class _Encoder(_Interval):
    def __init__(self, output):
        super().__init__()
        self.output = output
        self.pending = 0

    def _emit(self, bit):
        self.output.write(bit, 1)
        while self.pending:
            self.output.write(1 - bit, 1)
            self.pending -= 1

    def write(self, table, symbol):
        self.narrow(table, symbol)
        for offset in self.shifts():
            if offset == _QUARTER:
                self.pending += 1
            else:
                self._emit(int(offset == _HALF))

    def finish(self):
        self.pending += 1
        self._emit(int(self.low >= _QUARTER))


class _Decoder(_Interval):
    def __init__(self, source):
        super().__init__()
        self.source = source
        self.virtual_bits = 32
        self.code = 0
        for _ in range(32):
            self.code = 2 * self.code + self._bit()

    def _bit(self):
        if self.source.remaining:
            return self.source.read(1)
        if not self.virtual_bits:
            raise ValueError("truncated arithmetic payload")
        self.virtual_bits -= 1
        return 0

    def read(self, table):
        size = self.high - self.low + 1
        target = ((self.code - self.low + 1) * table[-1] - 1) // size
        symbol = bisect_right(table, target) - 1
        self.narrow(table, symbol)
        for offset in self.shifts():
            self.code = 2 * (self.code - offset) + self._bit()
        return symbol


def _write_bytes(coder, model, data):
    context = b""
    for byte in data:
        coder.write(model.byte_table(context), byte)
        context = (context + bytes([byte]))[-2:]
    coder.write(model.byte_table(context), _END)


def _read_bytes(coder, model, budget):
    data = bytearray()
    context = b""
    while True:
        symbol = coder.read(model.byte_table(context))
        if symbol == _END:
            return bytes(data)
        if len(data) >= budget:
            raise ValueError("decoded text exceeds its size limit")
        data.append(symbol)
        context = (context + bytes([symbol]))[-2:]


def _encode(text: str, model: _Model) -> BitWriter:
    data = text.encode("utf-8")
    if len(data) > MAX_TEXT_BYTES:
        raise ValueError("text exceeds its size limit")
    words = text.split()
    use_bytes = " ".join(words) != text
    output = BitWriter()
    output.write(int(use_bytes), 1)
    coder = _Encoder(output)
    if use_bytes:
        _write_bytes(coder, model, data)
    else:
        previous = ""
        for word in words:
            symbol = model.word_ids.get(word, model.escape)
            coder.write(model.word_table(previous), symbol)
            if symbol == model.escape:
                _write_bytes(coder, model, word.encode("utf-8"))
            previous = word
    coder.finish()
    return output


def encode_text(text: str) -> bytes:
    return _encode(text, _configured_model()).to_bytes()


def cost_bits(text: str) -> int:
    return _encode(text, _configured_model()).bit_length


def decode_text(data: bytes, n_slow: int) -> str:
    if type(n_slow) is not int or not 0 <= n_slow <= MAX_TEXT_BYTES:
        raise ValueError("invalid word count")
    model = _configured_model()
    source = BitReader(data)
    use_bytes = source.read(1)
    coder = _Decoder(source)
    if use_bytes:
        text = _read_bytes(coder, model, MAX_TEXT_BYTES).decode("utf-8")
    else:
        words = []
        previous = ""
        remaining = MAX_TEXT_BYTES - max(0, n_slow - 1)
        for _ in range(n_slow):
            symbol = coder.read(model.word_table(previous))
            if symbol == model.escape:
                raw_word = _read_bytes(coder, model, remaining)
                word = raw_word.decode("utf-8")
                if not word or word.split() != [word]:
                    raise ValueError("invalid escaped word")
            else:
                word = model.words[symbol]
                raw_word = word.encode("utf-8")
            remaining -= len(raw_word)
            if remaining < 0:
                raise ValueError("decoded text exceeds its size limit")
            words.append(word)
            previous = word
        text = " ".join(words)
    if len(text.split()) != n_slow or _encode(text, model).to_bytes() != data:
        raise ValueError("noncanonical arithmetic payload or wrong word count")
    return text
