"""Local half-duplex radio simulation and its UDP/HTTP service."""

import argparse
import heapq
import itertools
import json
import random
import selectors
import socket
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread

from sedno.link.airtime import airtime_seconds
from sedno.link.frames import MTU, frame_priority

_HOST = "127.0.0.1"
_MODES = ("dobry", "lora")


class Ether:
    """A single radio channel driven by an injectable monotonic clock."""

    def __init__(
        self,
        forward: Callable[[int, bytes], bool],
        log_path: str | Path = "var/eter/frames.jsonl",
        *,
        mode: str = "lora",
        seed: int | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.mode = mode
        self._forward = forward
        self._clock = clock
        self._rng = random.Random(seed)
        self._log_path = Path(log_path)
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        self._order = itertools.count()
        self._pending: list[tuple[int, int, float, int, bytes]] = []
        self._in_flight: tuple[float, int, bytes, float, str] | None = None

    @property
    def mode(self) -> str:
        return self._mode

    @mode.setter
    def mode(self, value: str) -> None:
        if value not in _MODES:
            raise ValueError("mode must be dobry or lora")
        self._mode = value

    def submit(self, side: int, frame: bytes) -> None:
        if side not in (0, 1) or not frame:
            raise ValueError("invalid ether input")
        now = self._clock()
        mode = self.mode
        if mode == "lora" and len(frame) > MTU:
            self._log(side, frame, now, 0, mode, "mtu")
            return
        item = frame_priority(frame), next(self._order), now, side, frame
        heapq.heappush(self._pending, item)

    def _log(self, side, frame, at, duration, mode, reason):
        record = {
            "at_s": at,
            "direction": "wezel->sztab" if side == 0 else "sztab->wezel",
            "bytes": len(frame),
            "mode": mode,
            "airtime_s": duration,
            "result": "forwarded" if reason is None else "dropped",
            "reason": reason,
        }
        with self._log_path.open("a", encoding="utf-8") as log:
            log.write(json.dumps(record) + "\n")

    def advance(self) -> None:
        now = self._clock()
        available_at = now
        while self._in_flight is not None or self._pending:
            if self._in_flight is None:
                _, _, arrived, side, frame = heapq.heappop(self._pending)
                mode = self.mode
                if mode == "lora" and len(frame) > MTU:
                    self._log(side, frame, now, 0, mode, "mtu")
                    continue
                duration = airtime_seconds(len(frame)) if mode == "lora" else 0.0
                self._in_flight = max(available_at, arrived) + duration, side, frame, duration, mode
            done, side, frame, duration, mode = self._in_flight
            if done > now:
                return
            self._in_flight = None
            if mode == "lora" and self._rng.random() < 0.05:
                reason = "loss"
            else:
                reason = None if self._forward(1 - side, frame) else "unregistered"
            self._log(side, frame, done, duration, mode, reason)
            available_at = done


class _ModeHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if self.path != "/mode":
            self.send_error(404)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 256:
                raise ValueError("invalid request size")
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict) or set(body) != {"mode"}:
                raise ValueError("expected a mode field")
            self.server.ether.mode = body["mode"]
        except (ValueError, UnicodeError):
            self.send_error(400, "Expected mode dobry or lora")
            return
        response = json.dumps({"mode": self.server.ether.mode}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def log_message(self, format, *args):
        pass


class EtherServer:
    def __init__(
        self,
        *,
        node_port: int = 7001,
        hq_port: int = 7002,
        http_port: int = 7070,
        mode: str = "lora",
        seed: int | None = None,
        log_path: str | Path = "var/eter/frames.jsonl",
    ) -> None:
        self._sockets = []
        self._peers = {}
        self._selector = selectors.DefaultSelector()
        self._stop = Event()
        self.ether = Ether(self._forward, log_path, mode=mode, seed=seed)
        try:
            for side, port in enumerate((node_port, hq_port)):
                server_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                self._sockets.append(server_socket)
                server_socket.bind((_HOST, port))
                server_socket.setblocking(False)
                self._selector.register(server_socket, selectors.EVENT_READ, side)
            self._http = ThreadingHTTPServer((_HOST, http_port), _ModeHandler)
        except Exception:
            self._selector.close()
            for server_socket in self._sockets:
                server_socket.close()
            raise
        self._http.ether = self.ether

    @property
    def udp_ports(self) -> tuple[int, int]:
        return self._sockets[0].getsockname()[1], self._sockets[1].getsockname()[1]

    @property
    def http_port(self) -> int:
        return self._http.server_port

    def _forward(self, side: int, frame: bytes) -> bool:
        peer = self._peers.get(side)
        if peer is None:
            return False
        try:
            self._sockets[side].sendto(frame, peer)
        except OSError:
            return False
        return True

    def _run(self) -> None:
        while not self._stop.is_set():
            for key, _ in self._selector.select(timeout=0.01):
                try:
                    frame, address = key.fileobj.recvfrom(65535)
                except OSError:
                    continue
                side = key.data
                if not frame:
                    self._peers[side] = address
                    self._forward(side, b"")
                elif address == self._peers.get(side):
                    self.ether.submit(side, frame)
            self.ether.advance()

    def __enter__(self):
        self._udp_thread = Thread(target=self._run, name="sedno-ether", daemon=True)
        self._http_thread = Thread(target=self._http.serve_forever, name="sedno-mode", daemon=True)
        self._udp_thread.start()
        self._http_thread.start()
        return self

    def __exit__(self, *_):
        self._stop.set()
        self._udp_thread.join()
        self._http.shutdown()
        self._http_thread.join()
        self._http.server_close()
        self._selector.close()
        for server_socket in self._sockets:
            server_socket.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=_MODES, default="lora")
    parser.add_argument("--node-port", type=int, default=7001)
    parser.add_argument("--hq-port", type=int, default=7002)
    parser.add_argument("--http-port", type=int, default=7070)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--log-path", default="var/eter/frames.jsonl")
    args = parser.parse_args()
    try:
        with EtherServer(**vars(args)) as server:
            server._udp_thread.join()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
