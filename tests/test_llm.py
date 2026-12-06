"""Tests for sedno.common.llm with a fake Ollama (no network)."""
import asyncio

import pytest
from pydantic import BaseModel

from sedno.common import llm


class Answer(BaseModel):
    text: str


@pytest.fixture(autouse=True)
def tmp_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "CACHE_DIR", tmp_path / "cache")


def fake_ollama(monkeypatch, replies):
    calls = []

    def _post(messages, schema):
        calls.append(messages)
        reply = replies[len(calls) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(llm, "_post_chat", _post)
    return calls


def test_valid_json_is_parsed_and_cached(monkeypatch):
    calls = fake_ollama(monkeypatch, ['{"text": "ok"}'])
    first = asyncio.run(llm.ask_json("sys", "user", Answer, agent="t"))
    second = asyncio.run(llm.ask_json("sys", "user", Answer, agent="t"))
    assert first.value.text == "ok" and first.source == "ollama"
    assert second.value.text == "ok" and second.source == "cache"
    assert len(calls) == 1


def test_invalid_json_retried_once_with_error_feedback(monkeypatch):
    calls = fake_ollama(monkeypatch, ['{"wrong": 1}', '{"text": "fixed"}'])
    result = asyncio.run(llm.ask_json("sys", "user", Answer, agent="t"))
    assert result.value.text == "fixed"
    assert len(calls) == 2
    assert "nie pasuje do schematu" in calls[1][-1]["content"]


def test_two_invalid_answers_raise_llm_error(monkeypatch):
    fake_ollama(monkeypatch, ['{"wrong": 1}', "not json"])
    with pytest.raises(llm.LLMError):
        asyncio.run(llm.ask_json("sys", "user", Answer, agent="t"))


def test_ollama_down_raises_llm_error(monkeypatch):
    fake_ollama(monkeypatch, [llm.requests.ConnectionError("refused")])
    with pytest.raises(llm.LLMError):
        asyncio.run(llm.ask_json("sys", "user", Answer, agent="t"))


def test_invalid_answer_is_not_cached(monkeypatch):
    fake_ollama(monkeypatch, ['{"wrong": 1}', '{"wrong": 2}', '{"text": "ok"}'])
    with pytest.raises(llm.LLMError):
        asyncio.run(llm.ask_json("sys", "user", Answer, agent="t"))
    assert asyncio.run(llm.ask_json("sys", "user", Answer, agent="t")).source == "ollama"


def test_parallel_calls(monkeypatch):
    fake_ollama(monkeypatch, ['{"text": "a"}', '{"text": "b"}'])

    async def both():
        return await asyncio.gather(
            llm.ask_json("s", "u1", Answer, agent="a"),
            llm.ask_json("s", "u2", Answer, agent="b"),
        )

    results = asyncio.run(both())
    assert sorted(r.value.text for r in results) == ["a", "b"]


# ---------- streaming, payload options, concurrency gate ----------
class FakeResponse:
    def __init__(self, lines=None, body=None):
        self.lines, self.body, self.closed = lines or [], body, False

    def raise_for_status(self):
        pass

    def iter_lines(self):
        yield from self.lines

    def json(self):
        return self.body

    def close(self):
        self.closed = True


def _stream_lines(deltas):
    import json as _json
    lines = [_json.dumps({"message": {"role": "assistant", "content": d}, "done": False}).encode() for d in deltas]
    lines.append(b"")  # keep-alive blank line is skipped
    lines.append(_json.dumps({"message": {"role": "assistant", "content": ""}, "done": True,
                              "eval_count": len(deltas), "eval_duration": 10**9}).encode())
    return lines


def test_streaming_delivers_deltas_in_order_and_caches(monkeypatch):
    deltas = ['{"te', 'xt": ', '"str', 'eam"}']
    posts = []

    def fake_post(url, json=None, timeout=None, stream=False):
        posts.append({"json": json, "stream": stream, "timeout": timeout})
        return FakeResponse(lines=_stream_lines(deltas))

    monkeypatch.setattr(llm.requests, "post", fake_post)
    got = []
    result = asyncio.run(llm.ask_json("sys", "user", Answer, agent="t", on_token=got.append))
    assert got == deltas
    assert result.value.text == "stream" and result.source == "ollama"
    assert posts[0]["stream"] is True and posts[0]["json"]["stream"] is True
    assert posts[0]["timeout"] == (llm.CONNECT_TIMEOUT_S, llm.TIMEOUT_S)
    # cached: second call does not hit Ollama and does not stream
    got.clear()
    again = asyncio.run(llm.ask_json("sys", "user", Answer, agent="t", on_token=got.append))
    assert again.source == "cache" and got == [] and len(posts) == 1


def test_streaming_invalid_then_valid_retries(monkeypatch):
    replies = [_stream_lines(['{"wrong": 1}']), _stream_lines(['{"text": "ok"}'])]
    monkeypatch.setattr(llm.requests, "post", lambda *a, **k: FakeResponse(lines=replies.pop(0)))
    got = []
    result = asyncio.run(llm.ask_json("sys", "user", Answer, agent="t", on_token=got.append))
    assert result.value.text == "ok" and got == ['{"wrong": 1}', '{"text": "ok"}']


def test_streaming_error_raises_llm_error(monkeypatch):
    def boom(*a, **k):
        raise llm.requests.ConnectionError("refused")

    monkeypatch.setattr(llm.requests, "post", boom)
    with pytest.raises(llm.LLMError):
        asyncio.run(llm.ask_json("sys", "user", Answer, agent="t", on_token=lambda d: None))


def test_failing_callback_does_not_break_call(monkeypatch):
    monkeypatch.setattr(llm.requests, "post", lambda *a, **k: FakeResponse(lines=_stream_lines(['{"text": "x"}'])))

    def bad(_):
        raise RuntimeError("ui gone")

    assert asyncio.run(llm.ask_json("sys", "user", Answer, agent="t", on_token=bad)).value.text == "x"


def test_payload_contains_speed_options(monkeypatch):
    posts = []

    def fake_post(url, json=None, timeout=None, stream=False):
        posts.append(json)
        return FakeResponse(body={"message": {"content": '{"text": "ok"}'}, "eval_count": 3, "eval_duration": 10**9})

    monkeypatch.setattr(llm.requests, "post", fake_post)
    assert asyncio.run(llm.ask_json("sys", "user", Answer, agent="t")).value.text == "ok"
    payload = posts[0]
    assert payload["stream"] is False and payload["think"] is False
    assert payload["options"]["num_predict"] == llm.NUM_PREDICT
    for key, value in llm.OPTIONS.items():
        assert payload["options"][key] == value


def test_concurrency_is_limited(monkeypatch):
    import threading
    import time as _time

    lock, state = threading.Lock(), {"now": 0, "max": 0}

    def slow_post(messages, schema):
        with lock:
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
        _time.sleep(0.05)
        with lock:
            state["now"] -= 1
        return '{"text": "x"}'

    monkeypatch.setattr(llm, "_post_chat", slow_post)

    async def many():
        return await asyncio.gather(*(llm.ask_json("s", f"u{i}", Answer, agent="a") for i in range(4)))

    assert len(asyncio.run(many())) == 4
    assert state["max"] == llm.MAX_CONCURRENT
