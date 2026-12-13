"""Fixture client API boundary. Real authentication, pairing and HTTPS are separate."""
import json

from supervisor.grants import Denied, _units
from supervisor.ledger import Conflict


class Bridge:
    def __init__(self, ledger, dispatcher, authenticate):
        self.ledger, self.dispatcher, self.authenticate = ledger, dispatcher, authenticate
        ledger.db.executescript("""
        CREATE TABLE IF NOT EXISTS fixture_links (
            principal TEXT NOT NULL, command TEXT NOT NULL, work TEXT NOT NULL REFERENCES work(id),
            payload TEXT NOT NULL, PRIMARY KEY(principal, command)
        );
        """)

    def _identity(self, token):
        identity = self.authenticate(token)
        if (not isinstance(identity, tuple) or len(identity) != 2
                or not isinstance(identity[0], str) or not identity[0]
                or identity[1] not in ("app", "direct")):
            raise Denied("verified client identity required")
        return identity

    @staticmethod
    def _accepted(work):
        return {"status": "sent", "work_id": work}

    def submit(self, token, request, proposal, *, attach_to=None, create_separate=False):
        principal, channel = self._identity(token)
        if attach_to is not None and create_separate:
            raise Denied("choose attach or create, not both")
        request = dict(request, principal=principal, channel=channel)
        with self.ledger._transaction():
            db = self.ledger.db
            command = request["command_id"]
            prior = db.execute("SELECT 1 FROM commands WHERE principal=? AND id=?",
                               (principal, command)).fetchone()
            scope = json.dumps([request["goal"], sorted(request["resources"]),
                                sorted(request["operations"]), _units(request["limit"]),
                                sorted(request["hosts"]), request["deadline"], request["policy"],
                                request["goal_revision"]])
            linked = db.execute("SELECT work,payload FROM fixture_links WHERE principal=? AND command=?",
                                (principal, command)).fetchone()
            if linked:
                if scope != linked["payload"] or attach_to not in (None, linked["work"]) or create_separate:
                    raise Conflict("linked command reused with different intent")
                return self._accepted(linked["work"])
            if prior:
                if attach_to is not None:
                    raise Conflict("issued command cannot be linked again")
                return self._accepted(self.dispatcher._issue(request, proposal)["id"])

            # Identical prose suggests work to attach, but grants no permission.
            keys = sorted(set(request["resources"]))
            offers = [row["id"] for row in db.execute(
                      "SELECT id FROM work WHERE principal=? AND goal=? ORDER BY id",
                      (principal, request["goal"])) if keys == [
                          c["resource"] for c in db.execute(
                              "SELECT resource FROM claims WHERE work_id=? ORDER BY resource",
                              (row["id"],))]]
            if attach_to is not None:
                if attach_to not in offers:
                    raise Denied("work is no longer available for attachment")
                db.execute("INSERT INTO fixture_links VALUES (?,?,?,?)",
                           (principal, command, attach_to, scope))
                return self._accepted(attach_to)
            if offers and not create_separate:
                return {"status": "ambiguous", "work_id": offers[0]}
            return self._accepted(self.dispatcher._issue(request, proposal)["id"])

    def read(self, token):
        principal, _ = self._identity(token)
        with self.ledger._transaction(write=False):
            db = self.ledger.db
            work = [dict(row) for row in db.execute(
                """SELECT id, goal, host, generation, revision, desired, acked_seq
                FROM work WHERE principal=? ORDER BY id""", (principal,))]
            for item in work:
                item["evidence"] = [row["reference"] for row in db.execute(
                    """SELECT reference FROM evidence
                    WHERE work_id=? AND generation=? AND seq<=? ORDER BY seq""",
                    (item["id"], item["generation"], item.pop("acked_seq")))]
            cursor = db.execute("SELECT COALESCE(MAX(cursor),0) FROM outbox").fetchone()[0]
            return {"work": work, "cursor": cursor}
