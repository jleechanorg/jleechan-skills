"""An inverted merge clock must not poison otherwise usable dashboard metrics."""

from pathlib import Path
import runpy
import unittest


MODULE = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "prw_metrics.py"))
REPO = "example/repo"
CUTOFF = "2026-01-15T00:00:00Z"


def record(number, created, merged):
    return {
        "repo": REPO, "number": number, "created_at": created, "merged_at": merged,
        "closed_at": merged, "timeline_complete": False, "branch": "fixture",
    }


def elapsed(records):
    health = {REPO: {"ok": True, "pages": 1, "truncated_prs": [], "error": None}}
    return MODULE["aggregate"](records, health, {"status": "ABSENT"}, CUTOFF)["elapsed"][REPO]


class MergeDurationShape(unittest.TestCase):
    def test_inverted_timestamps_do_not_become_a_negative_sample(self):
        stats = elapsed([record(1, "2026-01-12T00:00:00Z", "2026-01-11T00:00:00Z")])
        self.assertEqual(stats["n"], 0)
        self.assertIsNone(stats["p50"])

    def test_valid_event_remains_when_next_record_is_inverted(self):
        stats = elapsed([record(1, "2026-01-11T00:00:00Z", "2026-01-11T00:00:10Z"),
                         record(2, "2026-01-12T00:00:00Z", "2026-01-11T00:00:00Z")])
        self.assertEqual((stats["n"], stats["p50"]), (1, 10))

    def test_same_second_is_a_real_zero_duration(self):
        stats = elapsed([record(1, "2026-01-11T00:00:00Z", "2026-01-11T00:00:00Z")])
        self.assertEqual((stats["n"], stats["p50"]), (1, 0))


if __name__ == "__main__":
    unittest.main()
