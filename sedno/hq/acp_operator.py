"""Operator commands, proposal editing and explicit approval in Air."""

import asyncio
from dataclasses import dataclass

from sedno.common.llm import LLMError

from .models import HQError, Priority, Role
from .presentation import (
    COLORS, board_context, board_text, detail_text, parse_priority, parse_service, queue_text, services_text,
)
from .rozmowa import policz, rozpoznaj, z_modelu

COMMANDS = {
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
        await self.client.request("decide", case_id=draft.case_id, priority=selected,
                                  services=draft.services, revision=draft.revision, proposal_id=draft.proposal_id)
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
                case = await self.client.request("detail", case_id=case_id)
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
            await self.chat.say(f"Służby do zatwierdzenia · {services_text(self.draft.services)}.")
        elif command == "zatwierdz" and not args:
            await self.approve()
        else:
            await self.chat.say("Polecenia operatora: /kolejka, /zgloszenie, /priorytet, /sluzby, /zatwierdz.")


    # natural language -------------------------------------------------------------------------
    async def converse(self, text):
        """Plain sentences instead of slash commands. Rules first; the model only when they fail."""
        intent = rozpoznaj(text, Role.OPER)
        if intent.akcja == "nieznane":
            try:
                board = await self.client.request("board")
                intent = z_modelu(await self.agent.intent(text, board_context(board)))
            except LLMError:
                pass
        akcja = intent.akcja
        if akcja == "kolejka":
            await self.chat.say(queue_text(await self.client.request("queue")))
        elif akcja == "tablica" or akcja == "statystyki":
            service = intent.dodaj[0] if len(intent.dodaj) == 1 else None
            await self.chat.say(board_text(await self.client.request("board"), service=service))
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
        elif akcja == "nowe":
            await self.chat.say("To wszystko, co nowego od ostatniej wiadomości.")
        else:
            await self.chat.say(
                "Nie rozumiem. Możesz pisać zwyczajnie, np.: „pokaż kolejkę”, „otwórz 3”, "
                "„3 czerwony straż i pogotowie”, „dodaj policję”, „zatwierdź”, „kto gdzie jedzie”, "
                "„co z pogotowiem?”.")

    async def _open_id(self, case_id, *, auto_approve=True):
        case = await self.client.request("detail", case_id=case_id)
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
        if numbered or intent.zatwierdz:
            await self.approve()  # a full decision ("3 czerwony straż") goes straight to the consent dialog
        else:
            await self.chat.say(f"Do zatwierdzenia #{draft.case_id} · {color} · {services_text(draft.services)}. "
                                "Napisz „zatwierdź”, gdy gotowe.")

    async def _question(self, text):
        board = await self.client.request("board")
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
