"""Guards under the English profile (SEDNO_LANG=en) and the Polish default."""
import pytest

from sedno.agents import jezyk, shrink


@pytest.fixture
def en(monkeypatch):
    monkeypatch.setenv("SEDNO_LANG", "en")
    yield


def test_default_is_polish(monkeypatch):
    monkeypatch.delenv("SEDNO_LANG", raising=False)
    assert jezyk.aktywny().kod == "pl"


def test_english_guards(en):
    assert jezyk.aktywny().kod == "en"
    assert shrink.dodane_liczby("several people trapped", "12 people trapped")
    assert not shrink.dodane_liczby("two children on the second floor", "2 children floor 2")
    assert shrink.zgubiona_negacja("nobody is inside", "someone inside")
    assert shrink.zgubiona_negacja("we can't get out", "we get out")
    assert not shrink.zgubiona_negacja("no water", "no water")
    assert shrink.zmyslona_niepewnosc("unknown whether he needs help", "he fell from the ladder")
    assert not shrink.zmyslona_niepewnosc("probably breathing", "I think he is breathing")
    assert shrink.brak_informacji("place: unknown")
    assert shrink.fakt_doslownie_w_skrocie("people cannot get out", "bus in river people cannot get out")


def test_english_prompts_exist(en):
    for name in ("skracacz", "weryfikator_fakty", "weryfikator_porownanie"):
        assert (jezyk.aktywny().prompty / f"{name}.md").exists()


def test_lost_uncertainty_english(en):
    assert shrink.zgubiona_niepewnosc("I think the professor fainted", "professor fainted")
    assert not shrink.zgubiona_niepewnosc("I think the professor fainted", "professor probably fainted")
    assert not shrink.zgubiona_niepewnosc("the professor fainted", "professor fainted")


def test_lost_uncertainty_polish(monkeypatch):
    monkeypatch.delenv("SEDNO_LANG", raising=False)
    assert shrink.zgubiona_niepewnosc("profesor chyba zemdlał", "profesor zemdlał")
    assert not shrink.zgubiona_niepewnosc("profesor chyba zemdlał", "profesor chyba zemdlał")
    assert not shrink.zgubiona_niepewnosc("dziadek nie może wstać", "dziadek nie wstaje")  # "może" = can
