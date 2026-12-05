import json
import random
from pathlib import Path

import pytest

from sedno.local.arith import decode_bytes, encode_bytes
from sedno.local.packet import PacketError, decode_text, encode_text, load_model


def test_arithmetic_roundtrip_random_bytes():
    counts, _ = load_model()
    rng = random.Random(2026)
    for size in (0, 1, 2, 3, 10, 50, 100, 500, 1000):
        raw = bytes(rng.randrange(256) for _ in range(size))
        assert decode_bytes(encode_bytes(raw, counts), size, counts) == raw


def test_all_50_phone_messages_roundtrip_exactly():
    counts, model_id = load_model()
    path = Path(__file__).resolve().parents[1] / "data" / "pl_wezwania_telefon.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 50
    for row in rows:
        assert decode_text(encode_text(row["tekst"], counts, model_id), counts, model_id) == row["tekst"]


def test_corrupt_bit_and_wrong_model_are_rejected():
    counts, model_id = load_model()
    packet = bytearray(encode_text("Pomocy, 2 osoby pod gruzami.", counts, model_id))
    packet[10] ^= 0x04
    with pytest.raises(PacketError, match="CRC mismatch"):
        decode_text(bytes(packet), counts, model_id)
    good = encode_text("Pomocy", counts, model_id)
    with pytest.raises(PacketError, match="model mismatch"):
        decode_text(good, counts, b"xxxx")
