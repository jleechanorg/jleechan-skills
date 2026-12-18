"""Private registration store for an already authenticated exact-room worker.

Invoke registration only from the operator's authorized setup path. This module
never makes a room writable by itself and never accepts a provider URL, a
browser credential, a socket supplied by a remote caller, or a new grant.
"""
from contextlib import closing
from pathlib import Path
import sqlite3

from mairon_room import Binding, ID, RoomError, RoomLane, _private_owner, _private_sqlite, _remote_id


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
        with closing(self._connect()) as c, c:
            c.execute('''CREATE TABLE IF NOT EXISTS registrations (
                lane TEXT PRIMARY KEY, provider TEXT NOT NULL, account TEXT NOT NULL,
                room TEXT NOT NULL, generation TEXT NOT NULL, UNIQUE(provider, account, room))''')

    def _connect(self):
        return _private_sqlite(self.state, self.db.name)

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
        except sqlite3.IntegrityError as exc:
            raise RoomError('This account and room are already registered to another lane') from exc
        except sqlite3.Error as exc:
            raise RoomError('Room registration could not be written') from exc
        return binding

    def resolve(self, lane, driver_factory):
        # mairon/SOUL.md:168-169: a read is not a new room grant.
        if not isinstance(lane, str) or not ID.fullmatch(lane) or lane == 'instinct':
            raise RoomError('Invalid or reserved room lane')
        try:
            with closing(self._connect()) as c:
                row = c.execute('SELECT provider,account,room,generation FROM registrations WHERE lane=?', (lane,)).fetchone()
        except sqlite3.Error as exc:
            raise RoomError('Room registration could not be read') from exc
        if row is None:
            raise RoomError('Room is not registered')
        binding = Binding(*row)
        root, driver = self._verified(lane, binding, driver_factory)
        return RoomLane(root, lane, binding, driver)
