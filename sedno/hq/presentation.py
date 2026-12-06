"""Human-readable headquarters views and input aliases for Air."""

import re

from .models import HQError, Priority, Role

NAMES = {Role.OPER: "Operator", Role.PSP: "Straż", Role.PRM: "Pogotowie", Role.POL: "Policja"}
COLORS = {Priority.RED: "🔴 Czerwony", Priority.YELLOW: "🟡 Żółty", Priority.GREEN: "🟢 Zielony"}
STATUSES = {
    "submitting": "przekazywana do łącza", "queued": "w kolejce łącza", "sending": "nadawana",
    "delivered": "dostarczona", "failed": "wysyłka nieudana", "unknown": "dostawa niepotwierdzona",
}
SERVICE_ALIASES = {
    "psp": Role.PSP, "straż": Role.PSP, "strażę": Role.PSP, "straz": Role.PSP,
    "prm": Role.PRM, "pogotowie": Role.PRM,
    "pol": Role.POL, "policja": Role.POL, "policję": Role.POL, "policje": Role.POL,
}


def parse_service(word: str) -> Role:
    try:
        return SERVICE_ALIASES[word.casefold()]
    except KeyError:
        raise HQError(400, "Wybierz PSP, PRM lub POL.") from None


def parse_priority(word: str) -> Priority:
    aliases = {"czerwone": "czerwony", "zolty": "żółty", "żółte": "żółty",
               "zolte": "żółty", "zielone": "zielony"}
    try:
        return Priority(aliases.get(word.casefold(), word.casefold()))
    except ValueError:
        raise HQError(400, "Wybierz czerwony, żółty lub zielony.") from None


def quote(text: str) -> str:
    # Keep incident text inside a Markdown code block even if it contains backticks.
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}\n{text}\n{fence}"


def services_text(services) -> str:
    return ", ".join(NAMES[service] for service in services) or "brak przydziału"


def queue_text(cases: list[dict]) -> str:
    lines = ["**Kolejka zgłoszeń**"]
    for case in cases:
        priority = COLORS.get(case["priority"], "Do decyzji")
        lines.append(f"- #{case['id']} · {priority} · {services_text(case['services'])}")
    return "\n".join(lines) if cases else "Kolejka jest pusta."


def detail_text(case: dict) -> str:
    priority = COLORS.get(case["priority"], "Do decyzji")
    lines = [
        f"**Zgłoszenie #{case['id']} · {priority}**",
        f"Węzeł {case['wezel']} · nr {case['nr']} · {services_text(case['services'])}",
        quote(case["text"]),
    ]
    for reply in case["replies"]:
        lines.append(f"**{NAMES[reply['service']]} · {STATUSES[reply['status']]}**\n{quote(reply['text'])}")
    return "\n\n".join(lines)


def event_text(events: list[dict]) -> str:
    lines = []
    for event in events:
        data, kind = event["data"], event["kind"]
        if kind == "received":
            summary = "nowe zgłoszenie"
        elif kind == "decision":
            summary = f"{COLORS[data['priority']]} · {services_text(data['services'])}"
        elif kind == "transfer":
            summary = f"{NAMES[data['source']]} przekazała sprawę do {NAMES[data['service']]}"
        elif kind == "reply":
            summary = f"{NAMES[data['service']]} · odpowiedź {STATUSES[data['status']]}"
        else:
            continue
        lines.append(f"- #{event['case_id']} · {summary}")
    return "\n".join(lines)
