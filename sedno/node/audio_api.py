"""Isolated offline audio endpoint: POST /api/transcribe with raw audio bytes.

Run: python -m sedno.node.audio_api
The first launch downloads and verifies ggml-small.bin; later launches work offline.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import shutil
import threading
import urllib.request
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .transcription import MAX_AUDIO_BYTES, TranscriptionError, transcribe
from .whisper_model import DEFAULT_MODEL, ModelDownloadError, ensure_model

_LOCK = threading.Lock()  # only one Whisper inference at a time on the demo laptop
_START_LOCK = threading.Lock()
_SERVER: ThreadingHTTPServer | None = None
OLLAMA_PORT = 11434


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
            if self.path == "/api/tags":
                self._ollama("GET")
            elif self.path != "/health":
                self._json(404, {"error": "Nieznany adres."})
            elif model.is_file():
                self._json(200, {"ok": True, "engine": "whisper.cpp", "offline": True,
                                 "ollama_proxy": True})
            else:
                self._json(503, {"ok": False, "error": "Brak lokalnego modelu Whisper."})

        def do_POST(self) -> None:
            if self.path == "/api/chat":
                self._ollama("POST")
                return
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

        def _ollama(self, method: str) -> None:
            """Proxy only the two Ollama routes used by SEDNO via the shared port."""
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._json(400, {"error": "Nieprawidłowa długość żądania."})
                return
            if length < 0 or length > 2 * 1024 * 1024:
                self._json(413, {"error": "Żądanie jest za duże."})
                return
            try:
                with closing(http.client.HTTPConnection("127.0.0.1", OLLAMA_PORT, timeout=180)) as backend:
                    backend.request(method, self.path, body=self.rfile.read(length) if length else None,
                                    headers={"Content-Type": "application/json"})
                    response = backend.getresponse()
                    body = response.read()
                    self.send_response(response.status)
                    self.send_header("Content-Type", response.getheader("Content-Type", "application/json"))
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(body)
            except OSError:
                self._json(503, {"error": "Lokalna Ollama nie odpowiada."})

    return Handler


def _check_dependencies() -> None:
    missing = [name for name in ("whisper-cli", "ffmpeg", "ffprobe") if shutil.which(name) is None]
    if missing:
        raise RuntimeError("Brak lokalnych programów: " + ", ".join(missing))


def _existing_server(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as response:
            data = json.load(response)
            return (data.get("ok") is True and data.get("engine") == "whisper.cpp"
                    and data.get("offline") is True and data.get("ollama_proxy") is True)
    except (OSError, ValueError):
        return False


def start_embedded(port: int = 8093, model_path: Path | None = None) -> None:
    """Start the isolated local API in a daemon thread owned by the UI process."""
    global _SERVER
    with _START_LOCK:
        if _SERVER is not None or _existing_server(port):
            return
        _check_dependencies()
        model = ensure_model(model_path or Path(os.getenv("SEDNO_WHISPER_MODEL", DEFAULT_MODEL)))
        try:
            server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(model))
        except OSError as exc:
            if _existing_server(port):
                return
            raise RuntimeError(f"Nie można uruchomić lokalnego API audio na porcie {port}: {exc}") from exc
        _SERVER = server
        threading.Thread(target=server.serve_forever, name="sedno-audio-api", daemon=True).start()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=Path(os.getenv("SEDNO_WHISPER_MODEL", DEFAULT_MODEL)))
    parser.add_argument("--port", type=int, default=8093)
    args = parser.parse_args()
    try:
        _check_dependencies()
        model = ensure_model(args.model)
    except (ModelDownloadError, RuntimeError) as exc:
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
