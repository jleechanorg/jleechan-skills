"""Tests for scripts/mairon_fallback.py: caller-side Linux fallback.

Offline only. Policy tests use typed health outcomes and fake timestamps.
Binding and failback tests use in-process loopback fixture listeners on
OS-picked ports, temporary state, generated fixture-only bearers and a
recording stub engine. Nothing reaches a live host, provider or ledger.
"""

import collections
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from scripts import mairon_headless as headless

try:
    from scripts import mairon_fallback as fb
except ImportError:  # the policy does not exist yet
    fb = None

REQUEST = "0b1f8f2e-6a4e-4c3e-9d55-3c1a6f0e9a01"
MAC_ORIGIN = "http://127.0.0.1:41001"
LINUX_ORIGIN = "http://127.0.0.1:41002"
Bound = collections.namedtuple("Bound", "lane origin")


def require(*names):
    if fb is None:
        raise AssertionError("scripts.mairon_fallback policy is missing")
    for name in names:
        if not hasattr(fb, name):
            raise AssertionError(f"scripts.mairon_fallback.{name} is missing")
    if not hasattr(headless, "HealthOutcome"):
        raise AssertionError("mairon_headless.HealthOutcome is missing")


def health(lane, *, protocol=1, mode="service", revision="unknown", ok=True):
    return {"ok": ok, "lane": lane, "protocol": protocol, "revision": revision, "mode": mode}


class PolicyFixture:
    def routes(self, *, mac=True, linux=True, caps=("repo",)):
        routes = {}
        if mac:
            routes["mac"] = fb.Route("mac", MAC_ORIGIN, "fixture/mac-bearer", capabilities=frozenset(caps))
        if linux:
            routes["linux"] = fb.Route(
                "linux", LINUX_ORIGIN, "fixture/linux-bearer", capabilities=frozenset(caps)
            )
        return routes

    def outcome(self, lane, *, status=200, error=None, body=None, origin=None, result=None):
        origin = origin or (MAC_ORIGIN if lane == "mac" else LINUX_ORIGIN)
        if error is not None:
            status, body = None, None
        elif body is None and status == 200:
            body = health(lane)
        return headless.HealthOutcome(
            lane=lane, origin=origin, result=result or ("ok" if status == 200 else "x"),
            http_status=status, error=error, health=body,
        )

    def check(self, routes, lane, at, **kwargs):
        return fb.assess(routes[lane], self.outcome(lane, **kwargs), at)

    def work(self, target="either", caps=("repo",), revision=None):
        return fb.Work(REQUEST, target=target, capabilities=frozenset(caps), revision=revision)


class FallbackPolicyTests(PolicyFixture, unittest.TestCase):
    def setUp(self):
        require("Route", "Work", "assess", "lane_status", "choose")
        self.r = self.routes()

    def choose(self, mac, linux, now, work=None, routes=None, **kwargs):
        checks = {"mac": list(mac), "linux": list(linux)}
        return fb.choose(work or self.work(), routes or self.r, checks, now, **kwargs)

    def test_two_bounded_mac_availability_failures_choose_fresh_linux_for_portable_work(self):
        mac = [self.check(self.r, "mac", 100, error="connect"), self.check(self.r, "mac", 105, error="timeout")]
        linux = [self.check(self.r, "linux", 104)]
        self.assertEqual(fb.lane_status(mac, 106), "unreachable")
        decision = self.choose(mac, linux, 106)
        self.assertEqual(decision.lane, "linux")
        self.assertEqual(decision.origin, LINUX_ORIGIN)
        self.assertTrue(decision.fallback)
        self.assertIn("mac_unreachable", decision.reason)
        self.assertEqual(decision.request_id, REQUEST)

    def test_dns_and_gateway_statuses_are_availability_signals(self):
        for kwargs in ({"error": "dns"}, {"status": 502}, {"status": 503}, {"status": 504}):
            with self.subTest(**kwargs):
                self.assertEqual(self.check(self.r, "mac", 100, **kwargs).kind, "unavailable")

    def test_one_mac_failure_leaves_mac_degraded_and_nothing_is_chosen(self):
        mac = [self.check(self.r, "mac", 100), self.check(self.r, "mac", 105, error="connect")]
        linux = [self.check(self.r, "linux", 105)]
        self.assertEqual(fb.lane_status(mac, 106), "degraded")
        decision = self.choose(mac, linux, 106)
        self.assertIsNone(decision.lane)
        self.assertFalse(decision.fallback)
        self.assertIn("mac_degraded", decision.reason)

    def test_failures_more_than_ten_seconds_apart_are_not_two_bounded_attempts(self):
        mac = [self.check(self.r, "mac", 100, error="connect"), self.check(self.r, "mac", 111, error="connect")]
        self.assertEqual(fb.lane_status(mac, 112), "degraded")
        self.assertIsNone(self.choose(mac, [self.check(self.r, "linux", 111)], 112).lane)

    def test_expired_mac_failures_do_not_permit_fallback(self):
        mac = [self.check(self.r, "mac", 50, error="connect"), self.check(self.r, "mac", 55, error="connect")]
        self.assertEqual(fb.lane_status(mac, 106), "unknown")
        decision = self.choose(mac, [self.check(self.r, "linux", 105)], 106)
        self.assertIsNone(decision.lane)
        self.assertIn("mac_unknown", decision.reason)

    def test_mac_auth_rejection_fails_closed_even_with_healthy_linux(self):
        for status in (401, 403):
            with self.subTest(status=status):
                mac = [
                    self.check(self.r, "mac", 100, error="connect"),
                    self.check(self.r, "mac", 105, status=status, body={"error": "unauthorized"}),
                ]
                self.assertEqual(fb.lane_status(mac, 106), "rejected")
                decision = self.choose(mac, [self.check(self.r, "linux", 105)], 106)
                self.assertIsNone(decision.lane)
                self.assertIn("mac_rejected", decision.reason)
                self.assertIn("auth", decision.reason)

    def test_wrong_lane_or_identity_fails_closed(self):
        cases = {
            "409": {"status": 409, "body": {"error": "lane mismatch"}},
            "other lane": {"body": health("linux")},
            "other mode": {"body": health("mac", mode="fixture")},
            "other origin": {"origin": "http://127.0.0.1:49999"},
            "bad schema": {"body": {"ok": True, "lane": "mac"}},
            "not ok": {"body": health("mac", ok=False)},
        }
        linux = [self.check(self.r, "linux", 105)]
        for name, kwargs in cases.items():
            with self.subTest(name):
                mac = [self.check(self.r, "mac", 100, error="connect"), self.check(self.r, "mac", 105, **kwargs)]
                self.assertEqual(mac[-1].kind, "rejected")
                self.assertIsNone(self.choose(mac, linux, 106).lane)

    def test_tls_redirect_and_unsupported_protocol_fail_closed(self):
        linux = [self.check(self.r, "linux", 105)]
        for name, kwargs in {
            "tls": {"error": "tls"},
            "redirect": {"status": 307, "body": None},
            "protocol": {"body": health("mac", protocol=2)},
            "unexpected": {"status": 500, "body": None},
        }.items():
            with self.subTest(name):
                mac = [self.check(self.r, "mac", 100, error="connect"), self.check(self.r, "mac", 105, **kwargs)]
                self.assertEqual(mac[-1].kind, "rejected")
                self.assertIn(name if name != "unexpected" else "status", mac[-1].reason)
                decision = self.choose(mac, linux, 106)
                self.assertIsNone(decision.lane)
                self.assertFalse(decision.fallback)

    def test_tls_failure_from_the_real_client_is_typed_as_tls_not_availability(self):
        class Plain(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                self.send_response(200)
                self.end_headers()

        server = ThreadingHTTPServer(("127.0.0.1", 0), Plain)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        origin = f"https://127.0.0.1:{server.server_port}"
        outcome = headless.probe("mac", origin, "x" * 43, timeout=3)
        self.assertEqual(outcome.error, "tls")
        self.assertIsNone(outcome.http_status)
        route = fb.Route("mac", origin, "fixture/mac-bearer")
        self.assertEqual(fb.assess(route, outcome, 100).kind, "rejected")

    def test_refused_connection_from_the_real_client_is_an_availability_signal(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
        port = server.server_port
        server.server_close()
        outcome = headless.probe("mac", f"http://127.0.0.1:{port}", "x" * 43, timeout=3)
        self.assertEqual(outcome.error, "connect")
        route = fb.Route("mac", f"http://127.0.0.1:{port}", "fixture/mac-bearer")
        self.assertEqual(fb.assess(route, outcome, 100).kind, "unavailable")

    def test_unconfigured_or_unverified_mac_is_not_failover_eligibility(self):
        linux = [self.check(self.r, "linux", 105)]
        decision = self.choose([], linux, 106, routes=self.routes(mac=False))
        self.assertIsNone(decision.lane)
        self.assertIn("mac_unconfigured", decision.reason)
        unverified = fb.Route("mac", "http://localhost:41001", "fixture/mac-bearer")
        outcome = headless.HealthOutcome("mac", "http://localhost:41001", "offline", None, "connect", None)
        self.assertEqual(fb.assess(unverified, outcome, 100).kind, "rejected")

    def test_shared_origin_or_credential_reference_is_misconfigured(self):
        for linux in (
            fb.Route("linux", MAC_ORIGIN, "fixture/linux-bearer", capabilities=frozenset({"repo"})),
            fb.Route("linux", LINUX_ORIGIN, "fixture/mac-bearer", capabilities=frozenset({"repo"})),
        ):
            with self.subTest(linux=linux):
                routes = {"mac": self.r["mac"], "linux": linux}
                mac = [self.check(self.r, "mac", 100, error="connect"), self.check(self.r, "mac", 105, error="connect")]
                decision = self.choose(mac, [self.check(self.r, "linux", 105)], 106, routes=routes)
                self.assertIsNone(decision.lane)
                self.assertIn("misconfigured", decision.reason)

    def test_stale_or_missing_linux_health_blocks_fallback(self):
        mac = [self.check(self.r, "mac", 100, error="connect"), self.check(self.r, "mac", 105, error="connect")]
        for linux in ([], [self.check(self.r, "linux", 60)]):
            with self.subTest(linux=linux):
                decision = self.choose(mac, linux, 106)
                self.assertIsNone(decision.lane)
                self.assertIn("linux_unknown", decision.reason)

    def test_linux_needs_declared_capabilities_and_a_matching_pinned_revision(self):
        mac = [self.check(self.r, "mac", 100, error="connect"), self.check(self.r, "mac", 105, error="connect")]
        linux = [self.check(self.r, "linux", 105)]
        decision = self.choose(mac, linux, 106, work=self.work(caps=("repo", "xcode")))
        self.assertIsNone(decision.lane)
        self.assertIn("linux_ineligible", decision.reason)
        pin = "a" * 40
        decision = self.choose(mac, linux, 106, work=self.work(revision=pin))
        self.assertIsNone(decision.lane)
        self.assertIn("revision", decision.reason)
        pinned = [self.check(self.r, "linux", 105, body=health("linux", revision=pin))]
        self.assertEqual(self.choose(mac, pinned, 106, work=self.work(revision=pin)).lane, "linux")

    def test_explicit_mac_request_never_moves_to_linux(self):
        mac = [self.check(self.r, "mac", 100, error="connect"), self.check(self.r, "mac", 105, error="connect")]
        linux = [self.check(self.r, "linux", 105)]
        for target in ("mac", "unknown", "device", ""):
            with self.subTest(target=target):
                decision = self.choose(mac, linux, 106, work=self.work(target=target))
                self.assertIsNone(decision.lane)
                self.assertIn("mac_unreachable", decision.reason)
        healthy = [self.check(self.r, "mac", 105)]
        decision = self.choose(healthy, linux, 106, work=self.work(target="mac"))
        self.assertEqual((decision.lane, decision.fallback), ("mac", False))

    def test_explicit_linux_request_is_independent_of_mac_health(self):
        linux = [self.check(self.r, "linux", 105)]
        for mac in (
            [self.check(self.r, "mac", 105)],
            [self.check(self.r, "mac", 105, status=401, body=None)],
            [],
        ):
            with self.subTest(mac=mac):
                decision = self.choose(mac, linux, 106, work=self.work(target="linux"))
                self.assertEqual(decision.lane, "linux")
                self.assertFalse(decision.fallback)
                self.assertIn("explicit_linux", decision.reason)
        decision = self.choose([], [self.check(self.r, "linux", 60)], 106, work=self.work(target="linux"))
        self.assertIsNone(decision.lane)

    def test_healthy_mac_is_preferred_for_portable_work(self):
        decision = self.choose([self.check(self.r, "mac", 105)], [self.check(self.r, "linux", 105)], 106)
        self.assertEqual((decision.lane, decision.origin, decision.fallback), ("mac", MAC_ORIGIN, False))
        self.assertIn("mac_preferred", decision.reason)

    def test_already_dispatched_work_keeps_its_first_lane(self):
        mac = [self.check(self.r, "mac", 100, error="connect"), self.check(self.r, "mac", 105, error="connect")]
        linux = [self.check(self.r, "linux", 105)]
        decision = self.choose(mac, linux, 106, bound=Bound("mac", MAC_ORIGIN))
        self.assertEqual((decision.lane, decision.origin, decision.fallback), ("mac", MAC_ORIGIN, False))
        self.assertIn("bound_to_first_lane", decision.reason)

    def test_receipt_names_destination_and_reason_without_credentials(self):
        mac = [self.check(self.r, "mac", 100, error="connect"), self.check(self.r, "mac", 105, error="connect")]
        receipt = self.choose(mac, [self.check(self.r, "linux", 105)], 106).receipt()
        self.assertEqual(set(receipt), {"request_id", "lane", "origin", "reason", "fallback"})
        self.assertNotIn("bearer", repr(receipt))

    def test_request_id_must_be_a_canonical_uuid(self):
        with self.assertRaises(ValueError):
            fb.choose(fb.Work("not-a-uuid"), self.r, {"mac": [], "linux": []}, 100)

    def test_policy_has_no_network_or_send_code(self):
        with open(fb.__file__, encoding="utf-8") as stream:
            imports = [line for line in stream if line.startswith(("import ", "from "))]
        for name in ("socket", "urllib", "http", "ssl", "requests", "subprocess"):
            self.assertFalse([line for line in imports if name in line], name)


if __name__ == "__main__":
    unittest.main()
