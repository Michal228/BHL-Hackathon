"""Headquarters workflow and role rules, independent of HTTP and ACP."""

import json
import time
from threading import Lock

from sedno.common.models import Sluzba, Typ, Wiadomosc
from sedno.link.api import Link

from .db import Database
from .models import HQError, Priority, Role

RETRY_WINDOW = 120


def _service(value):
    role = Role(value)
    if role == Role.OPER:
        raise HQError(400, "Wybierz Straż, Pogotowie lub Policję.")
    return role


def _services(values):
    if not isinstance(values, list) or not values:
        raise HQError(400, "Wybierz co najmniej jedną służbę.")
    return sorted({_service(value) for value in values})


def _reply(row):
    return {**row, "original": bool(row["original"]), "stats": json.loads(row["stats"])}


class Headquarters:
    def __init__(self, database: Database, link: Link, *, clock=time.time):
        self.db = database
        self.link = link
        self.clock = clock
        self._poll_lock = Lock()

    def start(self):
        # A new link has no knowledge of the previous process's delivery IDs.
        with self.db.transaction(write=True) as repo:
            for row in repo.pending_replies():
                self._record_delivery(repo, row, "unknown", row["delivery_id"], row["attempts"])
        self.link.on_receive(self.receive)

    def receive(self, message: Wiadomosc):
        if message.typ != Typ.ZGL:
            return
        now = self.clock()
        with self.db.transaction(write=True) as repo:
            latest = repo.latest_wire_case(message.wezel, message.nr)
            if (latest and latest["text"] == message.tekst and latest["original"] == message.oryginal
                    and now - latest["received_at"] <= RETRY_WINDOW
                    and repo.later_node_cases(message.wezel, latest["id"]) < 255):
                return
            case_id = repo.insert_case(message.wezel, message.nr, message.tekst, message.oryginal, now)
            repo.event(case_id, "received")

    @staticmethod
    def _case(repo, role, case_id):
        case = repo.case(case_id)
        if case is None:
            raise HQError(404, "Brak takiego zgłoszenia.")
        services = repo.assignments(case_id)
        if role != Role.OPER and role not in services:
            raise HQError(403, "Zgłoszenie jest poza kolejką tej służby.")
        return {**case, "services": services}

    @staticmethod
    def _operator(role):
        if role != Role.OPER:
            raise HQError(403, "Tę czynność wykonuje operator.")

    def queue(self, role):
        with self.db.transaction() as repo:
            cases = [self._case(repo, role, row["id"])
                     for row in repo.cases(None if role == Role.OPER else role)]
        priorities = {None: -1, **{color: order for order, color in enumerate(Priority)}}
        return sorted(cases, key=lambda case: (priorities[case["priority"]], case["received_at"], case["id"]))

    def detail(self, role, case_id):
        self.refresh_deliveries()
        with self.db.transaction() as repo:
            case = self._case(repo, role, case_id)
            service = None if role == Role.OPER else role
            case["replies"] = [_reply(row) for row in repo.replies(case_id=case_id) if row["status"] != "submitting"]
            case["events"] = repo.events(case_id=case_id, service=service)
            case["proposal"] = repo.latest_proposal(case_id) if role == Role.OPER else None
            return case

    def events(self, role, since=0):
        self.refresh_deliveries()
        with self.db.transaction() as repo:
            return repo.events(since=since, service=None if role == Role.OPER else role)

    def propose(self, role, case_id, priority, services, reason, place=None):
        self._operator(role)
        if not isinstance(reason, str):
            raise HQError(400, "Propozycja wymaga uzasadnienia.")
        proposal = {"priority": Priority(priority), "services": _services(services), "reason": reason.strip()}
        if not proposal["reason"]:
            raise HQError(400, "Propozycja wymaga uzasadnienia.")
        with self.db.transaction(write=True) as repo:
            self._case(repo, role, case_id)
            if isinstance(place, str) and place.strip():
                repo.set_place(case_id, place.strip()[:120])
            repo.event(case_id, "proposal", **proposal)
            return repo.latest_proposal(case_id)

    def decide(self, role, case_id, priority, services, revision, proposal_id=None):
        self._operator(role)
        priority, services = Priority(priority), _services(services)
        with self.db.transaction(write=True) as repo:
            case = self._case(repo, role, case_id)
            if case["revision"] != revision:
                raise HQError(409, "Przydział się zmienił. Otwórz ponownie zgłoszenie.")
            proposal = repo.latest_proposal(case_id)
            if proposal_id is not None and (not proposal or proposal["id"] != proposal_id):
                raise HQError(409, "Propozycja się zmieniła. Otwórz ponownie zgłoszenie.")
            priority_agreed = None if proposal_id is None else priority == proposal["priority"]
            repo.decide(case_id, priority, services)
            repo.event(case_id, "decision", priority=priority, services=services, agreed=priority_agreed)
            return self._case(repo, role, case_id)

    def transfer(self, role, case_id, service):
        source, target = _service(role), _service(service)
        with self.db.transaction(write=True) as repo:
            self._case(repo, source, case_id)
            added = repo.assign(case_id, target)
            if added:
                repo.bump_revision(case_id)
                repo.event(case_id, "transfer", source=source, service=target)
            return {"added": added}

    def send_reply(self, role, case_id, token, text, original, stats, service=None):
        """A reply to the help point. The operator sends it on behalf of an assigned service."""
        if Role(role) == Role.OPER:
            with self.db.transaction() as repo:
                assigned = repo.assignments(case_id)
            if not assigned:
                raise HQError(400, "Zgłoszenie nie ma przydzielonej służby.")
            service = Role(service) if service in assigned else assigned[0]
        else:
            service = _service(role)
        if not isinstance(token, str) or not token or not isinstance(text, str) or not text.strip():
            raise HQError(400, "Odpowiedź i identyfikator podglądu są wymagane.")
        if not isinstance(original, bool) or not isinstance(stats, dict):
            raise HQError(400, "Niepoprawny podgląd odpowiedzi.")
        with self.db.transaction(write=True) as repo:
            case = self._case(repo, service, case_id)
            existing = repo.reply(token)
            if existing:
                if (existing["case_id"], existing["service"], existing["text"], existing["original"]) != (
                    case_id, service, text, original
                ):
                    raise HQError(409, "Identyfikator podglądu jest już zajęty.")
                return _reply(existing)
            if repo.latest_wire_case(case["wezel"], case["nr"])["id"] != case_id:
                raise HQError(409, "Numer radiowy jest już używany przez nowsze zgłoszenie.")
            repo.claim_reply(token, case_id, service, text, original, stats)

        message = Wiadomosc(Typ.ODP, case["wezel"], case["nr"], text, Sluzba[service], original)
        # The link may call back into headquarters. Do not hold a database transaction here.
        try:
            delivery_id = self.link.submit(message)
        except (ValueError, RuntimeError, OSError):
            with self.db.transaction(write=True) as repo:
                self._record_delivery(repo, repo.reply(token), "failed", None, 0)
            raise HQError(503, "Łącze nie przyjęło odpowiedzi.") from None
        with self.db.transaction(write=True) as repo:
            self._record_delivery(repo, repo.reply(token), "queued", delivery_id, 0)
        self.refresh_deliveries()
        with self.db.transaction() as repo:
            return _reply(repo.reply(token))

    @staticmethod
    def _record_delivery(repo, row, status, delivery_id, attempts):
        repo.update_reply(row["token"], status, delivery_id, attempts)
        if row["status"] != status and status != "sending":
            repo.event(row["case_id"], "reply", service=row["service"], status=status)

    def refresh_deliveries(self):
        with self._poll_lock:
            with self.db.transaction() as repo:
                pending = repo.pending_replies()
            for row in pending:
                if not row["delivery_id"]:
                    continue
                try:
                    state = self.link.delivery(row["delivery_id"])
                except KeyError:
                    state = {"status": "unknown", "attempts": row["attempts"]}
                if (state["status"], state["attempts"]) != (row["status"], row["attempts"]):
                    with self.db.transaction(write=True) as repo:
                        self._record_delivery(repo, row, state["status"], row["delivery_id"], state["attempts"])

    def close(self, role, case_id):
        """The operator ends the intervention: the case leaves the active queue, history stays."""
        self._operator(role)
        with self.db.transaction(write=True) as repo:
            case = self._case(repo, role, case_id)
            if case.get("closed_at"):
                return {"closed": False}
            repo.close(case_id)
            repo.event(case_id, "closed")
            return {"closed": True}

    def board(self, role):
        """Situation board: who goes where, since when, and what came back. One row per active case."""
        self.refresh_deliveries()
        now = self.clock()
        with self.db.transaction() as repo:
            rows = []
            for case in repo.cases(None if role == Role.OPER else role):
                services = repo.assignments(case["id"])
                times = repo.assignment_times(case["id"])
                replies = repo.replies(case_id=case["id"])
                events = repo.events(case_id=case["id"])
                decided = next((e.get("at") for e in events if e["kind"] == "decision"), None)
                proposal = repo.latest_proposal(case["id"])
                rows.append({
                    "id": case["id"], "priority": case["priority"], "place": case.get("place"),
                    "text": case["text"], "received_at": case["received_at"],
                    "waiting_min": round((now - case["received_at"]) / 60, 1),
                    "decision_after_min": round((decided - case["received_at"]) / 60, 1) if decided else None,
                    "proposed": proposal["priority"] if proposal and not case["priority"] else None,
                    "services": [{
                        "service": service,
                        "assigned_min_ago": round((now - times[service]) / 60, 1) if times.get(service) else None,
                        "reply": next((r["status"] for r in reversed(replies) if r["service"] == service), None),
                    } for service in services],
                })
        order = {None: -1, **{color: i for i, color in enumerate(Priority)}}
        rows.sort(key=lambda r: (order[r["priority"]], r["received_at"], r["id"]))
        with self.db.transaction() as repo:
            closed = repo.closed_count()
        return {
            "closed": closed,
            "cases": rows,
            "waiting_for_decision": sum(r["priority"] is None for r in rows),
            "by_priority": {str(color): sum(r["priority"] == color for r in rows) for color in Priority},
            "by_service": {str(svc): sum(any(x["service"] == svc for x in r["services"]) for r in rows)
                           for svc in (Role.PSP, Role.PRM, Role.POL)},
        }

    def statistics(self, role):
        self.refresh_deliveries()
        with self.db.transaction() as repo:
            if role == Role.OPER:
                decisions = [event["data"]["agreed"] for event in repo.events() if event["kind"] == "decision"]
                return {"decisions": len(decisions), "with_proposal": sum(item is not None for item in decisions),
                        "agreed": decisions.count(True)}
            rows = repo.replies(service=role)
            statuses = sorted({row["status"] for row in rows})
            stats = [json.loads(row["stats"]) for row in rows if row["status"] == "delivered"]
            return {
                "replies": len(rows),
                "statuses": {status: sum(row["status"] == status for row in rows) for status in statuses},
                "packet_bytes": sum(item.get("pakiet", {}).get("bajty", 0) for item in stats),
                "airtime_seconds": sum(item.get("lora", {}).get("s_sedno", 0) for item in stats),
            }
