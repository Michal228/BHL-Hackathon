"""Loopback HTTP adapter for the headquarters application."""

import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .models import HQError, Role
from .service import Headquarters

LOG = logging.getLogger(__name__)
MAX_BODY = 8 * 1024 * 1024


class HeadquartersServer(ThreadingHTTPServer):
    def __init__(self, address: tuple[str, int], headquarters: Headquarters):
        if address[0] != "127.0.0.1":
            raise ValueError("API centrali wymaga adresu 127.0.0.1.")
        self.headquarters = headquarters
        super().__init__(address, HeadquartersHandler)


class HeadquartersHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            self._json(200, {"status": "ok"})
        else:
            self._json(404, {"error": "Nieznana ścieżka."})

    def do_POST(self):
        hq = self.server.headquarters
        actions = {
            "/queue": hq.queue, "/detail": hq.detail, "/events": hq.events, "/propose": hq.propose,
            "/decide": hq.decide, "/transfer": hq.transfer, "/reply": hq.send_reply, "/statistics": hq.statistics,
            "/board": hq.board, "/close": hq.close,
        }
        try:
            if self.path not in actions:
                raise HQError(404, "Nieznana ścieżka.")
            if self.headers.get_content_type() != "application/json":
                raise HQError(415, "Wymagany jest JSON.")
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BODY:
                raise HQError(413, "Niepoprawny rozmiar danych.")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise HQError(400, "Wymagany jest obiekt JSON.")
            body["role"] = Role(body.get("role"))
            for key, minimum in (("case_id", 1), ("revision", 0), ("since", 0), ("proposal_id", 1)):
                if key == "proposal_id" and body.get(key) is None:
                    continue
                if key in body and (type(body[key]) is not int or not minimum <= body[key] <= 2**63 - 1):
                    raise HQError(400, f"Niepoprawna wartość {key}.")
            result = actions[self.path](**body)
        except HQError as exc:
            self._json(exc.status, {"error": str(exc)})
        except (ValueError, TypeError):
            self._json(400, {"error": "Niepoprawne parametry żądania."})
        except Exception:
            LOG.exception("Błąd API centrali przy %s", self.path)
            self._json(500, {"error": "Błąd centrali."})
        else:
            self._json(200, result)

    def _json(self, status, value):
        payload = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        try:
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            LOG.debug("Klient zamknął połączenie z centralą.")

    def log_message(self, format, *args):
        LOG.debug(format, *args)
