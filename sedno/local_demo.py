"""Two localhost HTTP endpoints for measuring exact delivery and compression.

Run `python -m sedno.local_demo batch` for all 50 calls. `sender` and
`receiver` run as separate processes; POST JSON {"text":"..."} to
http://127.0.0.1:8091/send.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .agents.shrink import skroc
from .local.packet import PacketError, decode_text, encode_text, load_model

SENDER_PORT = 8091
RECEIVER_PORT = 8092
ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "pl_wezwania_telefon.jsonl"
RESULTS = ROOT / "eval" / "results" / "local_compression.json"


def post(url: str, data: bytes, content_type: str, timeout: int = 10) -> dict:
    request = urllib.request.Request(url, data=data, headers={"Content-Type": content_type}, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def handler(role: str, counts: list[int], model_id: bytes):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def respond(self, status: int, value: dict) -> None:
            data = json.dumps(value, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self) -> None:
            size = int(self.headers.get("Content-Length", "0"))
            if size > 200_000:
                self.respond(413, {"error": "request too large"})
                return
            data = self.rfile.read(size)
            if role == "receiver" and self.path == "/receive":
                try:
                    decoded = decode_text(data, counts, model_id)
                except PacketError as exc:
                    self.respond(422, {"error": str(exc)})
                    return
                self.respond(200, {"decoded_text": decoded, "packet_bytes": len(data)})
            elif role == "sender" and self.path == "/send":
                try:
                    request_data = json.loads(data)
                    text = request_data["text"]
                    if not isinstance(text, str):
                        raise ValueError("text must be a string")
                    if request_data.get("shrink"):
                        shrunk = asyncio.run(skroc(text))
                        transmitted = shrunk.skrot
                    else:
                        shrunk = None
                        transmitted = text
                    packet = encode_text(transmitted, counts, model_id)
                    received = post(f"http://127.0.0.1:{RECEIVER_PORT}/receive", packet, "application/octet-stream")
                    raw_bytes = len(text.encode("utf-8"))
                    exact = received["decoded_text"] == transmitted
                    result = {
                        "lossless": exact,
                        "raw_utf8_bytes": raw_bytes,
                        "transmitted_utf8_bytes": len(transmitted.encode("utf-8")),
                        "ac_payload_bytes": len(packet) - 13,
                        "packet_bytes": len(packet),
                        "saved_bytes": raw_bytes - len(packet),
                        "reduction_percent": round(100 * (1 - len(packet) / raw_bytes), 2) if raw_bytes else 0,
                        "decoded_text": received["decoded_text"],
                    }
                    if shrunk:
                        result.update({
                            "variant": shrunk.wariant, "round": shrunk.runda,
                            "short_text": shrunk.skrot, "facts": shrunk.fakty,
                            "grades": shrunk.oceny, "rejected": shrunk.odrzucone,
                            "agent_seconds": shrunk.czasy,
                            "semantic_verified": shrunk.wariant != "oryginal",
                            "used_original_fallback": shrunk.wariant == "oryginal",
                        })
                    self.respond(200, result)
                except (KeyError, ValueError, UnicodeError) as exc:
                    self.respond(400, {"error": str(exc)})
                except (urllib.error.URLError, TimeoutError) as exc:
                    self.respond(502, {"error": f"receiver unavailable: {exc}"})
            else:
                self.respond(404, {"error": "unknown endpoint"})

    return Handler


def start_servers(counts: list[int], model_id: bytes) -> list[ThreadingHTTPServer]:
    servers = [
        ThreadingHTTPServer(("127.0.0.1", RECEIVER_PORT), handler("receiver", counts, model_id)),
        ThreadingHTTPServer(("127.0.0.1", SENDER_PORT), handler("sender", counts, model_id)),
    ]
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    return servers


def batch(use_llm: bool = False, limit: int | None = None) -> None:
    counts, model_id = load_model()
    rows = [json.loads(line) for line in DATA.read_text(encoding="utf-8").splitlines() if line.strip()]
    if limit is not None:
        rows = rows[:limit]
    servers = start_servers(counts, model_id)
    try:
        results = []
        for index, row in enumerate(rows):
            response = post(
                f"http://127.0.0.1:{SENDER_PORT}/send",
                json.dumps({"text": row["tekst"], "shrink": use_llm}, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8",
                timeout=300 if use_llm else 10,
            )
            if not response["lossless"]:
                raise RuntimeError(f"decoded text differs for {row['id']}")
            results.append(response)
            print(f"{row['id']}: {response['raw_utf8_bytes']} -> {response['packet_bytes']} B "
                  f"({response['reduction_percent']:+.1f}%), exact={response['lossless']}"
                  + (f", {response['variant']} round={response['round']}" if use_llm else ""), flush=True)
        for name, group in (("all", results), ("train", results[:40]), ("held_out", results[40:])):
            if not group:
                continue
            raw = sum(r["raw_utf8_bytes"] for r in group)
            packet = sum(r["packet_bytes"] for r in group)
            print(f"{name}: {len(group)} messages, {raw} -> {packet} B, "
                  f"{100 * (1 - packet / raw):.2f}% fewer bytes, "
                  f"mean packet={statistics.mean(r['packet_bytes'] for r in group):.1f} B, "
                  f"loss={sum(not r['lossless'] for r in group)}")
        summary = {
            name: {
                "messages": len(group),
                "raw_utf8_bytes": sum(r["raw_utf8_bytes"] for r in group),
                "packet_bytes": sum(r["packet_bytes"] for r in group),
                "loss_count": sum(not r["lossless"] for r in group),
            }
            for name, group in (("all", results), ("train", results[:40]), ("held_out", results[40:])) if group
        }
        if use_llm:
            summary["llm"] = {
                "round_1": sum(r["round"] == 1 and not r["used_original_fallback"] for r in results),
                "round_2": sum(r["round"] == 2 and not r["used_original_fallback"] for r in results),
                "original_fallback": sum(r["used_original_fallback"] for r in results),
            }
        result_path = RESULTS.with_name("local_llm_compression.json" if use_llm else RESULTS.name)
        result_path.parent.mkdir(parents=True, exist_ok=True)
        result_path.write_text(json.dumps({"summary": summary, "rows": [
            {"id": row["id"], **{k: v for k, v in result.items() if k != "decoded_text"}}
            for row, result in zip(rows, results)
        ]}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"results: {result_path}")
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["batch", "serve", "sender", "receiver"])
    parser.add_argument("--llm", action="store_true", help="shorten and semantically verify each text before encoding")
    parser.add_argument("--limit", type=int, help="evaluate only the first N calls")
    args = parser.parse_args()
    if args.mode == "batch":
        batch(args.llm, args.limit)
        return
    counts, model_id = load_model()
    if args.mode == "serve":
        servers = start_servers(counts, model_id)
    else:
        port = SENDER_PORT if args.mode == "sender" else RECEIVER_PORT
        server = ThreadingHTTPServer(("127.0.0.1", port), handler(args.mode, counts, model_id))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers = [server]
    print(f"sender: http://127.0.0.1:{SENDER_PORT}/send; receiver: http://127.0.0.1:{RECEIVER_PORT}/receive")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    main()
