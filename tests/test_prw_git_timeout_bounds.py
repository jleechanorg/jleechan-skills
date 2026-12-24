"""Malformed timeout configuration must not escape to the subprocess runner."""
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch


GIT = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "prw_metrics.py"))["_git"]


class GitTimeoutTests(unittest.TestCase):
    def assert_timeout(self, configured, expected):
        with patch.dict("os.environ", {"PRW_METRICS_GIT_TIMEOUT_SEC": configured}), \
             patch.dict(GIT.__globals__, {"_SSH_CONFIGURED": True}), \
             patch("subprocess.run") as run:
            GIT(".", "status")
        run.assert_called_once()
        self.assertEqual(run.call_args.kwargs["timeout"], expected)

    def test_non_finite_timeout_defaults(self):
        for value in ("nan", "inf", "-inf"):
            with self.subTest(value=value):
                self.assert_timeout(value, 120)

    def test_non_positive_timeout_defaults(self):
        for value in ("0", "-1"):
            with self.subTest(value=value):
                self.assert_timeout(value, 120)

    def test_non_numeric_timeout_defaults(self):
        self.assert_timeout("not a duration", 120)

    def test_positive_fractional_timeout_is_preserved(self):
        self.assert_timeout("3.5", 3.5)
