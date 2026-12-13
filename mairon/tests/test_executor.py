import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from supervisor.executor import FixtureExecutor
from supervisor.grants import Denied
from supervisor.ledger import Ledger


class ExecutorTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "fixture.sqlite"
        self.ledger = Ledger(self.path)
        self.addCleanup(self.ledger.close)
        self.resource = "repo:fixture/project:refs/heads/disposable"
        work = self.ledger.submit("alice", "app", "m1", "c1", "fixture", "linux", [self.resource])
        self.old, self.new = "a" * 40, "b" * 40
        self.intent = dict(operation_id="mutation-1", work=work["id"], actor="alice",
                           host="linux", revision=1, generation=1, resource=self.resource,
                           expected=self.old, target=self.new)
        self.remote = Mock()
        self.remote.state = self.old
        self.remote.read.side_effect = lambda resource: self.remote.state
        self.remote.is_ancestor.return_value = True
        self.authorize = Mock(return_value=True)
        self.executor = FixtureExecutor(self.ledger, self.remote, self.authorize)

    def test_lost_ack_reconciles_without_double_submission_after_restart(self):
        def lost_ack(intent):
            self.remote.state = intent["target"]
            raise TimeoutError("lost acknowledgement")
        self.remote.submit.side_effect = lost_ack
        self.assertEqual("uncertain", self.executor.update(self.intent))
        restarted = Ledger(self.path)
        self.addCleanup(restarted.close)
        resumed = FixtureExecutor(restarted, self.remote, self.authorize)
        self.assertEqual("applied", resumed.update(self.intent))
        self.assertEqual("applied", resumed.update(self.intent))
        self.assertEqual(1, self.remote.submit.call_count)
        self.assertEqual(self.new, self.remote.state)

    def test_unknown_effect_is_never_retried_even_if_ref_still_looks_old(self):
        self.remote.submit.side_effect = TimeoutError()
        self.assertEqual("uncertain", self.executor.update(self.intent))
        self.assertEqual("uncertain", self.executor.update(self.intent))
        self.assertEqual(1, self.remote.submit.call_count)

    def test_revoked_stale_or_non_fast_forward_requests_make_zero_submissions(self):
        self.authorize.return_value = False
        with self.assertRaises(Denied):
            self.executor.update(self.intent)
        self.authorize.return_value = True
        for delta in ({"revision": 2}, {"generation": 2}, {"actor": "bob"},
                      {"resource": "repo:elsewhere/project:refs/heads/disposable"},
                      {"expected": "c" * 40}):
            with self.subTest(delta=delta), self.assertRaises(Denied):
                self.executor.update(self.intent | delta)
        self.remote.is_ancestor.return_value = False
        with self.assertRaises(Denied):
            self.executor.update(self.intent)
        self.remote.submit.assert_not_called()

    def test_stop_before_submission_blocks(self):
        self.ledger.stop(self.intent["work"], 1)
        with self.assertRaises(Denied):
            self.executor.update(self.intent)
        self.remote.submit.assert_not_called()
