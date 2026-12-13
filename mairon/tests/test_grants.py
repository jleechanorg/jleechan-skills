import tempfile
import unittest
from pathlib import Path

from supervisor.grants import Budget, Denied, verify_grant
from supervisor.ledger import Ledger


class GrantTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "ledger.sqlite"
        ledger = Ledger(self.path)
        self.addCleanup(ledger.close)
        self.budget = Budget(ledger, "w1", 10)
        self.claims = {"principal": "owner", "host": "linux", "work": "w1",
                       "generation": 1, "goal_revision": 1, "policy": "fixture-v1",
                       "resources": ["checkout:fixture"], "operations": ["test"],
                       "limit": 7, "expires": 100}
        self.authority = dict(self.claims)

    def verify(self, grant=None, **kwargs):
        if grant is None:
            grant = (self.claims, "fixture-signature")
        options = dict(verifier=lambda document: document[0]
                       if document[1] == "fixture-signature" else None,
                       authority=self.authority, now=99, continuous=True)
        options.update(kwargs)
        return verify_grant(grant, **options)

    def test_two_hosts_cannot_reserve_more_than_global_limit(self):
        self.budget.allocate("linux", 7)
        with self.assertRaises(Denied):
            self.budget.allocate("mac", 4)
        self.budget.allocate("mac", 3)
        self.budget.reserve("mac", "compare", 3)
        with self.assertRaises(Denied):
            self.budget.reserve("mac", "diagnose", 1)
        self.assertEqual(7, self.budget.remaining("linux"))

    def test_lost_usage_stays_reserved_across_restart_and_settles_once(self):
        self.budget.allocate("linux", 7)
        self.budget.reserve("linux", "baseline", 6)
        restarted = Ledger(self.path)
        self.addCleanup(restarted.close)
        budget = Budget(restarted, "w1", 10)
        self.assertEqual(1, budget.remaining("linux"))
        self.assertFalse(budget.reserve("linux", "baseline", 6))
        with self.assertRaises(Denied):
            budget.reserve("linux", "baseline", 7)
        self.assertTrue(budget.settle("linux", "baseline", 2))
        self.assertFalse(budget.settle("linux", "baseline", 2))
        with self.assertRaises(Denied):
            budget.settle("linux", "baseline", 3)
        self.assertEqual(5, budget.remaining("linux"))

    def test_signature_and_current_bound_authority_are_required(self):
        self.assertEqual(self.claims, self.verify())
        for field, replacement in {"host": "mac", "principal": "other", "generation": 2,
                                   "policy": "v2", "goal_revision": 2,
                                   "operations": ["write"], "limit": 8}.items():
            with self.subTest(field=field), self.assertRaises(Denied):
                self.verify(authority=self.authority | {field: replacement})
        with self.assertRaises(Denied):
            self.verify((self.claims, "bad"))
        with self.assertRaises(Denied):
            self.verify(authority=self.authority | {"revoked": True})

    def test_expiry_and_uncertain_clock_fail_closed(self):
        for overrides in ({"now": 100}, {"now": None}, {"continuous": False}):
            with self.subTest(overrides=overrides), self.assertRaises(Denied):
                self.verify(**overrides)
