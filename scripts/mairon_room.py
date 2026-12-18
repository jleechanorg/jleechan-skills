"""Mairon text-only room adapter. The caller supplies a trusted room driver.

Mount handle() behind the existing authenticated /v1/chat HTTPS boundary.
This module does not create browser sessions, inspect cookies, or choose rooms.
"""
from dataclasses import dataclass
import hashlib
from contextlib import closing
from pathlib import Path
import re
import sqlite3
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


def binding_scope(binding: Binding, incarnation: str | None = None) -> str:
    material = repr(binding) if incarnation is None else repr(binding) + "\0" + incarnation
    return hashlib.sha256(material.encode()).hexdigest()


class RoomLane:
    def __init__(self, state: Path, lane: str, binding: Binding, driver: RoomDriver, *, incarnation: str | None = None):
        if not ID.fullmatch(lane) or not all(_remote_id(x) for x in (
            binding.provider, binding.account_id, binding.room_id, binding.generation,
        )):
            raise RoomError("Invalid room lane or identity binding")
        if not state.is_dir() or state.is_symlink() or state.stat().st_mode & 0o077:
            raise RoomError("Room ledger needs a private state directory")
        self.db = state / "room-ledger.sqlite3"
        self.lane, self.binding, self.driver = lane, binding, driver
        self.scope = binding_scope(binding, incarnation)
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("""CREATE TABLE IF NOT EXISTS turns (
                lane TEXT, id TEXT, binding TEXT NOT NULL, text TEXT NOT NULL,
                mid TEXT, rid TEXT, reply TEXT, PRIMARY KEY (lane,id),
                UNIQUE (lane,binding,mid), UNIQUE (lane,binding,rid)
            )""")
            if incarnation is not None:
                c.execute("""CREATE TABLE IF NOT EXISTS verified_registration_scopes (
                    lane TEXT NOT NULL, binding TEXT NOT NULL, PRIMARY KEY (lane,binding)
                )""")
                c.execute("INSERT OR IGNORE INTO verified_registration_scopes VALUES (?,?)", (lane, self.scope))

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

    def _status(self, c, ident, row, *, check=True):
        if row is None or row[0] != self.scope:
            return self._response(ident, "")
        _, text, mid, rid, reply = row
        if not mid or (check and not self._probe()):
            return self._response(ident, text)
        if rid is not None:
            return self._response(ident, text, "replied", mid, rid, reply)
        if not check:
            return self._response(ident, text, "pending", mid)
        try:
            replies = self.driver.read_replies(self.binding, mid)
        except (OSError, RoomError, TimeoutError):
            return self._response(ident, text)
        if not replies:
            return self._response(ident, text, "pending", mid)
        # Multiple distinct children, foreign observations, or incomplete evidence
        # cannot settle this message. Exact repeated evidence is safe to dedup.
        if any(not isinstance(r, Incoming) or r.binding != self.binding or
               r.role != "assistant" or r.parent_id != mid or not _remote_id(r.reply_id) or
               r.reply_id == mid or not isinstance(r.text, str) or not r.text.strip() or
               len(r.text) > MAX_TEXT for r in replies) or len(set(replies)) != 1:
            return self._response(ident, text)
        r = replies[0]
        try:
            with c:
                c.execute("UPDATE turns SET rid=?,reply=? WHERE lane=? AND id=? AND binding=? AND rid IS NULL",
                          (r.reply_id, r.text, self.lane, ident, self.scope))
        except sqlite3.IntegrityError:
            return self._response(ident, text)
        bound = self._row(c, ident)
        if bound is None or bound[3:] != (r.reply_id, r.text):
            return self._response(ident, text)
        return self._response(ident, text, "replied", mid, r.reply_id, r.text)

    def handle(self, request):
        if not isinstance(request, dict) or request.get("lane", self.lane) != self.lane:
            raise RoomError("Wrong lane")
        op = request.get("op")
        if op == "ping":
            return {"ok": self._probe(), "capabilities": {"attachments": False, "threaded_replies": False}}
        ident = request.get("id")
        if op not in ("send", "status") or not isinstance(ident, str) or not ID.fullmatch(ident):
            raise RoomError("Expected ping or send/status with a valid ID")
        with closing(sqlite3.connect(self.db)) as c:
            if op == "status":
                return self._status(c, ident, self._row(c, ident))
            text = request.get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT or any(
                request.get(key) for key in ("reply_to", "attachments", "attachment", "media")
            ):
                raise RoomError("Only flat, bounded text is supported")
            c.execute("BEGIN IMMEDIATE")
            row = self._row(c, ident)
            if row is not None:
                c.commit()
                if row[1] != text:
                    raise RoomError("Work ID already belongs to another payload")
                return self._status(c, ident, row)
            if not self._probe():
                c.rollback()
                return self._response(ident, text)
            # The durable reservation comes before the browser action. An action
            # with an unknown outcome never gets sent again under the same ID.
            c.execute("INSERT INTO turns (lane,id,binding,text) VALUES (?,?,?,?)", (self.lane, ident, self.scope, text))
            c.commit()
            try:
                sent = self.driver.send(self.binding, ident, text)
            except (OSError, RoomError, TimeoutError):
                return self._response(ident, text)
            if not isinstance(sent, Outgoing) or sent.binding != self.binding or sent.work_id != ident or not _remote_id(sent.message_id):
                return self._response(ident, text)
            try:
                with c:
                    c.execute("UPDATE turns SET mid=? WHERE lane=? AND id=? AND binding=? AND mid IS NULL",
                              (sent.message_id, self.lane, ident, self.scope))
            except sqlite3.IntegrityError:
                return self._response(ident, text)
            return self._status(c, ident, self._row(c, ident), check=False)
