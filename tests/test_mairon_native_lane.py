"""Tests for scripts/mairon_native_lane.py, the Mairon native lane wrapper.

Each test uses its own lock and log paths and a fake ``xcrun`` first on PATH.
The fake records shutdown calls and answers ``simctl list`` from JSON files
that a test (or the wrapped job) can rewrite.
"""

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "mairon_native_lane.py"

FAKE_XCRUN = textwrap.dedent(
    """\
    #!/usr/bin/env python3
    import json, os, sys
    state = os.environ["FAKE_SIM_DIR"]
    args = sys.argv[1:]
    def devices(booted_only):
        names = json.load(open(os.path.join(state, "devices.json")))
        booted = set(json.load(open(os.path.join(state, "booted.json"))))
        rows = []
        for name, udid in names:
            on = udid in booted
            if on or not booted_only:
                rows.append({"name": name, "udid": udid, "state": "Booted" if on else "Shutdown"})
        return {"devices": {"com.apple.CoreSimulator.SimRuntime.iOS-18-0": rows}}
    if args[:3] == ["simctl", "list", "devices"]:
        print(json.dumps(devices("booted" in args)))
    elif args[:2] == ["simctl", "shutdown"]:
        with open(os.path.join(state, "calls.log"), "a") as fh:
            fh.write("shutdown " + args[2] + "\\n")
    else:
        sys.exit(64)
    """
)


class NativeLaneTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        bin_dir = self.dir / "bin"
        bin_dir.mkdir()
        xcrun = bin_dir / "xcrun"
        xcrun.write_text(FAKE_XCRUN)
        xcrun.chmod(0o755)
        self.state = self.dir / "sim"
        self.state.mkdir()
        self.set_devices([("S", "UDID-S"), ("T", "UDID-T")])
        self.set_booted([])
        self.log = self.dir / "state" / "lane.log"
        self.env = dict(
            os.environ,
            PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            FAKE_SIM_DIR=str(self.state),
            MAIRON_NATIVE_LOCK=str(self.dir / "state" / "lane.lock"),
            MAIRON_NATIVE_LOG=str(self.log),
        )

    def tearDown(self):
        self.tmp.cleanup()

    def set_devices(self, pairs):
        (self.state / "devices.json").write_text(json.dumps(pairs))

    def set_booted(self, udids):
        (self.state / "booted.json").write_text(json.dumps(udids))

    def boot_command(self, udids):
        """A job that leaves exactly these simulators booted."""
        path = self.state / "booted.json"
        return [sys.executable, "-c", f"import json; json.dump({udids!r}, open({str(path)!r}, 'w'))"]

    def run_lane(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            env=self.env, capture_output=True, text=True, timeout=60,
        )

    def shutdowns(self):
        calls = self.state / "calls.log"
        return calls.read_text().splitlines() if calls.exists() else []

    def test_second_job_waits_for_lock(self):
        starts = self.dir / "starts"
        job = ["sh", "-c", f"date +%s.%N >> {starts}; sleep 2"]
        procs = [
            subprocess.Popen([sys.executable, str(SCRIPT), "--", *job], env=self.env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(2)
        ]
        for proc in procs:
            self.assertEqual(proc.wait(timeout=60), 0)
        times = sorted(float(line) for line in starts.read_text().split())
        self.assertEqual(len(times), 2)
        self.assertGreaterEqual(times[1] - times[0], 1.9)

    def test_job_exit_code_propagates(self):
        result = self.run_lane("--", "sh", "-c", "exit 7")
        self.assertEqual(result.returncode, 7)
        self.assertIn("exit=7", self.log.read_text())

    def test_named_sim_booted_by_job_is_shut_down(self):
        result = self.run_lane("--sim", "S", "--", *self.boot_command(["UDID-S"]))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.shutdowns(), ["shutdown UDID-S"])

    def test_preexisting_booted_sim_is_left_alone(self):
        self.set_booted(["UDID-S"])
        result = self.run_lane("--sim", "S", "--", *self.boot_command(["UDID-S"]))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.shutdowns(), [])

    def test_other_lane_sim_booted_during_job_is_left_alone(self):
        result = self.run_lane("--sim", "S", "--", *self.boot_command(["UDID-S", "UDID-T"]))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.shutdowns(), ["shutdown UDID-S"])

    def test_no_sim_flag_shuts_nothing_down(self):
        result = self.run_lane("--", *self.boot_command(["UDID-S"]))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.shutdowns(), [])

    def test_ambiguous_sim_name_is_an_error_and_job_does_not_run(self):
        self.set_devices([("S", "UDID-S1"), ("S", "UDID-S2")])
        marker = self.dir / "ran"
        result = self.run_lane("--sim", "S", "--", "touch", str(marker))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ambiguous", result.stderr)
        self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
