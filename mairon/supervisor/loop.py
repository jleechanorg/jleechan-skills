"""Fixture-only continuation. This module does not launch system processes."""
import math

from supervisor.ledger import Conflict


def advance(journal, work, generation, *, previous, decision, authority, launch):
    """Choose only after proof; persist the unique attempt before fixture launch.

    A prepared attempt with missing acknowledgement must be reconciled. There
    is no replay and no external mutation path in this fixture loop.
    """
    now, expiry = authority.get("now"), authority.get("expires")
    if (authority.get("fixture") is not True or authority.get("continuous") is not True
            or authority.get("stopped") is not False
            or any(type(t) not in (int, float) or not math.isfinite(t) for t in (now, expiry))
            or now >= expiry):
        return "blocked"
    prior = journal.attempt(work, generation, previous)
    if prior is None or prior["state"] != "verified":
        return "awaiting_evidence"
    proof = prior["receipt"]
    plan = decision(dict(proof))
    if not isinstance(plan, dict):
        return "blocked"
    kind = plan.get("kind")
    if kind == "waiting":
        return "waiting" if plan.get("reason") else "blocked"
    if kind == "complete":
        return "complete" if proof["exit_code"] == 0 and plan.get("criteria_met") is True else "blocked"
    argv, step = plan.get("argv"), plan.get("step")
    if (kind != "continue" or not isinstance(step, str) or not step or step == previous
            or plan.get("operation") != "test" or "test" not in authority.get("operations", ())
            or not isinstance(argv, list) or not argv or not all(isinstance(x, str) and x for x in argv)
            or plan.get("source_digest") != proof["artifact_digest"]
            or authority.get("checkout") != prior["checkout"]
            or (proof["exit_code"] != 0 and argv == prior["argv"])):
        return "blocked"
    try:
        prepared = journal.prepare(work, generation, step, argv, prior["checkout"], "",
                                   cost=plan.get("cost"), limit=authority.get("limit"),
                                   basis=proof["artifact_digest"])
    except Conflict:
        return "reconcile"
    if prepared is None:
        return "blocked"
    if not prepared:
        return "reconcile"
    try:
        launch((work, generation, step), list(argv))
    except Exception:
        # A caller must inspect the existing attempt; never issue it again.
        return "reconcile"
    return "dispatched"
