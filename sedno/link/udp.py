"""A SEDNO link endpoint for the local ether service."""

import logging
import socket
import time
from threading import Event, Thread, current_thread

from .api import ReliableLink

_LOG = logging.getLogger(__name__)


class UdpLink(ReliableLink):
    def __init__(self, port: int, *, ack_slack: float = 5.0) -> None:
        self._stop = Event()
        self._ready = Event()
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self._socket.connect(("127.0.0.1", port))
            self._socket.settimeout(0.01)
        except OSError:
            self._socket.close()
            raise
        super().__init__(self._socket.send, ack_slack=ack_slack)
        self._thread = Thread(target=self._run, name="sedno-udp-link", daemon=True)
        self._thread.start()

    def wait_ready(self, timeout: float = 5.0) -> bool:
        return self._ready.wait(timeout)

    def _run(self) -> None:
        register_at = 0.0
        while not self._stop.is_set():
            now = time.monotonic()
            try:
                if now >= register_at:
                    register_at = now + (1.0 if self._ready.is_set() else 0.1)
                    self._socket.send(b"")
                try:
                    frame = self._socket.recv(65535)
                except TimeoutError:
                    pass
                else:
                    if frame:
                        self.receive(frame)
                    else:
                        self._ready.set()
                if self._ready.is_set():
                    self.tick()
            except OSError:
                if not self._stop.wait(0.05):
                    _LOG.debug("UDP ether temporarily unavailable", exc_info=True)
        self._socket.close()

    def close(self) -> None:
        self._stop.set()
        if current_thread() is not self._thread:
            self._thread.join()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
