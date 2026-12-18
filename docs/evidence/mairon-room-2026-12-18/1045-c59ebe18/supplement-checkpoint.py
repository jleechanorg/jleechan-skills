"""Synthetic boundary test: persist the real independent checkpoint then fail before SQLite commit."""
import sqlite3,tempfile
from pathlib import Path
from unittest.mock import patch
import mairon_room as ledger
import mairon_room_registration as registry
from test_mairon_room import SyntheticRoom
from pytest import raises
binding=ledger.Binding('muse','fixture-account','fixture-room','fixture-gen')

def rows(path, table):
    with sqlite3.connect(f'file:{path}?mode=ro',uri=True) as c: return c.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]

def break_commit_after_real_fsync(module, file):
    original=module._write_continuity
    def fault(path, value, *, first=False):
        original(path,value,first=first)
        if path.name==file and not first:
            assert ledger._read_continuity(path)==value
            raise OSError('synthetic interruption after successful witness fsync, before SQLite commit')
    return patch.object(module,'_write_continuity',fault)

def test_registration_commit_interruption_refuses_pending_lane_and_alias():
    with tempfile.TemporaryDirectory(prefix='room-registry-interruption.') as tmp:
        state=Path(tmp)
        for lane in ('muse','alias'): (state / ('room-'+lane)).mkdir(mode=0o700)
        store=registry.RoomRegistration(state)
        worker=SyntheticRoom(binding); factory=lambda *_:worker
        before=ledger._read_continuity(store.anchor)
        with break_commit_after_real_fsync(registry,'room-registration.continuity'):
            with raises(ledger.RoomError,match='registry|registration'):
                store.register('muse',binding,factory)
        assert rows(store.db,'registrations')==0
        assert ledger._read_continuity(store.anchor)!=before
        assert (state/'room-muse/room-ledger.sqlite3').is_file()
        with raises(ledger.RoomError,match='registry'):
            registry.RoomRegistration(state).register('alias',binding,factory)
        with raises(ledger.RoomError,match='registry'):
            store.resolve('muse',factory)
        assert not (state/'room-alias/room-ledger.sqlite3').exists()
        assert worker.calls==[]

def test_reservation_commit_interruption_refuses_active_and_reopened_dispatch():
    with tempfile.TemporaryDirectory(prefix='room-ledger-interruption.') as tmp:
        state=Path(tmp); (state/'room-muse').mkdir(mode=0o700)
        store=registry.RoomRegistration(state)
        worker=SyntheticRoom(binding); factory=lambda *_:worker
        store.register('muse',binding,factory)
        active=store.resolve('muse',factory)
        req=dict(op='send',lane='muse',id='interrupted',text='no external target')
        before=ledger._read_continuity(active.checkpoint)
        with break_commit_after_real_fsync(ledger,'room-ledger.continuity'):
            with raises(ledger.RoomError,match='ledger'):
                active.handle(req)
        assert rows(active.db,'turns')==0
        assert ledger._read_continuity(active.checkpoint)!=before
        assert not active.handle(dict(op='ping'))['ok']
        with raises(ledger.RoomError,match='ledger'): active.handle(req)
        with raises(ledger.RoomError,match='ledger'): store.resolve('muse',factory)
        assert worker.calls==[]
