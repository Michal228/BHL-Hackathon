"""skroc() with a fake LLM: no Ollama needed."""
import asyncio

import pytest

from sedno.agents import shrink
from sedno.common import llm

TEKST = ("pomocy jesteśmy na Tamce 12 autobus wjechał do wody jest tam kobieta w ciąży "
         "i starsza pani na wózku")
FAKTY = ["miejsce: Tamka 12", "autobus w wodzie", "kobieta w ciąży", "starsza pani na wózku"]
R1 = {"zwiezly": "tamka 12 autobus w wodzie w środku ciężarna i seniorka na wózku",
      "krotki": "tamka 12 autobus w wodzie ciężarna seniorka na wózku",
      "minimalny": "tamka 12 autobus woda ciężarna seniorka"}


def fake_llm(monkeypatch, skracacz_out, failing, calls=None):
    """failing: set of variant texts that lose the last fact."""
    async def ask_json(system, user, schema, *, name="llm", model=None):
        if calls is not None:
            calls.append((name, user))
        if name == "skracacz":
            return skracacz_out(user), 0.01
        if name == "fakty":
            return {"fakty": FAKTY}, 0.01
        skrot = user.split('Skrót: "')[1].rstrip('"')
        oceny = [{"nr": i, "ocena": "zachowany", "fragment": skrot} for i in range(1, len(FAKTY) + 1)]
        if skrot in failing:
            oceny[-1] = {"nr": len(FAKTY), "ocena": "brak", "fragment": ""}
        return {"oceny": oceny, "dodane": []}, 0.01
    monkeypatch.setattr(llm, "ask_json", ask_json)


def test_picks_shortest_passing_variant(monkeypatch):
    fake_llm(monkeypatch, lambda u: R1, failing={R1["minimalny"]})
    events = []
    w = asyncio.run(shrink.skroc(TEKST, on_event=events.append))
    assert w.wariant == "krotki" and w.skrot == R1["krotki"] and w.runda == 1
    assert w.odrzucone == {"minimalny": ["brak: starsza pani na wózku"]}
    assert set(w.oceny) == {"zwiezly", "krotki", "minimalny"}
    assert {"skracacz", "fakty", "porownanie", "razem"} <= set(w.czasy)
    kroki = [(e["krok"], e["faza"]) for e in events]
    assert ("porownanie", "koniec") in kroki and kroki[-1] == ("wybor", "koniec")


def test_round_two_gets_missing_facts(monkeypatch):
    calls = []
    r2 = {"zwiezly": "a b c d e", "krotki": "tamka 12 autobus woda ciężarna seniorka wózek",
          "minimalny": "a b"}
    fake_llm(monkeypatch, lambda u: r2 if "był błędny" in u else R1,
             failing=set(R1.values()) | {"a b", "a b c d e"}, calls=calls)
    w = asyncio.run(shrink.skroc(TEKST))
    assert w.runda == 2 and w.wariant == "krotki"
    second = [u for n, u in calls if n == "skracacz"][1]
    assert "starsza pani na wózku" in second
    assert "minimalny" in w.odrzucone and "zwiezly_r2" in w.odrzucone


def test_falls_back_to_original(monkeypatch):
    fake_llm(monkeypatch, lambda u: R1, failing=set(R1.values()))
    w = asyncio.run(shrink.skroc(TEKST))
    assert w.wariant == "oryginal" and w.skrot == TEKST and w.runda == 2


def test_llm_down_sends_original(monkeypatch):
    async def boom(*a, **k):
        raise llm.LLMError("down")
    monkeypatch.setattr(llm, "ask_json", boom)
    w = asyncio.run(shrink.skroc(TEKST))
    assert w.wariant == "oryginal" and w.skrot == TEKST and "_blad" in w.odrzucone


def test_identical_variants_verified_once(monkeypatch):
    calls = []
    same = {"zwiezly": "x y z", "krotki": "x y z", "minimalny": "x y z"}
    fake_llm(monkeypatch, lambda u: same, failing=set(), calls=calls)
    w = asyncio.run(shrink.skroc(TEKST))
    assert sum(1 for n, _ in calls if n == "porownanie") == 1
    assert w.wariant in same


def test_missing_rating_counts_as_brak():
    assert shrink.problemy([{"fakt": "a", "ocena": "brak", "fragment": ""}], ["diagnoza"]) == [
        "brak: a", "dodane: diagnoza"]


def test_empty_text_rejected():
    with pytest.raises(ValueError):
        asyncio.run(shrink.skroc("   "))


def test_citation_check():
    assert shrink.cytat_jest_w_skrocie("kable na chodniku", "solec 40 kable na chodniku")
    assert shrink.cytat_jest_w_skrocie("Kable, chodnik", "kable chodnik solec")
    assert shrink.cytat_jest_w_skrocie("woda sięga do kolan", "lipowa 3 woda do kolan")
    assert not shrink.cytat_jest_w_skrocie("osoby mają kije", "smolna 10 kilkunastu osób bije")
    assert not shrink.cytat_jest_w_skrocie("", "cokolwiek")


def test_made_up_quote_becomes_brak(monkeypatch):
    async def ask_json(system, user, schema, *, name="llm", model=None):
        return {"oceny": [{"nr": 1, "fragment": "osoby mają kije", "ocena": "zachowany"}], "dodane": []}, 0.0
    monkeypatch.setattr(llm, "ask_json", ask_json)
    oceny, _, _ = asyncio.run(shrink.porownaj(["osoby mają kije"], "smolna 10 bójka", "x"))
    assert oceny[0]["ocena"] == "brak"


def test_lost_negation():
    assert shrink.zgubiona_negacja("nie mają agregatu", "agregat")
    assert not shrink.zgubiona_negacja("nie mają agregatu", "brak agregatu")
    assert not shrink.zgubiona_negacja("nikt nie jest ranny", "nikt nie ranny")
    assert not shrink.zgubiona_negacja("kable na chodniku", "kable chodnik")
    assert shrink.zgubiona_negacja("w samochodzie nikogo nie ma", "ktoś w środku")
