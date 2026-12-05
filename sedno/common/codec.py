"""Wire format for ZGL, ODP and ACK."""

from .arith import MAX_TEXT_BYTES, decode_text, encode_text
from .bits import BitReader, BitWriter
from .crc import CrcError, append_crc, verify_crc
from .models import Ack, Sluzba, Typ, Wiadomosc

__all__ = ["CrcError", "decode", "encode"]

_ORIGINAL = 63
_EXTENDED = 255


def _write_count(writer: BitWriter, count: int) -> None:
    writer.write(min(count, _EXTENDED), 8)
    if count < _EXTENDED:
        return
    while count >= 128:
        writer.write(128 | (count & 127), 8)
        count >>= 7
    writer.write(count, 8)


def _read_count(reader: BitReader) -> int:
    count = reader.read(8)
    if count != _EXTENDED:
        return count
    count = 0
    for shift in range(0, MAX_TEXT_BYTES.bit_length(), 7):
        byte = reader.read(8)
        count |= (byte & 127) << shift
        if byte < 128:
            if byte == 0 or not _EXTENDED <= count <= MAX_TEXT_BYTES:
                raise ValueError("invalid extended word count")
            return count
    raise ValueError("extended word count exceeds its size limit")


def encode(m: Wiadomosc | Ack) -> bytes:
    writer = BitWriter()
    if isinstance(m, Ack):
        typ = Typ.ACK
    elif isinstance(m, Wiadomosc) and m.typ in (Typ.ZGL, Typ.ODP):
        typ = m.typ
    else:
        raise ValueError("invalid message type")
    writer.write(typ, 2)
    writer.write(m.wezel, 8)
    writer.write(m.nr, 8)
    if isinstance(m, Ack):
        return append_crc(writer.to_bytes())
    if typ == Typ.ODP:
        writer.write(Sluzba(m.sluzba), 2)
    elif m.sluzba is not None:
        raise ValueError("only ODP contains a service")
    count = len(m.tekst.split())
    if m.oryginal:
        writer.write(_ORIGINAL, 6)
        _write_count(writer, count)
    elif count >= _ORIGINAL:
        raise ValueError("shortened text must have at most 62 words")
    else:
        writer.write(count, 6)
    for byte in encode_text(m.tekst):
        writer.write(byte, 8)
    return append_crc(writer.to_bytes())


def decode(b: bytes) -> Wiadomosc | Ack:
    reader = BitReader(verify_crc(b))
    typ = Typ(reader.read(2))
    wezel = reader.read(8)
    nr = reader.read(8)
    if typ == Typ.ACK:
        if reader.remaining != 6 or reader.read(6):
            raise ValueError("invalid ACK size or padding")
        return Ack(wezel, nr)
    sluzba = Sluzba(reader.read(2)) if typ == Typ.ODP else None
    count = reader.read(6)
    original = count == _ORIGINAL
    if original:
        count = _read_count(reader)
    padding = 6 if typ == Typ.ODP else 0
    if reader.remaining < padding + 8:
        raise ValueError("missing arithmetic payload")
    data = bytes(reader.read(8) for _ in range((reader.remaining - padding) // 8))
    if reader.read(padding):
        raise ValueError("invalid ODP padding")
    return Wiadomosc(typ, wezel, nr, decode_text(data, count), sluzba, original)
