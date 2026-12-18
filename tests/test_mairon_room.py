import tempfile
import unittest
from pathlib import Path
from mairon_room import Binding, Incoming, Outgoing, RoomError, RoomLane


MUSE = Binding('muse', 'fixture-account-1', 'fixture-muse-room', 'fixture-epoch-1')
GEMINI = Binding('gemini', 'fixture-account-2', 'fixture-gemini-room', 'fixture-epoch-1')


class SyntheticRoom:
    def __init__(self, binding):
        self.binding = binding
        self.calls = []
        self.replies = ()
        self.raise_send = False

    def probe(self, expected):
        return self.binding

    def send(self, expected, work_id, text):
        self.calls.append((expected,work_id,text))
        if self.raise_send:
            raise TimeoutError
        return Outgoing(self.binding, work_id, 'sent-' + work_id)

    def read_replies(self, expected, parent_id):
        return self.replies


class RoomContract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.room = SyntheticRoom(MUSE)
        self.muse = RoomLane(self.root, 'muse', MUSE, self.room, provision=True)
        self.send = dict(op='send', id='turn-1', text='fixture prompt', lane='muse')
        self.status = dict(op='status', id='turn-1', lane='muse')

    def test_ping_no_send_and_wrong_binding_offline(self):
        self.assertTrue(self.muse.handle(dict(op='ping'))['ok'])
        self.assertEqual(self.room.calls, [])
        self.room.binding = GEMINI
        self.assertFalse(self.muse.handle(dict(op='ping'))['ok'])
        self.assertEqual(self.muse.handle(self.send)['state'], 'uncertain')
        self.assertEqual(self.room.calls, [])

    def test_send_status_restart_duplicate_and_direct_correlation(self):
        first = self.muse.handle(self.send)
        self.assertEqual((first['state'], first['message_id']), ('pending','sent-turn-1'))
        reopen = RoomLane(self.root, 'muse', MUSE, self.room)
        self.assertEqual(reopen.handle(self.send), first)
        exact = Incoming(MUSE,'assistant','sent-turn-1','reply-1','fixture response')
        self.room.replies=(exact,exact)
        final = reopen.handle(self.status)
        self.assertEqual((final['state'],final['reply_id'],final['reply']),('replied','reply-1','fixture response'))
        self.assertEqual(reopen.handle(self.status), final)
        self.assertEqual(len(self.room.calls), 1)

    def test_wrong_parent_foreign_room_and_ambiguous_reply_cannot_settle(self):
        self.muse.handle(self.send)
        good = Incoming(MUSE,'assistant','sent-turn-1','reply-1','fixture response')
        for replies in (
            (Incoming(MUSE,'assistant','unrelated','reply-other','looks similar'),),
            (Incoming(GEMINI,'assistant','sent-turn-1','reply-other','foreign'),),
            (good,Incoming(MUSE,'assistant','sent-turn-1','reply-2','another')),
            (Incoming(MUSE,'user','sent-turn-1','reply-2','not assistant'),),
        ):
            with self.subTest(replies=replies):
                self.room.replies = replies
                self.assertEqual(self.muse.handle(self.status)['state'],'uncertain')
        self.room.replies=(good,)
        self.assertEqual(self.muse.handle(self.status)['reply_id'],'reply-1')

    def test_timeout_never_replays_or_leaks_and_lane_mismatch_errors(self):
        self.room.raise_send = True
        self.assertEqual(self.muse.handle(self.send)['state'],'uncertain')
        self.room.raise_send=False
        reopened=RoomLane(self.root,'muse',MUSE,self.room)
        self.assertEqual(reopened.handle(self.send)['state'],'uncertain')
        self.assertEqual(reopened.handle(self.status)['state'],'uncertain')
        self.assertEqual(len(self.room.calls),1)
        uncertain = reopened.handle(self.send|{'text':'different'})
        self.assertEqual((uncertain['state'], uncertain['text']), ('uncertain', ''))
        with self.assertRaises(RoomError):
            reopened.handle(self.send|{'lane':'gemini'})

    def test_gemini_separate_driver_and_binding_change_is_fail_closed(self):
        self.muse.handle(self.send)
        g=RoomLane(self.root,'gemini',GEMINI,SyntheticRoom(GEMINI))
        self.assertTrue(g.handle(dict(op='ping'))['ok'])
        self.assertEqual(g.handle(self.status|{'lane':'gemini'})['text'],'')
        other = Binding(MUSE.provider,MUSE.account_id,MUSE.room_id,'new-epoch')
        room=RoomLane(self.root, 'muse', other, SyntheticRoom(other))
        self.assertEqual(room.handle(self.status)['text'],'')
        self.assertEqual(room.handle(self.send)['state'],'uncertain')
        self.assertEqual(room.driver.calls,[])

    def test_room_ledger_must_remain_owner_private(self):
        self.assertEqual(self.muse.db.stat().st_mode & 0o777, 0o600)
        self.muse.db.chmod(0o640)
        with self.assertRaises(RoomError):
            self.muse.handle(self.status)

    def test_send_probe_holds_no_sqlite_write_transaction(self):
        import sqlite3
        calls = []
        def probe(expected):
            with sqlite3.connect(self.muse.db, timeout=0) as writer:
                writer.execute('BEGIN IMMEDIATE')
            calls.append(expected)
            return expected
        self.room.probe = probe
        self.assertEqual(self.muse.handle(self.send)['state'], 'pending')
        self.assertEqual(calls, [MUSE])
        self.assertEqual(len(self.room.calls), 1)

    def test_concurrent_duplicate_never_reposts_a_reserved_send(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        posted = Event()
        release = Event()
        original = self.room.send
        def delayed(binding, work_id, text):
            posted.set()
            if not release.wait(2):
                raise TimeoutError
            return original(binding, work_id, text)
        self.room.send = delayed
        with ThreadPoolExecutor(max_workers=2) as workers:
            first = workers.submit(self.muse.handle, self.send)
            try:
                self.assertTrue(posted.wait(2))
                intervening = workers.submit(self.muse.handle, self.send).result(2)
                self.assertEqual((intervening['state'], intervening['text']), ('uncertain', ''))
            finally:
                release.set()
            self.assertEqual(first.result(2)['state'], 'pending')
        self.assertEqual(len(self.room.calls), 1)
        self.assertEqual(self.muse.handle(self.send)['message_id'], 'sent-turn-1')
        self.assertEqual(len(self.room.calls), 1)

    def test_opening_another_connection_cannot_release_live_sqlite_process_locks(self):
        import sqlite3
        import subprocess
        import sys
        from contextlib import closing
        from mairon_room import _private_sqlite

        writer = """import sqlite3,sys
with sqlite3.connect(sys.argv[1], timeout=0) as db:
    try:
        db.execute('BEGIN IMMEDIATE')
    except sqlite3.OperationalError as exc:
        assert 'locked' in str(exc)
        print('blocked')
    else:
        print('acquired')
"""
        def external_writer():
            return subprocess.run([sys.executable, '-c', writer, str(self.muse.db)],
                                  capture_output=True, text=True, check=True, timeout=5).stdout.strip()

        with closing(self.muse._connect()) as active:
            active.execute('BEGIN IMMEDIATE')
            self.assertEqual(external_writer(), 'blocked')
            with closing(_private_sqlite(self.root, self.muse.db.name)) as reopened:
                self.assertEqual(external_writer(), 'blocked')
                self.assertIsNotNone(reopened)
            self.assertEqual(external_writer(), 'blocked')
            with closing(_private_sqlite(self.root, self.muse.db.name, read_only=True)) as reader:
                reader.execute('SELECT COUNT(*) FROM turns').fetchone()
                self.assertEqual(external_writer(), 'blocked')
            self.assertEqual(external_writer(), 'blocked')
            active.rollback()
        self.assertEqual(external_writer(), 'acquired')

    def test_read_only_missing_db_is_not_created(self):
        from mairon_room import _private_sqlite
        self.assertIsNone(_private_sqlite(self.root, 'missing.sqlite3', read_only=True))
        self.assertFalse((self.root / 'missing.sqlite3').exists())

    def test_ledger_refuses_a_symlink_even_when_target_is_owner_private(self):
        target = self.root / 'actual.sqlite3'
        self.muse.db.rename(target)
        self.muse.db.symlink_to(target)
        with self.assertRaises(RoomError):
            self.muse.handle(self.status)
        self.assertTrue(self.muse.db.is_symlink())
        self.assertEqual(self.room.calls, [])

    def test_after_send_sqlite_lock_returns_uncertain_and_retry_does_not_post(self):
        import sqlite3
        from contextlib import closing

        dispatch = self.room.send
        open_ledger = self.muse._connect

        def fast_ledger():
            connection = open_ledger()
            connection.execute("PRAGMA busy_timeout=25")
            return connection

        with closing(sqlite3.connect(self.muse.db, timeout=0)) as lock:
            def send_then_lock(binding, work_id, text):
                result = dispatch(binding, work_id, text)
                lock.execute("BEGIN IMMEDIATE")
                return result

            self.muse._connect = fast_ledger
            self.room.send = send_then_lock
            try:
                result = self.muse.handle(self.send)
            finally:
                lock.rollback()

        self.assertEqual(result, dict(id="turn-1", lane="muse", text="", state="uncertain",
                                      message_id=None, reply_id=None, reply=None))
        self.room.send = dispatch
        reopened = RoomLane(self.root, "muse", MUSE, self.room)
        self.assertEqual(reopened.handle(self.send), result)
        self.assertEqual(reopened.handle(self.status), result)
        self.assertEqual(len(self.room.calls), 1)

    def test_history_not_disclosed_or_compared_without_binding_and_remote_receipt(self):
        self.assertEqual(self.muse.handle(self.send)['state'], 'pending')
        changed = Binding(MUSE.provider, MUSE.account_id, MUSE.room_id, 'another-generation')
        lane = RoomLane(self.root, 'muse', changed, SyntheticRoom(changed))
        for adapter in (lane, self.muse):
            adapter.driver.binding = GEMINI
            expected = dict(id='turn-1', lane='muse', text='', state='uncertain',
                            message_id=None, reply_id=None, reply=None)
            self.assertEqual(adapter.handle(self.status), expected)
            self.assertEqual(adapter.handle(self.send), expected)
            self.assertEqual(adapter.handle(self.send | {'text': 'different'}), expected)
        self.assertEqual(lane.driver.calls, [])
        self.assertEqual(len(self.room.calls), 1)

    def test_duplicate_revalidates_room_after_reading_cached_receipt(self):
        self.muse.handle(self.send)
        self.room.replies = (Incoming(MUSE, 'assistant', 'sent-turn-1', 'reply-1', 'fixture reply'),)
        self.assertEqual(self.muse.handle(self.status)['state'], 'replied')
        read_row = self.muse._row
        transaction = None

        def row_then_change(connection, ident):
            nonlocal transaction
            transaction = connection
            row = read_row(connection, ident)
            self.room.binding = GEMINI
            return row

        def probe(expected):
            if transaction is not None:
                self.assertFalse(transaction.in_transaction)
            return self.room.binding

        def no_reply_read(*_):
            self.fail('cached duplicate must not poll a different room')

        self.muse._row = row_then_change
        self.room.probe = probe
        self.room.read_replies = no_reply_read
        expected = dict(id='turn-1', lane='muse', text='', state='uncertain',
                        message_id=None, reply_id=None, reply=None)
        for payload in (self.send, self.send | {'text': 'different template'}):
            with self.subTest(payload=payload):
                self.room.binding = MUSE
                transaction = None
                self.assertEqual(self.muse.handle(payload), expected)
        self.assertEqual(len(self.room.calls), 1)

    def test_sqlite_contention_maps_to_contract_without_dispatch_or_disclosure(self):
        import sqlite3
        from contextlib import closing

        open_ledger = self.muse._connect
        def fast_ledger():
            c = open_ledger()
            c.execute('PRAGMA busy_timeout=25')
            return c

        self.muse._connect = fast_ledger
        with closing(sqlite3.connect(self.muse.db, timeout=0)) as lock:
            lock.execute('BEGIN IMMEDIATE')
            try:
                with self.assertRaisesRegex(RoomError, 'ledger'):
                    self.muse.handle(self.send)
            finally:
                lock.rollback()
            self.assertEqual(self.room.calls, [])
            self.assertEqual(self.muse.handle(self.send)['state'], 'pending')
            self.room.replies = (Incoming(MUSE, 'assistant', 'sent-turn-1', 'reply-1', 'fixture reply'),)
            lock.execute('BEGIN IMMEDIATE')
            try:
                result = self.muse.handle(self.status)
            finally:
                lock.rollback()
            lock.execute('BEGIN EXCLUSIVE')
            try:
                self.assertEqual(self.muse.handle(self.status), result)
            finally:
                lock.rollback()
        self.assertEqual(result, dict(id='turn-1', lane='muse', text='', state='uncertain',
                                      message_id=None, reply_id=None, reply=None))
        self.assertEqual(self.muse.handle(self.status)['reply'], 'fixture reply')
        self.assertEqual(len(self.room.calls), 1)

    def test_reply_may_exceed_prompt_limit_with_exact_parent_receipt(self):
        self.muse.handle(self.send)
        text = 'a' * 16_001
        self.room.replies = (Incoming(MUSE, 'assistant', 'sent-turn-1', 'reply-1', text),)
        self.assertEqual(self.muse.handle(self.status)['reply'], text)
        self.assertEqual(self.muse.handle(self.status)['reply'], text)
        self.assertEqual(len(self.room.calls), 1)

    def test_no_attachment_or_reply_capability(self):
        self.assertEqual(self.muse.handle(dict(op='ping'))['capabilities'],{'attachments':False,'threaded_replies':False})
        for field in ('attachments','reply_to'):
            with self.assertRaises(RoomError):
                self.muse.handle(self.send|{field:['unsupported']})
        self.assertEqual(self.room.calls,[])


class RunnerWire(unittest.TestCase):
    def test_exact_live_socket_envelope_with_synthetic_workers(self):
        import json
        import socket
        import threading
        from dataclasses import asdict
        from mairon_room_runner import MuseRoomRunner, GeminiRoomRunner
        for binding, cls in ((MUSE,MuseRoomRunner),(GEMINI,GeminiRoomRunner)):
            with self.subTest(provider=binding.provider), tempfile.TemporaryDirectory() as d:
                sock=Path(d)/'runner.sock'; calls=[]
                def service(server):
                    for _ in range(5):
                        c,_=server.accept()
                        with c, c.makefile('rb') as wire:
                            q=json.loads(wire.readline()); calls.append(q)
                            data=dict(op=q['op'],binding=asdict(binding))
                            if q['op']=='probe':data.update(authenticated=True,composer_available=True)
                            elif q['op']=='send':data.update(work_id=q['work_id'],message_id='fixture-sent',receipt_kind='verified_message_id')
                            else:data.update(parent_id='fixture-sent',receipt_kind='direct_parent',replies=[dict(binding=asdict(binding),role='assistant',parent_id='fixture-sent',reply_id='fixture-answer',text='synthetic only')])
                            c.sendall(json.dumps(data).encode()+b'\n')
                with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as server:
                    server.bind(str(sock));sock.chmod(0o600);server.listen();server.settimeout(5)
                    t=threading.Thread(target=service,args=(server,),daemon=True);t.start()
                    client=RoomLane(Path(d),binding.provider,binding,cls(sock,binding), provision=True)
                    self.assertTrue(client.handle(dict(op='ping'))['ok'])
                    self.assertEqual(client.handle(dict(op='send',id='one',text='synthetic question'))['state'],'pending')
                    self.assertEqual(client.handle(dict(op='status',id='one'))['reply_id'],'fixture-answer')
                    t.join(timeout=5)
                    self.assertEqual([x['op'] for x in calls],['probe','probe','send','probe','read_replies'])
                    self.assertTrue(all(x['binding']==asdict(binding) for x in calls))

    def test_absent_socket_is_offline_and_never_creates_a_fake_lane(self):
        from mairon_room_runner import MuseRoomRunner
        with tempfile.TemporaryDirectory() as d:
            client=RoomLane(Path(d),'muse',MUSE,MuseRoomRunner(Path(d)/'runner.sock',MUSE), provision=True)
            self.assertFalse(client.handle(dict(op='ping'))['ok'])
            self.assertEqual(client.handle(dict(op='send',id='one',text='synthetic only'))['state'],'uncertain')
            self.assertEqual(client.handle(dict(op='status',id='one'))['text'],'')
