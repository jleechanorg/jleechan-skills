import tempfile
import unittest
from pathlib import Path

from supervisor.decisions import Decisions
from supervisor.grants import Denied
from supervisor.ledger import Ledger


class DecisionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = Ledger(Path(tmp.name) / "fixture.sqlite")
        self.addCleanup(self.ledger.close)
        self.card = {"repo": "fixture/project", "pr": 8, "head": "a" * 40,
                     "base_policy": "v1", "revision": 1}
        self.current = self.card
        self.now = 5
        self.decisions = Decisions(self.ledger, lambda repo, pr: self.current,
                                   lambda actor, card: actor == "reviewer", lambda: self.now)

    def test_exact_target_and_actor_required_and_nonce_cannot_replay(self):
        nonce = self.decisions.offer("reviewer", self.card, "approve", 10)
        with self.assertRaises(Denied):
            self.decisions.record("other", self.card, "approve", nonce)
        with self.assertRaises(Denied):
            self.decisions.record("reviewer", self.card, "request_changes", nonce)
        record = self.decisions.record("reviewer", self.card, "approve", nonce)
        self.assertEqual("review_recorded", record["status"])
        with self.assertRaises(Denied):
            self.decisions.record("reviewer", self.card, "approve", nonce)

    def test_head_policy_revision_and_expiry_checked_at_record_time(self):
        for change in ({"head": "b" * 40}, {"base_policy": "v2"}, {"revision": 2}):
            with self.subTest(change=change):
                self.current = self.card
                nonce = self.decisions.offer("reviewer", self.card, "approve", 10)
                self.current = self.card | change
                with self.assertRaises(Denied):
                    self.decisions.record("reviewer", self.card, "approve", nonce)
        self.current = self.card
        nonce = self.decisions.offer("reviewer", self.card, "approve", 6)
        self.now = 6
        with self.assertRaises(Denied):
            self.decisions.record("reviewer", self.card, "approve", nonce)

    def test_review_has_no_merge_action(self):
        with self.assertRaises(Denied):
            self.decisions.offer("reviewer", self.card, "merge", 10)
