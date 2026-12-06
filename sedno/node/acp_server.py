"""ACP agent "SEDNO Węzeł" for JetBrains Air: python -m sedno.node.acp_server

One turn = one emergency call typed by the help-point operator:
  🆕 block (service replies since last turn) -> 🤖 Skracacz ‖ 🤖 Fakty -> 🤖 Porównanie -> wybór
  -> 📦 kodek -> fact table + §5.1 card -> session/request_permission (N6) -> link.submit.
Every agent step is a separate tool_call, so Air shows the agents working together.

stdout carries ONLY JSON-RPC (N7): stray prints are redirected to stderr after the ACP streams
are bound; logs go to var/node/.
"""
from __future__ import annotations

import asyncio
import itertools
import json
import os
import re
import sys
import time
import uuid
from dataclasses import asdict
from typing import Any

from acp import (
    PROTOCOL_VERSION,
    InitializeResponse,
    NewSessionResponse,
    PromptResponse,
    run_agent,
)
from acp.schema import (
    AgentCapabilities,
    AgentMessageChunk,
    AvailableCommand,
    AvailableCommandsUpdate,
    ContentToolCallContent,
    Implementation,
    PermissionOption,
    SessionUpdateNotice,
    TextContentBlock,
    ToolCallProgress,
    ToolCallStart,
    ToolCallUpdate,
)

from dataclasses import replace

from sedno.agents.shrink import WynikSkrotu, skroc, uzupelnij
from sedno.common import stats
from sedno.common.llm import VAR
from sedno.common.models import Sluzba, Typ, Wiadomosc
from sedno.node.transport import Outbox, make_link

WEZEL = int(os.getenv("SEDNO_WEZEL", "1"))
NODE_DIR = VAR / "node"
SLUZBA_IKONA = {Sluzba.PSP: "🚒 Straż", Sluzba.PRM: "🚑 Pogotowie", Sluzba.POL: "🚓 Policja"}
KROK_TYTUL = {"tlumacz": "🌐 Tłumacz PL→EN", "skracacz": "🤖 Skracacz", "fakty": "🤖 Weryfikator: fakty",
              "porownanie": "🤖 Weryfikator: porównanie", "wybor": "⚙️ Wybór wariantu"}
COMMANDS = [
    ("odpowiedzi", "Wszystkie odpowiedzi służb"),
    ("statystyki", "Statystyki wysłanych wezwań"),
    ("nowe", "Co nowego od ostatniej wiadomości"),
    ("bez_adresu", "Wyślij mimo braku adresu (zgłaszający nie zna miejsca)"),
    ("anuluj", "Porzuć wezwanie czekające na uzupełnienie"),
]
NAZWY_BRAKOW = {"adres": "adresu (miejsca zdarzenia)"}
OPT_SEND, OPT_SKIP = "wyslij", "nie_wysylaj"


def _text(t: str) -> TextContentBlock:
    return TextContentBlock(type="text", text=t)


def _content(t: str) -> list[ContentToolCallContent]:
    return [ContentToolCallContent(type="content", content=_text(t))]


def _fmt_s(s: float | None) -> str:
    return f"{s:.1f} s".replace(".", ",") if s is not None else ""


def _powtorzone_wezwanie(oryginal: str, odpowiedz: str) -> bool:
    """Detect a corrected full call, not a short answer to the address question."""
    before = set(re.findall(r"\w+", oryginal.casefold()))
    after = set(re.findall(r"\w+", odpowiedz.casefold()))
    return len(before) >= 8 and len(after) >= 8 and len(before & after) / len(before) >= 0.7


def _usun_powtorzone_wezwanie_w_adresie(tekst: str) -> str:
    """Use a corrected full call accidentally appended as an address answer."""
    parts = re.split(r"\s+Adres:\s*", tekst, maxsplit=1, flags=re.IGNORECASE)
    if len(parts) == 2 and _powtorzone_wezwanie(parts[0], parts[1]):
        return parts[1].strip()
    return tekst


def _append_jsonl(name: str, rec: dict) -> None:
    NODE_DIR.mkdir(parents=True, exist_ok=True)
    with open(NODE_DIR / name, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")


def _next_nr() -> int:
    """8-bit message counter, persisted so a restart does not reuse numbers."""
    path = NODE_DIR / "nr.txt"
    NODE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        nr = (int(path.read_text()) + 1) % 256
    except (OSError, ValueError):
        nr = 0
    path.write_text(str(nr))
    return nr


_model_ac: str | None = None  # None = not tried yet, "" = loaded, otherwise the reason it failed


def wczytaj_model_ac() -> str:
    """Load A's arithmetic model once (path + SHA from config.yaml). Returns "" or why it failed."""
    global _model_ac
    if _model_ac is None:
        try:
            from sedno.common.arith import configure_model
            from sedno.common.llm import ROOT, config

            cfg = config()
            sha = str(cfg.get("ac_model_sha") or "")
            if not sha:
                raise RuntimeError("brak ac_model_sha w config.yaml")
            configure_model(ROOT / cfg.get("ac_model", "resources/ac_model.json"), sha)
            _model_ac = ""
        except Exception as e:  # missing module, file, SHA mismatch, wrong format
            _model_ac = f"{type(e).__name__}: {e}"
    return _model_ac


def encode_packet(m: Wiadomosc) -> tuple[bytes, str]:
    """Packet bytes from A's codec; if it cannot run, an honest stand-in (4 B header + UTF-8)."""
    blad = wczytaj_model_ac()
    if not blad:
        try:
            from sedno.common.codec import encode  # A's module

            return encode(m), "kodek AC"
        except Exception as e:
            blad = f"{type(e).__name__}: {e}"
    return b"\0" * 4 + m.tekst.encode("utf-8"), f"atrapa kodeka: nagłówek + UTF-8 ({blad})"


# --- markdown builders (pure, tested) ---------------------------------------------------------

def tabela_faktow(w: WynikSkrotu) -> str:
    """Fact -> fragment of the short text -> ✓/✗ ('citation' of every fact)."""
    if not w.fakty:
        return "_Weryfikator nie wypisał faktów._"
    key = w.wariant if w.runda <= 1 else f"{w.wariant}_r{w.runda}"
    oceny = {o["fakt"]: o for o in w.oceny.get(key, [])}
    znak = {"zachowany": "✓", "zmieniony": "≠", "brak": "✗"}
    rows = ["| fakt z oryginału | fragment skrótu | |", "|---|---|---|"]
    for f in w.fakty:
        if w.wariant == "oryginal":
            rows.append(f"| {f} | _(cały oryginał)_ | ✓ |")
            continue
        o = oceny.get(f, {"ocena": "brak", "fragment": ""})
        frag = f"„{o['fragment']}”" if o["fragment"] else "—"
        rows.append(f"| {f} | {frag} | {znak.get(o['ocena'], '?')} |")
    return "\n".join(rows)


def opis_kroku(ev: dict) -> str:
    """Short result line of one agent step for its tool_call."""
    k = ev["krok"]
    if ev.get("faza") == "blad":
        return f"błąd: {ev.get('blad')} → wysyłam oryginał"
    if k == "tlumacz":
        return f"EN: {ev.get('tekst_en', '')}"
    if k == "skracacz":
        return "\n".join(f"- **{n}** ({len(t.split())} sł.): {t}" for n, t in ev.get("warianty", {}).items())
    if k == "fakty":
        txt = "\n".join(f"{i}. {f}" for i, f in enumerate(ev.get("fakty", []), 1))
        if ev.get("prywatne"):
            txt += "\n\nSzum, do usunięcia: " + "; ".join(ev["prywatne"])
        return txt
    if k == "porownanie":
        lines = []
        for n, v in ev.get("werdykty", {}).items():
            lines.append(f"- **{n}** ✓" if v["przechodzi"] else f"- **{n}** ✗ {'; '.join(v['problemy'])}")
        return "\n".join(lines)
    if k == "wybor":
        if ev.get("wariant") == "oryginal":
            return f"wysyłam oryginał ({ev.get('powod', 'brak zgodnego skrótu')})"
        return f"„{ev['wariant']}”: {ev.get('skrot', '')}"
    return ""


def tytul_kroku(ev: dict) -> str:
    k, r = ev["krok"], ev.get("runda", 1)
    base = KROK_TYTUL.get(k, k) + (f" (runda {r})" if r and r > 1 else "")
    if ev.get("faza") == "start":
        return base
    if k == "skracacz":
        return f"{base} → {len(ev.get('warianty', {}))} warianty"
    if k == "fakty":
        return f"{base} → {len(ev.get('fakty', []))} faktów"
    if k == "porownanie":
        v = ev.get("werdykty", {})
        return f"{base} → " + ", ".join(f"{n} {'✓' if x['przechodzi'] else '✗'}" for n, x in v.items())
    if k == "wybor":
        return f"{base} → {ev.get('wariant')}"
    return base


def opis_odpowiedzi(m: Wiadomosc) -> str:
    kto = SLUZBA_IKONA.get(m.sluzba, "służba") if m.sluzba else "centrala"
    return f"**{kto}** do zgłoszenia #{m.nr}: {m.tekst}"


# --- the agent --------------------------------------------------------------------------------

class NodeAgent:
    def __init__(self) -> None:
        self.conn: Any = None
        self.sessions: set[str] = set()
        self.notices_supported = False
        self.loop: asyncio.AbstractEventLoop | None = None
        self.odpowiedzi: list[Wiadomosc] = []     # all service replies
        self.nowe: list[Wiadomosc] = []           # not yet shown to the operator
        self.wyslane: list[dict] = []             # stats of sent calls (this process)
        self.oczekujace: dict[str, dict] = {}     # session -> call blocked until required info is given
        wczytaj_model_ac()  # the link decodes incoming packets with the same model
        self.link = make_link(WEZEL)
        self.link.on_receive(self._on_receive)
        self._ids = itertools.count(1)

    def on_connect(self, conn: Any) -> None:
        self.conn = conn

    # ACP methods ---------------------------------------------------------------------------
    async def initialize(self, protocol_version: int, client_capabilities=None, **_: Any) -> InitializeResponse:
        session = getattr(client_capabilities, "session", None)
        self.notices_supported = getattr(session, "notices", None) is not None
        return InitializeResponse(
            protocol_version=PROTOCOL_VERSION,
            agent_capabilities=AgentCapabilities(load_session=False),
            agent_info=Implementation(name="sedno-wezel", title="SEDNO Węzeł", version="0.1"),
        )

    async def new_session(self, cwd: str, **_: Any) -> NewSessionResponse:
        sid = uuid.uuid4().hex
        self.loop = asyncio.get_running_loop()
        self.sessions.add(sid)
        asyncio.get_running_loop().call_soon(lambda: asyncio.ensure_future(self._announce(sid)))
        return NewSessionResponse(session_id=sid)

    async def authenticate(self, method_id: str, **_: Any) -> None:
        return None

    async def cancel(self, session_id: str, **_: Any) -> None:
        return None

    async def prompt(self, session_id: str, prompt: list, **_: Any) -> PromptResponse:
        text = " ".join(getattr(b, "text", "") for b in prompt if getattr(b, "type", "") == "text").strip()
        try:
            if text.startswith("/"):
                await self._command(session_id, text)
            elif text and session_id in self.oczekujace:
                # the operator's answer to the blocking question: merge it and run everything again
                czeka = self.oczekujace.pop(session_id)
                if _powtorzone_wezwanie(czeka["tekst"], text):
                    pelne = text
                    await self._say(session_id, "✏️ Traktuję tę wiadomość jako poprawioną wersję całego wezwania. Przeliczam od nowa.")
                else:
                    pelne = uzupelnij(czeka["tekst"], {czeka["brakuje"][0]: text})
                    await self._say(session_id, f"➕ Dołączam do wezwania: „{text}”. Przeliczam od nowa.")
                await self._wezwanie(session_id, pelne)
            elif text:
                await self._wezwanie(session_id, text)
            else:
                await self._say(session_id, "Wpisz treść wezwania albo polecenie: /odpowiedzi, /statystyki, /nowe.")
        except Exception as e:  # never kill the ACP process during the demo
            _append_jsonl("errors.jsonl", {"t": time.time(), "error": repr(e), "text": text})
            await self._say(session_id, f"⚠️ Błąd: {e}")
        return PromptResponse(stop_reason="end_turn")

    # helpers -------------------------------------------------------------------------------
    async def _update(self, sid: str, update: Any) -> None:
        if self.conn is not None:
            await self.conn.session_update(session_id=sid, update=update)

    async def _say(self, sid: str, text: str) -> None:
        await self._update(sid, AgentMessageChunk(session_update="agent_message_chunk", content=_text(text + "\n\n")))

    async def _announce(self, sid: str) -> None:
        await self._update(sid, AvailableCommandsUpdate(
            session_update="available_commands_update",
            available_commands=[AvailableCommand(name=n, description=d) for n, d in COMMANDS],
        ))

    async def _tool(self, sid: str, title: str, kind: str = "think") -> str:
        tid = f"t{next(self._ids)}"
        await self._update(sid, ToolCallStart(session_update="tool_call", tool_call_id=tid, title=title,
                                              kind=kind, status="in_progress"))
        return tid

    async def _tool_done(self, sid: str, tid: str, title: str, body: str, ok: bool = True) -> None:
        await self._update(sid, ToolCallProgress(
            session_update="tool_call_update", tool_call_id=tid, title=title,
            status="completed" if ok else "failed", content=_content(body) if body else None,
        ))

    def _on_receive(self, m: Any) -> None:
        if isinstance(m, Wiadomosc) and m.typ == Typ.ODP:
            self.odpowiedzi.append(m)
            self.nowe.append(m)
            _append_jsonl("odpowiedzi.jsonl", {"t": time.time(), **asdict(m)})
            if self.loop and not self.loop.is_closed():
                for sid in tuple(self.sessions):
                    self.loop.call_soon_threadsafe(lambda sid=sid, m=m: asyncio.create_task(self._notify_reply(sid, m)))

    async def _notify_reply(self, sid: str, m: Wiadomosc) -> None:
        try:
            title = f"📨 Odpowiedź do zgłoszenia #{m.nr}"
            description = opis_odpowiedzi(m)
            if self.notices_supported:
                await self._update(sid, SessionUpdateNotice(severity="info", title=title,
                                                            description=description))
            else:
                await self._say(sid, f"{title}\n\n{description}")
        except Exception:
            _append_jsonl("errors.jsonl", {"t": time.time(), "error": "Nie udało się pokazać odpowiedzi w Air",
                                           "nr": m.nr})

    async def _nowe_block(self, sid: str, always: bool = False) -> None:
        if self.nowe:
            body = "\n".join(f"- {opis_odpowiedzi(m)}" for m in self.nowe)
            self.nowe.clear()
            await self._say(sid, f"🆕 **Nowe od ostatniej wiadomości**\n{body}")
        elif always:
            await self._say(sid, "🆕 Nic nowego od ostatniej wiadomości.")

    # commands ------------------------------------------------------------------------------
    async def _command(self, sid: str, text: str) -> None:
        cmd = text[1:].split()[0].lower() if len(text) > 1 else ""
        if cmd == "nowe":
            await self._nowe_block(sid, always=True)
        elif cmd == "odpowiedzi":
            self.nowe.clear()
            body = "\n".join(f"- {opis_odpowiedzi(m)}" for m in self.odpowiedzi) or "_Brak odpowiedzi służb._"
            await self._say(sid, f"📨 **Odpowiedzi służb**\n{body}")
        elif cmd == "bez_adresu":
            czeka = self.oczekujace.pop(sid, None)
            if not czeka:
                await self._say(sid, "Nie ma wezwania czekającego na adres.")
                return
            _append_jsonl("decyzje.jsonl", {"t": time.time(), "decyzja": "wyslij_bez_adresu", "tekst": czeka["tekst"]})
            await self._say(sid, "⚠️ Operator zdecydował: wysyłka bez adresu. Dopisuję „adres nieznany”.")
            await self._wezwanie(sid, uzupelnij(czeka["tekst"], {"adres": "nieznany, zgłaszający nie zna miejsca"}),
                                 wymus=True)
        elif cmd == "anuluj":
            await self._say(sid, "🗑️ Porzucono wezwanie czekające na uzupełnienie." if self.oczekujace.pop(sid, None)
                            else "Nic nie czeka na uzupełnienie.")
        elif cmd == "statystyki":
            await self._nowe_block(sid)
            await self._say(sid, podsumowanie(self.wyslane))
        else:
            await self._say(sid, "Nieznane polecenie. Dostępne: " + ", ".join(f"/{n}" for n, _ in COMMANDS) + ".")

    # the main flow -------------------------------------------------------------------------
    async def _wezwanie(self, sid: str, text: str, wymus: bool = False) -> None:
        text = _usun_powtorzone_wezwanie_w_adresie(text)
        await self._nowe_block(sid)
        open_tools: dict[str, str] = {}
        dopytaj: list[str] = []
        brakuje: list[str] = []

        async def on_event(ev: dict) -> None:
            if ev["krok"] == "fakty" and ev.get("faza") == "koniec":
                dopytaj[:] = ev.get("dopytaj") or []
                brakuje[:] = ev.get("brakuje") or []
            key = f"{ev['krok']}:{ev.get('runda', 1)}"
            if ev.get("faza") == "start":
                open_tools[key] = await self._tool(sid, tytul_kroku(ev))
                return
            tid = open_tools.pop(key, None) or await self._tool(sid, tytul_kroku(ev))
            title = tytul_kroku(ev)
            if ev.get("s") is not None:
                title += f" · {_fmt_s(ev['s'])}"
            await self._tool_done(sid, tid, title, opis_kroku(ev), ok=ev.get("faza") != "blad")

        w = await skroc(text, on_event=on_event)
        for tid in open_tools.values():  # a step interrupted by an LLM error
            await self._tool_done(sid, tid, "przerwano", "", ok=False)

        msg = Wiadomosc(typ=Typ.ZGL, wezel=WEZEL, nr=0, tekst=w.skrot, oryginal=w.wariant == "oryginal")
        tid = await self._tool(sid, "📦 Kodek", kind="other")
        pakiet, kodek = encode_packet(msg)
        await self._tool_done(sid, tid, f"📦 Kodek → {len(pakiet)} B", f"{kodek} · nagłówek + tekst")

        s = stats.staty(w, pakiet)
        header = (f"✂️ **Skrót do wysłania** ({'oryginał' if msg.oryginal else w.wariant}):\n\n"
                  f"> {w.skrot}")
        await self._say(sid, header)
        await self._say(sid, "**Fakty: oryginał → skrót**\n\n" + tabela_faktow(w))
        await self._say(sid, "```\n" + stats.karta(s) + "\n```")
        rec = {"t": time.time(), "wezel": WEZEL, "wynik": asdict(w), "staty": s,
               "bajty": len(pakiet), "kodek": kodek, "wyslano": False}

        if brakuje and not wymus:
            # required information missing: no consent dialog, the call waits for the answer
            self.oczekujace[sid] = {"tekst": text, "brakuje": brakuje}
            pytanie = next((q for q in dopytaj if any(x in q.lower() for x in ("adres", "gdzie", "miejsc"))),
                           dopytaj[0] if dopytaj else "Gdzie dokładnie jesteście?")
            inne = [q for q in dopytaj if q != pytanie]
            await self._say(sid, "⛔ **Nie można wysłać: brakuje " + ", ".join(NAZWY_BRAKOW.get(b, b) for b in brakuje)
                                 + f".**\n\nZapytaj zgłaszającego: **{pytanie}**\n\nWpisz odpowiedź w następnej "
                                 "wiadomości: dołączę ją do wezwania i przeliczę wszystko od nowa. Jeśli zgłaszający "
                                 "naprawdę nie zna miejsca: `/bez_adresu`. Rezygnacja: `/anuluj`."
                                 + ("\n\nWarto też zapytać:\n" + "\n".join(f"- {q}" for q in inne) if inne else ""))
            rec["zablokowane"] = brakuje
            _append_jsonl("wyniki.jsonl", rec)
            return
        if dopytaj:
            await self._say(sid, "❓ **Dopytaj zgłaszającego** (możesz wysłać teraz i dopisać później):\n"
                                 + "\n".join(f"- {q}" for q in dopytaj))

        if await self._zgoda(sid, w, len(pakiet)):
            nr = _next_nr()  # numbers are spent only on calls that really go out
            msg = replace(msg, nr=nr)
            delivery_id = self.link.submit(msg)
            rec.update(wyslano=True, delivery_id=delivery_id, nr=nr, wymuszone_bez_adresu=wymus)
            self.wyslane.append(s)
            where = "do eteru" if not isinstance(self.link, Outbox) else "do kolejki (łącze offline)"
            await self._say(sid, f"📡 Wysłano zgłoszenie #{nr} {where}. Odpowiedzi służb pojawią się w bloku 🆕 "
                                 "i pod /odpowiedzi.")
        else:
            await self._say(sid, "✋ Nie wysłano. Popraw wezwanie i wpisz je ponownie.")
        _append_jsonl("wyniki.jsonl", rec)

    async def _zgoda(self, sid: str, w: WynikSkrotu, n_bytes: int) -> bool:
        """session/request_permission (N6): a human approves every transmission."""
        if self.conn is None:
            return False
        tool = ToolCallUpdate(
            tool_call_id=f"t{next(self._ids)}", title=f"📡 Wysłać zgłoszenie ({n_bytes} B przez LoRa)?",
            kind="other", status="pending", content=_content(w.skrot),
        )
        options = [
            PermissionOption(option_id=OPT_SEND, name="📡 Wyślij", kind="allow_once"),
            PermissionOption(option_id=OPT_SKIP, name="✋ Nie wysyłaj", kind="reject_once"),
        ]
        resp = await self.conn.request_permission(session_id=sid, tool_call=tool, options=options)
        outcome = resp.outcome
        return getattr(outcome, "outcome", "") == "selected" and getattr(outcome, "option_id", "") == OPT_SEND


def podsumowanie(wyslane: list[dict]) -> str:
    if not wyslane:
        return "📊 Nie wysłano jeszcze żadnego zgłoszenia."
    n = len(wyslane)
    avg = lambda f: sum(f(s) for s in wyslane) / n  # noqa: E731
    return (
        f"📊 **Statystyki węzła** ({n} zgłoszeń)\n"
        f"- średnia redukcja słów: {avg(lambda s: s['skrot']['redukcja_slow_pct']):+.0f}%\n"
        f"- średnia redukcja bajtów vs UTF-8: {avg(lambda s: s['pakiet']['redukcja_vs_utf8_pct']):+.0f}%\n"
        f"- średnia zgodność faktów: {avg(lambda s: s['zgodnosc']['pct']):.0f}%\n"
        f"- czas LoRa łącznie: {sum(s['lora']['s_sedno'] for s in wyslane):.1f} s zamiast "
        f"{sum(s['lora']['s_utf8'] for s in wyslane):.1f} s (UTF-8)".replace(".", ",")
    )


async def main() -> None:
    from acp.stdio import stdio_streams

    output_stream, input_stream = await stdio_streams()
    sys.stdout = sys.stderr  # N7: anything printed by accident goes to stderr, not JSON-RPC
    await run_agent(NodeAgent(), input_stream, output_stream)


if __name__ == "__main__":
    asyncio.run(main())
