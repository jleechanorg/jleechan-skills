"""Fixture handoff reservation. A new grant is required for any dispatch."""
from supervisor.grants import Denied
from supervisor.ledger import Conflict


def _table(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()


def handoff(ledger, work, revision, next_host, evidence, verify):
    with ledger._transaction():
        owner = ledger._work(work)
        if owner["revision"] != revision:
            raise Conflict("stale handoff revision")
        if (owner["desired"] != "stop_requested" or next_host not in ("linux", "mac")
                or next_host == owner["host"]):
            raise Denied("an old owner must drain before a handoff")
        proof = verify(dict(owner), evidence)
        if (not isinstance(proof, dict) or proof.get("kind") not in ("released", "verified_isolation")
                or proof.get("host") != owner["host"] or proof.get("generation") != owner["generation"]
                or any(proof.get(key) is not True for key in
                       ("quiescent", "writes_reconciled", "usage_reconciled"))):
            raise Denied("old owner release or verified isolation and reconciliation required")
        if _table(ledger.db, "reservations") and ledger.db.execute(
                "SELECT 1 FROM reservations WHERE work=? AND host=? AND actual IS NULL",
                (work, owner["host"])).fetchone():
            raise Denied("usage remains reserved")
        if _table(ledger.db, "fixture_intents") and ledger.db.execute(
                "SELECT 1 FROM fixture_intents WHERE json_extract(payload,'$.work')=? AND state='in_flight'",
                (work,)).fetchone():
            raise Denied("a fixture effect is still uncertain")
        ledger.db.execute("""UPDATE work SET host=?, generation=generation+1, revision=revision+1,
            acked_seq=0, desired='awaiting_grant' WHERE id=? AND revision=?""",
                          (next_host, work, revision))
        state = ledger._work(work)
        ledger._emit("handoff_reserved", work, state)
        return state
