"""Transactional fixture ledger, not an authentication or execution boundary.

The caller must supply an authenticated principal and all canonical resource
keys for the target (including overlapping aliases). No live adapter exists here.
"""
import json
import sqlite3
import uuid
from contextlib import contextmanager


class Conflict(ValueError):
    """A command, resource, event, or revision conflicts with durable state."""


_SCHEMA = """
CREATE TABLE IF NOT EXISTS work (
    id TEXT PRIMARY KEY, principal TEXT NOT NULL, host TEXT NOT NULL,
    goal TEXT NOT NULL, generation INTEGER NOT NULL DEFAULT 1,
    revision INTEGER NOT NULL DEFAULT 1, acked_seq INTEGER NOT NULL DEFAULT 0,
    desired TEXT NOT NULL DEFAULT 'running'
);
CREATE TABLE IF NOT EXISTS commands (
    principal TEXT NOT NULL, id TEXT NOT NULL, payload TEXT NOT NULL,
    assignment TEXT NOT NULL, PRIMARY KEY (principal, id)
);
CREATE TABLE IF NOT EXISTS inbox (
    principal TEXT NOT NULL, channel TEXT NOT NULL, message_id TEXT NOT NULL,
    command_id TEXT NOT NULL, PRIMARY KEY (principal, channel, message_id),
    FOREIGN KEY (principal, command_id) REFERENCES commands(principal, id)
);
CREATE TABLE IF NOT EXISTS claims (
    resource TEXT PRIMARY KEY, work_id TEXT NOT NULL REFERENCES work(id)
);
CREATE TABLE IF NOT EXISTS outbox (
    cursor INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,
    work_id TEXT NOT NULL REFERENCES work(id), data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS evidence (
    event_id TEXT PRIMARY KEY, work_id TEXT NOT NULL REFERENCES work(id),
    generation INTEGER NOT NULL, seq INTEGER NOT NULL, reference TEXT NOT NULL,
    UNIQUE (work_id, generation, seq)
);
"""


class Ledger:
    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(_SCHEMA)

    def close(self):
        self.db.close()

    @contextmanager
    def _transaction(self, *, write=True):
        self.db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def _emit(self, kind, work_id, payload):
        self.db.execute("INSERT INTO outbox(kind, work_id, data) VALUES (?, ?, ?)",
                        (kind, work_id, json.dumps(payload)))

    def _work(self, work_id):
        row = self.db.execute("SELECT * FROM work WHERE id = ?", (work_id,)).fetchone()
        if row is None:
            raise Conflict("unknown work")
        return dict(row)

    def submit(self, principal, channel, message_id, command_id, goal, host, resources):
        if isinstance(resources, str):
            raise ValueError("resource keys must be a collection")
        resources = sorted(set(resources))
        if not resources or not all(isinstance(x, str) and x.strip() for x in
                                    (principal, channel, message_id, command_id, goal, host, *resources)):
            raise ValueError("nonempty identifiers, goal, and canonical resources required")
        payload = json.dumps([goal, host, resources])
        with self._transaction():
            return self._submit(principal, channel, message_id, command_id, goal,
                                host, resources, payload)

    def _submit(self, principal, channel, message_id, command_id, goal,
                host, resources, payload, attach=None):
        existing = self.db.execute(
            "SELECT command_id FROM inbox WHERE principal=? AND channel=? AND message_id=?",
            (principal, channel, message_id)).fetchone()
        if existing and existing["command_id"] != command_id:
            raise Conflict("message ID reused for a different command")
        command = self.db.execute(
            "SELECT payload, assignment FROM commands WHERE principal=? AND id=?",
            (principal, command_id)).fetchone()
        if command:
            if command["payload"] != payload:
                raise Conflict("command ID reused with different intent")
            assignment = json.loads(command["assignment"])
        else:
            work_id = uuid.uuid4().hex
            self.db.execute("INSERT INTO work(id, principal, host, goal) VALUES (?, ?, ?, ?)",
                            (work_id, principal, host, goal))
            try:
                self.db.executemany("INSERT INTO claims VALUES (?, ?)",
                                    ((key, work_id) for key in resources))
            except sqlite3.IntegrityError as exc:
                raise Conflict("resource already claimed") from exc
            assignment = self._work(work_id) | {"resources": resources}
            if attach is not None:
                assignment = attach(assignment)
            self.db.execute("INSERT INTO commands VALUES (?, ?, ?, ?)",
                            (principal, command_id, payload, json.dumps(assignment)))
            self._emit("assigned", work_id, assignment)
        if not existing:
            self.db.execute("INSERT INTO inbox VALUES (?, ?, ?, ?)",
                            (principal, channel, message_id, command_id))
        return assignment


    def snapshot(self):
        with self._transaction(write=False):
            rows = self.db.execute("SELECT * FROM work ORDER BY id")
            work = [dict(row) for row in rows]
            cursor = self.db.execute("SELECT COALESCE(MAX(cursor), 0) FROM outbox").fetchone()[0]
            return {"work": work, "cursor": cursor}

    def updates(self, after):
        rows = self.db.execute("SELECT * FROM outbox WHERE cursor > ? ORDER BY cursor", (after,))
        return [dict(row) | {"data": json.loads(row["data"])} for row in rows]

    def record(self, work, generation, seq, event_id, evidence):
        with self._transaction():
            return self._record(work, generation, seq, event_id, evidence)

    def _record(self, work, generation, seq, event_id, evidence):
        if type(seq) is not int or seq < 1 or not event_id or not evidence:
            raise ValueError("positive sequence, event ID and evidence reference required")
        state = self._work(work)
        if type(generation) is not int or not 1 <= generation <= state["generation"]:
            raise Conflict("event generation does not match current owner")
        old = self.db.execute("SELECT * FROM evidence WHERE event_id=?", (event_id,)).fetchone()
        event = (event_id, work, generation, seq, evidence)
        if old is not None:
            if tuple(old) != event:
                raise Conflict("event ID reused with different content")
            return state["acked_seq"]
        try:
            self.db.execute("INSERT INTO evidence VALUES (?, ?, ?, ?, ?)", event)
        except sqlite3.IntegrityError as exc:
            raise Conflict("sequence already assigned") from exc
        if generation < state["generation"]:
            return state["acked_seq"]  # Retain late evidence for audit, not projection.
        acked = state["acked_seq"]
        for row in self.db.execute(
            """SELECT * FROM evidence WHERE work_id=? AND generation=? AND seq>?
               ORDER BY seq""", (work, generation, acked)
        ):
            if row["seq"] != acked + 1:
                break
            acked += 1
            self._emit("evidence", work, {"generation": generation, "seq": acked,
                                          "event_id": row["event_id"],
                                          "evidence": row["reference"]})
        self.db.execute("UPDATE work SET acked_seq=? WHERE id=?", (acked, work))
        return acked


    def stop(self, work, expected_revision):
        with self._transaction():
            changed = self.db.execute(
                """UPDATE work SET desired='stop_requested', revision=revision+1
                   WHERE id=? AND revision=? AND desired IN ('running', 'awaiting_grant')""",
                (work, expected_revision)).rowcount
            if changed != 1:
                raise Conflict("work revision or desired state changed")
            state = self._work(work)
            self._emit("stop_requested", work, state)
            return state
