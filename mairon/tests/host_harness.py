"""Separate fixture host process. It has no gateway connection or Git executor."""
import hashlib
import json
import sys
from pathlib import Path

from supervisor.journal import Journal
from supervisor.loop import advance
from supervisor.worker import inspect_attempt

CHECKOUT = "a" * 40


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(root, operation, args):
    assignment = json.loads((root / "assignment.json").read_text())
    token = assignment["grant"]
    claims = token["claims"]
    if token["signature"] != "fixture-signature" or claims["host"] != "linux":
        raise ValueError("not a fixture assignment")
    journal = Journal(root / "host.sqlite")
    work, generation = assignment["id"], assignment["generation"]
    journal.accept(assignment)

    def observed(step, argv, code, path):
        receipt = {"argv": argv, "exit_code": code, "checkout": CHECKOUT,
                   "artifact_digest": digest(path)}
        return inspect_attempt(journal, work, generation, step,
                               {"receipt": receipt, "observed_digest": digest(path)})

    def record_effect(step, value):
        with (root / (step + ".submissions")).open("a") as count:
            count.write("submit\n")
        (root / (step + ".txt")).write_text(value)

    def submissions(step):
        path = root / (step + ".submissions")
        return len(path.read_text().splitlines()) if path.exists() else 0

    try:
        if operation == "baseline":
            argv = ["baseline"]
            if not journal.prepare(work, generation, "baseline", argv, CHECKOUT, "",
                                   cost=1, limit=claims["limit"]):
                return {"status": "reconcile", "submissions": submissions("baseline")}
            record_effect("baseline", args[0])
            code = 1 if "fail" in args else 0
            status = observed("baseline", argv, code, root / "baseline.txt")
            return {"status": status, "submissions": submissions("baseline")}
        if operation == "outbox":
            return {"verified": [e["data"]["receipt"]["artifact_digest"]
                                 for e in journal.outbox(work, generation) if e["kind"] == "verified"]}
        if operation != "continue":
            raise ValueError("fixture command not recognized")
        prior = journal.attempt(work, generation, "baseline")
        if prior is None or prior["state"] != "verified":
            return {"status": "awaiting_evidence"}
        expected = prior["receipt"]["artifact_digest"]
        if digest(root / "baseline.txt") != expected:
            return {"status": "blocked"}
        step = "compare" if prior["receipt"]["exit_code"] == 0 else "diagnose"
        argv = [step, expected]
        result = root / (step + ".txt")
        attempt = journal.attempt(work, generation, step)
        if attempt is not None:
            # Typed fixture readback. A result with different bytes is never proof.
            status = observed(step, argv, 0, result) if result.is_file() and result.read_text() == expected else "reconcile"
            return {"status": status, "submissions": submissions(step)}

        def launch(key, supplied):
            if key != (work, generation, step) or supplied != argv:
                raise ValueError("fixture plan changed")
            record_effect(step, expected)
            if "lost-ack" in args:
                raise TimeoutError("fixture effect committed but receipt delivery failed")

        status = advance(journal, work, generation, previous="baseline",
                         decision=lambda _proof: dict(kind="continue", step=step, operation="test",
                                                      argv=argv, source_digest=expected, cost=1),
                         authority=dict(fixture=True, continuous=True, stopped=False, now=21,
                                        expires=claims["expires"], operations=claims["operations"],
                                        checkout=CHECKOUT, limit=claims["limit"]),
                         launch=launch)
        if status == "dispatched":
            status = observed(step, argv, 0, result)
        return {"status": status, "submissions": submissions(step)}
    finally:
        journal.close()


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1]), sys.argv[2], sys.argv[3:])))
