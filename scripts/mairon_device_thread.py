"""Draft read-only projection. No default listener, enrollment, or stock imsg source.

The caller of make_handler supplies a private server-side registry and an
independent local provider journal. Request data is not an identity or event.
"""
from dataclasses import dataclass
import base64
import hmac
from hashlib import sha256
from http.server import BaseHTTPRequestHandler
import json
import re
import ssl
import uuid

try:
    from .mairon_thread_provenance import (
        MAX_SCOPE_ASSOCIATIONS, ProofScope, placeholder_withdrawals,
    )
except ImportError:
    from mairon_thread_provenance import (
        MAX_SCOPE_ASSOCIATIONS, ProofScope, placeholder_withdrawals,
    )

CONTRACT = "device-placeholder-withdrawal-v1"
PATH = "/v1/device-thread"
MAX_CURSOR_BYTES = 768
MAX_PAGE_BYTES = 4 * 1024 * 1024
_CURSOR = re.compile(r"[A-Za-z0-9_-]{1,2048}\Z")
_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:@-]{0,255}\Z")


@dataclass(frozen=True)
class Seat:
    # Server-owned enrollment and provider identifiers, not names from a request.
    device: str
    account: str
    conversation: str
    epoch: str

    def scope(self, fingerprint):
        values = (self.device, self.account, self.conversation, self.epoch)
        if not all(isinstance(value, str) and _ID.fullmatch(value) for value in values):
            raise ValueError("invalid enrollment")
        serialized = json.dumps([CONTRACT, fingerprint, *values], separators=(",", ":")).encode()
        return ProofScope(sha256(serialized).hexdigest(), self.epoch)


@dataclass(frozen=True)
class IssuedIncarnation:
    logical_id: str
    incarnation: str
    # Recorded before publication by the trusted provider, not by a client.
    # Retired means the provider still has the original issuance association;
    # a separate explicit withdrawal event is required for a proof.
    state: str


@dataclass(frozen=True)
class Snapshot:
    scope: ProofScope
    issued: tuple[IssuedIncarnation, ...]
    withdrawals: tuple


def _uuid(value):
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value
    except ValueError:
        return False


def project(scope, snapshot):
    """Return None on incomplete/inconsistent evidence. Never changes the journal."""
    if (type(snapshot) is not Snapshot or snapshot.scope != scope or type(snapshot.issued) is not tuple
            or len(snapshot.issued) > MAX_SCOPE_ASSOCIATIONS):
        return None
    states, active = {}, {}
    for issued in snapshot.issued:
        if (type(issued) is not IssuedIncarnation or issued.state not in ("pending", "retired")
                or not _uuid(issued.logical_id) or not _uuid(issued.incarnation)):
            return None
        target = (issued.logical_id, issued.incarnation)
        if target in states:
            return None
        states[target] = issued.state
        if issued.state == "pending":
            if issued.logical_id in active:
                return None
            active[issued.logical_id] = issued.incarnation
    claims = placeholder_withdrawals(scope, snapshot.withdrawals)
    if type(snapshot.withdrawals) is not tuple or (snapshot.withdrawals and not claims):
        return None
    if any(states.get((claim.logical_id, claim.incarnation)) != "retired" for claim in claims):
        return None
    return {
        "contract": CONTRACT,
        "scope": scope.binding,
        "issued": [{"guid": "turn:" + turn, "incarnation": incarnation}
                   for turn, incarnation in sorted(active.items())],
        "withdrawn": [{"guid": "turn:" + claim.logical_id, "incarnation": claim.incarnation}
                      for claim in claims],
    }


@dataclass(frozen=True)
class PageRequest:
    after: str | None
    before: str | None
    limit: int


@dataclass(frozen=True)
class PageSnapshot:
    # Supplied in one provider transaction. Never merge rows and receipts from
    # different queries, epochs or origins.
    scope: ProofScope
    request: PageRequest
    items: tuple[dict, ...]
    next_after: str | None = None
    prev_before: str | None = None
    has_earlier: bool = False
    has_more: bool = False
    stale: bool = False
    reset: bool = False
    provenance: Snapshot | None = None
    # Captured with the exact displayed row, never inferred by matching UUIDs.
    row_incarnations: tuple[tuple[str, str], ...] = ()


class CursorCodec:
    def __init__(self, key):
        if type(key) is not bytes or len(key) != 32:
            raise ValueError("a dedicated 32-byte cursor key is required")
        self.key = key

    def encode(self, scope, direction, value):
        if value is None:
            return None
        if type(value) is not str or not 1 <= len(value.encode()) <= MAX_CURSOR_BYTES:
            raise ValueError("invalid provider cursor")
        payload = json.dumps([value], separators=(",", ":"), ensure_ascii=False).encode()
        mac = self._mac(scope, direction, payload)
        return base64.urlsafe_b64encode(payload + mac).decode().rstrip("=")

    def _mac(self, scope, direction, payload):
        binding = json.dumps([CONTRACT, scope.binding, scope.epoch, direction], separators=(",", ":")).encode()
        return hmac.digest(self.key, binding + b"\0" + payload, "sha256")

    def decode(self, scope, direction, token):
        if token is None:
            return None
        if type(token) is not str or not _CURSOR.fullmatch(token):
            raise ValueError("invalid cursor")
        raw = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
        payload, mac = raw[:-32], raw[-32:]
        if not hmac.compare_digest(self._mac(scope, direction, payload), mac):
            raise ValueError("invalid cursor scope")
        (value,) = json.loads(payload)
        if self.encode(scope, direction, value) != token:
            raise ValueError("invalid cursor encoding")
        return value


def _pending_row(row):
    guid = row.get("guid")
    turn = row.get("turn")
    if (type(turn) is not dict or row.get("from_me") is not True or row.get("origin") != "mairon"
            or row.get("retracted", False) is not False or turn.get("answers") is not None
            or turn.get("state") != "pending"
            or not _uuid(turn.get("id")) or guid != "turn:" + turn["id"]):
        return None
    return guid


def _page(scope, request, snapshot, cursors):
    if (type(snapshot) is not PageSnapshot or snapshot.scope != scope or snapshot.request != request
            or type(snapshot.items) is not tuple or len(snapshot.items) > request.limit):
        raise ValueError("provider returned a different or invalid page")
    if any(type(getattr(snapshot, k)) is not bool for k in ("has_earlier", "has_more", "stale", "reset")):
        raise ValueError("invalid provider page flags")
    ids = set()
    for row in snapshot.items:
        if (type(row) is not dict or type(row.get("guid")) is not str or not 1 <= len(row["guid"]) <= 128
                or type(row.get("ts")) is not int or row["guid"] in ids):
            raise ValueError("invalid or duplicate page row")
        ids.add(row["guid"])
    page = {
        "items": snapshot.items,
        "epoch": scope.epoch,
        "next_after": cursors.encode(scope, "after", snapshot.next_after),
        "prev_before": cursors.encode(scope, "before", snapshot.prev_before),
        "has_earlier": snapshot.has_earlier,
        "has_more": snapshot.has_more,
        "stale": snapshot.stale,
        "reset": snapshot.reset,
    }
    # Never graft proof onto an old, reset, or earlier page. Issuance must
    # accompany a pending row in this exact page; withdrawals may name an old
    # pending row that the client saw in a prior authenticated page.
    if request.before is None and not snapshot.stale and not snapshot.reset:
        proof = project(scope, snapshot.provenance)
        if proof is not None and type(snapshot.row_incarnations) is tuple:
            pending = {_pending_row(row) for row in snapshot.items} - {None}
            displayed = {}
            for association in snapshot.row_incarnations:
                if (type(association) is not tuple or len(association) != 2
                        or type(association[0]) is not str or association[0] not in pending
                        or association[0] in displayed or not _uuid(association[1])):
                    return page
                displayed[association[0]] = association[1]
            # A contradictory row/journal association is not a partial proof.
            issuances = {item["guid"]: item["incarnation"] for item in proof["issued"]}
            if any(issuances.get(guid) != incarnation for guid, incarnation in displayed.items()):
                return page
            page["placeholder_proof"] = {
                "issued": [item for item in proof["issued"] if item["guid"] in displayed],
                "withdrawn": proof["withdrawn"],
            }
    return page


def make_handler(enrolled_seat, load_page, cursor_key):
    """Dedicated opt-in read-only handler, only on real CERT_REQUIRED TLS.

    enrolled_seat() maps a peer cert to current seat or None. The trusted local
    load_page(seat, scope, request) captures rows, cursors, issuance and receipts
    in one snapshot; it cannot use omission as a withdrawal. This module does
    not ship an enrollment CLI, source adapter, or listening service.
    """
    cursors = CursorCodec(cursor_key)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def reply(self, code, payload):
            body = json.dumps(payload, allow_nan=False).encode()
            if len(body) > MAX_PAGE_BYTES:
                return self.reply(503, {"error": "page unavailable"})
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if self.path != PATH:
                return self.reply(404, {"error": "not found"})
            con = self.connection
            if not isinstance(con, ssl.SSLSocket) or con.context.verify_mode != ssl.CERT_REQUIRED:
                return self.reply(401, {"error": "unauthorized"})
            cert = con.getpeercert(binary_form=True)
            if not cert:
                return self.reply(401, {"error": "unauthorized"})
            fingerprint = sha256(cert).hexdigest()
            try:
                seat = enrolled_seat(fingerprint)
                if type(seat) is not Seat:
                    return self.reply(401, {"error": "unauthorized"})
                scope = seat.scope(fingerprint)
            except (OSError, TypeError, ValueError):
                return self.reply(503, {"error": "page unavailable"})
            try:
                lengths = self.headers.get_all("Content-Length", [])
                if self.headers.get_all("Transfer-Encoding") or len(lengths) != 1:
                    raise ValueError
                size = int(lengths[0])
                if not 2 <= size <= 4400:
                    raise ValueError
                con.settimeout(5)
                body = json.loads(self.rfile.read(size), object_pairs_hook=self.unique_pairs)
                if (type(body) is not dict or set(body) - {"contract", "after", "before", "limit"}
                        or body.get("contract") != CONTRACT):
                    raise ValueError
                after, before, limit = body.get("after"), body.get("before"), body.get("limit", 100)
                if (after is not None and before is not None) or type(limit) is not int or not 1 <= limit <= 200:
                    raise ValueError
                req = PageRequest(cursors.decode(scope,"after",after), cursors.decode(scope,"before",before), limit)
            except (UnicodeError, ValueError, OSError, RecursionError):
                return self.reply(400, {"error": "invalid device thread request"})
            try:
                snapshot = load_page(seat, scope, req)
                page = _page(scope, req, snapshot, cursors)
                # A scope changed/revoked during the atomic read yields no response data.
                if enrolled_seat(fingerprint) != seat:
                    return self.reply(401, {"error": "unauthorized"})
                payload = {"contract": CONTRACT, "scope": scope.binding, "epoch": scope.epoch,
                           "request": {"after": after, "before": before, "limit": limit}, "page": page}
                return self.reply(200, payload)
            except (OSError, TypeError, ValueError, RecursionError):
                return self.reply(503, {"error": "page unavailable"})

        @staticmethod
        def unique_pairs(pairs):
            result = dict(pairs)
            if len(result) != len(pairs):
                raise ValueError("duplicate keys")
            return result

    return Handler
