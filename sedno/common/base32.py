"""Crockford Base32 notation for whole byte strings."""

from .bits import BitReader, BitWriter

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_VALUES = {character: index for index, character in enumerate(_ALPHABET)}
_VALUES.update(O=0, I=1, L=1)


def encode(data: bytes) -> str:
    writer = BitWriter()
    writer.write(0, (-8 * len(data)) % 5)
    for byte in data:
        writer.write(byte, 8)
    reader = BitReader(writer.to_bytes())
    symbols = [_ALPHABET[reader.read(5)] for _ in range(writer.bit_length // 5)]
    return "-".join("".join(symbols[index:index + 4]) for index in range(0, len(symbols), 4))


def decode(text: str) -> bytes:
    if not text.isascii():
        raise ValueError("invalid Crockford Base32 symbol")
    symbols = text.replace("-", "").upper()
    size = 5 * len(symbols) // 8
    if (8 * size + 4) // 5 != len(symbols):
        raise ValueError("invalid Crockford Base32 length")
    writer = BitWriter()
    padding = 5 * len(symbols) - 8 * size
    for symbol in symbols:
        if symbol not in _VALUES:
            raise ValueError("invalid Crockford Base32 symbol")
        writer.write(_VALUES[symbol], 5)
    reader = BitReader(writer.to_bytes())
    if reader.read(padding):
        raise ValueError("invalid Crockford Base32 padding")
    return bytes(reader.read(8) for _ in range(size))
