"""Structured, advisory suggestions for the headquarters operator."""

import json
from pathlib import Path

from sedno.common.llm import LLMError, ask_json
from sedno.hq.models import Priority, Role

PROMPT = Path(__file__).resolve().parents[1] / "prompts" / "operator.md"
SERVICES = (Role.PSP, Role.PRM, Role.POL)
SCHEMA = {
    "type": "object",
    "properties": {
        "priority": {"type": "string", "enum": list(Priority)},
        "services": {"type": "array", "minItems": 1, "uniqueItems": True,
                     "items": {"type": "string", "enum": list(SERVICES)}},
        "reason": {"type": "string", "minLength": 1, "maxLength": 280},
        "miejsce": {"type": "string", "maxLength": 120},
    },
    "required": ["priority", "services", "reason", "miejsce"],
    "additionalProperties": False,
}


_FOLD = str.maketrans("ąćęłńóśźż", "acelnoszz")
WSKAZOWKI = {  # word stems (no diacritics) that always call for a service; only ever ADD to the model's pick
    Role.POL: ("bij", "bojk", "noz", "bron", "strzel", "kradz", "napad", "przemoc", "grabi", "rabun", "pobil",
               "przestep", "zagin", "fight", "knife", "gun", "loot", "violence", "crimin"),
    Role.PRM: ("rann", "krwaw", "zlam", "nieprzytom", "zemdl", "zaslab", "uraz", "rana", "oparz", "zatru", "pord",
               "respirator", "nie oddycha", "ciezarn", "injur", "bleed", "unconscious", "fainted", "broken"),
    Role.PSP: ("pozar", "plonie", "pali sie", "dym", "uwiezi", "zasyp", "gruz", "zawal", "woda", "wodzie", "zalan",
               "gaz", "linie energ", "kable", "fire", "smoke", "trapped", "rubble", "flood"),
}


def sluzby_z_tresci(text: str) -> set:
    t = text.casefold().translate(_FOLD)
    return {role for role, stems in WSKAZOWKI.items() if any(s in t for s in stems)}


class OperatorAgent:
    def __init__(self, ask=ask_json):
        self.ask = ask

    async def propose(self, text: str) -> tuple[dict, float]:
        data, elapsed = await self.ask(
            PROMPT.read_text(encoding="utf-8"), json.dumps({"zgloszenie": text}, ensure_ascii=False),
            SCHEMA, name="operator",
        )
        try:
            priority = Priority(data["priority"])
            services = sorted({Role(item) for item in data["services"]})
            reason = data["reason"].strip()
            place = str(data.get("miejsce") or "").strip()
            if not services or set(services) - set(SERVICES) or not 1 <= len(reason) <= 280:
                raise ValueError
        except (KeyError, ValueError, TypeError, AttributeError):
            raise LLMError("Model zwrócił niepoprawną propozycję.") from None
        services = sorted(set(services) | sluzby_z_tresci(text))
        result = {"priority": priority, "services": services, "reason": reason}
        if place and place.casefold() not in ("nieznane", "brak", "unknown", "-"):
            result["place"] = place
        return result, elapsed

    async def intent(self, text: str, context: str) -> dict:
        """What the operator wants, for sentences the fast rules did not catch."""
        data, _ = await self.ask(INTENT_PROMPT, f"Sytuacja:\n{context}\n\nOperator: {text}", INTENT_SCHEMA,
                                 name="operator_intencja")
        return data

    async def answer(self, question: str, context: str) -> str:
        """Answer a question about the situation, using ONLY the board from the database."""
        data, _ = await self.ask(ANSWER_PROMPT, f"Tablica sytuacji:\n{context}\n\nPytanie: {question}",
                                 {"type": "object", "properties": {"odpowiedz": {"type": "string", "maxLength": 600}},
                                  "required": ["odpowiedz"]}, name="operator_odpowiedz")
        return str(data.get("odpowiedz", "")).strip()


INTENT_SCHEMA = {
    "type": "object",
    "properties": {
        "akcja": {"type": "string", "enum": ["kolejka", "tablica", "otworz", "decyzja", "zatwierdz", "nowe",
                                             "statystyki", "pytanie", "nieznane"]},
        "zgloszenie": {"type": "integer"},
        "priorytet": {"type": "string", "enum": ["", *list(Priority)]},
        "dodaj": {"type": "array", "items": {"type": "string", "enum": list(SERVICES)}},
        "usun": {"type": "array", "items": {"type": "string", "enum": list(SERVICES)}},
    },
    "required": ["akcja", "zgloszenie", "priorytet", "dodaj", "usun"],
}
INTENT_PROMPT = """Jesteś asystentem operatora centrali ratunkowej. Rozpoznaj, czego chce operator.
Akcje: "kolejka" (lista zgłoszeń), "tablica" (kto gdzie jedzie, stan służb), "otworz" (otwórz zgłoszenie o
numerze), "decyzja" (operator ustala priorytet lub służby), "zatwierdz" (potwierdza przydział), "nowe" (co
nowego), "statystyki", "pytanie" (pyta o sytuację, np. ile czeka, gdzie jedzie straż), "nieznane".
PSP = straż, PRM = pogotowie / karetka, POL = policja. Kolory: czerwony, żółty, zielony.
"zgloszenie": numer zgłoszenia albo 0, gdy nie podano. Nie zgaduj numerów. Zwróć tylko JSON."""
ANSWER_PROMPT = """Jesteś asystentem operatora centrali ratunkowej. Odpowiedz krótko po polsku (1-3 zdania)
na pytanie operatora, korzystając WYŁĄCZNIE z tablicy sytuacji.
- Zacznij od numeru zgłoszenia (#3), którego dotyczy pytanie.
- Treść zgłoszenia PRZYTOCZ DOSŁOWNIE w cudzysłowie. Nie wyciągaj z niej wniosków i nie oceniaj stanu
  (nie pisz, czy coś działa, czy ktoś przeżyje, ile czasu zostało, jeśli tego nie ma wprost).
- Podaj, które służby są przydzielone i jaki jest stan ich odpowiedzi.
- Gdy tablica nie zawiera odpowiedzi, powiedz to wprost. Zwróć tylko JSON."""
