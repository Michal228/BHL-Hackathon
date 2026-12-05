"""Map text to arithmetic symbols and verify the resulting wire payload."""

from ..bits import BitReader, BitWriter
from .byte_sequences import read_bytes, write_bytes
from .coder import Decoder, Encoder
from .model import FrequencyModel, get_model

MAX_TEXT_BYTES = 1 << 20
WORD_MODE = 0
BYTE_MODE = 1


def encode_text(text: str) -> bytes:
    """Encode text into a byte-aligned arithmetic payload."""
    return _encode(text, get_model()).to_bytes()


def cost_bits(text: str) -> int:
    """Count payload bits, including the mode and termination before padding."""
    return _encode(text, get_model()).bit_length


def decode_text(data: bytes, n_slow: int) -> str:
    """Decode a payload using the word count carried in the packet header."""
    if type(n_slow) is not int or not 0 <= n_slow <= MAX_TEXT_BYTES:
        raise ValueError("invalid word count")
    model = get_model()
    source = BitReader(data)
    mode = source.read(1)
    decoder = Decoder(source)
    if mode == BYTE_MODE:
        text = read_bytes(decoder, model, MAX_TEXT_BYTES).decode("utf-8")
    else:
        text = _read_words(decoder, model, n_slow)
    # Decoding extends the stream with zeros, so check the exact canonical bytes.
    if len(text.split()) != n_slow or _encode(text, model).to_bytes() != data:
        raise ValueError("noncanonical arithmetic payload or wrong word count")
    return text


def _encode(text: str, model: FrequencyModel) -> BitWriter:
    data = text.encode("utf-8")
    if len(data) > MAX_TEXT_BYTES:
        raise ValueError("text exceeds its size limit")
    words = text.split()
    mode = WORD_MODE if " ".join(words) == text else BYTE_MODE
    output = BitWriter()
    output.write(mode, 1)
    encoder = Encoder(output)
    if mode == WORD_MODE:
        _write_words(encoder, model, words)
    else:
        write_bytes(encoder, model, data)
    encoder.finish()
    return output


def _write_words(encoder: Encoder, model: FrequencyModel, words: list[str]) -> None:
    previous_word = ""
    for word in words:
        symbol = model.word_ids.get(word, model.escape)
        encoder.write(model.word_table(previous_word), symbol)
        if symbol == model.escape:
            write_bytes(encoder, model, word.encode("utf-8"))
        previous_word = word


def _read_words(decoder: Decoder, model: FrequencyModel, count: int) -> str:
    words: list[str] = []
    previous_word = ""
    # Words in this mode are separated by exactly one ASCII space.
    byte_budget = MAX_TEXT_BYTES - max(0, count - 1)
    for _ in range(count):
        symbol = decoder.read(model.word_table(previous_word))
        if symbol == model.escape:
            raw_word = read_bytes(decoder, model, byte_budget)
            word = raw_word.decode("utf-8")
            if word.split() != [word]:
                raise ValueError("invalid escaped word")
        else:
            word = model.words[symbol]
            raw_word = word.encode("utf-8")
        byte_budget -= len(raw_word)
        if byte_budget < 0:
            raise ValueError("decoded text exceeds its size limit")
        words.append(word)
        previous_word = word
    return " ".join(words)
