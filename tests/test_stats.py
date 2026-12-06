from sedno.agents.shrink import WynikSkrotu
from sedno.common import stats

ORYGINAL = ("pomocy jesteśmy na Tamce 12 autobus wjechał do wody jest tam kobieta w ciąży i starsza pani "
            "na wózku kierowca uderzył się w głowę i krwawi ludzie nie mogą wyjść drzwi się zablokowały")
SKROT = "Tamka 12 autobus w wodzie uwięzieni ciężarna seniorka na wózku kierowca krwawiąca rana głowy"


def wynik(wariant="krotki"):
    fakty = ["a", "b", "c"]
    oceny = {wariant: [{"fakt": f, "ocena": "zachowany", "fragment": f} for f in fakty]}
    return WynikSkrotu(ORYGINAL, SKROT if wariant != "oryginal" else ORYGINAL, wariant, fakty, oceny,
                       {"minimalny": ["brak: na wózku"]}, 1,
                       {"skracacz": 3.1, "fakty": 2.4, "porownanie": 2.8, "razem": 6.0})


def test_semtech_airtime_matches_reference_values():
    # Hand-computed from the Semtech formula: SF12 BW125 CR4/5, 8 preamble, explicit header, CRC, LDRO on
    assert abs(stats.lora_airtime_s(15) - 1.155) < 0.01
    assert abs(stats.lora_airtime_s(51) - 2.466) < 0.01


def test_frames_split_by_mtu():
    assert stats.lora_frames(207) == [51, 51, 51, 51, 3]
    assert stats.lora_frames(15) == [15]


def test_staty_numbers():
    s = stats.staty(wynik(), b"x" * 15)
    assert s["oryginal"]["slowa"] == 33  # doc §1 says 31, real count is 33
    assert s["skrot"]["slowa"] == 14  # doc says 13
    assert s["pakiet"]["bajty"] == 15
    assert s["lora"]["ramki"] == 1 and s["lora"]["ramki_utf8"] == 4  # 196 B, doc says 207 B / 5 frames
    assert s["lora"]["czas_s"] < s["lora"]["czas_utf8_s"]
    assert s["zgodnosc"]["zachowane"] == 3 and s["zgodnosc"]["fakty"] == 3


def test_karta_contains_all_lines():
    text = stats.karta(stats.staty(wynik(), b"x" * 15))
    for marker in ("📝", "✂️", "📦", "📡", "✅", "❌", "⏱️"):
        assert marker in text
    assert "„minimalny”: brak: na wózku" in text


def test_karta_original_fallback():
    w = wynik("oryginal")
    w.odrzucone = {"_powod": ["LLM niedostępny"]}
    text = stats.karta(stats.staty(w, b"x" * 120))
    assert "Wysłano oryginał · LLM niedostępny" in text


def test_card_formats_growth_and_polish_plurals():
    assert stats._change(54.5) == "−54,5%" and stats._change(-2.0) == "+2,0%"
    assert [stats._frames(n) for n in (1, 2, 4, 5, 12, 22)] == \
        ["1 ramka", "2 ramki", "4 ramki", "5 ramek", "12 ramek", "22 ramki"]
