"""Tests for skroc() with a fake LLM (no Ollama needed)."""
import asyncio

import pytest

from sedno.agents import shrink
from sedno.common import llm

TEKST = ("pomocy jesteśmy na Tamce 12 autobus wjechał do wody jest tam kobieta w ciąży "
         "i starsza pani na wózku")
FAKTY = ["miejsce: Tamka 12", "autobus w wodzie", "kobieta w ciąży", "starsza pani na wózku"]
WARIANTY = {
    "zwiezly": "Tamka 12, autobus w wodzie. W środku ciężarna i seniorka na wózku.",
    "krotki": "Tamka 12 autobus w wodzie ciężarna seniorka na wózku",
    "minimalny": "Tamka 12 autobus w wodzie ciężarna seniorka",
}


def verdict(name, missing=(), added=(), changed=()):
    oceny = ["brak" if f in missing else "zmieniony" if f in changed else "zachowany" for f in FAKTY]
    return {"nazwa": name, "oceny": oceny, "dodane": list(added)}


ALL_OK = {"warianty": [verdict(n) for n in shrink.VARIANTS]}
MIN_LOSES_WHEELCHAIR = {"warianty": [verdict("zwiezly"), verdict("krotki"),
                                     verdict("minimalny", missing=["starsza pani na wózku"])]}
ALL_FAIL = {"warianty": [verdict(n, missing=["starsza pani na wózku"]) for n in shrink.VARIANTS]}


class FakeLLM:
    """Replaces llm.ask_json; answers per agent from queues and records the prompts."""

    def __init__(self, porownania, fakty=FAKTY, down=False):
        self.porownania = list(porownania)
        self.fakty = fakty
        self.down = down
        self.prompts = []

    async def __call__(self, system, user, schema, *, agent, use_cache=True, on_token=None):
        self.prompts.append((agent, user))
        if self.down:
            raise llm.LLMError("Ollama niedostępna")
        data = {"skracacz": WARIANTY, "fakty": {"fakty": self.fakty}}.get(agent)
        if agent == "porownanie":
            data = self.porownania.pop(0)
        value = schema.model_validate(data)
        if on_token:  # simulate streaming like Ollama: the JSON text in small pieces
            text = value.model_dump_json()
            for i in range(0, len(text), 7):
                on_token(text[i:i + 7])
        return llm.LLMResult(value, "ollama", 0.01, agent)


@pytest.fixture
def fake(monkeypatch):
    def install(*args, **kwargs):
        f = FakeLLM(*args, **kwargs)
        monkeypatch.setattr(shrink.llm, "ask_json", f)
        return f
    return install


def run(tekst=TEKST, **kw):
    return asyncio.run(shrink.skroc(tekst, **kw))


def test_picks_shortest_passing_variant(fake):
    fake([ALL_OK])
    w = run()
    assert w.wariant == "minimalny" and w.skrot == WARIANTY["minimalny"]
    assert w.runda == 1 and w.odrzucone == {} and w.fakty == FAKTY


def test_rejects_variant_that_lost_a_fact(fake):
    fake([MIN_LOSES_WHEELCHAIR])
    w = run()
    assert w.wariant == "krotki"
    assert w.odrzucone["minimalny"] == ["brak: starsza pani na wózku"]


def test_added_information_rejects_variant(fake):
    por = {"warianty": [verdict("zwiezly"), verdict("krotki", added=["2 ofiary"]),
                        verdict("minimalny", missing=["starsza pani na wózku"])]}
    fake([por])
    w = run()
    assert w.wariant == "zwiezly"
    assert "dodane: 2 ofiary" in w.odrzucone["krotki"]


def test_changed_negation_rejects_variant(fake):
    por = {"warianty": [verdict(n, changed=["kobieta w ciąży"]) if n != "zwiezly" else verdict(n)
                        for n in shrink.VARIANTS]}
    fake([por])
    assert run().wariant == "zwiezly"


def test_round_two_gets_missing_facts_and_can_pass(fake):
    f = fake([ALL_FAIL, ALL_OK])
    w = run()
    assert w.runda == 2 and w.wariant == "minimalny"
    round2_prompt = [u for a, u in f.prompts if a == "skracacz"][1]
    assert "zgubił: starsza pani na wózku" in round2_prompt
    assert "porownanie_2" in w.czasy


def test_sends_original_when_nothing_passes(fake):
    fake([ALL_FAIL, ALL_FAIL])
    w = run()
    assert w.wariant == "oryginal" and w.skrot == TEKST and w.runda == 2


def test_sends_original_when_llm_down(fake):
    fake([], down=True)
    w = run()
    assert w.wariant == "oryginal" and w.skrot == TEKST


def test_no_facts_means_original(fake):
    fake([ALL_OK], fakty=[])
    assert run().wariant == "oryginal"


def test_unrated_fact_counts_as_missing():
    por = shrink.Porownanie.model_validate(
        {"warianty": [{"nazwa": n, "oceny": ["zachowany"], "dodane": []}
                      for n in shrink.VARIANTS]})
    _, odrzucone = shrink.judge(FAKTY, shrink.Warianty(**WARIANTY), por)
    assert set(odrzucone) == set(shrink.VARIANTS)


def test_missing_variant_verdict_rejects_it():
    por = shrink.Porownanie.model_validate({"warianty": [verdict("zwiezly")]})
    _, odrzucone = shrink.judge(FAKTY, shrink.Warianty(**WARIANTY), por)
    assert set(odrzucone) == {"krotki", "minimalny"}


def test_steps_are_reported(fake):
    fake([MIN_LOSES_WHEELCHAIR])
    events = []
    run(on_step=events.append)
    agents_done = [e["agent"] for e in events if e["phase"] == "done"]
    assert sorted(agents_done) == ["fakty", "porownanie", "skracacz", "wybor"]
    porownanie = [e for e in events if e["agent"] == "porownanie" and e["phase"] == "done"][-1]
    assert "minimalny ✗" in porownanie["message"]
    assert "krotki" in events[-1]["message"]


def test_facts_prompt_never_sees_variants(fake):
    f = fake([ALL_OK])
    run()
    facts_prompt = [u for a, u in f.prompts if a == "fakty"][0]
    assert WARIANTY["krotki"] not in facts_prompt


def test_added_item_that_restates_a_fact_is_ignored():
    fakty = ["miejsce: Grochowska 40", "nie wiem czy sąsiadka wyszła", "ludzie nie mogą wyjść"]
    assert shrink.is_restated_fact("nie wiadomo, czy sąsiadka wyszła", fakty)
    assert shrink.is_restated_fact("ludzie nie mogą wyjść", fakty)
    assert not shrink.is_restated_fact("2 ofiary", fakty)
    assert not shrink.is_restated_fact("Grochowska 42", fakty)       # new number is real added info
    assert not shrink.is_restated_fact("pożar w piwnicy", fakty)


def test_judge_passes_variant_whose_added_list_only_restates_facts():
    por = {"warianty": [verdict(n, added=["starsza pani na wózku"]) for n in shrink.VARIANTS]}
    _, odrzucone = shrink.judge(FAKTY, shrink.Warianty(**WARIANTY), shrink.Porownanie.model_validate(por))
    assert odrzucone == {}
