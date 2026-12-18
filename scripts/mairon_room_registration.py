"""Private registration store for an already authenticated exact-room worker.

Invoke registration only from the operator's authorized setup path. This module
never makes a room writable by itself and never accepts a provider URL, a
browser credential, a socket supplied by a remote caller, or a new grant.
"""
from contextlib import closing
from dataclasses import dataclass
import os
from pathlib import Path
import sqlite3
import stat
from uuid import uuid4

try:
    from .mairon_room import Binding, ID, RoomError, RoomLane, _remote_id, binding_scope
except ImportError:
    from mairon_room import Binding, ID, RoomError, RoomLane, _remote_id, binding_scope


def _private_owner(path):
    try:
        info = path.lstat()
    except OSError as exc:
        raise RoomError('Private worker directory is missing') from exc
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RoomError('Worker directory must be private and owned')


def _check(lane, binding):
    if not isinstance(lane, str) or not ID.fullmatch(lane) or lane == 'instinct':
        raise RoomError('Invalid or reserved room lane')
    if not isinstance(binding, Binding) or binding.provider not in ('muse', 'gemini') or not all(
        _remote_id(v) for v in (binding.account_id, binding.room_id, binding.generation)
    ):
        raise RoomError('Invalid exact room binding')


def _incarnation(value):
    if value is not None and (not isinstance(value, str) or len(value) != 32
                              or any(c not in '0123456789abcdef' for c in value)):
        raise RoomError('Invalid local registration incarnation')
    return value


@dataclass(frozen=True)
class DirectoryRegistration:
    binding: Binding
    incarnation: str | None


class RoomRegistration:
    def __init__(self, state: Path):
        self.state = state
        _private_owner(state)
        self.db = state / 'room-registration.sqlite3'
        with closing(self._connect()) as c, c:
            c.execute('BEGIN IMMEDIATE')
            c.execute("""CREATE TABLE IF NOT EXISTS registrations (
                lane TEXT PRIMARY KEY, provider TEXT NOT NULL, account TEXT NOT NULL,
                room TEXT NOT NULL, generation TEXT NOT NULL, incarnation TEXT,
                UNIQUE(provider, account, room))""")
            if 'incarnation' not in {column[1] for column in c.execute('PRAGMA table_info(registrations)')}:
                c.execute('ALTER TABLE registrations ADD COLUMN incarnation TEXT')

    def _connect(self):
        _private_owner(self.state)
        try:
            with os.fdopen(os.open(self.db, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600), 'rb') as f:
                info = os.fstat(f.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                    raise RoomError('Registration database must be private and owned')
            return sqlite3.connect(self.db, timeout=2)
        except (OSError, sqlite3.Error) as exc:
            raise RoomError('Registration database is unavailable') from exc

    def _verified(self, lane, binding, driver_factory):
        _check(lane, binding)
        root = self.state / ('room-' + lane)
        _private_owner(root)
        try:
            driver = driver_factory(root, binding)
            if driver.probe(binding) != binding:
                raise RoomError('Worker did not verify the exact account and room generation')
        except OSError as exc:
            raise RoomError('Exact room not reachable') from exc
        return root, driver

    def register(self, lane, binding, driver_factory):
        self._verified(lane, binding, driver_factory)
        row = (binding.provider, binding.account_id, binding.room_id, binding.generation)
        try:
            with closing(self._connect()) as c, c:
                c.execute('BEGIN IMMEDIATE')
                before = c.execute('SELECT provider,account,room,generation,incarnation FROM registrations WHERE lane=?', (lane,)).fetchone()
                if before is not None:
                    if before[:4] != row:
                        raise RoomError('Existing room cannot be silently rebound')
                    if _incarnation(before[4]) is None:
                        # An explicit verified registration can upgrade an unbound legacy row.
                        # Old turns are not attributed to this newly proven incarnation.
                        c.execute('UPDATE registrations SET incarnation=? WHERE lane=?', (uuid4().hex, lane))
                    return binding
                c.execute('INSERT INTO registrations (lane,provider,account,room,generation,incarnation) '
                          'VALUES (?,?,?,?,?,?)', (lane, *row, uuid4().hex))
        except sqlite3.IntegrityError as exc:
            raise RoomError('This account and room are already registered to another lane') from exc
        except sqlite3.Error as exc:
            raise RoomError('Room registration could not be written') from exc
        return binding

    def resolve(self, lane, driver_factory):
        if not isinstance(lane, str) or not ID.fullmatch(lane) or lane == 'instinct':
            raise RoomError('Invalid or reserved room lane')
        try:
            with closing(self._connect()) as c:
                row = c.execute('SELECT provider,account,room,generation,incarnation FROM registrations WHERE lane=?', (lane,)).fetchone()
        except sqlite3.Error as exc:
            raise RoomError('Room registration could not be read') from exc
        if row is None:
            raise RoomError('Room is not registered')
        binding = Binding(*row[:4])
        incarnation = _incarnation(row[4])
        root, driver = self._verified(lane, binding, driver_factory)
        return RoomLane(root, lane, binding, driver, incarnation=incarnation)


def read_directory_registrations(state: Path) -> dict[str, DirectoryRegistration]:
    """Read previously verified registrations, not live presence. Never opens a worker."""
    state = Path(state)
    _private_owner(state)
    db = state / 'room-registration.sqlite3'
    try:
        info = db.lstat()
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise RoomError('Registration database is unavailable') from exc
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RoomError('Registration database must be private and owned')
    try:
        with closing(sqlite3.connect(db.absolute().as_uri() + '?mode=ro', uri=True, timeout=2)) as connection:
            migrated = 'incarnation' in {column[1] for column in connection.execute('PRAGMA table_info(registrations)')}
            if migrated:
                rows = connection.execute('SELECT lane,provider,account,room,generation,incarnation FROM registrations ORDER BY lane LIMIT 513').fetchall()
            else:
                rows = connection.execute('SELECT lane,provider,account,room,generation,NULL FROM registrations ORDER BY lane LIMIT 513').fetchall()
    except sqlite3.Error as exc:
        raise RoomError('Registration database could not be read') from exc
    if len(rows) > 512:
        raise RoomError('Registration directory exceeds its supported size')
    result = {}
    for lane, provider, account, room, generation, incarnation in rows:
        binding = Binding(provider, account, room, generation)
        _check(lane, binding)
        result[lane] = DirectoryRegistration(binding, _incarnation(incarnation))
    return result


def read_directory_handoffs(state: Path, lane: str, registration: DirectoryRegistration) -> dict[str, int] | None:
    """Aggregate only this verified incarnation. A stale or uninitialized ledger is not zero."""
    _check(lane, registration.binding)
    if _incarnation(registration.incarnation) is None:
        return None
    scope = binding_scope(registration.binding, registration.incarnation)
    try:
        root = Path(state) / ('room-' + lane)
        _private_owner(root)
        db = root / 'room-ledger.sqlite3'
        info = db.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            return None
        with closing(sqlite3.connect(db.absolute().as_uri() + '?mode=ro', uri=True, timeout=1)) as connection:
            results = connection.execute('''SELECT
                COUNT(CASE WHEN turns.id IS NOT NULL AND mid IS NULL THEN 1 END),
                COUNT(CASE WHEN mid IS NOT NULL AND rid IS NULL THEN 1 END),
                COUNT(CASE WHEN mid IS NOT NULL AND rid IS NOT NULL THEN 1 END)
                FROM verified_registration_scopes AS verified
                LEFT JOIN turns ON turns.lane=verified.lane AND turns.binding=verified.binding
                WHERE verified.lane=? AND verified.binding=?
                GROUP BY verified.lane,verified.binding''', (lane, scope)).fetchone()
    except (OSError, RoomError, sqlite3.Error):
        return None
    return dict(zip(('unconfirmed', 'awaitingReply', 'replyRecorded'), results)) if results is not None else None
