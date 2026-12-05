"""Small self-checking packet for the localhost experiment.

Layout: 'SD' | version:u8 | model SHA-256 prefix:4 | raw length:u16 |
arithmetic bytes | CRC-32:u32. HTTP framing is excluded from packet size.
"""

from __future__ import annotations

import hashlib
import json
import zlib
from pathlib import Path

from .arith import decode_bytes, encode_bytes

MAGIC = b"SD"
VERSION = 1
HEADER_LEN = 9
CRC_LEN = 4
DEFAULT_MODEL = Path(__file__).resolve().parents[2] / "resources" / "local_ac_model.json"


class PacketError(ValueError):
    pass


def load_model(path: Path = DEFAULT_MODEL) -> tuple[list[int], bytes]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if raw.get("kind") != "static-byte-v1":
        raise PacketError("unsupported arithmetic model")
    counts = raw.get("counts")
    if not isinstance(counts, list) or len(counts) != 256 or any(type(n) is not int or n < 1 for n in counts):
        raise PacketError("invalid model frequencies")
    canonical = json.dumps(counts, separators=(",", ":")).encode("ascii")
    return counts, hashlib.sha256(canonical).digest()[:4]


def encode_text(text: str, counts: list[int], model_id: bytes) -> bytes:
    raw = text.encode("utf-8")
    if len(raw) > 65535:
        raise PacketError("message exceeds 65535 UTF-8 bytes")
    if len(model_id) != 4:
        raise PacketError("model ID must be four bytes")
    header = MAGIC + bytes([VERSION]) + model_id + len(raw).to_bytes(2, "big")
    body = header + encode_bytes(raw, counts)
    return body + (zlib.crc32(body) & 0xFFFFFFFF).to_bytes(4, "big")


def decode_text(packet: bytes, counts: list[int], model_id: bytes) -> str:
    if len(packet) < HEADER_LEN + CRC_LEN:
        raise PacketError("packet too short")
    if packet[:2] != MAGIC or packet[2] != VERSION:
        raise PacketError("wrong packet magic or version")
    if packet[3:7] != model_id:
        raise PacketError("arithmetic model mismatch")
    expected_crc = int.from_bytes(packet[-4:], "big")
    if zlib.crc32(packet[:-4]) & 0xFFFFFFFF != expected_crc:
        raise PacketError("CRC mismatch: packet corrupted")
    length = int.from_bytes(packet[7:9], "big")
    try:
        return decode_bytes(packet[HEADER_LEN:-CRC_LEN], length, counts).decode("utf-8")
    except (UnicodeDecodeError, ValueError) as exc:
        raise PacketError("cannot decode packet") from exc
