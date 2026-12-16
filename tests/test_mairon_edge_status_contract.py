"""Contract between the iOS thread client and the real relay for exact native-edge settling.

The relay here is the real handler (scripts/mairon_chat.py) over a synthetic Messages database, in
background mode as deployed. One ordinary Instinct turn and two Saved Mairon turns get exact native
reply edges (the reply's thread originator is the turn's own header row); one more ordinary turn gets
only an uncorrelated plain reply. The status requests are what MaironCore's InstinctChatClient
serializes (the Swift side asserts the same JSON), and the relay's answers, including the native thread
page, are recorded in mairon/Tests/Fixtures/edge-status-contract.json, which the Swift tests decode with
the real decoders and the real ThreadStore. Regenerate with MAIRON_UPDATE_EDGE_FIXTURE=1 after a
deliberate change.

What it pins about the held relay (unchanged here): the thread op projects only non-Saved turns
(mairon_chat.py drops app_history items before mairon_thread merges the page), so a Saved header is a
plain outgoing row with no turn, no message GUID is recorded for it, and the relay's native-edge
reconcile cannot settle it. The Saved turns are settled here by the relay's own exact protocol path
(the peer's "MAIRON <id> | ..." first line), so their status receipts are final and fast.
"""
import itertools
import json
import os
import sys
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests")]
import mairon_chat  # noqa: E402
from mairon_chat import Imessage, Store, reconcile_replies  # noqa: E402
from test_mairon_thread import PEER, Fixture  # noqa: E402

FIXTURE = ROOT / "mairon/Tests/Fixtures/edge-status-contract.json"
NORMAL = "11111111-1111-4111-8111-111111111111"   # ordinary turn, exact native reply edge
SAVED = "22222222-2222-4222-8222-222222222222"    # Saved Mairon turn at the current revision, exact edge
EARLIER = "33333333-3333-4333-8333-333333333333"  # Saved Mairon turn accepted at an earlier revision, exact edge
LOOSE = "44444444-4444-4444-8444-444444444444"    # ordinary turn, only an uncorrelated plain reply
STALE_REVISION = "0" * 64


class Recorder:
    """imsg stand-in: lists the one chat and records what the relay sends; nothing else."""

    def __init__(self):
        self.sent = []
        self.history = []

    def __call__(self, command, **_kwargs):
        if command[1] == "chats":
            return CompletedProcess(command, 0, json.dumps({"id": 1, "identifier": PEER, "service": "iMessage"}), "")
        if command[1] == "send":
            self.sent.append(command[-1])
            return CompletedProcess(command, 0, "{}", "")
        if command[1] == "history":
            return CompletedProcess(command, 0, "\n".join(json.dumps(row) for row in self.history), "")
        raise AssertionError(command[1])


def thread_turn_status(identifier, revision):
    """What InstinctChatClient.threadTurnStatus sends (Swift asserts the same JSON)."""
    return {"op": "status", "lane": "instinct", "id": identifier, "revision": revision, "wait_ms": 6000}


def r4_status(identifier):
    """What R4's client.status(id:lane:) sent: no revision."""
    return {"op": "status", "id": identifier, "lane": "instinct", "wait_ms": 6000}


class EdgeStatusContract(Fixture):
    def setUp(self):
        super().setUp()
        self.runner = Recorder()
        self.chat.db.execute("ALTER TABLE message ADD COLUMN service TEXT DEFAULT 'iMessage'")
        self.chat.db.commit()
        clock = itertools.count(1_765_000_000)
        patcher = mock.patch.object(mairon_chat.time, "time", side_effect=lambda: float(next(clock)))
        patcher.start()
        self.addCleanup(patcher.stop)

    def scenario(self):
        self.serve(background=True)
        lanes = self.post({"op": "lanes"})[1]["lanes"]
        revision = next(lane["revision"] for lane in lanes if lane["id"] == "instinct")
        sends = [
            ({"op": "send", "id": NORMAL, "lane": "instinct", "revision": revision, "text": "ordinary ask"}, NORMAL),
            ({"op": "app_send", "id": SAVED, "lane": "instinct", "revision": revision, "text": "saved ask"}, SAVED),
            ({"op": "app_send", "id": EARLIER, "lane": "instinct", "revision": revision, "text": "earlier saved ask"}, EARLIER),
            ({"op": "send", "id": LOOSE, "lane": "instinct", "revision": revision, "text": "loose ask"}, LOOSE),
        ]
        headers = {}
        for body, ident in sends:
            code, receipt = self.post(body)
            self.assertEqual(code, 200, receipt)
            self.assertEqual(receipt["state"], "pending")
            # Messages shows exactly what the relay sent, as an outgoing row.
            headers[ident] = self.chat.msg(self.runner.sent[-1], me=True)[1]
        # The Saved turn below was accepted under an earlier destination revision.
        store = Store(self.state)
        ledger = store.snapshot()
        ledger["instinct:" + EARLIER]["reply_revision"] = STALE_REVISION
        store.commit("instinct:" + EARLIER, ledger)
        # Exact native replies (thread originator is the header row) to three turns, and one plain
        # reply with the same words as an ask and no edge at all.
        for ident, text in ((NORMAL, "native answer to the ordinary ask"),
                            (SAVED, "native answer to the saved ask"),
                            (EARLIER, "native answer to the earlier saved ask")):
            self.chat.msg(text, thread_originator_guid=headers[ident])
        self.chat.msg("loose ask")
        thread_request = {"op": "thread", "lane": "instinct", "limit": 100}
        code, page = self.post(thread_request)
        self.assertEqual(code, 200)
        # The relay's native-edge reconcile: one edge per stored message GUID. Only projected turns have one.
        ledger = Store(self.state).snapshot()
        guids = {ident: ledger["instinct:" + ident].get("message_guid") for ident in (NORMAL, SAVED, EARLIER, LOOSE)}
        settled_by_edge = reconcile_replies(Store(self.state), Imessage(PEER), indexed_only=True,
                                            database=Path(self.tmp.name) / "chat.db")
        # The relay's exact protocol path settles the Saved turns (their ids are in the peer's first line).
        self.runner.history = [{"is_from_me": False, "sender": PEER, "text": f"MAIRON {ident} | {answer}"}
                               for ident, answer in ((SAVED, "saved answer"), (EARLIER, "earlier saved answer"))]
        settled_by_protocol = reconcile_replies(Store(self.state), Imessage(PEER, run=self.runner))
        exchanges = []
        for name, body in (
            ("ordinary turn, current revision", thread_turn_status(NORMAL, revision)),
            ("saved turn, current revision", thread_turn_status(SAVED, revision)),
            ("saved turn from an earlier revision", thread_turn_status(EARLIER, revision)),
            ("saved turn, stale revision", thread_turn_status(SAVED, STALE_REVISION)),
            ("saved turn, no revision (R4 request)", r4_status(SAVED)),
            ("ordinary turn, no revision (R4 request)", r4_status(NORMAL)),
            ("ordinary turn, stale revision", thread_turn_status(NORMAL, STALE_REVISION)),
        ):
            code, response = self.post(body)
            exchanges.append({"name": name, "request": body, "status": code, "response": response})
        return {"revision": revision, "stale_revision": STALE_REVISION, "message_guids": guids,
                "settled_by_edge": settled_by_edge, "settled_by_protocol": settled_by_protocol,
                "turns": {"normal": NORMAL, "saved": SAVED, "earlier_saved": EARLIER, "loose": LOOSE},
                "thread_request": thread_request, "thread_page": page, "exchanges": exchanges}

    def test_one_revision_bound_status_for_ordinary_and_saved_turns(self):
        contract = self.scenario()
        if os.environ.get("MAIRON_UPDATE_EDGE_FIXTURE") == "1":
            FIXTURE.parent.mkdir(parents=True, exist_ok=True)
            FIXTURE.write_text(json.dumps(contract, indent=2, sort_keys=True) + "\n")
        self.assertEqual(json.loads(FIXTURE.read_text()), contract,
                         "the relay's answers changed; the Swift contract test decodes this fixture")
        by_name = {row["name"]: row for row in contract["exchanges"]}
        normal = by_name["ordinary turn, current revision"]
        self.assertEqual((normal["status"], normal["response"]["state"]), (200, "replied"))
        self.assertNotIn("revision", normal["response"])
        saved = by_name["saved turn, current revision"]
        self.assertEqual(saved["status"], 200)
        self.assertEqual(saved["response"], {"id": SAVED, "lane": "instinct", "revision": contract["revision"],
                                             "state": "replied", "message_id": SAVED, "reply_id": SAVED + ":reply"})
        for name in ("saved turn from an earlier revision", "saved turn, stale revision",
                     "saved turn, no revision (R4 request)", "ordinary turn, stale revision"):
            self.assertEqual(by_name[name]["status"], 409, name)
        self.assertEqual(by_name["ordinary turn, no revision (R4 request)"]["status"], 200)
        # The held relay projects only the ordinary headers; Saved headers have no turn and no GUID.
        items = contract["thread_page"]["items"]
        headers = {item["turn"]["id"]: item for item in items if item.get("turn") and item["turn"].get("id")}
        self.assertEqual(set(headers), {NORMAL, LOOSE})
        self.assertTrue(all(item["turn"]["state"] == "pending" for item in headers.values()))
        self.assertEqual({k for k, v in contract["message_guids"].items() if v}, {NORMAL, LOOSE})
        self.assertEqual((contract["settled_by_edge"], contract["settled_by_protocol"]), (1, 2))
        # Exact native reply rows exist for all three edged turns, Saved headers included.
        edges = {item["reply_to"]["guid"] for item in items if item.get("reply_to")}
        self.assertEqual(len(edges), 3)
        self.assertIn(headers[NORMAL]["guid"], edges)
        self.assertNotIn(headers[LOOSE]["guid"], edges)


if __name__ == "__main__":
    unittest.main()
