import tempfile
import unittest
from pathlib import Path
from mairon_room import Binding, Incoming, RoomError, RoomLane
from mairon_room_registration import RoomRegistration, read_directory_handoffs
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


    def test_workload_counts_only_exact_bound_handoffs_without_probing(self):
        store = RoomRegistration(self.state)
        store.register('muse', MUSE, self.factory)
        self.assertIsNone(read_directory_handoffs(self.state, 'muse', MUSE))
        lane = store.resolve('muse', self.factory)
        self.assertEqual(read_directory_handoffs(self.state, 'muse', MUSE),
                         {'unconfirmed': 0, 'awaitingReply': 0, 'replyRecorded': 0})
        for ident in ('first', 'second', 'third'):
            self.driver.raise_send = ident == 'third'
            lane.handle(dict(op='send', id=ident, text='synthetic room work'))
        self.driver.replies = (Incoming(MUSE, 'assistant', 'sent-second', 'reply-second', 'fixture reply'),)
        lane.handle(dict(op='status', id='second'))
        other = Binding(MUSE.provider, MUSE.account_id, MUSE.room_id, 'new-generation')
        RoomLane(self.state / 'room-muse', 'muse', other, SyntheticRoom(other)).handle(
            dict(op='send', id='foreign', text='different generation'))
        self.assertEqual(read_directory_handoffs(self.state, 'muse', MUSE),
                         {'unconfirmed': 1, 'awaitingReply': 1, 'replyRecorded': 1})
        self.assertEqual(len(self.driver.calls), 3)
        self.assertEqual(read_directory_handoffs(self.state, 'muse', other),
                         {'unconfirmed': 0, 'awaitingReply': 1, 'replyRecorded': 0})
