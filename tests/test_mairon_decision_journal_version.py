"""Strict journal format test; does not call a transport or start a worker."""
import json
from pathlib import Path
import runpy
import tempfile
import unittest

MODULE = runpy.run_path(str(Path(__file__).resolve().parents[1]
                            / "scripts/mairon_decision_delivery.py"))
READ = MODULE["_read"]
ERROR = MODULE["DecisionDeliveryError"]


class VersionTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.journal = self.root / "decision-deliveries.json"

    def write(self, version):
        self.journal.write_text(json.dumps({"version": version, "decisions": {}}),
                                encoding="utf-8")

    def test_bool_version_is_not_an_integer_schema_version(self):
        self.write(True)
        with self.assertRaisesRegex(ERROR, "journal is invalid"):
            READ(self.journal)

    def test_float_version_is_not_an_integer_schema_version(self):
        self.write(1.0)
        with self.assertRaisesRegex(ERROR, "journal is invalid"):
            READ(self.journal)

    def test_integer_version_one_is_accepted(self):
        self.write(1)
        self.assertEqual(READ(self.journal), {"version": 1, "decisions": {}})

    def test_absent_journal_is_still_initialized_in_memory(self):
        self.assertEqual(READ(self.journal), {"version": 1, "decisions": {}})
        self.assertFalse(self.journal.exists())

    def test_other_version_and_invalid_json_stay_rejected(self):
        self.write(2)
        with self.assertRaises(ERROR):
            READ(self.journal)
        self.journal.write_text("{", encoding="utf-8")
        with self.assertRaises(ERROR):
            READ(self.journal)


if __name__ == "__main__":
    unittest.main()
