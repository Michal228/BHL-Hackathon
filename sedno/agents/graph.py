"""SEDNO multi-agent flow as a LangGraph graph (Skracacz + Weryfikator + code choice).

    START ─┬─> skracacz ──┐
           └─> fakty ─────┴─> porownanie ─> wybor ─┬─> END          (shortest variant that kept every fact)
                                ^                  ├─> poprawka ─┐  (round 2: Skracacz gets what was lost)
                                └──────────────────┼─────────────┘
                                                   └─> oryginal ─> END  (nothing passed / LLM down: N2)

- Agents (LLM) are the functions from sedno.agents.shrink; judging and picking are plain code (N1, N5).
- Weryfikator "fakty" runs in parallel with Skracacz and never sees the variants.
- Every node reports its work through the LangGraph stream writer: {"node", "agent", "phase", "message",
  "seconds", "data"}; while an LLM agent is writing, throttled {"phase": "progress", "tokens"} events
  carry the text generated so far (live view). skroc(on_step=...) forwards these events to the ACP node / Streamlit.

Diagram for README:  python -m sedno.agents.graph
"""
from __future__ import annotations

import asyncio
import re
import threading
import time
from typing import Annotated, Any, TypedDict

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph

from sedno.agents import shrink
from sedno.common import llm

RECURSION_LIMIT = 20  # rounds are capped by shrink.MAX_ROUNDS; this is only a safety net
PROGRESS_EVERY_S = 0.25  # live "the agent is writing" events, throttled


def _merge(a: dict | None, b: dict | None) -> dict:
    return {**(a or {}), **(b or {})}


def _first(a: str | None, b: str | None) -> str:
    return a or b or ""


class SkrotState(TypedDict, total=False):
    tekst: str
    warianty: dict            # zwiezly / krotki / minimalny
    fakty: list[str]
    oceny: dict               # variant -> [{fakt, ocena, fragment}]
    odrzucone: dict           # variant -> problems
    runda: int
    wybrany: str              # chosen variant or "oryginal"
    powod: str                # why the original is sent
    blad: Annotated[str, _first]          # LLM error (parallel nodes may both fail)
    czasy: Annotated[dict, _merge]        # parallel nodes write their own keys
    zrodla: Annotated[dict, _merge]


def _emit(node: str, agent: str, phase: str, message: str, **extra: Any) -> None:
    get_stream_writer()({"node": node, "agent": agent, "phase": phase, "message": message, **extra})


def _readable(partial_json: str, width: int = 140) -> str:
    """Partial JSON from the model -> readable tail for the UI ('zwiezly: Tamka 12, autobus…')."""
    text = re.sub(r"[{}\[\]]", " ", partial_json)
    text = re.sub(r'"(\w+)"\s*:\s*', r"\1: ", text).replace('"', "")
    text = " ".join(text.replace(" ,", ",").split())
    return text if len(text) <= width else "…" + text[-width:]


class _Streamer:
    """on_token for the LLM client: collects tokens (from a worker thread) and emits throttled
    {"phase": "progress"} events from the graph's event loop. Closed before the node reports "done"."""

    def __init__(self, node: str, agent: str):
        self.node, self.agent = node, agent
        self.loop, self.writer = asyncio.get_running_loop(), get_stream_writer()
        self.loop_thread = threading.get_ident()
        self.text, self.tokens, self.last, self.closed = "", 0, 0.0, False

    def __call__(self, delta: str) -> None:  # any thread
        if threading.get_ident() == self.loop_thread:
            self._add(delta)
        else:
            self.loop.call_soon_threadsafe(self._add, delta)

    def _add(self, delta: str) -> None:  # event loop thread
        if self.closed:
            return
        self.text += delta
        self.tokens += 1
        now = time.perf_counter()
        if now - self.last >= PROGRESS_EVERY_S:
            self.last = now
            self.writer({"node": self.node, "agent": self.agent, "phase": "progress", "tokens": self.tokens,
                         "message": _readable(self.text, width=600)})


def _suffix(runda: int) -> str:
    return "" if runda <= 1 else f"_{runda}"


# ---------- nodes ----------
async def skracacz(state: SkrotState) -> dict:
    _emit("skracacz", "skracacz", "start", "Skracam wezwanie (3 warianty)")
    stream = _Streamer("skracacz", "skracacz")
    try:
        res = await shrink._skracacz(state["tekst"], None, on_token=stream)
    except llm.LLMError as exc:
        stream.closed = True
        _emit("skracacz", "skracacz", "error", str(exc))
        return {"blad": f"LLM niedostępny: {exc}"}
    stream.closed = True
    _emit("skracacz", "skracacz", "done", "3 warianty", seconds=res.seconds, data=res.value.model_dump())
    return {"warianty": res.value.model_dump(), "czasy": {"skracacz": res.seconds}, "zrodla": {"skracacz": res.source}}


async def fakty(state: SkrotState) -> dict:
    _emit("fakty", "fakty", "start", "Wypisuję fakty z oryginału")
    stream = _Streamer("fakty", "fakty")
    try:
        res = await shrink._fakty(state["tekst"], on_token=stream)
    except llm.LLMError as exc:
        stream.closed = True
        _emit("fakty", "fakty", "error", str(exc))
        return {"blad": f"LLM niedostępny: {exc}"}
    stream.closed = True
    lista = [f.strip() for f in res.value.fakty if f.strip()]
    _emit("fakty", "fakty", "done", f"{len(lista)} faktów", seconds=res.seconds, data=lista)
    return {"fakty": lista, "czasy": {"fakty": res.seconds}, "zrodla": {"fakty": res.source}}


async def poprawka(state: SkrotState) -> dict:
    """Skracacz, round N: gets the facts that were lost and the information that was added."""
    runda = state.get("runda", 1) + 1
    lost, added = shrink._problems(state.get("odrzucone", {}))
    _emit("poprawka", "skracacz", "start", f"Runda {runda}, uwzględniam: {'; '.join(lost + added)}")
    stream = _Streamer("poprawka", "skracacz")
    try:
        res = await shrink._skracacz(state["tekst"], (lost, added), on_token=stream)
    except llm.LLMError as exc:
        stream.closed = True
        _emit("poprawka", "skracacz", "error", str(exc))
        return {"runda": runda, "blad": f"LLM niedostępny: {exc}"}
    stream.closed = True
    key = "skracacz" + _suffix(runda)
    _emit("poprawka", "skracacz", "done", f"3 warianty (runda {runda})", seconds=res.seconds, data=res.value.model_dump())
    return {"runda": runda, "warianty": res.value.model_dump(), "czasy": {key: res.seconds}, "zrodla": {key: res.source}}


async def porownanie(state: SkrotState) -> dict:
    if state.get("blad") or not state.get("fakty"):
        return {}  # nothing to compare - wybor routes to the original
    runda = state.get("runda", 1)
    _emit("porownanie", "porownanie", "start", "Porównuję warianty z faktami")
    warianty = shrink.Warianty(**state["warianty"])
    stream = _Streamer("porownanie", "porownanie")
    try:
        res = await shrink._porownaj(state["fakty"], warianty, on_token=stream)
    except llm.LLMError as exc:
        stream.closed = True
        _emit("porownanie", "porownanie", "error", str(exc))
        return {"blad": f"LLM niedostępny: {exc}"}
    stream.closed = True
    oceny, odrzucone = shrink.judge(state["fakty"], warianty, res.value)
    verdicts = ", ".join(f"{n} {'✗' if n in odrzucone else '✓'}" for n in shrink.VARIANTS)
    _emit("porownanie", "porownanie", "done", verdicts, seconds=res.seconds,
          data={"oceny": oceny, "odrzucone": odrzucone})
    key = "porownanie" + _suffix(runda)
    return {"oceny": oceny, "odrzucone": odrzucone, "czasy": {key: res.seconds}, "zrodla": {key: res.source}}


def wybor(state: SkrotState) -> dict:
    """Code, not a model: the shortest variant that kept every fact and added nothing."""
    if state.get("blad"):
        return {"powod": state["blad"]}
    if not state.get("fakty"):
        return {"powod": "Weryfikator nie wypisał faktów"}
    best = shrink.pick(shrink.Warianty(**state["warianty"]), state.get("odrzucone", {}))
    if best:
        _emit("wybor", "wybor", "done", f"Wybrano „{best}”: najkrótszy zgodny wariant")
        return {"wybrany": best}
    _emit("wybor", "wybor", "done", "Żaden wariant nie przeszedł")
    return {"powod": "Żaden wariant nie przeszedł weryfikacji"}


def oryginal(state: SkrotState) -> dict:
    _emit("oryginal", "wybor", "done", f"Wysyłam oryginał (N2): {state.get('powod', '')}")
    return {"wybrany": "oryginal"}


def route(state: SkrotState) -> str:
    if state.get("wybrany"):
        return "koniec"
    if state.get("blad") or not state.get("fakty") or state.get("runda", 1) >= shrink.MAX_ROUNDS:
        return "oryginal"
    return "poprawka"


def build_graph():
    g = StateGraph(SkrotState)
    for name, fn in (("skracacz", skracacz), ("fakty", fakty), ("porownanie", porownanie),
                     ("wybor", wybor), ("poprawka", poprawka), ("oryginal", oryginal)):
        g.add_node(name, fn)
    g.add_edge(START, "skracacz")
    g.add_edge(START, "fakty")
    g.add_edge(["skracacz", "fakty"], "porownanie")   # waits for both agents
    g.add_edge("poprawka", "porownanie")
    g.add_edge("porownanie", "wybor")
    g.add_conditional_edges("wybor", route, {"koniec": END, "poprawka": "poprawka", "oryginal": "oryginal"})
    g.add_edge("oryginal", END)
    return g.compile()


GRAPH = build_graph()


async def run(tekst: str, on_step: shrink.StepCallback | None = None) -> shrink.WynikSkrotu:
    """Run the graph; forward every node event to on_step. Never raises because of the LLM."""
    tekst = " ".join(tekst.split())
    t0 = time.perf_counter()
    state: dict = {}
    try:
        async for mode, chunk in GRAPH.astream({"tekst": tekst, "runda": 1}, {"recursion_limit": RECURSION_LIMIT},
                                               stream_mode=["custom", "values"]):
            if mode == "custom":
                await shrink._emit(on_step, **chunk)
            else:
                state = chunk
    except Exception as exc:  # demo must not crash: any unexpected error -> send the original (N2)
        state = {**state, "wybrany": "oryginal", "powod": f"Błąd przepływu: {type(exc).__name__}: {exc}"}
        await shrink._emit(on_step, node="oryginal", agent="wybor", phase="error", message=state["powod"])

    czasy = {**state.get("czasy", {}), "razem": time.perf_counter() - t0}
    odrzucone = dict(state.get("odrzucone", {}))
    wybrany = state.get("wybrany", "oryginal")
    if wybrany == "oryginal":
        odrzucone.setdefault("_powod", [state.get("powod", "")])
        skrot = tekst
    else:
        skrot = state["warianty"][wybrany]
    return shrink.WynikSkrotu(tekst, skrot, wybrany, state.get("fakty", []), state.get("oceny", {}), odrzucone,
                              state.get("runda", 1), czasy, state.get("zrodla", {}))


def mermaid() -> str:
    return GRAPH.get_graph().draw_mermaid()


if __name__ == "__main__":
    print(mermaid())
