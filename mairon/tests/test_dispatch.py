import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from supervisor.dispatch import Dispatcher
from supervisor.grants import Denied
from supervisor.ledger import Ledger


class DispatchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = Ledger(Path(tmp.name) / "ledger.sqlite")
        self.addCleanup(self.ledger.close)
        self.resource = "repo:example/project:refs/heads/demo"
        self.acl = Mock(return_value={"resources": {self.resource}, "operations": {"test"},
                                      "hosts": {"linux"}, "limit": 10, "policy": "v1"})
        self.signer = Mock(side_effect=lambda payload: "fixture-signature")
        self.dispatcher = Dispatcher(self.ledger, self.acl, self.signer, lambda: 20)
        self.request = {"principal": "owner", "channel": "app", "message_id": "m1",
                        "command_id": "c1", "goal": "run fixture tests", "goal_revision": 1,
                        "resources": [self.resource], "operations": ["test"], "hosts": ["linux"],
                        "limit": 8, "deadline": 60, "policy": "v1"}
        self.proposal = {"resources": [self.resource], "operations": ["test"], "hosts": ["linux"],
                         "host": "linux", "limit": 7, "deadline": 50, "policy": "v1"}

    def assert_empty(self):
        self.assertFalse(self.ledger.snapshot()["work"])
        self.assertFalse(self.ledger.updates(0))
        for table in ("allocations", "claims", "inbox", "commands"):
            self.assertEqual(0, self.ledger.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])

    def test_expansion_and_stale_policy_leave_no_side_effect(self):
        for delta in ({"resources": ["repo:other/project"]}, {"operations": ["push"]},
                      {"policy": "old"}, {"host": "mac"}, {"limit": 9}, {"deadline": 61}):
            with self.subTest(delta=delta), self.assertRaises(Denied):
                self.dispatcher.issue(self.request, self.proposal | delta)
            self.assert_empty()
        self.signer.assert_not_called()

    def test_signing_failure_rolls_back_all_state(self):
        self.signer.side_effect = RuntimeError("signer offline")
        with self.assertRaisesRegex(RuntimeError, "signer offline"):
            self.dispatcher.issue(self.request, self.proposal)
        self.assert_empty()

    def test_lost_ack_dedupes_before_signing_or_allocating_again(self):
        first = self.dispatcher.issue(self.request, self.proposal)
        direct = self.request | {"channel": "direct", "message_id": "m2"}
        second = self.dispatcher.issue(direct, self.proposal)
        self.assertEqual(first, second)
        self.assertEqual("fixture-signature", first["grant"]["signature"])
        self.assertEqual(first["grant"]["claims"], self.signer.call_args.args[0])
        self.assertEqual(1, len(self.ledger.updates(0)))
        self.assertEqual(1, self.ledger.db.execute("SELECT COUNT(*) FROM allocations").fetchone()[0])
        self.signer.assert_called_once()

    def test_revoked_actor_cannot_issue_or_retrieve_grant(self):
        self.dispatcher.issue(self.request, self.proposal)
        self.acl.return_value = None
        with self.assertRaises(Denied):
            self.dispatcher.issue(self.request, self.proposal)
        self.signer.assert_called_once()
