"""Air turns with test models and the actual ACP message types."""

import asyncio
import json
import os
import socket
import sys
from contextlib import AsyncExitStack
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import yaml
import pytest
from acp import spawn_agent_process
from acp.schema import (AllowedOutcome, ClientCapabilities, ClientSessionCapabilities, DeniedOutcome,
                        NoticeCapabilities, RequestPermissionResponse, TextContentBlock)

from sedno.agents.operator import OperatorAgent
from sedno.agents.shrink import WynikSkrotu
from sedno.common.llm import LLMError, ROOT, config
from sedno.common.models import Typ, Wiadomosc
from sedno.hq.acp_server import HeadquartersAgent
from sedno.hq.api import HeadquartersServer
from sedno.hq.db import Database
from sedno.hq.models import Priority, Role
from sedno.hq.service import Headquarters
from sedno.link.api import MemoryLink
from sedno.link.udp import UdpLink
from sedno.sim.eter import EtherServer
from scripts.gen_acp_json import generate


class FakeAir:
    def __init__(self, *choices):
        self.choices = iter(choices)
        self.permissions = []
        self.updates = []

    async def session_update(self, session_id, update, **kwargs):
        self.updates.append(update)

    async def request_permission(self, session_id, tool_call, options, **kwargs):
        self.permissions.append(options)
        choice = next(self.choices)
        outcome = AllowedOutcome(option_id=choice) if choice else DeniedOutcome(outcome="cancelled")
        return RequestPermissionResponse(outcome=outcome)

    def text(self):
        return "".join(getattr(getattr(item, "content", None), "text", "") for item in self.updates)


class LocalClient:
    def __init__(self, hq, role):
        self.hq, self.role = hq, role

    async def request(self, action, **kwargs):
        if action == "reply":
            action = "send_reply"
        return getattr(self.hq, action)(self.role, **kwargs)


async def turn(agent, sid, text):
    result = await agent.prompt(session_id=sid, prompt=[TextContentBlock(type="text", text=text)])
    assert result.stop_reason == "end_turn"


def test_approval_edits_and_reply_cancellation(tmp_path, ac_model):
    node, link = MemoryLink.pair()
    hq = Headquarters(Database(tmp_path / "hq.sqlite3"), link)
    hq.start()
    seen = []
    node.on_receive(seen.append)
    node.submit(Wiadomosc(Typ.ZGL, 1, 1, "Tamka 12"))

    async def suggest(*args, **kwargs):
        return {"priority": Priority.RED, "services": [Role.PRM], "reason": "Pilne."}, 0.1

    async def shorten(text, on_event):
        await on_event({"krok": "skracacz", "faza": "start"})
        await on_event({"krok": "skracacz", "faza": "koniec", "warianty": {"krotki": "Pomoc w drodze"}})
        return WynikSkrotu(text, "Pomoc w drodze", "krotki", [], {}, {}, 1, {})

    import sedno.hq.acp_server as acp_server

    acp_server.skroc = shorten  # the operator's reply goes through the (fake) Skracacz

    async def scenario():
        air = FakeAir(None, Priority.GREEN, "cancel", "send")
        operator = HeadquartersAgent(Role.OPER, LocalClient(hq, Role.OPER), OperatorAgent(suggest))
        operator.on_connect(air)
        sid = (await operator.new_session(str(ROOT))).session_id
        await turn(operator, sid, "/zgloszenie 1")
        assert air.permissions[0][0].option_id == Priority.RED
        assert hq.queue(Role.PRM) == []
        await turn(operator, sid, "dodaj policję")
        await turn(operator, sid, "to zielone")
        await turn(operator, sid, "/zatwierdz")
        assert air.permissions[1][0].option_id == Priority.GREEN
        assert hq.queue(Role.POL)[0]["priority"] == Priority.GREEN
        assert hq.queue(Role.PSP) == []
        assert "Agent Operatora" in " ".join(getattr(item, "title", "") or "" for item in air.updates)
        await turn(operator, sid, "odpowiedz: Pomoc jest w drodze")   # consent cancelled
        assert seen == []
        await turn(operator, sid, "odpowiedz jako policja: Pomoc jest w drodze")
        assert len(seen) == 1 and seen[0].tekst == "Pomoc w drodze" and seen[0].sluzba.name == "POL"
        assert "dostarczona" in air.text()

    try:
        asyncio.run(scenario())
    finally:
        acp_server.skroc = __import__("sedno.agents.shrink", fromlist=["skroc"]).skroc


def test_operator_can_dispatch_without_model(tmp_path, ac_model):
    node, link = MemoryLink.pair()
    hq = Headquarters(Database(tmp_path / "hq.sqlite3"), link)
    hq.start()
    node.submit(Wiadomosc(Typ.ZGL, 1, 1, "Tamka 12"))

    async def unavailable(*args, **kwargs):
        raise LLMError("Offline")

    async def scenario():
        air = FakeAir(Priority.YELLOW)
        operator = HeadquartersAgent(Role.OPER, LocalClient(hq, Role.OPER), OperatorAgent(unavailable))
        operator.on_connect(air)
        sid = (await operator.new_session(str(ROOT))).session_id
        await turn(operator, sid, "/zgloszenie 1")
        assert not air.permissions
        await turn(operator, sid, "/sluzby PSP")
        await turn(operator, sid, "/priorytet 1 żółty")
        assert hq.queue(Role.PSP)[0]["priority"] == Priority.YELLOW

    asyncio.run(scenario())


def test_new_case_is_pushed_without_prompt(tmp_path, ac_model):
    node, link = MemoryLink.pair()
    hq = Headquarters(Database(tmp_path / "hq.sqlite3"), link)
    hq.start()

    async def scenario():
        air = FakeAir()
        operator = HeadquartersAgent(Role.OPER, LocalClient(hq, Role.OPER), OperatorAgent())
        operator.on_connect(air)
        await operator.initialize(1, client_capabilities=ClientCapabilities(
            session=ClientSessionCapabilities(notices=NoticeCapabilities())))
        sid = (await operator.new_session(str(ROOT))).session_id
        await asyncio.sleep(0.05)  # let the watcher establish its cursor
        node.submit(Wiadomosc(Typ.ZGL, 1, 21, "Tamka 12, autobus w wodzie"))
        async with asyncio.timeout(3):
            while not any(getattr(u, "session_update", "") == "notice" for u in air.updates):
                await asyncio.sleep(0.02)
        notices = [u for u in air.updates if getattr(u, "session_update", "") == "notice"]
        assert len(notices) == 1
        assert "Tamka 12" in notices[0].description
        await turn(operator, sid, "/nowe")
        assert "#1 · nowe zgłoszenie" in air.text()  # event remains available to the next turn

    asyncio.run(scenario())


def test_air_configuration_and_stdio():
    agents = json.loads(json.dumps(generate(Path(sys.executable))))["agent_servers"]
    assert set(agents) == {"SEDNO Węzeł", "SEDNO Dyspozytor"}
    assert agents["SEDNO Węzeł"]["args"] == ["-m", "sedno.hq.node_launcher"]
    assert agents["SEDNO Dyspozytor"]["args"] == ["-m", "sedno.hq.air_launcher"]
    # Process startup and JSON-RPC are exercised with isolated ports below.


class DemoOllama(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        # Exercise the existing fallback to the original for node and service.
        if "priority" not in body["format"]["properties"]:
            self.send_error(503)
            return
        suggestion = {"priority": Priority.RED, "services": [Role.PRM, Role.PSP], "reason": "Pilne."}
        payload = json.dumps({"message": {"content": json.dumps(suggestion)}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format, *args):
        pass


@pytest.mark.parametrize("mode", ["dobry", "lora"])
def test_generated_node_launcher_and_hq_acp_round_trip(tmp_path, ac_model, monkeypatch, mode):
    with EtherServer(node_port=0, hq_port=0, http_port=0, mode=mode, seed=3,
                     log_path=tmp_path / "ether.jsonl") as ether:
        with UdpLink(ether.udp_ports[1]) as link, ThreadingHTTPServer(("127.0.0.1", 0), DemoOllama) as ollama:
            hq = Headquarters(Database(tmp_path / "hq.sqlite3"), link)
            hq.start()
            assert link.wait_ready()
            with HeadquartersServer(("127.0.0.1", 0), hq) as server:
                config_path = tmp_path / "config.yaml"
                config_path.write_text(yaml.safe_dump({
                    **config(),
                    "ollama": f"http://127.0.0.1:{ollama.server_port}",
                    "ac_model": str(ac_model),
                    "ac_model_sha": sha256(ac_model.read_bytes()).hexdigest(),
                    "sztab_api": f"127.0.0.1:{server.server_port}",
                    "eter": {"port_wezel": ether.udp_ports[0], "port_sztab": ether.udp_ports[1]},
                }), encoding="utf-8")
                monkeypatch.setenv("SEDNO_CONFIG", str(config_path))
                monkeypatch.setenv("SEDNO_VAR", str(tmp_path))
                monkeypatch.delenv("SEDNO_OLLAMA", raising=False)
                agents = generate(Path(sys.executable))["agent_servers"]
                threads = [Thread(target=service.serve_forever) for service in (server, ollama)]
                for thread in threads:
                    thread.start()

                async def scenario():
                    async with AsyncExitStack() as stack:
                        async def connect(name, *choices):
                            air = FakeAir(*choices)
                            entry = agents[name]
                            conn, _ = await stack.enter_async_context(spawn_agent_process(
                                air, entry["command"], *entry["args"], cwd=str(ROOT),
                                env={**os.environ, **entry["env"]},
                            ))
                            await asyncio.wait_for(conn.initialize(protocol_version=1), timeout=12)
                            session = await asyncio.wait_for(conn.new_session(cwd=str(ROOT), mcp_servers=[]), timeout=12)
                            return air, conn, session.session_id

                        async def send(session, text):
                            air, conn, sid = session
                            await asyncio.wait_for(turn(conn, sid, text), timeout=20)
                            return air.text()

                        node = await connect("SEDNO Węzeł", "wyslij")
                        # This fixture already runs ether and HQ; exercise the ACP
                        # server directly rather than starting duplicate services.
                        agents["SEDNO Dyspozytor"]["args"] = ["-m", "sedno.hq.acp_server"]
                        operator = await connect("SEDNO Dyspozytor", Priority.YELLOW, "send")
                        assert "Wysłano zgłoszenie" in await send(node, "Przykładowe zgłoszenie na Tamce 12")
                        async with asyncio.timeout(15):
                            while not hq.queue(Role.OPER):
                                await asyncio.sleep(0.05)
                        assert "Zatwierdzono #1" in await send(operator, "/zgloszenie 1")
                        assert "Żółty" in await send(operator, "pokaż kolejkę")
                        reply = "Załoga jest w drodze"
                        await send(operator, f"odpowiedz: {reply}")
                        async with asyncio.timeout(15):
                            while hq.detail(Role.PRM, 1)["replies"][0]["status"] != "delivered":
                                await asyncio.sleep(0.05)
                        assert reply in await send(node, "/odpowiedzi")

                try:
                    asyncio.run(scenario())
                finally:
                    server.shutdown()
                    ollama.shutdown()
                    for thread in threads:
                        thread.join()


def test_two_air_entries_bootstrap_and_push(tmp_path, ac_model, monkeypatch):
    def unused_port(kind):
        with socket.socket(socket.AF_INET, kind) as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    node_port, hq_port = unused_port(socket.SOCK_DGRAM), unused_port(socket.SOCK_DGRAM)
    mode_port, api_port = unused_port(socket.SOCK_STREAM), unused_port(socket.SOCK_STREAM)
    with ThreadingHTTPServer(("127.0.0.1", 0), DemoOllama) as ollama:
        config_path = tmp_path / "config.yaml"
        config_path.write_text(yaml.safe_dump({
            **config(), "ollama": f"http://127.0.0.1:{ollama.server_port}",
            "ac_model": str(ac_model), "ac_model_sha": sha256(ac_model.read_bytes()).hexdigest(),
            "sztab_api": f"127.0.0.1:{api_port}",
            "eter": {"port_wezel": node_port, "port_sztab": hq_port, "http": mode_port, "tryb": "dobry"},
        }), encoding="utf-8")
        monkeypatch.setenv("SEDNO_CONFIG", str(config_path))
        monkeypatch.setenv("SEDNO_VAR", str(tmp_path))
        agents = generate(Path(sys.executable))["agent_servers"]
        thread = Thread(target=ollama.serve_forever)
        thread.start()

        async def scenario():
            async with AsyncExitStack() as stack:
                async def connect(name, *choices):
                    air = FakeAir(*choices)
                    entry = agents[name]
                    conn, _ = await stack.enter_async_context(spawn_agent_process(
                        air, entry["command"], *entry["args"], cwd=str(ROOT),
                        env={**os.environ, **entry["env"]},
                    ))
                    await asyncio.wait_for(conn.initialize(
                        protocol_version=1, client_capabilities=ClientCapabilities(
                            session=ClientSessionCapabilities(notices=NoticeCapabilities()))), timeout=12)
                    session = await asyncio.wait_for(conn.new_session(cwd=str(ROOT), mcp_servers=[]), timeout=12)
                    return air, conn, session.session_id

                operator = await connect("SEDNO Dyspozytor", Priority.RED, "send")
                node = await connect("SEDNO Węzeł", "wyslij")
                await asyncio.wait_for(turn(node[1], node[2], "Autobus w wodzie, Tamka 12"), timeout=20)
                async with asyncio.timeout(5):
                    while not any(getattr(u, "session_update", "") == "notice" for u in operator[0].updates):
                        await asyncio.sleep(0.05)
                assert "Autobus w wodzie" in operator[0].updates[-1].description
                await asyncio.wait_for(turn(operator[1], operator[2], "/zgloszenie 1"), timeout=20)
                await asyncio.wait_for(turn(operator[1], operator[2], "odpowiedz: Karetka za 12 minut"), timeout=20)
                async with asyncio.timeout(5):
                    while not any(getattr(u, "session_update", "") == "notice" for u in node[0].updates):
                        await asyncio.sleep(0.05)
                assert "Karetka za 12 minut" in next(
                    u.description for u in node[0].updates if getattr(u, "session_update", "") == "notice")

        try:
            asyncio.run(scenario())
        finally:
            ollama.shutdown()
            thread.join()
