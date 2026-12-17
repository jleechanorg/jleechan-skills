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
import json
import os
import re
import secrets
import sqlite3
import stat
import tempfile
import uuid


CONTRACT = "scope-receipts-v1"
MAX_SCOPE_ASSOCIATIONS = 2048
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



@dataclass(frozen=True)
class ProviderSnapshot:
    """Complete authority observations for this scope, not a page or cursor.

    A provider with incomplete/uncertain coverage must return None, never a
    prefix of a snapshot. Ambiguous claims remain in the complete snapshot.
    """

    scope: ProofScope
    associations: tuple[ProviderAssociation, ...]

@dataclass(frozen=True)
class ProviderPlaceholderWithdrawal:
    """An explicit producer observation, never inferred from rows or omission.

    The trusted adapter supplies the authenticated scope and an incarnation it
    had previously issued for this logical placeholder. No request field may
    supply any of these claims on behalf of the provider.
    """

    scope: ProofScope
    logical_id: str
    incarnation: str
    event: str


def placeholder_withdrawals(scope, observed):
    """Validate an explicit, bounded set of same-scope withdrawal receipts.

    `scope` must be derived from a server-authenticated device/account/chat
    binding by the caller. Stock imsg does not supply that binding or events.
    A missing source, an empty snapshot or malformed evidence never prunes.
    Projection only: does not reclassify a send or delete any ledger row.
    """
    if (type(scope) is not ProofScope or not isinstance(scope.binding, str)
            or not _HEX.fullmatch(scope.binding) or not isinstance(scope.epoch, str)
            or not _OPAQUE.fullmatch(scope.epoch) or type(observed) is not tuple
            or len(observed) > MAX_SCOPE_ASSOCIATIONS):
        return ()

    def canonical_uuid(value):
        try:
            return isinstance(value, str) and str(uuid.UUID(value)) == value
        except (ValueError, TypeError, AttributeError):
            return False

    by_target, by_event = {}, {}
    for claim in observed:
        if (type(claim) is not ProviderPlaceholderWithdrawal or claim.scope != scope
                or not canonical_uuid(claim.logical_id) or not canonical_uuid(claim.incarnation)
                or not isinstance(claim.event, str) or not _OPAQUE.fullmatch(claim.event)):
            return ()
        target = (claim.logical_id, claim.incarnation)
        if (target in by_target and by_target[target] != claim
                or claim.event in by_event and by_event[claim.event] != target):
            return ()
        by_target[target], by_event[claim.event] = claim, target
    return tuple(by_target[t] for t in sorted(by_target))


def ledger_digest(turn):
    """Bind an outgoing overlay to its exact persisted text and upload intent."""
    text = turn.get("text")
    if not isinstance(text, str):
        return None
    upload = turn.get("upload")
    return hashlib.sha256(_encode([text, upload])).hexdigest()


def _valid_claim(association, scope):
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
    return True


class TranscriptProof:
    contract = CONTRACT

    def __init__(self, state, pairing, source):
        self.path = state / "thread-associations.sqlite3"
        self.key_path = state / "thread-proof-integrity.key"
        self.pairing, self.source = pairing, source

    def _key(self):
        """A private, purpose-specific server key, never the pairing bearer."""
        self.key_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not self.key_path.exists():
            fd, temporary = tempfile.mkstemp(prefix=".thread-proof-key-", dir=self.key_path.parent)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(secrets.token_bytes(32))
                    stream.flush()
                    os.fsync(stream.fileno())
                try:
                    os.link(temporary, self.key_path)
                except FileExistsError:
                    pass  # Another relay writer atomically installed the key.
            finally:
                os.unlink(temporary)
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(self.key_path, flags), "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o077 or info.st_size != 32):
                raise PermissionError("thread proof key is not private or valid")
            return stream.read(32)

    def scope(self, key, peer, epoch):
        account = self.source.verified_account
        if not isinstance(account, str) or not _OPAQUE.fullmatch(account):
            return None
        seal = hmac.digest(key, _encode(["scope", CONTRACT, self.pairing, account, "instinct", peer]), "sha256").hex()
        return ProofScope(seal, epoch)

    @staticmethod
    def _seal(key, scope, values):
        return hmac.digest(key, _encode(["receipt", CONTRACT, scope.binding, scope.epoch, *values]), "sha256").hex()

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

    def _bind(self, key, scope, accepted, rows, selected):
        # Do not pick a winner among competing new observations. Already
        # recorded, sealed mappings survive ambiguous later observations.
        logical = {}
        canonical = {}
        for a in accepted:
            logical[a.direction, a.logical_id] = 1 + logical.get((a.direction, a.logical_id), 0)
            canonical[a.guid] = 1 + canonical.get(a.guid, 0)
        with closing(self._connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS associations (
                binding TEXT, epoch TEXT, direction TEXT, logical_id TEXT, guid TEXT,
                event TEXT, ledger_hash TEXT, seal TEXT,
                PRIMARY KEY (binding, epoch, direction, logical_id),
                UNIQUE (binding, epoch, guid)
            )""")
            for a in accepted:
                row = rows.get(a.guid)
                if (logical[a.direction, a.logical_id] != 1 or canonical[a.guid] != 1
                        or row is None or (a.direction == "out") != row):
                    continue
                values = (a.direction, a.logical_id, a.guid, a.event, a.ledger_digest)
                db.execute("INSERT INTO associations VALUES (?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                           (scope.binding, scope.epoch, *values, self._seal(key, scope, values)))
            guids = list(selected)
            recorded = []
            for offset in range(0, len(guids), 300):
                chunk = guids[offset:offset + 300]
                recorded.extend(db.execute(
                    "SELECT direction,logical_id,guid,event,ledger_hash,seal FROM associations "
                    "WHERE binding=? AND epoch=? AND guid IN (" + ",".join("?" for _ in chunk) + ")",
                    (scope.binding, scope.epoch, *chunk),
                ))
        return [a for a in recorded if isinstance(a[-1], str) and hmac.compare_digest(a[-1], self._seal(key, scope, a[:-1]))
                and (a[0] == "out") == selected[a[2]]["from_me"]]

    def render(self, peer, epoch, native_rows, ledger, lookup):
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
            if not self.source.verified_account:
                return None
            key = self._key()
            scope = self.scope(key, peer, epoch)
            if scope is None:
                return None
            snapshot = self.source.snapshot(scope)
            if (type(snapshot) is not ProviderSnapshot or snapshot.scope != scope
                    or len(snapshot.associations) > MAX_SCOPE_ASSOCIATIONS
                    or self.scope(key, peer, epoch) != scope):
                return None
            claims = {a for a in snapshot.associations if _valid_claim(a, scope)}
            # All same-scope claims participate in ambiguity checks, even if a
            # row is outside the requested window or native ingestion is late.
            verified_rows = lookup({a.guid for a in claims})
            found = self._bind(key, scope, claims, verified_rows, rows)
            if self.scope(key, peer, epoch) != scope:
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
