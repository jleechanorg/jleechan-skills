"""Bounded three-stage Linux restart acceptance exercise.

This is a local acceptance harness. It never receives a user assignment or
performs network operations. An interrupted subprocess is reconciled manually
because its side effects cannot be inferred safely from process exit alone.
"""
import hashlib
import json
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from supervisor.linux import host_lock

STAGES = ("baseline", "diagnose", "recover")
EXIT_RESTART_ONCE = 75


def _connect(path):
    db = sqlite3.connect(path, isolation_level="IMMEDIATE")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("""CREATE TABLE IF NOT EXISTS run (
        id INTEGER PRIMARY KEY CHECK (id=1), state TEXT NOT NULL,
        next_stage INTEGER NOT NULL, restart_used INTEGER NOT NULL,
        previous_digest TEXT, pending TEXT, receipts TEXT NOT NULL,
        updated_at REAL NOT NULL)""")
    db.execute("INSERT OR IGNORE INTO run VALUES (1,'ready',0,0,NULL,NULL,'[]',?)",
               (time.time(),))
    return db


def _record(db):
    row = db.execute("SELECT state,next_stage,restart_used,previous_digest,pending,receipts FROM run WHERE id=1").fetchone()
    return {"state": row[0], "next_stage": row[1], "restart_used": row[2],
            "previous_digest": row[3], "pending": json.loads(row[4]) if row[4] else None,
            "receipts": json.loads(row[5])}


def run(state_dir):
    state_dir = Path(state_dir).expanduser().absolute()
    with host_lock(state_dir) as owner:
        if not owner:
            print("another acceptance supervisor owns this state directory", file=sys.stderr)
            return 73
        db = _connect(state_dir / "acceptance.sqlite3")
        try:
            while True:
                state = _record(db)
                if state["state"] == "complete":
                    print(json.dumps(state, sort_keys=True))
                    return 0
                if state["state"] == "failed":
                    return 1
                if state["pending"] is not None:
                    print("ambiguous prior stage intent; reconcile before resuming", file=sys.stderr)
                    return 74
                if state["next_stage"] >= len(STAGES):
                    with db:
                        db.execute("UPDATE run SET state='complete',updated_at=? WHERE id=1", (time.time(),))
                    continue

                stage = STAGES[state["next_stage"]]
                intent = {"stage": stage, "started_at": time.time(),
                          "input_digest": state["previous_digest"]}
                with db:
                    db.execute("UPDATE run SET pending=?,state='running',updated_at=? WHERE id=1",
                               (json.dumps(intent, sort_keys=True), time.time()))

                completed = subprocess.run(
                    [sys.executable, "-E", "-s", "-B", "-m", "supervisor.exercise", str(state_dir), stage],
                    cwd=Path(__file__).resolve().parents[1],
                    capture_output=True, text=True, timeout=60, check=False)
                receipt = {**intent, "finished_at": time.time(), "exit_code": completed.returncode,
                           "stdout": completed.stdout, "stderr": completed.stderr,
                           "artifact_digest": hashlib.sha256(completed.stdout.encode()).hexdigest()}
                with db:
                    old = _record(db)
                    if old["pending"] != intent:
                        print("stage intent changed during execution", file=sys.stderr)
                        return 74
                    receipts = old["receipts"] + [receipt]
                    baseline = stage == "baseline"
                    try:
                        proof = json.loads(completed.stdout)
                    except ValueError:
                        proof = None
                    if (completed.returncode != int(baseline)
                            or not isinstance(proof, dict) or proof.get("stage") != stage):
                        db.execute("""UPDATE run SET pending=NULL, receipts=?,
                            state='failed',updated_at=? WHERE id=1""",
                            (json.dumps(receipts, sort_keys=True), time.time()))
                        print(json.dumps(receipt, sort_keys=True), file=sys.stderr)
                        return 1
                    db.execute("""UPDATE run SET pending=NULL, receipts=?, previous_digest=?,
                        next_stage=next_stage+1, state='ready',updated_at=? WHERE id=1""",
                        (json.dumps(receipts, sort_keys=True), receipt["artifact_digest"], time.time()))
                    if baseline:
                        db.execute("UPDATE run SET restart_used=1 WHERE id=1")
                print(json.dumps(receipt, sort_keys=True))
                if baseline:
                    return EXIT_RESTART_ONCE
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"stage outcome is ambiguous; reconcile before resuming: {exc}", file=sys.stderr)
            return 74
        finally:
            db.close()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: python3 -m supervisor.acceptance STATE_DIR", file=sys.stderr)
        return 64
    return run(argv[0])


if __name__ == "__main__":
    raise SystemExit(main())
