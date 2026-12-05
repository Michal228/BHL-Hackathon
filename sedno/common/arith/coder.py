"""32-bit integer arithmetic coding for cumulative symbol frequencies."""

from bisect import bisect_right
from collections.abc import Iterator

from ..bits import BitReader, BitWriter

CODE_BITS = 32
MAX_CODE = (1 << CODE_BITS) - 1
HALF = 1 << (CODE_BITS - 1)
QUARTER = HALF >> 1
THREE_QUARTERS = HALF + QUARTER

# A symbol occupies [frequencies[symbol], frequencies[symbol + 1]).
CumulativeFrequencies = tuple[int, ...]


class _Interval:
    def __init__(self) -> None:
        self.low = 0
        self.high = MAX_CODE

    @property
    def width(self) -> int:
        return self.high - self.low + 1

    def narrow(self, frequencies: CumulativeFrequencies, symbol: int) -> None:
        width = self.width
        total = frequencies[-1]
        self.high = self.low + width * frequencies[symbol + 1] // total - 1
        self.low += width * frequencies[symbol] // total

    def renormalize(self) -> Iterator[int]:
        """Expand the interval and yield the offsets used in each expansion."""
        while True:
            if self.high < HALF:
                offset = 0
            elif self.low >= HALF:
                offset = HALF
            elif self.low >= QUARTER and self.high < THREE_QUARTERS:
                # The interval straddles the midpoint but fits in the middle half.
                offset = QUARTER
            else:
                return
            self.low = 2 * (self.low - offset)
            self.high = 2 * (self.high - offset) + 1
            yield offset


class Encoder(_Interval):
    def __init__(self, output: BitWriter) -> None:
        super().__init__()
        self._output = output
        self._deferred_bits = 0

    def write(self, frequencies: CumulativeFrequencies, symbol: int) -> None:
        self.narrow(frequencies, symbol)
        for offset in self.renormalize():
            if offset == QUARTER:
                self._deferred_bits += 1
            else:
                self._emit(int(offset == HALF))

    def finish(self) -> None:
        self._deferred_bits += 1
        self._emit(int(self.low >= QUARTER))

    def _emit(self, bit: int) -> None:
        # A settled bit resolves every deferred bit to the opposite value.
        self._output.write(bit, 1)
        for _ in range(self._deferred_bits):
            self._output.write(1 - bit, 1)
        self._deferred_bits = 0


class Decoder(_Interval):
    def __init__(self, source: BitReader) -> None:
        super().__init__()
        self._source = source
        self._remaining_zero_bits = CODE_BITS
        self._code = 0
        for _ in range(CODE_BITS):
            self._code = 2 * self._code + self._read_bit()

    def read(self, frequencies: CumulativeFrequencies) -> int:
        # Invert narrow() to locate the symbol that contains the code.
        scaled_code = ((self._code - self.low + 1) * frequencies[-1] - 1) // self.width
        symbol = bisect_right(frequencies, scaled_code) - 1
        self.narrow(frequencies, symbol)
        for offset in self.renormalize():
            self._code = 2 * (self._code - offset) + self._read_bit()
        return symbol

    def _read_bit(self) -> int:
        if self._source.remaining:
            return self._source.read(1)
        # The encoder writes a short termination code. The decoder extends it
        # with zeros to fill its fixed-width register.
        if not self._remaining_zero_bits:
            raise ValueError("truncated arithmetic payload")
        self._remaining_zero_bits -= 1
        return 0
