import pytest

from sedno.common.bits import BitReader, BitWriter
from sedno.common.crc import CrcError, append_crc, crc8, verify_crc


def test_msb_first_across_byte_boundary():
    writer = BitWriter()
    writer.write(0b101, 3)
    writer.write(0xD6, 8)
    writer.write(0b1001, 4)
    assert writer.bit_length == 15
    assert writer.to_bytes() == bytes.fromhex("bad2")
    reader = BitReader(writer.to_bytes())
    assert [reader.read(width) for width in (3, 8, 4, 1)] == [5, 0xD6, 9, 0]
    with pytest.raises(ValueError, match="truncated"):
        reader.read(1)
    with pytest.raises(ValueError, match="does not fit"):
        writer.write(8, 3)


def test_crc8_smbus_check_vector():
    assert crc8(b"") == 0
    assert crc8(b"123456789") == 0xF4
    assert verify_crc(append_crc(b"123456789")) == b"123456789"
    with pytest.raises(CrcError):
        verify_crc(b"123456789\xf5")
