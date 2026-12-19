"""Worker status exits without contacting tmux or reading real worker data."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import runpy
import subprocess
import sys
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "scripts/linux_worker_status.py"
MAIN = runpy.run_path(str(SOURCE))["main"]


class TmuxStatusExitTest(unittest.TestCase):
    def invoke(self, *, output="", error=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        with (patch.object(sys, "argv", ["status", "fixture"]),
              patch.object(subprocess, "check_output", return_value=output,
                           side_effect=error),
              redirect_stdout(stdout), redirect_stderr(stderr)):
            status = MAIN()
        return status, stdout.getvalue(), stderr.getvalue()

    def test_missing_tmux_is_a_probe_error_not_missing_sessions(self):
        code, stdout, stderr = self.invoke(error=FileNotFoundError("tmux"))
        self.assertEqual((code, stdout), (2, ""))
        self.assertIn("tmux executable not found", stderr)

    def test_failed_listing_does_not_publish_partial_rows(self):
        code, stdout, stderr = self.invoke(
            error=subprocess.CalledProcessError(7, ["tmux"], output="fixture partial"),
        )
        self.assertEqual((code, stdout), (2, ""))
        self.assertIn("exit 7", stderr)
        self.assertNotIn("fixture partial", stderr)

    def test_successful_empty_listing_keeps_missing_session_receipt(self):
        code, stdout, stderr = self.invoke()
        self.assertEqual((code, json.loads(stdout), stderr),
                         (1, {"session": "fixture", "error": "missing session"}, ""))


if __name__ == "__main__":
    unittest.main()
