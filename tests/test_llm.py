import asyncio
import json

import httpx
import pytest

from sedno.common import llm


def _install(handler, monkeypatch, tmp_path):
    monkeypatch.setattr(llm, "VAR", tmp_path)
    monkeypatch.setattr(llm, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(llm, "_client_loop", None)


def test_ask_json_sends_schema_and_parses(monkeypatch, tmp_path):
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        return httpx.Response(200, json={"message": {"content": '{"fakty": ["a"]}'}})

    _install(handler, monkeypatch, tmp_path)
    schema = {"type": "object", "properties": {"fakty": {"type": "array"}}}
    data, dt = asyncio.run(llm.ask_json("sys", "usr", schema, name="t"))
    assert data == {"fakty": ["a"]}
    assert dt >= 0
    assert seen["format"] == schema and seen["think"] is False
    assert seen["options"]["temperature"] == 0 and seen["options"]["seed"] == 0
    assert (tmp_path / "llm" / "calls.jsonl").exists()


def test_ask_json_retries_bad_json_once(monkeypatch, tmp_path):
    calls = []

    def handler(req):
        calls.append(1)
        body = "nie json" if len(calls) == 1 else '{"ok": true}'
        return httpx.Response(200, json={"message": {"content": body}})

    _install(handler, monkeypatch, tmp_path)
    data, _ = asyncio.run(llm.ask_json("s", "u", {}, name="t"))
    assert data == {"ok": True} and len(calls) == 2


def test_ask_json_raises_when_down(monkeypatch, tmp_path):
    def handler(req):
        raise httpx.ConnectError("refused")

    _install(handler, monkeypatch, tmp_path)
    with pytest.raises(llm.LLMError):
        asyncio.run(llm.ask_json("s", "u", {}, name="t"))
