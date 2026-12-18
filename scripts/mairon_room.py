"""Mairon text-only room adapter. The caller supplies a trusted room driver.

Mount handle() behind the existing authenticated /v1/chat HTTPS boundary.
This module does not create browser sessions, inspect cookies, or choose rooms.
"""
from dataclasses import dataclass
import hashlib
from contextlib import closing
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
from typing import Protocol


ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
MAX_TEXT = 16_000


class RoomError(ValueError):
    pass


@dataclass(frozen=True)
class Binding:
    provider: str
    account_id: str
    room_id: str
    generation: str


@dataclass(frozen=True)
class Outgoing:
    binding: Binding
    work_id: str
    message_id: str


@dataclass(frozen=True)
class Incoming:
    binding: Binding
    role: str
    parent_id: str
    reply_id: str
    text: str


class RoomDriver(Protocol):
    """A trusted exact-room driver must enforce the binding atomically at use.

    probe is read-only: a provider name, URL or authenticated account alone is
    insufficient. send returns the verified remote authoring ID, never guesses
    one. read_replies returns authoritative direct-parent evidence or nothing;
    visible order, matching text, and timestamps aren't direct parent evidence.
    """

    def probe(self, expected: Binding) -> Binding | None: ...
    def send(self, expected: Binding, work_id: str, text: str) -> Outgoing: ...
    def read_replies(self, expected: Binding, parent_id: str) -> tuple[Incoming, ...]: ...


def _remote_id(value):
    return isinstance(value, str) and 0 < len(value) <= 512 and value == value.strip() and value.isprintable()


def _private_owner(path):
    try:
        info = path.lstat()
    except OSError as exc:
        raise RoomError("Private worker directory is missing") from exc
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RoomError("Worker directory must be private and owned")
    return info


def _install_empty_private_db(directory, leaf):
    """Write-once publish an unused inode only after its private fd is closed."""
    temporary = ".room-db-" + secrets.token_hex(16)
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                 0o600, dir_fd=directory)
    try:
        os.close(fd)
        try:
            os.link(temporary, leaf, src_dir_fd=directory, dst_dir_fd=directory,
                    follow_symlinks=False)
        except FileExistsError:
            # A concurrent creator or non-regular leaf won. The caller
            # validates the actual destination rather than replacing it.
            pass
    finally:
        os.unlink(temporary, dir_fd=directory)


def _private_sqlite(state, leaf, *, read_only=False, create=True):
    # Don't independently open/close an existing DB inode: on Unix, closing
    # even an unrelated fd for that inode can release SQLite's POSIX locks
    # for other live connections in this process. Use no-follow metadata
    # checks in the owner-only directory; let SQLite alone open the DB.
    path = (state / leaf).absolute()
    conn = None
    try:
        directory = os.open(state, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            root = _private_owner(state)
            if not os.path.samestat(root, os.fstat(directory)):
                raise RoomError("Private database directory changed")
            try:
                info = os.stat(leaf, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                if read_only:
                    return None
                if not create:
                    raise RoomError("Existing room ledger is missing") from None
                _install_empty_private_db(directory, leaf)
                info = os.stat(leaf, dir_fd=directory, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise RoomError("Database must be private and owned")
            if not os.path.samestat(root, _private_owner(state)) or not os.path.samestat(info, path.lstat()):
                raise RoomError("Private database path changed")
            mode = "ro" if read_only else "rw"
            conn = sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=2)
            if not os.path.samestat(root, _private_owner(state)) or not os.path.samestat(info, path.lstat()):
                raise RoomError("Private database path changed")
            return conn
        finally:
            os.close(directory)
    except (OSError, sqlite3.Error, RoomError) as exc:
        if conn is not None:
            conn.close()
        if isinstance(exc, RoomError):
            raise
        raise RoomError("Private database is unavailable") from exc


class RoomLane:
    def __init__(self, state: Path, lane: str, binding: Binding, driver: RoomDriver, *, provision=False):
        if not ID.fullmatch(lane) or not all(_remote_id(x) for x in (
            binding.provider, binding.account_id, binding.room_id, binding.generation,
        )):
            raise RoomError("Invalid room lane or identity binding")
        self.state = Path(state)
        self.db = self.state / "room-ledger.sqlite3"
        self.lane, self.binding, self.driver = lane, binding, driver
        self.scope = hashlib.sha256(repr(binding).encode()).hexdigest()
        # A registered route has durable no-replay history by contract. Only
        # the initial provisioning transaction may create its history schema.
        # mairon/SOUL.md:161-169 gives no authority to silently reset that route.
        if provision:
            with closing(_private_sqlite(self.state, self.db.name)) as c, c:
                c.execute("""CREATE TABLE IF NOT EXISTS turns (
                    lane TEXT, id TEXT, binding TEXT NOT NULL, text TEXT NOT NULL,
                    mid TEXT, rid TEXT, reply TEXT, PRIMARY KEY (lane,id),
                    UNIQUE (lane,binding,mid), UNIQUE (lane,binding,rid)
                )""")
        self._require_ledger()

    def _connect(self):
        return _private_sqlite(self.state, self.db.name, create=False)

    def _require_ledger(self):
        try:
            with closing(self._connect()) as c:
                c.execute("SELECT lane,id,binding,text,mid,rid,reply FROM turns LIMIT 0")
        except sqlite3.Error as exc:
            raise RoomError("Existing room ledger schema is unavailable") from exc

    def _probe(self):
        try:
            return self.driver.probe(self.binding) == self.binding
        except (OSError, RoomError, TimeoutError):
            return False

    def _response(self, ident, text, state="uncertain", mid=None, rid=None, reply=None):
        return dict(id=ident, lane=self.lane, text=text, state=state,
                    message_id=mid, reply_id=rid, reply=reply)

    def _row(self, c, ident):
        return c.execute("SELECT binding,text,mid,rid,reply FROM turns WHERE lane=? AND id=?", (self.lane, ident)).fetchone()

    def _attested(self, row):
        return bool(row and row[0] == self.scope and _remote_id(row[2]))

    def _status(self, c, ident, row, *, check=True, attested=False):
        if not self._attested(row) or (check and not attested and not self._probe()):
            return self._response(ident, "")
        _, text, mid, rid, reply = row
        if rid is not None:
            return self._response(ident, text, "replied", mid, rid, reply)
        if not check:
            return self._response(ident, text, "pending", mid)
        try:
            replies = self.driver.read_replies(self.binding, mid)
        except (OSError, RoomError, TimeoutError):
            return self._response(ident, "")
        if not replies:
            return self._response(ident, text, "pending", mid)
        # Multiple distinct children, foreign observations, or incomplete evidence
        # cannot settle this message. Exact repeated evidence is safe to dedup.
        # The room runner bounds the full response frame; the prompt cap is not a reply cap.
        if any(not isinstance(r, Incoming) or r.binding != self.binding or
               r.role != "assistant" or r.parent_id != mid or not _remote_id(r.reply_id) or
               r.reply_id == mid or not isinstance(r.text, str) or not r.text.strip()
               for r in replies) or len(set(replies)) != 1:
            return self._response(ident, "")
        r = replies[0]
        try:
            with c:
                c.execute("UPDATE turns SET rid=?,reply=? WHERE lane=? AND id=? AND binding=? AND rid IS NULL",
                          (r.reply_id, r.text, self.lane, ident, self.scope))
            bound = self._row(c, ident)
        except sqlite3.Error:
            return self._response(ident, "")
        if bound is None or bound[3:] != (r.reply_id, r.text):
            return self._response(ident, "")
        return self._response(ident, text, "replied", mid, r.reply_id, r.text)

    def handle(self, request):
        if not isinstance(request, dict) or request.get("lane", self.lane) != self.lane:
            raise RoomError("Wrong lane")
        op = request.get("op")
        if op == "ping":
            try:
                self._require_ledger()
            except RoomError:
                return {"ok": False, "capabilities": {"attachments": False, "threaded_replies": False}}
            return {"ok": self._probe(), "capabilities": {"attachments": False, "threaded_replies": False}}
        ident = request.get("id")
        if op not in ("send", "status") or not isinstance(ident, str) or not ID.fullmatch(ident):
            raise RoomError("Expected ping or send/status with a valid ID")
        with closing(self._connect()) as c:
            if op == "status":
                try:
                    row = self._row(c, ident)
                except sqlite3.Error:
                    return self._response(ident, "")
                return self._status(c, ident, row)
            text = request.get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT or any(
                request.get(key) for key in ("reply_to", "attachments", "attachment", "media")
            ):
                raise RoomError("Only flat, bounded text is supported")
            # Probe before the write transaction. Under the lock, reread the
            # ID and reserve only if absent. The driver rechecks the binding
            # atomically at send time; a successful probe is not a write grant.
            if not self._probe():
                return self._response(ident, "")
            try:
                with c:
                    c.execute("BEGIN IMMEDIATE")
                    row = self._row(c, ident)
                    # Reserve durably before calling the worker; never repost an uncertain ID.
                    if row is None:
                        c.execute("INSERT INTO turns (lane,id,binding,text) VALUES (?,?,?,?)",
                                  (self.lane, ident, self.scope, text))
            except sqlite3.Error as exc:
                raise RoomError("Room ledger could not verify or reserve the work ID") from exc
            if row is not None:
                # Lock acquisition may have waited after the first probe.
                # Recheck outside the transaction before comparing or showing history.
                if not self._attested(row) or not self._probe():
                    return self._response(ident, "")
                if row[1] != text:
                    raise RoomError("Work ID already belongs to another payload")
                return self._status(c, ident, row, attested=True)
            try:
                sent = self.driver.send(self.binding, ident, text)
            except (OSError, RoomError, TimeoutError):
                return self._response(ident, "")
            if not isinstance(sent, Outgoing) or sent.binding != self.binding or sent.work_id != ident or not _remote_id(sent.message_id):
                return self._response(ident, "")
            try:
                with c:
                    c.execute("UPDATE turns SET mid=? WHERE lane=? AND id=? AND binding=? AND mid IS NULL",
                              (sent.message_id, self.lane, ident, self.scope))
                return self._status(c, ident, self._row(c, ident), check=False)
            except sqlite3.Error:
                # The browser action already ran. A storage failure is not
                # evidence of non-delivery; keep the reservation and expose no text.
                return self._response(ident, "")
