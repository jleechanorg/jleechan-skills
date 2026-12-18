"""PR labels edited after closure must not add stage dwell."""

from datetime import UTC, datetime
from pathlib import Path
import runpy
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "prw_metrics.py"
INTERVALS = runpy.run_path(str(SCRIPT))["_stage_intervals"]
CUTOFF = datetime(2026, 1, 15, tzinfo=UTC)
LABEL = "stage:2-evidence"


def event(kind, date, label=LABEL):
    return {"type": kind, "at": date, "label": label}


class ClosedBoundary(unittest.TestCase):
    def test_label_removed_after_close_counts_only_until_close(self):
        record = {"closed_at": "2026-01-11T00:00:00Z", "events": [
            event("labeled", "2026-01-10T00:00:00Z"),
            event("unlabeled", "2026-01-14T00:00:00Z"),
        ]}
        totals, _ = INTERVALS(record, CUTOFF)
        self.assertEqual(totals, {LABEL: 86400})

    def test_closed_pr_late_relabel_has_no_dwell(self):
        record = {"closed_at": "2026-01-11T00:00:00Z", "events": [
            event("labeled", "2026-01-12T00:00:00Z"),
            event("unlabeled", "2026-01-13T00:00:00Z"),
        ]}
        self.assertEqual(INTERVALS(record, CUTOFF), ({}, set()))

    def test_open_pr_counts_dwell_and_labels_active_at_cutoff(self):
        record = {"closed_at": None, "events": [event("labeled", "2026-01-14T00:00:00Z")]}
        self.assertEqual(INTERVALS(record, CUTOFF), ({LABEL: 86400}, {LABEL}))

    def test_label_removed_before_close_keeps_its_actual_dwell(self):
        record = {"closed_at": "2026-01-13T00:00:00Z", "events": [
            event("labeled", "2026-01-10T00:00:00Z"),
            event("unlabeled", "2026-01-11T00:00:00Z"),
        ]}
        self.assertEqual(INTERVALS(record, CUTOFF), ({LABEL: 86400}, set()))


if __name__ == "__main__":
    unittest.main()
