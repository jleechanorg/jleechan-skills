import itertools
import json
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from subprocess import CompletedProcess

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
from mairon_chat import create_handler
from mairon_thread import APPLE_EPOCH_MS, Index, correlate, decode_attributed_body

PEER = "zq9xkv7@example.test"
OTHER = "other@example.test"
TOKEN = "test-token-that-is-at-least-thirty-two-characters"
T1 = "11111111-1111-4111-8111-111111111111"
T2 = "22222222-2222-4222-8222-222222222222"
T3 = "33333333-3333-4333-8333-333333333333"
BASE_MS = 1_765_000_000_000
HEADER = "MAIRON {id}\nAnswer as Instinct. Reply with exactly one first line."
GOLDEN = Path(__file__).parent / "fixtures" / "thread_page_golden.json"


def typedstream(text):
    data = text.encode()
    size = bytes([len(data)]) if len(data) < 0x80 else b"\x81" + len(data).to_bytes(2, "little")
    return b"\x04\x0bstreamtyped\x84\x01@\x84\x84\x84\x08NSString\x01\x94\x84\x01+" + size + data + b"\x86"


class ChatDB:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript(
            """
            CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, guid TEXT, chat_identifier TEXT,
              service_name TEXT, style INTEGER);
            CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT);
            CREATE TABLE message (ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, attributedBody BLOB,
              handle_id INTEGER, date INTEGER, is_from_me INTEGER, cache_has_attachments INTEGER DEFAULT 0,
              date_edited INTEGER DEFAULT 0, date_retracted INTEGER DEFAULT 0, thread_originator_guid TEXT,
              associated_message_guid TEXT, associated_message_type INTEGER DEFAULT 0,
              associated_message_emoji TEXT);
            CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
            CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY, transfer_name TEXT, filename TEXT,
              mime_type TEXT, total_bytes INTEGER);
            CREATE TABLE message_attachment_join (message_id INTEGER, attachment_id INTEGER);
            """
        )
        self.n = 0
        self.clock = BASE_MS
        self.handles = {}
        self.chat_id = self.chat(PEER)

    def chat(self, identifier, service="iMessage", style=45, guid=None):
        cursor = self.db.execute(
            "INSERT INTO chat (guid, chat_identifier, service_name, style) VALUES (?,?,?,?)",
            (guid or f"iMessage;-;{identifier}", identifier, service, style),
        )
        self.db.commit()
        return cursor.lastrowid

    def handle(self, ident):
        if ident not in self.handles:
            self.handles[ident] = self.db.execute("INSERT INTO handle (id) VALUES (?)", (ident,)).lastrowid
        return self.handles[ident]

    def msg(self, text=None, me=False, ms=None, chat=None, body=False, sender=PEER, **columns):
        self.n += 1
        self.clock += 1000
        ms = self.clock if ms is None else ms
        guid = columns.pop("guid", f"G{self.n:05d}")
        values = {
            "guid": guid,
            "text": None if body else text,
            "attributedBody": typedstream(text) if body and text else None,
            "handle_id": None if me else self.handle(sender),
            "date": (ms - APPLE_EPOCH_MS) * 1_000_000,
            "is_from_me": int(me),
            **columns,
        }
        cursor = self.db.execute(
            f"INSERT INTO message ({','.join(values)}) VALUES ({','.join('?' * len(values))})",
            list(values.values()),
        )
        self.db.execute(
            "INSERT INTO chat_message_join VALUES (?,?)", (chat or self.chat_id, cursor.lastrowid)
        )
        self.db.commit()
        return cursor.lastrowid, guid

    def tapback(self, target, kind=2001, me=False, prefix="p:0/", sender=PEER, **columns):
        return self.msg(
            "Liked", me=me, sender=sender, associated_message_guid=prefix + target,
            associated_message_type=kind, **columns,
        )

    def attach(self, rowid, name, size=10, mime="image/png", filename=None):
        attachment = self.db.execute(
            "INSERT INTO attachment (transfer_name, filename, mime_type, total_bytes) VALUES (?,?,?,?)",
            (name, filename or "~/Library/Messages/Attachments/" + name, mime, size),
        ).lastrowid
        self.db.execute("INSERT INTO message_attachment_join VALUES (?,?)", (rowid, attachment))
        self.db.execute("UPDATE message SET cache_has_attachments = 1 WHERE ROWID = ?", (rowid,))
        self.db.commit()


class Runner:
    """Stand-in for imsg: only chat listing and sends are answered, anything else fails."""

    def __init__(self):
        self.calls = []

    def __call__(self, command, **_kwargs):
        self.calls.append(command[1])
        if command[1] == "chats":
            return CompletedProcess(command, 0, json.dumps({"id": 1, "identifier": PEER, "service": "iMessage"}), "")
        if command[1] in ("send", "history"):
            return CompletedProcess(command, 0, "{}" if command[1] == "send" else "", "")
        raise AssertionError(command[1])


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name) / "state"
        self.state.mkdir()
        self.chat = ChatDB(str(Path(self.tmp.name) / "chat.db"))
        self.runner = Runner()
        self.ledger = {}
        self.server = None

    def serve(self, **options):
        (self.state / "chat-ledger.json").write_text(json.dumps(self.ledger))
        options.setdefault("database", Path(self.tmp.name) / "chat.db")
        options.setdefault("attachment_root", Path(self.tmp.name) / "Attachments")
        ticks = itertools.count()
        options.setdefault("thread_clock", lambda: float(next(ticks)))
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), create_handler(self.state, TOKEN, PEER, self.runner, **options)
        )
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1/chat"

    def post(self, body, token=TOKEN, raw=False):
        request = urllib.request.Request(
            self.url,
            data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request) as response:
                payload = response.read()
                return response.status, (payload if raw else json.loads(payload))
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def thread(self, **body):
        code, page = self.post({"op": "thread", "lane": "instinct", **body})
        self.assertEqual(code, 200, page)
        return page

    def turn(self, uuid, text, state="pending", **extra):
        self.ledger["instinct:" + uuid] = {
            "id": uuid, "lane": "instinct", "text": text, "reply": None, "media": [],
            "state": state, "lane_config": {"kind": "imessage", "endpoint": None}, **extra,
        }

    def header_row(self, uuid, text="hello", **columns):
        return self.chat.msg(HEADER.format(id=uuid) + "\n\n" + text, me=True, **columns)

    def sync(self, page=None, limit=50):
        """Load the newest page, then follow the cursor like a client until nothing is left."""
        page = page or self.thread(limit=limit)
        store = {item["guid"]: item for item in page["items"]}
        cursor = page["next_after"]
        for _ in range(50):
            more = self.thread(after=cursor, limit=limit)
            store.update({item["guid"]: item for item in more["items"]})
            cursor = more["next_after"]
            if not more["has_more"]:
                break
        return store, cursor


class ReaderTests(Fixture):
    def test_attributed_body_text_matches_plain_text_rows(self):
        self.assertEqual(decode_attributed_body(typedstream("hello ☃")), "hello ☃")
        self.assertEqual(decode_attributed_body(typedstream("x" * 300)), "x" * 300)
        self.assertIsNone(decode_attributed_body(b"no marker"))
        self.chat.msg("typed on another device", body=True)
        self.serve()
        self.assertEqual(self.thread()["items"][0]["text"], "typed on another device")

    def test_request_validation_and_auth(self):
        self.serve()
        bad = [
            {"after": "bogus"}, {"limit": 201}, {"limit": 0}, {"lane": "mac"},
            {"chat": "x"}, {"wait_ms": 5}, {"wait_ms": 20000, "after": "v3:1:" + "0" * 16},
            {"after": "v3:1:" + "0" * 16, "before": "v3:1:" + "0" * 16},
        ]
        for extra in bad:
            code, body = self.post({"op": "thread", **extra})
            self.assertEqual((code, body.get("code")), (400, "thread_invalid"), extra)
        self.assertEqual(self.post({"op": "thread"}, token="wrong")[0], 401)

    def test_external_rows_from_either_side_are_not_dropped(self):
        self.chat.msg("from my other device", me=True)
        self.chat.msg("typed by the peer")
        self.serve()
        items = self.thread()["items"]
        self.assertEqual([(i["from_me"], i["origin"], i["turn"]) for i in items],
                         [(True, "external", None), (False, "external", None)])
        self.assertEqual(self.runner.calls, [])

    def test_mairon_turn_and_reply_collapse_once_and_record_guids(self):
        self.turn(T1, "ledger words")
        self.header_row(T1)
        self.chat.msg(f"MAIRON {T1} | the answer")
        self.chat.msg(f"MAIRON {T1} | a second answer")
        self.chat.msg("MAIRON 99999999-9999-4999-8999-999999999999 | stray")
        self.chat.msg("MAIRONETTE is not a header")
        self.serve()
        items = self.thread()["items"]
        self.assertEqual(len(items), 5)
        sent, reply, second, stray, loose = items
        self.assertEqual((sent["origin"], sent["text"], sent["turn"]), ("mairon", "ledger words", {"id": T1, "state": "pending", "answers": None}))
        self.assertEqual((reply["text"], reply["turn"]["answers"], reply["origin"]), ("the answer", T1, "external"))
        self.assertTrue(second["text"].startswith("MAIRON ") and second["turn"] is None)
        self.assertTrue(stray["text"].startswith("MAIRON 9999") and loose["text"] == "MAIRONETTE is not a header")
        stored = json.loads((self.state / "chat-ledger.json").read_text())["instinct:" + T1]
        self.assertEqual((stored["message_guid"], stored["reply_guid"]), (sent["guid"], reply["guid"]))
        self.assertNotIn("message_guid", self.post({"op": "status", "lane": "instinct", "id": T1})[1])

    def test_fresh_and_resumed_read_discover_only_saved_app_links(self):
        self.serve()
        for child, text, target in [(T1, "Original", None), (
            T2, "Follow up", {"lane": "instinct", "kind": "message_id", "id": T1}
        )]:
            send = {"op": "send", "id": child, "text": text}
            if target is not None:
                send["reply_to"] = target
            code, accepted = self.post(send)
            self.assertEqual((code, accepted["message_id"]), (200, child))
        _, external = self.chat.msg("Original", me=True)
        _, external_copy = self.chat.msg("Original", me=True)
        fresh = self.thread()
        expected = [{"parent_id": T1, "child_id": T2, "parent_kind": "message_id"}]
        self.assertEqual(fresh["app_reply_links"]["edges"], expected)
        self.assertEqual(set(fresh["app_reply_links"]), {"edges", "revision"})
        copies = [i for i in fresh["items"] if i["guid"] in (external, external_copy)]
        self.assertEqual(len(copies), 2)
        self.assertTrue(all(i["origin"] == "external" and i["turn"] is None for i in copies))
        self.assertTrue(all(i["reply_to"] is None for i in fresh["items"]))
        self.assertEqual(self.thread(after=fresh["next_after"])["app_reply_links"]["edges"], expected)
        self.assertEqual(self.runner.calls.count("send"), 2)
        self.assertEqual(self.post({"op": "thread"}, token="unpaired")[0], 401)
        self.ledger = json.loads((self.state / "chat-ledger.json").read_text())
        self.serve()
        self.assertEqual(self.thread()["app_reply_links"]["edges"], expected)
        self.assertEqual(self.runner.calls.count("send"), 2)

    def test_saved_link_drops_when_accepted_ledger_authority_retires(self):
        self.serve()
        self.assertEqual(self.post({"op": "send", "id": T1, "text": "Parent"})[0], 200)
        self.assertEqual(self.post({"op": "send", "id": T2, "text": "Child", "reply_to": {
            "lane": "instinct", "kind": "message_id", "id": T1}})[0], 200)
        self.assertIn("app_reply_links", self.thread())
        self.ledger = json.loads((self.state / "chat-ledger.json").read_text())
        self.ledger["instinct:" + T1]["state"] = "uncertain"
        self.serve()
        self.assertNotIn("app_reply_links", self.thread())
        self.assertEqual(self.runner.calls.count("send"), 2)

    def test_stored_outbound_identity_never_rebinds_to_another_row(self):
        index = Index()
        original = (10, "original", 1)
        other = (20, "other", 2)
        index.headers = {T1: [other]}
        self.turn(T1, "Earlier message", message_guid="original")
        self.assertEqual(correlate(index, self.ledger)["header_of"], {})
        index.headers = {T1: [original, other]}
        self.assertEqual(correlate(index, self.ledger)["header_of"], {"original": T1})

    def test_unknown_header_and_retried_send_stay_external_and_unstripped(self):
        self.turn(T1, "hi")
        self.header_row(T1)
        self.header_row(T1)
        self.header_row(T2)
        self.serve()
        items = self.thread()["items"]
        self.assertEqual([i["origin"] for i in items], ["external", "external", "external"])
        self.assertTrue(all(i["turn"] is None for i in items))
        self.assertTrue(items[0]["text"].startswith("MAIRON " + T1))
        self.assertTrue(items[1]["text"].startswith("MAIRON " + T1))
        self.assertTrue(items[2]["text"].startswith("MAIRON " + T2))

    def test_placeholder_is_replaced_by_the_real_row_without_duplicates(self):
        self.turn(T1, "queued", state="uncertain", timeline={"dispatch": BASE_MS / 1000})
        self.serve()
        first = self.thread()["items"]
        self.assertEqual([(i["guid"], i["turn"]["id"]) for i in first], [("turn:" + T1, T1)])
        self.header_row(T1)
        items = self.thread()["items"]
        self.assertEqual([i["turn"]["id"] for i in items], [T1])
        self.assertFalse(items[0]["guid"].startswith("turn:"))

    def test_native_reply_excerpt_uses_ledger_text_and_ignores_other_chats(self):
        other = self.chat.chat(OTHER, guid="iMessage;-;" + OTHER)
        _, foreign = self.chat.msg("secret from elsewhere", chat=other, sender=OTHER)
        self.turn(T1, "ledger words")
        _, header = self.header_row(T1, "x" * 100)
        _, plain = self.chat.msg("a" * 200)
        self.chat.msg("replying to header", thread_originator_guid=header)
        self.chat.msg("replying to plain", thread_originator_guid=plain)
        self.chat.msg("forged", thread_originator_guid=foreign)
        self.serve()
        items = self.thread()["items"]
        excerpts = [i["reply_to"] for i in items[2:]]
        self.assertEqual(excerpts[0]["excerpt"], "ledger words")
        self.assertEqual(excerpts[1], {"guid": plain, "excerpt": "a" * 140})
        self.assertIsNone(excerpts[2])
        self.assertNotIn("secret", json.dumps(items))

    def test_tapbacks_attach_to_targets_and_never_become_items(self):
        _, target = self.chat.msg("liked message")
        self.chat.tapback(target, 2001)
        self.chat.tapback(target, 2001, me=True)
        self.chat.tapback(target, 2000, prefix="bp:")
        self.chat.tapback(target, 3000, prefix="")
        self.chat.tapback("not-in-this-chat", 2001)
        self.serve()
        items = self.thread()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(sorted((r["type"], r["from_me"]) for r in items[0]["reactions"]),
                         [("like", False), ("like", True)])

    def test_attachment_send_collapses_onto_the_turn_and_unrelated_files_do_not(self):
        self.turn(T1, "with file", upload=["photo.png", "image", "sha"])
        _, header = self.header_row(T1)
        follower, follower_guid = self.chat.msg(None, me=True, body=True, ms=self.chat.clock + 500)
        self.chat.attach(follower, "photo.png", size=42)
        self.chat.tapback(header)
        other, _ = self.chat.msg(None, me=True, ms=self.chat.clock + 60_000)
        self.chat.attach(other, "photo.png")
        self.serve()
        items = self.thread()["items"]
        self.assertEqual(len(items), 2)
        self.assertEqual([a["name"] for a in items[0]["attachments"]], ["photo.png"])
        self.assertEqual(items[1]["origin"], "external")
        self.assertNotIn(follower_guid, [i["guid"] for i in items])
        seen, page = [], self.thread(limit=1)
        while True:
            seen += [i["guid"] for i in page["items"]]
            if not page["has_earlier"]:
                break
            page = self.thread(before=page["prev_before"], limit=1)
        self.assertEqual(len(seen), len(set(seen)))
        self.assertEqual(sorted(seen), sorted(i["guid"] for i in items))

    def test_split_attachment_follower_recovers_parent_header_on_newest_and_before_pages(self):
        self.turn(T1, "with file", upload=["photo.png", "image", "sha"])
        _, header = self.header_row(T1)
        follower, follower_guid = self.chat.msg(None, me=True, body=True, ms=self.chat.clock + 500)
        self.chat.attach(follower, "photo.png", size=42)
        self.serve()
        newest = self.thread(limit=1)
        self.assertEqual([i["guid"] for i in newest["items"]], [header])
        self.assertNotIn(follower_guid, [i["guid"] for i in newest["items"]])
        self.assertEqual([a["name"] for a in newest["items"][0]["attachments"]], ["photo.png"])
        self.assertFalse(newest["has_earlier"])
        self.assertIsNone(newest["prev_before"])

    def test_before_pagination_adjacent_follower_matches_full_history_and_controls(self):
        _, older_guid = self.chat.msg("earlier context", sender=PEER)
        self.turn(T1, "with file", upload=["photo.png", "image", "sha"])
        _, header = self.header_row(T1)
        follower, follower_guid = self.chat.msg(None, me=True, body=True, ms=self.chat.clock + 500)
        self.chat.attach(follower, "photo.png", size=42)
        _, newer_guid = self.chat.msg("newer reply", sender=PEER)
        self.serve()

        full_items = self.thread()["items"]
        full_guids = [i["guid"] for i in full_items]
        full_attachments = {i["guid"]: [a["name"] for a in i["attachments"]] for i in full_items}
        self.assertEqual(full_guids, [older_guid, header, newer_guid])
        self.assertNotIn(follower_guid, full_guids)
        self.assertEqual(full_attachments[header], ["photo.png"])

        # Tight limit=1 traversal using real before= cursors from preceding newest page.
        page0 = self.thread(limit=1)
        self.assertEqual([i["guid"] for i in page0["items"]], [newer_guid])
        self.assertTrue(page0["has_earlier"])
        self.assertIsNotNone(page0["prev_before"])

        page1 = self.thread(before=page0["prev_before"], limit=1)
        self.assertEqual([i["guid"] for i in page1["items"]], [header])
        self.assertNotIn(follower_guid, [i["guid"] for i in page1["items"]])
        self.assertEqual(len(page1["items"][0]["attachments"]), 1)
        self.assertEqual(page1["items"][0]["attachments"][0]["name"], "photo.png")
        self.assertTrue(page1["has_earlier"])
        self.assertIsNotNone(page1["prev_before"])

        page2 = self.thread(before=page1["prev_before"], limit=1)
        self.assertEqual([i["guid"] for i in page2["items"]], [older_guid])
        self.assertFalse(page2["has_earlier"])
        self.assertIsNone(page2["prev_before"])

        paged_items = page2["items"] + page1["items"] + page0["items"]
        paged_guids = [i["guid"] for i in paged_items]
        self.assertEqual(paged_guids, full_guids)
        self.assertEqual(len(paged_guids), len(set(paged_guids)))
        self.assertEqual(paged_guids.count(header), 1)
        self.assertEqual(
            {i["guid"]: [a["name"] for a in i["attachments"]] for i in paged_items},
            full_attachments,
        )

        # Consecutive-page control at limit=2 (splits follower from header at boundary).
        c0 = self.thread(limit=2)
        self.assertEqual([i["guid"] for i in c0["items"]], [header, newer_guid])
        self.assertTrue(c0["has_earlier"])
        c1 = self.thread(before=c0["prev_before"], limit=2)
        self.assertEqual([i["guid"] for i in c1["items"]], [older_guid])
        self.assertFalse(c1["has_earlier"])
        c_items = c1["items"] + c0["items"]
        self.assertEqual([i["guid"] for i in c_items], full_guids)
        self.assertEqual(
            {i["guid"]: [a["name"] for a in i["attachments"]] for i in c_items},
            full_attachments,
        )

    def test_after_cursor_refreshes_delivered_header_when_follower_arrives_later(self):
        _, older_guid = self.chat.msg("earlier context", sender=PEER)
        self.turn(T1, "with file", upload=["photo.png", "image", "sha"])
        _, header = self.header_row(T1)
        self.serve()

        initial = self.thread()
        self.assertEqual([i["guid"] for i in initial["items"]], [older_guid, header])
        self.assertEqual(initial["items"][1]["attachments"], [])

        # Follower row arrives after the header was already delivered.
        follower, follower_guid = self.chat.msg(None, me=True, body=True, ms=self.chat.clock + 500)
        self.chat.attach(follower, "photo.png", size=42)
        after_page = self.thread(after=initial["next_after"])
        self.assertEqual([i["guid"] for i in after_page["items"]], [header])
        self.assertNotIn(follower_guid, [i["guid"] for i in after_page["items"]])
        self.assertEqual([a["name"] for a in after_page["items"][0]["attachments"]], ["photo.png"])
        self.assertFalse(after_page["has_more"])

        idle = self.thread(after=after_page["next_after"])
        self.assertEqual(idle["items"], [])
        self.assertFalse(idle["has_more"])

    def test_non_adjacent_incoming_row_blocks_attachment_fold_across_before_pages(self):
        self.turn(T1, "with file", upload=["photo.png", "image", "sha"])
        _, header = self.header_row(T1)
        _, incoming_guid = self.chat.msg("intervening message", sender=PEER, ms=self.chat.clock + 100)
        photo, photo_guid = self.chat.msg(None, me=True, body=True, ms=self.chat.clock + 200)
        self.chat.attach(photo, "photo.png", size=42)
        self.serve()

        full_items = self.thread()["items"]
        full_guids = [i["guid"] for i in full_items]
        full_attachments = {i["guid"]: [a["name"] for a in i["attachments"]] for i in full_items}
        self.assertEqual(full_guids, [header, incoming_guid, photo_guid])
        self.assertEqual(full_attachments[header], [])
        self.assertEqual(full_attachments[incoming_guid], [])
        self.assertEqual(full_attachments[photo_guid], ["photo.png"])

        # Traverse real before= pages at limit=1; no fold may be invented.
        seen_pages = []
        page = self.thread(limit=1)
        seen_pages.append(page["items"])
        while page["has_earlier"]:
            page = self.thread(before=page["prev_before"], limit=1)
            seen_pages.append(page["items"])

        paged_items = [item for group in reversed(seen_pages) for item in group]
        paged_guids = [i["guid"] for i in paged_items]
        self.assertEqual(len(seen_pages), 3)
        self.assertEqual(paged_guids, full_guids)
        self.assertEqual(len(paged_guids), len(set(paged_guids)))
        self.assertEqual(paged_guids.count(header), 1)
        self.assertEqual(
            {i["guid"]: [a["name"] for a in i["attachments"]] for i in paged_items},
            full_attachments,
        )

    def test_no_handle_or_path_leaks_and_attachment_ids_are_opaque(self):
        rowid, guid = self.chat.msg("see file", sender=PEER)
        self.chat.attach(rowid, f"{PEER}-scan.png", filename=f"/private/{PEER}/scan.png")
        self.chat.tapback(guid)
        self.serve()
        page = self.thread()
        text = json.dumps(page)
        for token in (PEER, "zq9xkv7", "example.test", self.tmp.name):
            self.assertNotIn(token, text)
        attachment = page["items"][0]["attachments"][0]
        self.assertEqual(attachment["name"], "contact-scan.png")
        self.assertRegex(attachment["id"], r"^[0-9a-f]{32}$")
        self.assertEqual(attachment["id"], self.thread()["items"][0]["attachments"][0]["id"])
        self.assertNotIn("sender", json.dumps(page["items"][0]["reactions"]))

    def test_only_the_single_one_to_one_chat_is_read(self):
        sms = self.chat.chat(PEER, service="SMS", guid="SMS;-;" + PEER)
        group = self.chat.chat("chat123", style=43, guid="iMessage;+;chat123")
        self.chat.msg("sms text", chat=sms)
        self.chat.msg("group text", chat=group)
        self.chat.msg("the real one")
        self.serve()
        self.assertEqual([i["text"] for i in self.thread()["items"]], ["the real one"])
        self.chat.chat(PEER, guid="iMessage;-;dup")
        code, body = self.post({"op": "thread"})
        self.assertEqual((code, body), (503, {"error": "chat unavailable"}))

    def test_unreadable_database_is_503_and_epoch_is_an_hmac(self):
        self.chat.msg("hello")
        self.serve()
        epoch = self.thread()["epoch"]
        self.assertRegex(epoch, r"^[0-9a-f]{64}$")
        self.assertEqual(epoch, self.thread()["epoch"])
        self.assertNotIn("zq9xkv7", epoch)
        self.chat.db.execute("UPDATE chat SET guid = 'iMessage;-;rebuilt' WHERE ROWID = ?", (self.chat.chat_id,))
        self.chat.db.commit()
        self.assertNotEqual(epoch, self.thread()["epoch"])
        self.serve(database=Path(self.tmp.name) / "missing.db")
        self.assertEqual(self.post({"op": "thread"})[0], 503)


class PagingTests(Fixture):
    def test_paging_450_rows_with_ties_and_tapbacks_reaches_the_oldest_once(self):
        guids = []
        for n in range(450):
            _, guid = self.chat.msg(f"m{n}", ms=BASE_MS + (n // 15) * 1000, me=bool(n % 2))
            guids.append(guid)
            if n % 4 == 0:
                self.chat.tapback(guid)
        self.serve()
        page = self.thread(limit=200)
        seen = [i["guid"] for i in page["items"]]
        self.assertEqual(len(seen), 200)
        while page["has_earlier"]:
            page = self.thread(before=page["prev_before"], limit=200)
            self.assertEqual(len(page["items"]), min(200, 450 - len(seen)))
            self.assertIsNone(page["next_after"])
            seen = [i["guid"] for i in page["items"]] + seen
        self.assertEqual(sorted(seen), sorted(guids))
        self.assertEqual(len(set(seen)), 450)

    def test_after_loop_with_truncated_pages_delivers_everything_and_the_old_edit(self):
        _, old = self.chat.msg("original")
        first = self.thread if False else None
        self.serve()
        page = self.thread(limit=10)
        cursor = page["next_after"]
        for n in range(250):
            self.chat.msg(f"new{n}")
        self.chat.db.execute(
            "UPDATE message SET text = 'edited', date_edited = 5 WHERE guid = ?", (old,)
        )
        self.chat.db.commit()
        seen, pages = {}, 0
        while True:
            more = self.thread(after=cursor, limit=100)
            pages += 1
            for item in more["items"]:
                seen[item["guid"]] = item
            cursor = more["next_after"]
            if not more["has_more"]:
                break
        self.assertEqual(pages, 3)
        self.assertEqual(sum(1 for g in seen if g != old), 250)
        self.assertEqual((seen[old]["text"], seen[old]["edited"]), ("edited", True))
        self.assertEqual(self.thread(after=cursor)["items"], [])

    def test_page_ending_on_tapbacks_does_not_stall_or_skip(self):
        _, target = self.chat.msg("t")
        self.serve()
        cursor = self.thread()["next_after"]
        self.chat.msg("a")
        for _ in range(5):
            self.chat.tapback(target)
        page = self.thread(after=cursor, limit=1)
        self.assertEqual((len(page["items"]), page["has_more"]), (2, False))
        self.assertEqual(sum(1 for i in page["items"] if i["guid"] == target), 1)

    def test_late_rows_and_late_changes_on_old_messages_arrive_after_a_cached_page(self):
        guids = [self.chat.msg(f"m{n}")[1] for n in range(300)]
        self.serve()
        store, cursor = self.sync(limit=100)
        self.assertEqual(len(store), 100)
        self.chat.msg("late from another device, older timestamp", ms=BASE_MS - 10_000_000)
        self.chat.tapback(guids[0], 2001, prefix="bp:")
        self.chat.db.execute("UPDATE message SET text='edited', date_edited=1 WHERE guid=?", (guids[1],))
        self.chat.db.execute("UPDATE message SET date_retracted=1 WHERE guid=?", (guids[2],))
        self.chat.db.commit()
        page = self.thread(after=cursor)
        by_text = {i["text"]: i for i in page["items"]}
        self.assertIn("late from another device, older timestamp", by_text)
        by_guid = {i["guid"]: i for i in page["items"]}
        self.assertEqual(len(by_guid[guids[0]]["reactions"]), 1)
        self.assertEqual((by_guid[guids[1]]["text"], by_guid[guids[1]]["edited"]), ("edited", True))
        self.assertEqual((by_guid[guids[2]]["text"], by_guid[guids[2]]["retracted"]), (None, True))
        again = self.thread(after=page["next_after"])
        self.assertEqual(again["items"], [])

    def test_wait_returns_early_on_change_and_at_timeout_otherwise(self):
        _, old = self.chat.msg("old")
        clock = [0.0]
        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            clock[0] += seconds
            if len(sleeps) == 2 and self.mutate:
                self.mutate()

        self.mutate = None
        self.serve(thread_sleep=sleep, thread_clock=lambda: clock[0])
        cursor = self.thread()["next_after"]
        clock[0] += 1
        self.assertEqual(self.thread(after=cursor, wait_ms=2000)["items"], [])
        self.assertAlmostEqual(sum(sleeps), 2.6, places=1)
        for mutate in (
            lambda: self.chat.msg("new"),
            lambda: self.chat.tapback(old),
            lambda: (self.chat.db.execute("UPDATE message SET date_edited=9 WHERE guid=?", (old,)), self.chat.db.commit()),
        ):
            sleeps.clear()
            clock[0] += 1
            self.mutate = mutate
            page = self.thread(after=cursor, wait_ms=9000)
            self.assertEqual(len(sleeps), 2)
            self.assertTrue(page["items"])
            cursor = page["next_after"]

    def test_send_invalidates_the_shared_page_cache(self):
        self.serve(thread_clock=lambda: 100.0)
        self.thread()
        self.chat.msg("arrives inside the cache window")
        self.assertEqual(self.thread()["items"], [])
        uuid = "44444444-4444-4444-8444-444444444444"
        code, _ = self.post({"op": "send", "lane": "instinct", "id": uuid, "text": "just sent"})
        self.assertEqual(code, 200)
        items = self.thread()["items"]
        self.assertEqual([i["turn"] and i["turn"]["id"] for i in items], [None, uuid])
        self.assertEqual(self.runner.calls.count("send"), 1)


class MediaTests(Fixture):
    def test_media_by_guid_is_pinned_to_the_chat_and_token(self):
        root = Path(self.tmp.name) / "Attachments"
        root.mkdir()
        (root / "a.png").write_bytes(b"png")
        (root / "b.bin").write_bytes(b"bin")
        rowid, guid = self.chat.msg("photo")
        self.chat.attach(rowid, "a.png", filename=str(root / "a.png"))
        other = self.chat.chat(OTHER, guid="iMessage;-;" + OTHER)
        foreign, foreign_guid = self.chat.msg("elsewhere", chat=other, sender=OTHER)
        self.chat.attach(foreign, "b.bin", mime="application/pdf", filename=str(root / "b.bin"))
        outside = Path(self.tmp.name) / "outside.png"
        outside.write_bytes(b"no")
        escaped, escaped_guid = self.chat.msg("escape")
        self.chat.attach(escaped, "outside.png", filename=str(outside))
        self.serve()
        page = self.thread()
        token = page["items"][0]["attachments"][0]["id"]
        escaped_token = page["items"][-1]["attachments"][0]["id"]
        ask = lambda **kw: self.post({"op": "media", "lane": "instinct", **kw}, raw=True)
        self.assertEqual(ask(guid=guid, attachment=token), (200, b"png"))
        self.assertEqual(ask(guid=guid, attachment="0" * 32)[0], 404)
        self.assertEqual(ask(guid=foreign_guid, attachment=token)[0], 404)
        self.assertEqual(ask(guid=escaped_guid, attachment=escaped_token)[0], 404)
        self.assertEqual(self.post({"op": "media", "lane": "instinct", "guid": guid, "attachment": token, "path": "/x"})[0], 400)

    def test_sent_upload_media_resolves_through_the_header_guid_the_client_holds(self):
        root = Path(self.tmp.name) / "Attachments"
        root.mkdir()
        (root / "photo.png").write_bytes(b"png")
        self.turn(T1, "with file", upload=["photo.png", "image", "sha"])
        _, header = self.header_row(T1)
        follower, follower_guid = self.chat.msg(None, me=True, body=True, ms=self.chat.clock + 500)
        self.chat.attach(follower, "photo.png", filename=str(root / "photo.png"))
        self.serve()
        item = self.thread()["items"][0]
        self.assertEqual(item["guid"], header)
        token = item["attachments"][0]["id"]
        ask = lambda **kw: self.post({"op": "media", "lane": "instinct", **kw}, raw=True)
        self.assertEqual(ask(guid=header, attachment=token), (200, b"png"))
        self.assertEqual(ask(guid=follower_guid, attachment=token), (200, b"png"))
        self.assertEqual(ask(guid=header, attachment="0" * 32)[0], 404)


class TrackTests(Fixture):
    def answer(self, page):
        return next(i for i in page["items"] if i["turn"] and i["turn"]["answers"] == T1)

    def test_answer_item_carries_track(self):
        self.turn(T1, "ledger words", state="replied", track="bd-abc1")
        self.header_row(T1)
        self.chat.msg(f"MAIRON {T1} | the answer\nTrack: bd-abc1")
        self.turn(T2, "second", state="replied")
        self.header_row(T2)
        self.chat.msg(f"MAIRON {T2} | untracked answer")
        self.serve()
        page = self.thread()
        tracked = self.answer(page)
        self.assertEqual((tracked["text"], tracked["track"]), ("the answer", "bd-abc1"))
        untracked = next(i for i in page["items"] if i["turn"] and i["turn"]["answers"] == T2)
        self.assertEqual(untracked["text"], "untracked answer")
        self.assertNotIn("track", untracked)

    def test_chatdb_reply_row_trailer_is_stripped(self):
        self.turn(T1, "ledger words", state="pending")
        self.header_row(T1)
        self.chat.msg(f"MAIRON {T1} | the answer\nTrack: bd-x1")
        self.serve()
        answer = self.answer(self.thread())
        self.assertEqual((answer["text"], answer["track"]), ("the answer", "bd-x1"))

    def test_replacement_reply_uses_its_own_track_not_the_old_guids_track(self):
        self.turn(T1, "outgoing fixture", state="replied", reply_guid="old-guid-missing", track="bd-stale")
        self.header_row(T1)
        _, chosen = self.chat.msg(f"MAIRON {T1} | replacement body\nTrack: bd-current")
        self.serve()
        answer = self.answer(self.thread())
        self.assertEqual((answer["guid"], answer["text"], answer["track"]),
                         (chosen, "replacement body", "bd-current"))

    def test_replacement_reply_without_trailer_does_not_inherit_track(self):
        self.turn(T1, "outgoing fixture", state="replied", reply_guid="old-guid-missing", track="bd-stale")
        self.header_row(T1)
        self.chat.msg(f"MAIRON {T1} | replacement without a trailer")
        self.serve()
        self.assertNotIn("track", self.answer(self.thread()))

    def test_same_guid_without_row_trailer_does_not_prove_legacy_track(self):
        self.header_row(T1)
        _, chosen = self.chat.msg(f"MAIRON {T1} | exact matching reply")
        self.turn(T1, "outgoing fixture", state="replied", reply_guid=chosen, track="bd-same")
        self.serve()
        self.assertNotIn("track", self.answer(self.thread()))

    def test_unbound_legacy_track_never_appears_after_reply_guid_inference(self):
        self.turn(T1, "outgoing fixture", state="replied", track="bd-stale")
        self.header_row(T1)
        _, chosen = self.chat.msg(f"MAIRON {T1} | visible reply without a track trailer")
        clock = [10.0]
        self.serve(thread_clock=lambda: clock[0])
        first = self.answer(self.thread())
        self.assertEqual(first["guid"], chosen)
        self.assertNotIn("track", first)
        ledger = json.loads((self.state / "chat-ledger.json").read_text())
        self.assertEqual(ledger["instinct:" + T1]["reply_guid"], chosen)
        self.assertEqual(ledger["instinct:" + T1]["track"], "bd-stale")
        clock[0] += 120
        second = self.answer(self.thread())
        self.assertEqual(second["guid"], chosen)
        self.assertNotIn("track", second)


class GoldenTests(Fixture):
    def test_golden_page_is_the_contract_for_clients(self):
        self.turn(T1, "ledger words", state="replied")
        self.chat.msg("typed in Messages")
        _, header = self.header_row(T1)
        _, answer = self.chat.msg(f"MAIRON {T1} | the answer")
        self.chat.msg("native reply", thread_originator_guid=header)
        self.chat.msg("from my other device", me=True)
        _, liked = self.chat.msg("liked one")
        self.chat.tapback(liked)
        pic, _ = self.chat.msg(None, body=True)
        self.chat.attach(pic, "photo.png", size=7)
        self.chat.msg("was edited", date_edited=5)
        self.chat.msg("unsent", date_retracted=5)
        self.serve()
        page = self.thread()
        for item in page["items"]:
            item["ts"] -= BASE_MS
            for r in item["reactions"]:
                r["ts"] -= BASE_MS
        page.update(server_time=0, epoch="<hmac>", next_after="<cursor>")
        page["items"] = [dict(i, guid=i["guid"]) for i in page["items"]]
        for item in page["items"]:
            item["attachments"] = [dict(a, id="<opaque>") for a in item["attachments"]]
        if not GOLDEN.exists():
            GOLDEN.parent.mkdir(exist_ok=True)
            GOLDEN.write_text(json.dumps(page, indent=2, sort_keys=True) + "\n")
        self.assertEqual(page, json.loads(GOLDEN.read_text()))


if __name__ == "__main__":
    unittest.main()
