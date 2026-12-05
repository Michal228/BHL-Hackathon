"""MSB-first bit streams with explicit byte padding."""


class BitWriter:
    def __init__(self) -> None:
        self._data = bytearray()
        self._pending = 0
        self._width = 0

    @property
    def bit_length(self) -> int:
        return 8 * len(self._data) + self._width

    def write(self, value: int, width: int) -> None:
        if width < 0 or value < 0 or value.bit_length() > width:
            raise ValueError("value does not fit the requested bit width")
        self._pending = (self._pending << width) | value
        self._width += width
        while self._width >= 8:
            self._width -= 8
            self._data.append(self._pending >> self._width)
            self._pending &= (1 << self._width) - 1

    def to_bytes(self) -> bytes:
        if self._width:
            return bytes(self._data) + bytes([self._pending << (8 - self._width)])
        return bytes(self._data)


class BitReader:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self._position = 0

    @property
    def remaining(self) -> int:
        return 8 * len(self._data) - self._position

    def read(self, width: int) -> int:
        if width < 0:
            raise ValueError("negative bit width")
        if width > self.remaining:
            raise ValueError("truncated bit stream")
        value = 0
        while width:
            index, offset = divmod(self._position, 8)
            take = min(width, 8 - offset)
            chunk = self._data[index] >> (8 - offset - take)
            value = (value << take) | (chunk & ((1 << take) - 1))
            self._position += take
            width -= take
        return value
