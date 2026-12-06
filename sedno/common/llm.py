"""Local LLM client (Ollama) with structured output, disk cache and step log.

Rules (docs/SEDNO_architektura_MVP.md):
- fully offline: only Ollama on 127.0.0.1, no external API (N7);
- NOTHING is printed to stdout - ACP processes use stdout for JSON-RPC only (N7);
- every answer is validated against a Pydantic schema before use.

Usage:
    result = await ask_json(SYSTEM, user_text, MySchema, agent="skracacz")
    result.value   # validated MySchema instance
    result.source  # "ollama" | "cache"
    result.seconds # wall time of this call
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Generic, TypeVar

import requests
import yaml
from pydantic import BaseModel, ValidationError

REPO_ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = REPO_ROOT / "var" / "llm_cache"
LOG_FILE = REPO_ROOT / "var" / "llm.log"

DEFAULTS = {"model": "qwen3:4b", "ollama": "http://127.0.0.1:11434"}
TIMEOUT_S = 180         # generation is slow on CPU (~7 tokens/s for qwen3:4b on 8 cores)
CONNECT_TIMEOUT_S = 3   # fail fast when Ollama is down (in WSL closed ports hang instead of refusing)
KEEP_ALIVE = "60m"

# ---- CPU settings: NUM_PREDICT caps runaway generation, MAX_CONCURRENT gates parallel requests ----
OPTIONS = {"temperature": 0, "seed": 0}
NUM_PREDICT = 1024
MAX_CONCURRENT = 2
_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT)  # threading (not asyncio): works across event loops/threads

TokenCallback = Callable[[str], None]

T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    """LLM unavailable or returned invalid output after retry."""


@dataclass
class LLMResult(Generic[T]):
    value: T
    source: str        # "ollama" | "cache"
    seconds: float
    agent: str


def _load_settings() -> dict:
    """config.yaml (if present) overridden by env OLLAMA_URL / OLLAMA_MODEL."""
    settings = dict(DEFAULTS)
    cfg_path = REPO_ROOT / "config.yaml"
    if cfg_path.exists():
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        settings.update({k: cfg[k] for k in ("model", "ollama") if cfg.get(k)})
    settings["model"] = os.getenv("OLLAMA_MODEL") or settings["model"]
    settings["ollama"] = os.getenv("OLLAMA_URL") or settings["ollama"]
    if not str(settings["ollama"]).startswith("http"):
        settings["ollama"] = "http://" + str(settings["ollama"])
    return settings


SETTINGS = _load_settings()


def _get_logger() -> logging.Logger:
    log = logging.getLogger("sedno.llm")
    if not log.handlers:  # file only, never stdout
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(handler)
        log.setLevel(logging.INFO)
        log.propagate = False
    return log


log = _get_logger()


def _cache_key(model: str, system: str, user: str, schema: type[BaseModel]) -> str:
    raw = json.dumps([model, system, user, schema.__name__], ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _cache_read(key: str) -> str | None:
    path = CACHE_DIR / f"{key}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))["response"]
    return None


def _cache_write(key: str, agent: str, response: str) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    payload = {"agent": agent, "model": SETTINGS["model"], "response": response, "created_at": time.time()}
    (CACHE_DIR / f"{key}.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _payload(messages: list[dict], schema: type[BaseModel], stream: bool) -> dict:
    return {
        "model": SETTINGS["model"],
        "messages": messages,
        "format": schema.model_json_schema(),
        "think": False,
        "stream": stream,
        "keep_alive": KEEP_ALIVE,
        "options": {**OPTIONS, "num_predict": NUM_PREDICT},
    }


def _log_stats(data: dict) -> None:
    if "eval_count" in data:
        log.info("ollama prompt_tokens=%s gen_tokens=%s gen_tps=%.1f done_reason=%s",
                 data.get("prompt_eval_count"), data["eval_count"],
                 data["eval_count"] / max(data.get("eval_duration", 0), 1) * 1e9, data.get("done_reason"))


def _post_chat(messages: list[dict], schema: type[BaseModel], on_token: TokenCallback | None = None) -> str:
    """One blocking call to Ollama /api/chat. Returns message.content (JSON text).

    With on_token: streamed (one JSON object per line), on_token(delta) for every non-empty delta,
    called from this worker thread. TIMEOUT_S is then the read timeout per chunk.
    """
    url = f"{SETTINGS['ollama']}/api/chat"
    timeout = (CONNECT_TIMEOUT_S, TIMEOUT_S)
    if on_token is None:
        resp = requests.post(url, json=_payload(messages, schema, False), timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        _log_stats(data)
        return data["message"]["content"]

    parts: list[str] = []
    resp = requests.post(url, json=_payload(messages, schema, True), timeout=timeout, stream=True)
    try:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line:
                continue
            chunk = json.loads(line)
            if chunk.get("error"):
                raise ValueError(f"ollama: {chunk['error']}")
            delta = (chunk.get("message") or {}).get("content", "")
            if delta:
                parts.append(delta)
                try:
                    on_token(delta)
                except Exception:  # a UI callback must never break the LLM call
                    log.exception("on_token callback failed")
            if chunk.get("done"):
                _log_stats(chunk)
                break
    finally:
        resp.close()
    return "".join(parts)


def _post_chat_limited(messages: list[dict], schema: type[BaseModel], on_token: TokenCallback | None) -> str:
    """_post_chat behind the MAX_CONCURRENT gate (see the speed notes at the top)."""
    with _SLOTS:
        if on_token is None:
            return _post_chat(messages, schema)
        return _post_chat(messages, schema, on_token)


async def ask_json(system: str, user: str, schema: type[T], *, agent: str, use_cache: bool = True,
                   on_token: TokenCallback | None = None) -> LLMResult[T]:
    """Ask the model for JSON matching `schema`. One retry on invalid JSON. Raises LLMError.

    on_token: optional callback for live streaming - called with every generated text delta
    (from a worker thread; the caller makes it thread-safe). Not called for cache hits.
    The retry attempt streams too; the full text is validated exactly as without streaming.
    """
    start = time.perf_counter()
    key = _cache_key(SETTINGS["model"], system, user, schema)

    if use_cache and (cached := _cache_read(key)) is not None:
        try:
            value = schema.model_validate_json(cached)
            seconds = time.perf_counter() - start
            log.info("agent=%s source=cache seconds=%.2f", agent, seconds)
            return LLMResult(value, "cache", seconds, agent)
        except ValidationError:
            log.warning("agent=%s stale cache entry ignored", agent)

    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    last_error = ""
    for attempt in (1, 2):
        try:
            text = await asyncio.to_thread(_post_chat_limited, messages, schema, on_token)
        except (requests.RequestException, KeyError, ValueError) as exc:
            log.error("agent=%s attempt=%d ollama error: %s", agent, attempt, exc)
            raise LLMError(f"Ollama niedostępna: {exc}") from exc
        try:
            value = schema.model_validate_json(text)
        except ValidationError as exc:
            last_error = str(exc)[:500]
            log.warning("agent=%s attempt=%d invalid JSON: %s", agent, attempt, last_error)
            messages = messages + [
                {"role": "assistant", "content": text},
                {"role": "user", "content": f"Odpowiedź nie pasuje do schematu: {last_error}. Popraw i zwróć tylko JSON."},
            ]
            continue
        _cache_write(key, agent, text)
        seconds = time.perf_counter() - start
        log.info("agent=%s source=ollama attempt=%d seconds=%.2f", agent, attempt, seconds)
        return LLMResult(value, "ollama", seconds, agent)

    raise LLMError(f"Niepoprawny JSON od modelu po 2 próbach ({agent}): {last_error}")


def is_available(timeout: float = 2.0) -> bool:
    """True if Ollama answers and the configured model is pulled."""
    try:
        tags = requests.get(f"{SETTINGS['ollama']}/api/tags", timeout=timeout).json()
    except (requests.RequestException, ValueError):
        return False
    names = {m.get("name") for m in tags.get("models", [])}
    return SETTINGS["model"] in names or f"{SETTINGS['model']}:latest" in names


async def warmup() -> None:
    """Load the model into memory before the demo (first call is slow)."""
    # same load-time options as real calls, otherwise Ollama reloads the model on the first call
    payload = {"model": SETTINGS["model"], "messages": [], "keep_alive": KEEP_ALIVE, "options": dict(OPTIONS)}
    await asyncio.to_thread(requests.post, f"{SETTINGS['ollama']}/api/chat", json=payload, timeout=(CONNECT_TIMEOUT_S, TIMEOUT_S))
