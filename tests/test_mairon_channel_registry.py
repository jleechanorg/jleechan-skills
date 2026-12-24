"""Fixture-only registry tests. Synthetic workspace/channel IDs; no network."""
import ast
import socket
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from scripts.mairon_channel_registry import (
    AttachmentClass, AttachmentPolicy, Direction, HoldReason, Observation, Provenance,
    Purpose, Registry, RegistryError, RouteEntry, RouteState, SenderBinding,
)

NOW = 1_000_000.0
LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def _host(address):
    return address[0] if isinstance(address, tuple) else address


class OfflineTestCase(unittest.TestCase):
    """Deny any non-loopback connect or name lookup for the duration of each test."""

    def setUp(self):
        self.external_calls = []
        real_getaddrinfo = socket.getaddrinfo

        def guarded_getaddrinfo(host, *args, **kwargs):
            if host not in LOOPBACK:
                self.external_calls.append(("getaddrinfo", host))
                raise AssertionError(f"Fixture network denied: getaddrinfo {host!r}")
            return real_getaddrinfo(host, *args, **kwargs)

        def guarded(name):
            real = getattr(socket.socket, name)

            def method(sock, address, *args):
                if _host(address) not in LOOPBACK:
                    self.external_calls.append((name, _host(address)))
                    raise AssertionError(f"Fixture network denied: {name} {_host(address)!r}")
                return real(sock, address, *args)
            return method

        patches = [mock.patch.object(socket, "getaddrinfo", guarded_getaddrinfo)]
        patches += [mock.patch.object(socket.socket, name, guarded(name))
                    for name in ("connect", "connect_ex")]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)


def entry(**changes):
    base = RouteEntry(
        route_id="synthetic-bugs-cc",
        version=1,
        adapter="slack",
        workspace_id="T0SYNTH",
        conversation_id="C0BUGS",
        alias="#synthetic-bugs",
        direction=Direction.OUTBOUND_CC,
        purposes=frozenset({Purpose.BUG_CC}),
        audience="synthetic-team",
        content_classes=frozenset({"bug_report"}),
        attachments=AttachmentPolicy(
            classes=frozenset({AttachmentClass.IMAGE, AttachmentClass.VIDEO, AttachmentClass.FILE}),
            max_bytes=1_000_000, max_count=4, upload_authorized=True),
        sender=SenderBinding(bot_user_id="B0SYNTHBOT", credential_ref="secretref:synthetic-bot",
                             scopes=frozenset({"chat:write", "files:write"})),
        state=RouteState.ACTIVE,
        provenance=Provenance.OWNER_CONFIGURED,
        owner="synthetic-owner",
        verified_at=NOW - 60,
        enabled=True,
    )
    return replace(base, **changes)


def observed(**changes):
    base = Observation(
        workspace_id="T0SYNTH", conversation_id="C0BUGS", sender_bot_id="B0SYNTHBOT",
        sender_member=True, installation_verified=True, audience="synthetic-team",
        scopes=frozenset({"chat:write", "files:write"}), observed_at=NOW - 5)
    return replace(base, **changes)


class RegistryTests(OfflineTestCase):
    def test_valid_active_entry_authorizes_exact_route(self):
        registry = Registry([entry()])
        decision = registry.authorize("synthetic-bugs-cc", Purpose.BUG_CC, observed(), NOW,
                                      needs_attachments=True)
        self.assertTrue(decision.allowed, decision.reason)
        self.assertIsNone(decision.reason)
        self.assertEqual(decision.entry.conversation_id, "C0BUGS")

    def test_same_label_in_two_workspaces_is_distinct_and_alias_is_ambiguous(self):
        other = entry(route_id="synthetic-bugs-cc-2", workspace_id="T1SYNTH", conversation_id="C0BUGS")
        registry = Registry([entry(), other])
        self.assertEqual(registry.get("synthetic-bugs-cc").workspace_id, "T0SYNTH")
        self.assertEqual(registry.get("synthetic-bugs-cc-2").workspace_id, "T1SYNTH")
        with self.assertRaises(RegistryError):
            registry.resolve_alias("#synthetic-bugs")
        self.assertEqual(registry.resolve_alias("#synthetic-bugs", workspace_id="T1SYNTH").route_id,
                         "synthetic-bugs-cc-2")
        # The second workspace's entry is not usable against the first workspace's observation.
        decision = registry.authorize("synthetic-bugs-cc-2", Purpose.BUG_CC, observed(), NOW,
                                      needs_attachments=False)
        self.assertEqual(decision.reason, HoldReason.IDENTITY_MISMATCH)

    def test_alias_resolution_is_display_only_and_never_authorizes(self):
        registry = Registry([entry()])
        self.assertFalse(hasattr(registry, "authorize_alias"))
        decision = registry.authorize("#synthetic-bugs", Purpose.BUG_CC, observed(), NOW,
                                      needs_attachments=False)
        self.assertEqual(decision.reason, HoldReason.NOT_REGISTERED)

    def test_wrong_identity_or_membership_holds(self):
        registry = Registry([entry()])
        cases = {
            "workspace_id": ("T9SYNTH", HoldReason.IDENTITY_MISMATCH),
            "conversation_id": ("C0OTHER", HoldReason.IDENTITY_MISMATCH),
            "sender_bot_id": ("B0IMPOSTOR", HoldReason.IDENTITY_MISMATCH),
            "installation_verified": (False, HoldReason.IDENTITY_MISMATCH),
            "sender_member": (False, HoldReason.NOT_MEMBER),
        }
        for field, (value, reason) in cases.items():
            with self.subTest(field=field):
                decision = registry.authorize("synthetic-bugs-cc", Purpose.BUG_CC,
                                              observed(**{field: value}), NOW, needs_attachments=False)
                self.assertFalse(decision.allowed)
                self.assertEqual(decision.reason, reason)

    def test_changed_audience_or_scopes_holds(self):
        registry = Registry([entry()])
        for obs, reason in [
            (observed(audience="whole-workspace"), HoldReason.AUDIENCE_CHANGED),
            (observed(scopes=frozenset({"chat:write", "files:write", "chat:write.public"})),
             HoldReason.SCOPES_CHANGED),
            (observed(scopes=frozenset({"chat:write"})), HoldReason.SCOPES_CHANGED),
        ]:
            with self.subTest(reason=reason, obs=obs):
                decision = registry.authorize("synthetic-bugs-cc", Purpose.BUG_CC, obs, NOW,
                                              needs_attachments=False)
                self.assertEqual(decision.reason, reason)

    def test_stale_observation_or_verification_holds(self):
        registry = Registry([entry()])
        self.assertEqual(registry.authorize("synthetic-bugs-cc", Purpose.BUG_CC,
                                            observed(observed_at=NOW - 3600), NOW,
                                            needs_attachments=False).reason, HoldReason.STALE)
        self.assertEqual(registry.authorize("synthetic-bugs-cc", Purpose.BUG_CC,
                                            observed(observed_at=NOW + 60), NOW,
                                            needs_attachments=False).reason, HoldReason.STALE)
        stale = Registry([entry(verified_at=NOW - 8 * 86400)])
        self.assertEqual(stale.authorize("synthetic-bugs-cc", Purpose.BUG_CC, observed(), NOW,
                                         needs_attachments=False).reason, HoldReason.STALE)
        never = Registry([entry(verified_at=None)])
        self.assertEqual(never.authorize("synthetic-bugs-cc", Purpose.BUG_CC, observed(), NOW,
                                         needs_attachments=False).reason, HoldReason.NOT_VERIFIED)

    def test_non_active_states_hold(self):
        for state, reason in [(RouteState.DRAFT, HoldReason.NOT_ACTIVE),
                              (RouteState.PAUSED, HoldReason.NOT_ACTIVE),
                              (RouteState.REVOKED, HoldReason.REVOKED)]:
            with self.subTest(state=state):
                registry = Registry([entry(state=state)])
                decision = registry.authorize("synthetic-bugs-cc", Purpose.BUG_CC, observed(), NOW,
                                              needs_attachments=False)
                self.assertEqual(decision.reason, reason)

    def test_explicit_enable_and_purpose_are_required(self):
        disabled = Registry([entry(enabled=False)])
        self.assertEqual(disabled.authorize("synthetic-bugs-cc", Purpose.BUG_CC, observed(), NOW,
                                            needs_attachments=False).reason, HoldReason.NOT_ENABLED)
        registry = Registry([entry()])
        self.assertEqual(registry.authorize("synthetic-bugs-cc", Purpose.FEATURE_CC, observed(), NOW,
                                            needs_attachments=False).reason,
                         HoldReason.PURPOSE_NOT_ALLOWED)
        self.assertEqual(registry.authorize("unknown-route", Purpose.BUG_CC, observed(), NOW,
                                            needs_attachments=False).reason, HoldReason.NOT_REGISTERED)

    def test_missing_attachment_authority_holds(self):
        cases = [
            entry(attachments=replace(entry().attachments, upload_authorized=False)),
            entry(attachments=replace(entry().attachments, classes=frozenset())),
            entry(sender=replace(entry().sender, scopes=frozenset({"chat:write"}))),
        ]
        for case in cases:
            with self.subTest(case=case.attachments):
                registry = Registry([case])
                obs = observed(scopes=case.sender.scopes)
                self.assertTrue(registry.authorize("synthetic-bugs-cc", Purpose.BUG_CC, obs, NOW,
                                                   needs_attachments=False).allowed)
                self.assertEqual(registry.authorize("synthetic-bugs-cc", Purpose.BUG_CC, obs, NOW,
                                                    needs_attachments=True).reason,
                                 HoldReason.ATTACHMENTS_NOT_AUTHORIZED)

    def test_inferred_alias_or_reviewer_registration_is_never_promoted(self):
        for provenance in (Provenance.ALIAS_INFERRED, Provenance.REVIEWER_REGISTRATION):
            with self.subTest(provenance=provenance):
                registry = Registry([entry(provenance=provenance)])
                decision = registry.authorize("synthetic-bugs-cc", Purpose.BUG_CC, observed(), NOW,
                                              needs_attachments=False)
                self.assertEqual(decision.reason, HoldReason.UNTRUSTED_PROVENANCE)
                self.assertEqual(registry.get("synthetic-bugs-cc").state, RouteState.ACTIVE)

    def test_duplicate_route_ids_and_destinations_are_rejected(self):
        with self.assertRaises(RegistryError):
            Registry([entry(), entry(alias="#other")])
        with self.assertRaises(RegistryError):
            Registry([entry(), entry(route_id="synthetic-bugs-cc-dup")])

    def test_schema_rejects_unsafe_registrations(self):
        bad = {
            "credential value": entry(sender=replace(entry().sender, credential_ref="xoxb-0000-synthetic")),
            "bearer value": entry(sender=replace(entry().sender, credential_ref="Bearer abc")),
            "broad scope": entry(sender=replace(entry().sender,
                                                scopes=frozenset({"chat:write", "chat:write.public"}))),
            "dm conversation": entry(conversation_id="D0SYNTH"),
            "display name as id": entry(conversation_id="#synthetic-bugs"),
            "workspace label": entry(workspace_id="synthetic workspace"),
            "inbound direction": entry(direction="inbound"),
            "bad version": entry(version=0),
            "bad adapter": entry(adapter="email"),
            "bool version": entry(version=True),
            "no attachment limit": entry(attachments=replace(entry().attachments, max_bytes=0)),
        }
        for label, value in bad.items():
            with self.subTest(label=label):
                with self.assertRaises(RegistryError):
                    Registry([value])

    def test_ordinary_words_containing_sk_are_not_credentials(self):
        # Review finding on #1039: "task-bot" contains "sk-" but is not a token.
        accepted = entry(sender=replace(entry().sender, credential_ref="secretref:task-bot"),
                         owner="disk-team")
        self.assertEqual(len(Registry([accepted]).entries()), 1)
        for value in ("sk-synthetic0000", "x sk-synthetic0000"):
            with self.subTest(value=value):
                with self.assertRaises(RegistryError):
                    Registry([entry(owner=value)])
                with self.assertRaises(RegistryError):
                    Registry([entry(sender=replace(entry().sender, credential_ref=value))])

    def test_decisions_never_echo_credential_reference(self):
        registry = Registry([entry()])
        decision = registry.authorize("synthetic-bugs-cc", Purpose.BUG_CC, observed(), NOW,
                                      needs_attachments=True)
        self.assertNotIn("secretref", repr(decision.public()))

    def test_module_has_no_network_or_secret_reading_imports(self):
        source = Path(__file__).resolve().parents[1] / "scripts" / "mairon_channel_registry.py"
        tree = ast.parse(source.read_text())
        names = {alias.name.split(".")[0] for node in ast.walk(tree)
                 if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module.split(".")[0] for node in ast.walk(tree)
                  if isinstance(node, ast.ImportFrom) and node.module}
        self.assertFalse(names & {"socket", "urllib", "http", "requests", "slack_sdk", "ssl",
                                  "subprocess", "os"}, names)
        self.assertEqual(self.external_calls, [])

    def test_network_guard_denies_non_loopback(self):
        with self.assertRaisesRegex(AssertionError, "Fixture network denied"):
            socket.getaddrinfo("slack.com", 443)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            with self.assertRaisesRegex(AssertionError, "Fixture network denied"):
                sock.connect(("192.0.2.1", 443))


if __name__ == "__main__":
    unittest.main()
