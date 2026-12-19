"""Private registration store for an already authenticated exact-room worker.

Invoke registration only from the operator's authorized setup path. This module
never makes a room writable by itself and never accepts a provider URL, a
browser credential, a socket supplied by a remote caller, or a new grant.
"""
from contextlib import closing
from pathlib import Path
import os
import secrets
import sqlite3

from mairon_room import Binding, ID, RoomError, RoomLane, _private_owner, _private_sqlite, _remote_id, _read_continuity, _write_continuity, _content_witness


def _check(lane, binding):
    # mairon/SOUL.md:161-169 limits room access to the designated route and
    # confers no new room or account authority. Keep the built-in lane reserved.
    if not isinstance(lane, str) or not ID.fullmatch(lane) or lane == 'instinct':
        raise RoomError('Invalid or reserved room lane')
    if not isinstance(binding, Binding) or binding.provider not in ('muse', 'gemini') or not all(
        _remote_id(v) for v in (binding.account_id, binding.room_id, binding.generation)
    ):
        raise RoomError('Invalid exact room binding')


class RoomRegistration:
    def __init__(self, state: Path):
        self.state = state
        # Owner-only state is a local implementation boundary, not a room grant
        # (room authority: mairon/SOUL.md:161-169).
        _private_owner(state)
        self.db = state / 'room-registration.sqlite3'
        self.anchor = state / 'room-registration.continuity'
        if not os.path.lexists(self.anchor):
            # Never silently start a second registry over any existing ledger.
            # A crash during first initialization leaves a fail-closed sentinel.
            if os.path.lexists(self.db) or any(
                os.path.lexists(path / name)
                for path in state.glob('room-*')
                for name in ('room-ledger.sqlite3', 'room-ledger.continuity')
            ):
                raise RoomError('Existing room registry continuity is unavailable')
            try:
                identity = secrets.token_hex(24)
                _write_continuity(self.anchor, _content_witness("registry", identity), first=True)
                with closing(_private_sqlite(self.state, self.db.name)) as c, c:
                    c.execute('''CREATE TABLE registrations (
                        lane TEXT PRIMARY KEY, provider TEXT NOT NULL, account TEXT NOT NULL,
                        room TEXT NOT NULL, generation TEXT NOT NULL, UNIQUE(provider, account, room))''')
                    c.execute('CREATE TABLE registry_instance (identity TEXT PRIMARY KEY)')
                    c.execute('INSERT INTO registry_instance VALUES (?)', (identity,))
            except (OSError, sqlite3.Error) as exc:
                raise RoomError('Room registry could not be initialized') from exc
        with closing(self._connect()) as c:
            c.execute('BEGIN')
            self._registry_continuity(c)

    def _connect(self):
        try:
            return _private_sqlite(self.state, self.db.name, create=False)
        except (sqlite3.Error, RoomError) as exc:
            raise RoomError('Existing room registry continuity is unavailable') from exc

    def _registry_witness(self, c, instance):
        return _content_witness('registry', instance, c.execute(
            'SELECT lane,provider,account,room,generation FROM registrations ORDER BY lane'
        ))

    def _registry_continuity(self, c):
        try:
            identity = c.execute('SELECT identity FROM registry_instance').fetchall()
            if len(identity) != 1 or not isinstance(identity[0][0], str):
                raise RoomError('Existing room registry identity changed')
            instance = identity[0][0]
            if _read_continuity(self.anchor) != self._registry_witness(c, instance):
                raise RoomError('Existing room registry lost content continuity')
            return instance
        except sqlite3.Error as exc:
            raise RoomError('Existing room registry continuity is unavailable') from exc

    def _require_registration(self, lane, binding):
        expected = (binding.provider, binding.account_id, binding.room_id, binding.generation)
        try:
            with closing(self._connect()) as c:
                c.execute('BEGIN')
                self._registry_continuity(c)
                row = c.execute('SELECT provider,account,room,generation FROM registrations WHERE lane=?', (lane,)).fetchone()
        except sqlite3.Error as exc:
            raise RoomError('Existing room registry continuity is unavailable') from exc
        if row != expected:
            raise RoomError('Existing room registry binding changed')

    def _verified(self, lane, binding, driver_factory):
        _check(lane, binding)
        root = self.state / ('room-' + lane)
        # mairon/SOUL.md:161-169 limits each room to its designated decision maker.
        # This private worker must prove its exact binding before use.
        _private_owner(root)
        try:
            driver = driver_factory(root, binding)
            if driver.probe(binding) != binding:
                raise RoomError('Worker did not verify the exact account and room generation')
        except OSError as exc:
            raise RoomError('Exact room not reachable') from exc
        return root, driver

    def register(self, lane, binding, driver_factory):
        root, driver = self._verified(lane, binding, driver_factory)
        row = (binding.provider, binding.account_id, binding.room_id, binding.generation)
        try:
            with closing(self._connect()) as c, c:
                c.execute('BEGIN IMMEDIATE')
                instance = self._registry_continuity(c)
                before = c.execute('SELECT provider,account,room,generation FROM registrations WHERE lane=?', (lane,)).fetchone()
                if before == row:
                    RoomLane(root, lane, binding, driver)
                    return binding
                # mairon/SOUL.md:161-169 requires one designated decision maker
                # per room and no expansion. The UNIQUE key rejects aliases.
                if before is not None:
                    raise RoomError('Existing room cannot be silently rebound')
                c.execute('INSERT INTO registrations VALUES (?,?,?,?,?)', (lane, *row))
                # Only a first registration provisions the ledger, before the
                # registry commit can make that lane visible to resolve().
                RoomLane(root, lane, binding, driver, provision=True)
                _write_continuity(self.anchor, self._registry_witness(c, instance))
        except sqlite3.IntegrityError as exc:
            raise RoomError('This account and room are already registered to another lane') from exc
        except (sqlite3.Error, OSError) as exc:
            raise RoomError('Room registration could not be written') from exc
        return binding

    def resolve(self, lane, driver_factory):
        # mairon/SOUL.md:168-169: a read is not a new room grant.
        if not isinstance(lane, str) or not ID.fullmatch(lane) or lane == 'instinct':
            raise RoomError('Invalid or reserved room lane')
        try:
            with closing(self._connect()) as c:
                c.execute('BEGIN')
                self._registry_continuity(c)
                row = c.execute('SELECT provider,account,room,generation FROM registrations WHERE lane=?', (lane,)).fetchone()
        except sqlite3.Error as exc:
            raise RoomError('Room registration could not be read') from exc
        if row is None:
            raise RoomError('Room is not registered')
        binding = Binding(*row)
        root, driver = self._verified(lane, binding, driver_factory)
        return RoomLane(root, lane, binding, driver,
                        registration_guard=lambda: self._require_registration(lane, binding))
