"""Pure helpers for app/agents_live.py: graph state from agent events and the data for the animated graph.

No Streamlit here, so everything is unit-tested directly (tests/test_agents_live.py).
An event is what sedno.agents.graph sends to on_step:
{"node", "agent", "phase": "start"|"done"|"error", "message", "seconds"?, "data"?} (+ "t" added by the page).
"""
from __future__ import annotations

NODES = {  # graph node -> (label, role); the same names as in sedno/agents/graph.py
    "skracacz": ("✂️ Skracacz", "Agent LLM: 3 warianty skrótu"),
    "fakty": ("🔎 Weryfikator: fakty", "Agent LLM: fakty z oryginału, nie widzi wariantów"),
    "porownanie": ("⚖️ Weryfikator: porównanie", "Agent LLM: każdy wariant vs fakty"),
    "wybor": ("🧮 Wybór", "Kod, nie model: najkrótszy zgodny wariant"),
    "poprawka": ("🔁 Poprawka", "Skracacz, runda 2: dostaje listę zgubionych faktów"),
    "oryginal": ("📄 Oryginał", "N2: nic nie przeszło, wysyłamy oryginał"),
}
ENDPOINTS = {"START": ("▶ start", "Wezwanie od operatora"), "END": ("🏁 koniec", "Tekst do wysłania")}
ALL_NODES = ["START", *NODES, "END"]  # layout of the nodes is in app/flow_graph.py (POS)
EDGES = [  # (from, to, label) - the same edges as build_graph()
    ("START", "skracacz", ""), ("START", "fakty", ""),
    ("skracacz", "porownanie", ""), ("fakty", "porownanie", ""),
    ("porownanie", "wybor", ""), ("wybor", "END", "wybrano"),
    ("wybor", "poprawka", "nic nie przeszło"), ("poprawka", "porownanie", ""),
    ("wybor", "oryginal", "N2"), ("oryginal", "END", ""),
]
PHASE_ICONS = {"start": "⏳", "done": "✅", "error": "❌"}
AGENT_LABELS = {"skracacz": "Skracacz", "fakty": "Weryfikator: fakty",
                "porownanie": "Weryfikator: porównanie", "wybor": "Wybór"}


def node_states(events: list[dict]) -> dict[str, str]:
    """State of every graph node after `events`: idle / running / done / error (last event wins).

    porownanie and wybor emit nothing when an agent failed, so they count as done once a later node ran.
    """
    states = {name: "idle" for name in NODES}
    for e in events:
        states[e["node"]] = {"start": "running", "progress": "running", "done": "done",
                             "error": "error"}.get(e["phase"], "idle")
    if any(states[n] != "idle" for n in ("wybor", "poprawka", "oryginal")):
        for passed in ("porownanie", "wybor"):
            if states[passed] == "idle":
                states[passed] = "done"
    return states


def taken_edges(events: list[dict], finished: bool) -> set[tuple[str, str]]:
    """Edges the run has already gone through."""
    seen = {n for n, s in node_states(events).items() if s != "idle"}
    taken = {(a, b) for a, b, _ in EDGES if b in seen and (a in seen or a == "START")}
    if finished:
        taken.add(("oryginal", "END") if "oryginal" in seen else ("wybor", "END"))
    return taken


def node_status(events: list[dict], node: str, finished: bool = False) -> str:
    """Status of any node, START and END included."""
    if node == "START":
        return "done" if events else "idle"
    if node == "END":
        return "done" if finished else "idle"
    return node_states(events)[node]


def node_summary(events: list[dict], node: str, finished: bool = False) -> dict:
    """Hover info of one node: role, status, total seconds, last message (short output)."""
    label, role = NODES.get(node) or ENDPOINTS[node]
    own = [e for e in events if e["node"] == node]
    status = node_status(events, node, finished)
    seconds = sum(e.get("seconds") or 0 for e in own if e["phase"] == "done")
    return {"label": label, "role": role, "status": status, "seconds": seconds,
            "output": own[-1]["message"] if own else ""}


def _count(events: list[dict], node: str, key: str) -> str:
    """Short description of what a finished node passed on (for edge labels)."""
    done = [e for e in events if e["node"] == node and e["phase"] == "done"]
    if not done:
        return ""
    data = done[-1].get("data")
    if key == "fakty" and isinstance(data, list):
        return f"{len(data)} faktów"
    if key == "warianty":
        return "3 nowe warianty" if node == "poprawka" else "3 warianty"
    if key == "werdykt" and isinstance(data, dict):
        return " ".join("✗" if n in data.get("odrzucone", {}) else "✓" for n in ("zwiezly", "krotki", "minimalny"))
    return ""


def edge_label(a: str, b: str, events: list[dict], finished: bool) -> str:
    """What flows over the edge a -> b once it was used (data between agents)."""
    if (a, b) in (("skracacz", "porownanie"), ("poprawka", "porownanie")):
        return _count(events, a, "warianty")
    if (a, b) == ("fakty", "porownanie"):
        return _count(events, a, "fakty")
    if (a, b) == ("porownanie", "wybor"):
        return _count(events, a, "werdykt")
    return next(label for x, y, label in EDGES if (x, y) == (a, b))


def edge_state(a: str, b: str, events: list[dict], finished: bool) -> str:
    """idle / taken (data went this way) / active (data flows into a node that is working right now)."""
    round2 = node_status(events, "poprawka") != "idle"
    if node_status(events, b, finished) == "running" and (a == "START" or node_status(events, a) == "done"):
        if not (round2 and a == "skracacz"):  # in round 2 the comparison gets the new variants from poprawka
            return "active"
    return "taken" if (a, b) in taken_edges(events, finished) else "idle"


def flow_data(events: list[dict], finished: bool = False, selected: str | None = None,
              now: float | None = None, live: bool = False) -> dict:
    """Everything the React Flow graph (app/flow_graph.py) needs to draw the graph after `events`."""
    nodes = []
    for n in ALL_NODES:
        s = node_summary(events, n, finished)
        status = "skipped" if finished and s["status"] == "idle" else s["status"]
        starts = [e["t"] for e in events if e["node"] == n and e["phase"] == "start" and "t" in e]
        own = [e for e in events if e["node"] == n]
        writing = bool(own) and own[-1]["phase"] == "progress"
        nodes.append({"id": n, "label": s["label"], "role": s["role"], "status": status,
                      "seconds": round(s["seconds"], 1), "output": s["output"][-600:],
                      "tokens": own[-1].get("tokens", 0) if writing else 0, "writing": writing,
                      "started": starts[-1] if starts else None, "selected": n == selected})
    edges = [{"from": a, "to": b, "state": edge_state(a, b, events, finished),
              "label": edge_label(a, b, events, finished)} for a, b, _ in EDGES]
    last_t = max((e.get("t", 0.0) for e in events), default=0.0)
    return {"nodes": nodes, "edges": edges, "now": now if now is not None else last_t, "live": live}


def timeline_line(e: dict) -> str:
    """One timeline row: icon, agent, message, seconds."""
    secs = f" · {e['seconds']:.1f} s" if e.get("seconds") is not None else ""
    return f"{PHASE_ICONS.get(e['phase'], '•')} **{AGENT_LABELS.get(e['agent'], e['agent'])}**: {e['message']}{secs}"


def verdict_rows(oceny: dict[str, list[dict]]) -> list[dict]:
    """porownanie data -> one row per fact with a ✓ / ≠ / ✗ mark per variant."""
    marks = {"zachowany": "✓", "zmieniony": "≠", "brak": "✗"}
    names = list(oceny)
    facts = [r["fakt"] for r in oceny[names[0]]] if names else []
    return [{"fakt": f, **{n: marks.get(oceny[n][i]["ocena"], "?") for n in names}} for i, f in enumerate(facts)]
