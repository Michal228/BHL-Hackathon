"""Train the SEDNO v1 frequency model from a UTF-8 corpus, one message per line."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path

from sedno.common.arith.model import BYTE_CONTEXT_LENGTH, BYTE_END, FrequencyModel

_MIN_WORD_COUNT = 2
_MIN_CONTEXT_COUNT = 5
_BYTE_COUNT_WEIGHT = 16


def train_model(messages: Iterable[str]) -> dict:
    """Count word transitions and UTF-8 contexts used by the SEDNO codec."""
    messages = tuple(messages)
    if not any(message.split() for message in messages):
        raise ValueError("the corpus must contain at least one word")
    vocabulary, bigrams = _word_tables(messages)
    byte_rows = defaultdict(Counter)
    for message in messages:
        _count_bytes(message.encode("utf-8"), byte_rows)
        for word in message.split():
            _count_bytes(word.encode("utf-8"), byte_rows)
    return {
        "version": 1,
        "word_unigram": vocabulary,
        "word_bigram": bigrams,
        "byte_contexts": _byte_tables(byte_rows),
    }


def _word_tables(messages: tuple[str, ...]) -> tuple[dict, dict]:
    tokenized = [message.split() for message in messages]
    counts = Counter(word for words in tokenized for word in words)
    vocabulary = {word: count for word, count in counts.items() if count >= _MIN_WORD_COUNT}
    bigrams = defaultdict(Counter)
    for words in tokenized:
        previous = ""
        for word in words:
            if word in vocabulary and (not previous or previous in vocabulary):
                bigrams[previous][word] += 1
            previous = word
    return vocabulary, dict(bigrams)


def _count_bytes(data: bytes, rows: dict[bytes, Counter]) -> None:
    for position in range(len(data) + 1):
        symbol = data[position] if position < len(data) else BYTE_END
        rows[b""][symbol] += 1
        for width in range(1, min(position, BYTE_CONTEXT_LENGTH) + 1):
            context = data[position - width:position]
            rows[context][symbol] += 1


def _byte_tables(rows: dict[bytes, Counter]) -> dict:
    return {
        context.hex(): {str(symbol): count * _BYTE_COUNT_WEIGHT for symbol, count in row.items()}
        for context, row in rows.items()
        if not context or row.total() >= _MIN_CONTEXT_COUNT
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    model = train_model(args.corpus.read_text(encoding="utf-8").splitlines())
    FrequencyModel(model)
    data = (json.dumps(model, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
    encoded = data.encode("utf-8")
    args.output.write_bytes(encoded)
    print(hashlib.sha256(encoded).hexdigest())


if __name__ == "__main__":
    main()
