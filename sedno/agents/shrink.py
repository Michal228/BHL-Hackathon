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

from sedno.agents.jezyk import aktywny as L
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
                       "rodzaj": {"type": "string", "enum": ["ratunkowy", "szum"]},
                       "waga": {"type": "string", "enum": ["kluczowy", "pomocniczy"]}},
        "required": ["fakt", "rodzaj", "waga"],
    }},
        # questions the operator should ask the caller (missing address, breathing...)
        "dopytaj": {"type": "array", "items": {"type": "string"}, "maxItems": 3}},
    "required": ["fakty", "dopytaj"],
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
    skrot: str                      # tekst do wysłania
    wariant: str                    # zwiezly|krotki|minimalny|oryginal
    fakty: list[str]
    oceny: dict[str, list[dict]]    # wariant -> [{fakt, ocena, fragment}]
    odrzucone: dict[str, list[str]] # wariant -> czego brakuje / co dodał
    runda: int
    czasy: dict[str, float] = field(default_factory=dict)


def _prompt(name: str) -> str:
    return (L().prompty / f"{name}.md").read_text(encoding="utf-8")


def _norm(s: str) -> str:
    return " ".join(str(s).split())


def slowa(s: str) -> int:
    return len(s.split())


def _tokens(s: str) -> list[str]:
    return [t for t in "".join(c.lower() if c.isalnum() else " " for c in s).split() if t]


_FOLD = str.maketrans("ąćęłńóśźż", "acelnoszz")


def _bez_ogonkow(s: str) -> str:
    """Lowercase, diacritics folded: noisy input ("piec", "zaden", "wydaje mi sie") still matches."""
    return s.lower().translate(_FOLD)


def _rdzen(t: str) -> str:
    # crude stem, diacritics folded: "mieszkańcy" / "mieszkanci" / "mieszkańców" all match
    return t.translate(_FOLD)[:4]




def fakt_doslownie_w_skrocie(fakt: str, skrot: str) -> list[str]:
    """Words of the short text that carry every meaningful word of the fact, or [] if any is missing.

    Literal presence only: if all content words (stems, diacritics folded) of the fact are in the
    short text, the fact is there whatever the model says. A lost negation or a different number
    means a missing word, so it is never upgraded.
    """
    potrzebne = [_rdzen(t) for t in _tokens(fakt) if t not in L().nieznaczace]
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




def _liczby(s: str) -> set[int]:
    """Numbers in a text, written as digits or as Polish number words."""
    out: set[int] = set()
    for t in _tokens(s):
        digits = "".join(c for c in t if c.isdigit())
        if digits:
            out.add(int(digits))
            continue
        tf = _bez_ogonkow(t)
        for stem, val in L().liczebniki.items():
            if tf.startswith(_bez_ogonkow(stem)):
                out.add(val)
                break
    return out


def zgubiona_niepewnosc(oryginal: str, skrot: str) -> bool:
    """The call says "chyba / I think" but the short text states it as certain (N4).

    Independent of the fact list, which can lose the uncertainty too. Only ever stricter.
    """
    o, s = f" {_bez_ogonkow(oryginal)} ", f" {_bez_ogonkow(skrot)} "
    return (any(_bez_ogonkow(m) in o for m in L().niepewnosc_wyrazna)
            and not any(_bez_ogonkow(m) in s for m in L().niepewnosc_w_skrocie))


def dodane_liczby(oryginal: str, skrot: str) -> list[str]:
    """Numbers in the short text that the original does not contain (N4). Only ever stricter."""
    if not oryginal:
        return []
    obce = _liczby(skrot) - _liczby(oryginal)
    return [L().t["liczba"].format(n) for n in sorted(obce)]




def _ma_prefiks_negacji(t: str) -> bool:
    """Polish "nie-" words that ARE negations of a state ("nieprzytomny", "nieczynny").

    Only a short explicit list: a bare prefix rule would also catch "niedaleko", "niebezpieczny",
    "nieciężki", which are not lost negations (a real bug found on the Disaster Response data).
    """
    return t in L().negacje_slowa


def zgubiona_negacja(fakt: str, fragment: str) -> bool:
    """Fact has a negation but the quoted evidence has none (N4). Can only make checks stricter."""
    negacje = {_bez_ogonkow(n) for n in L().negacje}
    neg = lambda s: any(_bez_ogonkow(t) in negacje or _ma_prefiks_negacji(t) for t in _tokens(s))  # noqa: E731
    # words that carry the negation in their meaning: "uwięzieni" = "nie mogą wyjść"
    przeczace = tuple(_bez_ogonkow(x) for x in L().przeczenie_w_znaczeniu)
    neg_frag = neg(fragment) or any(_bez_ogonkow(t).startswith(przeczace) for t in _tokens(fragment)) if przeczace \
        else neg(fragment)
    return neg(fakt) and not neg_frag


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
    user = L().t["wezwanie"].format(_norm(tekst))
    if tylko:
        # positive instruction works better on small models than "remove X"
        user += L().t["tylko"].format("; ".join(tylko))
    elif braki:
        user += L().t["braki"].format("; ".join(braki))
    data, dt = await llm.ask_json(_prompt("skracacz"), user, SCHEMA_SKRACACZ, name="skracacz")
    warianty = {w: _norm(data.get(w, "")) for w in WARIANTY}
    return {w: t for w, t in warianty.items() if t}, dt




_SLUZBY = ("polic", "straż", "straz", "strażak", "lekarz", "karetk", "pogotow", "ratownik", "medyczn", "szpital",
           "wydoby", "ewakuac", "police", "fire", "doctor", "ambulance", "medical", "hospital", "rescue", "evacuat")


def kluczowy_z_urzedu(fakt: str) -> bool:
    """Facts the code never lets be dropped, whatever weight the model gave them."""
    f = _bez_ogonkow(fakt)
    return (f.startswith(_bez_ogonkow(L().miejsce)) or any(c.isdigit() for c in f) or bool(_liczby(fakt))
            or zgubiona_negacja(fakt, "") or any(_bez_ogonkow(m) in f for m in L().niepewnosc_fakt)
            or any(_bez_ogonkow(x) in f for x in _SLUZBY))


async def fakty(tekst: str) -> tuple[list[str], float, list[str], list[str], set[str]]:
    """(facts the short text must keep, seconds, noise it should drop, questions for the caller,
    secondary facts that may be dropped)."""
    data, dt = await llm.ask_json(
        _prompt("weryfikator_fakty"), L().t["wezwanie"].format(_norm(tekst)), SCHEMA_FAKTY, name="fakty"
    )
    out, prywatne, bez_adresu, pomocnicze = [], [], False, set()
    for item in data.get("fakty", []):
        waga = item.get("waga") if isinstance(item, dict) else None
        if isinstance(item, dict):
            if item.get("rodzaj") in ("szum", "prywatny"):
                # noise with no bearing on the rescue (lecture, YouTube, games): should be dropped
                if _norm(item.get("fakt", "")):
                    prywatne.append(_norm(item["fakt"]))
                continue
            item = item.get("fakt", "")
        f = _norm(item)
        if f and brak_informacji(f):
            bez_adresu = True
        elif f and not zmyslona_niepewnosc(f, tekst) and fakt_z_wezwania(f, tekst):
            out.append(f)
            if waga == "pomocniczy" and not kluczowy_z_urzedu(f):
                pomocnicze.add(f)
    out = usun_duplikaty_niepewnosci(list(dict.fromkeys(out)))
    dopytaj = [_norm(q) for q in data.get("dopytaj", []) if _norm(q)][:3]
    miejsca = [f for f in out if f.lower().startswith(L().miejsce)]
    pytanie = None
    if bez_adresu or not miejsca:
        pytanie = L().pytanie_adres  # no address is the one gap that always needs a question
    elif not any(c.isdigit() for f in miejsca for c in f):
        pytanie = L().pytanie_miejsce  # "politechnika warszawska": a campus, not an address
    if pytanie:
        dopytaj = [pytanie] + [q for q in dopytaj if not any(w in q.lower() for w in L().slowa_pytan_o_miejsce)][:2]
    return out, dt, prywatne, dopytaj, {f for f in pomocnicze if f in out}


WYMAGANE = ("adres",)  # information without which a call is never sent (unless overridden by a human)


def brakujace_wymagane(lista_faktow: list[str]) -> list[str]:
    """Required information missing from the call. Today: the place ("złamałem nogę" has none).

    A place without a house number (a campus, a village) is NOT blocking: rescuers can go there; the
    operator still gets a question about the exact spot.
    """
    braki = []
    if not any(f.lower().startswith(L().miejsce) for f in lista_faktow):
        braki.append("adres")
    return braki


def uzupelnij(tekst: str, odpowiedzi: dict[str, str]) -> str:
    """Append the caller's answers to the call, so the whole pipeline (and the verifier) runs again."""
    etykiety = {"adres": "Adres" if L().kod == "pl" else "Address"}
    dopiski = [f"{etykiety.get(k, k)}: {_norm(v)}." for k, v in odpowiedzi.items() if _norm(v)]
    return _norm(tekst.rstrip(".") + ". " + " ".join(dopiski)) if dopiski else tekst


def _bez_niepewnosci(fakt: str) -> set[str]:
    skip = L().nieznaczace | L().ogolne | L().slowa_niepewnosci
    return {_rdzen(t) for t in _tokens(fakt) if t not in skip}


def usun_duplikaty_niepewnosci(lista: list[str]) -> list[str]:
    """"profesor chyba zemdlał" + "nie wiadomo czy profesor zemdlał" is one fact, said twice.

    Keep the first (usually the caller's own words); drop a later uncertainty fact with the same
    content words.
    """
    out: list[str] = []
    for f in lista:
        niepewny = any(m in f.lower() for m in L().niepewnosc_fakt)
        if niepewny and any(_bez_niepewnosci(f) and _bez_niepewnosci(f) <= _bez_niepewnosci(g) | {"niew", "unkn"}
                            and any(m in g.lower() for m in L().niepewnosc_fakt) for g in out):
            continue
        out.append(f)
    return out




def fakt_z_wezwania(fakt: str, oryginal: str) -> bool:
    """A negation / uncertainty fact must share a meaningful word (stem) with the call.

    Only these are checked: an invented "nie ma potrzeby pomocy" is dangerous, while a positive
    fact written with a synonym ("ciężarna" for "kobieta w ciąży") must stay guarded.
    """
    if not (zgubiona_negacja(fakt, "") or any(m in fakt.lower() for m in L().niepewnosc_fakt)):
        return True
    words = [t for t in _tokens(fakt) if t not in L().nieznaczace and t not in L().ogolne
             and t not in L().negacje and not _ma_prefiks_negacji(t)]
    if not words:
        return True
    org = {_rdzen(t) for t in _tokens(oryginal)}
    return any(_rdzen(t) in org for t in words)




def zmyslona_niepewnosc(fakt: str, oryginal: str) -> bool:
    """An uncertainty "fact" when the call expresses no uncertainty at all: invented, drop it."""
    f, o = _bez_ogonkow(fakt), _bez_ogonkow(oryginal)
    return (any(_bez_ogonkow(m) in f for m in L().niepewnosc_fakt)
            and not any(_bez_ogonkow(m) in o for m in L().niepewnosc_wezwanie))




def zbedne_tresci(skrot: str, prywatne: list[str]) -> list[str]:
    """Private facts (YouTube, games) whose content words still appear in the short text."""
    sk = {_rdzen(t) for t in _tokens(skrot)}
    out = []
    for p in prywatne:
        words = [t for t in _tokens(p) if t not in L().nieznaczace and t not in L().prywatne_ogolne
                 and t not in L().negacje]
        if any(_rdzen(t) in sk for t in words):
            out.append(p)
    return out


def brak_informacji(fakt: str) -> bool:
    """"miejsce: nieznane" records that the call has NO address: nothing a short text could lose."""
    t = _tokens(fakt)
    return len(t) <= 3 and any(x.startswith(L().nieznane) for x in t) and any(
        x in L().slowa_adresu for x in t)


async def porownaj(lista_faktow: list[str], skrot: str, oryginal: str = "") -> tuple[list[dict], list[str], float]:
    """Return (oceny [{fakt, ocena, fragment}] in fact order, dodane, seconds).

    The original is given only to judge "dodane" (an item present in the original is never added).
    """
    numbered = "\n".join(f"{i}. {f}" for i, f in enumerate(lista_faktow, 1))
    user = L().t["porownanie"].format(oryginal, numbered, skrot)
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
    if oryginal and zgubiona_niepewnosc(oryginal, skrot):
        dodane.append(L().t["pewnosc"])
    return oceny, dodane, dt


def _rdzenie(s: str) -> set[str]:
    return {_rdzen(t) for t in _tokens(s) if t not in L().nieznaczace}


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
            if _rdzenie(o["fakt"]) & _rdzenie(other["fakt"]):
                continue  # two facts about the same thing ("starsza pani" / "starsza pani na wózku") may share a quote
            if mine & _rdzenie(other["fragment"]) and mine & _rdzenie(other["fakt"]):
                o["ocena"], o["fragment"] = "brak", ""
                break


# --- pure logic (no LLM) ----------------------------------------------------------------------

def problemy(oceny: list[dict], dodane: list[str], pomocnicze: set[str] | None = None,
             limit: int = 0) -> list[str]:
    """Human-readable reasons a variant fails; empty list = variant passes.

    Up to `limit` MISSING secondary facts are tolerated (config `dopuszczalne_pominiecia`); a changed
    meaning ("zmieniony") always fails, and key facts may never be missing.
    """
    pom = pomocnicze or set()
    pominiete = [o for o in oceny if o["ocena"] == "brak" and o["fakt"] in pom][:limit]
    out = [f"{o['ocena']}: {o['fakt']}" for o in oceny if o["ocena"] != "zachowany" and o not in pominiete]
    out += [f"dodane: {d}" for d in dodane]
    return out


def wybierz(warianty: dict[str, str], wyniki: dict[str, list[str]], oryginal: str = "",
            zbedne: dict[str, list[str]] | None = None) -> str | None:
    """Shortest passing variant (words, then chars, then WARIANTY order).

    A variant that is not shorter than the original is never chosen: then the original goes out.
    """
    ok = [w for w in warianty if w in wyniki and not wyniki[w]]
    if oryginal:
        # compare without punctuation: commas and full stops make a short text more readable, not longer
        dl = lambda t: len(" ".join(_tokens(t)))  # noqa: E731
        ok = [w for w in ok if dl(warianty[w]) < dl(oryginal) and slowa(warianty[w]) <= slowa(oryginal)]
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
            item = L().t.get(kind, L().t["brak"]).format(what)
            if item not in out:
                out.append(item)
    return out


# --- orchestration ----------------------------------------------------------------------------

async def _runda(
    nr: int, lista_faktow: list[str], warianty: dict[str, str], on_event: OnEvent, oryginal: str = "",
    pomocnicze: set[str] | None = None,
) -> tuple[dict[str, list[dict]], dict[str, list[str]], float]:
    """Verify all distinct variant texts in parallel. Returns (oceny, problemy, seconds)."""
    await _emit(on_event, krok="porownanie", faza="start", runda=nr)
    t0 = time.perf_counter()
    unique = list(dict.fromkeys(warianty.values()))
    results = await asyncio.gather(*(porownaj(lista_faktow, t, oryginal) for t in unique))
    by_text = dict(zip(unique, results))
    oceny = {w: by_text[t][0] for w, t in warianty.items()}
    limit = int(llm.config().get("dopuszczalne_pominiecia", 0))
    wyniki = {w: problemy(by_text[t][0], by_text[t][1], pomocnicze, limit) for w, t in warianty.items()}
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


TLUMACZ_NA_EN = ("Translate the emergency message from Polish to English. Translate faithfully: keep every "
                 "piece of information, place names and numbers unchanged, keep negations and uncertainty. "
                 "Add nothing. Return JSON only.")


async def skroc(tekst: str, on_event: OnEvent = None) -> WynikSkrotu:
    """Shorten and verify. With config `tlumacz_na_en: true` a Polish call is first translated to
    English and the English prompts and guards do the work (the model is stronger in English)."""
    tekst = _norm(tekst)
    if not tekst:
        raise ValueError("pusty tekst")
    if llm.config().get("tlumacz_na_en") and L().kod == "pl":
        from sedno.agents.jezyk import JEZYK_ROBOCZY

        await _emit(on_event, krok="tlumacz", faza="start", runda=1)
        t0 = time.perf_counter()
        try:
            data, _ = await llm.ask_json(TLUMACZ_NA_EN, tekst, {"type": "object", "properties": {
                "en": {"type": "string"}}, "required": ["en"]}, name="tlumacz_en")
            en = _norm(data.get("en", ""))
        except llm.LLMError:
            en = ""
        dt = time.perf_counter() - t0
        if en:
            await _emit(on_event, krok="tlumacz", faza="koniec", runda=1, s=dt, tekst_en=en)
            token = JEZYK_ROBOCZY.set("en")
            try:
                w = await _skroc(en, on_event)
            finally:
                JEZYK_ROBOCZY.reset(token)
            w.czasy["tlumacz"] = dt
            w.czasy["razem"] = w.czasy.get("razem", 0) + dt
            return w
        await _emit(on_event, krok="tlumacz", faza="blad", runda=1, blad="tłumaczenie nieudane, pracuję po polsku")
    return await _skroc(tekst, on_event)


async def _skroc(tekst: str, on_event: OnEvent = None) -> WynikSkrotu:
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
                        prywatne=r[2], dopytaj=r[3], pomocnicze=sorted(r[4]),
                        brakuje=brakujace_wymagane(r[0]))
            return r

        (warianty, czasy["skracacz"]), (lista_faktow, czasy["fakty"], prywatne, _, pomocnicze) = await asyncio.gather(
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
            oceny, wyniki, dt = await _runda(runda, lista_faktow, warianty, on_event, tekst, pomocnicze)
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
