"""Talking to the operator and services in plain sentences (fake model, real HQ + database)."""
import asyncio

from acp.schema import TextContentBlock

from sedno.agents.operator import OperatorAgent
from sedno.common.llm import ROOT
from sedno.common.models import Typ, Wiadomosc
from sedno.hq.acp_server import HeadquartersAgent
from sedno.hq.db import Database
from sedno.hq.models import Priority, Role
from sedno.hq.service import Headquarters
from sedno.link.api import MemoryLink
from tests.test_hq_acp import FakeAir, LocalClient


class FakeModel:
    """Stands in for ask_json: proposal with a place, grounded answer."""
    async def __call__(self, system, user, schema, *, name="llm", model=None):
        if name == "operator":
            return {"priority": "czerwony", "services": ["PSP"], "reason": "Pożar.", "miejsce": "Tamka 12"}, 0.1
        if name == "operator_odpowiedz":
            assert "Tamka 12" in user  # the answer is built from the board, not invented
            return {"odpowiedz": "Do #1 (Tamka 12) jadą Straż i Pogotowie."}, 0.1
        return {"akcja": "nieznane", "zgloszenie": 0, "priorytet": "", "dodaj": [], "usun": []}, 0.1


def _setup(tmp_path):
    node, link = MemoryLink.pair()
    hq = Headquarters(Database(tmp_path / "hq.sqlite3"), link)
    hq.start()
    node.submit(Wiadomosc(Typ.ZGL, 1, 1, "tamka 12 pożar mieszkania 2 osoby w środku"))
    return hq


async def _say(agent, sid, text):
    await agent.prompt(session_id=sid, prompt=[TextContentBlock(type="text", text=text)])


def test_one_sentence_decision_board_and_question(tmp_path, ac_model):
    hq = _setup(tmp_path)

    async def scenario():
        air = FakeAir(Priority.RED)
        op = HeadquartersAgent(Role.OPER, LocalClient(hq, Role.OPER), OperatorAgent(FakeModel()))
        op.on_connect(air)
        sid = (await op.new_session(str(ROOT))).session_id
        await _say(op, sid, "pokaż kolejkę")
        assert "#1" in air.text() and "Do decyzji" in air.text()
        calls = [u for u in air.updates if getattr(u, "session_update", "") == "tool_call"
                 and getattr(u, "title", "") == "📋 kolejka()"]
        assert len(calls) == 1 and calls[0].kind == "fetch"
        results = [u for u in air.updates if getattr(u, "tool_call_id", None) == calls[0].tool_call_id
                   and getattr(u, "status", None) == "completed"]
        assert len(results) == 1 and "#1" in results[0].content[0].content.text
        await _say(op, sid, "/kolejka")
        assert len([u for u in air.updates if getattr(u, "session_update", "") == "tool_call"
                    and getattr(u, "title", "") == "📋 kolejka()"]) == 2
        await _say(op, sid, "1 czerwony straż i pogotowie")
        assert air.permissions and air.permissions[0][0].option_id == Priority.RED
        assert hq.queue(Role.PRM)[0]["priority"] == Priority.RED and hq.queue(Role.PSP)
        await _say(op, sid, "kto gdzie jedzie")
        assert "Tablica sytuacji" in air.text() and "Tamka 12" in air.text() and "🚑 Pogotowie" in air.text()
        await _say(op, sid, "co z pogotowiem?")
        assert "jadą Straż i Pogotowie" in air.text()

    asyncio.run(scenario())


def test_draft_edits_without_number_wait_for_approval(tmp_path, ac_model):
    hq = _setup(tmp_path)

    async def scenario():
        air = FakeAir(None, Priority.YELLOW)
        op = HeadquartersAgent(Role.OPER, LocalClient(hq, Role.OPER), OperatorAgent(FakeModel()))
        op.on_connect(air)
        sid = (await op.new_session(str(ROOT))).session_id
        await _say(op, sid, "otwórz 1")              # proposal -> consent dialog, operator cancels
        await _say(op, sid, "dodaj policję")
        await _say(op, sid, "bez straży")
        await _say(op, sid, "to żółte")
        assert len(air.permissions) == 1              # edits alone never open the dialog
        await _say(op, sid, "zatwierdź")
        assert air.permissions[1][0].option_id == Priority.YELLOW
        assert hq.queue(Role.POL) and not hq.queue(Role.PSP)

    asyncio.run(scenario())


def test_model_routes_free_form_queue_and_new_events(tmp_path, ac_model):
    hq = _setup(tmp_path)

    model_calls = []

    class RoutingModel(FakeModel):
        async def __call__(self, system, user, schema, *, name="llm", model=None):
            if name == "operator_intencja":
                model_calls.append(user)
                action = "nowe" if "nowe zdarzenia" in user else "kolejka"
                return {"akcja": action, "zgloszenie": 0, "priorytet": "", "dodaj": [],
                        "usun": [], "tresc": ""}, 0.1
            return await super().__call__(system, user, schema, name=name, model=model)

    async def scenario():
        air = FakeAir()
        operator = HeadquartersAgent(Role.OPER, LocalClient(hq, Role.OPER), OperatorAgent(RoutingModel()))
        operator.on_connect(air)
        sid = (await operator.new_session(str(ROOT))).session_id
        await _say(operator, sid, "Pokaż mi, jakie sprawy mamy teraz na liście.")
        # A queue request presents one current row, not the two historical events as well.
        assert air.text().count("#1") == 1
        assert any(getattr(u, "title", "") == "📋 kolejka()" for u in air.updates)
        await _say(operator, sid, "Czy są nowe zdarzenia?")
        assert "#1 · nowe zgłoszenie" in air.text()
        assert any(getattr(u, "title", "") == "🆕 nowe()" for u in air.updates)
        choices = [u for u in air.updates if getattr(u, "title", "") == "🤖 LLM wybiera narzędzie"
                   and getattr(u, "status", None) == "completed"]
        assert [u.content[0].content.text for u in choices] == ["kolejka", "nowe"]
        assert len(model_calls) == 2

    asyncio.run(scenario())


def test_model_cannot_rewrite_operator_reply(tmp_path, ac_model):
    hq = _setup(tmp_path)

    class ReplyModel(FakeModel):
        async def __call__(self, system, user, schema, *, name="llm", model=None):
            if name == "operator_intencja":
                return {"akcja": "odpowiedz", "zgloszenie": 1, "priorytet": "zielony",
                        "dodaj": ["PSP", "PRM"], "usun": [],
                        "tresc": "Karetka i straż będą za 5 minut"}, 0.1
            return await super().__call__(system, user, schema, name=name, model=model)

    async def scenario():
        air = FakeAir()
        operator = HeadquartersAgent(Role.OPER, LocalClient(hq, Role.OPER), OperatorAgent(ReplyModel()))
        operator.on_connect(air)
        sid = (await operator.new_session(str(ROOT))).session_id
        _, controller = operator.sessions[sid]
        seen = []

        async def capture(text, *, service=None):
            seen.append((text, service))

        controller.reply = capture
        await _say(operator, sid, "odpowiedz jako pogotowie: karetka za 12 minut")
        assert seen == [("karetka za 12 minut", Role.PRM)]

    asyncio.run(scenario())
