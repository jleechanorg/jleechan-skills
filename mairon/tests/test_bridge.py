import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from supervisor.bridge import Bridge
from supervisor.dispatch import Dispatcher
from supervisor.grants import Denied
from supervisor.ledger import Ledger


class BridgeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = Ledger(Path(tmp.name) / "central.sqlite")
        self.addCleanup(self.ledger.close)
        self.key = "checkout:fixture"
        rule = {"resources": {self.key}, "operations": {"test"}, "hosts": {"linux"},
                "limit": 2, "policy": "fixture"}
        dispatcher = Dispatcher(self.ledger, lambda actor: rule, lambda claims: "not-for-clients", lambda: 1)
        self.identities = {"app-token": ("alice", "app"), "direct-token": ("alice", "direct"),
                           "other-token": ("bob", "app")}
        self.authenticate = Mock(side_effect=self.identities.get)
        self.bridge = Bridge(self.ledger, dispatcher, self.authenticate)
        self.request = {"message_id": "m1", "command_id": "c1", "principal": "spoofed",
                        "goal": "compare output", "goal_revision": 1, "resources": [self.key],
                        "operations": ["test"], "hosts": ["linux"], "limit": 2,
                        "deadline": 60, "policy": "fixture"}
        self.proposal = {"resources": [self.key], "operations": ["test"], "host": "linux",
                         "limit": 2, "deadline": 55, "policy": "fixture"}

    def submit(self, token="app-token", delta=None, **resolution):
        return self.bridge.submit(token, self.request | (delta or {}), self.proposal, **resolution)

    def test_verified_identity_wins_and_lost_ack_redacts_the_grant(self):
        first = self.submit()
        repeated = self.submit("direct-token", {"message_id": "m2"})
        self.assertEqual(first, repeated)
        self.assertEqual("alice", self.ledger.snapshot()["work"][0]["principal"])
        self.assertNotIn("not-for-clients", str(first))
        self.assertEqual([], self.bridge.read("other-token")["work"])
        self.identities.pop("app-token")
        with self.assertRaises(Denied):
            self.bridge.read("app-token")

    def test_ambiguous_distinct_command_requires_explicit_choice(self):
        first = self.submit()
        repeat = {"message_id": "m2", "command_id": "c2"}
        offer = self.submit(delta=repeat)
        self.assertEqual({"status": "ambiguous", "work_id": first["work_id"]}, offer)
        self.assertEqual(1, len(self.ledger.updates(0)))
        self.assertEqual(first, self.submit(delta=repeat, attach_to=first["work_id"]))
        self.assertEqual(1, len(self.ledger.updates(0)))
        self.assertEqual(first, self.submit(delta=repeat))

    def test_reconnect_snapshot_includes_verified_evidence_not_pending_gaps(self):
        created = self.submit()
        work = created["work_id"]
        self.ledger.record(work, 1, 2, "e2", "visible-2")
        snapshot = self.bridge.read("app-token")
        self.assertEqual([], snapshot["work"][0]["evidence"])
        self.ledger.record(work, 1, 1, "e1", "visible-1")
        snapshot = self.bridge.read("app-token")
        self.assertEqual(["visible-1", "visible-2"], snapshot["work"][0]["evidence"])
        self.assertEqual(3, snapshot["cursor"])
        self.assertNotIn("not-for-clients", str(snapshot))
