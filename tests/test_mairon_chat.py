import base64
import hashlib
import importlib.util
import io
import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request
from pathlib import Path
from subprocess import CompletedProcess

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
from mairon_chat import REPLY, BridgeError, Imessage, Store, create_handler

CHAT_CLI_PATH = Path(__file__).parents[1] / ".claude/skills/mairon/scripts/chat.py"
CHAT_CLI_SPEC = importlib.util.spec_from_file_location("mairon_chat_cli", CHAT_CLI_PATH)
chat_cli = importlib.util.module_from_spec(CHAT_CLI_SPEC)
CHAT_CLI_SPEC.loader.exec_module(chat_cli)

PEER = "+15551234567"
TOKEN = "test-token-that-is-at-least-thirty-two-characters"
MESSAGE_ID = "f0a1640d-9c12-41ba-884c-2b3d591b0241"
OTHER_MESSAGE_ID = "0b6c2a51-7d43-4e8f-9a12-3c5d7e9f1b24"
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
        self.supports_attachments = False
        self.supports_multiple_attachments = False
        self.attachment_kinds = None
        self.max_attachments = None
        self.threaded_replies = False
        self.busy = False
        self.message_id_override = None
        self.reply_id_override = None

    def message_id(self, identifier):
        return self.message_id_override or "message-" + identifier

    def reply_id(self, identifier):
        return self.reply_id_override or "reply-" + identifier

    def request(self, body, timeout=8):
        self.calls.append(dict(body))
        if not self.online:
            raise BridgeError("destination is unreachable")
        if body["op"] == "ping":
            return {
                "ok": True,
                "lane": body["lane"],
                "attachments": self.supports_attachments,
                "multiple_attachments": self.supports_multiple_attachments,
                "attachment_kinds": self.attachment_kinds,
                **({"max_attachments": self.max_attachments} if self.max_attachments is not None else {}),
                "threaded_replies": self.threaded_replies,
                **({"busy": True} if self.busy else {}),
            }
        if body["op"] == "send":
            self.texts[body["id"]] = body["text"]
            return {
                "id": body["id"],
                "lane": body["lane"],
                "text": body["text"],
                "reply": None,
                "state": "pending",
                "message_id": self.message_id(body["id"]),
                "reply_id": self.reply_id(body["id"]),
            }
        if body["op"] == "status":
            return {
                "id": body["id"],
                "lane": body["lane"],
                "text": self.texts.get(body["id"], "Hi"),
                "reply": "Hi there",
                "state": "replied",
                "media": [{"id": "remote-file", "kind": "file", "label": None}],
                "message_id": self.message_id(body["id"]),
                "reply_id": self.reply_id(body["id"]),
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

    def start_additional(
        self, factory, peer=PEER, runner=None, attachment_root=None, dot_factory=None
    ):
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
                dot_factory=dot_factory,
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

    def test_concurrent_send_and_transient_status_error_keep_one_timeline(self):
        sending, release = threading.Event(), threading.Event()
        history_failures = [1]

        def runner(command, **kwargs):
            if command[1] == "send":
                sending.set()
                release.wait(4)
            if command[1] == "history" and history_failures[0]:
                history_failures[0] -= 1
                raise OSError("temporary read error")
            return self.runner(command, **kwargs)

        url = self.start_additional(None, runner=runner)
        results = {}
        sender = threading.Thread(
            target=lambda: results.update(
                send=self.post_at(url, {"op": "send", "id": MESSAGE_ID, "text": "Synthetic"})
            )
        )
        sender.start()
        self.assertTrue(sending.wait(3))
        status = threading.Thread(
            target=lambda: results.update(
                early=self.post_at(url, {"op": "status", "id": MESSAGE_ID})
            )
        )
        status.start()
        release.set()
        sender.join()
        status.join()
        self.assertEqual(results["send"][1]["state"], "pending")
        self.assertEqual(results["early"][0], 200)
        self.assertEqual(results["early"][1]["state"], "pending")
        self.runner.reply_ready = True
        history_failures[0] = 1
        self.assertEqual(
            self.post_at(url, {"op": "status", "id": MESSAGE_ID})[1]["state"], "pending"
        )
        self.assertEqual(
            self.post_at(url, {"op": "status", "id": MESSAGE_ID})[1]["state"], "replied"
        )
        self.assertEqual(len(self.runner.sent), 1)
        turn = Store(Path(self.tmp.name)).read()["instinct:" + MESSAGE_ID]
        stages = turn["timeline"]
        self.assertEqual(list(stages), ["dispatch", "accepted", "replied"])
        self.assertEqual(sorted(stages.values()), list(stages.values()))
        self.assertNotIn("timeline", self.post_at(url, {"op": "status", "id": MESSAGE_ID})[1])

    def test_status_exposes_sent_at_without_timeline(self):
        url = self.start_additional(None)
        self.post_at(url, {"op": "send", "id": MESSAGE_ID, "text": "Synthetic"})
        body = self.post_at(url, {"op": "status", "id": MESSAGE_ID})[1]
        self.assertEqual(body["state"], "pending")
        self.assertNotIn("timeline", body)
        self.assertNotIn("message_guid", body)
        sent_at = body.get("sent_at")
        self.assertIsInstance(sent_at, (int, float))
        turn = Store(Path(self.tmp.name)).read()["instinct:" + MESSAGE_ID]
        self.assertEqual(sent_at, turn["timeline"]["accepted"])

    def test_stale_turn_with_delivery_error_marks_failed_once(self):
        import sqlite3
        import time

        from mairon_chat import reconcile_failures

        key = "f0a1640d-9c12-41ba-884c-2b3d591b0242"
        store = Store(Path(self.tmp.name))
        old = time.time() - 400
        store.write({
            "instinct:" + key: {
                "id": key, "state": "pending", "text": "synthetic", "lane": "instinct",
                "reply": None, "message_guid": "GUID-1",
                "timeline": {"dispatch": old, "accepted": old},
            }
        })
        db = Path(self.tmp.name) / "chat.db"
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE message (guid TEXT, error INTEGER, is_from_me INTEGER)")
        conn.execute("INSERT INTO message VALUES ('GUID-1', 550, 1)")
        conn.commit()
        conn.close()
        imsg = Imessage(PEER)
        self.assertEqual(reconcile_failures(store, imsg, database=db), 1)
        turn = store.read()["instinct:" + key]
        self.assertEqual(turn["state"], "failed")
        self.assertIn("failed", turn["timeline"])
        self.assertIsNone(turn["reply"])
        self.assertEqual(reconcile_failures(store, imsg, database=db), 0)
        self.assertEqual(store.read()["instinct:" + key]["state"], "failed")

    def test_recent_and_clean_turns_stay_pending(self):
        import sqlite3
        import time

        from mairon_chat import reconcile_failures

        fresh = "f0a1640d-9c12-41ba-884c-2b3d591b0242"
        clean = "1c7f6f7d-7d1b-4f5f-9a6c-0d2d5f6b0243"
        store = Store(Path(self.tmp.name))
        store.write({
            "instinct:" + fresh: {
                "id": fresh, "state": "pending", "text": "a", "lane": "instinct",
                "reply": None, "message_guid": "GUID-2",
                "timeline": {"dispatch": time.time() - 30},
            },
            "instinct:" + clean: {
                "id": clean, "state": "pending", "text": "b", "lane": "instinct",
                "reply": None, "message_guid": "GUID-3",
                "timeline": {"dispatch": time.time() - 4000},
            },
        })
        db = Path(self.tmp.name) / "chat2.db"
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE message (guid TEXT, error INTEGER, is_from_me INTEGER)")
        conn.execute("INSERT INTO message VALUES ('GUID-2', 550, 1)")
        conn.execute("INSERT INTO message VALUES ('GUID-3', 0, 1)")
        conn.commit()
        conn.close()
        imsg = Imessage(PEER)
        self.assertEqual(reconcile_failures(store, imsg, database=db), 0)
        final = store.read()
        self.assertEqual(final["instinct:" + fresh]["state"], "pending")
        self.assertEqual(final["instinct:" + clean]["state"], "pending")

    def test_non_echoing_reply_never_matches_and_stays_pending(self):
        # Reproduces the 2026-12-15 incident: an answer carrying a fresh
        # correlation id instead of echoing the turn id cannot be reconciled
        # by exact matching, and no heuristic may associate it.
        import uuid

        from mairon_chat import reconcile_replies

        turn = str(uuid.uuid4())
        other = str(uuid.uuid4())
        store = Store(Path(self.tmp.name))
        store.write({
            "instinct:" + turn: {
                "id": turn, "state": "pending", "text": "synthetic", "lane": "instinct",
                "reply": None,
            }
        })

        def history(command, **kwargs):
            if command[1] == "chats":
                return self.runner(command, **kwargs)
            self.assertEqual(command[1], "history")
            rows = [{"sender": PEER, "is_from_me": False,
                     "text": f"MAIRON {other} | answer without the original id",
                     "attachments": []}]
            return CompletedProcess(command, 0, json.dumps(rows), "")

        imsg = Imessage(PEER, run=history)
        self.assertEqual(reconcile_replies(store, imsg), 0)
        self.assertEqual(reconcile_replies(store, imsg, full=True), 0)
        final = store.read()["instinct:" + turn]
        self.assertEqual(final["state"], "pending")
        self.assertIsNone(final["reply"])

    def test_missing_or_unknown_delivery_error_data_fails_safe(self):
        import sqlite3
        import time

        from mairon_chat import reconcile_failures

        absent = str(__import__("uuid").uuid4())
        nullrow = str(__import__("uuid").uuid4())
        store = Store(Path(self.tmp.name))
        old = time.time() - 4000
        store.write({
            "instinct:" + absent: {
                "id": absent, "state": "pending", "text": "a", "lane": "instinct",
                "reply": None, "message_guid": "GUID-ABSENT",
                "timeline": {"dispatch": old},
            },
            "instinct:" + nullrow: {
                "id": nullrow, "state": "pending", "text": "b", "lane": "instinct",
                "reply": None, "message_guid": "GUID-NULL",
                "timeline": {"dispatch": old},
            },
        })
        db = Path(self.tmp.name) / "chat3.db"
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE message (guid TEXT, error INTEGER, is_from_me INTEGER)")
        conn.execute("INSERT INTO message VALUES ('GUID-NULL', NULL, 1)")
        conn.commit()
        conn.close()
        imsg = Imessage(PEER)
        self.assertEqual(reconcile_failures(store, imsg, database=db), 0)
        final = store.read()
        self.assertEqual(final["instinct:" + absent]["state"], "pending")
        self.assertEqual(final["instinct:" + nullrow]["state"], "pending")
        # An unknown schema must fail safe too.
        broken = Path(self.tmp.name) / "chat4.db"
        conn = sqlite3.connect(broken)
        conn.execute("CREATE TABLE message (guid TEXT)")
        conn.commit()
        conn.close()
        self.assertEqual(reconcile_failures(store, imsg, database=broken), 0)
        self.assertEqual(store.read()["instinct:" + absent]["state"], "pending")

    @staticmethod
    def _thread_edge_db(path, rows):
        import sqlite3

        conn = sqlite3.connect(path)
        conn.execute(
            "CREATE TABLE message(guid TEXT, text TEXT, attributedBody BLOB, is_from_me INTEGER,"
            " service TEXT, handle_id INTEGER, date INTEGER, thread_originator_guid TEXT,"
            " date_retracted INTEGER, associated_message_type INTEGER)"
        )
        conn.execute("CREATE TABLE handle(id TEXT)")
        conn.execute("CREATE TABLE chat(chat_identifier TEXT)")
        conn.execute("CREATE TABLE chat_message_join(message_id INTEGER, chat_id INTEGER)")
        conn.execute("INSERT INTO handle(rowid, id) VALUES (1, ?)", (PEER,))
        conn.execute("INSERT INTO chat(rowid, chat_identifier) VALUES (1, ?)", (PEER,))
        for i, row in enumerate(rows, start=1):
            conn.execute(
                "INSERT INTO message(rowid, guid, text, attributedBody, is_from_me, service,"
                " handle_id, date, thread_originator_guid, date_retracted,"
                " associated_message_type) VALUES (?,?,?,?,?,?,1,?,?,?,?)",
                (i, *row),
            )
            conn.execute("INSERT INTO chat_message_join VALUES (?, 1)", (i,))
        conn.commit()
        conn.close()
        return path

    def _edged_store(self, key, guid):
        store = Store(Path(self.tmp.name))
        store.write({
            "instinct:" + key: {
                "id": key, "state": "pending", "text": "synthetic", "lane": "instinct",
                "reply": None, "message_guid": guid,
            }
        })
        return store

    def test_native_reply_edge_resolves_pending_turn(self):
        import time

        from mairon_chat import reconcile_replies

        key = "f0a1640d-9c12-41ba-884c-2b3d591b0242"
        store = self._edged_store(key, "GUID-PARENT")
        db = self._thread_edge_db(Path(self.tmp.name) / "edge.db", [
            ("GUID-REPLY", "native answer text", None, 0, "iMessage",
             int(time.time()), "GUID-PARENT", 0, 0),
        ])
        imsg = Imessage(PEER)
        self.assertEqual(reconcile_replies(store, imsg, indexed_only=True, database=db), 1)
        turn = store.read()["instinct:" + key]
        self.assertEqual(turn["state"], "replied")
        self.assertEqual(turn["reply"], "native answer text")

    def test_tapback_edit_and_retraction_never_count_as_reply_edges(self):
        import time

        from mairon_chat import reconcile_replies

        key = "f0a1640d-9c12-41ba-884c-2b3d591b0242"
        store = self._edged_store(key, "GUID-PARENT")
        now = int(time.time())
        db = self._thread_edge_db(Path(self.tmp.name) / "notedge.db", [
            # Tapback: associated guid points at the parent but no reply edge.
            ("GUID-TAP", 'Loved "synthetic"', None, 0, "iMessage", now, None, 0, 2000),
            # Retracted native reply.
            ("GUID-RET", "taken back", None, 0, "iMessage", now, "GUID-PARENT", now, 0),
            # Reply edge in a different chat/sender row is excluded by the join.
            ("GUID-OTHER", "elsewhere", None, 1, "iMessage", now, "GUID-PARENT", 0, 0),
        ])
        imsg = Imessage(PEER)
        self.assertEqual(reconcile_replies(store, imsg, indexed_only=True, database=db), 0)
        turn = store.read()["instinct:" + key]
        self.assertEqual(turn["state"], "pending")
        self.assertIsNone(turn["reply"])

    def test_multiple_or_blank_reply_edges_stay_unresolved(self):
        import time

        from mairon_chat import reconcile_replies

        key = "f0a1640d-9c12-41ba-884c-2b3d591b0242"
        store = self._edged_store(key, "GUID-PARENT")
        now = int(time.time())
        db = self._thread_edge_db(Path(self.tmp.name) / "multi.db", [
            ("GUID-R1", "first", None, 0, "iMessage", now, "GUID-PARENT", 0, 0),
            ("GUID-R2", "second", None, 0, "iMessage", now + 1, "GUID-PARENT", 0, 0),
        ])
        imsg = Imessage(PEER)
        self.assertEqual(reconcile_replies(store, imsg, indexed_only=True, database=db), 0)
        self.assertEqual(store.read()["instinct:" + key]["state"], "pending")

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
                CREATE TABLE message(text, is_from_me, service, cache_has_attachments, handle_id, date, attributedBody);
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
                    "INSERT INTO message (text, is_from_me, service, cache_has_attachments,"
                    " handle_id, date) VALUES (?,?, 'iMessage',?,?,?)",
                    (f"MAIRON {MESSAGE_ID} | {answer}", mine, media, sender, n),
                )
                conn.execute("INSERT INTO chat_message_join VALUES (?,1)", (n,))
            conn.commit()
        self.assertEqual(
            Imessage(PEER).indexed_replies(db, {MESSAGE_ID})[MESSAGE_ID]["reply"],
            "matched",
        )
        self.assertEqual(Imessage("another").indexed_replies(db, {MESSAGE_ID}), {})
        # A reply whose text lives only in attributedBody, earlier than the plain one, wins.
        body = f"MAIRON {MESSAGE_ID} | typed".encode()
        with closing(sqlite3.connect(db)) as conn:
            conn.execute(
                "INSERT INTO message (text, is_from_me, service, cache_has_attachments, handle_id,"
                " date, attributedBody) VALUES (NULL, 0, 'iMessage', 0, 1, 0, ?)",
                (b"\x01NSString\x01\x94\x84\x01+" + bytes([len(body)]) + body,),
            )
            conn.execute("INSERT INTO chat_message_join VALUES (5, 1)")
            conn.commit()
        self.assertEqual(
            Imessage(PEER).indexed_replies(db, {MESSAGE_ID})[MESSAGE_ID]["reply"], "typed"
        )

    def test_app_history_skips_oversized_first_reply_across_cli_status_and_poll(self):
        from mairon_chat import poll_tick, reconcile_replies

        oversized = ("é" * 32768) + "x"
        valid = "é" * 32768
        self.assertEqual(len(oversized.encode("utf-8")), 65537)
        self.assertEqual(len(valid.encode("utf-8")), 65536)

        rows_state = {"rows": []}

        def runner(command, **_kwargs):
            if command[1] == "send":
                if UPLOAD_IDS[0] in command[-1]:
                    raise subprocess.CalledProcessError(1, command)
                return self.runner(command)
            if command[1] == "history":
                return CompletedProcess(
                    command, 0, "\n".join(map(json.dumps, rows_state["rows"])), ""
                )
            return self.runner(command)

        url = self.start_additional(None, runner=runner)
        revision = next(
            row["revision"]
            for row in self.post_at(url, {"op": "lanes"})[1]["lanes"]
            if row["id"] == "instinct"
        )
        scope = {"lane": "instinct", "revision": revision}
        uncertain_id = UPLOAD_IDS[0]
        pending_id = UPLOAD_IDS[1]
        self.assertEqual(
            self.post_at(
                url,
                {**scope, "op": "app_send", "id": uncertain_id, "text": "Uncertain turn"},
            )[1]["state"],
            "uncertain",
        )
        self.assertEqual(
            self.post_at(
                url,
                {**scope, "op": "app_send", "id": pending_id, "text": "Pending turn"},
            )[1]["state"],
            "pending",
        )

        # Phase 1: one oversized reply only (plus wrong-sender / wrong-id admissible noise).
        rows_state["rows"] = [
            {"sender": PEER, "is_from_me": False, "text": f"MAIRON {uncertain_id} | {oversized}"},
            {"sender": PEER, "is_from_me": False, "text": f"MAIRON {pending_id} | {oversized}"},
            {"sender": "+15550000000", "is_from_me": False, "text": f"MAIRON {uncertain_id} | wrong sender"},
            {"sender": PEER, "is_from_me": False, "text": f"MAIRON {OTHER_MESSAGE_ID} | wrong id"},
        ]
        self.assertEqual(
            self.post_at(url, {**scope, "op": "status", "id": uncertain_id})[1]["state"],
            "uncertain",
        )
        store = Store(Path(self.tmp.name))
        imsg = Imessage(PEER, run=runner)
        self.assertEqual(reconcile_replies(store, imsg, full=True), 0)
        self.assertEqual(poll_tick(store, imsg), 0)
        self.assertEqual(
            [row["id"] for row in self.post_at(url, {**scope, "op": "app_history"})[1]["entries"]],
            [pending_id],
        )

        # Phase 2: admissible answer arrives behind the oversized first match.
        rows_state["rows"].extend([
            {"sender": PEER, "is_from_me": False, "text": f"MAIRON {uncertain_id} | {valid}"},
            {"sender": PEER, "is_from_me": False, "text": f"MAIRON {pending_id} | {valid}"},
        ])
        code, status_uncertain = self.post_at(
            url, {**scope, "op": "status", "id": uncertain_id}
        )
        self.assertEqual((code, status_uncertain["state"]), (200, "replied"))
        self.assertEqual(status_uncertain["reply_id"], uncertain_id + ":reply")

        self.assertEqual(poll_tick(store, imsg), 1)
        history_entries = {
            row["id"]: row
            for row in self.post_at(url, {**scope, "op": "app_history"})[1]["entries"]
        }
        self.assertEqual(history_entries[uncertain_id]["answer"], valid)
        self.assertEqual(history_entries[pending_id]["answer"], valid)

        # Phase 3: conflicting replay must preserve the previously accepted answer.
        rows_state["rows"] = [
            {"sender": PEER, "is_from_me": False, "text": f"MAIRON {uncertain_id} | replacement"},
            {"sender": PEER, "is_from_me": False, "text": f"MAIRON {pending_id} | replacement"},
        ]
        self.assertEqual(reconcile_replies(store, imsg, full=True), 0)
        self.assertEqual(poll_tick(store, imsg), 0)
        self.assertEqual(
            self.post_at(url, {**scope, "op": "status", "id": uncertain_id})[1]["state"],
            "replied",
        )
        final_entries = {
            row["id"]: row
            for row in self.post_at(url, {**scope, "op": "app_history"})[1]["entries"]
        }
        self.assertEqual(final_entries[uncertain_id]["answer"], valid)
        self.assertEqual(final_entries[pending_id]["answer"], valid)

    def test_app_history_indexed_read_skips_oversized_and_falls_back(self):
        from contextlib import closing
        from mairon_chat import poll_tick, reconcile_replies

        oversized = ("é" * 32768) + "x"
        valid = "é" * 32768
        home = Path(self.tmp.name) / "isolated-home"
        db = home / "Library" / "Messages" / "chat.db"
        db.parent.mkdir(parents=True)

        def init_db(rows):
            with closing(sqlite3.connect(db)) as conn:
                conn.executescript("""
                    CREATE TABLE IF NOT EXISTS chat(chat_identifier TEXT, service_name TEXT, style INT);
                    CREATE TABLE IF NOT EXISTS handle(id TEXT);
                    CREATE TABLE IF NOT EXISTS chat_message_join(chat_id INT, message_id INT);
                    CREATE TABLE IF NOT EXISTS message(text TEXT, is_from_me INT, service TEXT,
                        cache_has_attachments INT, handle_id INT, date INT, attributedBody BLOB);
                    DELETE FROM chat;
                    DELETE FROM handle;
                    DELETE FROM chat_message_join;
                    DELETE FROM message;
                """)
                conn.execute("INSERT INTO chat VALUES (?, 'iMessage', 45)", (PEER,))
                conn.executemany("INSERT INTO handle VALUES (?)", [(PEER,), ("+15550000000",)])
                for rowid, (sender_id, text) in enumerate(rows, start=1):
                    conn.execute(
                        "INSERT INTO message(rowid, text, is_from_me, service, cache_has_attachments,"
                        " handle_id, date, attributedBody) VALUES (?, ?, 0, 'iMessage', 0, ?, ?, NULL)",
                        (rowid, text, sender_id, rowid),
                    )
                    conn.execute("INSERT INTO chat_message_join VALUES (1, ?)", (rowid,))
                conn.commit()

        history_rows = []

        def fake_subprocess_run(command, **_kwargs):
            if command[1] == "history":
                return CompletedProcess(
                    command, 0, "\n".join(map(json.dumps, history_rows)), ""
                )
            return self.runner(command)

        with mock.patch.dict("os.environ", {"HOME": str(home)}), \
             mock.patch.object(Path, "home", return_value=home), \
             mock.patch("mairon_chat.subprocess.run", fake_subprocess_run):
            # Subtest A: indexed read finds valid reply behind oversized row within LIMIT 4.
            app_id = UPLOAD_IDS[2]
            init_db([
                (1, f"MAIRON {app_id} | {oversized}"),
                (2, f"MAIRON {app_id} | wrong sender"),
            ])
            store = Store(Path(self.tmp.name) / "state-a")
            store.write({
                "instinct:" + app_id: {
                    "id": app_id, "lane": "instinct", "text": "q", "reply": None,
                    "state": "pending", "app_history": True,
                    "lane_config": {"kind": "imessage", "endpoint": None},
                    "timeline": {"accepted": 1},
                }
            })
            imsg = Imessage(PEER, run=fake_subprocess_run)
            self.assertEqual(reconcile_replies(store, imsg, indexed_only=True, database=db), 0)
            self.assertEqual(store.read()["instinct:" + app_id]["state"], "pending")

            init_db([
                (1, f"MAIRON {app_id} | {oversized}"),
                (2, f"MAIRON {app_id} | wrong sender"),
                (1, f"MAIRON {app_id} | {valid}"),
            ])
            self.assertEqual(reconcile_replies(store, imsg, indexed_only=True, database=db), 1)
            self.assertEqual(store.read()["instinct:" + app_id]["reply"], valid)

            # Subtest B: status over HTTP resolves via indexed read without CLI history.
            state_b = Path(self.tmp.name) / "state-b"
            state_b.mkdir()
            url = (
                f"http://127.0.0.1:"
                + str(
                    self._start_real_runner_handler(state_b, fake_subprocess_run).server_port
                )
                + "/v1/chat"
            )
            revision = next(
                row["revision"]
                for row in self.post_at(url, {"op": "lanes"})[1]["lanes"]
                if row["id"] == "instinct"
            )
            scope = {"lane": "instinct", "revision": revision}
            status_id = UPLOAD_IDS[3]
            self.assertEqual(
                self.post_at(url, {**scope, "op": "app_send", "id": status_id, "text": "Indexed status"})[0],
                200,
            )
            init_db([(1, f"MAIRON {status_id} | {oversized}")])
            history_rows[:] = [
                {"sender": PEER, "is_from_me": False, "text": f"MAIRON {status_id} | {oversized}"}
            ]
            self.assertEqual(
                self.post_at(url, {**scope, "op": "status", "id": status_id})[1]["state"],
                "pending",
            )
            init_db([
                (1, f"MAIRON {status_id} | {oversized}"),
                (1, f"MAIRON {status_id} | {valid}"),
            ])
            history_rows[:] = []  # CLI history empty; must succeed from indexed chat.db alone.
            self.assertEqual(
                self.post_at(url, {**scope, "op": "status", "id": status_id})[1]["state"],
                "replied",
            )
            self.assertEqual(
                self.post_at(url, {**scope, "op": "app_history"})[1]["entries"][0]["answer"],
                valid,
            )

            # Subtest C: LIMIT 4 exhausted by oversized rows falls back to CLI history via status and poll_tick.
            state_c_http = Path(self.tmp.name) / "state-c-http"
            state_c_http.mkdir()
            url_c = (
                "http://127.0.0.1:"
                + str(
                    self._start_real_runner_handler(state_c_http, fake_subprocess_run).server_port
                )
                + "/v1/chat"
            )
            fallback_id = UPLOAD_IDS[4]
            init_db([(1, f"MAIRON {fallback_id} | {oversized}")] * 4)
            history_rows[:] = [
                {"sender": PEER, "is_from_me": False, "text": f"MAIRON {fallback_id} | {oversized}"},
            ] * 4 + [
                {"sender": PEER, "is_from_me": False, "text": f"MAIRON {fallback_id} | {valid}"},
            ]
            self.assertEqual(
                self.post_at(url_c, {**scope, "op": "app_send", "id": fallback_id, "text": "Fallback turn"})[0],
                200,
            )
            self.assertEqual(
                self.post_at(url_c, {**scope, "op": "status", "id": fallback_id})[1]["state"],
                "replied",
            )
            entries_c = {
                row["id"]: row
                for row in self.post_at(url_c, {**scope, "op": "app_history"})[1]["entries"]
            }
            self.assertEqual(entries_c[fallback_id]["answer"], valid)

            poll_id = OTHER_MESSAGE_ID
            init_db([(1, f"MAIRON {poll_id} | {oversized}")] * 4)
            history_rows[:] = [
                {"sender": PEER, "is_from_me": False, "text": f"MAIRON {poll_id} | {oversized}"},
            ] * 4 + [
                {"sender": PEER, "is_from_me": False, "text": f"MAIRON {poll_id} | {valid}"},
            ]
            store_c = Store(Path(self.tmp.name) / "state-c")
            store_c.write({
                "instinct:" + poll_id: {
                    "id": poll_id, "lane": "instinct", "text": "p", "reply": None,
                    "state": "pending", "app_history": True,
                    "lane_config": {"kind": "imessage", "endpoint": None},
                    "timeline": {"accepted": 1},
                }
            })
            self.assertEqual(poll_tick(store_c, Imessage(PEER, run=fake_subprocess_run)), 1)
            self.assertEqual(store_c.read()["instinct:" + poll_id]["reply"], valid)

    def _start_real_runner_handler(self, state, runner):
        from http.server import ThreadingHTTPServer

        server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            create_handler(state, TOKEN, PEER, runner),
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        return server

    def test_non_app_turn_still_accepts_oversized_first_reply(self):
        from contextlib import closing
        from mairon_chat import reconcile_replies

        oversized = ("é" * 32768) + "x"
        valid = "é" * 32768
        home = Path(self.tmp.name) / "isolated-home-non-app"
        db = home / "Library" / "Messages" / "chat.db"
        db.parent.mkdir(parents=True)
        with closing(sqlite3.connect(db)) as conn:
            conn.executescript("""
                CREATE TABLE chat(chat_identifier TEXT, service_name TEXT, style INT);
                CREATE TABLE handle(id TEXT);
                CREATE TABLE chat_message_join(chat_id INT, message_id INT);
                CREATE TABLE message(text TEXT, is_from_me INT, service TEXT,
                    cache_has_attachments INT, handle_id INT, date INT, attributedBody BLOB);
            """)
            conn.execute("INSERT INTO chat VALUES (?, 'iMessage', 45)", (PEER,))
            conn.execute("INSERT INTO handle VALUES (?)", (PEER,))
            for rowid, answer in enumerate((oversized, valid), start=1):
                conn.execute(
                    "INSERT INTO message(rowid, text, is_from_me, service, cache_has_attachments,"
                    " handle_id, date, attributedBody) VALUES (?, ?, 0, 'iMessage', 0, 1, ?, NULL)",
                    (rowid, f"MAIRON {MESSAGE_ID} | {answer}", rowid),
                )
                conn.execute("INSERT INTO chat_message_join VALUES (1, ?)", (rowid,))
            conn.commit()

        # Indexed read on non-app turn keeps first oversized match.
        self.assertEqual(
            Imessage(PEER).indexed_replies(db, {MESSAGE_ID})[MESSAGE_ID]["reply"],
            oversized,
        )

        # CLI / status on non-app turn keeps first oversized match.
        def cli_runner(command, **_kwargs):
            if command[1] == "history":
                rows = [
                    {"sender": PEER, "is_from_me": False, "text": f"MAIRON {MESSAGE_ID} | {oversized}"},
                    {"sender": PEER, "is_from_me": False, "text": f"MAIRON {MESSAGE_ID} | {valid}"},
                ]
                return CompletedProcess(command, 0, "\n".join(map(json.dumps, rows)), "")
            return self.runner(command)

        url = self.start_additional(None, runner=cli_runner)
        self.assertEqual(
            self.post_at(url, {"op": "send", "id": MESSAGE_ID, "text": "Legacy turn"})[0],
            200,
        )
        code, status = self.post_at(url, {"op": "status", "id": MESSAGE_ID})
        self.assertEqual((code, status["state"], status["reply"]), (200, "replied", oversized))
        self.assertEqual(
            reconcile_replies(Store(Path(self.tmp.name)), Imessage(PEER, run=cli_runner), full=True),
            0,
        )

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
                self.assertEqual(command[2:6], ["--chat-id", "7", "--service", "imessage"])
                self.assertEqual(command.count("--file"), 1)
                self.assertNotIn("--to", command)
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

    def test_mixed_https_attachments_use_one_turn_and_keep_order_on_retry(self):
        state = Path(self.tmp.name)
        (state / "remote.key").write_text(TOKEN)
        (state / "destinations.json").write_text(json.dumps({
            "vision": {
                "kind": "https", "name": "Vision",
                "endpoint": "https://vision.example", "credential": "remote.key",
            }
        }))
        remote = FakeHTTPS()
        remote.supports_attachments = True
        remote.supports_multiple_attachments = True
        remote.attachment_kinds = ["image", "video", "file"]
        url = self.start_additional(lambda *_: remote)
        body = {
            "op": "send", "lane": "vision", "id": UPLOAD_IDS[1],
            "text": "Compare these",
            "attachments": [
                {"name": "front.png", "kind": "image",
                 "data": base64.b64encode(b"front").decode("ascii")},
                {"name": "walkthrough.mp4", "kind": "video",
                 "data": base64.b64encode(b"walkthrough").decode("ascii")},
                {"name": "notes.pdf", "kind": "file",
                 "data": base64.b64encode(b"notes").decode("ascii")},
            ],
        }
        code, sent = self.post_at(url, body)
        self.assertEqual((code, sent["state"], sent["text"]), (200, "pending", "Compare these"))
        self.assertEqual(sent["id"], UPLOAD_IDS[1])
        first_send = remote.calls[1]
        self.assertEqual(first_send["op"], "send")
        self.assertEqual(first_send["id"], UPLOAD_IDS[1])
        self.assertEqual(first_send["attachments"], body["attachments"])
        retry_code, retry = self.post_at(url, body)
        self.assertEqual((retry_code, retry["id"]), (200, UPLOAD_IDS[1]))
        self.assertEqual([call["op"] for call in remote.calls], ["ping", "send", "status"])
        self.assertFalse(self.runner.sent)
        ledger = json.loads((state / "chat-ledger.json").read_text())
        signature = ledger["vision:" + UPLOAD_IDS[1]]["upload"]
        self.assertEqual([entry[:2] for entry in signature], [
            ["front.png", "image"], ["walkthrough.mp4", "video"], ["notes.pdf", "file"]
        ])

    def test_https_twenty_requires_the_advertised_limit_and_dispatches_once(self):
        state = Path(self.tmp.name)
        (state / "remote.key").write_text(TOKEN)
        (state / "destinations.json").write_text(json.dumps({
            "vision": {"kind": "https", "name": "Vision", "endpoint": "https://vision.example",
                       "credential": "remote.key"}
        }))
        remote = FakeHTTPS()
        remote.supports_attachments = remote.supports_multiple_attachments = True
        remote.attachment_kinds = ["image"]
        url = self.start_additional(lambda *_: remote)
        uploads = [{"name": f"frame-{i:02d}.png", "kind": "image", "data": "eA=="}
                   for i in range(21)]
        request = {"op": "send", "lane": "vision", "id": UPLOAD_IDS[0], "text": "Compare frames",
                   "attachments": uploads[:20]}
        code, response = self.post_at(url, request)
        self.assertEqual(code, 422)
        self.assertTrue(response["not_sent"])
        self.assertEqual([call["op"] for call in remote.calls], ["ping"])

        remote.max_attachments = 20
        remote.calls.clear()
        self.assertEqual(self.post_at(url, request)[0], 200)
        self.assertEqual(remote.calls[1]["attachments"], uploads[:20])
        self.assertEqual(self.post_at(url, request)[0], 200)
        self.assertEqual([call["op"] for call in remote.calls], ["ping", "send", "status"])
        for key in ("vision", "instinct"):
            code, _ = self.post_at(url, {**request, "lane": key, "id": UPLOAD_IDS[1], "attachments": uploads})
            self.assertEqual(code, 400)
        self.assertEqual(len(remote.calls), 3)
        self.assertFalse(self.runner.sent)

    def test_mixed_upload_rejected_before_dispatch_without_explicit_capabilities(self):
        state = Path(self.tmp.name)
        (state / "remote.key").write_text(TOKEN)
        (state / "destinations.json").write_text(json.dumps({
            "codex": {
                "kind": "https", "name": "Codex",
                "endpoint": "https://codex.example", "credential": "remote.key",
            }
        }))
        remote = FakeHTTPS()
        remote.supports_attachments = True
        remote.supports_multiple_attachments = True
        remote.attachment_kinds = ["image"]
        url = self.start_additional(lambda *_: remote)
        body = {
            "op": "send", "lane": "codex", "id": UPLOAD_IDS[2], "text": "",
            "attachments": [
                {"name": "photo.png", "kind": "image",
                 "data": base64.b64encode(b"photo").decode("ascii")},
                {"name": "clip.mp4", "kind": "video",
                 "data": base64.b64encode(b"clip").decode("ascii")},
            ],
        }
        code, result = self.post_at(url, body)
        self.assertEqual(code, 422)
        self.assertTrue(result["not_sent"])
        self.assertEqual(result["id"], UPLOAD_IDS[2])
        self.assertEqual([call["op"] for call in remote.calls], ["ping"])
        self.assertFalse(self.runner.sent)
        self.assertFalse((state / "chat-ledger.json").exists())

    def test_instinct_and_dot_reject_multi_uploads_without_dispatch(self):
        attachments = [
            {"name": "a.png", "kind": "image",
             "data": base64.b64encode(b"a").decode("ascii")},
            {"name": "b.png", "kind": "image",
             "data": base64.b64encode(b"b").decode("ascii")},
        ]
        instinct_url = self.start_additional(None)
        code, result = self.post_at(instinct_url, {
            "op": "send", "lane": "instinct", "id": UPLOAD_IDS[3],
            "text": "two images", "attachments": attachments,
        })
        self.assertEqual(code, 422, result)
        self.assertTrue(result["not_sent"])
        self.assertEqual(self.runner.sent, [])
        self.assertFalse((Path(self.tmp.name) / "chat-ledger.json").exists())

        state = Path(self.tmp.name)
        (state / "destinations.json").write_text(json.dumps({
            "dotlane": {"kind": "dot", "name": "Dot lane", "account": "example"}
        }))
        remote = FakeHTTPS()
        remote.supports_attachments = True
        remote.supports_multiple_attachments = False
        remote.attachment_kinds = ["image", "video", "file"]
        url = self.start_additional(
            None, dot_factory=lambda _state, _lane: remote
        )
        code, result = self.post_at(url, {
            "op": "send", "lane": "dotlane", "id": UPLOAD_IDS[4],
            "text": "two images", "attachments": attachments,
        })
        self.assertEqual(code, 422, (result, remote.calls))
        self.assertTrue(result["not_sent"])
        self.assertEqual([call["op"] for call in remote.calls], ["ping"])
        self.assertEqual(self.runner.sent, [])

    def test_reply_to_requires_same_lane_known_id_and_capability(self):
        state = Path(self.tmp.name)
        (state / "remote.key").write_text(TOKEN)
        (state / "destinations.json").write_text(json.dumps({
            "threaded": {
                "kind": "https", "name": "Threaded",
                "endpoint": "https://threaded.example", "credential": "remote.key",
            },
            "plain": {
                "kind": "https", "name": "Plain",
                "endpoint": "https://plain.example", "credential": "remote.key",
            },
        }))
        threaded = FakeHTTPS()
        threaded.threaded_replies = True
        plain = FakeHTTPS()
        url = self.start_additional(
            lambda endpoint, _token: threaded if "threaded" in endpoint else plain
        )
        first_id = UPLOAD_IDS[0]
        code, first = self.post_at(url, {
            "op": "send", "lane": "threaded", "id": first_id, "text": "first",
        })
        self.assertEqual(code, 200)
        self.assertEqual(first["message_id"], "message-" + first_id)
        self.assertEqual(first["reply_id"], "reply-" + first_id)

        reply_id = {
            "lane": "threaded", "kind": "reply_id", "id": "reply-" + first_id,
        }
        second_id = UPLOAD_IDS[1]
        code, second = self.post_at(url, {
            "op": "send", "lane": "threaded", "id": second_id, "text": "follow up",
            "reply_to": reply_id,
        })
        self.assertEqual(code, 200)
        self.assertEqual(threaded.calls[-1]["reply_to"], reply_id)
        self.assertEqual(second["id"], second_id)

        cross = {"lane": "plain", "kind": "message_id", "id": first["message_id"]}
        before = len(plain.calls)
        code, response = self.post_at(url, {
            "op": "send", "lane": "plain", "id": UPLOAD_IDS[2], "text": "cross",
            "reply_to": cross,
        })
        self.assertEqual(code, 409)
        self.assertTrue(response["not_sent"])
        self.assertEqual(len(plain.calls), before)

        code, response = self.post_at(url, {
            "op": "send", "lane": "threaded", "id": UPLOAD_IDS[3], "text": "unknown",
            "reply_to": {"lane": "threaded", "kind": "message_id", "id": "invented"},
        })
        self.assertEqual(code, 409)
        self.assertEqual(len([call for call in threaded.calls if call["op"] == "send"]), 2)

        plain_original_id = UPLOAD_IDS[4]
        code, plain_original = self.post_at(url, {
            "op": "send", "lane": "plain", "id": plain_original_id, "text": "original",
        })
        self.assertEqual(code, 200)
        before = len(plain.calls)
        code, response = self.post_at(url, {
            "op": "send", "lane": "plain", "id": MESSAGE_ID, "text": "unsupported",
            "reply_to": {
                "lane": "plain", "kind": "message_id",
                "id": plain_original["message_id"],
            },
        })
        self.assertEqual(code, 422)
        self.assertTrue(response["not_sent"])
        self.assertEqual(len(plain.calls), before + 1)  # one capability ping, no send

    def test_mac_sender_rejects_multi_attachments_without_downgrade(self):
        code, result = self.post({"op": "lanes"})
        lane = next(item for item in result["lanes"] if item["id"] == "instinct")
        self.assertTrue(lane["attachments"])
        self.assertFalse(lane["multiple_attachments"])
        files = [
            {"name": "photo.png", "kind": "image", "data": "YQ=="},
            {"name": "clip.mp4", "kind": "video", "data": "Yg=="},
        ]
        request = {"op": "send", "lane": "instinct", "id": UPLOAD_IDS[0],
                   "revision": lane["revision"], "text": "Follow up", "attachments": files}
        for _ in range(2):
            code, result = self.post(request)
            self.assertEqual(code, 422, result)
            self.assertTrue(result["not_sent"])
            self.assertIn("one attachment", result["error"])
        self.assertFalse(self.runner.sent)

    def test_instinct_reply_association_is_in_app_by_id_and_sent_flat(self):
        # Reply on the iMessage lane is an in-app association only: no native thread is claimed,
        # the text goes out as an ordinary flat message, and IDs are stable and lane-scoped.
        code, result = self.post({"op": "lanes"})
        lane = next(item for item in result["lanes"] if item["id"] == "instinct")
        self.assertTrue(lane["threaded_replies"])
        target = {"lane": "instinct", "kind": "message_id", "id": "unknown-id"}
        code, refused = self.post({"op": "send", "lane": "instinct", "id": UPLOAD_IDS[4],
                                   "text": "follow up", "reply_to": target})
        self.assertEqual(code, 409, refused)
        self.assertTrue(refused["not_sent"])
        self.assertEqual(self.runner.sent, [])
        code, first = self.post({"op": "send", "id": MESSAGE_ID, "text": "Hello?"})
        self.assertEqual(code, 200)
        self.assertEqual(first["message_id"], MESSAGE_ID)
        self.assertNotIn("reply_id", first)
        before = len(self.runner.sent)
        target = {"lane": "instinct", "kind": "message_id", "id": MESSAGE_ID}
        for _ in range(2):  # idempotent retry never sends twice
            code, second = self.post({"op": "send", "lane": "instinct", "id": UPLOAD_IDS[4],
                                      "text": "follow up", "reply_to": target})
            self.assertEqual(code, 200, second)
        self.assertEqual(len(self.runner.sent), before + 1)
        self.assertIn("follow up", self.runner.sent[-1])
        self.assertNotIn("reply_to", second)
        self.assertEqual(second["message_id"], UPLOAD_IDS[4])
        self.runner.reply_ready = True
        code, answered = self.post({"op": "status", "id": MESSAGE_ID})
        self.assertEqual(answered["reply_id"], MESSAGE_ID + ":reply")
        code, third = self.post({"op": "send", "lane": "instinct", "id": UPLOAD_IDS[3], "text": "again",
                                 "reply_to": {"lane": "instinct", "kind": "reply_id",
                                              "id": MESSAGE_ID + ":reply"}})
        self.assertEqual(code, 200, third)
        code, other = self.post({"op": "send", "lane": "instinct", "id": UPLOAD_IDS[2], "text": "x",
                                 "reply_to": {"lane": "other", "kind": "message_id", "id": MESSAGE_ID}})
        self.assertEqual(code, 409)

    def test_app_history_parent_removal_during_accepted_or_uncertain_child(self):
        for should_accept in (True, False):
            with self.subTest(should_accept=should_accept):
                entered, release = threading.Event(), threading.Event()
                parent_id, child_id = (UPLOAD_IDS[1], UPLOAD_IDS[2]) if should_accept else (UPLOAD_IDS[3], UPLOAD_IDS[4])

                def delayed(command, **kwargs):
                    if command[1] == "send" and child_id in command[-1]:
                        entered.set()
                        if not release.wait(8): raise AssertionError("synthetic send not released")
                        if not should_accept:
                            self.runner.sent.append(command[-1])
                            raise subprocess.CalledProcessError(1, command)
                    if command[1] == "history" and not should_accept and self.runner.reply_ready:
                        return CompletedProcess(command, 0, json.dumps({"sender": PEER, "is_from_me": False,
                              "text": f"MAIRON {child_id} | Verified late answer"}), "")
                    return self.runner(command, **kwargs)

                url = self.start_additional(None, runner=delayed)
                revision = next(row["revision"] for row in self.post_at(url, {"op":"lanes"})[1]["lanes"] if row["id"] == "instinct")
                scope = {"lane": "instinct", "revision": revision}
                parent = {**scope, "op": "app_send", "id": parent_id, "text": "Synthetic parent"}
                child = {**parent, "id": child_id, "text": "Synthetic raced child",
                         "reply_to": {"lane": "instinct", "kind": "message_id", "id": parent_id}}
                self.assertEqual(self.post_at(url, parent)[0], 200)
                box = []
                worker = threading.Thread(target=lambda: box.append(self.post_at(url, child)), daemon=True)
                worker.start()
                try:
                    self.assertTrue(entered.wait(6))
                    self.assertEqual(self.post_at(url, {**scope, "op": "app_remove", "id": parent_id})[0], 200)
                finally:
                    release.set()
                    worker.join(8)
                self.assertFalse(worker.is_alive())
                self.assertEqual(box[0][1]["state"], "pending" if should_accept else "uncertain")
                projected = self.post_at(url, {**scope, "op": "app_history"})[1]["entries"]
                app_child = next((row for row in projected if row["id"] == child_id), None)
                self.assertEqual(app_child is not None, should_accept)
                before = len(self.runner.sent)
                self.assertEqual(self.post_at(url, child)[0], 409)
                self.assertEqual(len(self.runner.sent), before)
                if not should_accept:
                    self.runner.reply_ready = True
                    self.assertEqual(self.post_at(url, {**scope, "op":"status", "id":child_id})[1]["state"], "replied")
                    projected = self.post_at(url, {**scope, "op":"app_history"})[1]["entries"]
                    app_child = next(row for row in projected if row["id"] == child_id)
                self.assertEqual(app_child["parent_id"], parent_id)
                self.assertEqual(len(self.runner.sent), before)

    def test_app_send_and_repeated_status_use_a_body_free_receipt_after_answer(self):
        _, lanes = self.post({"op": "lanes"})
        revision = next(row["revision"] for row in lanes["lanes"] if row["id"] == "instinct")
        scope = {"lane": "instinct", "revision": revision, "id": MESSAGE_ID}
        request = {**scope, "op": "app_send", "text": "A body that must stay in saved history"}
        code, first = self.post(request)
        self.assertEqual(code, 200)
        self.assertEqual(first["revision"], revision)
        self.runner.reply_ready = True
        status = {**scope, "op": "status"}
        expected = {**scope, "state": "replied", "message_id": MESSAGE_ID, "reply_id": MESSAGE_ID + ":reply"}
        for call in (status, status, request):
            code, receipt = self.post(call)
            self.assertEqual(code, 200)
            self.assertEqual(receipt, expected)
        restarted = self.start_additional(None)
        self.assertEqual(self.post_at(restarted, status), (200, expected))
        self.assertEqual(len(self.runner.sent), 1)

    def test_app_history_remove_survives_restart_and_does_not_send_again(self):
        lane = next(row for row in self.post({"op": "lanes"})[1]["lanes"] if row["id"] == "instinct")
        scope = {"lane": "instinct", "revision": lane["revision"]}
        original = {**scope, "op": "app_send", "id": MESSAGE_ID, "text": "original to remove"}
        child = {**original, "id": UPLOAD_IDS[0], "text": "child stays",
                 "reply_to": {"lane": "instinct", "kind": "message_id", "id": MESSAGE_ID}}
        self.assertEqual(self.post(original)[0], 200)
        self.assertEqual(self.post(child)[0], 200)
        request = {**scope, "op": "app_history"}
        self.assertEqual(self.post(request, token="wrong")[0], 401)
        status, history = self.post(request)
        self.assertEqual(status, 200, history)
        self.assertEqual(len(history["entries"]), 2)
        listed = {row["id"]: row for row in history["entries"]}
        self.assertEqual(listed[child["id"]]["parent_id"], MESSAGE_ID)
        remove = {**scope, "op": "app_remove", "id": MESSAGE_ID}
        for _ in range(2):
            self.assertEqual(self.post(remove)[1]["state"], "removed")
        restarted = self.start_additional(None)
        self.assertEqual(self.post_at(restarted, original)[0], 409)
        self.assertEqual(self.post_at(restarted, {**scope, "op": "status", "id": MESSAGE_ID})[1]["state"], "removed")
        retired = self.post_at(restarted, request)[1]
        marker = next(row for row in retired["entries"] if row["id"] == MESSAGE_ID)
        self.assertEqual(marker["state"], "removed")
        self.assertNotIn("text", marker)
        self.assertNotIn("answer", marker)
        self.assertIn("child stays", json.dumps(retired))
        ledger = (Path(self.tmp.name) / "chat-ledger.json").read_text()
        self.assertNotIn("original to remove", ledger)
        self.assertEqual(len(self.runner.sent), 2)
        self.assertEqual(self.post({**request, "revision": "stale"})[0], 409)

    def test_app_history_chunks_bind_current_snapshot_and_pack_utf8(self):
        import uuid
        _, lanes = self.post({"op": "lanes"})
        revision = next(row["revision"] for row in lanes["lanes"] if row["id"] == "instinct")
        rows = {}
        payload = ("🦋\"\\" * 3600)
        for i in range(1, 111):
            ident = str(uuid.UUID(int=i))
            rows["instinct:"+ident] = {"id": ident, "lane": "instinct", "reply_revision": revision,
                "app_history": True, "state": "pending", "timeline": {"accepted": i}, "text": payload}
        target = str(uuid.UUID(int=110))
        path = Path(self.tmp.name) / "chat-ledger.json"
        path.write_text(json.dumps(rows))
        scope = {"lane": "instinct", "revision": revision}
        request = {**scope, "op": "app_history"}
        code, first = self.post(request)
        self.assertEqual(code, 200, first)
        self.assertTrue(first["next"])
        page, recovered, total = first, [], 0
        while True:
            size = len(json.dumps(page).encode())
            self.assertLessEqual(size, 1536 * 1024)
            self.assertEqual(page["snapshot"], first["snapshot"])
            recovered.extend(page["entries"])
            total += size
            if page["next"] is None:
                break
            page = self.post({**request, "cursor": page["next"]})[1]
        self.assertGreater(total, 4 * 1024 * 1024)
        self.assertEqual(len(recovered), 110)
        self.assertEqual(recovered[-1]["id"], target)
        self.assertEqual(recovered[-1]["text"], payload)
        self.assertEqual(self.post({**scope, "op": "app_remove", "id": target})[0], 200)
        self.assertEqual(self.post({**request, "cursor": first["next"]})[0], 409)
        self.assertEqual(self.post({**request, "cursor": "bad"})[0], 400)
        self.assertEqual(self.runner.sent, [])

    def test_app_send_reserves_exact_history_parent_and_never_falls_back(self):
        _, result = self.post({"op": "lanes"})
        lane = next(item for item in result["lanes"] if item["id"] == "instinct")
        parent = {"op": "app_send", "lane": "instinct", "revision": lane["revision"],
                  "id": MESSAGE_ID, "text": "One exact parent"}
        code, receipt = self.post(parent)
        self.assertEqual(code, 200, receipt)
        self.assertTrue(lane["app_history"])
        self.assertEqual(receipt["revision"], lane["revision"])
        self.assertEqual(receipt["state"], "pending")
        self.assertEqual(self.post({**parent, "op": "send"})[0], 409)
        child = {**parent, "id": UPLOAD_IDS[0], "text": "Intentional child",
                 "reply_to": {"lane": "instinct", "kind": "reply_id", "id": MESSAGE_ID + ":reply"}}
        self.assertEqual(self.post(child)[0], 409)
        self.runner.reply_ready = True
        self.assertEqual(self.post({"op": "status", "id": MESSAGE_ID, "revision": lane["revision"]})[1]["reply_id"], MESSAGE_ID + ":reply")
        self.assertEqual(self.post({**child, "revision": "old"})[0], 409)
        self.assertEqual(self.post(child)[0], 200)
        self.assertEqual(self.post(child)[0], 200)
        self.assertEqual(self.post({**child, "text": "different"})[0], 409)
        ledger = json.loads((Path(self.tmp.name) / "chat-ledger.json").read_text())
        saved = ledger["instinct:" + child["id"]]
        self.assertTrue(saved["app_history"])
        self.assertEqual(saved["reply_to"], child["reply_to"])
        self.assertEqual(len(self.runner.sent), 2)
        self.assertNotIn("app_history", self.runner.sent[-1])

    def test_imessage_uncertain_app_turn_cannot_be_a_reply_parent(self):
        def uncertain_runner(command, **kwargs):
            if command[1] == "send":
                raise subprocess.CalledProcessError(1, command)
            return self.runner(command, **kwargs)

        url = self.start_additional(None, runner=uncertain_runner)
        code, parent = self.post_at(url, {"op": "send", "id": MESSAGE_ID, "text": "Unconfirmed"})
        self.assertEqual(code, 200, parent)
        self.assertEqual(parent["state"], "uncertain")
        self.assertNotIn("message_id", parent)
        self.assertNotIn("reply_revision", parent)
        code, response = self.post_at(url, {
            "op": "send", "id": UPLOAD_IDS[0], "text": "Follow up",
            "reply_to": {"lane": "instinct", "kind": "message_id", "id": MESSAGE_ID},
        })
        self.assertEqual(code, 409, response)
        self.assertTrue(response["not_sent"])
        ledger = json.loads((Path(self.tmp.name) / "chat-ledger.json").read_text())
        self.assertNotIn("instinct:" + UPLOAD_IDS[0], ledger)

    def test_reply_to_rejects_ambiguous_ids_and_changed_destination(self):
        state = Path(self.tmp.name)
        (state / "remote.key").write_text(TOKEN)
        config = {
            "threaded": {
                "kind": "https", "name": "Threaded",
                "endpoint": "https://threaded.example", "credential": "remote.key",
            }
        }
        (state / "destinations.json").write_text(json.dumps(config))
        remote = FakeHTTPS()
        remote.threaded_replies = True
        remote.message_id_override = "shared-provider-id"
        url = self.start_additional(lambda *_: remote)
        for identifier in UPLOAD_IDS[:2]:
            code, _ = self.post_at(url, {
                "op": "send", "lane": "threaded", "id": identifier, "text": "same",
            })
            self.assertEqual(code, 200)
        count = len(remote.calls)
        code, result = self.post_at(url, {
            "op": "send", "lane": "threaded", "id": UPLOAD_IDS[2], "text": "ambiguous",
            "reply_to": {
                "lane": "threaded", "kind": "message_id", "id": "shared-provider-id",
            },
        })
        self.assertEqual(code, 409)
        self.assertTrue(result["not_sent"])
        self.assertEqual(len(remote.calls), count)

        remote.message_id_override = None
        current_id = UPLOAD_IDS[3]
        code, original = self.post_at(url, {
            "op": "send", "lane": "threaded", "id": current_id, "text": "route-bound",
        })
        self.assertEqual(code, 200)
        changed = {
            "threaded": {
                "kind": "https", "name": "Threaded",
                "endpoint": "https://changed.example", "credential": "remote.key",
            }
        }
        (state / "destinations.json").write_text(json.dumps(changed))
        count = len(remote.calls)
        code, result = self.post_at(url, {
            "op": "send", "lane": "threaded", "id": MESSAGE_ID, "text": "new route",
            "reply_to": {
                "lane": "threaded", "kind": "message_id", "id": original["message_id"],
            },
        })
        self.assertEqual(code, 409)
        self.assertTrue(result["not_sent"])
        self.assertEqual(len(remote.calls), count)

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
        code, result = self.post(request)
        self.assertEqual(code, 409)
        self.assertEqual(self.runner.sent, [])
        self.assertEqual(
            (result.get("not_sent"), result.get("id"), result.get("lane")),
            (True, MESSAGE_ID, "instinct"),
        )

    def test_stale_revision_after_a_send_never_claims_not_sent(self):
        self.assertEqual(self.post({"op": "send", "id": MESSAGE_ID, "text": "sample"})[0], 200)
        code, result = self.post(
            {"op": "send", "id": MESSAGE_ID, "text": "sample", "lane": "instinct", "revision": "stale"}
        )
        self.assertEqual(code, 409)
        self.assertNotIn("not_sent", result)
        self.assertEqual(len(self.runner.sent), 1)

    def test_greeting_sends_once_and_reply_matches_exact_id_and_peer(self):
        code, result = self.post({"op": "send", "id": MESSAGE_ID, "text": "Hello?"})
        self.assertEqual(code, 200)
        self.assertEqual(result["state"], "pending")
        header = self.runner.sent[0].split("\n\n", 1)[0]
        self.assertTrue(header.startswith(f"MAIRON {MESSAGE_ID}\n"))
        wire = next(l for l in header.splitlines() if l.endswith("| <your reply>"))
        match = REPLY.match(wire[wire.index("MAIRON "):].replace("<your reply>", "ok"))
        self.assertEqual(match.groups(), (MESSAGE_ID, "ok"))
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
        self.assertEqual(self.post({"op": "ping"}), (200, {"ok": True}))
        code, _ = self.post({"op": "send", "id": "invalid", "text": "hello"})
        self.assertEqual(code, 400)

    def test_ping_preserves_remote_capabilities_and_instinct_compatibility(self):
        self.assertEqual(self.post({"op": "ping"}), (200, {"ok": True}))
        state = Path(self.tmp.name)
        (state / "remote.key").write_text(TOKEN)
        (state / "destinations.json").write_text(json.dumps({
            "remote": {
                "kind": "https", "name": "Remote",
                "endpoint": "https://remote.example", "credential": "remote.key",
            }
        }))
        remote = FakeHTTPS()
        remote.supports_attachments = True
        remote.supports_multiple_attachments = True
        remote.attachment_kinds = ["image"]
        remote.threaded_replies = True
        url = self.start_additional(lambda *_: remote)
        code, capabilities = self.post_at(url, {"op": "ping", "lane": "remote"})
        self.assertEqual(code, 200)
        self.assertTrue(capabilities["attachments"])
        self.assertTrue(capabilities["multiple_attachments"])
        self.assertEqual(capabilities["attachment_kinds"], ["image"])
        self.assertTrue(capabilities["threaded_replies"])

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

        # A destination another session holds (busy) is refused before dispatch too.
        remote.online, remote.busy, remote.calls = True, True, []
        code, result = self.post_at(
            url, {"op": "send", "lane": "offline", "id": OTHER_MESSAGE_ID, "text": "Hello"}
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
        self.assertFalse(result["lanes"][1]["busy"])

        # A destination whose profile another session holds is online and busy, not offline.
        remote.busy = True
        code, result = self.post_at(url, {"op": "lanes"})
        self.assertEqual(code, 200)
        self.assertEqual((result["lanes"][1]["online"], result["lanes"][1]["busy"]), (True, True))

    def test_lanes_report_account_name_and_email_only_from_destinations(self):
        state = Path(self.tmp.name)
        config = state / "dot-config.json"
        config.write_text(json.dumps({"accounts": {"acct": {"name": "Config Dot"}}, "aliases": {"cfg@example.invalid": "acct"}}))
        (state / "destinations.json").write_text(
            json.dumps(
                {
                    "labeled": {
                        "name": "Labeled",
                        "kind": "dot",
                        "account": "other",
                        "account_name": "Example Dot",
                        "account_email": "dot@example.invalid",
                    },
                    "assistant": {
                        "name": "Assistant",
                        "kind": "https",
                        "endpoint": "https://assistant.example",
                        "credential": "assistant.token",
                        "account_name": "Example Assistant",
                    },
                    "unlabeled": {"name": "Unlabeled", "kind": "dot", "account": "acct"},
                    "bad": {
                        "name": "Bad",
                        "kind": "dot",
                        "account": "nobody",
                        "account_name": "Evil\x1b[31m",
                        "account_email": "x" * 500,
                    },
                }
            )
        )
        (state / "assistant.token").write_text("t")
        url = self.start_additional(lambda endpoint, token: FakeHTTPS(), peer="")
        with mock.patch.dict("os.environ", {"DOT_CONFIG_FILE": str(config)}):
            code, result = self.post_at(url, {"op": "lanes"})
        self.assertEqual(code, 200)
        lanes = {lane["id"]: lane for lane in result["lanes"]}
        self.assertEqual(
            (lanes["labeled"]["account_name"], lanes["labeled"]["account_email"]),
            ("Example Dot", "dot@example.invalid"),
        )
        self.assertEqual(lanes["assistant"]["account_name"], "Example Assistant")
        self.assertNotIn("account_email", lanes["assistant"])
        # The Dot config is never a label source, even when it names the account.
        for lane_id in ("unlabeled", "bad", "instinct"):
            self.assertNotIn("account_name", lanes[lane_id])
            self.assertNotIn("account_email", lanes[lane_id])
        # Labels are display-only: changing them keeps the lane revision.
        destinations = json.loads((state / "destinations.json").read_text())
        destinations["labeled"]["account_name"] = "Renamed Dot"
        (state / "destinations.json").write_text(json.dumps(destinations))
        code, again = self.post_at(url, {"op": "lanes"})
        relabeled = {lane["id"]: lane for lane in again["lanes"]}["labeled"]
        self.assertEqual(relabeled["account_name"], "Renamed Dot")
        self.assertEqual(relabeled["revision"], lanes["labeled"]["revision"])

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


class MaironMessageCliTests(unittest.TestCase):
    """Exercise the /mairon client against the existing fake Messages relay."""

    def setUp(self):
        BridgeTests.setUp(self)
        self.state = Path(self.tmp.name)
        (self.state / "bearer").write_text(TOKEN)
        self.addCleanup(setattr, chat_cli, "STATE", chat_cli.STATE)
        self.addCleanup(setattr, chat_cli, "DB", chat_cli.DB)
        self.addCleanup(setattr, chat_cli, "PORT", chat_cli.PORT)
        chat_cli.STATE = self.state
        chat_cli.DB = self.state / "missing-messages.sqlite"
        chat_cli.PORT = self.server.server_port

    def tearDown(self):
        BridgeTests.tearDown(self)

    def invoke(self, operation, text="", *options):
        output = io.StringIO()
        with mock.patch.object(sys, "argv", [str(CHAT_CLI_PATH), operation, MESSAGE_ID, *options]), \
             mock.patch.object(sys, "stdin", io.StringIO(text)), \
             mock.patch("sys.stdout", output):
            result = chat_cli.main()
        return result, json.loads(output.getvalue())

    def test_send_is_idempotent_and_status_returns_correlated_reply(self):
        text = "Check this request exactly as written."
        result, sent = self.invoke("send", text)
        self.assertEqual(result, 0)
        self.assertEqual(sent["id"], MESSAGE_ID)
        self.assertEqual(sent["state"], "pending")
        self.assertEqual(sent["delivery"], "unverified")
        self.assertIn(text, self.runner.sent[0])

        result, duplicate = self.invoke("send", text)
        self.assertEqual(result, 0)
        self.assertEqual(duplicate["id"], MESSAGE_ID)
        self.assertEqual(len(self.runner.sent), 1)

        self.runner.reply_ready = True
        result, status = self.invoke("status")
        self.assertEqual(result, 0)
        self.assertEqual(status["state"], "replied")
        self.assertEqual(status["replies"], ["Here is the answer"])
        self.assertEqual(status["delivery"], "evidenced by reply")
        self.assertEqual(len(self.runner.sent), 1)

    def test_send_failure_reports_relay_error_without_a_second_send(self):
        (self.state / "bearer").write_text("wrong-token")
        result, report = self.invoke("send", "A harmless test request")
        self.assertEqual(result, 1)
        self.assertEqual(report["id"], MESSAGE_ID)
        self.assertEqual(report["http"], 401)
        self.assertEqual(report["error"], "unauthorized")
        self.assertEqual(self.runner.sent, [])

    def test_receipts_distinguish_ack_and_later_answer(self):
        (self.state / "peer").write_text(PEER)
        db = sqlite3.connect(chat_cli.DB)
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE chat(chat_identifier, style);
            CREATE TABLE handle(id);
            CREATE TABLE chat_message_join(chat_id, message_id);
            CREATE TABLE message(is_from_me, is_delivered, text, attributedBody, handle_id, service);
        """)
        db.execute("INSERT INTO chat VALUES (?,45)", (PEER,))
        db.executemany("INSERT INTO handle VALUES (?)", [(PEER,), ("other",)])
        prefix = f"MAIRON {MESSAGE_ID}"
        for mine, sender, text in [
            (1, 1, prefix + "\nrequest"),
            (0, 2, prefix + " | wrong sender"),
            (0, 1, f"MAIRON {OTHER_MESSAGE_ID} | unrelated"),
            (0, 1, prefix + " | ack"),
            (0, 1, f"  MAIRON  {MESSAGE_ID.upper()} | done"),
        ]:
            row = db.execute("INSERT INTO message VALUES (?,?,?,NULL,?,'iMessage')",
                             (mine, mine, text, sender))
            db.execute("INSERT INTO chat_message_join VALUES (1,?)", (row.lastrowid,))
        answer = f"MAIRON {MESSAGE_ID.upper()} | saved".encode()
        body = b"NSString" + bytes(5) + bytes([len(answer)]) + answer
        row = db.execute("INSERT INTO message VALUES (0,0,NULL,?,1,'iMessage')", (body,))
        db.execute("INSERT INTO chat_message_join VALUES (1,?)", (row.lastrowid,))
        db.commit()
        self.invoke("send", "request")
        scripts = Path(__file__).resolve().parents[1] / "scripts"
        result, report = self.invoke("status", "", "--relay-dir", str(scripts))
        self.assertEqual(result, 0)
        self.assertEqual(report["delivery"], "confirmed")
        self.assertEqual(report["replies"], ["ack", "done", "saved"])


if __name__ == "__main__":
    unittest.main()
