"""Disposable fixture executor seam. No Git transport or live credentials."""
import json
import re

from supervisor.grants import Denied


class FixtureExecutor:
    def __init__(self, ledger, remote, authorize):
        self.ledger, self.remote, self.authorize = ledger, remote, authorize
        ledger.db.executescript("""
        CREATE TABLE IF NOT EXISTS fixture_intents (
            operation_id TEXT PRIMARY KEY, payload TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('in_flight','applied'))
        );
        """)

    def update(self, intent):
        resource, operation = intent.get("resource"), intent.get("operation_id")
        if (not isinstance(resource, str) or not resource.startswith("repo:fixture/")
                or not isinstance(operation, str) or not operation
                or any(not isinstance(intent.get(k), str) or not re.fullmatch("[0-9a-f]{40}", intent[k])
                       for k in ("expected", "target"))
                or intent["expected"] == intent["target"]):
            raise Denied("only typed disposable fixture updates are eligible")
        payload = json.dumps(intent, sort_keys=True)
        first = False
        with self.ledger._transaction():
            if self.authorize(dict(intent)) is not True:
                raise Denied("current authority denied")
            work = self.ledger._work(intent["work"])
            claim = self.ledger.db.execute("SELECT work_id FROM claims WHERE resource=?",
                                          (resource,)).fetchone()
            if (work["principal"] != intent["actor"] or work["host"] != intent["host"]
                    or work["generation"] != intent["generation"]
                    or claim is None or claim[0] != work["id"]):
                raise Denied("resource, actor, host or generation changed")
            existing = self.ledger.db.execute(
                "SELECT payload,state FROM fixture_intents WHERE operation_id=?", (operation,)).fetchone()
            if existing:
                if existing["payload"] != payload:
                    raise Denied("operation ID reused with different parameters")
                if existing["state"] == "applied":
                    return "applied"
            else:
                if work["revision"] != intent["revision"] or work["desired"] != "running":
                    raise Denied("stop or revision change arrived before submission")
                if (self.remote.read(resource) != intent["expected"]
                        or self.remote.is_ancestor(intent["expected"], intent["target"]) is not True):
                    raise Denied("unexpected head or non-fast-forward update")
                # This transaction is the submission order relative to stop.
                self.ledger.db.execute("INSERT INTO fixture_intents VALUES (?, ?, 'in_flight')",
                                       (operation, payload))
                first = True
        if first:
            try:
                self.remote.submit(dict(intent))
            except Exception:
                return "uncertain"
        try:
            actual = self.remote.read(resource)
        except Exception:
            return "uncertain"
        if actual != intent["target"]:
            return "uncertain"
        with self.ledger._transaction():
            self.ledger.db.execute("UPDATE fixture_intents SET state='applied' WHERE operation_id=?",
                                   (operation,))
        return "applied"
