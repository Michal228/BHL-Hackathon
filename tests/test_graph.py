"""LangGraph flow: node order, parallel agents, round 2, fallbacks to the original (N2)."""
import asyncio

import pytest

from sedno.agents import graph, shrink
from tests.test_shrink import ALL_FAIL, ALL_OK, FAKTY, MIN_LOSES_WHEELCHAIR, TEKST, WARIANTY, FakeLLM


@pytest.fixture
def fake(monkeypatch):
    def install(*args, **kwargs):
        f = FakeLLM(*args, **kwargs)
        monkeypatch.setattr(shrink.llm, "ask_json", f)
        return f
    return install


def run_events(tekst=TEKST):
    events = []
    w = asyncio.run(graph.run(tekst, on_step=events.append))
    return w, events


def nodes_done(events):
    return [e["node"] for e in events if e["phase"] == "done"]


def test_graph_shape():
    g = graph.GRAPH.get_graph()
    edges = {(e.source, e.target) for e in g.edges}
    assert {("__start__", "skracacz"), ("__start__", "fakty"), ("skracacz", "porownanie"),
            ("fakty", "porownanie"), ("poprawka", "porownanie"), ("porownanie", "wybor"),
            ("wybor", "poprawka"), ("wybor", "oryginal"), ("wybor", "__end__"), ("oryginal", "__end__")} <= edges
    assert "flowchart" in graph.mermaid() or "graph TD" in graph.mermaid()


def test_happy_path_runs_agents_in_parallel_then_judges(fake):
    fake([ALL_OK])
    w, events = run_events()
    assert w.wariant == "minimalny" and w.skrot == WARIANTY["minimalny"] and w.fakty == FAKTY
    starts = [e["node"] for e in events if e["phase"] == "start"]
    assert set(starts[:2]) == {"skracacz", "fakty"}          # both start before anything finishes
    assert nodes_done(events)[-2:] == ["porownanie", "wybor"]
    assert set(w.czasy) >= {"skracacz", "fakty", "porownanie", "razem"}
    assert w.zrodla == {"skracacz": "ollama", "fakty": "ollama", "porownanie": "ollama"}


def test_round_two_goes_through_poprawka(fake):
    fake([ALL_FAIL, ALL_OK])
    w, events = run_events()
    assert w.runda == 2 and w.wariant == "minimalny"
    assert nodes_done(events) [2:] == ["porownanie", "wybor", "poprawka", "porownanie", "wybor"]
    assert {"skracacz_2", "porownanie_2"} <= set(w.czasy)


def test_nothing_passes_twice_sends_original(fake):
    fake([ALL_FAIL, ALL_FAIL])
    w, events = run_events()
    assert w.wariant == "oryginal" and w.skrot == TEKST and w.runda == 2
    assert events[-1]["node"] == "oryginal"
    assert w.odrzucone["_powod"] == ["Żaden wariant nie przeszedł weryfikacji"]


def test_llm_down_skips_comparison_and_sends_original(fake):
    fake([], down=True)
    w, events = run_events()
    assert w.wariant == "oryginal" and w.skrot == TEKST
    assert "porownanie" not in [e["node"] for e in events]
    assert {e["node"] for e in events if e["phase"] == "error"} == {"skracacz", "fakty"}
    assert w.odrzucone["_powod"][0].startswith("LLM niedostępny")


def test_no_facts_sends_original_without_comparison(fake):
    fake([ALL_OK], fakty=[])
    w, events = run_events()
    assert w.wariant == "oryginal" and w.odrzucone["_powod"] == ["Weryfikator nie wypisał faktów"]
    assert "porownanie" not in [e["node"] for e in events]


def test_async_callback_is_awaited(fake):
    fake([MIN_LOSES_WHEELCHAIR])
    seen = []

    async def on_step(e):
        seen.append(e["node"])

    w = asyncio.run(graph.run(TEKST, on_step=on_step))
    assert w.wariant == "krotki" and "wybor" in seen


def test_streaming_progress_events_come_before_done(fake):
    fake([ALL_OK])
    w, events = run_events()
    progress = [e for e in events if e["phase"] == "progress"]
    assert {e["node"] for e in progress} >= {"skracacz", "fakty", "porownanie"}
    for node in ("skracacz", "fakty", "porownanie"):
        phases = [e["phase"] for e in events if e["node"] == node]
        assert phases[0] == "start" and phases[-1] == "done" and "progress" in phases
    assert all(e["message"] and e["tokens"] >= 1 for e in progress)


def test_unexpected_error_sends_original(monkeypatch):
    async def broken(*a, **kw):
        raise RuntimeError("boom")
    monkeypatch.setattr(shrink.llm, "ask_json", broken)
    w, events = run_events()
    assert w.wariant == "oryginal" and w.skrot == TEKST
    assert "boom" in w.odrzucone["_powod"][0]


def test_readable_partial_json():
    assert graph._readable('{"zwiezly": "Tamka 12, autobus", "krotki": "Tam') == "zwiezly: Tamka 12, autobus, krotki: Tam"
