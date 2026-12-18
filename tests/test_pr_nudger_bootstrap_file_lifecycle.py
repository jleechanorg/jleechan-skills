"""Isolated lifecycle checks; no launcher, tmux, GitHub, or persistent database."""

import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest


def load_intake():
    path = Path(__file__).resolve().parents[1] / "scripts" / "pr_nudger_intake.py"
    spec = importlib.util.spec_from_file_location("bootstrap_fixture_intake", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Intake


class BootstrapFileLifecycle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = sqlite3.connect(":memory:", isolation_level=None)
        self.addCleanup(self.db.close)
        self.key = ("example/repo", 42)
        self.expected = (*self.key, "example/repo", "fixture", "a" * 40)
        self.intake = load_intake()(self.db, self.root, now=123)
        self.intake.prepare([self.key])

    def test_failed_reservation_leaves_no_orphan(self):
        self.db.execute("""
            CREATE TRIGGER refuse_update BEFORE UPDATE ON target BEGIN
                SELECT RAISE(ABORT, 'fixture write aborted');
            END
        """)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "fixture write aborted"):
            self.intake.begin(self.key, self.expected, {})
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertIsNone(self.intake.row(self.key)["bootstrap"])

    def test_unserializable_enrollment_leaves_no_orphan(self):
        with self.assertRaises(TypeError):
            self.intake.begin(self.key, self.expected, {"not_json": object()})
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertIsNone(self.intake.row(self.key)["bootstrap"])

    def test_successful_reservation_keeps_file_and_does_not_duplicate(self):
        path = self.intake.begin(self.key, self.expected, {"fixture": True})
        self.assertTrue(path.is_file())
        receipt = json.loads(self.intake.row(self.key)["bootstrap"])
        self.assertEqual(receipt["events_path"], str(path))
        self.assertIsNone(self.intake.begin(self.key, self.expected, {}))
        self.assertEqual(list(self.root.iterdir()), [path])


if __name__ == "__main__":
    unittest.main()
