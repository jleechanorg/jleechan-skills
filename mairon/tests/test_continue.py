import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from supervisor.journal import Journal
from supervisor.loop import advance


class ContinuationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "host.sqlite"
        self.journal = Journal(self.path)
        self.addCleanup(self.journal.close)
        self.sha = "a" * 40
        self.digest = "b" * 64
        self.authority = {"operations": {"test"}, "now": 20, "expires": 40,
                          "continuous": True, "limit": 2, "stopped": False,
                          "checkout": self.sha, "fixture": True}
        self.journal.accept({"id": "w1", "generation": 1, "host": "linux", "grant": "fixture"})
        self.journal.prepare("w1", 1, "baseline", ["baseline"], self.sha, "")
        self.receipt = {"argv": ["baseline"], "exit_code": 0, "checkout": self.sha,
                        "artifact_digest": self.digest}
        self.launch = Mock()
        self.plan = {"kind": "continue", "step": "compare", "operation": "test",
                     "argv": ["compare", self.digest], "source_digest": self.digest, "cost": 2}

    def run_next(self, plan=None, authority=None, journal=None):
        return advance(journal or self.journal, "w1", 1, previous="baseline",
                       decision=Mock(return_value=self.plan if plan is None else plan),
                       authority=self.authority | (authority or {}), launch=self.launch)

    def verify_baseline(self, code=0):
        self.journal.evidence("w1", 1, "baseline", self.receipt | {"exit_code": code})

    def test_fixture_continues_from_proof_after_restart_without_gateway(self):
        self.assertEqual("awaiting_evidence", self.run_next())
        self.verify_baseline()
        reopened = Journal(self.path)
        self.addCleanup(reopened.close)
        self.assertEqual("dispatched", self.run_next(journal=reopened))
        self.launch.assert_called_once_with(("w1", 1, "compare"), ["compare", self.digest])
        self.assertEqual("reconcile", self.run_next())
        self.assertEqual(1, self.launch.call_count)

    def test_lost_launch_ack_does_not_submit_twice(self):
        self.verify_baseline()
        self.launch.side_effect = TimeoutError("lost acknowledgement")
        self.assertEqual("reconcile", self.run_next())
        reopened = Journal(self.path)
        self.addCleanup(reopened.close)
        self.assertEqual("reconcile", self.run_next(journal=reopened))
        self.assertEqual(1, self.launch.call_count)

    def test_dep_wait_resumes_but_stop_expiry_budget_and_unknown_clock_deny(self):
        self.verify_baseline()
        self.assertEqual("waiting", self.run_next({"kind": "waiting", "reason": "fixture unavailable"}))
        for change in ({"now": 40}, {"stopped": True}, {"limit": 1}, {"continuous": False},
                       {"fixture": False}):
            with self.subTest(change=change):
                self.assertEqual("blocked", self.run_next(authority=change))
        self.launch.assert_not_called()
        self.assertEqual("dispatched", self.run_next())

    def test_unverified_source_and_unchanged_failure_never_launch(self):
        self.verify_baseline(1)
        self.assertEqual("blocked", self.run_next(self.plan | {"argv": ["baseline"]}))
        self.assertEqual("blocked", self.run_next(self.plan | {"source_digest": "c" * 64}))
        self.assertEqual("blocked", self.run_next(self.plan | {"operation": "push"}))
        self.launch.assert_not_called()
