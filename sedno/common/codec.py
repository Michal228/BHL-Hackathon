"""Wire format for ZGL, ODP and ACK."""

from .arith import MAX_TEXT_BYTES, decode_text, encode_text
from .bits import BitReader, BitWriter
from .crc import CrcError, append_crc, verify_crc
from .models import Ack, Sluzba, Typ, Wiadomosc

__all__ = ["CrcError", "decode", "encode"]

_ORIGINAL_MARKER = 63
_EXTENDED_COUNT_MARKER = 255
_ACK_PADDING_BITS = 6
_ODP_PADDING_BITS = 6


def encode(m: Wiadomosc | Ack) -> bytes:
    """Encode a message or acknowledgement and append its CRC."""
    writer = BitWriter()
    if isinstance(m, Ack):
        _write_header(writer, Typ.ACK, m.wezel, m.nr)
    elif isinstance(m, Wiadomosc) and m.typ in (Typ.ZGL, Typ.ODP):
        _write_header(writer, m.typ, m.wezel, m.nr)
        _write_message_body(writer, m)
    else:
        raise ValueError("invalid message type")
    return append_crc(writer.to_bytes())


def decode(b: bytes) -> Wiadomosc | Ack:
    """Verify a packet's CRC before interpreting its header and body."""
    reader = BitReader(verify_crc(b))
    typ, wezel, nr = _read_header(reader)
    if typ == Typ.ACK:
        if reader.remaining != _ACK_PADDING_BITS or reader.read(_ACK_PADDING_BITS):
            raise ValueError("invalid ACK size or padding")
        return Ack(wezel, nr)
    return _read_message_body(reader, typ, wezel, nr)


def _write_header(writer: BitWriter, typ: Typ, wezel: int, nr: int) -> None:
    writer.write(typ, 2)
    writer.write(wezel, 8)
    writer.write(nr, 8)


def _read_header(reader: BitReader) -> tuple[Typ, int, int]:
    typ = Typ(reader.read(2))
    wezel = reader.read(8)
    nr = reader.read(8)
    return typ, wezel, nr


def _write_message_body(writer: BitWriter, message: Wiadomosc) -> None:
    if message.typ == Typ.ODP:
        writer.write(Sluzba(message.sluzba), 2)
    elif message.sluzba is not None:
        raise ValueError("only ODP contains a service")
    _write_word_count(writer, len(message.tekst.split()), message.oryginal)
    for byte in encode_text(message.tekst):
        writer.write(byte, 8)


def _read_message_body(reader: BitReader, typ: Typ, wezel: int, nr: int) -> Wiadomosc:
    sluzba = Sluzba(reader.read(2)) if typ == Typ.ODP else None
    word_count, original = _read_word_count(reader)
    padding_bits = _ODP_PADDING_BITS if typ == Typ.ODP else 0
    text = _read_text(reader, word_count, padding_bits)
    return Wiadomosc(typ, wezel, nr, text, sluzba, original)


def _read_text(reader: BitReader, word_count: int, padding_bits: int) -> str:
    payload_bits = reader.remaining - padding_bits
    if payload_bits < 8:
        raise ValueError("missing arithmetic payload")
    payload = bytes(reader.read(8) for _ in range(payload_bits // 8))
    if reader.read(padding_bits):
        raise ValueError("invalid ODP padding")
    return decode_text(payload, word_count)


def _write_word_count(writer: BitWriter, count: int, original: bool) -> None:
    if original:
        writer.write(_ORIGINAL_MARKER, 6)
        _write_original_word_count(writer, count)
    elif count >= _ORIGINAL_MARKER:
        raise ValueError("shortened text must have at most 62 words")
    else:
        writer.write(count, 6)


def _read_word_count(reader: BitReader) -> tuple[int, bool]:
    count = reader.read(6)
    if count == _ORIGINAL_MARKER:
        return _read_original_word_count(reader), True
    return count, False


def _write_original_word_count(writer: BitWriter, count: int) -> None:
    writer.write(min(count, _EXTENDED_COUNT_MARKER), 8)
    if count < _EXTENDED_COUNT_MARKER:
        return
    # The marker is followed by the full count in ULEB128.
    while count >= 128:
        writer.write(128 | (count & 127), 8)
        count >>= 7
    writer.write(count, 8)


def _read_original_word_count(reader: BitReader) -> int:
    count = reader.read(8)
    if count != _EXTENDED_COUNT_MARKER:
        return count
    count = 0
    for shift in range(0, MAX_TEXT_BYTES.bit_length(), 7):
        byte = reader.read(8)
        count |= (byte & 127) << shift
        if byte < 128:
            if byte == 0 or not _EXTENDED_COUNT_MARKER <= count <= MAX_TEXT_BYTES:
                raise ValueError("invalid extended word count")
            return count
    raise ValueError("extended word count exceeds its size limit")
