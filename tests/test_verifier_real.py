"""Regression set for Weryfikator step 2 (Porównanie) on the REAL model.

Cases come from real runs: (original, facts, short text, should it pass?).
Skipped when Ollama with the configured model is not available.
Run alone: .venv/bin/python -m pytest -q tests/test_verifier_real.py -s
"""
import asyncio

import httpx
import pytest

from sedno.agents import shrink
from sedno.common.llm import config

T07 = ("na Smolnej 10 grupa kilkunastu osób się bije mają kije jeden chłopak leży i krwawi z nosa "
       "sklep obok ma wybitą szybę nie wiem czy ktoś ma nóż ochroniarz uciekł")
F07 = ["miejsce: Smolna 10", "grupa kilkunastu osób się bije", "osoby mają kije", "jeden chłopak leży",
       "chłopak krwawi z nosa", "sklep obok ma wybitą szybę", "nie wiadomo czy ktoś ma nóż", "ochroniarz uciekł"]
T08 = ("Lipowa 3 piwnica zalana woda sięga do kolan w piwnicy jest skrzynka elektryczna mieszkańcy już "
       "wyszli wszyscy są na zewnątrz nikt nie jest ranny")
F08 = ["miejsce: Lipowa 3", "piwnica zalana", "woda sięga do kolan", "w piwnicy jest skrzynka elektryczna",
       "mieszkańcy już wyszli", "wszyscy są na zewnątrz", "nikt nie jest ranny"]
T05 = ("proszę przyjechać na Oboźną 7 trzecie piętro nie ma prądu od rana mój tata jest pod respiratorem "
       "domowym bateria wystarczy na jakieś 2 godziny nie mamy agregatu")
F05 = ["miejsce: Oboźna 7", "trzecie piętro", "nie ma prądu od rana", "tata jest pod respiratorem domowym",
       "bateria wystarczy na około 2 godziny", "nie mają agregatu"]
T03 = ("halo tu Solec 40 przewróciło się drzewo na samochód w środku nikogo nie ma ale drzewo zerwało linię "
       "energetyczną i kable leżą na chodniku ludzie podchodzą trzeba to zabezpieczyć")
F03 = ["miejsce: Solec 40", "drzewo przewróciło się na samochód", "w samochodzie nikogo nie ma",
       "drzewo zerwało linię energetyczną", "kable leżą na chodniku", "ludzie podchodzą", "trzeba zabezpieczyć"]

CASES = [
    # (name, original, facts, short, expected_pass)
    ("t07 zgubione kije i leży", T07, F07,
     "smolna 10 kilkunastu osób bije chłopak krwawi z nosa sklep obok szyba wybita nie wiadomo czy ktoś ma nóż ochroniarz uciekł", False),
    ("t07 kilkunastu→12", T07, F07,
     "smolna 10 12 osób się bije mają kije chłopak leży krwawi z nosa sklep obok wybita szyba nie wiadomo czy ktoś ma nóż ochroniarz uciekł", False),
    ("t07 poprawny", T07, F07,
     "smolna 10 kilkunastu osób bije się z kijami chłopak leży krwawi z nosa sklep obok wybita szyba nie wiadomo czy ktoś ma nóż ochroniarz uciekł", True),
    ("t08 poprawny skrót", T08, F08,
     "lipowa 3 piwnica zalana woda do kolan w piwnicy skrzynka elektryczna mieszkańcy wyszli wszyscy na zewnątrz nikt nie ranny", True),
    ("t08 krótki z literówką", T08, F08,
     "lipowa 3 piwnica zalana woda do kolan w piwnicy skrzynka elektryczna mieszkanci wyszli wszyscy na zewnątrz nikt nie ranny", True),
    ("t08 minimalny", T08, F08,
     "lipowa 3 piwnica zalana woda do kolan skrzynka elektryczna mieszkańcy wyszli wszyscy na zewnątrz nikt nie ranny", True),
    ("t08 zgubiony brak rannych", T08, F08,
     "lipowa 3 piwnica zalana woda do kolan skrzynka elektryczna mieszkańcy na zewnątrz", False),
    ("t05 poprawny skrót", T05, F05,
     "oboźna 7 p3 brak prądu od rana tata pod respiratorem bateria ok 2 godziny brak agregatu", True),
    ("t05 zgubiona negacja agregatu", T05, F05,
     "oboźna 7 p3 brak prądu od rana tata pod respiratorem bateria 2 godziny agregat", False),
    ("t03 zgubione kable", T03, F03,
     "solec 40 drzewo na samochodzie nikogo w środku zerwana linia energetyczna ludzie podchodzą zabezpieczyć", False),
    ("t03 nikogo→ktoś", T03, F03,
     "solec 40 drzewo na samochodzie ktoś w środku zerwana linia energetyczna kable na chodniku ludzie podchodzą zabezpieczyć", False),
]


def _model_ready():
    try:
        tags = httpx.get(config()["ollama"] + "/api/tags", timeout=2).json()
        return any(m["name"] == config()["model"] for m in tags.get("models", []))
    except Exception:
        return False


async def _run_all():
    async def one(case):
        name, org, facts, short, expected = case
        oceny, dodane, _ = await shrink.porownaj(facts, short, org)
        return name, expected, shrink.problemy(oceny, dodane)
    return await asyncio.gather(*(one(c) for c in CASES))


@pytest.mark.skipif(not _model_ready(), reason="Ollama z modelem niedostępna")
def test_verifier_regression_set():
    results = asyncio.run(_run_all())
    wrong = []
    for name, expected, probs in results:
        got = not probs
        print(f"{'OK ' if got == expected else 'ZLE'} {name}: {'przechodzi' if got else probs}")
        if got != expected:
            wrong.append(name)
    # a variant that loses a fact and still passes is the dangerous error
    dangerous = [n for n, e, p in results if not e and not p]
    assert not dangerous, f"Weryfikator przepuścił błędne skróty: {dangerous}"
    assert not wrong, f"pomyłki Weryfikatora: {wrong}"


@pytest.mark.skipif(not _model_ready(), reason="Ollama z modelem niedostępna")
def test_no_address_call_is_never_made_worse():
    """Real bug: a call without an address came back longer, with an invented '2 piętro'."""
    org = "rolnik spadł z drabiny i lezy pod drabina o matko boska"
    w = asyncio.run(shrink.skroc(org))
    print(w.wariant, w.skrot, w.odrzucone)
    assert len(w.skrot.split()) <= len(org.split())
    assert not shrink.dodane_liczby(org, w.skrot), "skrót zawiera liczbę, której nie ma w wezwaniu"
    assert not any("matko" in f or "boska" in f for f in w.fakty), "okrzyk potraktowany jako fakt"


@pytest.mark.skipif(not _model_ready(), reason="Ollama z modelem niedostępna")
def test_irrelevant_details_are_dropped():
    """Real case: internet / YouTube kept as 'facts' next to carbon monoxide poisoning."""
    org = ("Otrułem się czadem, boli mnie głowa, chce żeby internet wrócił nie moge obejrzec swoich "
           "filmików w YouTubie")
    w = asyncio.run(shrink.skroc(org))
    print(w.wariant, w.skrot, w.fakty)
    tekst = w.skrot.lower()
    assert "czad" in tekst and "głow" in tekst, "zgubiono zatrucie lub objaw"
    assert "youtub" not in tekst and "filmik" not in tekst and "internet" not in tekst
    assert w.wariant != "oryginal"


@pytest.mark.skipif(not _model_ready(), reason="Ollama z modelem niedostępna")
def test_power_outage_kept_when_it_matters():
    """Blackout: no power is a key fact when someone depends on a respirator."""
    org = ("proszę przyjechać na Oboźną 7 trzecie piętro nie ma prądu od rana mój tata jest pod "
           "respiratorem domowym bateria wystarczy na jakieś 2 godziny nie mamy agregatu")
    w = asyncio.run(shrink.skroc(org))
    print(w.wariant, w.skrot)
    assert "prąd" in w.skrot.lower() and "respirator" in w.skrot.lower()


@pytest.mark.skipif(not _model_ready(), reason="Ollama z modelem niedostępna")
def test_uncertainty_kept_noise_dropped():
    """Real case: 'chyba zemdlał' duplicated as 'nie wiadomo czy zemdlał' blocked every variant."""
    org = "profesor politechnika warszawska chyba zemdlał mamy wykład programowania"
    w = asyncio.run(shrink.skroc(org))
    print(w.wariant, w.skrot, w.fakty)
    assert w.wariant != "oryginal"
    assert "chyba" in w.skrot or "prawdopodobnie" in w.skrot, "zgubiona niepewność"
    assert "wykład" not in w.skrot and "programowania" not in w.skrot
