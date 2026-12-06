"""Isolated offline audio endpoint: POST /api/transcribe with raw audio bytes.

Run: python -m sedno.node.audio_api
The first launch downloads and verifies ggml-small.bin; later launches work offline.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .transcription import MAX_AUDIO_BYTES, TranscriptionError, transcribe
from .whisper_model import DEFAULT_MODEL, ModelDownloadError, ensure_model

_LOCK = threading.Lock()  # only one Whisper inference at a time on the demo laptop


def make_handler(model: Path):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def _json(self, status: int, data: dict) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path != "/health":
                self._json(404, {"error": "Nieznany adres."})
            elif model.is_file():
                self._json(200, {"ok": True, "engine": "whisper.cpp", "offline": True})
            else:
                self._json(503, {"ok": False, "error": "Brak lokalnego modelu Whisper."})

        def do_POST(self) -> None:
            if self.path != "/api/transcribe":
                self._json(404, {"error": "Nieznany adres."})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                size = 0
            if not 0 < size <= MAX_AUDIO_BYTES:
                self._json(413 if size > MAX_AUDIO_BYTES else 400, {"error": "Nieprawidłowy rozmiar nagrania."})
                return
            if not self.headers.get("Content-Type", "").startswith(("audio/", "application/octet-stream")):
                self._json(415, {"error": "Wymagany plik audio."})
                return
            if not model.is_file():
                self._json(503, {"error": "Brak lokalnego modelu Whisper."})
                return
            with _LOCK:
                try:
                    result = transcribe(self.rfile.read(size), model)
                except TranscriptionError as exc:
                    self._json(400, {"error": str(exc)})
                    return
            self._json(200, result)

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=Path(os.getenv("SEDNO_WHISPER_MODEL", DEFAULT_MODEL)))
    parser.add_argument("--port", type=int, default=8093)
    args = parser.parse_args()
    missing = [name for name in ("whisper-cli", "ffmpeg", "ffprobe") if shutil.which(name) is None]
    if missing:
        parser.error("Brak lokalnych programów: " + ", ".join(missing))
    try:
        model = ensure_model(args.model)
    except ModelDownloadError as exc:
        parser.error(str(exc))
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(model))
    print(f"SEDNO audio: http://127.0.0.1:{args.port} · {model}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
