"""Headquarters ACP entrypoint, shared by the operator and the three services."""

import asyncio
import logging
import os
from uuid import uuid4

from acp import PROTOCOL_VERSION, InitializeResponse, NewSessionResponse, PromptResponse, run_agent
from acp.schema import AgentCapabilities, AvailableCommand, AvailableCommandsUpdate, Implementation
from acp.stdio import stdio_streams

from sedno.agents.operator import OperatorAgent
from sedno.agents.sluzba import ServiceAgent

from .acp_operator import COMMANDS as OPERATOR_COMMANDS
from .acp_operator import OperatorChat
from .acp_service import COMMANDS as SERVICE_COMMANDS
from .acp_service import ServiceChat
from .acp_session import Chat
from .client import HeadquartersClient
from .models import HQError, Role
from .presentation import NAMES, board_text, event_text, queue_text
from .rozmowa import rozpoznaj
from .settings import api_address, configure_codec

LOG = logging.getLogger(__name__)
COMMANDS = {
    "kolejka": "Pokaż kolejkę zgłoszeń",
    "tablica": "Tablica sytuacji: kto gdzie jedzie, od kiedy, z jaką odpowiedzią",
    "zgloszenie": "Otwórz zgłoszenie: /zgloszenie <id>",
    "nowe": "Co nowego od ostatniego odczytu",
}


class HeadquartersAgent:
    def __init__(self, role, client, agent):
        self.role, self.client, self.agent = role, client, agent
        self.conn = None
        self.sessions = {}

    def on_connect(self, conn):
        self.conn = conn

    async def initialize(self, protocol_version, **_):
        return InitializeResponse(
            protocol_version=PROTOCOL_VERSION, agent_capabilities=AgentCapabilities(load_session=False),
            agent_info=Implementation(name=f"sedno-{self.role.lower()}", title=f"SEDNO {NAMES[self.role]}",
                                      version="0.1"),
        )

    async def new_session(self, cwd, **_):
        session_id = uuid4().hex
        chat = Chat(self.conn, session_id)
        if self.role == Role.OPER:
            controller = OperatorChat(chat, self.client, self.agent)
            commands = {**COMMANDS, **OPERATOR_COMMANDS}
        else:
            controller = ServiceChat(chat, self.client, self.agent, self.role)
            commands = {**COMMANDS, **SERVICE_COMMANDS}
        self.sessions[session_id] = chat, controller
        update = AvailableCommandsUpdate(
            session_update="available_commands_update",
            available_commands=[AvailableCommand(name=name, description=description)
                                for name, description in commands.items()],
        )
        asyncio.get_running_loop().call_soon(lambda: asyncio.create_task(chat.update(update)))
        return NewSessionResponse(session_id=session_id)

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
        events = await self.client.request("events", since=chat.cursor)
        if events:
            chat.cursor = events[-1]["id"]
        summary = event_text(events)
        if summary:
            await chat.say(f"🆕 **Nowe od ostatniej wiadomości**\n{summary}")
        if command == "nowe":
            if not summary:
                await chat.say("🆕 Nic nowego od ostatniej wiadomości.")
        elif command == "kolejka":
            await chat.say(queue_text(await self.client.request("queue")))
        elif command == "tablica":
            await chat.say(board_text(await self.client.request("board")))
        elif command == "zgloszenie" and rest:
            case_id = int(rest.removeprefix("#"))
            case = await self.client.request("detail", case_id=case_id)
            chat.case_id = case_id
            await controller.open(case)
        elif command and self.role == Role.OPER:
            await controller.handle(command, rest.split())
        elif command:
            await controller.handle(command, rest)
        elif not text:
            await chat.say("Napisz np. „pokaż kolejkę” albo „otwórz 3”.")
        elif self.role == Role.OPER:
            if rozpoznaj(text).akcja == "nowe":
                if not summary:
                    await chat.say("🆕 Nic nowego od ostatniej wiadomości.")
            else:
                await controller.converse(text)
        else:
            await self._service_text(chat, controller, text, summary)

    async def _service_text(self, chat, controller, text, summary):
        """Services talk too: "pokaż kolejkę", "otwórz 2"; anything else is the reply to the open case."""
        intent = rozpoznaj(text, self.role)
        if intent.akcja == "kolejka":
            await chat.say(queue_text(await self.client.request("queue")))
        elif intent.akcja == "nowe":
            if not summary:
                await chat.say("🆕 Nic nowego od ostatniej wiadomości.")
        elif intent.akcja == "statystyki":
            await controller.handle("statystyki", "")
        elif intent.akcja == "otworz" and intent.zgloszenie:
            case = await self.client.request("detail", case_id=intent.zgloszenie)
            chat.case_id = intent.zgloszenie
            await controller.open(case)
        else:
            await controller.reply(text)


async def main():
    # The Windows ACP transport writes through sys.stdout on every update.
    output_stream, input_stream = await stdio_streams()
    role = Role(os.getenv("SEDNO_ROLA", "OPER"))
    if role != Role.OPER:
        configure_codec()
    client = HeadquartersClient(api_address(), role)
    agent = OperatorAgent() if role == Role.OPER else ServiceAgent()
    await run_agent(HeadquartersAgent(role, client, agent), input_stream, output_stream)


if __name__ == "__main__":
    asyncio.run(main())
