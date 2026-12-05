"""Crockford Base32 notation for whole byte strings."""

from .bits import BitReader, BitWriter

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_VALUES = {character: index for index, character in enumerate(_ALPHABET)}
_VALUES.update(O=0, I=1, L=1)
_BITS_PER_SYMBOL = 5
_BITS_PER_BYTE = 8
_GROUP_SIZE = 4


def encode(data: bytes) -> str:
    """Encode bytes as groups of up to four Crockford symbols."""
    data_bits = len(data) * _BITS_PER_BYTE
    symbol_count = _symbol_count(data_bits)
    padding_bits = symbol_count * _BITS_PER_SYMBOL - data_bits
    reader = _padded_byte_reader(data, padding_bits)
    symbols = "".join(_ALPHABET[reader.read(_BITS_PER_SYMBOL)] for _ in range(symbol_count))
    groups = (symbols[start:start + _GROUP_SIZE] for start in range(0, symbol_count, _GROUP_SIZE))
    return "-".join(groups)


def decode(text: str) -> bytes:
    """Recover bytes, accepting lowercase, aliases and hyphen separators."""
    if not text.isascii():
        raise ValueError("invalid Crockford Base32 symbol")
    symbols = text.replace("-", "").upper()
    encoded_bits = len(symbols) * _BITS_PER_SYMBOL
    byte_count, padding_bits = divmod(encoded_bits, _BITS_PER_BYTE)
    if _symbol_count(byte_count * _BITS_PER_BYTE) != len(symbols):
        raise ValueError("invalid Crockford Base32 length")

    reader = _symbol_reader(symbols)
    if reader.read(padding_bits):
        raise ValueError("invalid Crockford Base32 padding")
    return bytes(reader.read(_BITS_PER_BYTE) for _ in range(byte_count))


def _symbol_count(bit_count: int) -> int:
    return (bit_count + _BITS_PER_SYMBOL - 1) // _BITS_PER_SYMBOL


def _padded_byte_reader(data: bytes, padding_bits: int) -> BitReader:
    """Insert zero bits before the payload to align its first symbol."""
    writer = BitWriter()
    writer.write(0, padding_bits)
    for byte in data:
        writer.write(byte, _BITS_PER_BYTE)
    return BitReader(writer.to_bytes())


def _symbol_reader(symbols: str) -> BitReader:
    writer = BitWriter()
    for symbol in symbols:
        value = _VALUES.get(symbol)
        if value is None:
            raise ValueError("invalid Crockford Base32 symbol")
        writer.write(value, _BITS_PER_SYMBOL)
    return BitReader(writer.to_bytes())
