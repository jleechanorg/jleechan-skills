"""Per-host durable acceptance, attempt intents and ordered evidence outbox."""
import json
import sqlite3

from supervisor.ledger import Conflict


def _json(value):
    return json.dumps(value, sort_keys=True)


class Journal:
    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level="IMMEDIATE")
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS accepted (
            work TEXT NOT NULL, generation INTEGER NOT NULL, payload TEXT NOT NULL,
            PRIMARY KEY(work,generation)
        );
        CREATE TABLE IF NOT EXISTS attempts (
            work TEXT NOT NULL, generation INTEGER NOT NULL, step TEXT NOT NULL,
            argv TEXT NOT NULL, checkout TEXT NOT NULL, draft TEXT NOT NULL, receipt TEXT,
            limit_cost INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(work,generation,step),
            FOREIGN KEY(work,generation) REFERENCES accepted(work,generation)
        );
        CREATE TABLE IF NOT EXISTS events (
            work TEXT NOT NULL, generation INTEGER NOT NULL, seq INTEGER NOT NULL,
            kind TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(work,generation,seq)
        );
        """)
        with self.db:
            self.db.execute("UPDATE accepted SET payload=payload WHERE 0")
            columns = self.db.execute("PRAGMA table_info(attempts)").fetchall()
            if not any(col["name"] == "limit_cost" for col in columns):
                self.db.execute("ALTER TABLE attempts ADD COLUMN limit_cost INTEGER NOT NULL DEFAULT 0")

    def close(self):
        self.db.close()

    def _emit(self, work, generation, kind, data):
        self.db.execute("""INSERT INTO events
            SELECT ?, ?, COALESCE(MAX(seq),0)+1, ?, ? FROM events
            WHERE work=? AND generation=?""", (work, generation, kind, _json(data), work, generation))

    def accept(self, assignment):
        """Persist an already verified assignment before acknowledging."""
        key = (assignment["id"], assignment["generation"])
        payload = _json(assignment)
        with self.db:
            inserted = self.db.execute("INSERT OR IGNORE INTO accepted VALUES (?,?,?)",
                                       (*key, payload)).rowcount
            if inserted:
                self._emit(*key, "accepted", {"host": assignment["host"]})
            elif self.db.execute("SELECT payload FROM accepted WHERE work=? AND generation=?",
                                 key).fetchone()[0] != payload:
                raise Conflict("assignment changed within a generation")
        return bool(inserted)

    def prepare(self, work, generation, step, command, checkout, draft, *, cost=0,
                limit=0, basis=None):
        key = (work, generation, step)
        contents = (_json(command), checkout, draft, cost)
        if type(cost) is not int or type(limit) is not int or not 0 <= cost <= limit <= 2**53:
            return None
        with self.db:
            # Begin with a write to acquire the SQLite writer lock before reading the budget.
            self.db.execute("UPDATE accepted SET payload=payload WHERE work=? AND generation=?",
                            (work, generation))
            row = self.db.execute(
                "SELECT argv, checkout, draft, limit_cost FROM attempts "
                "WHERE work=? AND generation=? AND step=?", key).fetchone()
            if row is not None:
                if tuple(row) != contents:
                    raise Conflict("attempt identity or unsent draft changed")
                return False
            spent = self.db.execute(
                "SELECT COALESCE(SUM(limit_cost),0) FROM attempts WHERE work=? AND generation=?",
                (work, generation)).fetchone()[0]
            if cost > limit - spent:
                return None
            self.db.execute(
                """INSERT INTO attempts(work,generation,step,argv,checkout,draft,limit_cost)
                VALUES (?,?,?,?,?,?,?)""", (*key, *contents))
            self._emit(work, generation, "prepared", {"step": step, "basis": basis, "cost": cost})
        return True

    def attempt(self, work, generation, step):
        row = self.db.execute("SELECT * FROM attempts WHERE work=? AND generation=? AND step=?",
                              (work, generation, step)).fetchone()
        if row is None:
            return None
        return dict(row) | {"state": "verified" if row["receipt"] else "prepared",
                            "argv": json.loads(row["argv"]),
                            "receipt": json.loads(row["receipt"]) if row["receipt"] else None}

    def evidence(self, work, generation, step, receipt):
        """Persist a receipt already independently checked by the worker inspector."""
        key = (work, generation, step)
        data = _json(receipt)
        with self.db:
            changed = self.db.execute("""UPDATE attempts SET receipt=?
                WHERE work=? AND generation=? AND step=? AND receipt IS NULL""",
                (data, *key)).rowcount
            if changed:
                self._emit(work, generation, "verified", {"step": step, "receipt": receipt})
            else:
                old = self.attempt(*key)
                if old is None or _json(old["receipt"]) != data:
                    raise Conflict("missing attempt or conflicting receipt")
        return bool(changed)

    def outbox(self, work, generation, after=0):
        rows = self.db.execute("""SELECT * FROM events
            WHERE work=? AND generation=? AND seq>? ORDER BY seq""", (work, generation, after))
        return [dict(row) | {"data": json.loads(row["data"])} for row in rows]
