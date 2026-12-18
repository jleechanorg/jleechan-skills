import tempfile
import unittest
from pathlib import Path
from mairon_room import Binding, Incoming, RoomError
from mairon_room_registration import RoomRegistration
from test_mairon_room import SyntheticRoom

MUSE = Binding('muse','fixture-account','room-a','generation-1')
OTHER_ROOM = Binding('muse','fixture-account','room-b','generation-1')


class RoomRegistrationContract(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        (self.state / 'room-muse').mkdir(mode=0o700)
        (self.state / 'room-alias').mkdir(mode=0o700)
        self.driver = SyntheticRoom(MUSE)
        self.documents = []
        def factory(path, binding):
            self.documents.append((path, binding))
            return self.driver
        self.factory = factory

    def test_verified_registration_persists_and_reaches_exact_room_after_restart(self):
        self.assertEqual(RoomRegistration(self.state).register('muse', MUSE, self.factory), MUSE)
        self.assertEqual(self.driver.calls, [])
        restarted = RoomRegistration(self.state).resolve('muse', self.factory)
        self.assertEqual(restarted.binding, MUSE)
        result = restarted.handle(dict(op='send',lane='muse',id='test-1',text='synthetic request'))
        self.assertEqual(result['message_id'], 'sent-test-1')
        self.assertEqual(self.driver.calls, [(MUSE,'test-1','synthetic request')])

    def test_registry_only_loss_cannot_open_an_alias_or_repost(self):
        request = dict(op='send', lane='muse', id='prior-send', text='synthetic request')
        store = RoomRegistration(self.state)
        store.register('muse', MUSE, self.factory)
        active = store.resolve('muse', self.factory)
        self.assertEqual(active.handle(request)['message_id'], 'sent-prior-send')
        self.assertTrue(active.db.exists())
        store.db.unlink()
        with self.assertRaisesRegex(RoomError, 'registry'):
            RoomRegistration(self.state).register('alias', MUSE, self.factory)
        with self.assertRaisesRegex(RoomError, 'registry'):
            store.resolve('muse', self.factory)
        self.assertFalse(active.handle(dict(op='ping'))['ok'])
        with self.assertRaisesRegex(RoomError, 'registry'):
            active.handle(request)
        self.assertFalse(store.db.exists())
        self.assertFalse((self.state / 'room-alias/room-ledger.sqlite3').exists())
        self.assertEqual(self.driver.calls, [(MUSE, 'prior-send', 'synthetic request')])

    def test_schema_valid_old_registry_cannot_admit_existing_binding_as_alias(self):
        import shutil
        store = RoomRegistration(self.state)
        pristine = self.state / 'schema-valid-old-registry.sqlite3'
        shutil.copyfile(store.db, pristine)
        store.register('muse', MUSE, self.factory)
        original = store.resolve('muse', self.factory)
        request = dict(op='send', lane='muse', id='prior-send', text='synthetic request')
        self.assertEqual(original.handle(request)['message_id'], 'sent-prior-send')
        shutil.copyfile(pristine, store.db)
        with self.assertRaisesRegex(RoomError, 'registry'):
            RoomRegistration(self.state).register('alias', MUSE, self.factory)
        self.assertFalse(original.handle(dict(op='ping'))['ok'])
        self.assertFalse((self.state / 'room-alias/room-ledger.sqlite3').exists())
        self.assertEqual(self.driver.calls, [(MUSE, 'prior-send', 'synthetic request')])

    def test_schema_valid_old_ledger_cannot_reopen_or_repost(self):
        import shutil
        request = dict(op='send', lane='muse', id='prior-send', text='synthetic request')
        store = RoomRegistration(self.state)
        store.register('muse', MUSE, self.factory)
        active = store.resolve('muse', self.factory)
        pristine = self.state / 'schema-valid-old.sqlite3'
        shutil.copyfile(active.db, pristine)
        original = active.handle(request)
        self.assertEqual(original['message_id'], 'sent-prior-send')
        self.assertEqual(RoomRegistration(self.state).resolve('muse', self.factory).handle(request), original)
        # Overwrite in place: inode-only detection would miss this rollback.
        shutil.copyfile(pristine, active.db)
        with self.assertRaisesRegex(RoomError, 'ledger'):
            RoomRegistration(self.state).resolve('muse', self.factory)
        self.assertFalse(active.handle(dict(op='ping'))['ok'])
        with self.assertRaisesRegex(RoomError, 'ledger'):
            active.handle(request)
        self.assertEqual(self.driver.calls, [(MUSE, 'prior-send', 'synthetic request')])

    def test_status_reads_prior_receipt_after_concurrent_healthy_witness_turnover(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from unittest.mock import patch
        import mairon_room

        store = RoomRegistration(self.state)
        store.register('muse', MUSE, self.factory)
        reader = store.resolve('muse', self.factory)
        writer = store.resolve('muse', self.factory)
        prior_send = dict(op='send', lane='muse', id='prior', text='synthetic prior')
        prior_pending = writer.handle(prior_send)
        prior_status = dict(op='status', lane='muse', id='prior')
        self.driver.replies = (Incoming(MUSE, 'assistant', prior_pending['message_id'],
                                        'fixture-answer', 'synthetic prior answer'),)
        settled = reader.handle(prior_status)
        self.assertEqual(settled['state'], 'replied')
        self.driver.replies = ()
        published, release, reader_progress = Event(), Event(), Event()
        retry_attempts = []
        original_write = mairon_room._write_continuity
        original_connect = reader._connect

        def wait_after_first_witness(path, value, **options):
            original_write(path, value, **options)
            if path == writer.checkpoint and not published.is_set():
                published.set()
                if not release.wait(5):
                    raise RuntimeError('synthetic pause did not release')

        def track_reader_sql():
            conn = original_connect()
            def trace(statement):
                if statement == 'BEGIN IMMEDIATE':
                    retry_attempts.append(statement)
                    reader_progress.set()
            conn.set_trace_callback(trace)
            return conn

        with (
            patch.object(mairon_room, '_write_continuity', side_effect=wait_after_first_witness),
            patch.object(reader, '_connect', side_effect=track_reader_sql),
            ThreadPoolExecutor(2) as executor,
        ):
            write = executor.submit(writer.handle, dict(op='send', lane='muse', id='new', text='synthetic new'))
            try:
                self.assertTrue(published.wait(5))
                read = executor.submit(reader.handle, prior_status)
                read.add_done_callback(lambda _: reader_progress.set())
                self.assertTrue(reader_progress.wait(5))
            finally:
                release.set()
            self.assertEqual(write.result(timeout=5)['state'], 'pending')
            self.assertEqual(read.result(timeout=5), settled)
        self.assertEqual(retry_attempts, ['BEGIN IMMEDIATE'])
        self.assertEqual(self.driver.calls, [(MUSE, 'prior', 'synthetic prior'), (MUSE, 'new', 'synthetic new')])

    def test_status_does_not_retry_with_a_foreign_witness(self):
        from unittest.mock import patch
        import mairon_room

        store = RoomRegistration(self.state)
        store.register('muse', MUSE, self.factory)
        active = store.resolve('muse', self.factory)
        active.handle(dict(op='send', lane='muse', id='prior', text='synthetic prior'))
        mairon_room._write_continuity(active.checkpoint, 'v1:' + ('f' * 48) + ':' + ('0' * 64))
        statements = []
        original_connect = active._connect

        def record_connect():
            conn = original_connect()
            conn.set_trace_callback(statements.append)
            return conn

        with (
            patch.object(active, '_connect', side_effect=record_connect),
            patch.object(self.driver, 'probe') as probe,
        ):
            result = active.handle(dict(op='status', lane='muse', id='prior'))
            probe.assert_not_called()
        self.assertEqual((result['state'], result['text'], result['message_id']), ('uncertain', '', None))
        self.assertNotIn('BEGIN IMMEDIATE', statements)

    def test_same_count_older_ledger_losing_reply_receipt_fails_closed(self):
        import shutil

        store = RoomRegistration(self.state)
        store.register('muse', MUSE, self.factory)
        active = store.resolve('muse', self.factory)
        send = dict(op='send', lane='muse', id='receipt-turn', text='synthetic request')
        status = dict(op='status', lane='muse', id='receipt-turn')
        pending = active.handle(send)
        self.assertEqual(pending['message_id'], 'sent-receipt-turn')
        older = self.state / 'fixture-pending.sqlite3'
        shutil.copyfile(active.db, older)  # Both snapshots contain exactly one turn.
        self.driver.replies = (Incoming(MUSE, 'assistant', pending['message_id'], 'fixture-reply', 'synthetic answer'),)
        settled = active.handle(status)
        self.assertEqual(settled['reply_id'], 'fixture-reply')
        self.driver.replies = ()
        self.assertEqual(store.resolve('muse', self.factory).handle(status), settled)
        shutil.copyfile(older, active.db)
        with self.assertRaisesRegex(RoomError, 'ledger'):
            store.resolve('muse', self.factory)
        self.assertFalse(active.handle(dict(op='ping'))['ok'])
        # A stable copy mismatch is not cured by the one locked recheck.
        # Never call the driver with stale receipt data, even for a read.
        from unittest.mock import patch
        with patch.object(self.driver, 'probe') as no_probe:
            hidden = active.handle(status)
            no_probe.assert_not_called()
        self.assertEqual((hidden['state'], hidden['text'], hidden['message_id'], hidden['reply_id'], hidden['reply']),
                         ('uncertain', '', None, None, None))
        with self.assertRaisesRegex(RoomError, 'ledger'):
            active.handle(send)
        self.assertEqual(self.driver.calls, [(MUSE, 'receipt-turn', 'synthetic request')])

    def test_same_count_older_ledger_losing_send_receipt_fails_closed(self):
        import shutil
        from unittest.mock import patch

        store = RoomRegistration(self.state)
        store.register('muse', MUSE, self.factory)
        active = store.resolve('muse', self.factory)
        req = dict(op='send', lane='muse', id='receipt-turn', text='synthetic request')
        older = self.state / 'fixture-reserved.sqlite3'
        original_send = self.driver.send

        def fixture_send(*args):
            # A legitimate snapshot between committing the reserve and
            # storing the send receipt. Exactly one row in both snapshots.
            shutil.copyfile(active.db, older)
            return original_send(*args)

        with patch.object(self.driver, 'send', side_effect=fixture_send):
            sent = active.handle(req)
        self.assertEqual(sent['message_id'], 'sent-receipt-turn')
        self.assertEqual(store.resolve('muse', self.factory).handle(req), sent)
        shutil.copyfile(older, active.db)
        with self.assertRaisesRegex(RoomError, 'ledger'):
            store.resolve('muse', self.factory)
        with self.assertRaisesRegex(RoomError, 'ledger'):
            active.handle(req)
        self.assertEqual(self.driver.calls, [(MUSE, 'receipt-turn', 'synthetic request')])

    def test_interruption_after_reply_witness_exposes_no_receipt_or_payload(self):
        from unittest.mock import patch
        import mairon_room

        store = RoomRegistration(self.state)
        store.register('muse', MUSE, self.factory)
        active = store.resolve('muse', self.factory)
        send = dict(op='send', lane='muse', id='receipt-turn', text='synthetic request')
        status = dict(op='status', lane='muse', id='receipt-turn')
        pending = active.handle(send)
        self.driver.replies = (Incoming(MUSE, 'assistant', pending['message_id'], 'fixture-reply', 'synthetic answer'),)
        before = mairon_room._read_continuity(active.checkpoint)
        original = mairon_room._write_continuity

        def persist_then_interrupt(path, value, **options):
            original(path, value, **options)
            self.assertEqual(mairon_room._read_continuity(path), value)
            self.assertNotEqual(before, value)
            raise OSError('synthetic interruption after receipt witness before SQLite commit')

        with patch.object(mairon_room, '_write_continuity', side_effect=persist_then_interrupt):
            hidden = active.handle(status)
        self.assertEqual((hidden['state'], hidden['text'], hidden['message_id'], hidden['reply_id'], hidden['reply']),
                         ('uncertain', '', None, None, None))
        with active._connect() as c:
            self.assertEqual(active._row(c, 'receipt-turn')[3:], (None, None))
        with self.assertRaisesRegex(RoomError, 'ledger'):
            store.resolve('muse', self.factory)
        self.assertFalse(active.handle(dict(op='ping'))['ok'])
        self.assertEqual(self.driver.calls, [(MUSE, 'receipt-turn', 'synthetic request')])

    def test_missing_registered_ledger_cannot_reopen_or_reregister(self):
        request = dict(op='send', lane='muse', id='prior-send', text='synthetic request')
        registration = RoomRegistration(self.state)
        registration.register('muse', MUSE, self.factory)
        active = registration.resolve('muse', self.factory)
        self.assertEqual(active.handle(request)['message_id'], 'sent-prior-send')
        active.db.unlink()
        self.assertFalse(active.handle(dict(op='ping'))['ok'])
        reopened = RoomRegistration(self.state)
        with self.assertRaisesRegex(RoomError, 'ledger'):
            reopened.resolve('muse', self.factory)
        with self.assertRaisesRegex(RoomError, 'ledger'):
            reopened.register('muse', MUSE, self.factory)
        with self.assertRaisesRegex(RoomError, 'ledger'):
            active.handle(request)
        self.assertFalse(active.db.exists(), 'loss must not create a new history file')
        self.assertEqual(self.driver.calls, [(MUSE, 'prior-send', 'synthetic request')])

    def test_ledger_with_missing_schema_is_not_reinitialized(self):
        import sqlite3
        from contextlib import closing

        store = RoomRegistration(self.state)
        store.register('muse', MUSE, self.factory)
        active = store.resolve('muse', self.factory)
        active.db.unlink()
        active.db.touch(mode=0o600, exist_ok=False)
        with self.assertRaisesRegex(RoomError, 'ledger'):
            RoomRegistration(self.state).resolve('muse', self.factory)
        with closing(sqlite3.connect(active.db)) as c:
            self.assertIsNone(c.execute("SELECT name FROM sqlite_master WHERE name='turns'").fetchone())
        self.assertEqual(self.driver.calls, [])

    def test_redirected_or_unverified_room_stays_unregistered(self):
        self.driver.binding = OTHER_ROOM
        store = RoomRegistration(self.state)
        with self.assertRaises(RoomError): store.register('muse', MUSE, self.factory)
        with self.assertRaises(RoomError): store.resolve('muse', self.factory)
        self.assertEqual(self.driver.calls, [])

    def test_stale_binding_after_reopen_cannot_send(self):
        store = RoomRegistration(self.state)
        store.register('muse', MUSE, self.factory)
        self.driver.binding = OTHER_ROOM
        with self.assertRaises(RoomError): RoomRegistration(self.state).resolve('muse', self.factory)
        self.assertEqual(self.driver.calls, [])

    def test_repeated_exact_registration_idempotent_but_no_alias_or_silent_rebind(self):
        store = RoomRegistration(self.state)
        self.assertEqual(store.register('muse', MUSE, self.factory), MUSE)
        self.assertEqual(store.register('muse', MUSE, self.factory), MUSE)
        with self.assertRaises(RoomError): store.register('alias', MUSE, self.factory)
        self.driver.binding = OTHER_ROOM
        with self.assertRaises(RoomError): store.register('muse', OTHER_ROOM, self.factory)
        self.driver.binding = MUSE
        self.assertEqual(store.resolve('muse', self.factory).binding, MUSE)

    def test_private_owned_root_and_preprovisioned_worker_required(self):
        open_directory = self.state / 'shared'
        open_directory.mkdir(mode=0o755)
        with self.assertRaises(RoomError): RoomRegistration(open_directory).register('muse', MUSE, self.factory)
        with self.assertRaises(RoomError): RoomRegistration(self.state).register('../muse', MUSE, self.factory)
        with self.assertRaises(RoomError): RoomRegistration(self.state).register('missing', MUSE, self.factory)
        self.assertEqual(self.driver.calls, [])
