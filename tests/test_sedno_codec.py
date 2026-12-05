import pytest

from sedno.common import arith, base32, codec
from sedno.common.crc import CrcError, append_crc
from sedno.common.models import Ack, Sluzba, Typ, Wiadomosc


def test_packet_round_trips_and_every_single_bit_is_detected(ac_model):
    text = "Tamka 12\tuwięzieni 🚒"
    parameters = [
        (Ack(0xAB, 0xCD), 4),
        (Wiadomosc(Typ.ZGL, 0xAB, 0xCD, text), 4 + len(arith.encode_text(text))),
        (Wiadomosc(Typ.ODP, 0xAB, 0xCD, text, Sluzba.PSP), 5 + len(arith.encode_text(text))),
    ]
    for message, size in parameters:
        packet = codec.encode(message)
        assert len(packet) == size
        assert codec.decode(packet) == message
        for index in range(len(packet) * 8):
            corrupt = bytearray(packet)
            corrupt[index // 8] ^= 1 << (index % 8)
            with pytest.raises(CrcError):
                codec.decode(bytes(corrupt))


@pytest.mark.parametrize(
    "message, packet_hex",
    [
        (Ack(0xAB, 0xCD), "aaf34023"),
        (Wiadomosc(Typ.ZGL, 7, 42, "Tamka 12"), "01ca8210f0"),
        (Wiadomosc(Typ.ODP, 7, 42, "w wodzie", Sluzba.PRM), "41caa09a00b7"),
    ],
)
def test_packet_wire_compatibility(ac_model, message, packet_hex):
    packet = bytes.fromhex(packet_hex)
    assert codec.encode(message) == packet
    assert codec.decode(packet) == message


@pytest.mark.parametrize("typ,service", [(Typ.ZGL, None), (Typ.ODP, Sluzba.PRM)])
@pytest.mark.parametrize("count", [0, 62, 63, 254, 255, 256, 16384])
def test_original_count_boundaries(ac_model, typ, service, count):
    text = " ".join(["w"] * count)
    message = Wiadomosc(typ, 255, 0, text, service, True)
    assert codec.decode(codec.encode(message)) == message
    short = Wiadomosc(typ, 255, 0, text, service)
    if count <= 62:
        assert codec.decode(codec.encode(short)) == short
    else:
        with pytest.raises(ValueError, match="62 words"):
            codec.encode(short)


def test_rejects_malformed_headers_even_with_good_crc(ac_model):
    with pytest.raises(ValueError, match="ACK"):
        codec.decode(append_crc(bytes.fromhex("aaf341")))
    with pytest.raises(ValueError):
        codec.decode(append_crc(bytes.fromhex("c00000")))
    reply = codec.encode(Wiadomosc(Typ.ODP, 0, 0, "", Sluzba.POL))
    with pytest.raises(ValueError, match="padding"):
        codec.decode(append_crc(reply[:-2] + bytes([reply[-2] | 1])))
    with pytest.raises(ValueError, match="extended"):
        codec.decode(append_crc(bytes.fromhex("00003fff800020")))


def test_crockford_vectors_and_leading_zeroes():
    assert base32.encode(b"") == ""
    assert base32.encode(b"\x00\x01\xff") == "000F-Z"
    assert base32.decode("o00f-z") == b"\x00\x01\xff"
    assert base32.decode("ol") == b"\x01"
    assert base32.decode("-o-o-o-f-z--") == b"\x00\x01\xff"
    for size in range(32):
        data = bytes(range(size))
        assert base32.decode(base32.encode(data)) == data


@pytest.mark.parametrize(
    "text, reason", [("0", "length"), ("80", "padding"), ("0U", "symbol"), ("０0", "symbol")]
)
def test_crockford_rejects_invalid_input(text, reason):
    with pytest.raises(ValueError, match=reason):
        base32.decode(text)
