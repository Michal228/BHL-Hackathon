"""Offline LLM shortening with an independent semantic check and safe fallback."""

from __future__ import annotations

import asyncio
import json
import os
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

ROOT = Path(__file__).resolve().parents[2]
PROMPTS = ROOT / "sedno" / "prompts"
VARIANT_NAMES = ("zwiezly", "krotki", "minimalny")
VERDICTS = {"zachowany", "zmieniony", "brak"}


class LLMError(RuntimeError):
    pass


class StructuredLLM(Protocol):
    async def ask(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]: ...


class OllamaLLM:
    def __init__(self, url: str | None = None, model: str | None = None, timeout: int = 120):
        self.url = (url or os.getenv("OLLAMA_URL") or "http://127.0.0.1:11434").rstrip("/")
        self.model = model or os.getenv("OLLAMA_MODEL") or "qwen3.5:4b-q4_K_M"
        self.timeout = timeout

    async def ask(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        return await asyncio.to_thread(self._ask_sync, system, user, schema)

    def _ask_sync(self, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "format": schema,
            "stream": False,
            "think": False,
            "options": {"temperature": 0, "seed": 0},
            "keep_alive": "60m",
        }
        request = urllib.request.Request(
            self.url + "/api/chat",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                result = json.load(response)
            content = result["message"]["content"]
            parsed = json.loads(content)
            if not isinstance(parsed, dict):
                raise ValueError("LLM returned non-object JSON")
            return parsed
        except (OSError, ValueError, KeyError) as exc:
            raise LLMError(str(exc)) from exc


FACTS_SCHEMA = {
    "type": "object", "properties": {"fakty": {"type": "array", "items": {"type": "string"}}},
    "required": ["fakty"], "additionalProperties": False,
}
VARIANTS_SCHEMA = {
    "type": "object", "properties": {name: {"type": "string"} for name in VARIANT_NAMES},
    "required": list(VARIANT_NAMES), "additionalProperties": False,
}
GRADE_SCHEMA = {
    "type": "object", "properties": {
        "warianty": {"type": "array", "items": {"type": "object", "properties": {
            "nazwa": {"type": "string", "enum": list(VARIANT_NAMES)},
            "oceny": {"type": "array", "items": {"type": "object", "properties": {
                "fakt": {"type": "string"}, "ocena": {"type": "string", "enum": sorted(VERDICTS)},
                "fragment": {"type": "string"},
            }, "required": ["fakt", "ocena", "fragment"], "additionalProperties": False}},
            "dodane": {"type": "array", "items": {"type": "string"}},
        }, "required": ["nazwa", "oceny", "dodane"], "additionalProperties": False}},
    }, "required": ["warianty"], "additionalProperties": False,
}


@dataclass
class WynikSkrotu:
    oryginal: str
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
