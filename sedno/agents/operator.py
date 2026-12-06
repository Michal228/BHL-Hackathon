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
    },
    "required": ["priority", "services", "reason"],
    "additionalProperties": False,
}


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
            if not services or set(services) - set(SERVICES) or not 1 <= len(reason) <= 280:
                raise ValueError
        except (KeyError, ValueError, TypeError, AttributeError):
            raise LLMError("Model zwrócił niepoprawną propozycję.") from None
        return {"priority": priority, "services": services, "reason": reason}, elapsed
