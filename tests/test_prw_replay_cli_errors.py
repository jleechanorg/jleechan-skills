"""Replay fails before rendering or publishing when its local input is unusable."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI = Path(__file__).resolve().parents[1] / "scripts" / "prw_metrics.py"


class ReplayCLI(unittest.TestCase):
    def run_cli(self, data, output):
        env = {k: v for k, v in os.environ.items() if not k.startswith("PRW_METRICS_")}
        return subprocess.run(
            [sys.executable, str(CLI), "--repos", "example/repo",
             "--input-dir", str(data), "--output", str(output),
             "--cutoff", "2026-01-01T00:00:00Z"],
            env=env, capture_output=True, text=True, timeout=10, check=False,
        )

    def check_bad_capture(self, raw):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / "result.md"
            output.write_text("previous", encoding="utf-8")
            (root / "page.json").write_bytes(raw)
            result = self.run_cli(root, output)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("page.json", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual(output.read_text(encoding="utf-8"), "previous")

    def test_truncated_json(self):
        self.check_bad_capture(b'{"data":')

    def test_invalid_utf8(self):
        self.check_bad_capture(bytes([255]))

    def test_missing_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = self.run_cli(root / "missing", root / "output.md")
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("not a directory", result.stderr)
            self.assertFalse((root / "output.md").exists())

    def test_valid_two_page_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            doc = {"data": {"search": {"issueCount": 0, "nodes": [],
                    "pageInfo": {"hasNextPage": False, "endCursor": None}}}}
            for number in (1, 2):
                (root / f"{number}.json").write_text(json.dumps(doc), encoding="utf-8")
            result = self.run_cli(root, root / "output.md")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((root / "output.md").read_text(encoding="utf-8").strip())


if __name__ == "__main__":
    unittest.main()
