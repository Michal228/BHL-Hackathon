"""Message delivery, ACK handling and an in-memory implementation."""

import logging
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from threading import RLock
from typing import Protocol

from sedno.common import codec
from sedno.common.models import Ack, Typ, Wiadomosc

from .airtime import airtime_seconds
from .frames import FRAGMENT_PAYLOAD, MTU, Reassembler, fragment

_LOG = logging.getLogger(__name__)
_MAX_ATTEMPTS = 4
_DUPLICATE_TTL = 120.0


class Link(Protocol):
    def submit(self, m: Wiadomosc) -> str: ...
    def on_receive(self, cb: Callable[[Wiadomosc], None]) -> None: ...
    def delivery(self, id: str) -> dict: ...


@dataclass
class _Delivery:
    key: tuple[int, int]
    priority: int
    frames: tuple[bytes, ...]
    timeout: float
    status: str = "queued"
    attempts: int = 0
    deadline: float = 0.0


class ReliableLink:
    """Transport-independent link driven by receive() and tick()."""

    def __init__(
        self,
        send: Callable[[bytes], None],
        *,
        clock: Callable[[], float] = time.monotonic,
        ack_slack: float = 5.0,
    ) -> None:
        self._send = send
        self._clock = clock
        self._ack_slack = ack_slack
        self._lock = RLock()
        self._callback: Callable[[Wiadomosc], None] | None = None
        self._deliveries: dict[str, _Delivery] = {}
        self._queue: list[_Delivery] = []
        self._active: _Delivery | None = None
        self._guard: dict[tuple[int, int], float] = {}
        self._acks: deque[bytes] = deque()
        self._seen: dict[bytes, float] = {}
        self._reassembler = Reassembler()

    def submit(self, m: Wiadomosc) -> str:
        if not isinstance(m, Wiadomosc):
            raise TypeError("submit requires Wiadomosc")
        frames = fragment(codec.encode(m))
        timeout = self._ack_slack + airtime_seconds(4) + 2 * sum(
            airtime_seconds(len(frame)) for frame in frames
        )
        state = _Delivery((m.wezel, m.nr), int(m.typ != Typ.ODP), frames, timeout)
        id = uuid.uuid4().hex
        with self._lock:
            self._deliveries[id] = state
            self._queue.append(state)
        return id

    def on_receive(self, cb: Callable[[Wiadomosc], None]) -> None:
        with self._lock:
            self._callback = cb

    def delivery(self, id: str) -> dict:
        with self._lock:
            state = self._deliveries[id]
            return {"status": state.status, "attempts": state.attempts}

    def _finish(self, state: _Delivery, status: str, now: float) -> None:
        state.status = status
        state.frames = ()
        self._active = None
        # A retry may leave an older ACK in flight for the same wire ID.
        if state.attempts > 1:
            self._guard[state.key] = now + state.timeout

    def receive(self, frame: bytes) -> None:
        with self._lock:
            now = self._clock()
            try:
                packet = self._reassembler.accept(frame, now)
                if packet is None:
                    return
                message = codec.decode(packet)
            except ValueError:
                return

            key = message.wezel, message.nr
            if isinstance(message, Ack):
                if self._active is not None and self._active.key == key:
                    self._finish(self._active, "delivered", now)
                return

            fingerprint = sha256(packet).digest()
            self._seen = {value: until for value, until in self._seen.items() if until > now}
            if fingerprint not in self._seen:
                if self._callback is None:
                    return
                try:
                    self._callback(message)
                except Exception:
                    _LOG.exception("SEDNO receive callback failed")
                    return
            parts_upper_bound = (len(packet) + FRAGMENT_PAYLOAD - 1) // FRAGMENT_PAYLOAD
            retry_window = _MAX_ATTEMPTS * (
                self._ack_slack + airtime_seconds(4) + 2 * parts_upper_bound * airtime_seconds(MTU)
            )
            self._seen[fingerprint] = now + max(_DUPLICATE_TTL, retry_window)
            self._acks.append(codec.encode(Ack(*key)))

    def tick(self) -> None:
        with self._lock:
            now = self._clock()
            while self._acks:
                self._send(self._acks[0])
                self._acks.popleft()
            for key, until in list(self._guard.items()):
                if until <= now:
                    del self._guard[key]
            if self._active is not None:
                if now < self._active.deadline:
                    return
                if self._active.attempts == _MAX_ATTEMPTS:
                    self._finish(self._active, "failed", now)
            if self._active is None:
                ready = (state for state in self._queue if state.key not in self._guard)
                self._active = min(ready, key=lambda state: state.priority, default=None)
                if self._active is None:
                    return
                self._queue.remove(self._active)
            state = self._active
            state.status = "sending"
            state.attempts += 1
            state.deadline = now + state.timeout
            for frame in state.frames:
                self._send(frame)


class _MemoryBus:
    def __init__(self):
        self.links: list[MemoryLink] = []
        self.frames: deque[tuple[int, bytes]] = deque()
        self.lock = RLock()
        self.draining = False

    def pump(self):
        with self.lock:
            if self.draining:
                return
            self.draining = True
            try:
                while True:
                    for link in self.links:
                        link.tick()
                    if not self.frames:
                        return
                    while self.frames:
                        source, frame = self.frames.popleft()
                        self.links[(source + 1) % len(self.links)].receive(frame)
            finally:
                self.draining = False


class MemoryLink(ReliableLink):
    """A local loopback by default, or two connected endpoints via pair()."""

    def __init__(self, _bus: _MemoryBus | None = None) -> None:
        self._bus = _bus if _bus is not None else _MemoryBus()
        index = len(self._bus.links)
        super().__init__(lambda frame: self._bus.frames.append((index, frame)))
        self._bus.links.append(self)

    @classmethod
    def pair(cls) -> tuple["MemoryLink", "MemoryLink"]:
        bus = _MemoryBus()
        return cls(bus), cls(bus)

    def submit(self, m: Wiadomosc) -> str:
        id = super().submit(m)
        self._bus.pump()
        return id

    def delivery(self, id: str) -> dict:
        self._bus.pump()
        return super().delivery(id)
