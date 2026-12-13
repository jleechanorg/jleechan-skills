import tempfile
import unittest
from pathlib import Path

from supervisor.bridge import Bridge
from supervisor.dispatch import Dispatcher
from supervisor.gateway import FixtureGateway
from supervisor.grants import Denied
from supervisor.ledger import Ledger
from supervisor.sync import HostSync


class GatewayTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "ledger.sqlite"
        self.store, self.gateway = self.open_gateway()
        resource = "checkout:fixture"
        self.request = dict(goal="check", message_id="m1", command_id="c1", goal_revision=1,
                            resources=[resource], operations=["test"], hosts=["linux"],
                            limit=1, deadline=5, policy="v1")
        self.plan = dict(resources=[resource], operations=["test"], host="linux", limit=1,
                         deadline=4, policy="v1")
        self.work = self.gateway.bridge.submit("owner", self.request, self.plan)["work_id"]

    def open_gateway(self):
        ledger = Ledger(self.path)
        self.addCleanup(ledger.close)
        acl = lambda actor: dict(resources={"checkout:fixture"}, operations={"test"},
                                 hosts={"linux"}, limit=1, policy="v1")
        dispatch = Dispatcher(ledger, acl, lambda claims: "fixture-signed", lambda: 1)
        bridge = Bridge(ledger, dispatch, lambda token: ("alice", "app") if token == "owner" else None)
        hosts = HostSync(ledger, {"linux-token": "linux", "mac-token": "mac"}.get)
        return ledger, FixtureGateway(bridge, hosts)

    def test_central_restart_recovers_delivery_and_client_cursor(self):
        first = self.gateway.hosts.poll("linux-token")
        self.assertEqual(1, len(first["deliveries"]))
        reopened_store, reopened = self.open_gateway()
        self.assertEqual(first, reopened.hosts.poll("linux-token"))
        self.assertEqual([], reopened.hosts.poll("linux-token", first["cursor"])["deliveries"])
        self.assertEqual(1, reopened.hosts.record("linux-token", self.work, 1, 1, "event", "proof"))
        self.assertEqual(["proof"], reopened.bridge.read("owner")["work"][0]["evidence"])
        self.assertEqual(self.store.snapshot(), reopened_store.snapshot())

    def test_host_tokens_cannot_read_client_views_or_other_host_deliveries(self):
        self.assertEqual([], self.gateway.hosts.poll("mac-token")["deliveries"])
        with self.assertRaises(Denied):
            self.gateway.bridge.read("linux-token")
        with self.assertRaises(Denied):
            self.gateway.hosts.poll("owner")
        with self.assertRaises(Denied):
            self.gateway.hosts.record("mac-token", self.work, 1, 1, "forged", "not-proof")
        self.assertEqual([], self.gateway.bridge.read("owner")["work"][0]["evidence"])
