import json
import tempfile
import unittest
from pathlib import Path

from supervisor.exercise import _digest, run_stage


class ExerciseTest(unittest.TestCase):
    def test_three_stages_use_real_failure_and_bind_receipts(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            self.assertEqual(run_stage(state, "baseline"), 1)
            receipts_path = state / "receipts.jsonl"
            baseline = json.loads(receipts_path.read_text().splitlines()[0])
            self.assertEqual(baseline["proof"]["exit_code"], 1)
            self.assertEqual(_digest(baseline["proof"]), baseline["proof_sha256"])
            self.assertIn('"input":', baseline["proof"]["stdout"])

            self.assertEqual(run_stage(state, "diagnose"), 0)
            rows = receipts_path.read_text().splitlines()
            diagnosis = json.loads(rows[1])
            self.assertGreaterEqual(diagnosis["proof"]["correction"], 1)
            self.assertLessEqual(diagnosis["proof"]["correction"], 9)
            self.assertEqual(diagnosis["proof"]["baseline_receipt_sha256"], _digest(baseline))

            self.assertEqual(run_stage(state, "recover"), 0)
            rows = receipts_path.read_text().splitlines()
            recovery = json.loads(rows[2])
            self.assertEqual(recovery["proof"]["exit_code"], 0)
            self.assertEqual(recovery["proof"]["diagnosis_receipt_sha256"], _digest(diagnosis))

    def test_diagnosis_requires_baseline_and_will_not_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            with self.assertRaisesRegex(ValueError, "baseline receipt"):
                run_stage(state, "diagnose")
            self.assertEqual(run_stage(state, "baseline"), 1)
            with self.assertRaisesRegex(ValueError, "empty state"):
                run_stage(state, "baseline")

    def test_modified_baseline_evidence_blocks_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            self.assertEqual(run_stage(state, "baseline"), 1)
            self.assertEqual(run_stage(state, "diagnose"), 0)
            path = state / "receipts.jsonl"
            rows = path.read_text().splitlines()
            baseline = json.loads(rows[0])
            baseline["proof"]["stdout"] = "{}"
            rows[0] = json.dumps(baseline)
            path.write_text("\n".join(rows) + "\n")
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                run_stage(state, "recover")


if __name__ == "__main__":
    unittest.main()
