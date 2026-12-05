"""Load and validate the shared word and byte frequency tables."""

import hashlib
import json
from functools import lru_cache
from itertools import accumulate
from pathlib import Path
from typing import Any

from .coder import QUARTER, CumulativeFrequencies

BYTE_END = 256
BYTE_CONTEXT_LENGTH = 2
BIGRAM_WEIGHT = 8
ESCAPE_FREQUENCY = 1
_MODEL_KEYS = {"version", "word_unigram", "word_bigram", "byte_contexts"}
_BYTE_SYMBOLS = {str(symbol) for symbol in range(BYTE_END + 1)}


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate model key: {key!r}")
        result[key] = value
    return result


def _positive_counts(value: Any) -> dict[str, int]:
    if not isinstance(value, dict) or any(
        type(count) is not int or count < 1 for count in value.values()
    ):
        raise ValueError("model counts must be positive integers")
    return value


def _word_counts(value: Any) -> dict[str, int]:
    counts = _positive_counts(value)
    if any(word.split() != [word] for word in counts):
        raise ValueError("invalid vocabulary word")
    if sum(counts.values()) + ESCAPE_FREQUENCY >= QUARTER:
        raise ValueError("word distribution too large")
    return counts


def _bigram_counts(value: Any, words: dict[str, int]) -> dict[str, dict[str, int]]:
    if not isinstance(value, dict):
        raise ValueError("invalid word_bigram table")
    unigram_total = sum(words.values()) + ESCAPE_FREQUENCY
    for previous_word, counts in value.items():
        counts = _positive_counts(counts)
        if (previous_word and previous_word not in words) or counts.keys() - words.keys():
            raise ValueError("unknown word in bigram table")
        if unigram_total + BIGRAM_WEIGHT * sum(counts.values()) >= QUARTER:
            raise ValueError("bigram distribution too large")
    return value


def _byte_tables(value: Any) -> dict[bytes, CumulativeFrequencies]:
    if not isinstance(value, dict) or "" not in value:
        raise ValueError("the global byte distribution is required")
    tables = {}
    for hexadecimal_context, counts in value.items():
        context = bytes.fromhex(hexadecimal_context)
        if len(context) > BYTE_CONTEXT_LENGTH or context.hex() != hexadecimal_context:
            raise ValueError("invalid byte context")
        counts = _positive_counts(counts)
        if counts.keys() - _BYTE_SYMBOLS:
            raise ValueError("invalid byte symbol")
        frequencies = [counts.get(str(symbol), 1) for symbol in range(BYTE_END + 1)]
        if sum(frequencies) >= QUARTER:
            raise ValueError("byte distribution too large")
        tables[context] = tuple(accumulate(frequencies, initial=0))
    return tables


class FrequencyModel:
    def __init__(self, value: Any) -> None:
        if (
            not isinstance(value, dict)
            or value.keys() != _MODEL_KEYS
            or type(value["version"]) is not int
            or value["version"] != 1
        ):
            raise ValueError("expected arithmetic model v1")
        word_counts = _word_counts(value["word_unigram"])
        self.words = tuple(sorted(word_counts, key=lambda word: word.encode("utf-8")))
        self.word_ids = {word: index for index, word in enumerate(self.words)}
        self.escape = len(self.words)
        self._unigram_counts = tuple(word_counts[word] for word in self.words)
        self._bigrams = _bigram_counts(value["word_bigram"], word_counts)
        self._byte_tables = _byte_tables(value["byte_contexts"])

    def word_table(self, previous_word: str) -> CumulativeFrequencies:
        context = previous_word if previous_word in self._bigrams else None
        return self._word_table(context)

    @lru_cache(maxsize=128)
    def _word_table(self, context: str | None) -> CumulativeFrequencies:
        bigram_counts = {} if context is None else self._bigrams[context]
        frequencies = [
            count + BIGRAM_WEIGHT * bigram_counts.get(word, 0)
            for word, count in zip(self.words, self._unigram_counts)
        ]
        return tuple(accumulate([*frequencies, ESCAPE_FREQUENCY], initial=0))

    def byte_table(self, context: bytes) -> CumulativeFrequencies:
        # Drop the oldest byte until a trained context is available.
        while context not in self._byte_tables:
            context = context[1:]
        return self._byte_tables[context]


_configured_model: FrequencyModel | None = None


def configure_model(path: str | Path, expected_sha: str) -> None:
    """Load a verified model. A failed load leaves the current model intact."""
    data = Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest() != expected_sha.lower():
        raise ValueError("arithmetic model SHA-256 mismatch")
    model = FrequencyModel(json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object))
    global _configured_model
    _configured_model = model


def get_model() -> FrequencyModel:
    if _configured_model is None:
        raise RuntimeError("configure the arithmetic model first")
    return _configured_model
