import base64
import hashlib
import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from subprocess import CompletedProcess

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
from mairon_chat import BridgeError, Imessage, Store, create_handler

PEER = "+15551234567"
TOKEN = "test-token-that-is-at-least-thirty-two-characters"
MESSAGE_ID = "f0a1640d-9c12-41ba-884c-2b3d591b0241"
UPLOAD_IDS = [
    "10000000-0000-4000-8000-000000000001",
    "10000000-0000-4000-8000-000000000002",
    "10000000-0000-4000-8000-000000000003",
    "10000000-0000-4000-8000-000000000004",
    "10000000-0000-4000-8000-000000000005",
]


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


class FakeHTTPS:
    def __init__(self):
        self.online = True
        self.calls = []
        self.texts = {}
        self.media_mime = "image/png"

    def request(self, body, timeout=8):
        self.calls.append(dict(body))
        if not self.online:
            raise BridgeError("destination is unreachable")
        if body["op"] == "ping":
            return {
                "ok": True,
                "lane": body["lane"],
                "attachments": getattr(self, "supports_attachments", False),
            }
        if body["op"] == "send":
            self.texts[body["id"]] = body["text"]
            return {
                "id": body["id"],
                "lane": body["lane"],
                "text": body["text"],
                "reply": None,
                "state": "pending",
            }
        if body["op"] == "status":
            return {
                "id": body["id"],
                "lane": body["lane"],
                "text": self.texts.get(body["id"], "Hi"),
                "reply": "Hi there",
                "state": "replied",
                "media": [{"id": "remote-file", "kind": "file", "label": None}],
            }
        raise AssertionError(body["op"])

    def media(self, body, timeout=8):
        self.calls.append(dict(body))
        return b"media", self.media_mime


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

    def start_additional(self, factory, peer=PEER, runner=None, attachment_root=None):
        from http.server import ThreadingHTTPServer

        server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            create_handler(
                Path(self.tmp.name),
                TOKEN,
                peer,
                runner or self.runner,
                https_factory=factory,
                attachment_root=attachment_root,
            ),
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        return f"http://127.0.0.1:{server.server_port}/v1/chat"

    def post_at(self, url, body, token=TOKEN):
        request = urllib.request.Request(
            url,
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

    def post_bytes(self, url, body):
        request = urllib.request.Request(
            url,
            data=json.dumps(body).encode(),
            headers={
                "Authorization": f"Bearer {TOKEN}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request) as response:
                return (
                    response.status,
                    response.headers.get_content_type(),
                    response.read(),
                )
        except urllib.error.HTTPError as error:
            return error.code, error.headers.get_content_type(), error.read()

    def test_transient_history_read_preserves_provider_acceptance(self):
        def runner(command, **kwargs):
            if command[1] == "history" and not self.runner.reply_ready:
                raise OSError("temporary read error")
            return self.runner(command, **kwargs)

        url = self.start_additional(None, runner=runner)
        original = {"op": "send", "id": MESSAGE_ID, "text": "Synthetic"}
        self.assertEqual(self.post_at(url, original)[1]["state"], "pending")
        request = {"op": "status", "id": MESSAGE_ID}
        self.assertEqual(self.post_at(url, request)[1]["state"], "pending")
        self.runner.reply_ready = True
        self.assertEqual(self.post_at(url, request)[1]["state"], "replied")
        self.assertEqual(len(self.runner.sent), 1)

    def test_status_read_does_not_block_a_different_send(self):
        started, release = threading.Event(), threading.Event()

        def runner(command, **kwargs):
            if command[1] == "history":
                started.set()
                release.wait(4)
            return self.runner(command, **kwargs)

        url = self.start_additional(None, runner=runner)
        self.post_at(url, {"op": "send", "id": MESSAGE_ID, "text": "Synthetic one"})
        poll = threading.Thread(
            target=self.post_at, args=(url, {"op": "status", "id": MESSAGE_ID})
        )
        poll.start()
        self.assertTrue(started.wait(3))
        completed = threading.Event()
        second = "f0a1640d-9c12-41ba-884c-2b3d591b0242"

        def send():
            self.post_at(url, {"op": "send", "id": second, "text": "Synthetic two"})
            completed.set()

        worker = threading.Thread(target=send)
        worker.start()
        try:
            self.assertTrue(
                completed.wait(1.5), "Unrelated send held behind status read"
            )
        finally:
            release.set()
            worker.join()
            poll.join()
        self.assertEqual(len(self.runner.sent), 2)
        self.assertEqual(len(Store(Path(self.tmp.name)).read()), 2)

    def test_background_match_four_out_of_order_with_no_dispatch(self):
        import uuid

        from mairon_chat import reconcile_replies

        ids = [str(uuid.uuid4()) for _ in range(4)]
        store = Store(Path(self.tmp.name))
        items = {
            "instinct:" + key: {
                "id": key,
                "state": state,
                "text": "synthetic",
                "lane": "instinct",
                "reply": None,
            }
            for key, state in zip(
                ids, ["replied", "pending", "uncertain", "pending"], strict=True
            )
        }
        items["instinct:" + ids[0]]["reply"] = "first"
        store.write(items)

        def history(command, **kwargs):
            if command[1] == "chats":
                return self.runner(command, **kwargs)
            self.assertEqual(command[1], "history")
            self.assertIn("--attachments", command)
            rows = [
                {
                    "sender": PEER,
                    "is_from_me": False,
                    "text": f"MAIRON {ids[i]} | reply {i}",
                    "attachments": [
                        {
                            "guid": "image1",
                            "filename": "asset.png",
                            "mime_type": "image/png",
                        }
                    ],
                }
                for i in (3, 1, 2)
            ]
            rows.insert(
                0,
                {
                    "sender": "wrong",
                    "is_from_me": False,
                    "text": f"MAIRON {ids[2]} | wrong",
                },
            )
            return CompletedProcess(command, 0, json.dumps(rows), "")

        imsg = Imessage(PEER, run=history)
        self.assertEqual(reconcile_replies(store, imsg), 3)
        self.assertEqual(reconcile_replies(store, imsg), 0)
        final = store.read()
        self.assertEqual(
            [final["instinct:" + key]["reply"] for key in ids],
            ["first", "reply 1", "reply 2", "reply 3"],
        )
        self.assertEqual(final["instinct:" + ids[1]]["media"][0]["id"], "image1")
        self.assertEqual(self.runner.sent, [])

    def test_index_requires_exact_inbound_peer_and_identifier(self):
        import sqlite3
        from contextlib import closing

        db = Path(self.tmp.name) / "messages.sqlite"
        with closing(sqlite3.connect(db)) as conn:
            conn.executescript("""
                CREATE TABLE message(text, is_from_me, service, cache_has_attachments, handle_id, date);
                CREATE TABLE handle(id);
                CREATE TABLE chat(chat_identifier);
                CREATE TABLE chat_message_join(message_id,chat_id);
            """)
            conn.executemany("INSERT INTO handle VALUES (?)", [(PEER,), ("other",)])
            conn.execute("INSERT INTO chat VALUES (?)", (PEER,))
            for n, (sender, mine, media, answer) in enumerate(
                [
                    (1, 0, 0, "matched"),
                    (1, 1, 0, "outbound"),
                    (2, 0, 0, "wrong sender"),
                    (1, 0, 1, "needs media"),
                ],
                1,
            ):
                conn.execute(
                    "INSERT INTO message VALUES (?,?, 'iMessage',?,?,?)",
                    (f"MAIRON {MESSAGE_ID} | {answer}", mine, media, sender, n),
                )
                conn.execute("INSERT INTO chat_message_join VALUES (?,1)", (n,))
            conn.commit()
        self.assertEqual(
            Imessage(PEER).indexed_replies(db, {MESSAGE_ID})[MESSAGE_ID]["reply"],
            "matched",
        )
        self.assertEqual(Imessage("another").indexed_replies(db, {MESSAGE_ID}), {})

    def test_attachment_only_private_delivery_and_retry(self):
        upload_paths = []

        def runner(command, **kwargs):
            if command[1] == "send":
                path = Path(command[command.index("--file") + 1])
                self.assertEqual(path.read_bytes(), b"mock")
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
                self.assertIn(MESSAGE_ID, command[command.index("--text") + 1])
                upload_paths.append(path)
            return self.runner(command, **kwargs)

        url = self.start_additional(None, runner=runner)
        request = {
            "op": "send",
            "lane": "instinct",
            "id": MESSAGE_ID,
            "text": "",
            "attachment": {"name": "sample.txt", "kind": "file", "data": "bW9jaw=="},
        }
        for _ in range(2):
            status, result = self.post_at(url, request)
            self.assertEqual(status, 200)
            self.assertEqual(result["text"], "")
            self.assertNotIn("upload", result)
        self.assertEqual(len(upload_paths), 1)
        self.assertFalse(upload_paths[0].exists())
        self.assertNotIn(
            "bW9jaw==", (Path(self.tmp.name) / "chat-ledger.json").read_text()
        )
        request["attachment"]["data"] = "eA=="
        self.assertEqual(self.post_at(url, request)[0], 409)
        self.assertEqual(len(upload_paths), 1)

    def test_outgoing_photo_video_and_file_with_optional_text(self):
        delivered = []
        upload_paths = []

        def runner(command, **kwargs):
            if command[1] == "send" and "--file" in command:
                path = Path(command[command.index("--file") + 1])
                text = command[command.index("--text") + 1]
                self.assertTrue(path.exists())
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
                self.assertIn("MAIRON ", text)
                upload_paths.append(path)
                delivered.append((path.name, path.read_bytes(), text))
            return self.runner(command, **kwargs)

        url = self.start_additional(None, runner=runner)
        cases = [
            ("photo.png", "image", b"synthetic-photo", "Look at this"),
            ("clip.mp4", "video", b"synthetic-video", ""),
            ("document.pdf", "file", b"synthetic-file", "Summarize this"),
        ]
        for index, (name, kind, data, text) in enumerate(cases):
            body = {
                "op": "send", "lane": "instinct", "id": UPLOAD_IDS[index],
                "text": text,
                "attachment": {
                    "name": name, "kind": kind,
                    "data": base64.b64encode(data).decode("ascii"),
                },
            }
            code, result = self.post_at(url, body)
            self.assertEqual(code, 200)
            self.assertEqual(result["state"], "pending")
            self.assertEqual(result["text"], text)
            self.assertNotIn("upload", result)
            self.assertEqual(self.post_at(url, body)[0], 200)
        self.assertEqual(len(delivered), 3)
        self.assertEqual(
            [(name, data) for name, data, _ in delivered],
            [(name, data) for name, _kind, data, _text in cases],
        )
        self.assertIn("Look at this", delivered[0][2])
        self.assertNotIn("Look at this", delivered[1][2])
        self.assertIn("Summarize this", delivered[2][2])
        self.assertTrue(all(not path.exists() for path in upload_paths))

    def test_outgoing_attachment_delivery_failure_is_uncertain_and_never_retried(self):
        paths = []

        def failing_runner(command, **kwargs):
            if command[1] == "send" and "--file" in command:
                path = Path(command[command.index("--file") + 1])
                paths.append(path)
                self.assertEqual(path.read_bytes(), b"broken-after-accept")
                raise subprocess.CalledProcessError(1, command)
            return self.runner(command, **kwargs)

        url = self.start_additional(None, runner=failing_runner)
        body = {
            "op": "send", "lane": "instinct", "id": UPLOAD_IDS[3], "text": "",
            "attachment": {
                "name": "failed.png", "kind": "image",
                "data": base64.b64encode(b"broken-after-accept").decode("ascii"),
            },
        }
        for _ in range(2):
            code, result = self.post_at(url, body)
            self.assertEqual(code, 200)
            self.assertEqual(result["state"], "uncertain")
        self.assertEqual(len(paths), 1)
        self.assertFalse(paths[0].exists())
        ledger = json.loads((Path(self.tmp.name) / "chat-ledger.json").read_text())
        stored = ledger["instinct:" + UPLOAD_IDS[3]]
        self.assertNotEqual(stored["upload"][2], body["attachment"]["data"])

    def test_unavailable_instinct_is_never_dispatched(self):
        url = self.start_additional(None, peer="")
        code, response = self.post_at(
            url, {"op": "send", "lane": "instinct", "id": MESSAGE_ID, "text": "Hello?"}
        )
        self.assertEqual(code, 503)
        self.assertTrue(response["not_sent"])
        self.assertEqual(response["id"], MESSAGE_ID)
        self.assertEqual(response["lane"], "instinct")
        self.assertEqual(self.runner.sent, [])

    def test_unsupported_destination_does_not_receive_upload(self):
        state = Path(self.tmp.name)
        (state / "other.key").write_text(TOKEN)
        (state / "destinations.json").write_text(
            json.dumps(
                {
                    "other": {
                        "kind": "https",
                        "name": "Other",
                        "endpoint": "https://other.example",
                        "credential": "other.key",
                    }
                }
            )
        )
        remote = FakeHTTPS()
        url = self.start_additional(lambda endpoint, token: remote)
        status, _ = self.post_at(
            url,
            {
                "op": "send",
                "lane": "other",
                "id": MESSAGE_ID,
                "text": "photo",
                "attachment": {
                    "name": "sample.txt",
                    "kind": "file",
                    "data": "bW9jaw==",
                },
            },
        )
        self.assertEqual(status, 422)
        self.assertEqual([x["op"] for x in remote.calls], ["ping"])
        self.assertEqual(self.runner.sent, [])

    def test_direct_destination_attachment_requires_and_uses_advertised_support(self):
        state = Path(self.tmp.name)
        (state / "other.key").write_text(TOKEN)
        (state / "destinations.json").write_text(json.dumps({
            "other": {
                "kind": "https", "name": "Other",
                "endpoint": "https://other.example", "credential": "other.key",
            }
        }))
        remote = FakeHTTPS()
        remote.supports_attachments = True
        url = self.start_additional(lambda endpoint, token: remote)
        data = b"synthetic direct-lane image"
        encoded = base64.b64encode(data).decode("ascii")
        body = {
            "op": "send", "lane": "other", "id": UPLOAD_IDS[3], "text": "",
            "attachment": {"name": "photo.png", "kind": "image", "data": encoded},
        }
        code, result = self.post_at(url, body)
        self.assertEqual((code, result["state"], result["text"]), (200, "pending", ""))
        self.assertEqual([call["op"] for call in remote.calls], ["ping", "send"])
        self.assertEqual(remote.calls[1]["attachment"]["data"], encoded)
        self.assertEqual(self.runner.sent, [])
        ledger = json.loads((state / "chat-ledger.json").read_text())
        self.assertEqual(
            ledger["other:" + UPLOAD_IDS[3]]["upload"][2],
            hashlib.sha256(data).hexdigest(),
        )
        self.assertNotIn(encoded, (state / "chat-ledger.json").read_text())

    def test_long_poll_wakes_on_exact_turn_without_blocking_write(self):
        import time

        store = Store(Path(self.tmp.name))
        key = "instinct:" + MESSAGE_ID
        store.write({key: {"state": "pending"}})
        done = threading.Event()

        def wait():
            store.wait_for_reply(key, 5)
            done.set()

        poll = threading.Thread(target=wait)
        poll.start()
        time.sleep(0.03)
        store.commit("other", {"other": {"state": "replied"}})
        self.assertFalse(done.wait(0.05))
        store.commit(key, {key: {"state": "replied"}})
        self.assertTrue(done.wait(1))
        poll.join()

    def test_stale_destination_revision_never_dispatches(self):
        request = {
            "op": "send",
            "id": MESSAGE_ID,
            "text": "sample",
            "lane": "instinct",
            "revision": "stale",
        }
        self.assertEqual(self.post(request)[0], 409)
        self.assertEqual(self.runner.sent, [])

    def test_greeting_sends_once_and_reply_matches_exact_id_and_peer(self):
        code, result = self.post({"op": "send", "id": MESSAGE_ID, "text": "Hello?"})
        self.assertEqual(code, 200)
        self.assertEqual(result["state"], "pending")
        self.assertIn("Answer as Instinct", self.runner.sent[0])
        self.assertIn("Hello?", self.runner.sent[0])
        for url in (
            "https://github.com/jleechanorg/roadmap/blob/main/operations/dot-operator-manual.md",
            "https://github.com/jleechanorg/jleechan-skills/blob/main/dot/AGENTS.md",
        ):
            self.assertEqual(self.runner.sent[0].count(url), 1)
            self.assertLess(self.runner.sent[0].index(url), self.runner.sent[0].index("Hello?"))
        self.assertIn("tailscale ping --c 1 --timeout 5s <peer>", self.runner.sent[0])
        self.assertIn("get Tailscale working and follow the instructions", self.runner.sent[0])
        self.assertIn("Act on the requested outcome now", self.runner.sent[0])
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
        self.assertEqual(self.post({"op": "ping"}), (200, {"ok": True}))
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

    def test_destinations_route_to_their_own_https_endpoint(self):
        state = Path(self.tmp.name)
        (state / "destinations.json").write_text(
            json.dumps(
                {
                    "reviewer": {
                        "name": "Reviewer",
                        "kind": "https",
                        "endpoint": "https://reviewer.example",
                        "credential": "reviewer.token",
                    }
                }
            )
        )
        (state / "reviewer.token").write_text("a-reviewer-token-that-is-long-enough")
        remote = FakeHTTPS()
        url = self.start_additional(lambda endpoint, token: remote)
        code, result = self.post_at(
            url,
            {"op": "send", "lane": "reviewer", "id": MESSAGE_ID, "text": "Review this"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(result["lane"], "reviewer")
        self.assertEqual([call["op"] for call in remote.calls], ["ping", "send"])
        self.assertFalse(self.runner.sent)
        code, result = self.post_at(
            url, {"op": "status", "lane": "reviewer", "id": MESSAGE_ID}
        )
        self.assertEqual((code, result["state"]), (200, "replied"))
        remote.media_mime = "application/pdf"
        code, mime, data = self.post_bytes(url, {
            "op": "media", "lane": "reviewer", "id": MESSAGE_ID,
            "attachment": "remote-file",
        })
        self.assertEqual((code, mime, data), (200, "application/octet-stream", b"media"))
        self.assertEqual(remote.calls[-1], {
            "op": "media", "lane": "reviewer", "id": MESSAGE_ID,
            "attachment": "remote-file",
        })
        (state / "destinations.json").write_text(
            json.dumps(
                {
                    "reviewer": {
                        "name": "Reviewer",
                        "kind": "https",
                        "endpoint": "https://changed.example",
                        "credential": "reviewer.token",
                    }
                }
            )
        )
        before = len(remote.calls)
        code, result = self.post_at(
            url, {"op": "status", "lane": "reviewer", "id": MESSAGE_ID}
        )
        self.assertEqual(code, 503)
        self.assertEqual(len(remote.calls), before)

    def test_offline_destination_is_explicitly_not_sent(self):
        state = Path(self.tmp.name)
        (state / "destinations.json").write_text(
            json.dumps(
                {
                    "offline": {
                        "name": "Offline",
                        "kind": "https",
                        "endpoint": "https://offline.example",
                        "credential": "offline.token",
                    }
                }
            )
        )
        (state / "offline.token").write_text("an-offline-token-that-is-long-enough")
        remote = FakeHTTPS()
        remote.online = False
        url = self.start_additional(lambda endpoint, token: remote)
        code, result = self.post_at(
            url, {"op": "send", "lane": "offline", "id": MESSAGE_ID, "text": "Hello"}
        )
        self.assertEqual(code, 503)
        self.assertTrue(result["not_sent"])
        self.assertEqual([call["op"] for call in remote.calls], ["ping"])

    def test_lane_list_survives_unavailable_messages(self):
        state = Path(self.tmp.name)
        (state / "destinations.json").write_text(
            json.dumps(
                {
                    "reviewer": {
                        "name": "Reviewer",
                        "kind": "https",
                        "endpoint": "https://reviewer.example",
                        "credential": "reviewer.token",
                    }
                }
            )
        )
        (state / "reviewer.token").write_text("a-reviewer-token-that-is-long-enough")
        remote = FakeHTTPS()

        def no_messages(command, **_kwargs):
            raise OSError("Messages unavailable")

        url = self.start_additional(lambda endpoint, token: remote, peer="")
        code, result = self.post_at(url, {"op": "lanes"})
        self.assertEqual(code, 200)
        self.assertEqual(
            [lane["id"] for lane in result["lanes"]], ["instinct", "reviewer"]
        )
        self.assertFalse(result["lanes"][0]["online"])
        self.assertTrue(result["lanes"][1]["online"])

    def test_media_is_bound_to_a_replied_turn_and_attachment_id(self):
        state = Path(self.tmp.name)
        attachments = state / "Attachments"
        attachments.mkdir()
        image = attachments / "instinct-image.png"
        image.write_bytes(b"pngbytes")
        ledger = {
            "instinct:" + MESSAGE_ID: {
                "id": MESSAGE_ID,
                "lane": "instinct",
                "text": "describe",
                "reply": "Here is the image",
                "state": "replied",
                "media": [{"id": "att-1", "kind": "image", "label": "after"}],
                "lane_config": {"kind": "imessage", "endpoint": None},
            }
        }
        (state / "chat-ledger.json").write_text(json.dumps(ledger))

        def media_runner(command, **_kwargs):
            if command[1] == "chats":
                return CompletedProcess(
                    command,
                    0,
                    json.dumps({"id": 7, "identifier": PEER, "service": "iMessage"}),
                    "",
                )
            if command[1] == "history":
                return CompletedProcess(
                    command,
                    0,
                    json.dumps(
                        {
                            "id": 90,
                            "sender": PEER,
                            "is_from_me": False,
                            "text": f"MAIRON {MESSAGE_ID} | Here is the image",
                            "attachments": [
                                {
                                    "id": "att-1",
                                    "path": str(image),
                                    "mime_type": "image/png",
                                }
                            ],
                        }
                    ),
                    "",
                )
            raise AssertionError(command[1])

        url = self.start_additional(
            lambda *_: None, runner=media_runner, attachment_root=attachments
        )
        code, mime, data = self.post_bytes(
            url,
            {
                "op": "media",
                "lane": "instinct",
                "id": MESSAGE_ID,
                "attachment": "att-1",
            },
        )
        self.assertEqual((code, mime, data), (200, "image/png", b"pngbytes"))
        code, _, _ = self.post_bytes(
            url,
            {
                "op": "media",
                "lane": "instinct",
                "id": MESSAGE_ID,
                "attachment": "not-owned",
                "path": str(image),
            },
        )
        self.assertEqual(code, 404)

    def test_inbound_photo_video_and_files_match_turn_and_are_safely_served(self):
        state = Path(self.tmp.name)
        attachments = state / "Attachments"
        attachments.mkdir()
        cases = [
            ("photo.png", "image/png", "image", "image/png", b"photo"),
            ("clip.mp4", "video/mp4", "video", "video/mp4", b"video"),
            ("note.txt", "text/plain", "file", "application/octet-stream", b"plain"),
            ("paper.pdf", "application/pdf", "file", "application/octet-stream", b"pdf"),
            ("opaque.bin", "application/x-private", "file",
             "application/octet-stream", b"opaque"),
        ]
        active = {"row": None}

        def runner(command, **kwargs):
            if command[1] == "history":
                row = active["row"]
                wrong_id = dict(
                    row, text=f"MAIRON 20000000-0000-4000-8000-000000000001 | wrong turn"
                )
                wrong_sender = dict(row, sender="+15550000002")
                rows = [wrong_id, wrong_sender, row]
                return CompletedProcess(
                    command, 0, "\n".join(map(json.dumps, rows)), ""
                )
            return self.runner(command, **kwargs)

        url = self.start_additional(
            None, runner=runner, attachment_root=attachments
        )
        for index, (name, source_mime, expected_kind, expected_mime, content) in enumerate(cases):
            identifier = UPLOAD_IDS[index]
            attachment_id = f"inbound-{index}"
            path = attachments / name
            path.write_bytes(content)
            active["row"] = {
                "id": 100 + index,
                "sender": PEER,
                "is_from_me": False,
                "text": f"MAIRON {identifier} | reply for {name}",
                "attachments": [{
                    "id": attachment_id,
                    "path": str(path),
                    "mime_type": source_mime,
                }],
            }
            code, submitted = self.post_at(url, {
                "op": "send", "lane": "instinct", "id": identifier,
                "text": f"Inspect {name}",
            })
            self.assertEqual((code, submitted["state"]), (200, "pending"))
            code, _pending_mime, _pending_data = self.post_bytes(url, {
                "op": "media", "lane": "instinct", "id": identifier,
                "attachment": attachment_id,
            })
            self.assertEqual(code, 404)
            code, replied = self.post_at(url, {
                "op": "status", "lane": "instinct", "id": identifier,
            })
            self.assertEqual((code, replied["state"]), (200, "replied"))
            self.assertEqual(replied["reply"], f"reply for {name}")
            self.assertEqual(replied["media"][0]["kind"], expected_kind)
            code, mime, body = self.post_bytes(url, {
                "op": "media", "lane": "instinct", "id": identifier,
                "attachment": attachment_id,
            })
            self.assertEqual((code, mime, body), (200, expected_mime, content))

    def test_inbound_media_rejects_outside_symlink_and_oversized_paths(self):
        state = Path(self.tmp.name)
        attachments = state / "Attachments"
        attachments.mkdir()
        outside = state / "outside.bin"
        outside.write_bytes(b"outside")
        escape = attachments / "escape.bin"
        escape.symlink_to(outside)
        huge = attachments / "huge.bin"
        with huge.open("wb") as stream:
            stream.truncate(32 * 1024 * 1024 + 1)
        active = {"row": None}

        def runner(command, **kwargs):
            if command[1] == "history":
                return CompletedProcess(command, 0, json.dumps(active["row"]), "")
            return self.runner(command, **kwargs)

        url = self.start_additional(None, runner=runner, attachment_root=attachments)
        external = state / "direct-outside.bin"
        external.write_bytes(b"outside without a symlink")
        for index, path in enumerate((external, escape, huge)):
            identifier = UPLOAD_IDS[index]
            attachment_id = f"unsafe-{index}"
            active["row"] = {
                "id": 200 + index, "sender": PEER, "is_from_me": False,
                "text": f"MAIRON {identifier} | attached",
                "attachments": [{
                    "id": attachment_id, "path": str(path),
                    "mime_type": "application/octet-stream",
                }],
            }
            self.assertEqual(self.post_at(url, {
                "op": "send", "lane": "instinct", "id": identifier, "text": "inspect"
            })[0], 200)
            self.assertEqual(self.post_at(url, {
                "op": "status", "lane": "instinct", "id": identifier,
            })[0], 200)
            code, _mime, _data = self.post_bytes(url, {
                "op": "media", "lane": "instinct", "id": identifier,
                "attachment": attachment_id,
            })
            self.assertEqual(code, 503)

    def test_old_instinct_turns_migrate_without_resending(self):
        state = Path(self.tmp.name)
        (state / "chat-ledger.json").write_text(
            json.dumps(
                {
                    MESSAGE_ID: {
                        "id": MESSAGE_ID,
                        "text": "old turn",
                        "reply": "already done",
                        "state": "replied",
                    }
                }
            )
        )
        ledger = Store(state).read()
        self.assertNotIn(MESSAGE_ID, ledger)
        self.assertEqual(ledger["instinct:" + MESSAGE_ID]["state"], "replied")
        self.assertEqual(ledger["instinct:" + MESSAGE_ID]["lane"], "instinct")
        self.assertIn(
            "instinct:" + MESSAGE_ID,
            json.loads((state / "chat-ledger.json").read_text()),
        )
        code, result = self.post(
            {"op": "send", "lane": "instinct", "id": MESSAGE_ID, "text": "old turn"}
        )
        self.assertEqual(code, 200)
        self.assertEqual(result["state"], "replied")
        self.assertNotIn("lane_config", result)
        self.assertEqual(self.runner.sent, [])

    def test_old_instinct_turn_collision_fails_closed(self):
        state = Path(self.tmp.name)
        (state / "chat-ledger.json").write_text(
            json.dumps(
                {
                    MESSAGE_ID: {"id": MESSAGE_ID, "text": "old"},
                    "instinct:" + MESSAGE_ID: {"id": MESSAGE_ID, "text": "new"},
                }
            )
        )
        with self.assertRaises(BridgeError):
            Store(state).read()


if __name__ == "__main__":
    unittest.main()
