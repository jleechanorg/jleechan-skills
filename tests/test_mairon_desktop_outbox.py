import tempfile
import unittest
from pathlib import Path

from scripts.mairon_desktop_outbox import DesktopOutbox, OutboxConflict, Turn

ID = '10000000-0000-4000-8000-000000000001'
REV = 'a' * 64
OTHER = 'b' * 64


class Interrupted(BaseException):
    pass


class DesktopOutboxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'fixture-outbox'
        self.outbox = DesktopOutbox(self.path)
        self.turn = Turn(ID, REV, 'Synthetic one-recipient message')

    def test_enqueue_survives_restart_and_exact_duplicate_sends_once(self):
        first = self.outbox.enqueue(self.turn)
        after_restart = DesktopOutbox(self.path)
        self.assertEqual(after_restart.enqueue(self.turn), first)
        calls = []
        with after_restart.worker() as worker:
            self.assertEqual(worker.drain_one(REV, lambda t: calls.append(t) is None), ID)
            self.assertIsNone(worker.drain_one(REV, lambda t: self.fail('double-send')))
        self.assertEqual(calls, [self.turn])
        self.assertEqual(after_restart.enqueue(self.turn)['state'], 'accepted')
        self.assertNotIn('text', after_restart.status(ID, REV))

    def test_same_id_cannot_change_destination_or_bytes(self):
        self.outbox.enqueue(self.turn)
        for turn in (Turn(ID, OTHER, self.turn.text), Turn(ID, REV, 'Other text')):
            with self.assertRaises(OutboxConflict):
                self.outbox.enqueue(turn)
        self.assertIsNone(self.outbox.status(ID, OTHER))

    def test_stale_destination_stays_attention_without_transport(self):
        self.outbox.enqueue(self.turn)
        with self.outbox.worker() as worker:
            worker.drain_one(OTHER, lambda t: self.fail('stale destination got a send'))
        self.assertEqual(self.outbox.status(ID, REV)['reason'], 'destination_changed')
        self.assertEqual(self.outbox.status(ID, REV)['state'], 'needs_attention')

    def test_crash_before_or_after_transport_does_not_replay(self):
        for attempted in (False, True):
            with self.subTest(attempted=attempted):
                ob = DesktopOutbox(self.path.parent / ('after' if attempted else 'before'))
                ob.enqueue(self.turn)
                calls = []
                def die(t):
                    if attempted:
                        calls.append(t.id)
                    raise Interrupted
                with self.assertRaises(Interrupted), ob.worker() as worker:
                    worker.drain_one(REV, die)
                restart = DesktopOutbox(ob.root)
                with restart.worker() as worker:
                    self.assertIsNone(worker.drain_one(REV, lambda t: self.fail('replayed crash row')))
                self.assertEqual(calls, [ID] if attempted else [])
                self.assertEqual(restart.status(ID, REV)['reason'], 'interrupted')

    def test_late_verified_reply_settles_and_does_not_replay(self):
        self.outbox.enqueue(self.turn)
        with self.outbox.worker() as worker:
            worker.drain_one(REV, lambda t: False)
            self.assertEqual(self.outbox.status(ID, REV)['state'], 'needs_attention')
            self.assertFalse(self.outbox.verified_reply(ID, OTHER))
            self.assertTrue(self.outbox.verified_reply(ID, REV))
            self.assertIsNone(worker.drain_one(REV, lambda t: self.fail('replayed settled turn')))
        self.assertEqual(self.outbox.status(ID, REV)['state'], 'replied')

    def test_one_worker_and_no_using_its_handle_after_release(self):
        with self.outbox.worker() as worker:
            with self.assertRaises(BlockingIOError), self.outbox.worker():
                self.fail('second worker held the lock')
        with self.assertRaises(RuntimeError):
            worker.drain_one(REV, lambda t: self.fail('abandoned worker called transport'))
