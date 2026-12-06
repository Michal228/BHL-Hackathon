"""Adapter between the node and person A's code (models, codec, link).

Uses the real modules when they exist (contracts §9.1). Until then it falls back to clearly
marked stand-ins so the node can be demoed and tested on its own:
- packet size = 4 B header + UTF-8 text (estimate, shown as such in the UI),
- link = OutboxLink writing to var/node/outbox.jsonl.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from sedno.common.llm import REPO_ROOT

try:  # person A
    from sedno.common import codec
    from sedno.common.models import Typ, Wiadomosc
    HAVE_CODEC = True
except ImportError:
    HAVE_CODEC = False

try:  # person A
    from sedno.link.api import MemoryLink
    HAVE_LINK = True
except ImportError:
    HAVE_LINK = False

SLUZBY = {1: "🚒 Straż", 2: "🚑 Pogotowie", 3: "🚓 Policja"}
OUTBOX = REPO_ROOT / "var" / "node" / "outbox.jsonl"


@dataclass(frozen=True)
class _StandInMessage:
    typ: int
    wezel: int
    nr: int
    tekst: str
    sluzba: int | None = None
    oryginal: bool = False


def make_call(wezel: int, nr: int, tekst: str, oryginal: bool) -> Any:
    if HAVE_CODEC:
        return Wiadomosc(typ=Typ.ZGL, wezel=wezel, nr=nr, tekst=tekst, oryginal=oryginal)
    return _StandInMessage(typ=0, wezel=wezel, nr=nr, tekst=tekst, oryginal=oryginal)


def encode(msg: Any) -> tuple[bytes, bool]:
    """(packet bytes, is_real). is_real=False means the size is only an estimate."""
    if HAVE_CODEC:
        return codec.encode(msg), True
    return bytes(4) + msg.tekst.encode("utf-8"), False


class OutboxLink:
    """Stand-in for the real link: appends messages to a file, never delivers replies."""

    def __init__(self, path: Path = OUTBOX):
        self.path = path
        self._callbacks: list[Callable] = []

    def submit(self, m: Any) -> str:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        msg_id = f"{m.wezel}-{m.nr}-{int(time.time())}"
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"id": msg_id, "wezel": m.wezel, "nr": m.nr, "tekst": m.tekst,
                                "oryginal": m.oryginal}, ensure_ascii=False) + "\n")
        return msg_id

    def on_receive(self, cb: Callable) -> None:
        self._callbacks.append(cb)

    def delivery(self, msg_id: str) -> dict:
        return {"id": msg_id, "status": "outbox (atrapa łącza)"}


def make_link() -> Any:
    return MemoryLink() if HAVE_LINK else OutboxLink()


def describe_reply(m: Any) -> str | None:
    """Text for a received service reply (ODP); None for other message types (e.g. ACK)."""
    if getattr(m, "sluzba", None) is None or not getattr(m, "tekst", None):
        return None
    return f"{SLUZBY.get(int(m.sluzba), 'Służba')}: {m.tekst}"
