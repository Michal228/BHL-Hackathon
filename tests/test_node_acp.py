"""Real ACP over stdio: spawn the node process and talk JSON-RPC to it.

The protocol test needs no LLM. The full call test needs Ollama with the configured model.
"""
import asyncio
import os
import sys

import httpx
import pytest
from acp import spawn_agent_process
from acp.schema import (AllowedOutcome, ClientCapabilities, ClientSessionCapabilities, NoticeCapabilities,
                        RequestPermissionResponse, TextContentBlock)

from sedno.common.llm import ROOT, config
from sedno.common.models import Sluzba, Typ, Wiadomosc
from sedno.node.acp_server import NodeAgent, _powtorzone_wezwanie, _usun_powtorzone_wezwanie_w_adresie
from sedno.link.api import MemoryLink


class FakeAir:
    def __init__(self, allow=True):
        self.updates, self.permissions, self.allow = [], [], allow

    async def session_update(self, session_id, update, **kw):
        self.updates.append(update)

    async def request_permission(self, session_id, tool_call, options, **kw):
        self.permissions.append((tool_call, options))
        opt = "wyslij" if self.allow else "nie_wysylaj"
        return RequestPermissionResponse(outcome=AllowedOutcome(outcome="selected", option_id=opt))

    def text(self):
        return "".join(getattr(getattr(u, "content", None), "text", "") for u in self.updates)

    def tools(self):
        return [u for u in self.updates if getattr(u, "session_update", "") in ("tool_call", "tool_call_update")]


async def _session(client, tmp_path, *prompts):
    env = {**os.environ, "SEDNO_VAR": str(tmp_path), "PYTHONPATH": str(ROOT)}
    async with spawn_agent_process(client, sys.executable, "-m", "sedno.node.acp_server",
                                   env=env, cwd=str(ROOT)) as (conn, proc):
        await conn.initialize(protocol_version=1)
        s = await conn.new_session(cwd=str(ROOT), mcp_servers=[])
        for p in prompts:
            r = await conn.prompt(session_id=s.session_id, prompt=[TextContentBlock(type="text", text=p)])
            assert r.stop_reason == "end_turn"
        await asyncio.sleep(0.1)


def test_protocol_and_commands(tmp_path):
    air = FakeAir()
    asyncio.run(_session(air, tmp_path, "/statystyki", "/nowe", "/odpowiedzi"))
    t = air.text()
    assert "Nie wysłano jeszcze" in t and "Nic nowego" in t and "Brak odpowiedzi" in t
    assert any(getattr(u, "session_update", "") == "available_commands_update" for u in air.updates)


def test_full_call_replaces_address_answer():
    before = "Uwaga zglaszam pali sie strta przy jakies tam ulicy chyba kwadratowej 5"
    corrected = "Uwaga zglaszam pali sie strta przy jakies tam ulicy kwadratowej 5 tak tak kwadratowej 5"
    assert _powtorzone_wezwanie(before, corrected)
    assert not _powtorzone_wezwanie(before, "Kwadratowej 5")


def test_repeated_full_call_in_address_is_replaced():
    before = "Uwaga zglaszam pali sie strta przy jakies tam ulicy chyba kwadratowej 5."
    corrected = "Uwaga zglaszam pali sie strta przy jakies tam ulicy kwadratowej 5 tak tak kwadratowej 5"
    assert _usun_powtorzone_wezwanie_w_adresie(f"{before} Adres: {corrected}") == corrected
    assert _usun_powtorzone_wezwanie_w_adresie(f"{before} Adres: Kwadratowej 5") == f"{before} Adres: Kwadratowej 5"


def test_corrected_full_call_is_not_appended_as_address(tmp_path, monkeypatch):
    import sedno.node.acp_server as node_module

    link, _ = MemoryLink.pair()
    monkeypatch.setattr(node_module, "make_link", lambda _: link)
    monkeypatch.setattr(node_module, "NODE_DIR", tmp_path)
    before = "Uwaga zglaszam pali sie strta przy jakies tam ulicy chyba kwadratowej 5"
    corrected = "Uwaga zglaszam pali sie strta przy jakies tam ulicy kwadratowej 5 tak tak kwadratowej 5"

    async def scenario():
        agent = NodeAgent()
        agent.on_connect(FakeAir())
        sid = (await agent.new_session(str(ROOT))).session_id
        agent.oczekujace[sid] = {"tekst": before, "brakuje": ["adres"]}
        seen = []

        async def capture(session_id, text, wymus=False):
            seen.append(text)

        agent._wezwanie = capture
        await agent.prompt(sid, [TextContentBlock(type="text", text=corrected)])
        assert seen == [corrected]

    asyncio.run(scenario())


def test_reply_is_pushed_without_prompt(tmp_path, ac_model, monkeypatch):
    import sedno.node.acp_server as node_module

    link, other = MemoryLink.pair()
    monkeypatch.setattr(node_module, "make_link", lambda _: link)
    monkeypatch.setattr(node_module, "NODE_DIR", tmp_path)

    async def scenario():
        air = FakeAir()
        agent = NodeAgent()
        agent.on_connect(air)
        await agent.initialize(1, client_capabilities=ClientCapabilities(
            session=ClientSessionCapabilities(notices=NoticeCapabilities())))
        sid = (await agent.new_session(str(ROOT))).session_id
        other.submit(Wiadomosc(Typ.ODP, 1, 7, "Karetka za 12 minut", Sluzba.PRM))
        async with asyncio.timeout(2):
            while not any(getattr(u, "session_update", "") == "notice" for u in air.updates):
                await asyncio.sleep(0.01)
        notice = next(u for u in air.updates if getattr(u, "session_update", "") == "notice")
        assert "Karetka za 12 minut" in notice.description
        await agent.prompt(sid, [TextContentBlock(type="text", text="/odpowiedzi")])
        assert "Karetka za 12 minut" in air.text()

    asyncio.run(scenario())


def _model_ready():
    try:
        tags = httpx.get(config()["ollama"] + "/api/tags", timeout=2).json()
        return any(m["name"] == config()["model"] for m in tags.get("models", []))
    except Exception:
        return False


@pytest.mark.skipif(not _model_ready(), reason="Ollama z modelem niedostępna")
def test_full_call_with_real_model(tmp_path):
    air = FakeAir(allow=True)
    asyncio.run(_session(air, tmp_path,
                         "pomocy jesteśmy na Tamce 12 autobus wjechał do wody jest tam kobieta w ciąży"))
    titles = [u.title for u in air.tools() if u.title]
    assert any("Skracacz" in x for x in titles) and any("fakty" in x for x in titles)
    assert any("Porównanie" in x or "porównanie" in x for x in titles)
    assert air.permissions, "send must ask for permission (N6)"
    assert "📡 Wysłano" in air.text()
    assert (tmp_path / "node" / "wyniki.jsonl").exists()


@pytest.mark.skipif(not _model_ready(), reason="Ollama z modelem niedostępna")
def test_call_without_address_is_blocked_until_answered(tmp_path):
    """User report: 'złamałem nogę' (no address) went out without asking for anything."""
    air = FakeAir(allow=True)
    asyncio.run(_session(air, tmp_path, "złamałem nogę"))
    assert not air.permissions, "a call without an address must not reach the consent dialog"
    assert "Nie można wysłać" in air.text()

    air2 = FakeAir(allow=True)
    asyncio.run(_session(air2, tmp_path / "b", "złamałem nogę", "Hoża 8, drugie piętro"))
    assert air2.permissions, "after the address is given, the call can be sent"
    assert "📡 Wysłano" in air2.text()


@pytest.mark.skipif(not _model_ready(), reason="Ollama z modelem niedostępna")
def test_override_without_address(tmp_path):
    air = FakeAir(allow=True)
    asyncio.run(_session(air, tmp_path, "złamałem nogę", "/bez_adresu"))
    assert air.permissions and "📡 Wysłano" in air.text()
    assert (tmp_path / "node" / "decyzje.jsonl").exists()
