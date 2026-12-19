"""Offline CLI checks for ranker snapshot errors and compatibility."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "scripts/compute_command_closure.py"


class CommandClosureSeedSnapshotTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        script_dir = self.root / "scripts"
        script_dir.mkdir()
        self.script = script_dir / SOURCE.name
        self.script.write_bytes(SOURCE.read_bytes())
        command_dir = self.root / ".claude/commands/extended-library"
        command_dir.mkdir(parents=True)
        (command_dir.parent / "example.md").write_text("fixture\n", encoding="utf-8")
        (command_dir / "alternate.md").write_text("fixture\n", encoding="utf-8")

    def run_cli(self, snapshot, *other):
        path = self.root / "rank.json"
        if snapshot is not None:
            path.write_bytes(snapshot)
        return subprocess.run(
            [sys.executable, str(self.script), "--seed-from", str(path), "--json", *other],
            capture_output=True, text=True, check=False,
        )

    def assert_cli_error(self, result, fragment):
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn(fragment, result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_missing_and_unreadable_snapshot_are_cli_errors(self):
        for content in (None, b"{", b"\xff"):
            with self.subTest(content=content):
                self.assert_cli_error(self.run_cli(content), "Cannot read seed snapshot")

    def test_wrong_root_and_wrong_union_cannot_report_a_partial_closure(self):
        for value, fragment in [
            ([], "JSON object"),
            ({"union": "example", "top20_human": ["example"]}, "union"),
            ({"union": ["example", {}]}, "union"),
            ({"top20_human": ["example"], "top20_agent": 4}, "top20_agent"),
        ]:
            with self.subTest(value=value):
                self.assert_cli_error(self.run_cli(json.dumps(value).encode()), fragment)

    def test_legacy_lists_and_explicit_union_preserve_namespace_and_deduplication(self):
        fallback = {"top20_human": ["example", "extended-library:alternate"],
                    "top20_agent": ["example"]}
        result = self.run_cli(json.dumps(fallback).encode())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["closure"], ["example", "extended-library:alternate"])
        result = self.run_cli(json.dumps({**fallback, "union": []}).encode(), "--seed", "example")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["closure"], ["example"])
