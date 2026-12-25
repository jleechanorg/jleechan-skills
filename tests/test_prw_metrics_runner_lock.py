"""Verify lock outcomes in the real shell wrapper with a harmless local worker."""

import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class MetricsRunnerLock(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        src = Path(__file__).resolve().parents[1] / "scripts" / "run_prw_metrics.sh"
        self.runner = self.root / src.name
        shutil.copyfile(src, self.runner)
        (self.root / "prw_metrics.py").write_text(
            "import pathlib, sys\npathlib.Path(sys.argv[1]).touch()\nraise SystemExit(7)\n",
            encoding="utf-8",
        )
        self.marker = self.root / "worker-ran"
        self.env = dict(os.environ, PRW_METRICS_STATE_DIR=str(self.root))

    def invoke(self, command):
        return subprocess.run(command, env=self.env, text=True, capture_output=True,
                              timeout=10, check=False)

    def test_lock_contention_is_a_clean_skip(self):
        with (self.root / "run.lock").open("a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            result = self.invoke(["bash", str(self.runner), str(self.marker)])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("holds the lock", result.stdout)
        self.assertFalse(self.marker.exists())

    def test_lock_probe_error_is_not_contention(self):
        result = self.invoke([
            "bash", "-c",
            'python3() { return 42; }; export -f python3; exec bash "$@"',
            "fixture", str(self.runner), str(self.marker),
        ])
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertIn("lock probe failed", result.stderr)
        self.assertNotIn("holds the lock", result.stdout)
        self.assertFalse(self.marker.exists())

    def test_acquired_lock_runs_worker_and_preserves_exit(self):
        result = self.invoke(["bash", str(self.runner), str(self.marker)])
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertTrue(self.marker.exists())


if __name__ == "__main__":
    unittest.main()
