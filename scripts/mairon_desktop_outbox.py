"""Durable desktop Instinct outbox, independent of WebKit lifetime.

This store deliberately cannot retry a claimed turn after a crash. The worker
holds one local lock; the injected transport is used only in the active claim.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Callable

try:
    from .mairon_send_trace import check_private_dir, is_turn_id, private_fd, secure_dir
except ImportError:
    from mairon_send_trace import check_private_dir, is_turn_id, private_fd, secure_dir

_REV = re.compile(r'[0-9a-f]{64}')


class OutboxConflict(ValueError):
    """An ID cannot be reused for different bytes or a different destination."""


@dataclass(frozen=True)
class Turn:
    id: str
    revision: str
    text: str


def valid_key(identifier, revision):
    return is_turn_id(identifier) and isinstance(revision, str) and _REV.fullmatch(revision) is not None


def request_key(body, *, enqueue):
    """Validate the closed plain-text protocol before opening a store."""
    fields = {"op", "lane", "id", "revision"} | ({"text"} if enqueue else set())
    if set(body) != fields or body["lane"] != "instinct":
        raise ValueError("Invalid desktop outbox request")
    identifier, revision = body["id"], body["revision"]
    if not valid_key(identifier, revision):
        raise ValueError("Invalid desktop outbox key")
    if enqueue:
        validate_text(body["text"])
    return identifier, revision


def read_receipt(root, identifier, revision):
    """Status never creates a queue or touches the legacy ledger."""
    if not valid_key(identifier, revision):
        raise ValueError("Invalid desktop outbox key")
    path = root / "outbox.sqlite3"
    try:
        check_private_dir(root)
        os.close(private_fd(path, os.O_RDONLY))
    except FileNotFoundError:
        return None
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=0.25)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM turn WHERE id=? AND revision=?", (identifier, revision)).fetchone()
        return DesktopOutbox._public(row) if row else None


def validate_text(text):
    if not isinstance(text, str) or not text.strip() or len(text) > 12_000:
        raise ValueError("Invalid desktop text turn")
    return text.encode("utf-8")


class DesktopOutbox:
    def __init__(self, root: Path, *, trace_offer=None):
        self.root = root
        self.trace_offer = trace_offer
        self.path = root / 'outbox.sqlite3'
        secure_dir(root)
        os.close(private_fd(self.path, os.O_CREAT | os.O_RDWR))
        with closing(self.connect()) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS turn (
                ordinal INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
                revision TEXT NOT NULL, digest TEXT NOT NULL, text TEXT,
                state TEXT NOT NULL CHECK (state IN ('queued','dispatching','accepted','replied','needs_attention')),
                queued_ns INTEGER NOT NULL, reason TEXT)''')

    def trace(self, phase, identifier):
        if self.trace_offer is not None:
            try:
                self.trace_offer(phase, identifier)
            except Exception:
                pass

    def connect(self):
        db = sqlite3.connect(self.path, timeout=2)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA synchronous=FULL')
        return db

    @staticmethod
    def _public(row):
        return {k: row[k] for k in ('id', 'revision', 'state', 'queued_ns', 'reason')}

    def status(self, identifier: str, revision: str):
        if not valid_key(identifier, revision):
            raise ValueError('Invalid turn key')
        with closing(self.connect()) as db:
            row = db.execute('SELECT * FROM turn WHERE id=? AND revision=?', (identifier, revision)).fetchone()
            return self._public(row) if row else None

    def has_id(self, identifier):
        with closing(self.connect()) as db:
            return db.execute('SELECT 1 FROM turn WHERE id=?', (identifier,)).fetchone() is not None

    def enqueue(self, turn: Turn):
        if not valid_key(turn.id, turn.revision):
            raise ValueError('Invalid desktop turn key')
        data = validate_text(turn.text)
        digest = hashlib.sha256(data).hexdigest()
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM turn WHERE id=?', (turn.id,)).fetchone()
            inserted = row is None
            if row:
                if row['revision'] != turn.revision or row['digest'] != digest:
                    raise OutboxConflict('Turn ID already belongs to a different request')
            else:
                db.execute('INSERT INTO turn (id,revision,digest,text,state,queued_ns) VALUES (?,?,?,?,?,?)',
                           (turn.id, turn.revision, digest, turn.text, 'queued', time.time_ns()))
                row = db.execute('SELECT * FROM turn WHERE id=?', (turn.id,)).fetchone()
        if inserted:
            self.trace('outbox_durable', turn.id)
        return self._public(row)

    @contextmanager
    def worker(self):
        """Only this process can recover abandoned attempts or claim queued turns."""
        lock = private_fd(self.root / '.worker.lock', os.O_CREAT | os.O_WRONLY)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with closing(self.connect()) as db, db:
                db.execute("UPDATE turn SET state='needs_attention',reason='interrupted' WHERE state='dispatching'")
            guard = _Worker(self)
            try:
                yield guard
            finally:
                guard.active = False
        finally:
            os.close(lock)

    def verified_reply(self, identifier: str, revision: str) -> bool:
        """Caller must already have proved same turn, destination and peer."""
        if not valid_key(identifier, revision):
            return False
        with closing(self.connect()) as db, db:
            changed = db.execute("UPDATE turn SET state='replied',text=NULL,reason=NULL "
                                 "WHERE id=? AND revision=? AND (state='accepted' OR "
                                 "(state='needs_attention' AND reason IN ('interrupted','handoff_unconfirmed')))",
                                 (identifier, revision)).rowcount
        if changed:
            self.trace('reply_received', identifier)
        return changed == 1


class _Worker:
    def __init__(self, outbox: DesktopOutbox):
        self.outbox = outbox
        self.active = True
        self.owner = (os.getpid(), threading.get_ident())
        self.running = False

    def drain_one(self, current_revision: str, transport: Callable[[Turn], bool]):
        """Reserve, commit, then make at most one injected transport attempt."""
        if not self.active or self.owner != (os.getpid(), threading.get_ident()):
            raise RuntimeError("Worker lock is not held by this caller")
        if self.running:
            raise RuntimeError("The sender is already processing a turn")
        if not isinstance(current_revision, str) or _REV.fullmatch(current_revision) is None:
            raise ValueError("Invalid current destination revision")
        self.running = True
        try:
            return self._drain_one(current_revision, transport)
        finally:
            self.running = False

    def _drain_one(self, current_revision, transport):
        ob = self.outbox
        with closing(ob.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute("SELECT * FROM turn WHERE state='queued' ORDER BY ordinal LIMIT 1").fetchone()
            if row is None:
                return None
            identifier = row['id']
            if row['revision'] != current_revision:
                db.execute("UPDATE turn SET state='needs_attention',reason='destination_changed' WHERE id=?", (identifier,))
                return identifier
            db.execute("UPDATE turn SET state='dispatching',reason=NULL WHERE id=?", (identifier,))
        ob.trace('messages_dispatch', identifier)
        try:
            accepted = transport(Turn(identifier, row['revision'], row['text'])) is True
        except Exception:
            # No exception text. Even a failed call might have reached Messages.
            accepted = False
        with closing(ob.connect()) as db, db:
            if accepted:
                db.execute("UPDATE turn SET state='accepted',text=NULL WHERE id=? AND state='dispatching'", (identifier,))
            else:
                db.execute("UPDATE turn SET state='needs_attention',reason='handoff_unconfirmed' "
                           "WHERE id=? AND state='dispatching'", (identifier,))
        if accepted:
            ob.trace('messages_accepted', identifier)
        return identifier
