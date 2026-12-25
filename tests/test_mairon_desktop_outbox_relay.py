"""In-memory HTTP handler exercise; no socket, credentials file or real transport."""
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.mairon_chat import create_handler

TOKEN = "synthetic-fixture-only-token-not-a-credential"
PEER = "+15550100000"
ID = "10000000-0000-4000-8000-000000000001"


class FakeMessages:
    def __init__(self):
        self.attempts = []

    def __call__(self, args, **kwargs):
        if args[1] == "chats":
            stdout = json.dumps({"id": 7, "identifier": PEER, "service": "iMessage"})
        elif args[1] == "send":
            self.attempts.append(args)
            stdout = ""
        elif args[1] == "history":
            stdout = ""
        else:
            raise AssertionError(f"unexpected fake operation: {args[1]}")
        return subprocess.CompletedProcess(args, 0, stdout, "")


def post(handler, payload, token=TOKEN):
    request = object.__new__(handler)
    raw = json.dumps(payload).encode()
    request.path = "/v1/chat"
    request.headers = {"Authorization": "Bearer " + token, "Content-Length": str(len(raw))}
    request.rfile = io.BytesIO(raw)
    return_value = []
    request.respond = lambda status, value: return_value.append((status, value))
    request.do_POST()
    assert len(return_value) == 1
    return return_value[0]


def revision(handler):
    status, result = post(handler, {"op": "lanes"})
    assert status == 200
    return next(row["revision"] for row in result["lanes"] if row["id"] == "instinct")


class DisabledTests(unittest.TestCase):
    def test_ordinary_send_and_duplicate_when_off(self):
        for options in ({}, {"outbox_enabled": False}):
            with self.subTest(options=options), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                messages = FakeMessages()
                handler = create_handler(root, TOKEN, PEER, runner=messages, **options)
                rev = revision(handler)
                body = {"op": "app_send", "lane": "instinct", "id": ID,
                        "revision": rev, "text": "synthetic baseline"}
                first = post(handler, body)
                self.assertEqual(first, (200, {"lane": "instinct", "id": ID,
                    "revision": rev, "state": "pending", "message_id": ID}))
                self.assertEqual(post(handler, body), first)
                self.assertEqual(len(messages.attempts), 1)
                self.assertFalse((root / "desktop-outbox").exists())

    def test_setting_is_explicit_boolean(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ValueError):
            create_handler(Path(tmp), TOKEN, PEER, runner=FakeMessages(), outbox_enabled="false")


class EnqueueTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.messages = FakeMessages()
        self.handler = create_handler(self.root, TOKEN, PEER, runner=self.messages, outbox_enabled=True)
        self.rev = revision(self.handler)
        self.body = {"op": "app_outbox_enqueue", "lane": "instinct", "id": ID,
                     "revision": self.rev, "text": "synthetic private text"}
        self.messages.attempts.clear()

    def test_validation_and_disabled_route_do_not_create_storage(self):
        disabled = create_handler(self.root, TOKEN, PEER, runner=self.messages)
        self.assertEqual(post(disabled, self.body), (404, {"error": "outbox_disabled"}))
        for changes in ({"id": ID.replace("-", "")}, {"lane": "other"},
                        {"revision": "b" * 64}, {"revision": self.rev.upper()},
                        {"text": " "}, {"attachments": []}, {"reply_to": None}):
            with self.subTest(changes=changes):
                self.assertIn(post(self.handler, {**self.body, **changes})[0], (400, 409))
        self.assertEqual(post(self.handler, self.body, "invalid")[0], 401)
        self.assertFalse((self.root / "desktop-outbox").exists())
        self.assertEqual(self.messages.attempts, [])

    def test_commit_before_ack_and_repeat_id_over_reopen(self):
        from scripts.mairon_desktop_outbox import DesktopOutbox
        code, ack = post(self.handler, self.body)
        self.assertEqual((code, ack), (202, {"id": ID, "revision": self.rev,
            "lane": "instinct", "state": "queued", "reason": None, "retry": "status_only"}))
        store = DesktopOutbox(self.root / "desktop-outbox")
        self.assertEqual(store.status(ID, self.rev)["state"], "queued")
        self.assertEqual(post(self.handler, self.body), (code, ack))
        self.assertEqual(post(self.handler, {**self.body, "text": "new"})[1]["error"], "id_conflict")
        self.assertEqual(post(self.handler, {**self.body, "op": "app_send"})[1]["error"], "outbox_turn_exists")
        self.assertEqual(self.messages.attempts, [])
        with store.worker() as worker:
            attempted = []
            worker.drain_one(self.rev, lambda turn: attempted.append(turn.id) is None)
            self.assertIsNone(worker.drain_one(self.rev, lambda _: self.fail("duplicate attempt")))
        self.assertEqual(attempted, [ID])
        self.assertEqual(post(self.handler, self.body)[1]["state"], "accepted")

    def test_existing_legacy_turn_cannot_move_to_the_queue(self):
        self.assertEqual(post(self.handler, {**self.body, "op": "app_send"})[0], 200)
        self.assertEqual(post(self.handler, self.body)[1]["error"], "legacy_turn_exists")
        self.assertEqual(len(self.messages.attempts), 1)
        self.assertFalse((self.root / "desktop-outbox").exists())

    def test_status_reads_only_and_held_draft_rules(self):
        from types import SimpleNamespace
        from scripts.mairon_outbox_receipt import may_release_held_draft

        status_body = {k: self.body[k] for k in ("lane", "id", "revision")}
        status_body["op"] = "app_outbox_status"
        off = create_handler(self.root, TOKEN, PEER, runner=self.messages)
        self.assertEqual(post(off, status_body), (404, {"error": "outbox_disabled"}))
        miss = post(self.handler, status_body)
        self.assertEqual((miss[0], miss[1]["state"]), (404, "unknown"))
        self.assertFalse((self.root / "desktop-outbox").exists())
        code, receipt = post(self.handler, self.body)
        self.assertEqual(post(self.handler, status_body), (200, receipt))
        expected = SimpleNamespace(generation=3, identifier=ID, revision=self.rev)
        def clears(op, code, body, generation=3):
            return may_release_held_draft(operation=op, http_status=code, receipt=body,
                                          expected=expected, held_generation=generation)
        self.assertTrue(clears("app_outbox_enqueue", code, receipt))
        self.assertFalse(clears("app_outbox_enqueue", code, receipt, generation=4))
        self.assertFalse(clears("app_outbox_status", 200, receipt))
        for change in ({"id": ID[:-1] + "2"}, {"revision": "f" * 64}, {"lane": "wrong"},
                       {"state": "needs_attention"}, {"state": "unknown"}, {"state": "uncertain"}):
            self.assertFalse(clears("app_outbox_enqueue", 202, {**receipt, **change}))
        self.assertFalse(clears("app_outbox_enqueue", 503, receipt))
        self.assertEqual(self.messages.attempts, [])

    def test_unscoped_legacy_id_is_refused_without_migration(self):
        ledger = self.root / "chat-ledger.json"
        original = json.dumps({ID: {"state": "pending", "text": "synthetic old record"}})
        ledger.write_text(original)
        self.assertEqual(post(self.handler, self.body)[1]["error"], "legacy_turn_exists")
        self.assertEqual(ledger.read_text(), original)
        self.assertFalse((self.root / "desktop-outbox").exists())
        self.assertEqual(self.messages.attempts, [])

    def test_lost_ack_after_commit_is_status_only(self):
        from unittest.mock import patch
        from scripts.mairon_desktop_outbox import DesktopOutbox
        original = DesktopOutbox.enqueue
        def lost_ack(box, turn):
            original(box, turn)
            raise OSError("synthetic lost ack")
        with patch.object(DesktopOutbox, "enqueue", lost_ack):
            code, uncertain = post(self.handler, self.body)
        self.assertEqual((code, uncertain["retry"], uncertain["state"]), (503, "status_only", "uncertain"))
        status = {k: self.body[k] for k in ("lane", "id", "revision")}
        self.assertEqual(post(self.handler, {**status, "op": "app_outbox_status"})[1]["state"], "queued")
        self.assertEqual(self.messages.attempts, [])
