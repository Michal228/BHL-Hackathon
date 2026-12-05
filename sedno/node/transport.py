"""Which Link the node uses (contract: sedno.link.api.Link — submit / on_receive / delivery).

SEDNO_LINK=memory (default) -> A's MemoryLink when it exists.
Until A's link lands (or if it fails to start), Outbox appends messages to var/node/outbox.jsonl,
so the node always works and nothing is lost.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import asdict
from typing import Any, Callable

from sedno.common.llm import VAR


class Outbox:
    """Stand-in Link: records submitted messages, never receives."""

    def __init__(self, path=None) -> None:
        self.path = path or VAR / "node" / "outbox.jsonl"
        self._cbs: list[Callable[[Any], None]] = []
        self._status: dict[str, dict] = {}

    def submit(self, m) -> str:
        mid = uuid.uuid4().hex[:8]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"id": mid, "t": time.time(), **asdict(m)}, ensure_ascii=False, default=int) + "\n")
        self._status[mid] = {"id": mid, "status": "queued"}
        return mid

    def on_receive(self, cb: Callable[[Any], None]) -> None:
        self._cbs.append(cb)

    def delivery(self, id: str) -> dict:
        return self._status.get(id, {"id": id, "status": "unknown"})

    def inject(self, m) -> None:
        """Tests / demo: pretend a message arrived."""
        for cb in self._cbs:
            cb(m)


def make_link(wezel: int):
    kind = os.getenv("SEDNO_LINK", "memory")
    try:
        from sedno.link import api  # A's module
        if kind == "memory" and hasattr(api, "MemoryLink"):
            return api.MemoryLink()
        if hasattr(api, "make_link"):
            return api.make_link(kind, wezel=wezel)
    except Exception:
        pass
    return Outbox()
