"""ACP updates and permissions for a single headquarters chat session."""

import asyncio
from itertools import count

from acp.schema import (
    AgentMessageChunk, ContentToolCallContent, PermissionOption, TextContentBlock,
    ToolCallProgress, ToolCallStart, ToolCallUpdate,
)


def _text(text):
    return TextContentBlock(type="text", text=text)


def _content(text):
    return [ContentToolCallContent(type="content", content=_text(text))]


class Chat:
    def __init__(self, connection, session_id):
        self.connection = connection
        self.session_id = session_id
        self.cursor = 0
        self.case_id = None
        self.lock = asyncio.Lock()
        self.turn = None
        self.ids = count(1)

    async def update(self, update):
        await self.connection.session_update(session_id=self.session_id, update=update)

    async def say(self, text):
        await self.update(AgentMessageChunk(session_update="agent_message_chunk", content=_text(text + "\n\n")))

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
