"""Skracacz + Weryfikator: shorten an emergency call without losing meaning.

Flow (docs/SEDNO_architektura_MVP.md §1-2), wired as a LangGraph graph in sedno/agents/graph.py:
  1. Skracacz (LLM) -> 3 variants   ||   Weryfikator step 1 (LLM, never sees variants) -> facts
  2. Weryfikator step 2 (LLM): each variant vs facts -> kept / changed / missing + added info
  3. Code picks the shortest variant that kept every fact and added nothing
  4. Nothing passed -> round 2 with the list of what was lost; still nothing -> send the original (N2)

Used both by the node (calls) and by the services (replies).
CLI: python -m sedno.agents.shrink "tekst wezwania"   (results appended to var/node/wyniki.jsonl)
"""
from __future__ import annotations

import asyncio
import inspect
import json
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal

from pydantic import BaseModel, Field

from sedno.common import llm

PROMPTS_DIR = Path(__file__).resolve().parents[1] / "prompts"
RESULTS_FILE = llm.REPO_ROOT / "var" / "node" / "wyniki.jsonl"
VARIANTS = ("zwiezly", "krotki", "minimalny")
MAX_ROUNDS = 2

StepCallback = Callable[[dict], Awaitable[None] | None]


# ---------- LLM output schemas ----------
class Warianty(BaseModel):
    zwiezly: str
    krotki: str
    minimalny: str


class Fakty(BaseModel):
    fakty: list[str] = Field(default_factory=list)


Werdykt = Literal["zachowany", "zmieniony", "brak"]


class OcenaWariantu(BaseModel):
    # Compact on purpose: on CPU every generated token costs ~0.13 s, so the model returns
    # only one verdict per numbered fact (same order) - code joins them back with the fact texts.
    nazwa: str
    oceny: list[Werdykt] = Field(default_factory=list)
    dodane: list[str] = Field(default_factory=list)


class Porownanie(BaseModel):
    warianty: list[OcenaWariantu] = Field(default_factory=list)


# ---------- contract (§9.1) ----------
@dataclass
class WynikSkrotu:
    oryginal: str
    skrot: str                      # text to send
    wariant: str                    # zwiezly|krotki|minimalny|oryginal
    fakty: list[str]
    oceny: dict[str, list[dict]]    # variant -> [{fakt, ocena, fragment}]
    odrzucone: dict[str, list[str]] # variant -> what is missing / what was added
    runda: int
    czasy: dict[str, float]
    zrodla: dict[str, str] = field(default_factory=dict)  # agent -> "ollama" | "cache" (extra, for UI)


def _prompt(name: str) -> str:
    return (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")


def word_count(text: str) -> int:
    return len(text.split())


async def _emit(on_step: StepCallback | None, **event: Any) -> None:
    if on_step is None:
        return
    result = on_step(event)
    if inspect.isawaitable(result):
        await result


# ---------- agents ----------
TokenCallback = Callable[[str], None]


def _stream(on_token: TokenCallback | None) -> dict:
    """Pass on_token to the LLM client only when somebody listens (live UI) and the client supports it."""
    supported = "on_token" in inspect.signature(llm.ask_json).parameters
    return {"on_token": on_token} if on_token and supported else {}


async def _skracacz(tekst: str, problemy: tuple[list[str], list[str]] | None,
                    on_token: TokenCallback | None = None) -> llm.LLMResult[Warianty]:
    user = f"Wezwanie: {tekst}"
    if problemy:
        lost, added = problemy
        if lost:
            user += "\nPoprzedni skrót zgubił: " + "; ".join(lost) + ". Uwzględnij to."
        if added:
            user += "\nPoprzedni skrót dodał informacje spoza wezwania: " + "; ".join(added) + ". Nie dodawaj ich."
    return await llm.ask_json(_prompt("skracacz"), user, Warianty, agent="skracacz", **_stream(on_token))


async def _fakty(tekst: str, on_token: TokenCallback | None = None) -> llm.LLMResult[Fakty]:
    return await llm.ask_json(_prompt("weryfikator_fakty"), f"Wezwanie: {tekst}", Fakty, agent="fakty",
                              **_stream(on_token))


async def _porownaj(fakty: list[str], warianty: Warianty,
                    on_token: TokenCallback | None = None) -> llm.LLMResult[Porownanie]:
    lines = ["Fakty:"] + [f"{i}. {f}" for i, f in enumerate(fakty, 1)] + ["Warianty:"]
    lines += [f'- {name}: "{getattr(warianty, name)}"' for name in VARIANTS]
    return await llm.ask_json(_prompt("weryfikator_porownanie"), "\n".join(lines), Porownanie, agent="porownanie",
                              **_stream(on_token))


# ---------- deterministic judging (code, not model) ----------
_STEM = 4            # crude Polish stemming: compare 4-letter word prefixes ("sąsiadka" ~ "sąsiadki")
_RESTATED = 0.6      # share of an "added" item's words found in one fact -> it is that fact restated, not new info


def _stems(text: str) -> set[str]:
    words = "".join(c if c.isalnum() else " " for c in text.lower()).split()
    return {w[:_STEM] for w in words}


def _digits(text: str) -> set[str]:
    return set("".join(c if c.isdigit() else " " for c in text).split())


def is_restated_fact(added: str, fakty: list[str]) -> bool:
    """True when an item the model listed as "dodane" is really one of the facts restated.

    Small models list a fact in "dodane" just because the variant words it differently. Such an item
    is ignored only if it brings no new number and most of its words (by prefix) appear in a single fact.
    """
    stems = _stems(added)
    if not stems:
        return True
    for fakt in fakty:
        if _digits(added) <= _digits(fakt) and len(stems & _stems(fakt)) / len(stems) >= _RESTATED:
            return True
    return False


_NUMBER_WORDS = {"jeden": "1", "jedna": "1", "dwa": "2", "dwie": "2", "dwóch": "2", "trzy": "3", "trzech": "3",
                 "cztery": "4", "pięć": "5", "sześć": "6", "siedem": "7", "osiem": "8", "dziewięć": "9", "dziesięć": "10"}
# N4 markers that must survive shortening; the words in one group may replace each other ("chyba" ~ "ok.").
_UNCERTAIN = {"chyba", "może", "ok", "około", "prawdopodobnie", "podobno"}
_UNKNOWN = ("nie wiem", "nie wiadomo", "niewiadomo", "nieznan", "niejasne")
_NEGATION = {"nie", "nikt", "nikogo", "nikomu", "nic", "brak", "bez", "żaden", "żadna", "żadnych", "ani"}


def _words(text: str) -> list[str]:
    words = "".join(c if c.isalnum() else " " for c in text.lower()).split()
    return [_NUMBER_WORDS.get(w, w) for w in words]


def _uncertain(text: str) -> int:
    return sum(w in _UNCERTAIN for w in text.split())


def _unknown(text: str) -> int:
    return sum(text.count(m) for m in _UNKNOWN)


def _negations(text: str) -> int:
    return sum(w in _NEGATION for w in text.split())


def lost_markers(fakty: list[str], wariant: str) -> list[str]:
    """Facts whose number, uncertainty or negation did not survive in the variant (N4), checked by code.

    A safety net under the model's verdicts: small models pass "sąsiadka wyszła" for "nie wiem czy
    sąsiadka wyszła". Numbers must appear in the variant; "chyba"-like and "nie wiadomo"-like markers
    are counted per group (the variant needs at least as many as all facts together); the variant needs
    at least one negation word per fact that contains a negation.
    """
    text = " ".join(_words(wariant))
    facts = [(f, " ".join(_words(f))) for f in fakty]
    lost = [f for f, ft in facts if any(w.isdigit() and w not in text.split() for w in ft.split())]
    for count in (_uncertain, _unknown):
        if sum(count(ft) for _, ft in facts) > count(text):
            lost += [f for f, ft in facts if count(ft) and f not in lost]
    negated = [f for f, ft in facts if _negations(ft)]
    if len(negated) > _negations(text):
        lost += [f for f in negated if f not in lost]
    return lost


def judge(fakty: list[str], warianty: Warianty, porownanie: Porownanie) -> tuple[dict, dict]:
    """Return (oceny, odrzucone). A variant passes when every fact is 'zachowany' and nothing was added
    ("dodane" items that only restate a fact are ignored, see is_restated_fact). Code also rejects a
    variant that lost a number, uncertainty or negation, whatever the model said (see lost_markers).

    Verdicts are matched to facts by position. Defensive: a missing verdict counts as 'brak'
    (also when the model returned fewer verdicts than facts); a variant the model skipped is rejected.
    """
    by_name = {v.nazwa.strip().lower(): v for v in porownanie.warianty}
    oceny: dict[str, list[dict]] = {}
    odrzucone: dict[str, list[str]] = {}
    for name in VARIANTS:
        verdict = by_name.get(name)
        rated = verdict.oceny if verdict else []
        rows = [{"fakt": fakt, "ocena": rated[i] if i < len(rated) else "brak", "fragment": ""}
                for i, fakt in enumerate(fakty)]
        lost = lost_markers(fakty, getattr(warianty, name))
        for r in rows:  # code overrides the model when a number / uncertainty / negation is gone (N4)
            if r["fakt"] in lost and r["ocena"] == "zachowany":
                r["ocena"], r["fragment"] = "zmieniony", "kod: zgubiona liczba, niepewność lub negacja"
        oceny[name] = rows

        problems = [f"{r['ocena']}: {r['fakt']}" for r in rows if r["ocena"] != "zachowany"]
        if verdict:
            problems += [f"dodane: {d}" for d in verdict.dodane if d.strip() and not is_restated_fact(d, fakty)]
        else:
            problems.append("brak oceny weryfikatora")
        if not getattr(warianty, name).strip():
            problems.append("pusty wariant")
        if problems:
            odrzucone[name] = problems
    return oceny, odrzucone


def pick(warianty: Warianty, odrzucone: dict) -> str | None:
    """Shortest (in words, then characters) variant that passed."""
    passed = [n for n in VARIANTS if n not in odrzucone]
    if not passed:
        return None
    return min(passed, key=lambda n: (word_count(getattr(warianty, n)), len(getattr(warianty, n))))


def _problems(odrzucone: dict) -> tuple[list[str], list[str]]:
    """(lost or changed facts, added information) across all rejected variants, without duplicates."""
    lost: list[str] = []
    added: list[str] = []
    for problems in odrzucone.values():
        for p in problems:
            kind, _, what = p.partition(": ")
            target = added if kind == "dodane" else lost if kind in ("brak", "zmieniony") else None
            if target is not None and what not in target:
                target.append(what)
    return lost, added


# ---------- main entry ----------
async def skroc(tekst: str, on_step: StepCallback | None = None) -> WynikSkrotu:
    """Shorten `tekst`. Never raises because of the LLM: on any failure returns the original (N2).

    The flow is the LangGraph graph in sedno.agents.graph (skracacz || fakty -> porownanie -> wybor
    -> [poprawka -> porownanie] -> END / oryginal). on_step (optional, sync or async) receives every node event
    {"node", "agent", "phase": "start"|"done"|"error", "message", "seconds", "data"} for ACP / Streamlit.
    """
    from sedno.agents.graph import run  # graph imports this module

    return await run(tekst, on_step)


def save_result(w: WynikSkrotu, path: Path = RESULTS_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(asdict(w), ensure_ascii=False) + "\n")


if __name__ == "__main__":  # manual check only (this is not the ACP process, stdout is fine here)
    wynik = asyncio.run(skroc(" ".join(sys.argv[1:]) or sys.stdin.read()))
    save_result(wynik)
    print(json.dumps(asdict(wynik), ensure_ascii=False, indent=2))
