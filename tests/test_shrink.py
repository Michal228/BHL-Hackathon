"""skroc() with a fake LLM: no Ollama needed."""
import asyncio

import pytest

from sedno.agents import jezyk, shrink
from sedno.common import llm

TEKST = ("pomocy jesteśmy na Tamce 12 autobus wjechał do wody jest tam kobieta w ciąży "
         "i starsza pani na wózku")
FAKTY = ["miejsce: Tamka 12", "autobus w wodzie", "ciężarna", "seniorka na wózku"]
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
        def quote(fact):  # like the real model: the words of the short text that carry the fact
            stems = {w[:4] for w in fact.lower().replace(":", " ").split()}
            return " ".join(t for t in skrot.split() if t[:4] in stems)
        oceny = [{"nr": i, "ocena": "zachowany", "fragment": quote(f)} for i, f in enumerate(FAKTY, 1)]
        if skrot in failing:
            oceny[-1] = {"nr": len(FAKTY), "ocena": "brak", "fragment": ""}
        return {"oceny": oceny, "dodane": []}, 0.01
    monkeypatch.setattr(llm, "ask_json", ask_json)
    # orchestration tests drive verdicts from the fake; the literal-presence rule has its own tests
    monkeypatch.setattr(shrink, "fakt_doslownie_w_skrocie", lambda fakt, skrot: [])


def test_picks_shortest_passing_variant(monkeypatch):
    fake_llm(monkeypatch, lambda u: R1, failing={R1["minimalny"]})
    events = []
    w = asyncio.run(shrink.skroc(TEKST, on_event=events.append))
    assert w.wariant == "krotki" and w.skrot == R1["krotki"] and w.runda == 1
    assert w.odrzucone == {"minimalny": ["brak: seniorka na wózku"]}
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
    assert "seniorka na wózku" in second
    assert "pomocy jesteśmy" not in second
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
    same = {w: "tamka 12 autobus w wodzie ciężarna seniorka na wózku" for w in shrink.WARIANTY}
    fake_llm(monkeypatch, lambda u: same, failing=set(), calls=calls)
    w = asyncio.run(shrink.skroc(TEKST))
    assert sum(1 for n, _ in calls if n == "porownanie") == w.runda  # once per round, not per variant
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


def test_fact_literally_present():
    sk = "lipowa 3 piwnica woda do kolan mieszkanci wyszli wszyscy na zewnątrz nikt nie ranny"
    assert shrink.fakt_doslownie_w_skrocie("mieszkańcy już wyszli", sk) == ["mieszkanci", "wyszli"]
    assert shrink.fakt_doslownie_w_skrocie("woda sięga do kolan", sk)
    assert shrink.fakt_doslownie_w_skrocie("nikt nie jest ranny", sk)
    assert shrink.fakt_doslownie_w_skrocie("miejsce: Lipowa 3", sk)
    # never upgrades a lost negation, a different number or a missing word
    assert not shrink.fakt_doslownie_w_skrocie("nie mają agregatu", "bateria 2 godziny agregat")
    assert not shrink.fakt_doslownie_w_skrocie("miejsce: Lipowa 5", sk)
    assert not shrink.fakt_doslownie_w_skrocie("osoby mają kije", "kilkunastu osób bije")
    assert not shrink.fakt_doslownie_w_skrocie("w środku nikogo nie ma", "ktoś w środku")


def test_literal_presence_does_not_override_verifier(monkeypatch):
    async def ask_json(system, user, schema, *, name="llm", model=None):
        return {"oceny": [{"nr": 1, "fragment": "wzyscy", "ocena": "zmieniony"}], "dodane": []}, 0.0
    monkeypatch.setattr(llm, "ask_json", ask_json)
    oceny, _, _ = asyncio.run(shrink.porownaj(["mieszkańcy już wyszli"], "mieszkanci wyszli wszyscy", "x"))
    assert oceny[0]["ocena"] == "zmieniony"


def test_one_quote_cannot_prove_two_facts():
    oceny = [
        {"fakt": "kable leżą na chodniku", "ocena": "zachowany", "fragment": "ludzie podchodzą"},
        {"fakt": "ludzie podchodzą", "ocena": "zachowany", "fragment": "ludzie podchodzą zabezpieczyć"},
        {"fakt": "kobieta w ciąży", "ocena": "zachowany", "fragment": "ciężarna"},
    ]
    shrink.przypisz_dowody(oceny)
    assert [o["ocena"] for o in oceny] == ["brak", "zachowany", "zachowany"]


def test_numbers_must_come_from_the_original():
    org = "rolnik spadł z drabiny i leży pod drabiną o matko boska"
    assert shrink.dodane_liczby(org, "drabina 2 piętro rolnik spadł") == ["liczba 2, której nie ma w wezwaniu"]
    assert not shrink.dodane_liczby("na drugim piętrze dwie osoby", "p2 2 osoby")
    assert not shrink.dodane_liczby("Oboźna 7 trzecie piętro", "oboźna 7 3 piętro")
    assert shrink.dodane_liczby("grupa kilkunastu osób", "12 osób")


def test_never_choose_variant_longer_than_original():
    org = "rolnik spadł z drabiny i leży pod drabiną"
    warianty = {"krotki": "rolnik spadł z drabiny leży pod drabiną", "zwiezly": org + " o matko boska"}
    assert shrink.wybierz(warianty, {"krotki": [], "zwiezly": []}, org) == "krotki"
    assert shrink.wybierz({"zwiezly": org + " x"}, {"zwiezly": []}, org) is None


def test_unknown_place_is_not_a_fact():
    assert shrink.brak_informacji("miejsce: nieznane")
    assert shrink.brak_informacji("adres nieznany")
    assert not shrink.brak_informacji("miejsce: Lipowa 3")
    assert not shrink.brak_informacji("nie wiadomo czy ktoś jest w środku")


def test_invented_uncertainty_is_dropped():
    czad = "Otrułem się czadem, boli mnie głowa"
    assert shrink.zmyslona_niepewnosc("nie wiadomo czy potrzebuje pomocy", czad)
    assert not shrink.zmyslona_niepewnosc("osoba otruła się czadem", czad)
    assert not shrink.zmyslona_niepewnosc("mężczyzna chyba oddycha", "leży nieprzytomny chyba oddycha")
    assert not shrink.zmyslona_niepewnosc("nie wiadomo czy ktoś ma nóż", "nie wiem czy ktoś ma nóż")


def test_fact_must_come_from_the_call():
    czad = "Otrułem się czadem, boli mnie głowa, chce żeby internet wrócił"
    assert not shrink.fakt_z_wezwania("nie ma potrzeby pomocy ratunkowej", czad)
    assert shrink.fakt_z_wezwania("osoba otruła się czadem", czad)
    assert shrink.fakt_z_wezwania("osoba ma bóle głowy", czad)
    assert shrink.fakt_z_wezwania("miejsce: Tamka 12", "jesteśmy na Tamce 12")


def test_private_content_detection():
    prywatne = ["zgłaszający chce aby internet wrócił", "nie może obejrzeć filmików w YouTubie"]
    assert shrink.zbedne_tresci("otrułem się czadem ból głowy internet nie działa", prywatne) == [prywatne[0]]
    assert len(shrink.zbedne_tresci("czad ból głowy nie mogę obejrzeć filmików", prywatne)) == 1
    assert shrink.zbedne_tresci("otrułem się czadem ból głowy", prywatne) == []


def test_clean_variant_beats_shorter_one_with_private_content():
    warianty = {"krotki": "czad ból głowy", "minimalny": "czad internet"}
    zb = {"krotki": [], "minimalny": ["internet"]}
    assert shrink.wybierz(warianty, {"krotki": [], "minimalny": []}, "", zb) == "krotki"


def test_uncertainty_said_twice_is_one_fact():
    out = shrink.usun_duplikaty_niepewnosci(
        ["miejsce: politechnika warszawska", "profesor chyba zemdlał", "nie wiadomo czy profesor zemdlał"])
    assert out == ["miejsce: politechnika warszawska", "profesor chyba zemdlał"]
    two = ["mężczyzna chyba oddycha", "nie wiadomo czy ma puls"]
    assert shrink.usun_duplikaty_niepewnosci(two) == two


def test_missing_address_always_asks(monkeypatch):
    async def ask_json(system, user, schema, *, name="llm", model=None):
        return {"fakty": [{"fakt": "miejsce: nieznane", "rodzaj": "ratunkowy"},
                          {"fakt": "rolnik spadł z drabiny", "rodzaj": "ratunkowy"},
                          {"fakt": "mamy wykład", "rodzaj": "szum"}],
                "dopytaj": ["Czy oddycha?"]}, 0.0
    monkeypatch.setattr(llm, "ask_json", ask_json)
    f, _, szum, q, _ = asyncio.run(shrink.fakty("rolnik spadł z drabiny mamy wykład"))
    assert f == ["rolnik spadł z drabiny"] and szum == ["mamy wykład"]
    assert q[0] == jezyk.PL.pytanie_adres and "Czy oddycha?" in q


def test_place_without_number_asks_for_details(monkeypatch):
    async def ask_json(system, user, schema, *, name="llm", model=None):
        return {"fakty": [{"fakt": "miejsce: politechnika warszawska", "rodzaj": "ratunkowy"},
                          {"fakt": "profesor chyba zemdlał", "rodzaj": "ratunkowy"}], "dopytaj": []}, 0.0
    monkeypatch.setattr(llm, "ask_json", ask_json)
    _, _, _, q, _ = asyncio.run(shrink.fakty("profesor politechnika warszawska chyba zemdlał"))
    assert q == [jezyk.PL.pytanie_miejsce]


def test_nie_prefix_words_are_not_negations():
    """Real bug on Disaster Response: 'niedaleko Sogebank' was treated as a negation."""
    assert not shrink.zgubiona_negacja("niedaleko Sogebank", "sogebank")
    assert not shrink.zgubiona_negacja("część poszkodowanych w nieciężkim stanie", "lżej ranni")
    assert shrink.zgubiona_negacja("mężczyzna nieprzytomny", "mężczyzna przytomny")
    assert shrink.zgubiona_negacja("nikogo nie ma", "ktoś jest")


def test_guards_work_without_diacritics():
    assert not shrink.dodane_liczby("piec osob rannych na trzecim pietrze", "5 rannych p3")
    assert shrink.zgubiona_negacja("zaden lekarz nie dojechal", "lekarz dojechal")
    assert shrink.zgubiona_niepewnosc("wydaje mi sie ze nie oddycha", "nie oddycha")


def test_secondary_facts_may_be_missing_key_facts_never():
    oceny = [{"fakt": "miejsce: Jacmel", "ocena": "zachowany", "fragment": "jacmel"},
             {"fakt": "od wtorku śpią na ulicy", "ocena": "brak", "fragment": ""},
             {"fakt": "w domach zostały dokumenty", "ocena": "brak", "fragment": ""},
             {"fakt": "potrzebna policja", "ocena": "brak", "fragment": ""}]
    pom = {"od wtorku śpią na ulicy", "w domach zostały dokumenty"}
    assert shrink.problemy(oceny, [], pom, limit=2) == ["brak: potrzebna policja"]
    assert len(shrink.problemy(oceny, [], pom, limit=1)) == 2
    zmieniony = [{"fakt": "od wtorku śpią na ulicy", "ocena": "zmieniony", "fragment": "od środy"}]
    assert shrink.problemy(zmieniony, [], {"od wtorku śpią na ulicy"}, limit=2)  # changed meaning always fails


def test_key_facts_forced_by_code():
    assert shrink.kluczowy_z_urzedu("potrzebna policja")
    assert shrink.kluczowy_z_urzedu("nikogo nie ma w środku")
    assert shrink.kluczowy_z_urzedu("2 osoby ranne")
    assert shrink.kluczowy_z_urzedu("miejsce: Jacmel")
    assert not shrink.kluczowy_z_urzedu("w domach zostały dokumenty")


def test_required_address():
    assert shrink.brakujace_wymagane(["złamana noga"]) == ["adres"]
    assert shrink.brakujace_wymagane(["miejsce: Hoża 8", "złamana noga"]) == []
    assert shrink.brakujace_wymagane(["miejsce: politechnika warszawska"]) == []  # no number: not blocking


def test_uncertain_spoken_address_is_not_missing():
    from sedno.agents.shortening.facts import analyze_facts

    original = "Pali się na ulicy, chyba Kwadratowej 5."
    data = {"miejsce": "chyba Kwadratowej 5", "fakty": [
        {"fakt": "ogień na ulicy", "rodzaj": "ratunkowy", "waga": "kluczowy"},
    ], "dopytaj": ["Czy możesz potwierdzić ulicę?"]}
    facts, _, questions, _ = analyze_facts(data, original)
    assert facts[0] == "miejsce: chyba Kwadratowej 5"
    assert shrink.brakujace_wymagane(facts) == []
    assert questions == ["Czy możesz potwierdzić ulicę?"]

    invented = {**data, "miejsce": "Słonecznej 99"}
    facts, _, _, _ = analyze_facts(invented, original)
    assert shrink.brakujace_wymagane(facts) == ["adres"]

    repeated = "Pali się na ulicy Kwadratowej 5, tak, Kwadratowej 5."
    copied_uncertainty = {**data, "miejsce": "chyba Kwadratowej 5"}
    facts, _, _, _ = analyze_facts(copied_uncertainty, repeated)
    assert facts[0] == "miejsce: Kwadratowej 5"


def test_answer_is_merged_into_the_call():
    assert shrink.uzupelnij("złamałem nogę", {"adres": "Hoża 8"}) == "złamałem nogę. Adres: Hoża 8."
    assert shrink.uzupelnij("złamałem nogę", {"adres": "  "}) == "złamałem nogę"


def test_keeps_passing_first_round_variant_if_noise_cleanup_fails(monkeypatch):
    fact = "miejsce: Tamka 12"
    events = []
    monkeypatch.setattr(llm, "config", lambda: {"rundy_max": 2})

    async def ask_json(system, user, schema, *, name):
        if name == "fakty":
            return {"fakty": [fact, {"fakt": "gra komputerowa", "rodzaj": "szum"}]}, 0.1
        if name == "skracacz":
            if "WYŁĄCZNIE" in user:
                assert fact in user
                return {"minimalny": "piwnica"}, 0.1
            return {"minimalny": "tamka 12 gra komputerowa"}, 0.1
        if 'Skrót: "tamka 12 gra komputerowa"' in user:
            return {"oceny": [{"nr": 1, "fragment": "tamka 12", "ocena": "zachowany"}], "dodane": []}, 0.1
        return {"oceny": [], "dodane": []}, 0.1

    monkeypatch.setattr(llm, "ask_json", ask_json)
    result = asyncio.run(shrink.skroc("Przy Tamce 12 zalewa piwnicę, a w tle jest gra komputerowa.", events.append))

    assert (result.skrot, result.runda) == ("tamka 12 gra komputerowa", 1)
    assert result.odrzucone["minimalny_r2"] == [f"brak: {fact}"]
    assert events[-1]["runda"] == 2
    assert events[-1]["skrot"] == result.skrot


@pytest.mark.parametrize("translation_succeeds", [True, False])
def test_translation_uses_the_working_language_only_for_this_run(monkeypatch, translation_succeeds):
    monkeypatch.setattr(llm, "config", lambda: {"tlumacz_na_en": True})
    monkeypatch.delenv("SEDNO_LANG", raising=False)
    calls = []
    events = []

    async def ask_json(system, user, schema, *, name):
        calls.append((name, jezyk.aktywny().kod))
        if name == "tlumacz_en":
            if not translation_succeeds:
                raise llm.LLMError("translation unavailable")
            return {"en": "Water is flooding the basement at Tamka 12."}, 0.1
        return {}, 0.1

    monkeypatch.setattr(llm, "ask_json", ask_json)

    async def run():
        result = await shrink.skroc("Woda zalewa piwnicę przy Tamce 12.", events.append)
        assert jezyk.aktywny().kod == "pl"
        return result

    result = asyncio.run(run())
    assert calls[0] == ("tlumacz_en", "pl")
    assert {code for _, code in calls[1:]} == ({"en"} if translation_succeeds else {"pl"})
    assert events[1]["faza"] == ("koniec" if translation_succeeds else "blad")
    assert ("tlumacz" in result.czasy) == translation_succeeds



def test_negation_in_meaning_and_shared_quotes():
    """Real case (flagship demo call): 'ludzie uwięzieni' = 'ludzie nie mogą wyjść'; 'seniorka na wózku'
    proves both 'starsza pani' facts."""
    assert not shrink.zgubiona_negacja("ludzie nie mogą wyjść", "ludzie uwięzieni")
    assert shrink.zgubiona_negacja("nie mają agregatu", "agregat")
    assert shrink.zgubiona_negacja("w samochodzie nikogo nie ma", "ktoś w środku")
    oceny = [{"fakt": "w autobusie starsza pani", "ocena": "zachowany", "fragment": "seniorka na wózku"},
             {"fakt": "starsza pani na wózku", "ocena": "zachowany", "fragment": "seniorka na wózku"}]
    shrink.przypisz_dowody(oceny)
    assert [o["ocena"] for o in oceny] == ["zachowany", "zachowany"]


def test_punctuation_does_not_make_a_variant_longer():
    org = "profesor politechnika warszawska chyba zemdlał mamy wykład programowania"
    warianty = {"krotki": "politechnika warszawska, profesor chyba zemdlał."}
    assert shrink.wybierz(warianty, {"krotki": []}, org) == "krotki"
