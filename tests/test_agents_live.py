"""Tests for the live agents page (app/agents_live.py + app/agents_view.py) with a fake LLM (no Ollama)."""
import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from app import agents_view as view
from sedno.agents import shrink
from tests.test_shrink import ALL_FAIL, ALL_OK, FAKTY, WARIANTY, FakeLLM

APP = Path(__file__).resolve().parents[1] / "app" / "agents_live.py"


# ---------- pure helpers ----------
def ev(node, phase, agent=None, message="", **extra):
    return {"node": node, "agent": agent or node, "phase": phase, "message": message, **extra}


EVENTS = [ev("skracacz", "start"), ev("fakty", "start"),
          ev("skracacz", "done", message="3 warianty", seconds=1.5, data=WARIANTY),
          ev("fakty", "error", message="Ollama niedostępna")]


def test_node_states_at_each_step():
    assert view.node_states(EVENTS[:1])["skracacz"] == "running"
    states = view.node_states(EVENTS)
    assert states == {"skracacz": "done", "fakty": "error", "porownanie": "idle",
                      "wybor": "idle", "poprawka": "idle", "oryginal": "idle"}
    assert view.node_states([ev("poprawka", "start", "skracacz")])["poprawka"] == "running"


def test_original_path_edges():
    events = [ev("skracacz", "error"), ev("fakty", "error"), ev("oryginal", "done", "wybor")]
    taken = view.taken_edges(events, finished=True)
    assert {("porownanie", "wybor"), ("wybor", "oryginal"), ("oryginal", "END")} <= taken
    assert ("wybor", "END") not in taken and ("wybor", "poprawka") not in taken


def test_flow_data_states_labels_and_active_edges():
    timed = [{**e, "t": float(i)} for i, e in enumerate(EVENTS[:3])]   # skracacz done, fakty still running
    d = view.flow_data(timed, selected="fakty", now=5.0, live=True)
    nodes = {n["id"]: n for n in d["nodes"]}
    assert nodes["START"]["status"] == "done" and nodes["skracacz"]["status"] == "done"
    assert nodes["fakty"]["status"] == "running" and nodes["fakty"]["started"] == 1.0
    assert nodes["fakty"]["selected"] and not nodes["skracacz"]["selected"]
    assert nodes["skracacz"]["seconds"] == 1.5 and nodes["skracacz"]["output"] == "3 warianty"
    edges = {(e["from"], e["to"]): e for e in d["edges"]}
    assert edges[("START", "fakty")]["state"] == "active"          # data flows into the working agent
    assert edges[("START", "skracacz")]["state"] == "taken"
    assert edges[("skracacz", "porownanie")]["label"] == "3 warianty"
    assert edges[("porownanie", "wybor")]["state"] == "idle"
    assert d["now"] == 5.0 and d["live"]


def test_flow_data_marks_unused_nodes_as_skipped_when_finished():
    events = [ev("skracacz", "error"), ev("fakty", "error"), ev("oryginal", "done", "wybor")]
    nodes = {n["id"]: n["status"] for n in view.flow_data(events, finished=True)["nodes"]}
    assert nodes["poprawka"] == "skipped" and nodes["oryginal"] == "done" and nodes["END"] == "done"


def test_round_two_feeds_comparison_from_poprawka_not_skracacz():
    events = [ev("skracacz", "done"), ev("fakty", "done", data=FAKTY), ev("porownanie", "done"),
              ev("wybor", "done"), ev("poprawka", "done", "skracacz"), ev("porownanie", "start")]
    edges = {(e["from"], e["to"]): e for e in view.flow_data(events)["edges"]}
    assert edges[("poprawka", "porownanie")]["state"] == "active"
    assert edges[("fakty", "porownanie")]["state"] == "active"     # facts are still the reference
    assert edges[("skracacz", "porownanie")]["state"] == "taken"
    assert edges[("fakty", "porownanie")]["label"] == f"{len(FAKTY)} faktów"


def test_verdict_rows():
    oceny = {n: [{"fakt": f, "ocena": "zachowany", "fragment": ""} for f in FAKTY] for n in shrink.VARIANTS}
    oceny["minimalny"][3]["ocena"] = "brak"
    rows = view.verdict_rows(oceny)
    assert rows[3] == {"fakt": FAKTY[3], "zwiezly": "✓", "krotki": "✓", "minimalny": "✗"}


# ---------- the page (AppTest) ----------
@pytest.fixture
def page(monkeypatch, tmp_path):
    """Fake LLM + last_run.json in tmp_path; returns a function that clicks run and gives the AppTest."""
    last_run = tmp_path / "last_run.json"
    monkeypatch.setenv("SEDNO_LAST_RUN", str(last_run))
    monkeypatch.setenv("SEDNO_SYNC_RUN", "1")
    monkeypatch.setattr(shrink.llm, "is_available", lambda timeout=2.0: False)

    def click_run(porownania):
        monkeypatch.setattr(shrink.llm, "ask_json", FakeLLM(porownania))
        at = AppTest.from_file(str(APP), default_timeout=120).run()
        assert not at.exception
        at.button(key="run").click().run()
        assert not at.exception
        return at, last_run
    return click_run


def test_run_shows_shortcut_and_saves(page):
    at, last_run = page([ALL_OK])
    assert WARIANTY["minimalny"] in at.success[0].value
    record = json.loads(last_run.read_text(encoding="utf-8"))
    assert record["wynik"]["wariant"] == "minimalny"
    assert {e["node"] for e in record["events"]} >= {"skracacz", "fakty", "porownanie", "wybor"}
    assert all("t" in e for e in record["events"])
    assert at.slider(key="step").value == sum(1 for e in record["events"] if e["phase"] != "progress")


def test_nothing_passes_shows_original_warning(page):
    at, last_run = page([ALL_FAIL, ALL_FAIL])
    assert not at.success
    assert "oryginał" in at.warning[0].proto.title.lower()
    assert json.loads(last_run.read_text(encoding="utf-8"))["wynik"]["wariant"] == "oryginal"


def test_selecting_node_shows_its_details(page):
    at, _ = page([ALL_OK])
    at.segmented_control(key="node_pick").set_value("fakty").run()
    assert not at.exception
    text = " ".join(m.value for m in at.markdown)
    assert all(f in text for f in FAKTY)

    at.segmented_control(key="node_pick").set_value("porownanie").run()
    assert at.table and "minimalny" in at.table[0].value.columns


def test_step_slider_rewinds_graph(page):
    at, _ = page([ALL_OK])
    at.segmented_control(key="node_pick").set_value("porownanie").run()
    at.slider(key="step").set_value(1).run()
    assert not at.exception
    text = " ".join(m.value for m in at.markdown)
    assert "Ten węzeł jeszcze nie pracował." in text


def test_replay_works_without_llm(page, monkeypatch):
    at, _ = page([ALL_OK])
    monkeypatch.setattr(shrink.llm, "ask_json", FakeLLM([], down=True))
    at.button(key="replay_btn").click().run()
    assert not at.exception
    assert WARIANTY["minimalny"] in at.success[0].value


def test_react_flow_state_colours_animation_and_typing():
    from app import flow_graph as fg
    timed = [{**e, "t": float(i)} for i, e in enumerate(EVENTS[:3])]
    timed.append({**ev("fakty", "progress", message="miejsce: Tamka 12, autobus", tokens=17), "t": 3.0})
    state = fg.to_state(view.flow_data(timed, selected="skracacz", now=6.0, live=True))
    nodes = {n.id: n for n in state.nodes}
    assert nodes["fakty"].style["border"].endswith("#f08c00") and "boxShadow" in nodes["fakty"].style
    assert "✍️ 17 tok" in nodes["fakty"].data["content"] and "Tamka 12, autobus▍" in nodes["fakty"].data["content"]
    assert "⏱ 5,0 s" in nodes["fakty"].data["content"]                   # started at t=1, now=6
    assert nodes["skracacz"].style["border"].endswith("#2f9e44") and nodes["skracacz"].style["outline"]
    edges = {e.id: e for e in state.edges}
    assert edges["START-fakty"].animated and not edges["START-skracacz"].animated
    assert edges["skracacz-porownanie"].label == "3 warianty"
    moved = fg.to_state(view.flow_data(timed), positions={"fakty": (5, 5)})
    assert {n.id: n.position for n in moved.nodes}["fakty"] == {"x": 5, "y": 5}
