"""Skracacz + Weryfikator (architecture §2.1–2.2). Used by the node and by the services.

Flow of `skroc(tekst)`:
  1. Skracacz (3 variants) and Weryfikator-fakty (fact list, never sees the variants) run in parallel.
  2. Weryfikator-porownanie checks every distinct variant against the fact list (in parallel).
  3. Code picks the shortest variant that keeps every fact and adds nothing.
  4. None passed -> round 2: Skracacz gets the list of what was lost. Still none -> send the
     original (N2). Any LLM failure also ends with the original: nothing is ever lost.

`on_event` (optional) receives a dict for every agent step, so the ACP server can show each step
as a separate tool_call. It may be a plain function or a coroutine function.
"""
from __future__ import annotations

import asyncio
import inspect
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from sedno.common import llm

PROMPTS = Path(__file__).resolve().parents[1] / "prompts"
WARIANTY = ("zwiezly", "krotki", "minimalny")
OCENY = ("zachowany", "zmieniony", "brak")

SCHEMA_SKRACACZ = {
    "type": "object",
    "properties": {w: {"type": "string"} for w in WARIANTY},
    "required": list(WARIANTY),
}
SCHEMA_FAKTY = {
    "type": "object",
    "properties": {"fakty": {"type": "array", "items": {
        "type": "object",
        "properties": {"fakt": {"type": "string"},
                       "rodzaj": {"type": "string", "enum": ["ratunkowy", "prywatny"]}},
        "required": ["fakt", "rodzaj"],
    }}},
    "required": ["fakty"],
}
SCHEMA_POROWNANIE = {
    "type": "object",
    "properties": {
        "oceny": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "nr": {"type": "integer"},
                    "fragment": {"type": "string"},  # evidence first, verdict second
                    "ocena": {"type": "string", "enum": list(OCENY)},
                },
                "required": ["nr", "fragment", "ocena"],
            },
        },
        "dodane": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["oceny", "dodane"],
}

Event = dict[str, Any]
OnEvent = Callable[[Event], Awaitable[None] | None] | None


@dataclass
class WynikSkrotu:
    oryginal: str
<<<<<<< HEAD
<<<<<<< HEAD
    skrot: str                      # tekst do wysłania
    wariant: str                    # zwiezly|krotki|minimalny|oryginal
    fakty: list[str]
    oceny: dict[str, list[dict]]    # wariant -> [{fakt, ocena, fragment}]
    odrzucone: dict[str, list[str]] # wariant -> czego brakuje / co dodał
    runda: int
    czasy: dict[str, float] = field(default_factory=dict)


def _prompt(name: str) -> str:
    return (PROMPTS / f"{name}.md").read_text(encoding="utf-8")


def _norm(s: str) -> str:
    return " ".join(str(s).split())


def slowa(s: str) -> int:
    return len(s.split())


def _tokens(s: str) -> list[str]:
    return [t for t in "".join(c.lower() if c.isalnum() else " " for c in s).split() if t]


_FOLD = str.maketrans("ąćęłńóśźż", "acelnoszz")


def _rdzen(t: str) -> str:
    # crude stem, diacritics folded: "mieszkańcy" / "mieszkanci" / "mieszkańców" all match
    return t.translate(_FOLD)[:4]


# words that carry no fact on their own; skipped when checking if a fact is literally present
NIEZNACZACE = {
    "już", "jest", "są", "się", "w", "we", "na", "do", "z", "ze", "i", "a", "o", "u", "to", "że",
    "przy", "od", "po", "za", "tam", "tu", "jakieś", "jakiś", "bardzo", "mój", "moja", "moje",
    "miejsce", "zgłaszający", "zdarzenie", "sięga",
}


def fakt_doslownie_w_skrocie(fakt: str, skrot: str) -> list[str]:
    """Words of the short text that carry every meaningful word of the fact, or [] if any is missing.

    Literal presence only: if all content words (stems, diacritics folded) of the fact are in the
    short text, the fact is there whatever the model says. A lost negation or a different number
    means a missing word, so it is never upgraded.
    """
    potrzebne = [_rdzen(t) for t in _tokens(fakt) if t not in NIEZNACZACE]
    if not potrzebne:
        return []
    sk = _tokens(skrot)
    sk_rdzenie = {_rdzen(t) for t in sk}
    if not all(r in sk_rdzenie for r in potrzebne):
        return []
    return [t for t in sk if _rdzen(t) in set(potrzebne)]


def cytat_jest_w_skrocie(fragment: str, skrot: str, prog: float = 0.6) -> bool:
    """Is the verifier's quoted evidence really in the short text? (>= 60% of its word stems).

    This checks the citation, not the meaning (N1): a model that "quotes" words copied from the
    fact instead of the short text has not found the fact.
    """
    frag = _tokens(fragment)
    if not frag:
        return False
    sk = {_rdzen(t) for t in _tokens(skrot)}
    return sum(_rdzen(t) in sk for t in frag) / len(frag) >= prog


# Polish number words by stem -> value (cardinals and ordinals, enough for emergency calls)
_LICZEBNIKI = {
    "jed": 1, "pierw": 1, "dwa": 2, "dwie": 2, "dwoj": 2, "dwóch": 2, "dwu": 2, "drug": 2,
    "trzy": 3, "trzech": 3, "trzec": 3, "troj": 3, "czter": 4, "czwart": 4, "pięć": 5, "pięci": 5,
    "piąt": 5, "sześć": 6, "sześci": 6, "szóst": 6, "siedem": 7, "siedmi": 7, "siódm": 7,
    "osiem": 8, "ośmi": 8, "ósm": 8, "dziewięć": 9, "dziewięci": 9, "dziewiąt": 9,
    "dziesięć": 10, "dziesięci": 10, "dziesiąt": 10,
}


def _liczby(s: str) -> set[int]:
    """Numbers in a text, written as digits or as Polish number words."""
    out: set[int] = set()
    for t in _tokens(s):
        digits = "".join(c for c in t if c.isdigit())
        if digits:
            out.add(int(digits))
            continue
        for stem, val in _LICZEBNIKI.items():
            if t.startswith(stem):
                out.add(val)
                break
    return out


def dodane_liczby(oryginal: str, skrot: str) -> list[str]:
    """Numbers in the short text that the original does not contain (N4). Only ever stricter."""
    if not oryginal:
        return []
    obce = _liczby(skrot) - _liczby(oryginal)
    return [f"liczba {n}, której nie ma w wezwaniu" for n in sorted(obce)]


NEGACJE = {"nie", "nikt", "nikogo", "niczego", "nic", "brak", "bez", "żaden", "żadnych", "zero"}


def zgubiona_negacja(fakt: str, fragment: str) -> bool:
    """Fact has a negation but the quoted evidence has none (N4). Can only make checks stricter."""
    neg = lambda s: any(t in NEGACJE or t.startswith("nie") and len(t) > 3 for t in _tokens(s))  # noqa: E731
    return neg(fakt) and not neg(fragment)


async def _emit(on_event: OnEvent, **ev: Any) -> None:
    if on_event is None:
        return
    try:
        res = on_event(ev)
        if inspect.isawaitable(res):
            await res
    except Exception:  # a broken UI callback must never break the pipeline
        pass


# --- agents -----------------------------------------------------------------------------------

async def skracacz(tekst: str, braki: list[str] | None = None,
                   tylko: list[str] | None = None) -> tuple[dict[str, str], float]:
    user = f'Wezwanie: "{_norm(tekst)}"'
    if tylko:
        # positive instruction works better on small models than "remove X"
        user += ("\n\nNapisz skrót zawierający WYŁĄCZNIE te informacje, nic więcej: "
                 + "; ".join(tylko) + ".")
    elif braki:
        user += "\n\nPoprzedni skrót był błędny: " + "; ".join(braki) + ". Popraw to we wszystkich wariantach."
    data, dt = await llm.ask_json(_prompt("skracacz"), user, SCHEMA_SKRACACZ, name="skracacz")
    warianty = {w: _norm(data.get(w, "")) for w in WARIANTY}
    return {w: t for w, t in warianty.items() if t}, dt


async def fakty(tekst: str) -> tuple[list[str], float, list[str]]:
    """(facts the short text must keep, seconds, private facts it should drop)."""
    data, dt = await llm.ask_json(
        _prompt("weryfikator_fakty"), f'Wezwanie: "{_norm(tekst)}"', SCHEMA_FAKTY, name="fakty"
    )
    out, prywatne = [], []
    for item in data.get("fakty", []):
        if isinstance(item, dict):
            if item.get("rodzaj") == "prywatny":
                # private matter with no bearing on the rescue (YouTube, games): should be dropped
                if _norm(item.get("fakt", "")):
                    prywatne.append(_norm(item["fakt"]))
                continue
            item = item.get("fakt", "")
        f = _norm(item)
        if f and not brak_informacji(f) and not zmyslona_niepewnosc(f, tekst) and fakt_z_wezwania(f, tekst):
            out.append(f)
    return list(dict.fromkeys(out)), dt, prywatne  # drop duplicates, keep order


_OGOLNE = {"osoba", "osoby", "ktoś", "ma", "nie", "wiadomo", "czy", "jest", "są", "był", "była"}


def fakt_z_wezwania(fakt: str, oryginal: str) -> bool:
    """A negation / uncertainty fact must share a meaningful word (stem) with the call.

    Only these are checked: an invented "nie ma potrzeby pomocy" is dangerous, while a positive
    fact written with a synonym ("ciężarna" for "kobieta w ciąży") must stay guarded.
    """
    if not (zgubiona_negacja(fakt, "") or any(m in fakt.lower() for m in _NIEPEWNOSC_FAKT)):
        return True
    words = [t for t in _tokens(fakt) if t not in NIEZNACZACE and t not in _OGOLNE
             and t not in NEGACJE and not t.startswith("nie")]
    if not words:
        return True
    org = {_rdzen(t) for t in _tokens(oryginal)}
    return any(_rdzen(t) in org for t in words)


_NIEPEWNOSC_FAKT = ("nie wiadomo", "prawdopodobnie", "chyba", "może", "możliwe", "nie jest pewne")
_NIEPEWNOSC_WEZWANIE = ("chyba", "nie wiem", "może", "moze", "jakby", "prawdopodobnie", "nie wiadomo",
                        "podobno", "nie jestem pew", "wydaje mi się", "wydaje się", "nie widzę", "nie widac",
                        "nie widać", "albo", "czy ")


def zmyslona_niepewnosc(fakt: str, oryginal: str) -> bool:
    """An uncertainty "fact" when the call expresses no uncertainty at all: invented, drop it."""
    f, o = fakt.lower(), oryginal.lower()
    return any(m in f for m in _NIEPEWNOSC_FAKT) and not any(m in o for m in _NIEPEWNOSC_WEZWANIE)


_PRYWATNE_OGOLNE = {"zgłaszający", "zgłaszająca", "chce", "chcę", "może", "mogę", "aby", "żeby", "swoich",
                    "swój", "osoba", "on", "ona", "się", "wrócił", "wróciło"}


def zbedne_tresci(skrot: str, prywatne: list[str]) -> list[str]:
    """Private facts (YouTube, games) whose content words still appear in the short text."""
    sk = {_rdzen(t) for t in _tokens(skrot)}
    out = []
    for p in prywatne:
        words = [t for t in _tokens(p) if t not in NIEZNACZACE and t not in _PRYWATNE_OGOLNE
                 and t not in NEGACJE]
        if any(_rdzen(t) in sk for t in words):
            out.append(p)
    return out


def brak_informacji(fakt: str) -> bool:
    """"miejsce: nieznane" records that the call has NO address: nothing a short text could lose."""
    t = _tokens(fakt)
    return len(t) <= 3 and any(x.startswith("nieznan") for x in t) and any(
        x in ("miejsce", "adres", "lokalizacja") for x in t)


async def porownaj(lista_faktow: list[str], skrot: str, oryginal: str = "") -> tuple[list[dict], list[str], float]:
    """Return (oceny [{fakt, ocena, fragment}] in fact order, dodane, seconds).

    The original is given only to judge "dodane" (an item present in the original is never added).
    """
    numbered = "\n".join(f"{i}. {f}" for i, f in enumerate(lista_faktow, 1))
    user = f"ORYGINAŁ: \"{oryginal}\"\n\nFAKTY:\n{numbered}\n\nSkrót: \"{skrot}\""
    data, dt = await llm.ask_json(
        _prompt("weryfikator_porownanie"), user, SCHEMA_POROWNANIE, name="porownanie"
    )
    by_nr: dict[int, dict] = {}
    for o in data.get("oceny", []):
        try:
            by_nr.setdefault(int(o.get("nr")), o)
        except (TypeError, ValueError):
            continue
    oceny = []
    for i, f in enumerate(lista_faktow, 1):
        o = by_nr.get(i, {})
        ocena = o.get("ocena") if o.get("ocena") in OCENY else "brak"  # unrated fact = missing
        fragment = _norm(o.get("fragment", ""))
        doslownie = fakt_doslownie_w_skrocie(f, skrot)
        if doslownie:
            # every content word of the fact is literally in the short text: kept, with a real quote
            ocena = "zachowany"
            if not cytat_jest_w_skrocie(fragment, skrot):
                fragment = " ".join(doslownie)
        elif ocena == "zachowany" and not cytat_jest_w_skrocie(fragment, skrot):
            ocena = "brak"  # evidence quoted from nowhere: the fact is not in the short text
        elif ocena == "zachowany" and zgubiona_negacja(f, fragment):
            ocena = "zmieniony"
        oceny.append({"fakt": f, "ocena": ocena, "fragment": fragment})
    przypisz_dowody(oceny)
    dodane = [_norm(d) for d in data.get("dodane", []) if _norm(d)]
    dodane += [d for d in dodane_liczby(oryginal, skrot) if d not in dodane]
    return oceny, dodane, dt


def _rdzenie(s: str) -> set[str]:
    return {_rdzen(t) for t in _tokens(s) if t not in NIEZNACZACE}


def przypisz_dowody(oceny: list[dict]) -> None:
    """One quote cannot prove two facts (in place).

    A "zachowany" fact whose quote shares no word with it, while the same words are the quote of
    another fact that they DO match, is really missing ("kable na chodniku" <- "ludzie podchodzą").
    Synonyms ("ciężarna" for "kobieta w ciąży") are untouched: no other fact claims that quote.
    """
    for i, o in enumerate(oceny):
        if o["ocena"] != "zachowany" or _rdzenie(o["fragment"]) & _rdzenie(o["fakt"]):
            continue
        mine = _rdzenie(o["fragment"])
        for j, other in enumerate(oceny):
            if j == i or other["ocena"] != "zachowany":
                continue
            if mine & _rdzenie(other["fragment"]) and mine & _rdzenie(other["fakt"]):
                o["ocena"], o["fragment"] = "brak", ""
                break


# --- pure logic (no LLM) ----------------------------------------------------------------------

def problemy(oceny: list[dict], dodane: list[str]) -> list[str]:
    """Human-readable reasons a variant fails; empty list = variant passes."""
    out = [f"{o['ocena']}: {o['fakt']}" for o in oceny if o["ocena"] != "zachowany"]
    out += [f"dodane: {d}" for d in dodane]
    return out


def wybierz(warianty: dict[str, str], wyniki: dict[str, list[str]], oryginal: str = "",
            zbedne: dict[str, list[str]] | None = None) -> str | None:
    """Shortest passing variant (words, then chars, then WARIANTY order).

    A variant that is not shorter than the original is never chosen: then the original goes out.
    """
    ok = [w for w in warianty if w in wyniki and not wyniki[w]]
    if oryginal:
        ok = [w for w in ok if len(warianty[w]) < len(oryginal) and slowa(warianty[w]) <= slowa(oryginal)]
    if not ok:
        return None
    order = {w: i for i, w in enumerate(WARIANTY)}
    zb = zbedne or {}
    return min(ok, key=lambda w: (bool(zb.get(w)), slowa(warianty[w]), len(warianty[w]), -order.get(w, 0)))


def braki_do_poprawy(wyniki: dict[str, list[str]]) -> list[str]:
    """What round 1 lost, for the round-2 prompt (facts lost by any variant, plus additions)."""
    out: list[str] = []
    for reasons in wyniki.values():
        for r in reasons:
            kind, _, what = r.partition(": ")
            item = {
                "zbędne": f"„{what}” (sprawa prywatna, nie dotyczy ratowania: usuń całkowicie, niczym nie zastępuj)",
                "dodane": f"„{what}” (tego nie ma w wezwaniu, usuń)",
                "zmieniony": f"„{what}” (zmieniłeś sens, zapisz wiernie)",
            }.get(kind, f"„{what}” (brak)")
            if item not in out:
                out.append(item)
    return out


# --- orchestration ----------------------------------------------------------------------------

async def _runda(
    nr: int, lista_faktow: list[str], warianty: dict[str, str], on_event: OnEvent, oryginal: str = ""
) -> tuple[dict[str, list[dict]], dict[str, list[str]], float]:
    """Verify all distinct variant texts in parallel. Returns (oceny, problemy, seconds)."""
    await _emit(on_event, krok="porownanie", faza="start", runda=nr)
    t0 = time.perf_counter()
    unique = list(dict.fromkeys(warianty.values()))
    results = await asyncio.gather(*(porownaj(lista_faktow, t, oryginal) for t in unique))
    by_text = dict(zip(unique, results))
    oceny = {w: by_text[t][0] for w, t in warianty.items()}
    wyniki = {w: problemy(by_text[t][0], by_text[t][1]) for w, t in warianty.items()}
    dt = time.perf_counter() - t0
    await _emit(
        on_event, krok="porownanie", faza="koniec", runda=nr, s=dt,
        werdykty={w: {"przechodzi": not p, "problemy": p} for w, p in wyniki.items()},
    )
    return oceny, wyniki, dt


def _oryginal(tekst: str, lista_faktow: list[str], oceny, odrzucone, runda, czasy) -> WynikSkrotu:
    return WynikSkrotu(
        oryginal=tekst, skrot=tekst, wariant="oryginal", fakty=lista_faktow,
        oceny=oceny, odrzucone=odrzucone, runda=runda, czasy=czasy,
    )


async def skroc(tekst: str, on_event: OnEvent = None) -> WynikSkrotu:
    tekst = _norm(tekst)
    if not tekst:
        raise ValueError("pusty tekst")
    rundy_max = int(llm.config().get("rundy_max", 2))
    t_start = time.perf_counter()
    czasy: dict[str, float] = {}
    oceny_all: dict[str, list[dict]] = {}
    odrzucone: dict[str, list[str]] = {}
    lista_faktow: list[str] = []
    runda = 0

    def done(w: WynikSkrotu) -> WynikSkrotu:
        w.czasy["razem"] = time.perf_counter() - t_start
        return w

    try:
        # Step 1: Skracacz ‖ Fakty
        await _emit(on_event, krok="skracacz", faza="start", runda=1)
        await _emit(on_event, krok="fakty", faza="start", runda=1)

        async def run_skracacz():
            r = await skracacz(tekst)
            await _emit(on_event, krok="skracacz", faza="koniec", runda=1, s=r[1], warianty=r[0])
            return r

        async def run_fakty():
            r = await fakty(tekst)
            await _emit(on_event, krok="fakty", faza="koniec", runda=1, s=r[1], fakty=r[0],
                        prywatne=r[2])
            return r

        (warianty, czasy["skracacz"]), (lista_faktow, czasy["fakty"], prywatne) = await asyncio.gather(
            run_skracacz(), run_fakty()
        )
        zapas: tuple[str, str, int] | None = None  # best passing variant that still has private content
        if not lista_faktow or not warianty:
            reason = "Weryfikator nie wypisał faktów" if not lista_faktow else "Skracacz nic nie zwrócił"
            await _emit(on_event, krok="wybor", faza="koniec", wariant="oryginal", powod=reason)
            return done(_oryginal(tekst, lista_faktow, {}, {"_blad": [reason]}, 1, czasy))

        for runda in range(1, rundy_max + 1):
            if runda > 1:
                braki = braki_do_poprawy(poprzednie)
                # cleanup round (variant was correct but had private content): list what to keep
                tylko = lista_faktow if zapas is not None and zapas[2] == runda - 1 else None
                await _emit(on_event, krok="skracacz", faza="start", runda=runda, braki=braki)
                warianty, dt = await skracacz(tekst, braki, tylko)
                czasy[f"skracacz_r{runda}"] = dt
                await _emit(on_event, krok="skracacz", faza="koniec", runda=runda, s=dt,
                            warianty=warianty)
                if not warianty:
                    break
            oceny, wyniki, dt = await _runda(runda, lista_faktow, warianty, on_event, tekst)
            czasy["porownanie" if runda == 1 else f"porownanie_r{runda}"] = dt
            suffix = "" if runda == 1 else f"_r{runda}"
            for w in warianty:
                oceny_all[w + suffix] = oceny[w]
                if wyniki[w]:
                    odrzucone[w + suffix] = wyniki[w]
            zbedne = {w: zbedne_tresci(t, prywatne) for w, t in warianty.items()}
            best = wybierz(warianty, wyniki, tekst, zbedne)
            if best and (not zbedne[best] or runda == rundy_max):
                await _emit(on_event, krok="wybor", faza="koniec", runda=runda, wariant=best,
                            skrot=warianty[best], zbedne=zbedne[best])
                return done(WynikSkrotu(
                    oryginal=tekst, skrot=warianty[best], wariant=best, fakty=lista_faktow,
                    oceny=oceny_all, odrzucone=odrzucone, runda=runda, czasy=czasy,
                ))
            if best:
                # correct, but carries private content (YouTube...): keep it, ask for a cleaner one
                if zapas is None or slowa(warianty[best]) < slowa(zapas[1]):
                    zapas = (best, warianty[best], runda)
                poprzednie = {w: [f"zbędne: {p}" for p in zbedne[w]] for w in warianty}
            else:
                poprzednie = wyniki

        if zapas:
            best, skrot_zapas, runda_zapas = zapas
            await _emit(on_event, krok="wybor", faza="koniec", runda=runda, wariant=best, skrot=skrot_zapas)
            return done(WynikSkrotu(
                oryginal=tekst, skrot=skrot_zapas, wariant=best, fakty=lista_faktow,
                oceny=oceny_all, odrzucone=odrzucone, runda=runda_zapas, czasy=czasy,
            ))
        await _emit(on_event, krok="wybor", faza="koniec", runda=runda, wariant="oryginal",
                    powod=f"żaden wariant nie przeszedł po {runda} rundach")
        return done(_oryginal(tekst, lista_faktow, oceny_all, odrzucone, runda, czasy))

    except llm.LLMError as e:
        await _emit(on_event, krok="wybor", faza="blad", wariant="oryginal", blad=str(e))
        odrzucone["_blad"] = [str(e)]
        return done(_oryginal(tekst, lista_faktow, oceny_all, odrzucone, runda, czasy))
=======
=======
>>>>>>> 0f61ca86c4e58d2910d6cbcc703bc538573c9aa8
    skrot: str
    wariant: str
    fakty: list[str]
    oceny: dict[str, list[dict]]
    odrzucone: dict[str, list[str]]
    runda: int
    czasy: dict[str, float]


def _prompt(name: str) -> str:
    return (PROMPTS / name).read_text(encoding="utf-8").strip()


def _facts(value: Any) -> list[str]:
    facts = value.get("fakty") if isinstance(value, dict) else None
    if not isinstance(facts, list) or not facts or any(not isinstance(f, str) or not f.strip() for f in facts):
        raise LLMError("invalid or empty fact list")
    if len(set(facts)) != len(facts):
        raise LLMError("duplicate facts")
    return facts


def _variants(value: Any) -> dict[str, str]:
    if not isinstance(value, dict) or any(not isinstance(value.get(n), str) or not value[n].strip() for n in VARIANT_NAMES):
        raise LLMError("invalid variants")
    return {n: value[n].strip() for n in VARIANT_NAMES}


def _grades(value: Any, facts: list[str]) -> dict[str, dict]:
    items = value.get("warianty") if isinstance(value, dict) else None
    if not isinstance(items, list) or len(items) != 3:
        raise LLMError("expected exactly three grades")
    result: dict[str, dict] = {}
    for item in items:
        if not isinstance(item, dict) or item.get("nazwa") not in VARIANT_NAMES:
            raise LLMError("invalid grade name")
        name = item["nazwa"]
        if name in result or not isinstance(item.get("dodane"), list) or any(not isinstance(x, str) for x in item["dodane"]):
            raise LLMError("duplicate grade or invalid additions")
        grades = item.get("oceny")
        if not isinstance(grades, list) or len(grades) != len(facts):
            raise LLMError("grade does not cover every fact")
        seen: dict[str, dict] = {}
        for grade in grades:
            if not isinstance(grade, dict) or grade.get("fakt") not in facts or grade.get("ocena") not in VERDICTS or not isinstance(grade.get("fragment"), str):
                raise LLMError("invalid fact grade")
            if grade["fakt"] in seen:
                raise LLMError("duplicate fact grade")
            seen[grade["fakt"]] = grade
        result[name] = {"oceny": [seen[f] for f in facts], "dodane": item["dodane"]}
    return result


def _format_problems(candidate: str) -> list[str]:
    letters = [c for c in candidate if c.isalpha()]
    if len(letters) >= 20 and sum(c.isupper() for c in letters) / len(letters) > 0.7:
        return ["zapisz zwykłą polszczyzną, nie samymi wielkimi literami"]
    return []


async def skroc(tekst: str, llm: StructuredLLM | None = None) -> WynikSkrotu:
    if not tekst.strip():
        raise ValueError("empty call text")
    try:
        return await _skroc_impl(tekst, llm or OllamaLLM())
    except LLMError as exc:
        return WynikSkrotu(tekst, tekst, "oryginal", [], {}, {"llm": [str(exc)]}, 0, {})


async def _skroc_impl(tekst: str, llm: StructuredLLM) -> WynikSkrotu:
    if not tekst.strip():
        raise ValueError("empty call text")
    timings: dict[str, float] = {}
    start = time.perf_counter()
    shrink_task = asyncio.create_task(llm.ask(_prompt("skracacz.md"), tekst, VARIANTS_SCHEMA))
    fact_task = asyncio.create_task(llm.ask(_prompt("weryfikator_fakty.md"), tekst, FACTS_SCHEMA))
    variants_result, facts_result = await asyncio.gather(shrink_task, fact_task)
    timings["skracacz_i_fakty"] = time.perf_counter() - start
    facts = _facts(facts_result)
    variants = _variants(variants_result)
    all_grades: dict[str, list[dict]] = {}
    rejected: dict[str, list[str]] = {}

    for round_number in (1, 2):
        start = time.perf_counter()
        payload = json.dumps({"fakty": facts, "warianty": variants}, ensure_ascii=False)
        grades = _grades(await llm.ask(_prompt("weryfikator_porownanie.md"), payload, GRADE_SCHEMA), facts)
        timings[f"porownanie_{round_number}"] = time.perf_counter() - start
        passed: list[tuple[int, str, str]] = []
        missing: list[str] = []
        for name, candidate in variants.items():
            grade = grades[name]
            all_grades[name] = grade["oceny"]
            problems = [g["fakt"] for g in grade["oceny"] if g["ocena"] != "zachowany"] + [f"dodano: {x}" for x in grade["dodane"]]
            problems += _format_problems(candidate)
            rejected[name] = problems
            missing.extend(problems)
            if not problems:
                passed.append((len(candidate.encode("utf-8")), name, candidate))
        if passed:
            _, name, candidate = min(passed)
            return WynikSkrotu(tekst, candidate, name, facts, all_grades, rejected, round_number, timings)
        if round_number == 1:
            start = time.perf_counter()
            feedback = "\nPoprzednie warianty odrzucono; popraw te problemy: " + "; ".join(dict.fromkeys(missing))
            variants = _variants(await llm.ask(_prompt("skracacz.md"), tekst + feedback, VARIANTS_SCHEMA))
            timings["skracacz_2"] = time.perf_counter() - start
    return WynikSkrotu(tekst, tekst, "oryginal", facts, all_grades, rejected, 2, timings)
<<<<<<< HEAD
>>>>>>> 0f61ca8 (feat: add SEDNO local prototype and evaluation dashboard)
=======
>>>>>>> 0f61ca86c4e58d2910d6cbcc703bc538573c9aa8
