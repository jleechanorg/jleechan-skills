"""Exercise the usage report writer only, without reading any session logs."""
import ast
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "scripts/prw_local_usage.py"
NODE = next(n for n in ast.parse(SOURCE.read_text()).body
            if isinstance(n, ast.FunctionDef) and n.name == "_write_atomic")
NS = {"os": os, "tempfile": tempfile, "Path": Path}
exec(compile(ast.Module(body=[NODE], type_ignores=[]), str(SOURCE), "exec"), NS)
WRITE = NS[NODE.name]


class UsageWriteCleanupTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = self.root / "feed.json"
        self.output.write_text("old", encoding="utf-8")

    def test_failed_replace_preserves_previous_feed_and_removes_temp_file(self):
        with patch.object(os, "replace", side_effect=OSError("fixture rename failure")):
            with self.assertRaisesRegex(OSError, "rename failure"):
                WRITE(self.output, "new")
        self.assertEqual(self.output.read_text(), "old")
        self.assertEqual(list(self.root.iterdir()), [self.output])

    def test_failed_encoding_removes_temp_file(self):
        with self.assertRaises(UnicodeEncodeError):
            WRITE(self.output, "\ud800")
        self.assertEqual(self.output.read_text(), "old")
        self.assertEqual(list(self.root.iterdir()), [self.output])

    def test_success_replaces_and_leaves_no_temporary_file(self):
        WRITE(self.output, "new")
        self.assertEqual(self.output.read_text(), "new")
        self.assertEqual(list(self.root.iterdir()), [self.output])


if __name__ == "__main__":
    unittest.main()
