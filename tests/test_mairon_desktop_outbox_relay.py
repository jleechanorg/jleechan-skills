"""In-memory HTTP handler exercise; no socket, credentials file or real transport."""
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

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
