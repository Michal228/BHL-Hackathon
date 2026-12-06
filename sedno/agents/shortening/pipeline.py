"""Run the shortening workflow, including retries, events and fallback."""

import asyncio
import inspect
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from sedno.agents.jezyk import JEZYK_ROBOCZY, aktywny as language
from sedno.common import llm

from .facts import brakujace_wymagane, zbedne_tresci
from .llm_tasks import translate_to_english
from .text import normalize, slowa
from .variants import braki_do_poprawy, problemy, wybierz

Event = dict[str, Any]
OnEvent = Callable[[Event], Awaitable[None] | None] | None
Shorten = Callable[..., Awaitable[tuple[dict[str, str], float]]]
Extract = Callable[[str], Awaitable[tuple[list[str], float, list[str], list[str], set[str]]]]
Compare = Callable[[list[str], str, str], Awaitable[tuple[list[dict], list[str], float]]]


@dataclass
class WynikSkrotu:
    oryginal: str
    skrot: str
    wariant: str
    fakty: list[str]
    oceny: dict[str, list[dict]]
    odrzucone: dict[str, list[str]]
    runda: int
    czasy: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class _Candidate:
    variant: str
    text: str
    round_number: int


async def _emit(on_event: OnEvent, **event: Any) -> None:
    if on_event is None:
        return
    try:
        result = on_event(event)
        if inspect.isawaitable(result):
            await result
    except Exception:  # UI callback failures must not break shortening.
        pass


class _ShorteningRun:
    def __init__(self, text: str, on_event: OnEvent, shorten: Shorten, extract: Extract, compare: Compare):
        self.round_limit = int(llm.config().get("rundy_max", 2))
        self.started_at = time.perf_counter()
        self.text = text
        self.on_event = on_event
        self.shorten, self.extract, self.compare = shorten, extract, compare
        self.facts: list[str] = []
        self.noise: list[str] = []
        self.secondary: set[str] = set()
        self.ratings: dict[str, list[dict]] = {}
        self.rejected: dict[str, list[str]] = {}
        self.timings: dict[str, float] = {}
        self.previous_issues: dict[str, list[str]] = {}
        self.reserve: _Candidate | None = None
        self.round_number = 0

    async def run(self) -> WynikSkrotu:
        try:
            variants = await self._first_variants()
            if not self.facts or not variants:
                reason = "Weryfikator nie wypisał faktów" if not self.facts else "Skracacz nic nie zwrócił"
                self.rejected["_blad"] = [reason]
                return await self._use_original(1, reason)

            for self.round_number in range(1, self.round_limit + 1):
                if self.round_number > 1:
                    variants = await self._retry_variants()
                    if not variants:
                        break
                chosen = await self._evaluate(variants)
                if chosen is not None:
                    return chosen

            return await self._finish()
        except llm.LLMError as error:
            reason = str(error)
            self.rejected["_blad"] = [reason]
            await _emit(self.on_event, krok="wybor", faza="blad", wariant="oryginal", blad=reason)
            return self._result(_Candidate("oryginal", self.text, self.round_number))

    async def _first_variants(self) -> dict[str, str]:
        await _emit(self.on_event, krok="skracacz", faza="start", runda=1)
        await _emit(self.on_event, krok="fakty", faza="start", runda=1)
        (variants, shorten_time), (facts, fact_time, noise, secondary) = await asyncio.gather(
            self._generate_variants(1), self._extract_facts()
        )
        self.timings.update(skracacz=shorten_time, fakty=fact_time)
        self.facts, self.noise, self.secondary = facts, noise, secondary
        return variants

    async def _extract_facts(self) -> tuple[list[str], float, list[str], set[str]]:
        facts, elapsed, noise, questions, secondary = await self.extract(self.text)
        await _emit(
            self.on_event, krok="fakty", faza="koniec", runda=1, s=elapsed, fakty=facts, prywatne=noise,
            dopytaj=questions, pomocnicze=sorted(secondary), brakuje=brakujace_wymagane(facts),
        )
        return facts, elapsed, noise, secondary

    async def _generate_variants(
        self, round_number: int, issues: list[str] | None = None, keep: list[str] | None = None,
        source: str | None = None,
    ) -> tuple[dict[str, str], float]:
        if issues is None:
            variants, elapsed = await self.shorten(self.text)
        else:
            variants, elapsed = await self.shorten(source or self.text, issues, keep)
        await _emit(
            self.on_event, krok="skracacz", faza="koniec", runda=round_number, s=elapsed, warianty=variants,
        )
        return variants, elapsed

    async def _retry_variants(self) -> dict[str, str]:
        issues = braki_do_poprawy(self.previous_issues)
        # If the previous variant passed except for noise, specify exactly what to keep.
        keep = self.facts if self.reserve and self.reserve.round_number == self.round_number - 1 else None
        await _emit(self.on_event, krok="skracacz", faza="start", runda=self.round_number, braki=issues)
        # Round 1 already saw the raw call. Generate repairs from the independent
        # fact list so panic repetitions and stretched words cannot leak back in.
        variants, elapsed = await self._generate_variants(
            self.round_number, issues, keep, source="\n".join(self.facts),
        )
        self.timings[f"skracacz_r{self.round_number}"] = elapsed
        return variants

    async def _verify(self, variants: dict[str, str]) -> dict[str, list[str]]:
        await _emit(self.on_event, krok="porownanie", faza="start", runda=self.round_number)
        started = time.perf_counter()
        unique = list(dict.fromkeys(variants.values()))
        reviewed = await asyncio.gather(*(self.compare(self.facts, text, self.text) for text in unique))
        by_text = dict(zip(unique, reviewed))
        limit = int(llm.config().get("dopuszczalne_pominiecia", 0))
        ratings = {name: by_text[text][0] for name, text in variants.items()}
        issues = {name: problemy(by_text[text][0], by_text[text][1], self.secondary, limit)
                  for name, text in variants.items()}
        elapsed = time.perf_counter() - started
        await _emit(
            self.on_event, krok="porownanie", faza="koniec", runda=self.round_number, s=elapsed,
            werdykty={name: {"przechodzi": not problems, "problemy": problems}
                      for name, problems in issues.items()},
        )
        self._record_round(ratings, issues, elapsed)
        return issues

    def _record_round(self, ratings: dict[str, list[dict]], issues: dict[str, list[str]], elapsed: float) -> None:
        suffix = "" if self.round_number == 1 else f"_r{self.round_number}"
        self.timings["porownanie" + suffix] = elapsed
        self.ratings.update({name + suffix: values for name, values in ratings.items()})
        self.rejected.update({name + suffix: problems for name, problems in issues.items() if problems})

    async def _evaluate(self, variants: dict[str, str]) -> WynikSkrotu | None:
        issues = await self._verify(variants)
        noise = {name: zbedne_tresci(text, self.noise) for name, text in variants.items()}
        best = wybierz(variants, issues, self.text, noise)
        if best is None:
            self.previous_issues = issues
            return None

        candidate = _Candidate(best, variants[best], self.round_number)
        if not noise[best] or self.round_number == self.round_limit:
            await self._announce_candidate(candidate, zbedne=noise[best])
            return self._result(candidate)

        self._remember_reserve(candidate)
        self.previous_issues = {name: [f"zbędne: {item}" for item in details] for name, details in noise.items()}
        return None

    def _remember_reserve(self, candidate: _Candidate) -> None:
        if self.reserve is None or slowa(candidate.text) < slowa(self.reserve.text):
            self.reserve = candidate

    async def _announce_candidate(self, candidate: _Candidate, **details: Any) -> None:
        await _emit(
            self.on_event, krok="wybor", faza="koniec", runda=self.round_number,
            wariant=candidate.variant, skrot=candidate.text, **details,
        )

    async def _finish(self) -> WynikSkrotu:
        if self.reserve is not None:
            await self._announce_candidate(self.reserve)
            return self._result(self.reserve)
        return await self._use_original(
            self.round_number, f"żaden wariant nie przeszedł po {self.round_number} rundach",
        )

    async def _use_original(self, round_number: int, reason: str) -> WynikSkrotu:
        await _emit(self.on_event, krok="wybor", faza="koniec", runda=round_number, wariant="oryginal", powod=reason)
        return self._result(_Candidate("oryginal", self.text, round_number))

    def _result(self, candidate: _Candidate) -> WynikSkrotu:
        self.timings["razem"] = time.perf_counter() - self.started_at
        return WynikSkrotu(
            oryginal=self.text, skrot=candidate.text, wariant=candidate.variant, fakty=self.facts,
            oceny=self.ratings, odrzucone=self.rejected, runda=candidate.round_number, czasy=self.timings,
        )


async def _translate(text: str, on_event: OnEvent) -> tuple[str, float]:
    await _emit(on_event, krok="tlumacz", faza="start", runda=1)
    started = time.perf_counter()
    try:
        translated = await translate_to_english(text)
    except llm.LLMError:
        translated = ""
    elapsed = time.perf_counter() - started
    if translated:
        await _emit(on_event, krok="tlumacz", faza="koniec", runda=1, s=elapsed, tekst_en=translated)
    else:
        await _emit(on_event, krok="tlumacz", faza="blad", runda=1, blad="tłumaczenie nieudane, pracuję po polsku")
    return translated, elapsed


async def run_shortening(
    text: str, on_event: OnEvent, *, shorten: Shorten, extract: Extract, compare: Compare,
) -> WynikSkrotu:
    text = normalize(text)
    if not text:
        raise ValueError("pusty tekst")
    if llm.config().get("tlumacz_na_en") and language().kod == "pl":
        translated, elapsed = await _translate(text, on_event)
        if translated:
            token = JEZYK_ROBOCZY.set("en")
            try:
                result = await _ShorteningRun(translated, on_event, shorten, extract, compare).run()
            finally:
                JEZYK_ROBOCZY.reset(token)
            result.czasy["tlumacz"] = elapsed
            result.czasy["razem"] += elapsed
            return result
    return await _ShorteningRun(text, on_event, shorten, extract, compare).run()
