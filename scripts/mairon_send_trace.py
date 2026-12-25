"""Bounded, local Mairon send milestones. Never record message content."""
from __future__ import annotations

from datetime import datetime, timezone
import fcntl
import json
import os
from queue import Empty, Full, Queue
from pathlib import Path
import re
import stat
from threading import Event, Thread
import time

VISIBLE_PHASES = frozenset({
    'app_enqueue', 'proxy_forward', 'relay_entry', 'outbox_durable',
    'messages_dispatch', 'messages_accepted', 'reply_received',
})
_UUID = re.compile(r'^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$')
MAX_BYTES = 512 * 1024


def is_turn_id(value: object) -> bool:
    return isinstance(value, str) and _UUID.fullmatch(value) is not None


def secure_dir(path: Path) -> None:
    """Check the leaf itself, not a followed symlink."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    check_private_dir(path)


def check_private_dir(path: Path) -> None:
    check = path.lstat()
    if (not stat.S_ISDIR(check.st_mode) or check.st_uid != os.getuid()
            or check.st_mode & 0o077):
        raise PermissionError('Send diagnostics need an owned private directory')


def private_fd(path: Path, flags: int) -> int:
    fd = os.open(path, flags | os.O_NOFOLLOW, 0o600)
    check = os.fstat(fd)
    if (not stat.S_ISREG(check.st_mode) or check.st_uid != os.getuid()
            or check.st_mode & 0o077 or check.st_nlink != 1):
        os.close(fd)
        raise PermissionError('Send diagnostics need an owned private file')
    return fd


def record(root: Path, phase: str, turn_id: str, *, ts_ns: int | None = None) -> bool:
    """Only a fixed phase and canonical turn ID cross the logging boundary.

    Fail open for delivery and fail closed for disclosure: broken telemetry must
    never hold up a send, and should never print the exception or input.
    """
    if not isinstance(phase, str) or phase not in VISIBLE_PHASES or not is_turn_id(turn_id):
        return False
    now = time.time_ns()
    observed = now if ts_ns is None else ts_ns
    if type(observed) is not int or not 1_000_000_000 <= observed <= now + 1_000_000_000:
        return False
    try:
        secure_dir(root)
        utc = datetime.fromtimestamp(observed // 1_000_000_000, timezone.utc)
        when = utc.isoformat(timespec='seconds').replace('+00:00', '')
        row = (json.dumps({'at': f'{when}.{observed % 1_000_000_000:09}Z',
                           'turn_id': turn_id, 'phase': phase},
                          separators=(',', ':')) + '\n').encode('ascii')
        with os.fdopen(private_fd(root / '.writer.lock', os.O_CREAT | os.O_WRONLY), 'wb') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            p = root / 'send-trace.jsonl'
            with os.fdopen(private_fd(p, os.O_CREAT | os.O_WRONLY | os.O_APPEND), 'ab') as dst:
                rotate = os.fstat(dst.fileno()).st_size + len(row) > MAX_BYTES
                if not rotate:
                    dst.write(row)
            if rotate:
                p.replace(root / 'send-trace.previous.jsonl')
                with os.fdopen(private_fd(p, os.O_CREAT | os.O_WRONLY | os.O_APPEND), 'ab') as dst:
                    dst.write(row)
        return True
    except (OSError, OverflowError, ValueError):
        return False

class TraceMailbox:
    """Bounded best-effort diagnostics. The caller never waits for the sink."""

    def __init__(self, sink, *, capacity=32):
        if not isinstance(capacity, int) or isinstance(capacity, bool) or capacity < 1:
            raise ValueError("trace capacity must be positive")
        self._items = Queue(maxsize=capacity)
        self._closed = Event()
        self._sink = sink
        self._worker = Thread(target=self._run, name="mairon-outbox-trace", daemon=True)
        self._worker.start()

    def offer(self, phase, identifier):
        if (self._closed.is_set() or not isinstance(phase, str)
                or phase not in VISIBLE_PHASES or not is_turn_id(identifier)):
            return False
        try:
            self._items.put_nowait((phase, identifier))
        except Full:
            return False
        return True

    def _run(self):
        while not self._closed.is_set() or not self._items.empty():
            try:
                phase, identifier = self._items.get(timeout=0.05)
            except Empty:
                continue
            try:
                self._sink(phase, identifier)
            except Exception:
                # Never leak data or alter delivery on diagnostic failure.
                pass

    def close(self):
        self._closed.set()

    def wait_closed(self, timeout):
        """Bounded wait for offline tests; never called on a request path."""
        self._worker.join(timeout)
        return not self._worker.is_alive()
