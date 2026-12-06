"""Single entry point for LLM calls (local Ollama, structured output).

- `ask_json(system, user, schema)` -> (dict, seconds). The schema is passed as Ollama `format`,
  so the model is forced to return JSON matching it.
- Async (httpx), so callers can run several agents at once with asyncio.gather
  (needs OLLAMA_NUM_PARALLEL>=2 on the Ollama side to really run in parallel).
- Every call is logged to var/llm/calls.jsonl. NOTHING is printed to stdout: the ACP process
  uses stdout only for JSON-RPC (N7).
- Optional on-disk cache (SEDNO_LLM_CACHE=1): var/llm/cache, then data/sample/llm_cache; cached answers are marked
  as source="cache" so the stats never pretend they were measured live.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
import yaml

ROOT = Path(__file__).resolve().parents[2]
VAR = Path(os.getenv("SEDNO_VAR", ROOT / "var"))
# Second-level, committed cache for the demo (skill local-llm): copy files from var/llm/cache here.
DEMO_CACHE = ROOT / "data" / "sample" / "llm_cache"

DEFAULTS: dict[str, Any] = {
    "model": "qwen3:4b-instruct",
    "ollama": "http://127.0.0.1:11434",
    "rundy_max": 2,
    # extra Ollama options; num_gpu=99 forces every layer onto the GPU (2.3x faster on a 4 GB
    # RTX 3050, where Ollama otherwise leaves ~25% of the model on the CPU)
    "llm_options": {"num_ctx": 4096},
}
TIMEOUT_S = float(os.getenv("SEDNO_LLM_TIMEOUT", "120"))


class LLMError(RuntimeError):
    """Ollama unreachable, timed out, or returned JSON that does not parse."""


@lru_cache(maxsize=1)
def config() -> dict[str, Any]:
    """config.yaml merged over defaults; env SEDNO_MODEL / SEDNO_OLLAMA override."""
    cfg = dict(DEFAULTS)
    path = Path(os.getenv("SEDNO_CONFIG", ROOT / "config.yaml"))
    if path.exists():
        cfg.update(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    if os.getenv("SEDNO_MODEL"):
        cfg["model"] = os.environ["SEDNO_MODEL"]
    if os.getenv("SEDNO_OLLAMA"):
        cfg["ollama"] = os.environ["SEDNO_OLLAMA"]
    return cfg


def _log(entry: dict) -> None:
    try:
        (VAR / "llm").mkdir(parents=True, exist_ok=True)
        with open(VAR / "llm" / "calls.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass  # logging must never break the pipeline


def _cache_key(payload: dict) -> str:
    key = json.dumps(
        [payload["model"], payload["messages"], payload["format"]], ensure_ascii=False, sort_keys=True
    )
    return hashlib.sha256(key.encode()).hexdigest() + ".json"


_client: httpx.AsyncClient | None = None
_client_loop: object = None


def _http() -> httpx.AsyncClient:
    """One client per event loop (the simulator and batch runs start a fresh loop per call)."""
    import asyncio

    global _client, _client_loop
    loop = asyncio.get_running_loop()
    if _client is None or _client.is_closed or (_client_loop is not None and _client_loop is not loop):
        _client = httpx.AsyncClient(timeout=TIMEOUT_S)
    _client_loop = loop
    return _client


async def ask_json(
    system: str,
    user: str,
    schema: dict,
    *,
    name: str = "llm",
    model: str | None = None,
) -> tuple[dict, float]:
    """Call the model with a JSON schema; return (parsed dict, wall-clock seconds).

    One retry if the answer is not valid JSON. Raises LLMError otherwise.
    """
    cfg = config()
    payload = {
        "model": model or cfg["model"],
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "format": schema,
        "think": False,
        "stream": False,
        "keep_alive": "60m",
        "options": {**cfg.get("llm_options", {}), "temperature": 0, "seed": 0},
    }

    use_cache = os.getenv("SEDNO_LLM_CACHE") == "1"
    key = _cache_key(payload)
    cpath = VAR / "llm" / "cache" / key
    if use_cache:
        for path in (cpath, DEMO_CACHE / key):
            if path.exists():
                hit = json.loads(path.read_text(encoding="utf-8"))
                _log({"name": name, "source": "cache", "s": 0.0, "model": payload["model"]})
                return hit["data"], 0.0

    url = cfg["ollama"].rstrip("/") + "/api/chat"
    t0 = time.perf_counter()
    last_err = ""
    for attempt in (1, 2):
        try:
            r = await _http().post(url, json=payload)
            r.raise_for_status()
            content = r.json()["message"]["content"]
            data = json.loads(content)
            if not isinstance(data, dict):
                raise ValueError("top-level JSON is not an object")
        except (httpx.HTTPError, KeyError, ValueError) as e:
            last_err = f"{type(e).__name__}: {e}"
            _log({"name": name, "attempt": attempt, "error": last_err, "model": payload["model"]})
            if isinstance(e, httpx.TransportError):
                break  # Ollama is down: retrying will not help
            if isinstance(e, httpx.HTTPStatusError) and "num_gpu" in payload["options"]:
                payload["options"] = {k: v for k, v in payload["options"].items() if k != "num_gpu"}
            continue
        dt = time.perf_counter() - t0
        _log({
            "name": name, "source": "ollama", "s": round(dt, 3), "attempt": attempt,
            "model": payload["model"], "user": user[:500], "out": data,
        })
        if use_cache:
            cpath.parent.mkdir(parents=True, exist_ok=True)
            cpath.write_text(json.dumps(
                {"model": payload["model"], "name": name, "user": user, "data": data,
                 "created_at": time.strftime("%Y-%m-%dT%H:%M:%S")},
                ensure_ascii=False, indent=1), encoding="utf-8")
        return data, dt
    raise LLMError(f"{name}: {last_err}")


async def ping(timeout: float = 2.0) -> bool:
    """True if Ollama answers /api/tags."""
    try:
        r = await _http().get(config()["ollama"].rstrip("/") + "/api/tags", timeout=timeout)
        return r.status_code == 200
    except httpx.HTTPError:
        return False
