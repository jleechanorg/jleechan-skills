"""Local usage CLI validates its time window before touching any source."""

import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


def load_usage():
    path = Path(__file__).resolve().parents[1] / "scripts" / "prw_local_usage.py"
    spec = importlib.util.spec_from_file_location("usage_window_fixture", path)
    module = importlib.util.module_from_spec(spec)
    with patch.object(sys, "path", [str(path.parent), *sys.path]):
        spec.loader.exec_module(module)
    return module


class UsageWindow(unittest.TestCase):
    def run_window(self, start, end):
        mod = load_usage()
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as root:
            args = ["--since", start, "--until", end, "--machine", "fixture",
                    "--claude-root", root, "--codex-root", root]
            with patch.object(mod, "collect", return_value={"fixture": "collected"}) as collect:
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = mod.main(args)
                return code, out.getvalue(), err.getvalue(), collect.call_count

    def test_reversed_window_never_collects(self):
        code, output, error, calls = self.run_window("2026-01-02T00:00:00Z", "2026-01-01T00:00:00Z")
        self.assertEqual((code, output, calls), (2, "", 0))
        self.assertIn("--since must be earlier than --until", error)

    def test_equal_instants_in_different_offsets_never_collect(self):
        code, output, error, calls = self.run_window("2026-01-01T01:00:00+01:00", "2026-01-01T00:00:00Z")
        self.assertEqual((code, output, calls), (2, "", 0))
        self.assertIn("--since must be earlier than --until", error)

    def test_nonempty_window_keeps_normal_collection_flow(self):
        code, output, error, calls = self.run_window("2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z")
        self.assertEqual((code, json.loads(output), error, calls), (0, {"fixture": "collected"}, "", 1))


if __name__ == "__main__":
    unittest.main()
