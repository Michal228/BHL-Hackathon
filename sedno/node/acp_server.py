"""ACP agent "SEDNO Węzeł" for JetBrains Air (docs §1 steps 1-6, §7).

The operator types a chaotic emergency call; every agent step is shown as a separate tool_call,
then the fact table (citations), the stats card, and a permission request before sending (N6).

Run (Air starts it via acp.json):  python -m sedno.node.acp_server
N7: stdout carries ONLY JSON-RPC. Everything else goes to stderr / var/ logs.
"""
from __future__ import annotations

import asyncio
import os
import sys
import threading
from dataclasses import asdict
from typing import Any
from uuid import uuid4

import yaml
from acp import PROTOCOL_VERSION, Agent, InitializeResponse, NewSessionResponse, PromptResponse, run_agent
from acp.interfaces import Client
from acp.schema import (
    AgentMessageChunk,
    AllowedOutcome,
    AvailableCommand,
    AvailableCommandsUpdate,
    ContentToolCallContent,
    Implementation,
    PermissionOption,
    TextContentBlock,
    ToolCallProgress,
    ToolCallStart,
    ToolCallUpdate,
)

from sedno.agents.shrink import WynikSkrotu, save_result, skroc
from sedno.common import stats
from sedno.common.llm import REPO_ROOT
from sedno.node import transport

AGENT_TITLES = {"skracacz": "🤖 Skracacz", "fakty": "🤖 Weryfikator: fakty", "porownanie": "🤖 Weryfikator: porównanie",
                "wybor": "🧮 Wybór (kod)"}
COMMANDS = {
    "odpowiedzi": "Wszystkie odpowiedzi służb",
    "statystyki": "Podsumowanie wysłanych wezwań",
    "nowe": "Nowe wiadomości od ostatniej tury",
}
NR_FILE = REPO_ROOT / "var" / "node" / "nr.txt"


def _node_id() -> int:
    cfg = REPO_ROOT / "config.yaml"
    from_cfg = (yaml.safe_load(cfg.read_text(encoding="utf-8")) or {}).get("wezel") if cfg.exists() else None
    return int(os.getenv("SEDNO_WEZEL") or from_cfg or 1)


def _next_nr() -> int:
    NR_FILE.parent.mkdir(parents=True, exist_ok=True)
    nr = (int(NR_FILE.read_text()) + 1) % 256 if NR_FILE.exists() else 0
    NR_FILE.write_text(str(nr))
    return nr


def _text(block: Any) -> str:
    return block.get("text", "") if isinstance(block, dict) else getattr(block, "text", "") or ""


def fact_table(w: WynikSkrotu) -> str:
    """Fact table: every fact from the original -> ✓ kept / ≠ changed / ✗ missing in the sent text.

    The fragment column appears only when the Weryfikator returned fragments (compact mode on CPU does not).
    """
    rows = w.oceny.get(w.wariant)
    if not rows:
        return ""
    marks = {"zachowany": "✓", "zmieniony": "≠", "brak": "✗"}
    if any(r.get("fragment") for r in rows):
        lines = ["| fakt z oryginału | fragment skrótu | |", "|---|---|---|"]
        lines += [f"| {r['fakt']} | {r['fragment'] or '—'} | {marks.get(r['ocena'], '?')} |" for r in rows]
    else:
        lines = ["| fakt z oryginału | w skrócie |", "|---|---|"]
        lines += [f"| {r['fakt']} | {marks.get(r['ocena'], '?')} |" for r in rows]
    return "\n".join(lines)


class NodeAgent(Agent):
    _conn: Client

    def __init__(self, link: Any | None = None):
        self.wezel = _node_id()
        self.link = link or transport.make_link()
        self.link.on_receive(self._on_receive)
        self._lock = threading.Lock()
        self.replies: list[str] = []
        self._unseen = 0
        self.sent: list[dict] = []
        self._tasks: set[asyncio.Task] = set()

    def on_connect(self, conn: Client) -> None:
        self._conn = conn

    # ---------- ACP lifecycle ----------
    async def initialize(self, protocol_version: int, client_capabilities=None, client_info=None, **kwargs: Any):
        return InitializeResponse(protocol_version=PROTOCOL_VERSION,
                                  agent_info=Implementation(name="sedno-wezel", title="SEDNO Węzeł", version="0.1"))

    async def new_session(self, cwd: str, **kwargs: Any) -> NewSessionResponse:
        session_id = uuid4().hex
        # announce slash commands right after the client receives the session id
        self._tasks.add(task := asyncio.create_task(self._announce_commands(session_id)))
        task.add_done_callback(self._tasks.discard)
        return NewSessionResponse(session_id=session_id)

    async def _announce_commands(self, session_id: str) -> None:
        cmds = [AvailableCommand(name=n, description=d) for n, d in COMMANDS.items()]
        await self._conn.session_update(session_id=session_id, update=AvailableCommandsUpdate(available_commands=cmds))

    async def prompt(self, session_id: str, prompt: list, **kwargs: Any) -> PromptResponse:
        text = " ".join(_text(b) for b in prompt).strip()
        await self._say(session_id, self._news_block())
        if text.startswith("/"):
            await self._command(session_id, text[1:].split()[0].lower() if len(text) > 1 else "")
        elif text:
            await self._handle_call(session_id, text)
        return PromptResponse(stop_reason="end_turn")

    # ---------- replies from services ----------
    def _on_receive(self, m: Any) -> None:  # may be called from the link's thread
        line = transport.describe_reply(m)
        if line:
            with self._lock:
                self.replies.append(line)
                self._unseen += 1

    def _news_block(self, force: bool = False) -> str:
        with self._lock:
            new = self.replies[len(self.replies) - self._unseen:] if self._unseen else []
            self._unseen = 0
        if new:
            return "🆕 **Nowe od ostatniej wiadomości**\n" + "\n".join(f"- {r}" for r in new)
        return "🆕 Brak nowych wiadomości." if force else ""

    async def _command(self, sid: str, cmd: str) -> None:
        if cmd == "nowe":
            await self._say(sid, self._news_block(force=True))
        elif cmd == "odpowiedzi":
            with self._lock:
                replies = list(self.replies)
            await self._say(sid, "\n".join(f"- {r}" for r in replies) or "Brak odpowiedzi służb.")
        elif cmd == "statystyki":
            await self._say(sid, self._summary())
        else:
            await self._say(sid, "Polecenia: " + ", ".join(f"/{c}" for c in COMMANDS))

    def _summary(self) -> str:
        if not self.sent:
            return "Nie wysłano jeszcze żadnego wezwania."
        n = len(self.sent)
        avg = lambda key, sub: sum(s[key][sub] for s in self.sent) / n  # noqa: E731
        orig = sum(1 for s in self.sent if s["zgodnosc"]["wariant"] == "oryginal")
        return (f"📊 Wysłane wezwania: {n}\n"
                f"- średnia redukcja słów: {avg('skrot', 'redukcja_slow_pct'):.1f}%\n"
                f"- średnia redukcja bajtów vs UTF-8: {avg('pakiet', 'redukcja_vs_utf8_pct'):.1f}%\n"
                f"- średni czas LoRa: {avg('lora', 'czas_s'):.2f} s (UTF-8: {avg('lora', 'czas_utf8_s'):.2f} s)\n"
                f"- wysłano oryginał: {orig}/{n}")

    # ---------- main flow ----------
    async def _handle_call(self, sid: str, text: str) -> None:
        ids: dict[str, str] = {}

        async def on_step(e: dict) -> None:
            agent, phase = e["agent"], e["phase"]
            if phase == "progress":  # token stream is for the Streamlit view; Air shows start/done
                return
            title = AGENT_TITLES.get(agent, agent)
            if phase == "start":
                ids[agent] = f"{agent}-{uuid4().hex[:6]}"
                await self._conn.session_update(session_id=sid, update=ToolCallStart(
                    tool_call_id=ids[agent], title=f"{title}: {e['message']}", kind="think", status="in_progress"))
                return
            seconds = f" ({e['seconds']:.1f} s)".replace(".", ",") if e.get("seconds") is not None else ""
            if agent not in ids:  # code steps (wybor) report only "done": show them as one finished tool call
                await self._conn.session_update(session_id=sid, update=ToolCallStart(
                    tool_call_id=f"{agent}-{uuid4().hex[:6]}", title=f"{title} → {e['message']}",
                    kind="other", status="completed"))
                return
            await self._conn.session_update(session_id=sid, update=ToolCallProgress(
                tool_call_id=ids.get(agent, agent), status="completed" if phase == "done" else "failed",
                title=f"{title} → {e['message']}{seconds}",
                content=[ContentToolCallContent(content=TextContentBlock(text=_step_details(e)))]))

        w = await skroc(text, on_step=on_step)
        nr = _next_nr()
        msg = transport.make_call(self.wezel, nr, w.skrot, oryginal=w.wariant == "oryginal")
        pakiet, real = transport.encode(msg)
        s = stats.staty(w, pakiet)
        save_result(w)

        await self._tool_done(sid, "📦 Kompresja", f"{len(pakiet)} B" + ("" if real else " (szacunek: brak kodeka)"))
        parts = [f"**Do wysłania** (wariant „{w.wariant}”):\n> {w.skrot}", fact_table(w), f"```\n{stats.karta(s)}\n```"]
        if not real:
            parts.append("_Rozmiar pakietu szacunkowy: kodek arytmetyczny jeszcze niepodłączony._")
        await self._say(sid, "\n\n".join(p for p in parts if p))

        if await self._ask_permission(sid, w.skrot):
            msg_id = self.link.submit(msg)
            self.sent.append(s)
            await self._say(sid, f"📡 Wysłano (nr {nr}, {len(pakiet)} B) · {self.link.delivery(msg_id).get('status', '')}")
        else:
            await self._say(sid, "✋ Anulowano, nic nie wysłano.")

    async def _ask_permission(self, sid: str, skrot: str) -> bool:
        tool = ToolCallUpdate(tool_call_id=f"send-{uuid4().hex[:6]}", title=f"📡 Wysłać: „{skrot}”?",
                              kind="execute", status="pending")
        options = [PermissionOption(option_id="send", name="📡 Wyślij", kind="allow_once"),
                   PermissionOption(option_id="cancel", name="Anuluj", kind="reject_once")]
        resp = await self._conn.request_permission(session_id=sid, tool_call=tool, options=options)
        return isinstance(resp.outcome, AllowedOutcome) and resp.outcome.option_id == "send"

    async def _tool_done(self, sid: str, title: str, result: str) -> None:
        tid = f"tool-{uuid4().hex[:6]}"
        await self._conn.session_update(session_id=sid, update=ToolCallStart(
            tool_call_id=tid, title=f"{title} → {result}", kind="other", status="completed"))

    async def _say(self, sid: str, text: str) -> None:
        if text:
            await self._conn.session_update(session_id=sid, update=AgentMessageChunk(content=TextContentBlock(text=text + "\n\n")))


def _step_details(e: dict) -> str:
    data = e.get("data")
    if isinstance(data, dict) and "zwiezly" in data:
        return "\n".join(f"- {k}: {v}" for k, v in data.items())
    if isinstance(data, list):
        return "\n".join(f"- {f}" for f in data)
    if isinstance(data, dict) and "odrzucone" in data:
        return "\n".join(f"- {k}: {'; '.join(v)}" for k, v in data["odrzucone"].items()) or "Wszystkie warianty zgodne."
    return e.get("message", "")


async def main() -> None:
    from acp.stdio import stdio_streams

    # N7: keep a private copy of the real stdout for JSON-RPC, send fd 1 (any stray print) to stderr.
    proto_stdout = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)
    sys.stdout = proto_stdout
    reader, writer = await stdio_streams()
    sys.stdout = sys.stderr
    await run_agent(NodeAgent(), writer, reader)


if __name__ == "__main__":
    asyncio.run(main())
