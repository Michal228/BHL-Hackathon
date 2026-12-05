"""Fragment oversized packets and verify their reconstruction."""

from dataclasses import dataclass, field
from struct import Struct

from sedno.common.crc import append_crc, verify_crc
from sedno.common.models import Typ

MTU = 51
_FRAGMENT = 3
_HEADER = Struct(">BBBHH")
FRAGMENT_PAYLOAD = MTU - _HEADER.size - 1
_MAX_PARTS = 0xFFFF
_ASSEMBLY_TTL = 60.0
_MAX_ASSEMBLIES = 32


def packet_identity(packet: bytes) -> tuple[Typ, int, int]:
    if len(packet) < 4:
        raise ValueError("truncated packet header")
    header = int.from_bytes(packet[:3], "big")
    return Typ(header >> 22), (header >> 14) & 0xFF, (header >> 6) & 0xFF


def frame_priority(frame: bytes) -> int:
    """Order ready frames as ACK, ODP, ZGL, then invalid headers."""
    header = frame[0]
    typ = header >> 6
    if typ == _FRAGMENT:
        typ = (header >> 4) & 3
        if typ not in (Typ.ZGL, Typ.ODP):
            return 3
    return 2 - typ


def fragment(packet: bytes) -> tuple[bytes, ...]:
    typ, node, number = packet_identity(packet)
    if len(packet) <= MTU:
        return (packet,)
    total = (len(packet) + FRAGMENT_PAYLOAD - 1) // FRAGMENT_PAYLOAD
    if typ == Typ.ACK or total > _MAX_PARTS:
        raise ValueError("packet exceeds fragmentation limits")
    marker = (_FRAGMENT << 6) | (typ << 4)
    return tuple(
        append_crc(
            _HEADER.pack(marker, node, number, index, total)
            + packet[offset:offset + FRAGMENT_PAYLOAD]
        )
        for index, offset in enumerate(range(0, len(packet), FRAGMENT_PAYLOAD))
    )


@dataclass
class _Assembly:
    total: int
    updated: float
    parts: dict[int, bytes] = field(default_factory=dict)


class Reassembler:
    def __init__(self) -> None:
        self._active: dict[tuple[Typ, int, int], _Assembly] = {}

    def accept(self, frame: bytes, now: float) -> bytes | None:
        if not 4 <= len(frame) <= MTU:
            raise ValueError("invalid frame size")
        if frame[0] >> 6 != _FRAGMENT:
            return frame

        body = verify_crc(frame)
        if len(body) <= _HEADER.size:
            raise ValueError("truncated fragment")
        marker, node, number, index, total = _HEADER.unpack_from(body)
        typ = Typ((marker >> 4) & 3)
        if marker & 15 or typ == Typ.ACK or total < 2 or index >= total:
            raise ValueError("invalid fragment header")
        payload = body[_HEADER.size:]
        if index < total - 1 and len(payload) != FRAGMENT_PAYLOAD:
            raise ValueError("invalid fragment length")

        for key, state in list(self._active.items()):
            if now - state.updated > _ASSEMBLY_TTL:
                del self._active[key]
        key = typ, node, number
        state = self._active.get(key)
        if state is None:
            if len(self._active) >= _MAX_ASSEMBLIES:
                raise ValueError("too many incomplete packets")
            state = self._active[key] = _Assembly(total, now)
        elif state.total != total or state.parts.get(index, payload) != payload:
            # A previous retry may have left parts for this wire ID.
            state = self._active[key] = _Assembly(total, now)
        state.parts[index] = payload
        state.updated = now
        if len(state.parts) != total:
            return None

        del self._active[key]
        packet = b"".join(state.parts[index] for index in range(total))
        if len(packet) <= MTU or packet_identity(packet) != key:
            raise ValueError("invalid reassembled packet")
        return packet
