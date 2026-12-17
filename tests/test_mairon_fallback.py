"""Tests for scripts/mairon_fallback.py: caller-side Linux fallback.

Offline only. Policy tests use typed health outcomes and fake timestamps.
Binding and failback tests use in-process loopback fixture listeners on
OS-picked ports, temporary state, generated fixture-only bearers and a
recording stub engine. Nothing reaches a live host, provider or ledger.
"""

import collections
import io
import json
import os
import secrets
import stat
import subprocess
import tempfile
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import sys

from scripts import mairon_headless as headless
from scripts.mairon_orchestrator import Orchestrator, create_handler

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

    def test_malformed_http_answer_is_rejected_not_availability(self):
        import socketserver

        class Garbage(socketserver.BaseRequestHandler):
            def handle(self):
                self.request.recv(65536)
                self.request.sendall(b"NOT-HTTP garbage\r\n\r\n")

        server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Garbage)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        origin = f"http://127.0.0.1:{server.server_address[1]}"
        outcome = headless.probe("mac", origin, "x" * 43, timeout=3)
        self.assertEqual(outcome.error, "protocol")
        route = fb.Route("mac", origin, "fixture/mac-bearer")
        self.assertEqual(fb.assess(route, outcome, 100).kind, "rejected")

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



# Two in-process loopback fixture lanes ---------------------------------------


class Crash(BaseException):
    """Simulated caller crash; not an Exception, so nothing may swallow it."""


class FixtureLane:
    """A real orchestrator handler for one lane on an OS-picked loopback port.

    The engine is a recording stub. `drop` makes the next send lose its reply:
    "after" processes the send and closes without answering; "before" closes
    without processing it.
    """

    def __init__(self, test, lane, root):
        self.lane = lane
        self.root = root / lane
        (self.root / "repo").mkdir(parents=True)
        self.token = secrets.token_urlsafe(32)
        self.bearer = self.root / "bearer"
        self.bearer.write_text(self.token + "\n")
        self.bearer.chmod(0o600)
        engine = self.root / "engine"
        engine.write_text("#!/bin/sh\nexit 97\n")
        engine.chmod(0o700)
        self.turns = []
        self.unexpected = []
        self.hits = []
        self.drop = None
        self.server = None
        self.orchestrator = Orchestrator(self.bearer, lane, self.root / "repo", engine, self.stub)
        self.port = None
        self.start()
        test.addCleanup(self.stop)

    @property
    def origin(self):
        return f"http://127.0.0.1:{self.port}"

    def route(self, **kwargs):
        kwargs.setdefault("capabilities", frozenset({"repo"}))
        return fb.Route(self.lane, self.origin, str(self.bearer), **kwargs)

    def stub(self, command, **kwargs):
        args = list(command[1:])
        if args[:2] == ["login", "status"] or args[:2] == ["exec", "--help"]:
            return subprocess.CompletedProcess(command, 0, "", "")
        if args[:1] == ["exec"] and "-o" in args:
            prompt = kwargs.get("input") or ""
            self.turns.append(prompt)
            Path(args[args.index("-o") + 1]).write_text("synthetic reply: " + prompt)
            frame = json.dumps({"type": "thread.started", "thread_id": str(uuid.uuid4())})
            return subprocess.CompletedProcess(command, 0, frame + "\n", "")
        self.unexpected.append(args)
        raise OSError("stub refuses an unexpected command")

    def start(self, port=0):
        fixture = self
        base = create_handler(self.orchestrator)

        class Handler(base):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0") or 0)
                raw = self.rfile.read(length)
                try:
                    body = json.loads(raw)
                except ValueError:
                    body = {}
                body = body if isinstance(body, dict) else {}
                self.op = body.get("op")
                fixture.hits.append((self.path, self.op, body.get("id")))
                if self.op == "send" and fixture.drop == "before":
                    fixture.drop = None
                    self.close_connection = True
                    return None
                self.rfile = io.BytesIO(raw)
                return super().do_POST()

            def respond(self, status, value):
                if self.op == "send" and fixture.drop == "after":
                    fixture.drop = None
                    self.close_connection = True
                    return None
                return super().respond(status, value)

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        server, self.server = self.server, None
        if server is not None:
            server.shutdown()
            server.server_close()
            self.thread.join(5)

    def restart(self):
        self.start(self.port)

    def sends(self, identifier=None):
        return [h for h in self.hits if h[1] == "send" and identifier in (None, h[2])]

    def touched(self, identifier):
        return [h for h in self.hits if h[2] == identifier]


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class TwoLaneFixture(PolicyFixture):
    def setUp(self):
        require("Route", "Work", "Dispatcher", "BindingStore")
        self.tmp = tempfile.TemporaryDirectory(prefix="mairon-fallback-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.mac = FixtureLane(self, "mac", self.root)
        self.linux = FixtureLane(self, "linux", self.root)
        self.store_dir = self.root / "caller"
        self.clock = Clock()
        self.addCleanup(self.assert_fixture_only)

    def assert_fixture_only(self):
        for lane in (self.mac, self.linux):
            self.assertEqual(lane.unexpected, [])
            self.assertEqual({path for path, _op, _id in lane.hits} - {"/v1/chat"}, set())
            self.assertRegex(lane.origin, r"^http://127\.0\.0\.1:\d+$")

    def caller(self, transport=None):
        """A fresh caller process: new in-memory state, same durable store."""
        routes = {"mac": self.mac.route(), "linux": self.linux.route()}
        return fb.Dispatcher(
            routes, fb.BindingStore(self.store_dir), transport or headless.loopback_transport,
            headless.route_prober, self.clock,
        )

    def probe(self, caller, *lanes, gap=1):
        for lane in lanes:
            caller.probe(lane)
            self.clock.advance(gap)

    def mac_down(self, caller):
        self.mac.stop()
        self.probe(caller, "mac", "mac", "linux")

    def portable(self, target="either"):
        return fb.Work(str(uuid.uuid4()), target=target, capabilities=frozenset({"repo"}))

    def reconcile_until(self, caller, identifier, state="replied", seconds=10):
        deadline = time.monotonic() + seconds
        while True:
            receipt = caller.reconcile(identifier)
            if receipt.get("remote_state") == state or time.monotonic() > deadline:
                return receipt
            time.sleep(0.05)


class DispatchBindingTests(TwoLaneFixture, unittest.TestCase):
    def test_dropped_mac_reply_never_reaches_linux_before_or_after_restart(self):
        caller = self.caller()
        self.probe(caller, "mac", "linux")
        work, text = self.portable(), "synthetic portable check one"
        self.mac.drop = "after"
        receipt = caller.dispatch(work, text)
        self.assertEqual((receipt["lane"], receipt["state"]), ("mac", "uncertain"))
        self.assertTrue(receipt["sent"])

        self.mac_down(caller)
        again = caller.dispatch(work, text)
        self.assertEqual((again["lane"], again["state"], again["sent"]), ("mac", "uncertain", False))

        caller = self.caller()  # caller restart
        self.probe(caller, "mac", "mac", "linux")
        again = caller.dispatch(work, text)
        self.assertEqual((again["lane"], again["sent"]), ("mac", False))
        self.assertIn("bound_to_first_lane", again["reason"])
        # Linux is selectable for fresh work, so zero sends is the binding.
        other = caller.dispatch(self.portable(), "synthetic portable check two")
        self.assertEqual((other["lane"], other["fallback"]), ("linux", True))
        self.assertEqual(self.linux.touched(work.request_id), [])
        self.assertFalse([t for t in self.linux.turns if text in t])

        self.mac.restart()
        self.probe(caller, "mac")
        result = self.reconcile_until(caller, work.request_id)
        self.assertEqual((result["lane"], result["remote_state"]), ("mac", "replied"))
        self.assertEqual(len(self.mac.sends(work.request_id)), 1)
        self.assertEqual(len([t for t in self.mac.turns if text in t]), 1)
        self.assertEqual(self.linux.touched(work.request_id), [])

    def test_crash_after_claim_before_socket_write_sends_nothing_after_restart(self):
        def crashing(route, body, **kwargs):
            if body.get("op") == "send":
                raise Crash()
            return headless.loopback_transport(route, body, **kwargs)

        caller = self.caller(crashing)
        self.probe(caller, "mac", "linux")
        work = self.portable()
        with self.assertRaises(Crash):
            caller.dispatch(work, "synthetic crash check")
        binding = fb.BindingStore(self.store_dir).get(work.request_id)
        self.assertEqual((binding.lane, binding.state), ("mac", "dispatch_started"))
        self.assertEqual(self.mac.sends() + self.linux.sends(), [])

        caller = self.caller()
        self.mac_down(caller)
        again = caller.dispatch(work, "synthetic crash check")
        self.assertEqual((again["lane"], again["sent"]), ("mac", False))
        self.mac.restart()
        result = caller.reconcile(work.request_id)
        self.assertEqual((result["lane"], result["state"], result["http_status"]), ("mac", "uncertain", 404))
        self.assertIn("owner_decision_required", result["reason"])
        self.assertEqual(self.mac.sends() + self.linux.sends(), [])
        self.assertEqual([h[1] for h in self.mac.touched(work.request_id)], ["status"])
        self.assertEqual(self.linux.touched(work.request_id), [])

    def test_same_uuid_concurrent_claims_have_exactly_one_winner(self):
        work, text = self.portable(), "synthetic concurrent check"
        callers = [self.caller() for _ in range(8)]
        for caller in callers:
            self.probe(caller, "mac", "linux", gap=0)
        barrier = threading.Barrier(len(callers))
        receipts = []

        def run(caller):
            barrier.wait()
            receipts.append(caller.dispatch(work, text))

        threads = [threading.Thread(target=run, args=(c,)) for c in callers]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(len(receipts), len(callers))
        self.assertEqual(sum(r["sent"] for r in receipts), 1)
        self.assertEqual({r["lane"] for r in receipts}, {"mac"})
        self.assertEqual(len(self.mac.sends(work.request_id)), 1)
        self.assertEqual(self.linux.touched(work.request_id), [])

        store = fb.BindingStore(self.store_dir)
        identifier = str(uuid.uuid4())
        results = []
        barrier = threading.Barrier(2)

        def claim(lane, origin):
            barrier.wait()
            results.append(store.claim(identifier, lane, origin, "test", False, 1.0))

        threads = [
            threading.Thread(target=claim, args=("mac", self.mac.origin)),
            threading.Thread(target=claim, args=("linux", self.linux.origin)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(sorted(created for _b, created in results), [False, True])
        self.assertEqual(len({b.lane for b, _c in results}), 1)

    def test_remote_404_after_uncertain_send_does_not_permit_another_host(self):
        caller = self.caller()
        self.probe(caller, "mac", "linux")
        work = self.portable()
        self.mac.drop = "before"
        receipt = caller.dispatch(work, "synthetic lost send")
        self.assertEqual((receipt["lane"], receipt["state"]), ("mac", "uncertain"))
        result = caller.reconcile(work.request_id)
        self.assertEqual((result["state"], result["http_status"]), ("uncertain", 404))
        self.assertIn("owner_decision_required", result["reason"])
        caller = self.caller()
        self.mac_down(caller)
        again = caller.dispatch(work, "synthetic lost send")
        self.assertEqual((again["lane"], again["sent"]), ("mac", False))
        self.assertEqual(self.linux.touched(work.request_id), [])
        self.assertEqual(self.mac.turns, [])

    def test_busy_lane_after_selection_is_reported_and_never_redispatched(self):
        self.mac.orchestrator.ledger.mark_unavailable("mac", "synthetic quota")
        caller = self.caller()
        self.probe(caller, "mac", "linux")  # health is process proof only
        work = self.portable()
        receipt = caller.dispatch(work, "synthetic busy check")
        self.assertEqual((receipt["lane"], receipt["http_status"]), ("mac", 503))
        self.assertEqual(receipt["state"], "uncertain")
        caller = self.caller()
        self.mac_down(caller)
        again = caller.dispatch(work, "synthetic busy check")
        self.assertEqual((again["lane"], again["sent"]), ("mac", False))
        self.assertEqual(self.linux.touched(work.request_id), [])
        self.assertEqual(len(self.mac.sends(work.request_id)), 1)

    def test_explicit_mac_request_when_unavailable_is_neither_claimed_nor_sent(self):
        caller = self.caller()
        self.mac_down(caller)
        work = self.portable(target="mac")
        receipt = caller.dispatch(work, "synthetic mac-only check")
        self.assertIsNone(receipt["lane"])
        self.assertFalse(receipt["sent"])
        self.assertIn("mac_unreachable", receipt["reason"])
        self.assertIsNone(fb.BindingStore(self.store_dir).get(work.request_id))
        self.assertEqual(self.linux.sends(), [])
        # Before any claim a retry may re-evaluate health.
        self.mac.restart()
        self.probe(caller, "mac")
        receipt = caller.dispatch(work, "synthetic mac-only check")
        self.assertEqual((receipt["lane"], receipt["sent"], receipt["state"]), ("mac", True, "accepted"))
        self.assertEqual(self.linux.sends(), [])

    def test_linux_acceptance_with_dropped_response_stays_on_linux_after_mac_recovers(self):
        caller = self.caller()
        self.probe(caller, "linux")
        self.mac_down(caller)
        work, text = self.portable(), "synthetic linux fallback check"
        self.linux.drop = "after"
        receipt = caller.dispatch(work, text)
        self.assertEqual((receipt["lane"], receipt["state"], receipt["fallback"]), ("linux", "uncertain", True))
        self.assertIn("linux_fallback", receipt["reason"])
        self.mac.restart()
        caller = self.caller()
        self.probe(caller, "mac", "linux")
        again = caller.dispatch(work, text)
        self.assertEqual((again["lane"], again["sent"]), ("linux", False))
        result = self.reconcile_until(caller, work.request_id)
        self.assertEqual((result["lane"], result["remote_state"]), ("linux", "replied"))
        self.assertEqual(self.mac.touched(work.request_id), [])
        self.assertEqual(len(self.linux.sends(work.request_id)), 1)

    def test_routing_receipts_hold_no_body_reply_or_bearer(self):
        caller = self.caller()
        self.probe(caller, "mac", "linux")
        text = "synthetic private body " + secrets.token_hex(8)
        work = self.portable()
        caller.dispatch(work, text)
        result = self.reconcile_until(caller, work.request_id)
        self.assertEqual(result["remote_state"], "replied")
        files = [p for p in self.store_dir.iterdir() if p.is_file()]
        self.assertTrue(files)
        for path in files:
            content = path.read_text()
            for secret in (text, self.mac.token, self.linux.token, "synthetic reply"):
                self.assertNotIn(secret, content)
                self.assertNotIn(secret, json.dumps(result))
        record = json.loads((self.store_dir / f"{work.request_id}.json").read_text())
        self.assertLessEqual(set(record), set(fb.BINDING_FIELDS))

    def test_store_is_owner_only_and_refuses_shared_permissions(self):
        store = fb.BindingStore(self.store_dir)
        binding, created = store.claim(str(uuid.uuid4()), "mac", self.mac.origin, "test", False, 1.0)
        self.assertTrue(created)
        self.assertEqual(stat.S_IMODE(self.store_dir.stat().st_mode), 0o700)
        path = self.store_dir / f"{binding.request_id}.json"
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        os.chmod(self.store_dir, 0o750)
        with self.assertRaises(fb.StoreError):
            fb.BindingStore(self.store_dir)
        os.chmod(self.store_dir, 0o700)
        with self.assertRaises(ValueError):
            store.claim("../escape", "mac", self.mac.origin, "test", False, 1.0)

    def test_live_routes_are_advisory_only_and_never_sent_to(self):
        calls = []

        def recording(route, body, **kwargs):
            calls.append(body)
            raise AssertionError("no transport call is allowed")

        live = fb.Route("mac", "https://mac-mini.tail1234.ts.net", str(self.mac.bearer),
                        capabilities=frozenset({"repo"}))
        routes = {"mac": live, "linux": self.linux.route()}
        outcome = headless.HealthOutcome("mac", live.origin, "ok", 200, None, health("mac"))
        caller = fb.Dispatcher(routes, fb.BindingStore(self.store_dir), recording,
                               lambda route: outcome, self.clock)
        caller.probe("mac")
        work = self.portable()
        receipt = caller.dispatch(work, "synthetic advisory check")
        self.assertEqual((receipt["lane"], receipt["sent"]), ("mac", False))
        self.assertIn("advisory", receipt["reason"])
        self.assertEqual(calls, [])
        self.assertIsNone(fb.BindingStore(self.store_dir).get(work.request_id))
        with self.assertRaises(headless.UsageError):
            headless.loopback_transport(live, {"op": "status", "lane": "mac", "id": work.request_id})



class FailbackTests(TwoLaneFixture, unittest.TestCase):
    def setUp(self):
        require("Failback")
        super().setUp()
        self.r = self.routes()

    def failback_choose(self, mac, linux, now, failback):
        for check in mac:
            failback.observe(check)
        return fb.choose(self.work(), self.r, {"mac": mac, "linux": linux}, now, failback=failback)

    def test_mac_is_preferred_again_only_after_two_successes_fifteen_seconds_apart(self):
        failback = fb.Failback(active=True)
        linux = lambda at: [self.check(self.r, "linux", at)]
        mac = [self.check(self.r, "mac", 100)]
        decision = self.failback_choose(mac, linux(100), 101, failback)
        self.assertEqual((decision.lane, decision.reason), ("linux", "linux_fallback:mac_recovering"))
        mac.append(self.check(self.r, "mac", 110))
        failback.observe(mac[-1])
        decision = fb.choose(self.work(), self.r, {"mac": mac, "linux": linux(110)}, 111, failback=failback)
        self.assertEqual(decision.lane, "linux")
        mac.append(self.check(self.r, "mac", 115))
        failback.observe(mac[-1])
        decision = fb.choose(self.work(), self.r, {"mac": mac, "linux": linux(115)}, 116, failback=failback)
        self.assertEqual((decision.lane, decision.reason, decision.fallback), ("mac", "mac_recovered", False))

    def test_any_failure_resets_the_success_streak(self):
        failback = fb.Failback(active=True)
        sequence = [(100, {}), (108, {"error": "connect"}), (116, {}), (125, {})]
        mac = []
        for at, kwargs in sequence:
            mac.append(self.check(self.r, "mac", at, **kwargs))
            failback.observe(mac[-1])
        linux = [self.check(self.r, "linux", 125)]
        self.assertFalse(failback.recovered(126))
        self.assertEqual(fb.choose(self.work(), self.r, {"mac": mac, "linux": linux}, 126, failback=failback).lane, "linux")
        mac.append(self.check(self.r, "mac", 131))
        failback.observe(mac[-1])
        self.assertTrue(failback.recovered(132))
        self.assertEqual(fb.choose(self.work(), self.r, {"mac": mac, "linux": linux}, 132, failback=failback).lane, "mac")
        failback.observe(self.check(self.r, "mac", 133, status=503, body=None))
        self.assertFalse(failback.recovered(134))

    def test_expired_recovery_probe_does_not_fail_back(self):
        failback = fb.Failback(active=True)
        mac = [self.check(self.r, "mac", 100), self.check(self.r, "mac", 116)]
        for check in mac:
            failback.observe(check)
        self.assertTrue(failback.recovered(140))
        self.assertFalse(failback.recovered(147))
        decision = fb.choose(self.work(), self.r, {"mac": mac, "linux": [self.check(self.r, "linux", 146)]}, 147,
                             failback=failback)
        self.assertNotEqual(decision.lane, "mac")

    def test_unsafe_probe_result_gets_no_new_dispatch_during_failback(self):
        failback = fb.Failback(active=True)
        mac = [self.check(self.r, "mac", 100, status=401, body=None)]
        failback.observe(mac[-1])
        decision = fb.choose(self.work(), self.r, {"mac": mac, "linux": [self.check(self.r, "linux", 100)]}, 101,
                             failback=failback)
        self.assertIsNone(decision.lane)
        self.assertIn("mac_rejected", decision.reason)
        mac = [self.check(self.r, "mac", 100)]
        bad_linux = [self.check(self.r, "linux", 100, body=health("mac"))]
        decision = fb.choose(self.work(), self.r, {"mac": mac, "linux": bad_linux}, 101, failback=fb.Failback(active=True))
        self.assertIsNone(decision.lane)
        self.assertIn("linux_rejected", decision.reason)

    def test_failback_sends_new_work_to_mac_while_linux_work_stays_on_linux(self):
        caller = self.caller()
        before = set(threading.enumerate())
        self.probe(caller, "linux")
        self.mac_down(caller)
        first = self.portable()
        receipt = caller.dispatch(first, "synthetic failback one")
        self.assertEqual((receipt["lane"], receipt["reason"]), ("linux", "linux_fallback:mac_unreachable"))

        self.mac.restart()
        self.probe(caller, "mac", "linux")
        second = self.portable()
        receipt = caller.dispatch(second, "synthetic failback two")
        self.assertEqual((receipt["lane"], receipt["reason"]), ("linux", "linux_fallback:mac_recovering"))

        self.clock.advance(15)
        self.probe(caller, "mac", "linux")
        third = self.portable()
        receipt = caller.dispatch(third, "synthetic failback three")
        self.assertEqual((receipt["lane"], receipt["reason"]), ("mac", "mac_recovered"))
        fourth = self.portable()
        receipt = caller.dispatch(fourth, "synthetic failback four")
        self.assertEqual((receipt["lane"], receipt["reason"]), ("mac", "mac_preferred"))

        for work in (first, second):
            result = self.reconcile_until(caller, work.request_id)
            self.assertEqual((result["lane"], result["remote_state"]), ("linux", "replied"))
            self.assertEqual(self.mac.touched(work.request_id), [])
        for work in (third, fourth):
            self.assertEqual(self.linux.touched(work.request_id), [])
        self.assertEqual({h[2] for h in self.linux.sends()}, {first.request_id, second.request_id})
        self.assertEqual({h[2] for h in self.mac.sends()}, {third.request_id, fourth.request_id})
        self.assertEqual(len(self.linux.sends()) + len(self.mac.sends()), 4)
        # No second poller: the caller starts no thread, and each status read is one request.
        started = [t for t in threading.enumerate() if t not in before]
        self.assertEqual(
            [t for t in started
             if getattr(getattr(t, "_target", None), "__module__", "").endswith("mairon_fallback")],
            [],
        )
        statuses = [h for h in self.linux.hits if h[1] == "status" and h[2] == first.request_id]
        caller.reconcile(first.request_id)
        self.assertEqual(len([h for h in self.linux.hits if h[1] == "status" and h[2] == first.request_id]),
                         len(statuses) + 1)

    def test_failback_state_survives_a_caller_restart(self):
        caller = self.caller()
        self.probe(caller, "linux")
        self.mac_down(caller)
        self.assertEqual(caller.dispatch(self.portable(), "synthetic restart one")["lane"], "linux")
        self.mac.restart()
        caller = self.caller()
        self.probe(caller, "mac", "linux")
        receipt = caller.dispatch(self.portable(), "synthetic restart two")
        self.assertEqual((receipt["lane"], receipt["reason"]), ("linux", "linux_fallback:mac_recovering"))
        self.assertEqual(self.mac.sends(), [])

    def test_chat_client_never_uses_the_work_queue(self):
        for module in (fb, headless):
            with open(module.__file__, encoding="utf-8") as stream:
                self.assertNotIn("/v1/work", stream.read())

    def test_dual_listener_fixture_smoke(self):
        script = Path(headless.__file__)
        result = subprocess.run(
            [sys.executable, str(script), "fallback-smoke"],
            env={"PATH": os.environ.get("PATH", os.defpath), "HOME": str(self.root)},
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual((receipt["command"], receipt["result"]), ("fallback-smoke", "ok"))
        self.assertEqual(receipt["policy_clock"], "simulated")
        decisions = [(d["step"], d["lane"], d["reason"], d["sent"]) for d in receipt["dispatches"]]
        self.assertEqual(decisions, [
            ("healthy_portable", "mac", "mac_preferred", True),
            ("mac_auth_rejected", None, "mac_rejected:auth_401", False),
            ("mac_reply_dropped", "mac", "mac_preferred;no_response", True),
            ("fallback_portable", "linux", "linux_fallback:mac_unreachable", True),
            ("pinned_mac_held", None, "mac_unreachable", False),
            ("uncertain_stays_on_mac", "mac", "bound_to_first_lane", False),
            ("after_caller_restart", "mac", "bound_to_first_lane", False),
            ("mac_recovering", "linux", "linux_fallback:mac_recovering", True),
            ("mac_recovered", "mac", "mac_recovered", True),
        ])
        self.assertEqual(receipt["stub_turn_calls"], {"mac": 3, "linux": 2})
        self.assertEqual(receipt["cross_route_sends"], 0)
        self.assertEqual(receipt["restarts"], {"caller": 1, "mac": 1})
        reconciled = {r["step"]: (r["lane"], r["remote_state"]) for r in receipt["reconciles"]}
        self.assertEqual(reconciled["dropped_reply_on_mac"], ("mac", "replied"))
        self.assertEqual(reconciled["linux_work_after_failback"], ("linux", "replied"))
        for pid in receipt["children"]:
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)
        self.assertNotIn("Bearer", result.stdout + result.stderr)
        self.assertNotIn("synthetic", result.stdout)
        for probe in receipt["probes"]:
            self.assertLessEqual(probe["elapsed_ms"], 3500)


if __name__ == "__main__":
    unittest.main()
