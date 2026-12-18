"""Invalid timeline timestamps must not introduce a negative report duration."""
from datetime import datetime, timezone
from pathlib import Path
import runpy
import unittest


MEASURE = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "prw_metrics.py"))["_measure_attempts"]
CUTOFF = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
OPENED = "2026-12-18T11:00:00Z"


class HandoffTimeTests(unittest.TestCase):
    def outcomes(self, closed, reason="review"):
        return list(MEASURE({"attempts": [{
            "kind": "requested", "opened_at": OPENED,
            "closed_at": closed, "closed_reason": reason,
        }]}, CUTOFF))

    def test_inverted_measurement_is_omitted(self):
        self.assertEqual(self.outcomes("2026-12-18T10:59:59Z"), [])

    def test_inverted_supersession_is_omitted(self):
        self.assertEqual(self.outcomes("2026-12-18T10:59:59Z", "superseded"), [])

    def test_same_timestamp_is_a_real_zero_duration(self):
        self.assertEqual(self.outcomes(OPENED), [("requested", "measured", 0)])

    def test_cutoff_boundary_is_still_open(self):
        self.assertEqual(self.outcomes("2026-12-18T12:00:00Z"), [("requested", "open", None)])

    def test_valid_supersession_still_counts(self):
        self.assertEqual(self.outcomes("2026-12-18T11:00:01Z", "superseded"),
                         [("requested", "superseded", None)])
