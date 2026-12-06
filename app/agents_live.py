"""SEDNO: the multi-agent LangGraph graph, visualised live, smoothly and interactively.

Run:  .venv/bin/streamlit run app/agents_live.py

How it works (simple on purpose, the team explains it to the jury):
- "▶ Uruchom agentów" starts the graph (sedno/agents/graph.py) in a background thread; every node event
  is appended to a shared list (job["events"]).
- A Streamlit fragment re-runs every 0.4 s and sends the current events to ONE animated component
  (app/flow_graph.py: React Flow, same key) - the browser keeps the drawing and animates the changes (no flicker).
- When the run ends it is saved to var/agents/last_run.json; "📼" replays it smoothly without Ollama.
- After the run: click a card (or pick a node below) for its full input/output, move "Krok" to step through it.
Pure helpers (state of nodes/edges, labels) live in app/agents_view.py.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import time
from dataclasses import asdict
from pathlib import Path

import streamlit as st

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(REPO_ROOT))  # make `sedno` importable when run with `streamlit run app/...`

from flow_graph import flow_graph  # noqa: E402
from agents_view import ALL_NODES, ENDPOINTS, NODES, flow_data, timeline_line, verdict_rows  # noqa: E402
from sedno.agents.graph import mermaid, run  # noqa: E402
from sedno.agents.shrink import WynikSkrotu  # noqa: E402
from sedno.common import llm, stats  # noqa: E402
from sedno.node import transport  # noqa: E402
from sedno.node.acp_server import fact_table  # noqa: E402

LAST_RUN = Path(os.getenv("SEDNO_LAST_RUN", REPO_ROOT / "var" / "agents" / "last_run.json"))
SYNC = os.getenv("SEDNO_SYNC_RUN") == "1"  # tests: run in the script thread (AppTest does not tick fragments)
EXAMPLES = REPO_ROOT / "tests" / "fixtures" / "wezwania_b.jsonl"
REFRESH_S = 0.4
DEFAULT_TEXT = ("pomocy jesteśmy na Tamce 12 autobus wjechał do wody jest tam kobieta w ciąży i starsza pani "
                "na wózku kierowca uderzył się w głowę i krwawi ludzie nie mogą wyjść drzwi się zablokowały")
LABELS = {n: (NODES.get(n) or ENDPOINTS[n])[0] for n in ALL_NODES}


# ---------- runs ----------
def save_run(tekst: str, events: list[dict], wynik: WynikSkrotu, path: Path = LAST_RUN) -> dict:
    """Write the run (text, events with relative time `t`, result) to JSON and return it."""
    record = {"tekst": tekst, "events": events, "wynik": asdict(wynik)}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return record


def start_job(tekst: str) -> dict:
    """Run the agent graph; events land in job["events"] as they happen (thread-safe list appends)."""
    job = {"tekst": tekst, "events": [], "t0": time.perf_counter(), "wynik": None, "error": None, "done": False}

    def on_step(e: dict) -> None:
        job["events"].append({**e, "t": round(time.perf_counter() - job["t0"], 3)})

    def work() -> None:
        try:
            job["wynik"] = asyncio.run(run(tekst, on_step=on_step))
        except Exception as exc:  # shown in the UI, never as a traceback
            job["error"] = exc
        job["done"] = True

    if SYNC:
        work()
    else:
        threading.Thread(target=work, daemon=True).start()
    return job


def finish(record: dict | None, error: Exception | None = None) -> None:
    """Switch the page to the 'finished' view (slider + details) and rerun the whole app."""
    st.session_state.mode = "done" if record else "idle"
    st.session_state.record = record
    st.session_state.error = str(error) if error else None
    if record:
        st.session_state.step = sum(1 for e in record["events"] if e["phase"] != "progress")


# ---------- the animated graph (always ONE fragment at ONE place -> never remounted, no jumps) ----------
def key_steps(events: list[dict]) -> list[int]:
    """Indexes of key events (start/done/error); the token stream in between is not a slider step."""
    return [i for i, e in enumerate(events) if e["phase"] != "progress"] or [len(events) - 1]


def current_view() -> tuple[list[dict], bool, float | None, bool, str]:
    """(events to show, finished, now, live, caption) for the current mode; switches mode when a run ends."""
    mode = st.session_state.mode
    if mode == "live":
        job = st.session_state.job
        if job["done"]:
            record = save_run(job["tekst"], job["events"], job["wynik"]) if job["wynik"] else None
            finish(record, job["error"])
            st.rerun()  # whole app: the details and the result appear below the graph
        now = time.perf_counter() - job["t0"]
        return list(job["events"]), False, now, True, f"🤖 Agenci pracują… {now:.0f} s"
    if mode == "replay":
        rp = st.session_state.replay
        clock = (time.perf_counter() - rp["start"]) * rp["speed"]
        events = [e for e in rp["record"]["events"] if e.get("t", 0) <= clock]
        if len(events) == len(rp["record"]["events"]):
            finish(rp["record"])
            st.session_state.replaying = True
            st.rerun()
        return events, False, clock, True, f"📼 nagranie ({rp['speed']:.0f}×): {rp['record']['tekst'][:70]}…"
    record = st.session_state.get("record")
    if mode == "done" and record:
        keys = key_steps(record["events"])
        step = min(st.session_state.get("step", len(keys)), len(keys))
        caption = f"📼 nagranie: {record['tekst'][:70]}…" if st.session_state.get("replaying") else \
            f"✅ Gotowe w {record['wynik']['czasy'].get('razem', 0):.1f} s · krok {step}/{len(keys)} (suwak pod grafem)"
        return record["events"][:keys[step - 1] + 1], step == len(keys), None, False, caption
    return [], False, None, False, "Wpisz wezwanie i kliknij ▶. Pomarańczowa karta = agent pracuje, kreski = dane płyną."


def graph_area() -> None:
    """The graph and the timeline. Runs as a fragment: every REFRESH_S s while agents work / a recording plays."""
    events, finished, now, live, caption = current_view()
    st.caption(caption + " · przeciągaj węzły, kółkiem przybliżaj, kliknij węzeł po szczegóły")
    state = flow_graph(flow_data(events, finished, st.session_state.get("node_pick"), now, live),
                       key="flow", positions=st.session_state.get("flow_pos"))
    st.session_state.flow_pos = {n.id: (n.position["x"], n.position["y"]) for n in state.nodes}
    clicked = state.selected_id
    if clicked in ALL_NODES and clicked != st.session_state.get("node_pick") and st.session_state.mode == "done":
        st.session_state.node_pick = clicked
        st.rerun()  # whole app: the details panel lives below the fragment
    timeline(events)


def timeline(events: list[dict], height: int = 200) -> None:
    """Event log: time since start, agent, what it did (newest at the top)."""
    rows = [f"`{e.get('t', 0):5.1f}s` " + timeline_line(e) for e in events if e["phase"] != "progress"]
    with st.expander(f"Oś czasu ({len(rows)} kroków)", expanded=True):
        with st.container(height=height, border=False):
            st.markdown("  \n".join(reversed(rows)) or "Czekam na uruchomienie…")


# ---------- details after the run ----------
def show_details(node: str, events: list[dict], record: dict, finished: bool) -> None:
    """Full input/output of one node, from the events seen up to the current step."""
    own = [e for e in events if e["node"] == node]
    w = WynikSkrotu(**record["wynik"])
    st.markdown("  \n".join(timeline_line(e) for e in own) or "Ten węzeł jeszcze nie pracował.")
    if node in ("START", "skracacz", "fakty"):
        st.caption("Wejście: wezwanie")
        st.code(record["tekst"], language=None, wrap_lines=True)
    for e in own:
        data = e.get("data")
        if e["phase"] != "done" or not data:
            continue
        if node in ("skracacz", "poprawka"):
            st.table([{"wariant": k, "słowa": len(v.split()), "tekst": v} for k, v in data.items()])
        elif node == "fakty":
            st.markdown("\n".join(f"{i}. {f}" for i, f in enumerate(data, 1)))
        elif node == "porownanie":
            st.table(verdict_rows(data["oceny"]))
            for name, problems in data["odrzucone"].items():
                st.markdown(f"❌ **{name}**: " + "; ".join(problems))
    if node in ("wybor", "oryginal", "END") and finished:
        st.markdown(f"Wybrany wariant: **{w.wariant}**  \nTekst do wysłania: {w.skrot}")
        if w.wariant == "oryginal":
            st.markdown(f"Powód: {w.odrzucone.get('_powod', [''])[0]}")


def show_result(record: dict) -> None:
    """Chosen text, metrics and details of a finished run."""
    w = WynikSkrotu(**record["wynik"])
    if w.wariant == "oryginal":
        st.warning(w.skrot, title=f"Wysłano oryginał (N2): {w.odrzucone.get('_powod', [''])[0]}")
    else:
        st.success(w.skrot, title=f"Wysłano skrót, wariant „{w.wariant}”")
    before, after = len(w.oryginal.split()), len(w.skrot.split())
    with st.container(horizontal=True):
        st.metric("Słowa", f"{before} → {after}", border=True)
        st.metric("Redukcja", f"{100 * (1 - after / before):.0f}%" if before else "0%", border=True)
        st.metric("Runda", w.runda, border=True)
        st.metric("Czas razem", f"{w.czasy.get('razem', 0):.1f} s", border=True)
    with st.expander(f"Fakty i zgodność ({len(w.fakty)} faktów)"):
        st.markdown("\n".join(f"- {f}" for f in w.fakty) or "Brak faktów.")
        st.markdown(fact_table(w) or "Tabela zgodności: brak (wysłano oryginał).")
    with st.expander("Karta statystyk", expanded=True):
        pakiet, real = transport.encode(transport.make_call(1, 0, w.skrot, oryginal=w.wariant == "oryginal"))
        st.code(stats.karta(stats.staty(w, pakiet)), language=None)
        if not real:
            st.caption("Rozmiar pakietu szacunkowy (brak kodeka).")


def finished_view(record: dict) -> None:
    """Below the graph after a run: step slider, node details, result."""
    keys = key_steps(record["events"])
    total = len(keys)
    if total > 1:
        st.slider("Krok", 1, total, key="step", help="Cofnij graf do dowolnego kroku agentów")
    step = min(st.session_state.get("step", total), total)
    events = record["events"][:keys[step - 1] + 1]
    node = st.segmented_control("Szczegóły węzła (albo kliknij kartę na grafie)", ALL_NODES,
                                format_func=LABELS.get, key="node_pick")
    if node:
        with st.container(border=True):
            st.markdown(f"**{LABELS[node]}**: {(NODES.get(node) or ENDPOINTS[node])[1]}")
            show_details(node, events, record, step == total)
    show_result(record)


# ---------- page ----------
@st.cache_data(ttl=15, show_spinner=False)
def ollama_ok() -> bool:
    return llm.is_available()


def load_examples() -> dict[str, str]:
    """Example calls from the fixtures: short label -> text."""
    if not EXAMPLES.exists():
        return {}
    rows = [json.loads(line) for line in EXAMPLES.read_text(encoding="utf-8").splitlines() if line.strip()]
    return {f"{r['id']}: {r['tekst'][:60]}…": r["tekst"] for r in rows}


def set_example() -> None:
    st.session_state.tekst = load_examples()[st.session_state.example]


def sidebar() -> float:
    with st.sidebar:
        st.markdown(f"**Model:** `{llm.SETTINGS['model']}`")
        if ollama_ok():
            st.badge("Ollama działa", icon=":material/check_circle:", color="green")
        else:
            st.badge("Ollama niedostępna", icon=":material/error:", color="red")
            st.caption("Uruchom agentów i tak: wynik to oryginał (N2). Nagranie działa bez Ollamy.")
        st.markdown("**Agenci**\n"
                    "- ✂️ **Skracacz**: 3 warianty skrótu\n"
                    "- 🔎 **Weryfikator: fakty**: wypisuje fakty, nigdy nie widzi wariantów\n"
                    "- ⚖️ **Weryfikator: porównanie**: każdy wariant vs fakty\n"
                    "- 🧮 **Wybór**: kod, nie model\n"
                    "- 🔁 **Poprawka**: runda 2 z listą zgubionych faktów\n"
                    "- 📄 **Oryginał**: N2, gdy nic nie przeszło")
        return st.slider("Prędkość nagrania", 1.0, 20.0, 5.0, step=1.0, format="%.0fx")


def main() -> None:
    st.set_page_config(page_title="SEDNO: agenci na żywo", page_icon="🛰️", layout="wide")
    st.session_state.setdefault("tekst", DEFAULT_TEXT)
    st.session_state.setdefault("mode", "idle")  # idle | live | replay | done
    st.title("SEDNO: agenci na żywo")
    speed = sidebar()

    examples = load_examples()
    if examples:
        st.selectbox("Przykładowe wezwanie", list(examples), index=None, key="example",
                     placeholder="Wybierz przykład…", on_change=set_example)
    tekst = st.text_area("Wezwanie", key="tekst", height=100)
    busy = st.session_state.mode in ("live", "replay")
    with st.container(horizontal=True):
        start = st.button("▶ Uruchom agentów", type="primary", key="run", disabled=busy)
        play = st.button("📼 Odtwórz ostatni przebieg", key="replay_btn", disabled=busy)

    if start and tekst.strip():
        st.session_state.node_pick, st.session_state.replaying, st.session_state.error = None, False, None
        st.session_state.job = start_job(tekst)
        st.session_state.mode = "live"
        if SYNC:  # tests: the job is already finished
            job = st.session_state.job
            finish(save_run(tekst, job["events"], job["wynik"]) if job["wynik"] else None, job["error"])
    elif start:
        st.warning("Wpisz treść wezwania.")
    elif play:
        if not LAST_RUN.exists():
            st.info("Brak nagrania: najpierw uruchom agentów.")
        else:
            record = json.loads(LAST_RUN.read_text(encoding="utf-8"))
            st.session_state.node_pick, st.session_state.error = None, None
            if SYNC:
                finish(record)
                st.session_state.replaying = True
            else:
                st.session_state.replay = {"record": record, "start": time.perf_counter(), "speed": speed}
                st.session_state.mode = "replay"

    busy = st.session_state.mode in ("live", "replay")
    st.fragment(run_every=REFRESH_S if busy else None)(graph_area)()
    if st.session_state.get("error"):
        st.error(f"Agenci nie dokończyli pracy: {st.session_state.error}")
    if st.session_state.mode == "done" and st.session_state.get("record"):
        finished_view(st.session_state.record)

    with st.expander("Graf LangGraph (mermaid)"):
        st.code(mermaid(), language="mermaid")


if __name__ == "__main__":  # streamlit runs the script as __main__; tests import agents_view only
    main()
