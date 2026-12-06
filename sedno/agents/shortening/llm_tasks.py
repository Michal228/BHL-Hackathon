"""Prompts, response schemas and local LLM calls for each shortening step."""

from collections.abc import Callable

from sedno.agents.jezyk import aktywny as language
from sedno.common import llm

from .facts import analyze_facts
from .text import normalize
from .variants import WARIANTY
from .verification import OCENY, assess_variant

SCHEMA_SKRACACZ = {
    "type": "object",
    "properties": {w: {"type": "string"} for w in WARIANTY},
    "required": list(WARIANTY),
}
SCHEMA_FAKTY = {
    "type": "object",
    "properties": {"miejsce": {"type": "string", "maxLength": 120},
        "fakty": {"type": "array", "items": {
        "type": "object",
        "properties": {"fakt": {"type": "string"},
                       "rodzaj": {"type": "string", "enum": ["ratunkowy", "szum"]},
                       "waga": {"type": "string", "enum": ["kluczowy", "pomocniczy"]}},
        "required": ["fakt", "rodzaj", "waga"],
    }},
        # questions the operator should ask the caller (missing address, breathing...)
        "dopytaj": {"type": "array", "items": {"type": "string"}, "maxItems": 3}},
    "required": ["miejsce", "fakty", "dopytaj"],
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

TLUMACZ_NA_EN = ("Translate the emergency message from Polish to English. Translate faithfully: keep every "
                 "piece of information, place names and numbers unchanged, keep negations and uncertainty. "
                 "Add nothing. Return JSON only.")


def _prompt(name: str) -> str:
    return (language().prompty / f"{name}.md").read_text(encoding="utf-8")


async def skracacz(tekst: str, braki: list[str] | None = None,
                   tylko: list[str] | None = None) -> tuple[dict[str, str], float]:
    messages = language().t
    user = messages["wezwanie"].format(normalize(tekst))
    if tylko:
        user += messages["tylko"].format("; ".join(tylko))
    elif braki:
        user += messages["braki"].format("; ".join(braki))
    data, elapsed = await llm.ask_json(_prompt("skracacz"), user, SCHEMA_SKRACACZ, name="skracacz")
    variants = {name: normalize(data.get(name, "")) for name in WARIANTY}
    return {name: text for name, text in variants.items() if text}, elapsed


async def fakty(tekst: str) -> tuple[list[str], float, list[str], list[str], set[str]]:
    """Return facts, time, noise, follow-up questions and secondary facts."""
    user = language().t["wezwanie"].format(normalize(tekst))
    data, elapsed = await llm.ask_json(_prompt("weryfikator_fakty"), user, SCHEMA_FAKTY, name="fakty")
    facts, noise, questions, secondary = analyze_facts(data, tekst)
    return facts, elapsed, noise, questions, secondary


async def compare_variant(
    facts: list[str], variant: str, original: str, *, match_literal: Callable[[str, str], list[str]],
) -> tuple[list[dict], list[str], float]:
    numbered = "\n".join(f"{i}. {fact}" for i, fact in enumerate(facts, 1))
    user = language().t["porownanie"].format(original, numbered, variant)
    data, elapsed = await llm.ask_json(
        _prompt("weryfikator_porownanie"), user, SCHEMA_POROWNANIE, name="porownanie",
    )
    ratings, additions = assess_variant(data, facts, variant, original, match_literal)
    return ratings, additions, elapsed


async def translate_to_english(text: str) -> str:
    schema = {"type": "object", "properties": {"en": {"type": "string"}}, "required": ["en"]}
    data, _ = await llm.ask_json(TLUMACZ_NA_EN, text, schema, name="tlumacz_en")
    return normalize(data.get("en", ""))
