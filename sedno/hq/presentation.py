"""Human-readable headquarters views and input aliases for Air."""

import re
import time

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


ICONS = {Role.PSP: "🚒", Role.PRM: "🚑", Role.POL: "🚓"}


def _minutes(value: float | None) -> str:
    if value is None:
        return "–"
    return "teraz" if value < 1 else f"{value:.0f} min"


def _where(case: dict) -> str:
    return case.get("place") or " ".join(str(case.get("text", "")).split()[:4]) + "…"


def queue_text(cases: list[dict]) -> str:
    """Undecided first, then red, yellow, green; inside a colour: who waits longest goes first."""
    lines = ["**Kolejka zgłoszeń** (najpierw czekające na decyzję, potem 🔴 🟡 🟢, w kolorze: najdłużej czekające)"]
    now = time.time()
    for case in cases:
        priority = COLORS.get(case["priority"], "⚪ Do decyzji")
        waiting = _minutes((now - case["received_at"]) / 60) if case.get("received_at") else "–"
        lines.append(f"- #{case['id']} · {priority} · {_where(case)} · czeka {waiting} · "
                     f"{services_text(case['services'])}")
    if cases:
        case_id = cases[0]["id"]
        lines.append(f"\nMożesz napisać „otwórz {case_id}” albo „{case_id} czerwony straż i pogotowie”.")
    return "\n".join(lines) if cases else "Kolejka jest pusta."


def _ago(value: float | None) -> str:
    if value is None:
        return "–"
    return "przed chwilą" if value < 1 else f"{value:.0f} min temu"


def board_text(board: dict, service: Role | None = None) -> str:
    """Situation board for the jury: who goes where, since when, and what came back."""
    by = board["by_priority"]
    svc = board["by_service"]
    lines = [
        "**Tablica sytuacji**",
        f"⚪ do decyzji: {board['waiting_for_decision']} · 🔴 {by.get(str(Priority.RED), 0)} · "
        f"🟡 {by.get(str(Priority.YELLOW), 0)} · 🟢 {by.get(str(Priority.GREEN), 0)}",
        f"🚒 Straż: {svc.get('PSP', 0)} · 🚑 Pogotowie: {svc.get('PRM', 0)} · 🚓 Policja: {svc.get('POL', 0)}",
        "",
    ]
    cases = board["cases"]
    if service:
        cases = [c for c in cases if any(x["service"] == service for x in c["services"])]
        lines.append(f"Tylko: {ICONS[service]} {NAMES[service]}")
    for c in cases:
        color = COLORS.get(c["priority"], "⚪ Do decyzji")
        if not c["priority"] and c.get("proposed"):
            color += f" (agent proponuje {COLORS[c['proposed']]})"
        head = f"- **#{c['id']}** · {color} · {_where(c)} · czeka {_minutes(c['waiting_min'])}"
        if c.get("decision_after_min") is not None:
            d = c["decision_after_min"]
            head += " · decyzja w " + ("< 1 min" if d < 1 else f"{d:.0f} min")
        lines.append(head)
        for s_ in c["services"]:
            reply = STATUSES.get(s_["reply"], "") if s_["reply"] else "bez odpowiedzi"
            lines.append(f"  - {ICONS[s_['service']]} {NAMES[s_['service']]} · przydzielona "
                         f"{_ago(s_['assigned_min_ago'])} · {reply}")
    return "\n".join(lines) if cases else "Brak aktywnych zgłoszeń."


def board_context(board: dict) -> str:
    """Compact plain-text board: the only source the model may use to answer questions."""
    out = [f"Do decyzji: {board['waiting_for_decision']}. Priorytety: {board['by_priority']}. "
           f"Służby (liczba spraw): {board['by_service']}."]
    for c in board["cases"]:
        services = "; ".join(f"{NAMES[s_['service']]} od {s_['assigned_min_ago']} min, "
                             f"odpowiedź: {STATUSES.get(s_['reply'], 'brak') if s_['reply'] else 'brak'}"
                             for s_ in c["services"]) or "brak przydziału"
        out.append(f"#{c['id']}: priorytet {c['priority'] or 'do decyzji'}, miejsce {c.get('place') or 'nieznane'}, "
                   f"czeka {c['waiting_min']} min, treść: {c['text'][:120]}, służby: {services}")
    return "\n".join(out)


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
        elif kind == "closed":
            summary = "interwencja zakończona"
        elif kind == "reply":
            summary = f"{NAMES[data['service']]} · odpowiedź {STATUSES[data['status']]}"
        else:
            continue
        lines.append(f"- #{event['case_id']} · {summary}")
    return "\n".join(lines)
