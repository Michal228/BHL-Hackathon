"""Read-only dashboard at http://127.0.0.1:8070 (stdlib only)."""

from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUMMARY = ROOT / "eval" / "results" / "summary.json"
INDEX = Path(__file__).resolve().parent / "static" / "index.html"


def delivered(rows: list[dict], field: str, budget_seconds: float) -> int:
    used = 0.0
    count = 0
    for row in rows:
        duration = row[field]
        if used + duration > budget_seconds:
            break
        used += duration
        count += 1
    return count


def state() -> dict:
    if not SUMMARY.exists():
        return {"measured": 0, "total_dataset": 50, "rows": [], "error": "Run python3 -m eval.eval first"}
    result = json.loads(SUMMARY.read_text(encoding="utf-8"))
    rows = result.get("rows", [])
    budget = 36.0  # one hour at 1% duty cycle
    result["race"] = {
        "budget_seconds": budget,
        "utf8_delivered": delivered(rows, "utf8_airtime_s", budget),
        "sedno_delivered": delivered(rows, "sedno_airtime_s", budget),
        "tested_messages": len(rows),
    }
    result["last"] = rows[-1] if rows else None
    return result


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:
        if self.path in ("/", "/index.html"):
            content = INDEX.read_bytes()
            content_type = "text/html; charset=utf-8"
        elif self.path == "/api/state":
            content = json.dumps(state(), ensure_ascii=False).encode("utf-8")
            content_type = "application/json; charset=utf-8"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(content)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8070)
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"SEDNO panel: http://127.0.0.1:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
