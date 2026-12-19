"""Invalid reviewer metadata should not abort adjacent metrics events."""
from pathlib import Path
import runpy
import unittest


MODULE = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "prw_metrics.py"))
EVENT, DERIVE = MODULE["_event"], MODULE["_derive_attempts"]
TIME = "2026-12-18T15:00:00Z"


def request(target):
    return EVENT({"__typename": "ReviewRequestedEvent", "createdAt": TIME,
                  "actor": {"login": "author"}, "requestedReviewer": target})


class ReviewerShapeTests(unittest.TestCase):
    def test_nonobject_targets_leave_the_event_unassigned(self):
        for value in ("legacy", ["legacy"]):
            with self.subTest(value=value):
                self.assertIsNone(request(value)["reviewer"])

    def test_nontext_reviewer_id_cannot_open_a_handoff(self):
        self.assertEqual(DERIVE([request({"login": ["legacy"]})], "author"), [])

    def test_valid_login_or_team_is_unchanged(self):
        self.assertEqual(request({"login": "reviewer"})["reviewer"], "reviewer")
        self.assertEqual(request({"name": "review-team"})["reviewer"], "review-team")

    def test_missing_reviewer_is_still_unassigned(self):
        self.assertIsNone(request(None)["reviewer"])
