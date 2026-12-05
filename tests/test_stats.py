from sedno.agents.shrink import WynikSkrotu
from sedno.common import stats

ORG = ("pomocy jesteśmy na Tamce 12 autobus wjechał do wody jest tam kobieta w ciąży i starsza pani "
       "na wózku kierowca uderzył się w głowę i krwawi ludzie nie mogą wyjść drzwi się zablokowały")
SKROT = "tamka 12 autobus w wodzie uwięzieni ciężarna seniorka na wózku kierowca krwawiąca rana głowy"


def wynik(**kw):
    fakty = ["miejsce: Tamka 12", "starsza pani na wózku"]
    base = dict(
        oryginal=ORG, skrot=SKROT, wariant="krotki", fakty=fakty,
        oceny={"krotki": [{"fakt": f, "ocena": "zachowany", "fragment": ""} for f in fakty]},
        odrzucone={"minimalny": ["brak: starsza pani na wózku"]}, runda=1,
        czasy={"skracacz": 3.1, "fakty": 2.4, "porownanie": 2.8, "razem": 5.9},
    )
    base.update(kw)
    return WynikSkrotu(**base)


def test_airtime_semtech_reference():
    # SF12/BW125/CR4-5, 15 B payload: 23 payload symbols + 12.25 preamble -> ~1.155 s
    assert abs(stats.lora_airtime(15) - 1.155) < 0.01
    assert stats.ramki(207) == [51, 51, 51, 51, 3]


def test_staty_numbers():
    s = stats.staty(wynik(), b"x" * 15)
    assert s["oryginal"]["slowa"] == 33 and s["skrot"]["slowa"] == 14
    assert s["pakiet"]["bajty"] == 15 and s["pakiet"]["redukcja_vs_utf8_pct"] < -90
    assert s["lora"]["ramki_sedno"] == 1 and s["lora"]["ramki_utf8"] == len(stats.ramki(len(ORG.encode())))
    assert s["lora"]["s_utf8"] > 5 * s["lora"]["s_sedno"]
    assert s["zgodnosc"]["zachowane"] == 2 and s["zgodnosc"]["fakty"] == 2


def test_karta_text():
    k = stats.karta(stats.staty(wynik(), b"x" * 15))
    assert "„minimalny”: zgubił „starsza pani na wózku”" in k
    assert "2/2 faktów · nic nie dodano · runda 1 · wariant „krotki”" in k
    assert "Skracacz 3,1 s ‖ Fakty 2,4 s" in k


def test_karta_original_fallback():
    w = wynik(skrot=ORG, wariant="oryginal", oceny={}, odrzucone={"_blad": ["down"]}, czasy={"razem": 0.1})
    k = stats.karta(stats.staty(w, b"x" * 120))
    assert "oryginał" in k and "Błąd LLM" in k
