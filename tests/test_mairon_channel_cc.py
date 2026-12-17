"""Fixture-only cc planning and delivery tests. Synthetic IDs and media; no network."""
import ast
import copy
import socket
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from unittest import mock

from scripts.mairon_channel_cc import (
    Category, CcHold, CcMode, CcRule, PlanStatus, plan_cc,
)
from scripts.mairon_channel_registry import (
    AttachmentClass, AttachmentPolicy, Direction, HoldReason, Observation, Provenance,
    Purpose, Registry, RouteEntry, RouteState, SenderBinding,
)

NOW = 1_000_000.0
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
REQUEST_ID = "6f1c2b8e-1d2a-4c3b-9a4e-5f6a7b8c9d0e"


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


def route(**changes):
    base = RouteEntry(
        route_id="synthetic-bugs-cc", version=1, adapter="slack",
        workspace_id="T0SYNTH", conversation_id="C0BUGS", alias="#synthetic-bugs",
        direction=Direction.OUTBOUND_CC, purposes=frozenset({Purpose.BUG_CC}),
        audience="synthetic-team", content_classes=frozenset({"bug_report"}),
        attachments=AttachmentPolicy(
            classes=frozenset({AttachmentClass.IMAGE, AttachmentClass.VIDEO, AttachmentClass.FILE}),
            max_bytes=1_000_000, max_count=4, upload_authorized=True),
        sender=SenderBinding(bot_user_id="B0SYNTHBOT", credential_ref="secretref:synthetic-bot",
                             scopes=frozenset({"chat:write", "files:write"})),
        state=RouteState.ACTIVE, provenance=Provenance.OWNER_CONFIGURED,
        owner="synthetic-owner", verified_at=NOW - 60, enabled=True)
    return replace(base, **changes)


def observed(**changes):
    base = Observation(
        workspace_id="T0SYNTH", conversation_id="C0BUGS", sender_bot_id="B0SYNTHBOT",
        sender_member=True, installation_verified=True, audience="synthetic-team",
        scopes=frozenset({"chat:write", "files:write"}), observed_at=NOW - 5)
    return replace(base, **changes)


BUG_RULE = CcRule(rule_id="bug-cc", version=1, category=Category.BUG,
                  purpose=Purpose.BUG_CC, route_id="synthetic-bugs-cc", enabled=True)


def media(index, mime="image/png", size=1000, **extra):
    value = {"id": f"att-{index}", "filename": f"synthetic-{index}.{mime.split('/')[1]}",
             "mime_type": mime, "size_bytes": size, "available": True,
             "share_audiences": ["synthetic-team"]}
    value.update(extra)
    return value


def queue_item(**changes):
    value = {
        "id": REQUEST_ID,
        "state": "queued",
        "category": "bug",
        "category_source": "user",
        "content_class": "bug_report",
        "summary": "Synthetic bug: the fixture button does nothing.",
        "sensitive": False,
        "origin": "mairon",
        "transcript": "synthetic private transcript that must never be forwarded",
        "attachments": [media(1), media(2, "video/mp4"), media(3, "application/pdf")],
    }
    value.update(changes)
    return value


class CcPlanningTests(OfflineTestCase):
    def plan(self, item=None, rules=(BUG_RULE,), registry=None, obs=None, mode=CcMode.FIXTURE):
        return plan_cc(item if item is not None else queue_item(), rules,
                       registry or Registry([route()]), obs or observed(), NOW, mode=mode)

    def test_eligible_bug_stages_one_exact_channel_with_all_media_in_order(self):
        plan = self.plan()
        self.assertEqual(plan.status, PlanStatus.STAGED, plan.preview())
        self.assertIsNone(plan.hold)
        intent = plan.intent
        self.assertEqual((intent.workspace_id, intent.conversation_id), ("T0SYNTH", "C0BUGS"))
        self.assertEqual(intent.route_id, "synthetic-bugs-cc")
        self.assertEqual([a.attachment_id for a in intent.attachments], ["att-1", "att-2", "att-3"])
        self.assertEqual([a.filename for a in intent.attachments],
                         ["synthetic-1.png", "synthetic-2.mp4", "synthetic-3.pdf"])
        self.assertEqual([a.attachment_class for a in intent.attachments],
                         [AttachmentClass.IMAGE, AttachmentClass.VIDEO, AttachmentClass.FILE])
        self.assertEqual(len(intent.payload_digest), 64)
        self.assertEqual(self.plan().intent, intent, "planning must be deterministic")

    def test_default_mode_is_observe_only(self):
        plan = plan_cc(queue_item(), (BUG_RULE,), Registry([route()]), observed(), NOW)
        self.assertEqual(plan.mode, CcMode.OBSERVE)
        self.assertEqual(plan.status, PlanStatus.OBSERVED)
        self.assertFalse(plan.deliverable)
        preview = plan.preview()
        self.assertEqual(preview["destination"]["route_id"], "synthetic-bugs-cc")
        self.assertEqual(preview["status"], "observed")
        self.assertFalse(self.plan(rules=()).deliverable)

    def test_feature_stays_disabled_without_exact_mapping(self):
        feature = queue_item(category="feature", content_class="feature_request")
        no_rule = self.plan(feature)
        self.assertEqual(no_rule.status, PlanStatus.NOT_APPLICABLE)
        self.assertEqual(no_rule.hold, CcHold.NO_RULE)
        disabled = CcRule("feature-cc", 1, Category.FEATURE, Purpose.FEATURE_CC, None, False)
        held = self.plan(feature, rules=(BUG_RULE, disabled))
        self.assertEqual(held.hold, CcHold.RULE_DISABLED)
        unmapped = CcRule("feature-cc", 1, Category.FEATURE, Purpose.FEATURE_CC, None, True)
        self.assertEqual(self.plan(feature, rules=(BUG_RULE, unmapped)).hold, CcHold.RULE_DISABLED)
        # Pointing features at the bug channel is not an exact mapping: the route forbids the purpose.
        borrowed = CcRule("feature-cc", 1, Category.FEATURE, Purpose.FEATURE_CC, "synthetic-bugs-cc", True)
        plan = self.plan(feature, rules=(BUG_RULE, borrowed))
        self.assertEqual(plan.hold, CcHold.ROUTE_NOT_AUTHORIZED)
        self.assertEqual(plan.registry_reason, HoldReason.PURPOSE_NOT_ALLOWED)
        for item in (no_rule, held, plan):
            self.assertIsNone(item.intent)

    def test_mixed_ambiguous_or_sensitive_requests_do_not_fan_out(self):
        cases = {
            "mixed": (queue_item(category="mixed"), CcHold.MIXED_CATEGORY),
            "unknown": (queue_item(category="unknown"), CcHold.AMBIGUOUS_CATEGORY),
            "inferred": (queue_item(category_source="inferred"), CcHold.AMBIGUOUS_CATEGORY),
            "sensitive": (queue_item(sensitive=True), CcHold.SENSITIVE),
            "secret-shaped": (queue_item(summary="token xoxb-0000-synthetic"), CcHold.SENSITIVE),
            "cc echo": (queue_item(origin="cc_copy"), CcHold.CC_ORIGIN),
        }
        for label, (item, hold) in cases.items():
            with self.subTest(label=label):
                plan = self.plan(item)
                self.assertEqual(plan.hold, hold)
                self.assertIsNone(plan.intent)
                self.assertFalse(plan.deliverable)
        twice = (BUG_RULE, replace(BUG_RULE, rule_id="bug-cc-2"))
        plan = self.plan(rules=twice)
        self.assertEqual(plan.hold, CcHold.AMBIGUOUS_RULE)
        self.assertIsNone(plan.intent)

    def test_any_attachment_fault_holds_the_entire_copy(self):
        cases = {
            "missing": ([media(1), media(2, available=False)], CcHold.ATTACHMENT_MISSING),
            "oversize": ([media(1), media(2, size=2_000_000)], CcHold.ATTACHMENT_OVERSIZE),
            "unsupported": ([media(1), media(2, "application/x-msdownload")],
                            CcHold.ATTACHMENT_UNSUPPORTED),
            "unauthorized scope": ([media(1), media(2, share_audiences=["private-only"])],
                                   CcHold.ATTACHMENT_NOT_PERMITTED),
            "too many": ([media(i) for i in range(1, 6)], CcHold.TOO_MANY_ATTACHMENTS),
        }
        for label, (attachments, hold) in cases.items():
            with self.subTest(label=label):
                plan = self.plan(queue_item(attachments=attachments))
                self.assertEqual(plan.status, PlanStatus.HELD)
                self.assertEqual(plan.hold, hold)
                self.assertIsNone(plan.intent, "no partial or narrowed copy")
                self.assertTrue(plan.faults)
                self.assertIn(plan.faults[0].attachment_id, {"att-2", "*"})
        class_blocked = Registry([route(attachments=replace(route().attachments,
                                                            classes=frozenset({AttachmentClass.IMAGE})))])
        plan = self.plan(registry=class_blocked)
        self.assertEqual(plan.hold, CcHold.ATTACHMENT_UNSUPPORTED)
        self.assertEqual([f.attachment_id for f in plan.faults], ["att-2", "att-3"])
        no_upload = Registry([route(attachments=replace(route().attachments, upload_authorized=False))])
        plan = self.plan(registry=no_upload)
        self.assertEqual(plan.registry_reason, HoldReason.ATTACHMENTS_NOT_AUTHORIZED)
        self.assertIsNone(plan.intent)

    def test_registry_faults_hold_before_any_effect(self):
        for registry, obs, reason in [
            (Registry([route(state=RouteState.REVOKED)]), observed(), HoldReason.REVOKED),
            (Registry([route()]), observed(sender_member=False), HoldReason.NOT_MEMBER),
            (Registry([route()]), observed(audience="whole-workspace"), HoldReason.AUDIENCE_CHANGED),
            (Registry([route(enabled=False)]), observed(), HoldReason.NOT_ENABLED),
        ]:
            with self.subTest(reason=reason):
                plan = self.plan(registry=registry, obs=obs)
                self.assertEqual(plan.hold, CcHold.ROUTE_NOT_AUTHORIZED)
                self.assertEqual(plan.registry_reason, reason)
                self.assertIsNone(plan.intent)

    def test_preview_never_marks_primary_sent_or_done(self):
        item = queue_item()
        before = copy.deepcopy(item)
        plan = self.plan(item)
        self.assertEqual(item, before)
        self.assertEqual(item["state"], "queued")
        preview = plan.preview()
        self.assertNotIn("sent", repr(preview).lower())
        self.assertNotIn("done", repr(preview).lower())
        self.assertEqual(preview["primary"], {"request_id": REQUEST_ID, "changed": False})

    def test_preview_is_sanitized_and_bounded(self):
        long_summary = "Synthetic\x07 bug " + "x" * 2000
        plan = self.plan(queue_item(summary=long_summary))
        preview = plan.preview()
        text = repr(preview)
        self.assertNotIn("transcript", text)
        self.assertNotIn("secretref", text)
        self.assertNotIn("\x07", text)
        self.assertLessEqual(len(plan.intent.summary), 500)
        unsafe = self.plan(queue_item(attachments=[media(1, filename="../../etc/passwd")]))
        self.assertEqual(unsafe.intent.attachments[0].filename, "attachment-1")

    def test_invalid_queue_item_is_held_not_raised_into_send(self):
        for item in (queue_item(id="not-a-uuid"), queue_item(attachments="x"), {"id": REQUEST_ID}):
            with self.subTest(item=item):
                plan = self.plan(item)
                self.assertEqual(plan.hold, CcHold.INVALID_REQUEST)
                self.assertIsNone(plan.intent)

    def test_planning_makes_no_external_calls(self):
        self.plan()
        self.assertEqual(self.external_calls, [])
        source = Path(__file__).resolve().parents[1] / "scripts" / "mairon_channel_cc.py"
        tree = ast.parse(source.read_text())
        names = {alias.name.split(".")[0] for node in ast.walk(tree)
                 if isinstance(node, ast.Import) for alias in node.names}
        names |= {node.module.split(".")[0] for node in ast.walk(tree)
                  if isinstance(node, ast.ImportFrom) and node.module}
        self.assertFalse(names & {"socket", "urllib", "http", "requests", "slack_sdk", "ssl",
                                  "subprocess", "asyncio"}, names)
        with self.assertRaisesRegex(AssertionError, "Fixture network denied"):
            socket.getaddrinfo("slack.com", 443)


if __name__ == "__main__":
    unittest.main()
