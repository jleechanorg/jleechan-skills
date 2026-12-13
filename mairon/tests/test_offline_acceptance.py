import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from supervisor.bridge import Bridge
from supervisor.dispatch import Dispatcher
from supervisor.sync import HostSync
from supervisor.ledger import Ledger


class OfflineFixtureTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ledger = Ledger(self.root / "central.sqlite")
        self.host = self.root / "host"
        self.host.mkdir()
        self.addCleanup(self.ledger.close)
        self.resource = "checkout:fixture"
        rule = {"resources": {self.resource}, "operations": {"test"}, "hosts": {"linux"},
                "limit": 2, "policy": "fixture"}
        gateway = Dispatcher(self.ledger, lambda actor: rule if actor == "fixture-user" else None,
                             lambda claims: "fixture-signature", lambda: 20)
        request = {"principal": "fixture-user", "channel": "app", "message_id": "message-1",
                   "command_id": "command-1", "goal": "compare output", "goal_revision": 1,
                   "resources": [self.resource], "operations": ["test"], "hosts": ["linux"],
                   "limit": 2, "deadline": 60, "policy": "fixture"}
        proposal = {"resources": [self.resource], "operations": ["test"], "host": "linux",
                    "limit": 2, "deadline": 55, "policy": "fixture"}
        identities = {"app": ("fixture-user", "app"), "direct": ("fixture-user", "direct")}
        bridge = Bridge(self.ledger, gateway, identities.get)
        accepted = bridge.submit("app", request, proposal)
        self.assertEqual(accepted, bridge.submit("direct", request | {"message_id": "message-2"}, proposal))
        self.hosts = HostSync(self.ledger, {"fixture-host": "linux"}.get)
        self.assignment = self.hosts.poll("fixture-host")["deliveries"][0]["data"]
        self.assertEqual(self.assignment["id"], accepted["work_id"])
        self.assertEqual(1, len(self.ledger.snapshot()["work"]))
        (self.host / "assignment.json").write_text(json.dumps(self.assignment))
        self.content = secrets.token_hex(16)

    def run_host(self, operation, *args):
        harness = Path(__file__).with_name("host_harness.py")
        result = subprocess.run([sys.executable, str(harness), str(self.host), operation, *args],
                                env={**os.environ, "PYTHONPATH": str(harness.parent.parent)},
                                capture_output=True, text=True, timeout=5, check=True)
        return json.loads(result.stdout)

    def test_two_processes_continue_from_post_disconnect_artifact_and_sync_in_order(self):
        # The host processes receive only the signed fixture assignment and local inputs.
        start = self.run_host("baseline", self.content)
        self.assertEqual("verified", start["status"])
        self.assertEqual("verified", self.run_host("continue")["status"])
        self.assertEqual("verified", self.run_host("continue")["status"])
        self.assertEqual(1, start["submissions"])
        self.assertEqual(1, self.run_host("continue")["submissions"])
        self.assertEqual(self.content, (self.host / "baseline.txt").read_text())
        first = hashlib.sha256(self.content.encode()).hexdigest()
        self.assertEqual(first, (self.host / "compare.txt").read_text())
        second = hashlib.sha256(first.encode()).hexdigest()
        self.assertNotEqual(first, second)
        records = self.run_host("outbox")["verified"]
        identifier = self.assignment["id"]
        self.assertEqual(0, self.hosts.record("fixture-host", identifier, 1, 2, "receipt-2", records[1]))
        self.assertEqual(2, self.hosts.record("fixture-host", identifier, 1, 1, "receipt-1", records[0]))
        self.assertEqual([first, second], [
            e["data"]["evidence"] for e in self.ledger.updates(1)
        ])

    def test_lost_ack_after_fixture_effect_reconciles_without_second_submission(self):
        self.assertEqual("verified", self.run_host("baseline", self.content)["status"])
        observed = self.run_host("continue", "lost-ack")
        self.assertEqual("reconcile", observed["status"])
        self.assertEqual(1, observed["submissions"])
        reopened = self.run_host("continue")
        self.assertEqual("verified", reopened["status"])
        self.assertEqual(1, reopened["submissions"])

    def test_failure_routes_to_diagnosis_not_comparison(self):
        self.assertEqual("verified", self.run_host("baseline", self.content, "fail")["status"])
        self.assertEqual("verified", self.run_host("continue")["status"])
        self.assertTrue((self.host / "diagnose.txt").is_file())
        self.assertFalse((self.host / "compare.txt").exists())
