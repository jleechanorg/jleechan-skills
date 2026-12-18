"""Invalid saved heartbeat times are not evidence that a feed needs refresh."""
import json
from pathlib import Path
import runpy
import unittest


HEARTBEAT = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "prw_metrics.py"))["_heartbeat_due"]


def clock(stamp):
    return json.dumps({"generated_at": stamp})


class HeartbeatTimestampBoundsTests(unittest.TestCase):
    def test_invalid_old_clock_does_not_crash(self):
        self.assertFalse(HEARTBEAT(clock("9999-12-31T23:59:59-01:00"), clock("2026-12-18T12:00:00Z")))

    def test_invalid_new_clock_does_not_crash(self):
        self.assertFalse(HEARTBEAT(clock("2026-12-18T12:00:00Z"), clock("0001-01-01T00:00:00+01:00")))

    def test_exact_six_hour_boundary_still_qualifies(self):
        self.assertTrue(HEARTBEAT(clock("2026-12-18T06:00:00Z"), clock("2026-12-18T12:00:00Z")))

    def test_early_clock_is_not_due(self):
        self.assertFalse(HEARTBEAT(clock("2026-12-18T06:00:01Z"), clock("2026-12-18T12:00:00Z")))
