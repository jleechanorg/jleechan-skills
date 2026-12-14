import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from subprocess import CompletedProcess

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
from mairon_chat import BridgeError, Imessage, create_handler

PEER = "+15551234567"
TOKEN = "test-token-that-is-at-least-thirty-two-characters"
MESSAGE_ID = "f0a1640d-9c12-41ba-884c-2b3d591b0241"


class FakeMessages:
    def __init__(self):
        self.sent = []
        self.reply_ready = False

    def __call__(self, command, **_kwargs):
        if command[1:3] == ["chats", "--limit"]:
            return CompletedProcess(
                command,
                0,
                "\n".join(
                    map(
                        json.dumps,
                        [
                            {"id": 7, "identifier": PEER, "service": "iMessage"},
                            {
                                "id": 8,
                                "identifier": "iMessage;+;chatABC",
                                "service": "iMessage",
                            },
                        ],
                    )
                ),
                "",
            )
        if command[1] == "send":
            self.sent.append(command[-1])
            return CompletedProcess(command, 0, "{}", "")
        if command[1] == "history":
            rows = [
                {
                    "sender": PEER,
                    "is_from_me": False,
                    "text": "MAIRON 0db06f99-f644-4bed-8ccc-f5f2d150521e | unrelated",
                }
            ]
            if self.reply_ready:
                rows.append(
                    {
                        "sender": PEER,
                        "is_from_me": False,
                        "text": f"MAIRON {MESSAGE_ID} | Here is the answer",
                    }
                )
            rows.append(
                {
                    "sender": "+15550000000",
                    "is_from_me": False,
                    "text": f"MAIRON {MESSAGE_ID} | Wrong sender",
                }
            )
            return CompletedProcess(command, 0, "\n".join(map(json.dumps, rows)), "")
        raise AssertionError(command[1])


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.runner = FakeMessages()
        handler = create_handler(Path(self.tmp.name), TOKEN, PEER, self.runner)
        from http.server import ThreadingHTTPServer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1/chat"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.tmp.cleanup()

    def post(self, body, token=TOKEN):
        request = urllib.request.Request(
            self.url,
            data=json.dumps(body).encode(),
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)

    def test_greeting_sends_once_and_reply_matches_exact_id_and_peer(self):
        code, result = self.post({"op": "send", "id": MESSAGE_ID, "text": "Hello?"})
        self.assertEqual(code, 200)
        self.assertEqual(result["state"], "pending")
        self.assertIn("Instinct inference only", self.runner.sent[0])
        self.assertIn("Hello?", self.runner.sent[0])
        self.post({"op": "send", "id": MESSAGE_ID, "text": "Hello?"})
        self.assertEqual(len(self.runner.sent), 1)
        code, result = self.post({"op": "status", "id": MESSAGE_ID})
        self.assertEqual(result["reply"], None)
        self.runner.reply_ready = True
        code, result = self.post({"op": "status", "id": MESSAGE_ID})
        self.assertEqual(code, 200)
        self.assertEqual(result["state"], "replied")
        self.assertEqual(result["reply"], "Here is the answer")

    def test_auth_ping_and_mismatched_id(self):
        self.assertEqual(self.post({"op": "ping"}, token="wrong")[0], 401)
        self.assertEqual(self.post({"op": "ping"})[0], 200)
        code, _ = self.post({"op": "send", "id": "invalid", "text": "hello"})
        self.assertEqual(code, 400)

    def test_group_chat_is_never_selected(self):
        def group_only(command, **_kwargs):
            return CompletedProcess(
                command,
                0,
                json.dumps(
                    {"id": 8, "identifier": "iMessage;+;chatABC", "service": "iMessage"}
                ),
                "",
            )

        with self.assertRaises(BridgeError):
            Imessage("iMessage;+;chatABC", run=group_only).chat_id()


if __name__ == "__main__":
    unittest.main()
