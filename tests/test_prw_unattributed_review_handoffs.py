"""Deleted or missing review actors cannot establish a reviewer handoff."""
from pathlib import Path
import runpy
import unittest


DERIVE = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "prw_metrics.py"))["_derive_attempts"]
READY = "2026-12-18T15:00:00Z"
REVIEWED = "2026-12-18T15:10:00Z"


def handoff(reviewer):
    return DERIVE([
        {"type": "ready_for_review", "at": READY, "actor": "author"},
        {"type": "review", "at": REVIEWED, "actor": reviewer},
    ], "author")[0]


class ReviewHandoffActorTests(unittest.TestCase):
    def test_unattributed_review_does_not_close_handoff(self):
        for actor in (None, "", "  "):
            with self.subTest(actor=actor):
                self.assertIsNone(handoff(actor)["closed_at"])

    def test_author_review_still_does_not_close_readiness(self):
        self.assertIsNone(handoff("author")["closed_at"])

    def test_named_review_still_closes_readiness(self):
        closed = handoff("reviewer")
        self.assertEqual((closed["closed_at"], closed["closed_by"]), (REVIEWED, "reviewer"))
