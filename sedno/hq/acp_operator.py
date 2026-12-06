"""Operator commands, proposal editing and explicit approval in Air."""

import asyncio
from dataclasses import dataclass

from sedno.common.llm import LLMError

from .models import HQError, Priority, Role
from .presentation import COLORS, detail_text, parse_priority, parse_service, services_text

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

    async def open(self, case):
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
            await self.approve()

    async def _suggest(self, case):
        tool = await self.chat.start_tool("🤖 Agent Operatora")
        try:
            proposal, elapsed = await self.agent.propose(case["text"])
            proposal = await self.client.request("propose", case_id=case["id"], **proposal)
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

    async def edit(self, text):
        words = text.strip().casefold().rstrip(".").split()
        if len(words) == 2 and words[0] == "dodaj":
            draft = self._current()
            draft.services = sorted({*draft.services, parse_service(words[1])})
            await self.chat.say(f"Służby do zatwierdzenia · {services_text(draft.services)}. Użyj /zatwierdz.")
        elif len(words) == 2 and words[0] == "to":
            draft = self._current()
            draft.priority = parse_priority(words[1])
            await self.chat.say(f"Kolor do zatwierdzenia · {COLORS[draft.priority]}. Użyj /zatwierdz.")
        else:
            await self.chat.say("Użyj /kolejka, a potem /zgloszenie <id>, żeby otworzyć sprawę.")
