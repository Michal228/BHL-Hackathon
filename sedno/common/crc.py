"""CRC-8/SMBUS for SEDNO packets and fragments."""


class CrcError(ValueError):
    """A packet or fragment failed its checksum."""


def crc8(data: bytes) -> int:
    remainder = 0
    for byte in data:
        remainder ^= byte
        for _ in range(8):
            high_bit = remainder & 0x80
            remainder = (remainder << 1) & 0xFF
            if high_bit:
                remainder ^= 0x07
    return remainder


def append_crc(data: bytes) -> bytes:
    return data + bytes([crc8(data)])


def verify_crc(data: bytes) -> bytes:
    if not data or crc8(data[:-1]) != data[-1]:
        raise CrcError("invalid CRC-8")
    return data[:-1]
