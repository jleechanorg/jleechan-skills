import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from supervisor.acceptance import EXIT_RESTART_ONCE, run


class AcceptanceTest(unittest.TestCase):
    def test_three_stages_require_restart_and_preserve_dependency_receipts(self):
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary) / "state"
            self.assertEqual(EXIT_RESTART_ONCE, run(state))
            db = sqlite3.connect(state / "acceptance.sqlite3")
            row = db.execute("SELECT next_stage,restart_used,pending,receipts FROM run").fetchone()
            self.assertEqual((1, 1, None), row[:3])
            receipts = json.loads(row[3])
            self.assertEqual("baseline", receipts[0]["stage"])
            self.assertEqual(1, receipts[0]["exit_code"])
            self.assertTrue(receipts[0]["artifact_digest"])
            db.close()
            self.assertEqual(0, run(state))
            db = sqlite3.connect(state / "acceptance.sqlite3")
            state_name, receipts_json = db.execute("SELECT state,receipts FROM run").fetchone()
            db.close()
            receipts = json.loads(receipts_json)
            self.assertEqual("complete", state_name)
            self.assertEqual(["baseline", "diagnose", "recover"], [r["stage"] for r in receipts])
            self.assertEqual(0, receipts[1]["exit_code"])
            self.assertEqual(0, receipts[2]["exit_code"])
            self.assertEqual(receipts[0]["artifact_digest"], receipts[1]["input_digest"])
            self.assertEqual(receipts[1]["artifact_digest"], receipts[2]["input_digest"])

    def test_failed_diagnosis_never_advances_on_restart(self):
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary) / "state"
            self.assertEqual(EXIT_RESTART_ONCE, run(state))
            for path in state.glob("*.json*"):
                path.write_text("invalid")
            self.assertEqual(1, run(state))
            self.assertEqual(1, run(state))
            with sqlite3.connect(state / "acceptance.sqlite3") as db:
                self.assertEqual(("failed", 1), db.execute(
                    "SELECT state,next_stage FROM run").fetchone())

    def test_preexisting_ambiguous_intent_halts(self):
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary) / "state"
            run(state)  # baseline receipt is durable; restart is requested
            db = sqlite3.connect(state / "acceptance.sqlite3")
            db.execute("UPDATE run SET pending=?", (json.dumps({"stage": "diagnose"}),))
            db.commit()
            db.close()
            self.assertEqual(74, run(state))


if __name__ == "__main__":
    unittest.main()
