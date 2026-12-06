"""Language profiles for the Skracacz + Weryfikator guards (pl = default, en = experimental).

Everything language-specific lives here: word lists used by the code guards (negations, number
words, uncertainty markers, filler words), fixed questions for the caller, and the wording of the
messages the code sends to the model. Prompts live in sedno/prompts/ (pl) and sedno/prompts/en/.
JSON keys and enum values in the schemas stay the same in every language.
"""
from __future__ import annotations

import os
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from pathlib import Path

PROMPTS = Path(__file__).resolve().parents[1] / "prompts"


@dataclass(frozen=True)
class Jezyk:
    kod: str
    prompty: Path
    nieznaczace: frozenset[str]          # filler words: skipped when checking literal presence
    liczebniki: dict[str, int]           # number-word stem -> value
    negacje: frozenset[str]
    prefiks_negacji: str | None          # kept for reference; see negacje_slowa
    niepewnosc_fakt: tuple[str, ...]     # uncertainty phrases inside a fact
    niepewnosc_wezwanie: tuple[str, ...] # uncertainty phrases inside a call
    ogolne: frozenset[str]               # generic words ignored when matching facts to the call
    slowa_niepewnosci: frozenset[str]    # removed before comparing two uncertainty facts
    prywatne_ogolne: frozenset[str]      # generic words of a noise fact
    miejsce: str                         # prefix of the place fact ("miejsce: ...")
    nieznane: str                        # stem of "unknown"
    slowa_adresu: frozenset[str]
    pytanie_adres: str
    pytanie_miejsce: str
    slowa_pytan_o_miejsce: tuple[str, ...]
    t: dict[str, str] = field(default_factory=dict)  # message templates
    negacje_slowa: frozenset[str] = frozenset()      # one-word negations of a state ("nieprzytomny")
    niepewnosc_wyrazna: tuple[str, ...] = ()         # unambiguous uncertainty in a call
    niepewnosc_w_skrocie: tuple[str, ...] = ()       # any of these in a short text keeps it
    przeczenie_w_znaczeniu: tuple[str, ...] = ()     # stems that mean "cannot / not" ("uwięzieni")


PL = Jezyk(
    kod="pl",
    prompty=PROMPTS,
    nieznaczace=frozenset({
        "już", "jest", "są", "się", "w", "we", "na", "do", "z", "ze", "i", "a", "o", "u", "to", "że",
        "przy", "od", "po", "za", "tam", "tu", "jakieś", "jakiś", "bardzo", "mój", "moja", "moje",
        "miejsce", "zgłaszający", "zdarzenie", "sięga",
    }),
    liczebniki={
        "jed": 1, "pierw": 1, "dwa": 2, "dwie": 2, "dwoj": 2, "dwóch": 2, "dwu": 2, "drug": 2,
        "trzy": 3, "trzech": 3, "trzec": 3, "troj": 3, "czter": 4, "czwart": 4, "pięć": 5, "pięci": 5,
        "piąt": 5, "sześć": 6, "sześci": 6, "szóst": 6, "siedem": 7, "siedmi": 7, "siódm": 7,
        "osiem": 8, "ośmi": 8, "ósm": 8, "dziewięć": 9, "dziewięci": 9, "dziewiąt": 9,
        "dziesięć": 10, "dziesięci": 10, "dziesiąt": 10,
    },
    negacje=frozenset({"nie", "nikt", "nikogo", "niczego", "nic", "brak", "bez", "żaden", "żadnych", "zero"}),
    prefiks_negacji="nie",
    negacje_slowa=frozenset({"nieprzytomny", "nieprzytomna", "nieprzytomni", "nieprzytomnego", "nieczynny",
                             "nieczynna", "nieczynne", "nieruchomy", "nieruchoma", "niesprawny", "niesprawna",
                             "nieobecny", "nieobecna", "nieżywy", "nieżywa", "niewidoczny"}),
    niepewnosc_fakt=("nie wiadomo", "prawdopodobnie", "chyba", "może", "możliwe", "nie jest pewne"),
    niepewnosc_wezwanie=("chyba", "nie wiem", "może", "moze", "jakby", "prawdopodobnie", "nie wiadomo",
                         "podobno", "nie jestem pew", "wydaje mi się", "wydaje się", "nie widzę", "nie widac",
                         "nie widać", "albo", "czy "),
    ogolne=frozenset({"osoba", "osoby", "ktoś", "ma", "nie", "wiadomo", "czy", "jest", "są", "był", "była"}),
    slowa_niepewnosci=frozenset({"chyba", "prawdopodobnie", "może", "możliwe", "pewnie", "niewiadomo"}),
    prywatne_ogolne=frozenset({"zgłaszający", "zgłaszająca", "chce", "chcę", "może", "mogę", "aby", "żeby",
                               "swoich", "swój", "osoba", "on", "ona", "się", "wrócił", "wróciło"}),
    niepewnosc_wyrazna=("chyba", "prawdopodobnie", "nie wiem czy", "nie wiadomo czy", "podobno", "jakby",
                        "nie jestem pew", "wydaje mi się"),
    niepewnosc_w_skrocie=("chyba", "prawdopodobn", "nie wiadomo", "nie wiem", "podobno", "możliwe", "być może",
                          "niepewne", "jakby", "?"),
    przeczenie_w_znaczeniu=("uwięzi", "uwiezi", "zablokow", "zamknię", "zamknie", "odcię", "odcie", "unieruchom",
                            "utknę", "utkne", "zagin", "nieprzytom", "zasyp", "przygniec", "przygniot"),
    miejsce="miejsce",
    nieznane="nieznan",
    slowa_adresu=frozenset({"miejsce", "adres", "lokalizacja"}),
    pytanie_adres="Gdzie dokładnie jesteście? Podaj adres lub charakterystyczne miejsce.",
    pytanie_miejsce="Podaj dokładne miejsce: ulica i numer, budynek, piętro lub sala.",
    slowa_pytan_o_miejsce=("adres", "gdzie", "miejsce"),
    t={
        "wezwanie": 'Wezwanie: "{}"',
        "tylko": "\n\nNapisz skrót zawierający WYŁĄCZNIE te informacje, nic więcej: {}.",
        "braki": "\n\nPoprzedni skrót był błędny: {}. Popraw to we wszystkich wariantach.",
        "zbędne": "„{}” (sprawa prywatna, nie dotyczy ratowania: usuń całkowicie, niczym nie zastępuj)",
        "dodane": "„{}” (tego nie ma w wezwaniu, usuń)",
        "zmieniony": "„{}” (zmieniłeś sens, zapisz wiernie)",
        "brak": "„{}” (brak)",
        "porownanie": 'ORYGINAŁ: "{}"\n\nFAKTY:\n{}\n\nSkrót: "{}"',
        "liczba": "liczba {}, której nie ma w wezwaniu",
        "pewnosc": "pewność, której nie ma w wezwaniu (zgłaszający mówi „chyba”)",
    },
)

EN = Jezyk(
    kod="en",
    prompty=PROMPTS / "en",
    nieznaczace=frozenset({
        "the", "a", "an", "is", "are", "was", "were", "be", "been", "in", "on", "at", "to", "of", "and",
        "or", "for", "with", "by", "from", "there", "here", "it", "its", "this", "that", "very", "my",
        "our", "we", "i", "they", "place", "caller", "event", "still", "already",
    }),
    liczebniki={
        "one": 1, "first": 1, "two": 2, "second": 2, "three": 3, "third": 3, "four": 4, "fourth": 4,
        "five": 5, "fifth": 5, "six": 6, "sixth": 6, "seven": 7, "seventh": 7, "eight": 8, "eighth": 8,
        "nine": 9, "ninth": 9, "ten": 10, "tenth": 10, "dozen": 12,
    },
    negacje=frozenset({"no", "not", "nobody", "none", "nothing", "never", "without", "zero", "neither", "nor",
                       "cannot", "cant", "dont", "doesnt", "didnt", "isnt", "arent", "wasnt", "werent", "lack",
                       "t"}),  # "can't" -> "can" + "t"
    prefiks_negacji=None,
    niepewnosc_fakt=("unknown whether", "unknown if", "not known", "probably", "maybe", "possibly", "may ",
                     "might", "unclear", "not sure"),
    niepewnosc_wezwanie=("maybe", "probably", "possibly", "might", "may ", "i think", "not sure", "dont know",
                         "don't know", "do not know", "unclear", "seems", "apparently", "perhaps", " or ",
                         "whether"),
    ogolne=frozenset({"person", "people", "someone", "has", "have", "not", "known", "whether", "if", "is", "are",
                      "was", "were", "unknown"}),
    slowa_niepewnosci=frozenset({"maybe", "probably", "possibly", "might", "may", "perhaps", "unknown", "whether"}),
    prywatne_ogolne=frozenset({"caller", "wants", "want", "can", "could", "cannot", "to", "their", "his", "her",
                               "he", "she", "back", "watch"}),
    niepewnosc_wyrazna=("i think", "maybe", "probably", "perhaps", "not sure", "don't know", "dont know",
                        "do not know", "possibly", "apparently", "i guess", "might be"),
    niepewnosc_w_skrocie=("maybe", "probabl", "possibl", "perhaps", "unknown", "unclear", "not sure", "might",
                          "apparently", "?"),
    przeczenie_w_znaczeniu=("trapped", "stuck", "blocked", "jammed", "locked", "unconscious", "missing", "cut off"),
    miejsce="place",
    nieznane="unknown",
    slowa_adresu=frozenset({"place", "address", "location"}),
    pytanie_adres="Where exactly are you? Give the address or a landmark.",
    pytanie_miejsce="Give the exact place: street and number, building, floor or room.",
    slowa_pytan_o_miejsce=("address", "where", "place", "location"),
    t={
        "wezwanie": 'Call: "{}"',
        "tylko": "\n\nWrite a short text containing ONLY this information, nothing else: {}.",
        "braki": "\n\nThe previous short text was wrong: {}. Fix this in all variants.",
        "zbędne": '"{}" (private matter, irrelevant to the rescue: remove completely, replace with nothing)',
        "dodane": '"{}" (not in the call, remove it)',
        "zmieniony": '"{}" (you changed the meaning, write it faithfully)',
        "brak": '"{}" (missing)',
        "porownanie": 'ORIGINAL: "{}"\n\nFACTS:\n{}\n\nShort text: "{}"',
        "liczba": "number {} that is not in the call",
        "pewnosc": "certainty that is not in the call (the caller says \"I think\" / \"maybe\")",
    },
)

PROFILE = {"pl": PL, "en": EN}


# set by skroc() while it works on an English translation (config `tlumacz_na_en: true`)
JEZYK_ROBOCZY: ContextVar[str | None] = ContextVar("jezyk_roboczy", default=None)


def aktywny() -> Jezyk:
    """Working language of this call, then SEDNO_LANG, then config.yaml `lang`; default Polish."""
    kod = JEZYK_ROBOCZY.get() or os.getenv("SEDNO_LANG")
    if not kod:
        from sedno.common.llm import config

        kod = str(config().get("lang", "pl"))
    prof = PROFILE.get(kod, PL)
    # prompt set override: e.g. "en_pl" = English instructions, Polish input/output and examples
    zestaw = os.getenv("SEDNO_PROMPTY")
    if zestaw is None and not JEZYK_ROBOCZY.get():
        from sedno.common.llm import config

        zestaw = config().get("prompty")
    if zestaw and (PROMPTS / str(zestaw)).is_dir():
        prof = replace(prof, prompty=PROMPTS / str(zestaw))
    return prof
