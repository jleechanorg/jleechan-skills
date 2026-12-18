import tempfile
import unittest
from pathlib import Path
from mairon_room import Binding, RoomError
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
