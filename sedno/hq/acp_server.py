"""SEDNO Operator: the single headquarters agent in JetBrains Air (ACP over stdio).

One operator manages everything: the queue, the agent's proposal (priority + services), approval,
the situation board, and replies to the help point on behalf of the assigned service. Straż,
Pogotowie and Policja are assignment targets, not separate agents. Plain sentences work
("3 czerwony straż i pogotowie", "kto gdzie jedzie", "odpowiedz: karetka za 10 minut");
slash commands remain as shortcuts.
"""

import asyncio
import logging
from dataclasses import dataclass, replace
from itertools import count
from uuid import uuid4

from acp import PROTOCOL_VERSION, InitializeResponse, NewSessionResponse, PromptResponse, run_agent
from acp.schema import (
    AgentCapabilities, AgentMessageChunk, AvailableCommand, AvailableCommandsUpdate, ContentToolCallContent,
    Implementation, PermissionOption, SessionUpdateNotice, TextContentBlock, ToolCallProgress, ToolCallStart,
    ToolCallUpdate,
)
from acp.stdio import stdio_streams

from sedno.agents.operator import OperatorAgent
from sedno.agents.shrink import skroc, slowa
from sedno.common import codec
from sedno.common.llm import LLMError
from sedno.common.models import Sluzba, Typ, Wiadomosc
from sedno.common.stats import karta, staty

from .client import HeadquartersClient
from .models import HQError, Priority, Role
from .presentation import (
    COLORS, NAMES, STATUSES, board_context, board_text, detail_text, event_text, parse_priority, parse_service,
    queue_text, quote, services_text,
)
from .rozmowa import policz, rozpoznaj, z_modelu
from .settings import api_address, configure_codec

LOG = logging.getLogger(__name__)


def _text(text):
    return TextContentBlock(type="text", text=text)


def _content(text):
    return [ContentToolCallContent(type="content", content=_text(text))]


class Chat:
    def __init__(self, connection, session_id):
        self.connection = connection
        self.session_id = session_id
        self.cursor = 0
        self.watch_cursor = 0
        self.case_id = None
        self.lock = asyncio.Lock()
        self.turn = None
        self.ids = count(1)
        self.notices_supported = False
        self.announced_cases = set()

    async def update(self, update):
        await self.connection.session_update(session_id=self.session_id, update=update)

    async def say(self, text):
        await self.update(AgentMessageChunk(session_update="agent_message_chunk", content=_text(text + "\n\n")))

    async def notify(self, title, description):
        """Push outside a prompt when the client supports notices; keep a message fallback."""
        if self.notices_supported:
            await self.update(SessionUpdateNotice(severity="info", title=title, description=description))
        else:
            await self.say(f"{title}\n\n{description}")

    async def start_tool(self, title, *, kind="think"):
        tool_id = f"t{next(self.ids)}"
        await self.update(ToolCallStart(
            session_update="tool_call", tool_call_id=tool_id, title=title, kind=kind, status="in_progress",
        ))
        return tool_id

    async def finish_tool(self, tool_id, title, text, *, ok=True):
        await self.update(ToolCallProgress(
            session_update="tool_call_update", tool_call_id=tool_id, title=title,
            status="completed" if ok else "failed", content=_content(text) if text else None,
        ))

    async def call_api(self, client, action, title, render, *, kind="fetch", **params):
        """Show a headquarters API operation as an ACP tool call in Air."""
        tool_id = await self.start_tool(title, kind=kind)
        try:
            result = await client.request(action, **params)
            body = render(result)
        except (Exception, asyncio.CancelledError) as exc:
            await self.finish_tool(tool_id, title, str(exc), ok=False)
            raise
        await self.finish_tool(tool_id, title, body)
        return result

    async def permission(self, title, text, choices):
        tool_id = f"t{next(self.ids)}"
        await self.update(ToolCallStart(session_update="tool_call", tool_call_id=tool_id,
                                        title=title, kind="other", status="pending", content=_content(text)))
        options = [PermissionOption(option_id=option, name=name, kind="allow_once") for option, name in choices]
        options.append(PermissionOption(option_id="cancel", name="Anuluj", kind="reject_once"))
        try:
            response = await self.connection.request_permission(
                session_id=self.session_id, options=options,
                tool_call=ToolCallUpdate(tool_call_id=tool_id, title=title, status="pending", content=_content(text)),
            )
        except asyncio.CancelledError:
            await self.finish_tool(tool_id, title, "Anulowano.", ok=False)
            raise
        outcome = response.outcome
        option = getattr(outcome, "option_id", None) if outcome.outcome == "selected" else None
        selected = next((name for value, name in choices if value == option), None)
        await self.finish_tool(tool_id, title, selected or "Anulowano.", ok=selected is not None)
        return option if selected is not None else None


OPERATOR_COMMANDS = {
    "odpowiedz": "Odpowiedz węzłowi w imieniu przydzielonej służby: /odpowiedz <tekst>",
    "priorytet": "Ustaw sugerowany kolor: /priorytet <id> <kolor>",
    "sluzby": "Wybierz służby: /sluzby <PSP|PRM|POL> ...",
    "zatwierdz": "Otwórz okno zatwierdzenia bieżącego przydziału",
}


@dataclass
class DecisionDraft:
    case_id: int
    revision: int
    priority: Priority | None
    services: list[Role]
    proposal_id: int | None


class OperatorChat:
    def __init__(self, chat, client, agent):
        self.chat, self.client, self.agent = chat, client, agent
        self.draft = None

    async def open(self, case, *, auto_approve=True):
        await self.chat.say(detail_text(case))
        proposal = case["proposal"]
        if case["priority"] is None and proposal is None:
            proposal = await self._suggest(case)
        current = case if case["priority"] else proposal or case
        self.draft = DecisionDraft(case["id"], case["revision"], current["priority"],
                                   list(current["services"]), proposal["id"] if proposal and not case["priority"] else None)
        if not case["priority"] and proposal:
            await self.chat.say(f"**Propozycja** · {COLORS[proposal['priority']]} · "
                                f"{services_text(proposal['services'])}\n\n{proposal['reason']}")
            if auto_approve:
                await self.approve()
            else:
                await self.chat.say("Możesz zmienić propozycję zwykłym zdaniem (np. „dodaj policję”, „to żółte”) "
                                    "albo napisać „zatwierdź”.")

    async def _suggest(self, case):
        tool = await self.chat.start_tool("🤖 Agent Operatora")
        try:
            proposal, elapsed = await self.agent.propose(case["text"])
            proposal = await self.client.request("propose", case_id=case["id"], **proposal)
            # the board shows "where" from now on; the propose response does not carry the place
        except LLMError:
            await self.chat.finish_tool(
                tool, "🤖 Agent Operatora", "Propozycja niedostępna.", ok=False,
            )
            await self.chat.say("Wybierz służby poleceniem /sluzby i kolor poleceniem /priorytet.")
            return None
        except (HQError, asyncio.CancelledError):
            await self.chat.finish_tool(tool, "🤖 Agent Operatora", "Przerwano propozycję.", ok=False)
            raise
        await self.chat.finish_tool(tool, f"🤖 Agent Operatora · {elapsed:.1f} s", proposal["reason"])
        return proposal

    async def approve(self):
        draft = self._current()
        if not draft.services:
            await self.chat.say("Najpierw wybierz co najmniej jedną służbę poleceniem /sluzby.")
            return
        colors = list(Priority)
        if draft.priority:
            colors.remove(draft.priority)
            colors.insert(0, draft.priority)
        selected = await self.chat.permission(
            f"Zatwierdź przydział #{draft.case_id}", f"Służby: {services_text(draft.services)}",
            [(color, COLORS[color]) for color in colors],
        )
        if selected is None:
            await self.chat.say("Przydział bez zmian. Możesz edytować propozycję i użyć /zatwierdz.")
            return
        await self.chat.call_api(
            self.client, "decide", f"✅ zatwierdz({draft.case_id})",
            lambda _: f"{COLORS[selected]} · {services_text(draft.services)}", kind="execute",
            case_id=draft.case_id, priority=selected, services=draft.services,
            revision=draft.revision, proposal_id=draft.proposal_id,
        )
        self.draft = None
        await self.chat.say(f"Zatwierdzono #{draft.case_id} · {COLORS[selected]} · {services_text(draft.services)}.")

    def _current(self):
        if not self.draft:
            raise HQError(400, "Najpierw otwórz zgłoszenie poleceniem /zgloszenie <id>.")
        return self.draft

    async def handle(self, command, args):
        if command == "priorytet" and len(args) == 2:
            case_id = int(args[0].removeprefix("#"))
            color = parse_priority(args[1])
            if not self.draft or self.draft.case_id != case_id:
                # The explicit color should take precedence over a fresh model suggestion.
                case = await self.chat.call_api(self.client, "detail", f"📄 zgloszenie({case_id})",
                                                detail_text, case_id=case_id)
                self.chat.case_id = case_id
                proposal = case["proposal"]
                suggested_services = proposal["services"] if proposal and not case["priority"] else []
                proposal_id = proposal["id"] if proposal and not case["priority"] else None
                self.draft = DecisionDraft(case_id, case["revision"], color,
                                           case["services"] or suggested_services, proposal_id)
            self.draft.priority = color
            await self.approve()
        elif command == "sluzby" and args:
            self._current().services = sorted({parse_service(word) for word in args})
            tool = await self.chat.start_tool("🧭 sluzby()", kind="edit")
            await self.chat.finish_tool(tool, "🧭 sluzby()", services_text(self.draft.services))
            await self.chat.say(f"Służby do zatwierdzenia · {services_text(self.draft.services)}.")
        elif command == "zatwierdz" and not args:
            await self.approve()
        elif command == "odpowiedz" and args:
            await self.reply(" ".join(args))
        else:
            await self.chat.say("Polecenia operatora: /kolejka, /zgloszenie, /priorytet, /sluzby, /zatwierdz.")


    # natural language -------------------------------------------------------------------------
    async def converse(self, text, intent=None):
        """Execute a model-selected action; deterministic parsing is an offline fallback."""
        if intent is None or intent.akcja == "nieznane":
            intent = rozpoznaj(text, Role.OPER)
        akcja = intent.akcja
        if akcja == "kolejka":
            queue = await self.chat.call_api(self.client, "queue", "📋 kolejka()", queue_text)
            await self.chat.say(queue_text(queue))
        elif akcja == "tablica" or akcja == "statystyki":
            service = intent.dodaj[0] if len(intent.dodaj) == 1 else None
            board = await self.chat.call_api(self.client, "board", "📊 tablica()",
                                             lambda value: board_text(value, service=service))
            await self.chat.say(board_text(board, service=service))
        elif akcja == "otworz" and intent.zgloszenie:
            await self._open_id(intent.zgloszenie)
        elif akcja == "decyzja":
            await self._decision(intent)
        elif akcja == "zatwierdz":
            if intent.zgloszenie and (not self.draft or self.draft.case_id != intent.zgloszenie):
                await self._open_id(intent.zgloszenie, auto_approve=False)
            await self.approve()
        elif akcja == "pytanie":
            await self._question(text)
        elif akcja == "zakoncz" and intent.zgloszenie:
            result = await self.chat.call_api(
                self.client, "close", f"✅ zakoncz({intent.zgloszenie})",
                lambda value: "Zamknięto" if value["closed"] else "Już zamknięte",
                kind="execute", case_id=intent.zgloszenie,
            )
            await self.chat.say(f"Interwencja #{intent.zgloszenie} zakończona." if result["closed"]
                                else f"#{intent.zgloszenie} była już zakończona.")
        elif akcja == "odpowiedz":
            parsed = rozpoznaj(text, Role.OPER)
            if parsed.akcja == "odpowiedz" and parsed.tresc:
                # The model selects the action, but the outgoing sentence is copied
                # literally from the operator, never from a model paraphrase.
                body = parsed.tresc
                service = parsed.dodaj[0] if len(parsed.dodaj) == 1 else None
            else:
                body = intent.tresc
                service = intent.dodaj[0] if len(intent.dodaj) == 1 else None
            if not body or body.casefold() not in text.casefold():
                await self.chat.say("Podaj dosłowną treść odpowiedzi, np. „odpowiedz: karetka za 12 minut”.")
                return
            await self.reply(body, service=service)
        elif akcja == "nowe":
            await self.new_events()
        else:
            await self.chat.say(
                "Nie rozumiem. Możesz pisać zwyczajnie, np.: „pokaż kolejkę”, „otwórz <id>”, "
                "„<id> czerwony straż i pogotowie”, „dodaj policję”, „zatwierdź”, „kto gdzie jedzie”, "
                "„co z pogotowiem?”.")

    async def new_events(self):
        """Wait briefly for local-radio delivery, then report only unseen HQ events."""
        tool = await self.chat.start_tool("🆕 nowe()", kind="fetch")
        deadline = asyncio.get_running_loop().time() + 5.0
        try:
            while True:
                events = await self.client.request("events", since=self.chat.cursor)
                if events or asyncio.get_running_loop().time() >= deadline:
                    break
                await asyncio.sleep(0.5)
            if events:
                self.chat.cursor = events[-1]["id"]
            summary = event_text(events)
        except (Exception, asyncio.CancelledError) as exc:
            await self.chat.finish_tool(tool, "🆕 nowe()", str(exc), ok=False)
            raise
        body = (f"🆕 **Nowe w centrali**\n{summary}" if summary else
                "🆕 Do centrali nie dotarły jeszcze nowe zdarzenia. Nadanie w Węźle nie oznacza potwierdzenia odbioru.")
        await self.chat.finish_tool(tool, "🆕 nowe()", summary or "Brak nowych zdarzeń w centrali.")
        await self.chat.say(body)

    async def _open_id(self, case_id, *, auto_approve=True):
        case = await self.chat.call_api(self.client, "detail", f"📄 zgloszenie({case_id})",
                                        detail_text, case_id=case_id)
        self.chat.case_id = case_id
        await self.open(case, auto_approve=auto_approve)

    async def _decision(self, intent):
        numbered = intent.zgloszenie is not None
        if numbered and (not self.draft or self.draft.case_id != intent.zgloszenie):
            await self._open_id(intent.zgloszenie, auto_approve=False)
        draft = self._current()
        if numbered and intent.dodaj:
            # "2 żółty policja i karetka" is a full decision: the named services replace the proposal
            draft.services = sorted(set(intent.dodaj) - set(intent.usun))
        elif intent.dodaj or intent.usun:
            draft.services = sorted((set(draft.services) | set(intent.dodaj)) - set(intent.usun))
        if intent.priorytet:
            draft.priority = intent.priorytet
        color = COLORS.get(draft.priority, "kolor do wyboru")
        tool = await self.chat.start_tool("🧭 decyzja()", kind="edit")
        await self.chat.finish_tool(tool, "🧭 decyzja()",
                                    f"#{draft.case_id} · {color} · {services_text(draft.services)}")
        if numbered or intent.zatwierdz:
            await self.approve()  # a full decision ("3 czerwony straż") goes straight to the consent dialog
        else:
            await self.chat.say(f"Do zatwierdzenia #{draft.case_id} · {color} · {services_text(draft.services)}. "
                                "Napisz „zatwierdź”, gdy gotowe.")

    async def _question(self, text):
        board = await self.chat.call_api(self.client, "board", "📊 tablica()", board_text)
        fakt = policz(text, board)
        if fakt:  # numbers come from the database, never from the model
            await self.chat.say(fakt)
            return
        tool = await self.chat.start_tool("🤖 Agent Operatora: sprawdzam tablicę sytuacji")
        try:
            answer = await self.agent.answer(text, board_context(board))
        except LLMError:
            await self.chat.finish_tool(tool, "🤖 Agent Operatora", "Model niedostępny.", ok=False)
            await self.chat.say(board_text(board))
            return
        await self.chat.finish_tool(tool, "🤖 Agent Operatora · odpowiedź z bazy", answer)
        await self.chat.say(answer or board_text(board))

    # reply to the help point -------------------------------------------------------------------
    async def reply(self, text, *, service=None):
        """The operator answers the help point on behalf of an assigned service, through the same
        Skracacz + Weryfikator as the node, with a preview and explicit consent."""
        case_id = self.chat.case_id or (self.draft.case_id if self.draft else None)
        if case_id is None:
            await self.chat.say("Najpierw otwórz zgłoszenie, np. „otwórz <id>” (numer z kolejki).")
            return
        case = await self.chat.call_api(self.client, "detail", f"📄 zgloszenie({case_id})",
                                        detail_text, case_id=case_id)
        if not case["services"]:
            await self.chat.say(f"#{case_id} nie ma jeszcze przydziału. Najpierw zatwierdź służby.")
            return
        service = service if service in case["services"] else case["services"][0]
        from sedno.node.acp_server import opis_kroku, tabela_faktow, tytul_kroku

        tools = {}

        async def progress(event):
            key = event["krok"], event.get("runda", 1)
            title = tytul_kroku(event)
            if event["faza"] == "start":
                tools[key] = await self.chat.start_tool(title)
                return
            tool = tools.pop(key, None) or await self.chat.start_tool(title)
            if "s" in event:
                title += f" · {event['s']:.1f} s"
            await self.chat.finish_tool(tool, title, opis_kroku(event), ok=event["faza"] != "blad")

        try:
            result = await skroc(text, on_event=progress)
        finally:
            for tool in tools.values():
                await self.chat.finish_tool(tool, "Przerwano", "", ok=False)
        if result.wariant != "oryginal" and slowa(result.skrot) > 62:
            result = replace(result, skrot=result.oryginal, wariant="oryginal")
        message = Wiadomosc(Typ.ODP, case["wezel"], case["nr"], result.skrot, Sluzba[service],
                            result.wariant == "oryginal")
        packet_stats = staty(result, codec.encode(message))
        size = packet_stats["pakiet"]["bajty"]
        await self.chat.say(f"**Odpowiedź do #{case_id} · jako {NAMES[service]}**\n\n{quote(result.skrot)}\n\n"
                            f"**Fakty**\n\n{tabela_faktow(result)}\n\n{quote(karta(packet_stats))}")
        selected = await self.chat.permission(
            f"Wysłać odpowiedź do #{case_id} ({size} B)?", result.skrot, [("send", "Wyślij")])
        if selected is None:
            await self.chat.say("Nie wysłano odpowiedzi.")
            return
        sent = await self.chat.call_api(
            self.client, "reply", f"📡 odpowiedz({case_id})",
            lambda value: STATUSES[value["status"]], kind="execute",
            case_id=case_id, service=service, token=uuid4().hex,
            text=result.skrot, original=result.wariant == "oryginal", stats=packet_stats,
        )
        await self.chat.say(f"Odpowiedź do #{case_id} ({NAMES[service]}) · {STATUSES[sent['status']]}.")


COMMANDS = {
    "kolejka": "Pokaż kolejkę zgłoszeń",
    "tablica": "Tablica sytuacji: kto gdzie jedzie, od kiedy, z jaką odpowiedzią",
    "zgloszenie": "Otwórz zgłoszenie: /zgloszenie <id>",
    "nowe": "Co nowego od ostatniego odczytu",
}


class HeadquartersAgent:
    def __init__(self, role, client, agent):
        if role != Role.OPER:
            raise ValueError("Centrala ma jednego agenta: operatora.")
        self.role, self.client, self.agent = role, client, agent
        self.conn = None
        self.sessions = {}
        self.notices_supported = False
        self.watch_tasks = {}

    def on_connect(self, conn):
        self.conn = conn

    async def initialize(self, protocol_version, client_capabilities=None, **_):
        session = getattr(client_capabilities, "session", None)
        self.notices_supported = getattr(session, "notices", None) is not None
        return InitializeResponse(
            protocol_version=PROTOCOL_VERSION, agent_capabilities=AgentCapabilities(load_session=False),
            agent_info=Implementation(name=f"sedno-{self.role.lower()}", title="SEDNO Dyspozytor",
                                      version="0.1"),
        )

    async def new_session(self, cwd, **_):
        session_id = uuid4().hex
        chat = Chat(self.conn, session_id)
        chat.notices_supported = self.notices_supported
        controller = OperatorChat(chat, self.client, self.agent)
        commands = {**COMMANDS, **OPERATOR_COMMANDS}
        self.sessions[session_id] = chat, controller
        update = AvailableCommandsUpdate(
            session_update="available_commands_update",
            available_commands=[AvailableCommand(name=name, description=description)
                                for name, description in commands.items()],
        )
        asyncio.get_running_loop().call_soon(lambda: asyncio.create_task(chat.update(update)))
        self.watch_tasks[session_id] = asyncio.create_task(self._watch_new_cases(chat))
        return NewSessionResponse(session_id=session_id)

    async def _watch_new_cases(self, chat):
        """Poll the local DB API and announce arrivals without a user prompt."""
        try:
            initialized = False
            while True:
                try:
                    if not initialized:
                        # Reconnect: announce pending cases, not the whole historical log.
                        events = await self.client.request("events", since=0)
                        queue = await self.client.request("queue")
                        chat.watch_cursor = events[-1]["id"] if events else 0
                        initialized = True
                        for case in queue:
                            if case["priority"] is None:
                                await chat.notify(f"🆕 Zgłoszenie #{case['id']}",
                                                  f"{case['text']}\nOtwórz: /zgloszenie {case['id']}")
                                chat.announced_cases.add(case["id"])
                    events = await self.client.request("events", since=chat.watch_cursor)
                    for event in events:
                        if event["kind"] == "received" and event["case_id"] not in chat.announced_cases:
                            case = await self.client.request("detail", case_id=event["case_id"])
                            await chat.notify(f"🆕 Zgłoszenie #{case['id']}",
                                              f"{case['text']}\nOtwórz: /zgloszenie {case['id']}")
                            chat.announced_cases.add(case["id"])
                        chat.watch_cursor = event["id"]
                except (HQError, OSError):
                    LOG.warning("API centrali niedostępne dla powiadomień; ponawiam", exc_info=True)
                await asyncio.sleep(1)
        except asyncio.CancelledError:
            raise
        except Exception:
            LOG.exception("Automatyczne powiadomienia centrali przerwane")

    async def authenticate(self, method_id, **_):
        return None

    async def cancel(self, session_id, **_):
        session = self.sessions.get(session_id)
        if session and session[0].turn:
            session[0].turn.cancel()

    async def prompt(self, session_id, prompt, **_):
        chat, controller = self.sessions[session_id]
        text = " ".join(block.text for block in prompt if block.type == "text").strip()
        async with chat.lock:
            chat.turn = asyncio.current_task()
            try:
                await self._turn(chat, controller, text)
            except asyncio.CancelledError:
                return PromptResponse(stop_reason="cancelled")
            except HQError as exc:
                await chat.say(str(exc))
            except ValueError:
                await chat.say("Sprawdź numer zgłoszenia i argumenty polecenia.")
            except Exception:
                LOG.exception("Błąd procesu ACP roli %s", self.role)
                await chat.say("Błąd podczas obsługi polecenia. Spróbuj ponownie.")
            finally:
                chat.turn = None
        return PromptResponse(stop_reason="end_turn")

    async def _turn(self, chat, controller, text):
        parts = text.split(maxsplit=1)
        command = parts[0][1:].casefold() if text.startswith("/") else ""
        rest = parts[1] if len(parts) == 2 else ""
        if command == "kolejka":
            queue = await chat.call_api(self.client, "queue", "📋 kolejka()", queue_text)
            await chat.say(queue_text(queue))
        elif command == "tablica":
            board = await chat.call_api(self.client, "board", "📊 tablica()", board_text)
            await chat.say(board_text(board))
        elif command == "zgloszenie" and rest:
            case_id = int(rest.removeprefix("#"))
            case = await chat.call_api(self.client, "detail", f"📄 zgloszenie({case_id})",
                                       detail_text, case_id=case_id)
            chat.case_id = case_id
            await controller.open(case)
        elif command == "nowe":
            await controller.new_events()
        elif command:
            await controller.handle(command, rest.split())
        elif not text:
            await chat.say("Napisz np. „pokaż kolejkę” albo „otwórz <id>” (numer z kolejki).")
        else:
            await self._route_with_model(chat, controller, text)

    async def _route_with_model(self, chat, controller, text):
        """Let the LLM choose an action from a constrained tool schema."""
        step = await chat.start_tool("🤖 LLM wybiera narzędzie")
        try:
            intent = z_modelu(await self.agent.intent(text))
        except LLMError as exc:
            await chat.finish_tool(step, "🤖 LLM wybiera narzędzie", str(exc), ok=False)
            intent = None
        else:
            await chat.finish_tool(step, "🤖 LLM wybiera narzędzie", intent.akcja)
        await controller.converse(text, intent=intent)

async def main():
    # The Windows ACP transport writes through sys.stdout on every update.
    output_stream, input_stream = await stdio_streams()
    configure_codec()  # the operator encodes reply previews
    await run_agent(HeadquartersAgent(Role.OPER, HeadquartersClient(api_address(), Role.OPER), OperatorAgent()),
                    input_stream, output_stream)


if __name__ == "__main__":
    asyncio.run(main())
