"""SQLite persistence for cases, service assignments, replies and their history."""

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    id INTEGER PRIMARY KEY, wezel INTEGER NOT NULL, nr INTEGER NOT NULL,
    text TEXT NOT NULL, original INTEGER NOT NULL, received_at REAL NOT NULL,
    priority TEXT, revision INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS cases_wire ON cases (wezel, nr, id);
CREATE TABLE IF NOT EXISTS assignments (
    case_id INTEGER NOT NULL REFERENCES cases(id), service TEXT NOT NULL,
    PRIMARY KEY (case_id, service)
);
CREATE TABLE IF NOT EXISTS replies (
    token TEXT PRIMARY KEY, case_id INTEGER NOT NULL REFERENCES cases(id),
    service TEXT NOT NULL, text TEXT NOT NULL, original INTEGER NOT NULL,
    stats TEXT NOT NULL, status TEXT NOT NULL, delivery_id TEXT, attempts INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL REFERENCES cases(id),
    kind TEXT NOT NULL, data TEXT NOT NULL
);
"""


# Context columns added later; existing databases are migrated in place (no data loss).
MIGRATIONS = (
    ("events", "at", "REAL"),            # when it happened: waiting and response times
    ("cases", "place", "TEXT"),          # where: extracted by the operator agent
    ("assignments", "assigned_at", "REAL"),
    ("cases", "closed_at", "REAL"),      # intervention finished: leaves the active queue, stays in history
)


class Database:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as repo:
            repo.connection.executescript(SCHEMA)
            for table, column, kind in MIGRATIONS:
                columns = {row[1] for row in repo.connection.execute(f"PRAGMA table_info({table})")}
                if column not in columns:
                    repo.connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")

    @contextmanager
    def transaction(self, *, write: bool = False):
        connection = sqlite3.connect(self.path, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield Repository(connection)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()


class Repository:
    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection

    def _one(self, sql, args=()):
        row = self.connection.execute(sql, args).fetchone()
        return dict(row) if row is not None else None

    def _many(self, sql, args=()):
        return [dict(row) for row in self.connection.execute(sql, args)]

    def case(self, case_id):
        return self._one("SELECT * FROM cases WHERE id = ?", (case_id,))

    def latest_wire_case(self, wezel, nr):
        return self._one(
            "SELECT * FROM cases WHERE wezel = ? AND nr = ? ORDER BY id DESC LIMIT 1", (wezel, nr)
        )

    def later_node_cases(self, wezel, case_id):
        return self.connection.execute(
            "SELECT count(*) FROM cases WHERE wezel = ? AND id > ?", (wezel, case_id)
        ).fetchone()[0]

    def insert_case(self, wezel, nr, text, original, received_at):
        return self.connection.execute(
            "INSERT INTO cases (wezel, nr, text, original, received_at) VALUES (?, ?, ?, ?, ?)",
            (wezel, nr, text, original, received_at),
        ).lastrowid

    def cases(self, service, *, active_only=True):
        return self._many(
            """SELECT c.* FROM cases c
               WHERE (? IS NULL OR EXISTS (SELECT 1 FROM assignments a
                    WHERE a.case_id = c.id AND a.service = ?))
               AND (? = 0 OR c.closed_at IS NULL) ORDER BY c.id""",
            (service, service, 1 if active_only else 0),
        )

    def close(self, case_id):
        self.connection.execute("UPDATE cases SET closed_at = ? WHERE id = ? AND closed_at IS NULL",
                                (time.time(), case_id))

    def closed_count(self):
        return self.connection.execute("SELECT count(*) FROM cases WHERE closed_at IS NOT NULL").fetchone()[0]

    def assignments(self, case_id):
        return [row[0] for row in self.connection.execute(
            "SELECT service FROM assignments WHERE case_id = ? ORDER BY service", (case_id,)
        )]

    def assign(self, case_id, service):
        return bool(self.connection.execute(
            "INSERT OR IGNORE INTO assignments (case_id, service, assigned_at) VALUES (?, ?, ?)",
            (case_id, service, time.time()),
        ).rowcount)

    def assignment_times(self, case_id):
        return {row[0]: row[1] for row in self.connection.execute(
            "SELECT service, assigned_at FROM assignments WHERE case_id = ?", (case_id,))}

    def set_place(self, case_id, place):
        self.connection.execute("UPDATE cases SET place = ? WHERE id = ?", (place, case_id))

    def decide(self, case_id, priority, services):
        self.connection.execute(
            "UPDATE cases SET priority = ?, revision = revision + 1 WHERE id = ?", (priority, case_id)
        )
        previous = self.assignment_times(case_id)  # keep the original time of services that stay
        self.connection.execute("DELETE FROM assignments WHERE case_id = ?", (case_id,))
        now = time.time()
        self.connection.executemany(
            "INSERT INTO assignments (case_id, service, assigned_at) VALUES (?, ?, ?)",
            [(case_id, service, previous.get(service) or now) for service in services],
        )

    def bump_revision(self, case_id):
        self.connection.execute("UPDATE cases SET revision = revision + 1 WHERE id = ?", (case_id,))

    def event(self, case_id, kind, **data):
        self.connection.execute(
            "INSERT INTO events (case_id, kind, data, at) VALUES (?, ?, ?, ?)",
            (case_id, kind, json.dumps(data, ensure_ascii=False), time.time()),
        )

    def events(self, *, since=0, case_id=None, service=None):
        rows = self._many(
            """SELECT e.* FROM events e WHERE e.id > ? AND (? IS NULL OR e.case_id = ?)
               AND (? IS NULL OR (e.kind NOT IN ('proposal', 'received') AND EXISTS
                   (SELECT 1 FROM assignments a WHERE a.case_id = e.case_id AND a.service = ?)))
               ORDER BY e.id""",
            (since, case_id, case_id, service, service),
        )
        return [{**row, "data": json.loads(row["data"])} for row in rows]

    def latest_proposal(self, case_id):
        row = self._one(
            "SELECT id, data FROM events WHERE case_id = ? AND kind = 'proposal' ORDER BY id DESC LIMIT 1",
            (case_id,),
        )
        return {"id": row["id"], **json.loads(row["data"])} if row else None

    def claim_reply(self, token, case_id, service, text, original, stats):
        self.connection.execute(
            """INSERT INTO replies (token, case_id, service, text, original, stats, status)
               VALUES (?, ?, ?, ?, ?, ?, 'submitting')""",
            (token, case_id, service, text, original, json.dumps(stats, ensure_ascii=False)),
        )

    def reply(self, token):
        return self._one("SELECT * FROM replies WHERE token = ?", (token,))

    def replies(self, *, case_id=None, service=None):
        return self._many(
            """SELECT * FROM replies WHERE (? IS NULL OR case_id = ?)
               AND (? IS NULL OR service = ?) ORDER BY rowid""",
            (case_id, case_id, service, service),
        )

    def pending_replies(self):
        return self._many("SELECT * FROM replies WHERE status IN ('submitting', 'queued', 'sending')")

    def update_reply(self, token, status, delivery_id, attempts):
        self.connection.execute(
            "UPDATE replies SET status = ?, delivery_id = ?, attempts = ? WHERE token = ?",
            (status, delivery_id, attempts, token),
        )
