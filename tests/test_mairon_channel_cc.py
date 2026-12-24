"""Fixture-only cc planning and delivery tests. Synthetic IDs and media; no network."""
import ast
import copy
import json
import os
import socket
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest import mock

import scripts.mairon_channel_cc as cc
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

    def test_ordinary_words_containing_sk_are_not_held_as_sensitive(self):
        # Review finding on #1039: "Disk-full" contains "sk-" but is not a token.
        plan = self.plan(queue_item(summary="Synthetic bug: Disk-full error on save."))
        self.assertEqual(plan.status, PlanStatus.STAGED, plan.hold)
        for summary in ("Synthetic bug with sk-synthetic0000 pasted", "sk-synthetic0000"):
            with self.subTest(summary=summary):
                self.assertEqual(self.plan(queue_item(summary=summary)).hold, CcHold.SENSITIVE)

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


OTHER_ID = "0d9e8f7a-6b5c-4d3e-8f2a-1b0c9d8e7f6a"


class CcDeliveryTests(OfflineTestCase):
    def setUp(self):
        super().setUp()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name)
        os.chmod(self.state, 0o700)
        self.registry = Registry([route()])
        self.stub = cc.SlackStub([("T0SYNTH", "C0BUGS")])

    def plan(self, registry=None, item=None, mode=CcMode.FIXTURE):
        return plan_cc(item if item is not None else queue_item(), (BUG_RULE,),
                       registry or self.registry, observed(), NOW, mode=mode)

    def dispatch(self, plan=None, registry=None, obs=None, **kwargs):
        return cc.CcDispatcher(self.state, self.stub).dispatch(
            plan or self.plan(), registry or self.registry, obs or observed(), NOW, **kwargs)

    def effects(self, name=None):
        return [c for c in self.stub.calls if c[0] in ("post_parent", "upload_file")
                and (name is None or c[0] == name)]

    def thread_ids(self, receipt):
        return [f["attachment_id"] for f in self.stub.thread_files("T0SYNTH", "C0BUGS", receipt.parent_ts)]

    def test_receipt_counts_one_primary_one_parent_no_duplicate_on_replay(self):
        item = queue_item()
        before = copy.deepcopy(item)
        receipt = self.dispatch(self.plan(item=item))
        self.assertEqual(receipt.status, cc.DeliveryStatus.DELIVERED, receipt)
        self.assertTrue(receipt.done)
        self.assertEqual(len(self.stub.parents("T0SYNTH", "C0BUGS")), 1)
        self.assertEqual(self.thread_ids(receipt), ["att-1", "att-2", "att-3"])
        for _ in range(2):
            self.assertEqual(self.dispatch(self.plan(item=item)), receipt)
        self.assertEqual(len(self.effects("post_parent")), 1)
        self.assertEqual(len(self.effects("upload_file")), 3)
        self.assertEqual(item, before, "exactly one primary record, unchanged")
        self.assertEqual(self.external_calls, [])

    def test_observe_or_held_plans_never_dispatch(self):
        for plan in (self.plan(mode=CcMode.OBSERVE),
                     self.plan(item=queue_item(category="mixed")),
                     self.plan(item=queue_item(attachments=[media(1, available=False)]))):
            with self.subTest(status=plan.status):
                receipt = self.dispatch(plan)
                self.assertEqual(receipt.status, cc.DeliveryStatus.HELD)
                self.assertEqual(receipt.hold, cc.DeliveryHold.NOT_DELIVERABLE)
        self.assertEqual(self.stub.calls, [])
        self.assertEqual(list(self.state.iterdir()), [])

    def test_concurrent_and_restarted_dispatch_is_single(self):
        plan = self.plan()
        with ThreadPoolExecutor(6) as pool:
            receipts = list(pool.map(lambda _: self.dispatch(plan), range(6)))
        self.assertEqual(len(set(receipts)), 1)
        self.assertEqual(receipts[0].status, cc.DeliveryStatus.DELIVERED)
        self.assertEqual(len(self.effects()), 4)

        other = self.plan(item=queue_item(id=OTHER_ID))
        self.stub.fail_next("parent", "crash_after_accept")
        with self.assertRaises(SystemExit):
            self.dispatch(other)
        restarted = self.dispatch(other)
        self.assertEqual(restarted.status, cc.DeliveryStatus.DELIVERED, restarted)
        self.assertEqual(len(self.stub.parents("T0SYNTH", "C0BUGS")), 2)
        self.assertEqual(len(self.effects("post_parent")), 2, "restart reconciled, not re-posted")
        self.assertEqual(self.thread_ids(restarted), ["att-1", "att-2", "att-3"])

    def test_confirmed_root_with_uncertain_file_is_partial_then_reconciled_in_exact_thread(self):
        self.stub.fail_next("file", "timeout_after_accept", index=1)
        first = self.dispatch()
        self.assertEqual(first.status, cc.DeliveryStatus.UNCERTAIN)
        self.assertFalse(first.done)
        self.assertEqual(first.parent_state, cc.PartState.CONFIRMED)
        self.assertEqual([p.state for p in first.parts],
                         [cc.PartState.CONFIRMED, cc.PartState.UNCERTAIN, cc.PartState.NOT_ATTEMPTED])
        second = self.dispatch()
        self.assertEqual(second.status, cc.DeliveryStatus.DELIVERED, second)
        self.assertEqual(second.parent_ts, first.parent_ts)
        lookups = [c for c in self.stub.calls if c[0] == "find_file"]
        self.assertEqual(lookups, [("find_file", "T0SYNTH", "C0BUGS", first.parent_ts,
                                    first.parts[1].marker)])
        self.assertEqual([c[4] for c in self.effects("upload_file")], ["att-1", "att-2", "att-3"])
        self.assertEqual(len(self.effects("post_parent")), 1)

    def test_unsettled_uncertainty_stops_without_automatic_retry(self):
        self.stub.fail_next("file", "timeout_before_accept", index=1)
        self.stub.lookup_unknown = True
        for _ in range(3):
            receipt = self.dispatch()
            self.assertEqual(receipt.status, cc.DeliveryStatus.UNCERTAIN)
            self.assertEqual(receipt.hold, cc.DeliveryHold.UNSETTLED)
        self.assertEqual(len(self.effects()), 3, "parent, att-1 and one att-2 attempt only")
        receipt = self.dispatch(retry_absent=True)
        self.assertEqual(receipt.hold, cc.DeliveryHold.UNSETTLED, "unknown is never retried")
        self.assertEqual(len(self.effects()), 3)

    def test_apparent_success_without_receipt_is_not_done(self):
        self.stub.fail_next("parent", "ok_without_receipt")
        first = self.dispatch()
        self.assertEqual(first.status, cc.DeliveryStatus.UNCERTAIN)
        self.assertEqual(first.parent_state, cc.PartState.UNCERTAIN)
        self.assertIsNone(first.parent_ts)
        self.assertFalse(first.done)
        self.assertEqual(self.effects("upload_file"), [])
        second = self.dispatch()
        self.assertEqual(second.status, cc.DeliveryStatus.DELIVERED)
        self.assertEqual(len(self.stub.parents("T0SYNTH", "C0BUGS")), 1)
        self.assertEqual(len(self.effects("post_parent")), 1)

    def test_only_the_known_absent_file_is_retried_and_only_on_request(self):
        self.stub.fail_next("file", "timeout_before_accept", index=1)
        self.assertEqual(self.dispatch().status, cc.DeliveryStatus.UNCERTAIN)
        reconciled = self.dispatch()
        self.assertEqual(reconciled.status, cc.DeliveryStatus.PARTIAL)
        self.assertEqual(reconciled.hold, cc.DeliveryHold.RETRY_REQUIRED)
        self.assertEqual(reconciled.parts[1].state, cc.PartState.ABSENT)
        self.assertFalse(reconciled.done)
        self.assertEqual([c[4] for c in self.effects("upload_file")], ["att-1", "att-2"])
        retried = self.dispatch(retry_absent=True)
        self.assertEqual(retried.status, cc.DeliveryStatus.DELIVERED)
        self.assertEqual([c[4] for c in self.effects("upload_file")], ["att-1", "att-2", "att-2", "att-3"])
        self.assertEqual(len(self.effects("post_parent")), 1)
        self.assertEqual(self.thread_ids(retried), ["att-1", "att-2", "att-3"])

    def test_registry_revision_without_destination_change_does_not_duplicate(self):
        delivered = self.dispatch()
        revised = Registry([route(version=2, verified_at=NOW - 10)])
        replan = self.plan(registry=revised)
        self.assertEqual(replan.intent.entry_version, 2)
        self.assertEqual(replan.intent.key, self.plan().intent.key)
        again = self.dispatch(replan, revised)
        self.assertEqual(again.status, cc.DeliveryStatus.DELIVERED)
        self.assertEqual(again.parent_ts, delivered.parent_ts)
        self.assertEqual(len(self.effects()), 4)
        # A revision that changes the audience invalidates an approval made before it.
        stale_plan = self.plan(item=queue_item(id=OTHER_ID))
        widened = Registry([route(version=3, audience="synthetic-wider")])
        held = self.dispatch(stale_plan, widened, observed(audience="synthetic-wider"))
        self.assertEqual(held.hold, cc.DeliveryHold.APPROVAL_INVALIDATED)
        self.assertEqual(len(self.effects()), 4)

    def test_permission_revoked_between_preview_and_claim(self):
        plan = self.plan()
        dispatcher = cc.CcDispatcher(self.state, self.stub)
        for registry, obs, reason in [
            (Registry([route(version=2, state=RouteState.REVOKED)]), observed(), HoldReason.REVOKED),
            (self.registry, observed(sender_member=False), HoldReason.NOT_MEMBER),
        ]:
            with self.subTest(reason=reason):
                receipt = dispatcher.dispatch(plan, registry, obs, NOW)
                self.assertEqual(receipt.status, cc.DeliveryStatus.HELD)
                self.assertEqual(receipt.hold, cc.DeliveryHold.ROUTE_NOT_AUTHORIZED)
                self.assertEqual(receipt.registry_reason, reason)
        self.assertEqual(self.stub.calls, [])
        self.assertIsNone(dispatcher.status(plan.intent.key))
        # Revocation after a partial delivery also stops reconciliation and further parts.
        self.stub.fail_next("file", "timeout_after_accept", index=0)
        self.assertEqual(self.dispatch(plan).status, cc.DeliveryStatus.UNCERTAIN)
        calls = len(self.stub.calls)
        receipt = self.dispatch(plan, Registry([route(version=2, state=RouteState.REVOKED)]))
        self.assertEqual(receipt.hold, cc.DeliveryHold.ROUTE_NOT_AUTHORIZED)
        self.assertEqual(len(self.stub.calls), calls)

    def test_route_narrowed_between_preview_and_claim_holds_before_any_call(self):
        # Review finding on #1039: the claim-time check must re-apply the current
        # attachment and content limits, not only destination, audience and sender.
        plan = self.plan()
        policy = route().attachments
        narrowed = {
            "attachment classes": route(version=2, attachments=replace(
                policy, classes=frozenset({AttachmentClass.IMAGE}))),
            "attachment size": route(version=2, attachments=replace(policy, max_bytes=500)),
            "attachment count": route(version=2, attachments=replace(policy, max_count=1)),
            "content class": route(version=2, content_classes=frozenset({"feature_request"})),
        }
        dispatcher = cc.CcDispatcher(self.state, self.stub)
        for label, entry in narrowed.items():
            with self.subTest(narrowed=label):
                receipt = dispatcher.dispatch(plan, Registry([entry]), observed(), NOW)
                self.assertEqual(receipt.status, cc.DeliveryStatus.HELD)
                self.assertEqual(receipt.hold, cc.DeliveryHold.APPROVAL_INVALIDATED)
        self.assertEqual(self.stub.calls, [])
        self.assertIsNone(dispatcher.status(plan.intent.key))
        # A revision that keeps the same limits still delivers.
        same = Registry([route(version=2, verified_at=NOW - 10)])
        self.assertEqual(dispatcher.dispatch(plan, same, observed(), NOW).status,
                         cc.DeliveryStatus.DELIVERED)

    def test_receipt_with_a_long_attachment_id_replays(self):
        # Review finding on #1039: replay read only the first 64 KiB of the receipt.
        item = queue_item(attachments=[media(1, id="a" * 70000)])
        plan = self.plan(item=item)
        self.assertEqual(plan.status, PlanStatus.STAGED, plan.hold)
        first = self.dispatch(plan)
        self.assertEqual(first.status, cc.DeliveryStatus.DELIVERED)
        again = self.dispatch(plan)
        self.assertEqual(again.status, cc.DeliveryStatus.DELIVERED)
        self.assertEqual(again.parent_ts, first.parent_ts)
        self.assertEqual(len(self.effects()), 2)

    def test_payload_change_for_linked_destination_is_not_resent(self):
        self.dispatch()
        changed = self.plan(item=queue_item(summary="Synthetic bug, edited later."))
        receipt = self.dispatch(changed)
        self.assertEqual(receipt.hold, cc.DeliveryHold.PAYLOAD_CHANGED)
        self.assertEqual(len(self.effects()), 4)

    def test_cc_copies_never_create_primary_requests(self):
        receipt = self.dispatch()
        events = self.stub.events("T0SYNTH", "C0BUGS")
        self.assertEqual(len(events), 4)
        queue = {REQUEST_ID: queue_item()}
        snapshot = copy.deepcopy(queue)
        for event in events + [{"workspace_id": "T0SYNTH", "conversation_id": "C0BUGS",
                                "ts": "9.1", "text": "synthetic reply", "metadata": {}}]:
            disposition = cc.classify_inbound(event, self.registry)
            self.assertIn(disposition, (cc.InboundDisposition.CC_ECHO,
                                        cc.InboundDisposition.NOT_AN_INTAKE_ROUTE))
        self.assertEqual(cc.classify_inbound(events[0], self.registry), cc.InboundDisposition.CC_ECHO)
        self.assertEqual({d.value for d in cc.InboundDisposition}, {"cc_echo", "not_an_intake_route"})
        self.assertEqual(queue, snapshot)
        echo = queue_item(id=OTHER_ID, origin="cc_copy")
        echo_plan = self.plan(item=echo)
        self.assertEqual(echo_plan.hold, CcHold.CC_ORIGIN)
        self.assertEqual(self.dispatch(echo_plan).hold, cc.DeliveryHold.NOT_DELIVERABLE)
        self.assertEqual(len(self.stub.parents("T0SYNTH", "C0BUGS")), 1)
        self.assertEqual(receipt.status, cc.DeliveryStatus.DELIVERED)

    def test_stub_accepts_only_registered_synthetic_ids(self):
        for channels in ([("T0ACME", "C0BUGS")], [("T0SYNTH", "D0SYNTH")], [("T0SYNTH", "#bugs")]):
            with self.subTest(channels=channels):
                with self.assertRaises(ValueError):
                    cc.SlackStub(channels)
        with self.assertRaises(cc.StubRejected):
            self.stub.post_parent("T0SYNTH", "C0OTHER", "synthetic", "marker")
        self.assertEqual(self.stub.parents("T0SYNTH", "C0OTHER"), [])

    def test_state_is_owner_only_and_receipts_hold_no_content(self):
        os.chmod(self.state, 0o755)
        with self.assertRaises(ValueError):
            cc.CcDispatcher(self.state, self.stub)
        os.chmod(self.state, 0o700)
        receipt = self.dispatch()
        records = [p for p in self.state.iterdir() if p.suffix == ".json"]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].stat().st_mode & 0o077, 0)
        text = records[0].read_text()
        record = json.loads(text)
        self.assertEqual(record["parent"]["ts"], receipt.parent_ts)
        self.assertNotIn("Synthetic bug", text)
        self.assertNotIn("secretref", text)
        self.assertNotIn("transcript", text)

if __name__ == "__main__":
    unittest.main()
