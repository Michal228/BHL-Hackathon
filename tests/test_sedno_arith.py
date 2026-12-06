import hashlib
import json
import random
from pathlib import Path

import pytest

from examples.arithmetic.train_model import train_model
from sedno.common import arith


_DEMO_DIR = Path(__file__).resolve().parents[1] / "examples" / "arithmetic"


def test_demo_model_matches_its_training_corpus():
    corpus = (_DEMO_DIR / "polish_corpus.txt").read_text(encoding="utf-8").splitlines()
    expected = json.loads((_DEMO_DIR / "ac_model.json").read_bytes())
    assert train_model(corpus) == expected


def test_demo_model_compresses_held_out_polish_texts(ac_model):
    samples = (
        "Ala ma kota",
        "Tamka 12 ",
        "Pożar w piwnicy przy Tamka 12. Jedna osoba uwięziona.",
        "Dym w garażu przy Tamka 12. Karetka w drodze.",
        "Potrzebna pomoc. Kobieta na wózku nie może wyjść.",
        "Na ulicy Krótkiej woda zalewa parter budynku.",
        "Pasażer autobusu jest przytomny, ale nie może wyjść.",
        "Warszawa, ul. Żurawia 55/7. Brak prądu od godziny.",
    )
    corpus = (_DEMO_DIR / "polish_corpus.txt").read_text(encoding="utf-8").splitlines()
    assert set(samples).isdisjoint(corpus)
    fixture_size = sum(len(arith.encode_text(text)) for text in samples)
    path = _DEMO_DIR / "ac_model.json"
    arith.configure_model(path, hashlib.sha256(path.read_bytes()).hexdigest())
    demo_size = 0
    for text in samples:
        payload = arith.encode_text(text)
        assert arith.decode_text(payload, len(text.split())) == text
        assert len(payload) < len(text.encode("utf-8"))
        demo_size += len(payload)
    assert demo_size < fixture_size


def test_round_trip_10000_texts(ac_model):
    rng = random.Random(1837)
    vocabulary = ("Tamka", "12", "uwięzieni", "ranny", "w", "wodzie", "Żółć!", "🚒", "Ω", "abc")
    for index in range(10_000):
        words = rng.choices(vocabulary, k=rng.randrange(12))
        separator = rng.choice(("  ", "\n", "\t", "\u00a0")) if index % 20 == 0 else " "
        text = separator.join(words)
        if index % 100 == 0:
            text = "\t" + text + "\r\n"
        data = arith.encode_text(text)
        assert arith.decode_text(data, len(words)) == text
        assert 0 <= len(data) * 8 - arith.cost_bits(text) < 8


def test_context_changes_cost_and_encoding_is_stable(ac_model):
    favored = "w wodzie " * 12 + "ranny"
    disfavored = "w ranny " * 12 + "wodzie"
    assert arith.cost_bits(favored) < arith.cost_bits(disfavored)
    assert arith.encode_text("") == b"\x20"
    assert arith.decode_text(b"\x20", 0) == ""


@pytest.mark.parametrize(
    "text, payload, bit_count",
    [
        ("Tamka 12 w wodzie", "1c", 7),
        ("ul. X🚒", "7ef895e262892ab5f5a6b940", 91),
        ("Tamka\t12\r\n", "a961807176ed85c9723c80", 83),
    ],
)
def test_wire_payload_compatibility(ac_model, text, payload, bit_count):
    data = bytes.fromhex(payload)
    assert arith.encode_text(text) == data
    assert arith.cost_bits(text) == bit_count
    assert arith.decode_text(data, len(text.split())) == text


def test_bad_sha_and_model_leave_current_model_intact(ac_model, tmp_path):
    with pytest.raises(ValueError, match="SHA-256"):
        arith.configure_model(ac_model, "0" * 64)
    bad = tmp_path / "bad.json"
    bad.write_bytes(ac_model.read_bytes().replace(b'"version": 1', b'"version": 1, "version": 1'))
    with pytest.raises(ValueError, match="duplicate"):
        arith.configure_model(bad, hashlib.sha256(bad.read_bytes()).hexdigest())
    assert arith.decode_text(arith.encode_text("Tamka 12"), 2) == "Tamka 12"


def test_noncanonical_payload_and_invalid_count(ac_model):
    with pytest.raises(ValueError):
        arith.decode_text(b"", 0)
    with pytest.raises(ValueError, match="noncanonical"):
        arith.decode_text(arith.encode_text("") + b"\0", 0)
    with pytest.raises(ValueError, match="word count"):
        arith.decode_text(b"\0", -1)
