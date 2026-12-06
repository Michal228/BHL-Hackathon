"""ACP node tests: in-process (fake LLM) + one real subprocess over stdio (Ollama forced down)."""
import asyncio
import os
import sys
from types import SimpleNamespace

import pytest
from acp import PROTOCOL_VERSION, spawn_agent_process
from acp.schema import AllowedOutcome, DeniedOutcome, RequestPermissionResponse, TextContentBlock

from sedno.agents import shrink
from sedno.common.llm import REPO_ROOT
from sedno.node import acp_server, transport
from tests.test_shrink import ALL_OK, MIN_LOSES_WHEELCHAIR, TEKST, FakeLLM


class FakeConn:
    def __init__(self, allow=True):
        self.updates = []
        self.permission_asked = 0
        self.allow = allow

    async def session_update(self, session_id, update, **kw):
        self.updates.append(update)

    async def request_permission(self, session_id, tool_call, options, **kw):
        self.permission_asked += 1
        outcome = AllowedOutcome(option_id="send") if self.allow else DeniedOutcome()
        return RequestPermissionResponse(outcome=outcome)

    def texts(self):
        return "".join(u.content.text for u in self.updates if getattr(u, "session_update", "") == "agent_message_chunk")

    def tool_titles(self):
        return [u.title for u in self.updates if getattr(u, "title", None)]


@pytest.fixture
def node(tmp_path, monkeypatch):
    monkeypatch.setattr(acp_server, "NR_FILE", tmp_path / "nr.txt")
    monkeypatch.setattr(shrink, "RESULTS_FILE", tmp_path / "wyniki.jsonl")
    link = transport.OutboxLink(tmp_path / "outbox.jsonl")

    def make(allow=True, porownania=(MIN_LOSES_WHEELCHAIR,)):
        monkeypatch.setattr(shrink.llm, "ask_json", FakeLLM(list(porownania)))
        agent = acp_server.NodeAgent(link=link)
        conn = FakeConn(allow)
        agent.on_connect(conn)
        return agent, conn, link

    return make


def prompt(agent, text):
    return asyncio.run(agent.prompt("s1", [TextContentBlock(text=text)]))


def test_call_shows_agent_steps_table_card_and_sends_after_consent(node):
    agent, conn, link = node()
    assert prompt(agent, TEKST).stop_reason == "end_turn"
    titles = " | ".join(conn.tool_titles())
    assert "Skracacz" in titles and "fakty" in titles and "porównanie" in titles and "Kompresja" in titles
    assert "minimalny ✗" in titles
    out = conn.texts()
    assert "| fakt z oryginału |" in out and "📡 LoRa SF12" in out and "„minimalny”" in out
    assert conn.permission_asked == 1 and "📡 Wysłano" in out
    assert link.path.read_text(encoding="utf-8").count("\n") == 1


def test_nothing_sent_without_consent(node):
    agent, conn, link = node(allow=False)
    prompt(agent, TEKST)
    assert "Anulowano" in conn.texts()
    assert not link.path.exists()


def test_replies_show_up_as_new_block_once(node):
    agent, conn, _ = node()
    agent._on_receive(SimpleNamespace(sluzba=2, tekst="karetka 12 min"))
    prompt(agent, "/statystyki")
    assert "🆕" in conn.texts() and "🚑 Pogotowie: karetka 12 min" in conn.texts()
    conn.updates.clear()
    prompt(agent, "/nowe")
    assert "Brak nowych" in conn.texts()
    conn.updates.clear()
    prompt(agent, "/odpowiedzi")
    assert "karetka 12 min" in conn.texts()


class RecordingClient:
    def __init__(self):
        self.updates = []

    async def session_update(self, session_id, update, **kw):
        self.updates.append(update)

    async def request_permission(self, session_id, tool_call, options, **kw):
        return RequestPermissionResponse(outcome=AllowedOutcome(option_id="send"))


def test_real_process_over_stdio_with_ollama_down(tmp_path):
    """Spawns the server like Air does. Proves stdout is clean JSON-RPC and the original is sent (N2)."""
    client = RecordingClient()
    env = {**os.environ, "OLLAMA_URL": "http://127.0.0.1:9", "PYTHONPATH": str(REPO_ROOT)}

    async def scenario():
        async with spawn_agent_process(client, sys.executable, "-m", "sedno.node.acp_server",
                                       env=env, cwd=str(REPO_ROOT)) as (conn, _proc):
            init = await asyncio.wait_for(conn.initialize(protocol_version=PROTOCOL_VERSION), 20)
            session = await conn.new_session(cwd=str(tmp_path))
            resp = await asyncio.wait_for(
                conn.prompt(session_id=session.session_id, prompt=[TextContentBlock(text="pożar Solec 5")]), 30)
            return init, resp

    init, resp = asyncio.run(scenario())
    assert init.protocol_version == PROTOCOL_VERSION and resp.stop_reason == "end_turn"
    text = "".join(u.content.text for u in client.updates if getattr(u, "session_update", "") == "agent_message_chunk")
    assert "Wysłano oryginał" in text and "📡 Wysłano" in text
