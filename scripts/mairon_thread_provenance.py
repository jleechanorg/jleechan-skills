"""Opt-in transcript proof for a relay with independent provider receipts.

A page or a legacy ledger field is not an association. The constructor's
receipt source is a trusted, local adapter, not an HTTP request field. This
slice is exercised by a synthetic adapter; the installed imsg transport does
not supply it. Without an adapter the existing transcript remains unchanged.
"""

from contextlib import closing
from dataclasses import dataclass
import hashlib
import hmac
from itertools import islice
import json
import os
import re
import sqlite3
import uuid


CONTRACT = "scope-receipts-v1"
_HEX = re.compile(r"[0-9a-f]{64}\Z")
_OPAQUE = re.compile(r"[A-Za-z0-9][A-Za-z0-9:._-]{0,255}\Z")


def _encode(parts):
    return json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()


@dataclass(frozen=True)
class ProofScope:
    binding: str
    epoch: str


@dataclass(frozen=True)
class ProviderAssociation:
    """A local provider's immutable acknowledgment, not a canonical guess.

    event identifies its own authoritative observation. ledger_digest is
    optional and must come from that same observation's exact dispatch data;
    absence proves an association, not permission to mix ledger content.
    """

    scope: ProofScope
    direction: str
    logical_id: str
    guid: str
    event: str
    ledger_digest: str | None = None


def ledger_digest(turn):
    """Bind an outgoing overlay to its exact persisted text and upload intent."""
    text = turn.get("text")
    if not isinstance(text, str):
        return None
    upload = turn.get("upload")
    return hashlib.sha256(_encode([text, upload])).hexdigest()


def _valid(association, scope, rows):
    if type(association) is not ProviderAssociation or association.scope != scope:
        return False
    try:
        canonical = str(uuid.UUID(association.logical_id)) == association.logical_id
    except (ValueError, TypeError, AttributeError):
        return False
    fields = (association.guid, association.event)
    if not canonical or not all(isinstance(x, str) and _OPAQUE.fullmatch(x) for x in fields):
        return False
    if association.guid.startswith("turn:") or association.direction not in ("out", "in"):
        return False
    if association.ledger_digest is not None and (
        association.direction != "out" or not isinstance(association.ledger_digest, str)
        or not _HEX.fullmatch(association.ledger_digest)
    ):
        return False
    row = rows.get(association.guid)
    return row is not None and (association.direction == "out") == row["from_me"]


class TranscriptProof:
    contract = CONTRACT

    def __init__(self, state, secret, source):
        self.path = state / "thread-associations.sqlite3"
        self.secret, self.source = secret, source

    def scope(self, peer, epoch):
        # The source's verified provider account changes the scope even when
        # a local database has retained the same chat GUID across an account swap.
        account = self.source.verified_account
        if not isinstance(account, str) or not _OPAQUE.fullmatch(account):
            return None
        seal = hmac.digest(self.secret, _encode([CONTRACT, account, "instinct", peer]), "sha256").hex()
        return ProofScope(seal, epoch)

    def _seal(self, scope, values):
        return hmac.digest(self.secret, _encode([CONTRACT, scope.binding, scope.epoch, *values]), "sha256").hex()

    def _connect(self):
        # Do not follow any other file or make the database accessible under a
        # permissive caller umask. The existing relay state directory is private.
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
        try:
            if os.fstat(fd).st_mode & 0o077:
                raise PermissionError("thread proof state is not private")
        finally:
            os.close(fd)
        return sqlite3.connect(self.path, timeout=1)

    def _bind(self, scope, candidates, rows):
        accepted = {a for a in candidates if _valid(a, scope, rows)}
        # Do not pick a winner among competing new observations. Already
        # recorded, sealed mappings survive ambiguous later observations.
        logical = {}
        canonical = {}
        for a in accepted:
            logical[a.direction, a.logical_id] = 1 + logical.get((a.direction, a.logical_id), 0)
            canonical[a.direction, a.guid] = 1 + canonical.get((a.direction, a.guid), 0)
        with closing(self._connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS associations (
                binding TEXT, epoch TEXT, direction TEXT, logical_id TEXT, guid TEXT,
                event TEXT, ledger_hash TEXT, seal TEXT,
                PRIMARY KEY (binding, epoch, direction, logical_id),
                UNIQUE (binding, epoch, direction, guid)
            )""")
            for a in accepted:
                if logical[a.direction, a.logical_id] != 1 or canonical[a.direction, a.guid] != 1:
                    continue
                values = (a.direction, a.logical_id, a.guid, a.event, a.ledger_digest)
                db.execute("INSERT INTO associations VALUES (?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                           (scope.binding, scope.epoch, *values, self._seal(scope, values)))
            guids = list(rows)
            recorded = []
            for offset in range(0, len(guids), 300):
                chunk = guids[offset:offset + 300]
                recorded.extend(db.execute(
                    "SELECT direction,logical_id,guid,event,ledger_hash,seal FROM associations "
                    "WHERE binding=? AND epoch=? AND guid IN (" + ",".join("?" for _ in chunk) + ")",
                    (scope.binding, scope.epoch, *chunk),
                ))
        return [a for a in recorded if isinstance(a[-1], str) and hmac.compare_digest(a[-1], self._seal(scope, a[:-1]))
                and (a[0] == "out") == rows[a[2]]["from_me"]]

    def render(self, peer, epoch, native_rows, ledger):
        """Return None on unavailable proof; the original page remains intact."""
        rows = {}
        for row in native_rows:
            guid = row["guid"]
            if not isinstance(guid, str) or not _OPAQUE.fullmatch(guid) or guid.startswith("turn:"):
                continue
            if not (row["from_me"] or row["peer"]):
                continue
            if guid in rows:
                # A duplicate GUID is ambiguous in this snapshot.
                return None
            rows[guid] = row
        try:
            scope = self.scope(peer, epoch)
            if scope is None:
                return None
            # The adapter reads local, independently obtained provider events.
            # It receives no request-body hints, ledger, rendered text or aliases.
            events = self.source.associations(scope, tuple(rows))
            if events is None:
                return None
            budget = 4 * max(1, len(rows))
            picked = tuple(islice(events, budget + 1))
            if len(picked) > budget or self.scope(peer, epoch) != scope:
                return None
            found = self._bind(scope, picked, rows)
            if self.scope(peer, epoch) != scope:
                return None
        except (AttributeError, OSError, sqlite3.Error, TypeError, ValueError):
            return None
        native = []
        links = []
        overlays = []
        for guid, row in rows.items():
            retracted = row["retracted"]
            native.append({
                "guid": guid, "position_ms": row["ts"], "direction": "out" if row["from_me"] else "in",
                "native_text": None if retracted else row["text"],
                "native_attachments": [] if retracted else row["attachments"],
                "native_reply_guid": row["orig"] if (row["orig"] in rows and not retracted
                                                     and not rows[row["orig"]]["retracted"]) else None,
                "reactions": [] if retracted else row["reactions"], "edited": row["edited"],
                "truncated": row["truncated"], "retracted": retracted,
            })
        for direction, logical, guid, _, expected, seal in found:
            links.append({"direction": direction, "logical_id": logical, "canonical_guid": guid, "receipt": seal})
            row = rows[guid]
            turn = ledger.get("instinct:" + logical)
            if (direction == "out" and not row["retracted"] and expected and isinstance(turn, dict)
                    and turn.get("id") == logical and turn.get("lane") == "instinct"
                    and turn.get("state") not in ("removed", "not_sent") and ledger_digest(turn) == expected):
                overlays.append({"logical_id": logical, "canonical_guid": guid, "body": turn["text"], "receipt": seal})
        native.sort(key=lambda row: (row["position_ms"], row["guid"]))
        links.sort(key=lambda link: (link["direction"], link["logical_id"]))
        overlays.sort(key=lambda overlay: overlay["logical_id"])
        return {"contract": CONTRACT, "scope": {"binding": scope.binding, "destination": "instinct", "epoch": scope.epoch},
                "native_rows": native, "ledger_overlays": overlays, "same_row_receipts": links,
                # No provider membership for synthetic placeholders in this slice.
                "placeholders": []}
