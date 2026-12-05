"""Deterministic 32-bit integer arithmetic coding for bytes.

Both peers must use the same static frequency table. The original byte length is
carried by the packet, so the arithmetic stream needs no end symbol.
"""

from __future__ import annotations

from bisect import bisect_right

MAX = (1 << 32) - 1
HALF = 1 << 31
QUARTER = 1 << 30
THREE_QUARTERS = 3 << 30


class ArithmeticError(ValueError):
    pass


def cumulative(counts: list[int]) -> list[int]:
    if len(counts) != 256 or any(type(n) is not int or n < 1 for n in counts):
        raise ArithmeticError("model must contain 256 positive integer frequencies")
    result = [0]
    for count in counts:
        result.append(result[-1] + count)
    if result[-1] >= QUARTER:
        raise ArithmeticError("model total is too large for 32-bit coding")
    return result


class _BitWriter:
    def __init__(self) -> None:
        self.data = bytearray()
        self.current = 0
        self.used = 0

    def put(self, bit: int) -> None:
        self.current = (self.current << 1) | bit
        self.used += 1
        if self.used == 8:
            self.data.append(self.current)
            self.current = 0
            self.used = 0

    def finish(self) -> bytes:
        if self.used:
            self.data.append(self.current << (8 - self.used))
        return bytes(self.data)


class _BitReader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.position = 0

    def get(self) -> int:
        byte_index, bit_index = divmod(self.position, 8)
        self.position += 1
        if byte_index >= len(self.data):
            return 0  # Standard zero padding after the arithmetic code.
        return (self.data[byte_index] >> (7 - bit_index)) & 1


def encode_bytes(data: bytes, counts: list[int]) -> bytes:
    cum = cumulative(counts)
    low, high, pending = 0, MAX, 0
    bits = _BitWriter()

    def emit(bit: int) -> None:
        nonlocal pending
        bits.put(bit)
        for _ in range(pending):
            bits.put(bit ^ 1)
        pending = 0

    for symbol in data:
        size = high - low + 1
        new_high = low + size * cum[symbol + 1] // cum[-1] - 1
        low += size * cum[symbol] // cum[-1]
        high = new_high
        while True:
            if high < HALF:
                emit(0)
            elif low >= HALF:
                emit(1)
                low -= HALF
                high -= HALF
            elif low >= QUARTER and high < THREE_QUARTERS:
                pending += 1
                low -= QUARTER
                high -= QUARTER
            else:
                break
            low = (low << 1) & MAX
            high = ((high << 1) | 1) & MAX

    pending += 1
    emit(0 if low < QUARTER else 1)
    return bits.finish()


def decode_bytes(encoded: bytes, length: int, counts: list[int]) -> bytes:
    if length < 0:
        raise ArithmeticError("negative decoded length")
    if length == 0:
        return b""
    if not encoded:
        raise ArithmeticError("empty arithmetic stream")
    cum = cumulative(counts)
    reader = _BitReader(encoded)
    value = 0
    for _ in range(32):
        value = (value << 1) | reader.get()
    low, high = 0, MAX
    output = bytearray()
    for _ in range(length):
        size = high - low + 1
        scaled = ((value - low + 1) * cum[-1] - 1) // size
        symbol = bisect_right(cum, scaled) - 1
        if not 0 <= symbol < 256:
            raise ArithmeticError("invalid arithmetic symbol")
        output.append(symbol)
        new_high = low + size * cum[symbol + 1] // cum[-1] - 1
        low += size * cum[symbol] // cum[-1]
        high = new_high
        while True:
            if high < HALF:
                pass
            elif low >= HALF:
                value -= HALF
                low -= HALF
                high -= HALF
            elif low >= QUARTER and high < THREE_QUARTERS:
                value -= QUARTER
                low -= QUARTER
                high -= QUARTER
            else:
                break
            low = (low << 1) & MAX
            high = ((high << 1) | 1) & MAX
            value = ((value << 1) | reader.get()) & MAX
    return bytes(output)
