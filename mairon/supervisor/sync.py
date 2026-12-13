"""Fixture central host polling. Host callers do not receive database access."""
import json

from supervisor.grants import Denied


class HostSync:
    def __init__(self, ledger, authenticate_host):
        self.ledger, self.authenticate_host = ledger, authenticate_host

    def _host(self, token):
        identity = self.authenticate_host(token)
        if identity not in ("linux", "mac"):
            raise Denied("verified host required")
        return identity

    def poll(self, token, after=0):
        host = self._host(token)
        if type(after) is not int or after < 0:
            raise Denied("invalid delivery cursor")
        with self.ledger._transaction(write=False):
            db = self.ledger.db
            rows = db.execute("""SELECT o.cursor,o.kind,o.data,w.generation,w.desired
                FROM outbox o JOIN work w ON o.work_id=w.id
                WHERE o.cursor>? AND w.host=? AND o.kind IN ('assigned','stop_requested')
                ORDER BY o.cursor""", (after, host))
            deliveries = []
            for row in rows:
                data = json.loads(row["data"])
                if row["generation"] != data["generation"]:
                    continue
                if row["kind"] == "assigned" and (row["desired"] != "running" or "grant" not in data):
                    continue
                deliveries.append({"kind": row["kind"], "data": data})
            cursor = db.execute("SELECT COALESCE(MAX(cursor),0) FROM outbox").fetchone()[0]
            return {"deliveries": deliveries, "cursor": max(after, cursor)}

    def record(self, token, work, generation, seq, event_id, reference):
        host = self._host(token)
        if (not isinstance(reference, str) or not reference or len(reference) > 256
                or not all(ch.isascii() and (ch.isalnum() or ch in ":-_.") for ch in reference)):
            raise Denied("only opaque evidence references are accepted")
        with self.ledger._transaction():
            state = self.ledger._work(work)
            if state["host"] != host or state["generation"] != generation:
                raise Denied("host does not own this work generation")
            return self.ledger._record(work, generation, seq, event_id, reference)
