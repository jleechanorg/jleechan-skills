import pathlib
import sys
import unittest
from dataclasses import replace

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
from mairon_host_health import HealthSample, HealthTools, HostHealth, InvalidToolCall, NotAuthorized, SCOPE, VerifiedGrant


class TestHealthTools(unittest.TestCase):
    def setUp(self):
        self.issuer = "https://issuer.invalid"
        self.audience = "https://connector.invalid/mcp"
        self.grant = VerifiedGrant(self.issuer, self.audience, "owner", "client", frozenset([SCOPE]), 110)
        self.paired = True
        self.calls = []

        def read_mac(challenge):
            self.calls.append(("mac", challenge))
            return HealthSample("fixture-mac", challenge, True)

        def read_linux(challenge):
            self.calls.append(("linux", challenge))
            return HealthSample("fixture-linux", challenge, True)

        self.mac = HostHealth("fixture-mac", read_mac)
        self.linux = HostHealth("fixture-linux", read_linux)
        self.tools = self.build()

    def build(self, linux=None):
        return HealthTools(issuer=self.issuer, audience=self.audience,
                           is_paired=lambda issuer, subject, client: self.paired and
                           (issuer, subject, client) == (self.issuer, "owner", "client"),
                           mac=self.mac, linux=linux or self.linux, clock=lambda: 100)

    def test_only_two_no_argument_read_only_tools(self):
        descriptors = self.tools.list_tools(self.grant)
        self.assertEqual([d["name"] for d in descriptors], ["mac_health", "linux_health"])
        self.assertTrue(all(d["annotations"]["readOnlyHint"] for d in descriptors))
        self.assertTrue(all(d["inputSchema"]["additionalProperties"] is False for d in descriptors))
        self.assertEqual(self.calls, [])

    def test_two_fresh_samples_are_host_bound(self):
        self.assertEqual(self.tools.call_tool(self.grant, "mac_health", {}), {"healthy": True, "hostname": "fixture-mac"})
        self.assertEqual(self.tools.call_tool(self.grant, "linux_health", None), {"healthy": True, "hostname": "fixture-linux"})
        self.assertEqual([host for host, _ in self.calls], ["mac", "linux"])
        self.assertNotEqual(self.calls[0][1], self.calls[1][1])

    def test_grant_cannot_be_supplied_as_json_or_use_wrong_scope(self):
        for invalid in [None, dict(self.grant.__dict__), replace(self.grant, issuer="https://wrong.invalid"),
                        replace(self.grant, audience="https://connector.invalid"), replace(self.grant, expires_at=100),
                        replace(self.grant, scopes=frozenset()), replace(self.grant, scopes=frozenset([SCOPE, "write"])),
                        replace(self.grant, client="other"), replace(self.grant, subject="other")]:
            with self.subTest(invalid=invalid), self.assertRaises(NotAuthorized):
                self.tools.call_tool(invalid, "mac_health", {})
        self.assertEqual(self.calls, [])

    def test_pairing_revocation_applies_without_reissuing_access_token(self):
        self.tools.list_tools(self.grant)
        self.paired = False
        with self.assertRaises(NotAuthorized):
            self.tools.list_tools(self.grant)
        with self.assertRaises(NotAuthorized):
            self.tools.call_tool(self.grant, "mac_health", {})
        self.assertEqual(self.calls, [])

    def test_rejects_selectors_commands_and_other_arguments(self):
        for name, args in [("shell", None), ("mac_health", {"host": "other"}), ("linux_health", {"command": "hostname"}),
                           ("linux_health", {"url": "https://example.invalid"}), ("mac_health", [])]:
            with self.subTest(name=name, args=args), self.assertRaises(InvalidToolCall):
                self.tools.call_tool(self.grant, name, args)
        self.assertEqual(self.calls, [])

    def test_wrong_host_replay_bad_status_and_backend_exception_do_not_confirm_health(self):
        def fail(challenge):
            raise RuntimeError("never return private detail")

        readers = [lambda c: HealthSample("fixture-mac", c, True), lambda c: HealthSample("fixture-linux", "stale", True),
                   lambda c: HealthSample("fixture-linux", c, False), fail]
        for reader in readers:
            with self.subTest(reader=reader):
                tools = self.build(HostHealth("fixture-linux", reader))
                self.assertEqual(tools.call_tool(self.grant, "linux_health", {}), {"healthy": False, "hostname": None})


if __name__ == "__main__":
    unittest.main()
