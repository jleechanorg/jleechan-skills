"""Private registration store for an already authenticated exact-room worker.

Invoke registration only from the operator's authorized setup path. This module
never makes a room writable by itself and never accepts a provider URL, a
browser credential, a socket supplied by a remote caller, or a new grant.
"""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import stat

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


class RoomRegistration:
    def __init__(self, state: Path):
        self.state = state
        _private_owner(state)
        self.db = state / 'room-registration.sqlite3'
        with closing(self._connect()) as c, c:
            c.execute('''CREATE TABLE IF NOT EXISTS registrations (
                lane TEXT PRIMARY KEY, provider TEXT NOT NULL, account TEXT NOT NULL,
                room TEXT NOT NULL, generation TEXT NOT NULL, UNIQUE(provider, account, room))''')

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
                before = c.execute('SELECT provider,account,room,generation FROM registrations WHERE lane=?', (lane,)).fetchone()
                if before == row:
                    return binding
                if before is not None:
                    raise RoomError('Existing room cannot be silently rebound')
                c.execute('INSERT INTO registrations VALUES (?,?,?,?,?)', (lane, *row))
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
                row = c.execute('SELECT provider,account,room,generation FROM registrations WHERE lane=?', (lane,)).fetchone()
        except sqlite3.Error as exc:
            raise RoomError('Room registration could not be read') from exc
        if row is None:
            raise RoomError('Room is not registered')
        binding = Binding(*row)
        root, driver = self._verified(lane, binding, driver_factory)
        return RoomLane(root, lane, binding, driver)


def read_directory_registrations(state: Path) -> dict[str, Binding]:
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
            rows = connection.execute('SELECT lane,provider,account,room,generation FROM registrations ORDER BY lane LIMIT 513').fetchall()
    except sqlite3.Error as exc:
        raise RoomError('Registration database could not be read') from exc
    if len(rows) > 512:
        raise RoomError('Registration directory exceeds its supported size')
    result = {}
    for lane, provider, account, room, generation in rows:
        binding = Binding(provider, account, room, generation)
        _check(lane, binding)
        result[lane] = binding
    return result


def read_directory_handoffs(state: Path, lane: str, binding: Binding) -> dict[str, int] | None:
    """Aggregate locally recorded handoffs for this exact registration. None is not zero."""
    _check(lane, binding)
    try:
        root = Path(state) / ('room-' + lane)
        _private_owner(root)
        db = root / 'room-ledger.sqlite3'
        info = db.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            return None
        with closing(sqlite3.connect(db.absolute().as_uri() + '?mode=ro', uri=True, timeout=1)) as connection:
            results = connection.execute('''SELECT
                COUNT(CASE WHEN mid IS NULL THEN 1 END),
                COUNT(CASE WHEN mid IS NOT NULL AND rid IS NULL THEN 1 END),
                COUNT(CASE WHEN mid IS NOT NULL AND rid IS NOT NULL THEN 1 END)
                FROM turns WHERE lane=? AND binding=?''', (lane, binding_scope(binding))).fetchone()
    except (OSError, RoomError, sqlite3.Error):
        return None
    return dict(zip(('unconfirmed', 'awaitingReply', 'replyRecorded'), results))
