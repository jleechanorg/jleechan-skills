import _socket
import socket
import sys
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from scripts.mairon_transport_fallback import (
    BridgeSample, FixtureRouter, SlackBinding, Transport, bridge_observation, choose_transport,
)


class OfflineTests(unittest.TestCase):
    def setUp(self):
        global _offline_tests
        _offline_tests += 1
        self.addCleanup(_leave_offline_boundary)


class NetworkBoundaryTests(OfflineTests):
    def test_external_destination_has_no_socket_path(self):
        for constructor in (socket.socket, _socket.socket):
            with self.subTest(constructor=constructor):
                with self.assertRaisesRegex(AssertionError, "Fixture network denied: socket.__new__"):
                    with constructor(socket.AF_INET, socket.SOCK_DGRAM) as transport:
                        transport.sendto(b"synthetic", ("192.0.2.1", 443))
        with self.assertRaisesRegex(AssertionError, "Fixture network denied: socket.getaddrinfo"):
            socket.getaddrinfo("slack.com", 443)


# CPython audits at socket creation, including _socket and descriptor wrapping.
# Existing descriptors also cannot be used via connect/sendto/sendmsg. The fixture
# owns no socket and cannot delegate networking to a child process.
_offline_tests = 0


def _leave_offline_boundary():
    global _offline_tests
    _offline_tests -= 1


def _deny_network(event, _args):
    if _offline_tests and (event.startswith("socket.") or event in {
        "subprocess.Popen", "os.system", "os.posix_spawn", "os.exec", "os.fork", "os.forkpty",
    }):
        raise AssertionError(f"Fixture network denied: {event}")


sys.addaudithook(_deny_network)


def sample(state, at=100):
    return BridgeSample(state, at, authenticated=True, exact_origin=True)


class BridgeHealthPolicyTests(OfflineTests):
    def test_explicit_bridge_failure_only(self):
        self.assertEqual(choose_transport([sample('unavailable')], 101), Transport.SLACK)
        for state in ('host_unreachable', 'unknown', 'slow_send', 'tls_error', 'redirect', 'auth_error'):
            self.assertIsNone(choose_transport([sample(state)], 101), state)
        self.assertIsNone(choose_transport([sample('unavailable')], 131))
        self.assertIsNone(choose_transport([sample('unavailable')], 99))
        self.assertIsNone(choose_transport([replace(sample('unavailable'), exact_origin=False)], 101))
        self.assertIsNone(choose_transport([replace(sample('unavailable'), authenticated=False)], 101))

    def test_route_loss_is_suggestion_not_a_send(self):
        samples = [sample('ready', 87), sample('route_unreachable', 91), sample('route_unreachable')]
        self.assertEqual(bridge_observation(samples, 101), 'bridge_route_unreachable')
        self.assertEqual(bridge_observation(samples[-2:], 101), 'unknown')
        self.assertEqual(bridge_observation(samples, 130), 'unknown')
        self.assertIsNone(choose_transport(samples, 101))

    def test_recovery_requires_two_fresh_spaced_successes(self):
        self.assertIsNone(choose_transport([sample('ready')], 101, recovering=True))
        self.assertIsNone(choose_transport([sample('ready', 90), sample('ready')], 101, recovering=True))
        self.assertEqual(choose_transport([sample('ready', 85), sample('ready')], 101, recovering=True), Transport.IMESSAGE)
        self.assertIsNone(choose_transport([sample('ready', 82), sample('tls_error', 90), sample('ready')], 101, recovering=True))


class SlackBindingTests(OfflineTests):
    def test_only_exact_approved_fixture_binding(self):
        self.assertTrue(SlackBinding().valid())
        for field, value in {
            'workspace': 'other', 'bot': 'other', 'channel': 'other', 'token_type': 'user',
            'scopes': frozenset({'chat:write.public'}), 'member': None, 'active': False,
            'audience': 'public', 'content_class': 'private_chat', 'identity_verified': False,
            'revoked': True, 'expires_at': 100,
        }.items():
            self.assertFalse(replace(SlackBinding(), **{field: value}).valid(101), field)


class TransportClaimTests(OfflineTests):
    def setUp(self):
        super().setUp()
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.state = Path(td.name)
        self.calls = []

    def send(self, receipt):
        self.assertEqual(FixtureRouter(self.state).status(receipt.request_id), receipt)
        self.calls.append(receipt.transport)
        raise TimeoutError('simulated lost acknowledgment')

    def test_uncertainty_pins_both_transports_across_restart(self):
        for state, transport in [('ready', Transport.IMESSAGE), ('unavailable', Transport.SLACK)]:
            rid = str(uuid.uuid4())
            router = FixtureRouter(self.state)
            claim = router.dispatch(rid, [sample(state)], 101, SlackBinding(), self.send, eligible=True)
            self.assertEqual(claim.transport, transport)
            self.assertEqual(FixtureRouter(self.state).dispatch(
                rid, [sample('ready')], 101, SlackBinding(), self.send, eligible=True), claim)
        self.assertEqual(self.calls, [Transport.IMESSAGE, Transport.SLACK])

    def test_one_atomic_claim_and_no_live_or_unclassified_dispatch(self):
        rid = str(uuid.uuid4())
        self.assertIsNone(FixtureRouter(self.state).dispatch(rid, [sample('unavailable')], 101,
                          SlackBinding(), self.send, eligible=True, fixture=False))
        self.assertIsNone(FixtureRouter(self.state).dispatch(rid, [sample('unavailable')], 101,
                          SlackBinding(), self.send, eligible=False))
        self.assertIsNone(FixtureRouter(self.state).dispatch(rid, [sample('unavailable')], 101,
                          replace(SlackBinding(), channel='unknown'), self.send, eligible=True))
        def attempt(_):
            return FixtureRouter(self.state).dispatch(rid, [sample('unavailable')], 101,
                             SlackBinding(), self.send, eligible=True)
        with ThreadPoolExecutor(4) as pool:
            receipts = list(pool.map(attempt, range(4)))
        self.assertEqual(len(set(receipts)), 1)
        self.assertEqual(self.calls, [Transport.SLACK])

    def test_crash_after_claim_before_transport_does_not_retry(self):
        rid = str(uuid.uuid4())
        def crash(_):
            raise SystemExit('simulated worker stops before write')
        with self.assertRaises(SystemExit):
            FixtureRouter(self.state).dispatch(rid, [sample('unavailable')], 101, SlackBinding(), crash, eligible=True)
        receipt = FixtureRouter(self.state).dispatch(rid, [sample('ready')], 101, SlackBinding(), self.send, eligible=True)
        self.assertEqual(receipt.transport, Transport.SLACK)
        self.assertEqual(self.calls, [])
