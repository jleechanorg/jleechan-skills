"""Exact draft trace writer/worker with disposable storage and pure fake effects."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from scripts.mairon_desktop_outbox import DesktopOutbox, Turn
from scripts.mairon_send_trace import TraceMailbox, record

ID = "10000000-0000-4000-8000-000000000001"
REV = "a" * 64
TEXT = "SYNTHETIC PRIVATE TEXT"


class TraceContractTests(unittest.TestCase):
    def test_committed_sequence_and_projection_do_not_leak_payload_or_revision(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace = root / "trace"
            observations = []
            def sink(phase, identifier):
                observations.append((phase, identifier))
                return record(trace, phase, identifier)
            mailbox = TraceMailbox(sink)
            try:
                box = DesktopOutbox(root / "outbox", trace_offer=mailbox.offer)
                self.assertFalse(mailbox.offer(["invalid"], ID))
                self.assertTrue(mailbox.offer("relay_entry", ID))
                turn = Turn(ID, REV, TEXT)
                box.enqueue(turn)
                box.enqueue(turn)
                with box.worker() as worker:
                    worker.drain_one(REV, lambda _: True)
                self.assertTrue(box.verified_reply(ID, REV))
                self.assertFalse(box.verified_reply(ID, REV))
            finally:
                mailbox.close()
                self.assertTrue(mailbox.wait_closed(2))
            self.assertEqual(observations, [(phase, ID) for phase in (
                "relay_entry", "outbox_durable", "messages_dispatch", "messages_accepted", "reply_received")])
            raw = (trace / "send-trace.jsonl").read_text()
            self.assertNotIn(TEXT, raw)
            self.assertNotIn(REV, raw)
            self.assertTrue(all(set(json.loads(line)) == {"at", "phase", "turn_id"} for line in raw.splitlines()))
            self.assertEqual(trace.stat().st_mode & 0o777, 0o700)
            self.assertEqual((trace / "send-trace.jsonl").stat().st_mode & 0o777, 0o600)

    def test_held_throwing_sink_cannot_block_or_repeat_effect(self):
        with tempfile.TemporaryDirectory() as tmp:
            entered, release = threading.Event(), threading.Event()
            def sink(phase, identifier):
                entered.set()
                release.wait(4)
                raise OSError("synthetic unavailable sink")
            mailbox = TraceMailbox(sink, capacity=1)
            calls = []
            try:
                box = DesktopOutbox(Path(tmp) / "outbox", trace_offer=mailbox.offer)
                box.enqueue(Turn(ID, REV, TEXT))
                self.assertTrue(entered.wait(2))
                with box.worker() as worker:
                    worker.drain_one(REV, lambda turn: calls.append(turn.id) is None)
                    self.assertIsNone(worker.drain_one(REV, lambda _: self.fail("diagnostics retried the effect")))
                self.assertFalse(release.is_set(), "effect returned while the sink was still held")
                self.assertEqual(calls, [ID])
                self.assertEqual(box.status(ID, REV)["state"], "accepted")
                self.assertFalse(mailbox.offer("reply_received", ID), "bounded queue did not shed overflow")
            finally:
                release.set()
                mailbox.close()
                self.assertTrue(mailbox.wait_closed(2))

    def test_file_rotation_bound_is_not_native_retention(self):
        with tempfile.TemporaryDirectory() as tmp, patch("scripts.mairon_send_trace.MAX_BYTES", 145):
            root = Path(tmp) / "trace"
            native_stub = [("app_enqueue", ID)]
            for phase in ("relay_entry", "outbox_durable", "messages_dispatch", "reply_received"):
                self.assertTrue(record(root, phase, ID))
            files = list(root.glob("*.jsonl"))
            self.assertEqual(len(files), 2)
            self.assertTrue(all(f.stat().st_size <= 145 for f in files))
            self.assertEqual(native_stub, [("app_enqueue", ID)])
