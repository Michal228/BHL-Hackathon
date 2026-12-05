"""Shared contracts (architecture §9.1). FROZEN: do not change without the whole team."""
from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum


class Typ(IntEnum):
    ZGL = 0
    ODP = 1
    ACK = 2


class Sluzba(IntEnum):
    PSP = 1
    PRM = 2
    POL = 3


@dataclass(frozen=True)
class Wiadomosc:
    typ: Typ
    wezel: int
    nr: int
    tekst: str                      # skrót (albo oryginał, gdy oryginal=True)
    sluzba: Sluzba | None = None    # tylko ODP
    oryginal: bool = False


@dataclass(frozen=True)
class Ack:
    wezel: int
    nr: int
