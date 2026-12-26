"""Offline planning for a typed Slack cc of a primary Mairon request.

The primary request and its Queue record are never changed here. A cc is a copy to
a registered audience, not a handoff, a default destination or a failover. Production
default is observe-only: a plan can only become deliverable in explicit fixture mode,
through an active, verified registry entry. No network or credential access.

Delivery goes only through an injected ``SlackStub``: an in-memory fake workspace
that accepts registered synthetic IDs. ``CcDispatcher`` keeps a durable per-intent
claim, records every part's precise effect state, reconciles only the exact known
thread and part, and never retries an outcome it cannot settle.
"""
from dataclasses import dataclass
from enum import Enum
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
from typing import Iterable, Mapping
import uuid

from scripts.mairon_channel_registry import (
    AttachmentClass, HoldReason, Observation, Purpose, Registry,
)

MAX_SUMMARY = 500
SUPPORTED_FILE_TYPES = frozenset({"application/pdf", "text/plain", "application/json"})
_SAFE_FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ -]{0,120}")
# "sk-" counts only at the start of a token, as in the registry.
_SECRET_SHAPES = re.compile(r"(xox[a-z]-|xapp-|ghp_|gho_|(?<![A-Za-z0-9])sk-|bearer\s|secretref:)",
                            re.IGNORECASE)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_KEY_NAMESPACE = uuid.UUID("0b8f7c62-55a1-4c55-9d43-0c7f3e1f2a11")


class Category(str, Enum):
    BUG = "bug"
    FEATURE = "feature"
    MIXED = "mixed"
    UNKNOWN = "unknown"


class CcMode(str, Enum):
    OBSERVE = "observe"
    FIXTURE = "fixture"


DEFAULT_MODE = CcMode.OBSERVE


class PlanStatus(str, Enum):
    NOT_APPLICABLE = "not_applicable"
    HELD = "held"
    OBSERVED = "observed"
    STAGED = "staged"


class CcHold(str, Enum):
    INVALID_REQUEST = "invalid_request"
    CC_ORIGIN = "cc_origin"
    AMBIGUOUS_CATEGORY = "ambiguous_category"
    MIXED_CATEGORY = "mixed_category"
    SENSITIVE = "sensitive"
    NO_RULE = "no_rule"
    AMBIGUOUS_RULE = "ambiguous_rule"
    RULE_DISABLED = "rule_disabled"
    ROUTE_NOT_AUTHORIZED = "route_not_authorized"
    CONTENT_NOT_PERMITTED = "content_not_permitted"
    ATTACHMENT_MISSING = "attachment_missing"
    ATTACHMENT_OVERSIZE = "attachment_oversize"
    ATTACHMENT_UNSUPPORTED = "attachment_unsupported"
    ATTACHMENT_NOT_PERMITTED = "attachment_not_permitted"
    TOO_MANY_ATTACHMENTS = "too_many_attachments"


_PURPOSE = {Category.BUG: Purpose.BUG_CC, Category.FEATURE: Purpose.FEATURE_CC}


@dataclass(frozen=True)
class CcRule:
    rule_id: str
    version: int
    category: Category
    purpose: Purpose
    route_id: str | None
    enabled: bool = False


# No live rule is enabled by default.
DEFAULT_RULES: tuple[CcRule, ...] = ()


@dataclass(frozen=True)
class Attachment:
    attachment_id: str
    filename: str
    mime_type: str
    size_bytes: int
    available: bool
    share_audiences: frozenset


@dataclass(frozen=True)
class PrimaryRequest:
    request_id: str
    category: Category
    category_source: str
    content_class: str
    summary: str
    sensitive: bool
    origin: str
    attachments: tuple

    @classmethod
    def from_queue_item(cls, item: Mapping) -> "PrimaryRequest":
        """Read-only typed copy of a Queue item. Raises ValueError if malformed."""
        if not isinstance(item, Mapping):
            raise ValueError("queue item must be a mapping")
        request_id = item.get("id")
        if not isinstance(request_id, str) or str(uuid.UUID(request_id)) != request_id:
            raise ValueError("request ID must be a canonical UUID")
        attachments = item.get("attachments")
        if not isinstance(attachments, list):
            raise ValueError("attachments must be a list")
        parsed = []
        for raw in attachments:
            if not isinstance(raw, Mapping):
                raise ValueError("attachment must be a mapping")
            size, audiences = raw.get("size_bytes"), raw.get("share_audiences")
            if (not isinstance(raw.get("id"), str) or not isinstance(raw.get("filename"), str)
                    or not isinstance(raw.get("mime_type"), str)
                    or not isinstance(size, int) or isinstance(size, bool) or size < 0
                    or not isinstance(raw.get("available"), bool)
                    or not isinstance(audiences, list)
                    or not all(isinstance(a, str) for a in audiences)):
                raise ValueError("attachment fields are invalid")
            parsed.append(Attachment(raw["id"], raw["filename"], raw["mime_type"], size,
                                     raw["available"], frozenset(audiences)))
        fields = ("category", "category_source", "content_class", "summary", "origin")
        if not all(isinstance(item.get(name), str) for name in fields):
            raise ValueError("request fields are invalid")
        if not isinstance(item.get("sensitive"), bool):
            raise ValueError("sensitivity must be explicit")
        return cls(request_id, Category(item["category"]), item["category_source"],
                   item["content_class"], item["summary"], item["sensitive"], item["origin"],
                   tuple(parsed))


@dataclass(frozen=True)
class StagedAttachment:
    index: int
    attachment_id: str
    filename: str
    mime_type: str
    size_bytes: int
    attachment_class: AttachmentClass


@dataclass(frozen=True)
class AttachmentFault:
    attachment_id: str
    reason: CcHold


@dataclass(frozen=True)
class CcIntent:
    request_id: str
    route_id: str
    workspace_id: str
    conversation_id: str
    entry_version: int
    rule_id: str
    rule_version: int
    purpose: Purpose
    audience: str
    sender_bot_id: str
    summary: str
    attachments: tuple
    payload_digest: str
    content_class: str

    @property
    def key(self) -> str:
        """One cc per request and verified destination, regardless of policy revision."""
        return str(uuid.uuid5(_KEY_NAMESPACE,
                              f"{self.request_id}|{self.workspace_id}|{self.conversation_id}"))


@dataclass(frozen=True)
class CcPlan:
    status: PlanStatus
    mode: CcMode
    request_id: str | None
    hold: CcHold | None = None
    registry_reason: HoldReason | None = None
    route_id: str | None = None
    route_alias: str | None = None
    intent: CcIntent | None = None
    faults: tuple = ()

    @property
    def deliverable(self) -> bool:
        return (self.status is PlanStatus.STAGED and self.mode is CcMode.FIXTURE
                and self.intent is not None)

    def preview(self) -> dict:
        """Sanitized, private preview. Never includes transcript, credentials or raw IDs."""
        value = {
            "status": self.status.value,
            "mode": self.mode.value,
            "hold": self.hold.value if self.hold else None,
            "registry_reason": self.registry_reason.value if self.registry_reason else None,
            "primary": {"request_id": self.request_id, "changed": False},
            "destination": ({"route_id": self.route_id, "alias": self.route_alias}
                            if self.route_id else None),
            "faults": [{"attachment_id": f.attachment_id, "reason": f.reason.value}
                       for f in self.faults],
        }
        if self.intent is not None:
            value["summary"] = self.intent.summary
            value["attachments"] = [
                {"index": a.index, "filename": a.filename, "class": a.attachment_class.value,
                 "size_bytes": a.size_bytes} for a in self.intent.attachments]
        return value


def sanitize_summary(text: str) -> str:
    return " ".join(_CONTROL.sub(" ", text).split())[:MAX_SUMMARY]


def _filename(name: str, index: int) -> str:
    if _SAFE_FILENAME.fullmatch(name) and ".." not in name:
        return name
    return f"attachment-{index + 1}"


def _attachment_class(mime: str) -> AttachmentClass | None:
    if re.fullmatch(r"image/[a-z0-9.+-]+", mime):
        return AttachmentClass.IMAGE
    if re.fullmatch(r"video/[a-z0-9.+-]+", mime):
        return AttachmentClass.VIDEO
    if mime in SUPPORTED_FILE_TYPES:
        return AttachmentClass.FILE
    return None


def payload_digest(request_id, workspace_id, conversation_id, summary, attachments) -> str:
    body = {
        "request_id": request_id, "workspace_id": workspace_id,
        "conversation_id": conversation_id, "summary": summary,
        "attachments": [[a.index, a.attachment_id, a.filename, a.mime_type, a.size_bytes]
                        for a in attachments],
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def plan_cc(item: Mapping, rules: Iterable[CcRule], registry: Registry, observation: Observation,
            now: float, *, mode: CcMode = DEFAULT_MODE) -> CcPlan:
    """Resolve category, rule, route authority and attachment preflight. No side effects."""
    mode = mode if isinstance(mode, CcMode) else CcMode.OBSERVE
    try:
        request = PrimaryRequest.from_queue_item(item)
    except (ValueError, TypeError, AttributeError):
        request_id = item.get("id") if isinstance(item, Mapping) else None
        return CcPlan(PlanStatus.HELD, mode, request_id if isinstance(request_id, str) else None,
                      CcHold.INVALID_REQUEST)

    def result(status, hold=None, **extra):
        return CcPlan(status, mode, request.request_id, hold, **extra)

    if request.origin != "mairon":
        return result(PlanStatus.NOT_APPLICABLE, CcHold.CC_ORIGIN)
    if request.category_source != "user" or request.category is Category.UNKNOWN:
        return result(PlanStatus.HELD, CcHold.AMBIGUOUS_CATEGORY)
    if request.category is Category.MIXED:
        return result(PlanStatus.HELD, CcHold.MIXED_CATEGORY)
    if request.sensitive or _SECRET_SHAPES.search(request.summary):
        return result(PlanStatus.HELD, CcHold.SENSITIVE)

    matches = [rule for rule in rules if isinstance(rule, CcRule) and rule.category is request.category]
    if not matches:
        return result(PlanStatus.NOT_APPLICABLE, CcHold.NO_RULE)
    if len(matches) > 1:
        return result(PlanStatus.HELD, CcHold.AMBIGUOUS_RULE)
    rule = matches[0]
    if (rule.enabled is not True or not isinstance(rule.route_id, str)
            or rule.purpose is not _PURPOSE.get(rule.category)):
        return result(PlanStatus.HELD, CcHold.RULE_DISABLED)

    decision = registry.authorize(rule.route_id, rule.purpose, observation, now,
                                  needs_attachments=bool(request.attachments))
    entry = decision.entry
    route = {"route_id": entry.route_id, "route_alias": entry.alias} if entry else {}
    if not decision.allowed:
        return result(PlanStatus.HELD, CcHold.ROUTE_NOT_AUTHORIZED,
                      registry_reason=decision.reason, **route)
    if request.content_class not in entry.content_classes:
        return result(PlanStatus.HELD, CcHold.CONTENT_NOT_PERMITTED, **route)

    policy = entry.attachments
    if len(request.attachments) > policy.max_count:
        return result(PlanStatus.HELD, CcHold.TOO_MANY_ATTACHMENTS,
                      faults=(AttachmentFault("*", CcHold.TOO_MANY_ATTACHMENTS),), **route)
    faults, staged = [], []
    for index, attachment in enumerate(request.attachments):
        kind = _attachment_class(attachment.mime_type)
        if not attachment.available:
            faults.append(AttachmentFault(attachment.attachment_id, CcHold.ATTACHMENT_MISSING))
        elif kind is None or kind not in policy.classes:
            faults.append(AttachmentFault(attachment.attachment_id, CcHold.ATTACHMENT_UNSUPPORTED))
        elif attachment.size_bytes > policy.max_bytes:
            faults.append(AttachmentFault(attachment.attachment_id, CcHold.ATTACHMENT_OVERSIZE))
        elif entry.audience not in attachment.share_audiences:
            faults.append(AttachmentFault(attachment.attachment_id, CcHold.ATTACHMENT_NOT_PERMITTED))
        else:
            staged.append(StagedAttachment(index, attachment.attachment_id,
                                           _filename(attachment.filename, index),
                                           attachment.mime_type, attachment.size_bytes, kind))
    if faults:
        # Never silently omit media or narrow the copy: hold everything.
        return result(PlanStatus.HELD, faults[0].reason, faults=tuple(faults), **route)

    summary = sanitize_summary(request.summary)
    staged = tuple(staged)
    intent = CcIntent(
        request.request_id, entry.route_id, entry.workspace_id, entry.conversation_id,
        entry.version, rule.rule_id, rule.version, rule.purpose, entry.audience,
        entry.sender.bot_user_id, summary, staged,
        payload_digest(request.request_id, entry.workspace_id, entry.conversation_id, summary, staged),
        request.content_class)
    status = PlanStatus.STAGED if mode is CcMode.FIXTURE else PlanStatus.OBSERVED
    return result(status, intent=intent, **route)


# --- Delivery through a local stub only -------------------------------------------

_SYNTHETIC_WORKSPACE = re.compile(r"T\dSYNTH[A-Z0-9]*")
_STUB_CONVERSATION = re.compile(r"[CG][A-Z0-9]{2,20}")


class StubTimeout(Exception):
    """The stub may or may not have accepted the effect."""


class StubRejected(Exception):
    """The stub definitively did not accept the effect."""


class Lookup(str, Enum):
    FOUND = "found"
    ABSENT = "absent"
    UNKNOWN = "unknown"


class SlackStub:
    """In-memory fake Slack workspace. Registered synthetic IDs only; never networks.

    Fault injection (``fail_next``) simulates timeouts, lost receipts, rejection and a
    worker crash after acceptance. ``lookup_unknown`` makes reconciliation inconclusive.
    """

    def __init__(self, channels: Iterable[tuple[str, str]]):
        self._channels = set()
        for workspace_id, conversation_id in channels:
            if (not isinstance(workspace_id, str) or not _SYNTHETIC_WORKSPACE.fullmatch(workspace_id)
                    or not isinstance(conversation_id, str)
                    or not _STUB_CONVERSATION.fullmatch(conversation_id)):
                raise ValueError("stub accepts synthetic workspace and channel IDs only")
            self._channels.add((workspace_id, conversation_id))
        self._lock = threading.Lock()
        self._messages: dict[tuple[str, str], list[dict]] = {c: [] for c in self._channels}
        self._files: dict[tuple[str, str, str], list[dict]] = {}
        self._faults: dict[tuple[str, int | None], str] = {}
        self._sequence = 0
        self.calls: list[tuple] = []
        self.lookup_unknown = False

    def fail_next(self, operation: str, mode: str, *, index: int | None = None):
        if operation not in ("parent", "file") or mode not in (
                "timeout_after_accept", "timeout_before_accept", "ok_without_receipt",
                "reject", "crash_after_accept"):
            raise ValueError("unknown stub fault")
        self._faults[(operation, index if operation == "file" else None)] = mode

    def _check(self, workspace_id, conversation_id):
        if (workspace_id, conversation_id) not in self._channels:
            raise StubRejected("unregistered synthetic destination")

    def _effect(self, fault, store, value):
        if fault == "timeout_before_accept":
            raise StubTimeout("simulated timeout before acceptance")
        if fault == "reject":
            raise StubRejected("simulated rejection")
        store()
        if fault == "timeout_after_accept":
            raise StubTimeout("simulated timeout after acceptance")
        if fault == "crash_after_accept":
            raise SystemExit("simulated worker crash after acceptance")
        if fault == "ok_without_receipt":
            return None
        return value

    def post_parent(self, workspace_id, conversation_id, text, marker):
        with self._lock:
            self.calls.append(("post_parent", workspace_id, conversation_id, marker))
            self._check(workspace_id, conversation_id)
            fault = self._faults.pop(("parent", None), None)
            self._sequence += 1
            ts = f"1000.{self._sequence:06d}"

            def store():
                self._messages[(workspace_id, conversation_id)].append(
                    {"ts": ts, "text": text, "marker": marker})
            return self._effect(fault, store, ts)

    def upload_file(self, workspace_id, conversation_id, thread_ts, attachment: StagedAttachment, marker):
        with self._lock:
            self.calls.append(("upload_file", workspace_id, conversation_id, thread_ts,
                               attachment.attachment_id, marker))
            self._check(workspace_id, conversation_id)
            if not any(m["ts"] == thread_ts for m in self._messages[(workspace_id, conversation_id)]):
                raise StubRejected("unknown thread")
            fault = self._faults.pop(("file", attachment.index), None)
            self._sequence += 1
            file_id = f"F0SYNTH{self._sequence:06d}"

            def store():
                self._files.setdefault((workspace_id, conversation_id, thread_ts), []).append(
                    {"file_id": file_id, "attachment_id": attachment.attachment_id,
                     "filename": attachment.filename, "marker": marker})
            return self._effect(fault, store, file_id)

    def find_parent(self, workspace_id, conversation_id, marker):
        with self._lock:
            self.calls.append(("find_parent", workspace_id, conversation_id, marker))
            if self.lookup_unknown or (workspace_id, conversation_id) not in self._channels:
                return Lookup.UNKNOWN, None
            for message in self._messages[(workspace_id, conversation_id)]:
                if message["marker"] == marker:
                    return Lookup.FOUND, message["ts"]
            return Lookup.ABSENT, None

    def find_file(self, workspace_id, conversation_id, thread_ts, marker):
        with self._lock:
            self.calls.append(("find_file", workspace_id, conversation_id, thread_ts, marker))
            if self.lookup_unknown or (workspace_id, conversation_id) not in self._channels:
                return Lookup.UNKNOWN, None
            for item in self._files.get((workspace_id, conversation_id, thread_ts), []):
                if item["marker"] == marker:
                    return Lookup.FOUND, item["file_id"]
            return Lookup.ABSENT, None

    def parents(self, workspace_id, conversation_id) -> list[dict]:
        with self._lock:
            return [dict(m) for m in self._messages.get((workspace_id, conversation_id), [])]

    def thread_files(self, workspace_id, conversation_id, thread_ts) -> list[dict]:
        with self._lock:
            return [dict(f) for f in self._files.get((workspace_id, conversation_id, thread_ts), [])]

    def events(self, workspace_id, conversation_id) -> list[dict]:
        """What a listener in the cc channel would observe, for loop-prevention tests."""
        with self._lock:
            result = []
            for message in self._messages.get((workspace_id, conversation_id), []):
                result.append({"workspace_id": workspace_id, "conversation_id": conversation_id,
                               "ts": message["ts"], "text": message["text"],
                               "metadata": {"mairon_cc": message["marker"]}})
                for item in self._files.get((workspace_id, conversation_id, message["ts"]), []):
                    result.append({"workspace_id": workspace_id, "conversation_id": conversation_id,
                                   "thread_ts": message["ts"], "file_id": item["file_id"],
                                   "metadata": {"mairon_cc": item["marker"]}})
            return result


class InboundDisposition(str, Enum):
    CC_ECHO = "cc_echo"
    NOT_AN_INTAKE_ROUTE = "not_an_intake_route"


def classify_inbound(event: Mapping, registry: Registry) -> InboundDisposition:
    """A cc channel is outbound only: nothing observed there becomes a primary request."""
    metadata = event.get("metadata") if isinstance(event, Mapping) else None
    if isinstance(metadata, Mapping) and "mairon_cc" in metadata:
        return InboundDisposition.CC_ECHO
    return InboundDisposition.NOT_AN_INTAKE_ROUTE


class PartState(str, Enum):
    NOT_ATTEMPTED = "not_attempted"
    DISPATCHING = "dispatching"
    CONFIRMED = "confirmed"
    UNCERTAIN = "uncertain"
    ABSENT = "absent"


class DeliveryStatus(str, Enum):
    HELD = "held"
    UNCERTAIN = "uncertain"
    PARTIAL = "partial"
    DELIVERED = "delivered"


class DeliveryHold(str, Enum):
    NOT_DELIVERABLE = "not_deliverable"
    ROUTE_NOT_AUTHORIZED = "route_not_authorized"
    APPROVAL_INVALIDATED = "approval_invalidated"
    PAYLOAD_CHANGED = "payload_changed"
    UNSETTLED = "unsettled"
    RETRY_REQUIRED = "retry_required"


@dataclass(frozen=True)
class PartReceipt:
    index: int
    attachment_id: str
    state: PartState
    file_id: str | None
    marker: str


@dataclass(frozen=True)
class DeliveryReceipt:
    status: DeliveryStatus
    key: str | None
    hold: DeliveryHold | None = None
    registry_reason: HoldReason | None = None
    parent_state: PartState | None = None
    parent_ts: str | None = None
    parts: tuple = ()

    @property
    def done(self) -> bool:
        return self.status is DeliveryStatus.DELIVERED


_RECORD_KEYS = {"version", "key", "request_id", "route_id", "workspace_id", "conversation_id",
                "entry_version", "rule_version", "payload_digest", "parent", "parts"}


class CcDispatcher:
    """Durable, single-effect cc delivery into an injected stub. Metadata only on disk."""

    def __init__(self, directory: Path, stub: SlackStub):
        directory = Path(directory)
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("cc state directory must be owner-only")
        if not isinstance(stub, SlackStub):
            raise ValueError("the local stub is the only delivery implementation")
        self.directory = directory
        self.stub = stub

    @staticmethod
    def _key(value):
        if not isinstance(value, str) or str(uuid.UUID(value)) != value:
            raise ValueError("expected canonical intent key")
        return value

    def status(self, key: str) -> dict | None:
        path = self.directory / (self._key(key) + ".json")
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, "r", encoding="utf-8") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError("unsafe cc receipt")
            record = json.load(stream)
        states = {s.value for s in PartState}
        if (not isinstance(record, dict) or set(record) != _RECORD_KEYS or record["version"] != 1
                or record["key"] != key or not isinstance(record["parts"], list)
                or record["parent"].get("state") not in states
                or any(p.get("state") not in states for p in record["parts"])):
            raise ValueError("invalid cc receipt")
        return record

    def _save(self, record: dict):
        fd, temporary = tempfile.mkstemp(prefix=".cc-", dir=self.directory)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(record, stream, sort_keys=True, separators=(",", ":"))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.directory / (record["key"] + ".json"))
            directory = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    @staticmethod
    def _receipt(record, status, hold=None):
        parent = record["parent"]
        parts = tuple(PartReceipt(p["index"], p["attachment_id"], PartState(p["state"]),
                                  p["file_id"], p["marker"]) for p in record["parts"])
        return DeliveryReceipt(status, record["key"], hold, None, PartState(parent["state"]),
                               parent["ts"], parts)

    @staticmethod
    def _outcome(record):
        states = [record["parent"]["state"]] + [p["state"] for p in record["parts"]]
        if PartState.UNCERTAIN.value in states or PartState.DISPATCHING.value in states:
            return DeliveryStatus.UNCERTAIN, DeliveryHold.UNSETTLED
        if PartState.ABSENT.value in states:
            return DeliveryStatus.PARTIAL, DeliveryHold.RETRY_REQUIRED
        if all(s == PartState.CONFIRMED.value for s in states):
            return DeliveryStatus.DELIVERED, None
        return DeliveryStatus.PARTIAL, None

    def dispatch(self, plan: CcPlan, registry: Registry, observation: Observation, now: float, *,
                 retry_absent: bool = False) -> DeliveryReceipt:
        if not isinstance(plan, CcPlan) or not plan.deliverable:
            return DeliveryReceipt(DeliveryStatus.HELD, None, DeliveryHold.NOT_DELIVERABLE)
        intent = plan.intent
        key = self._key(intent.key)
        fd = os.open(self.directory / (key + ".lock"),
                     os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        with os.fdopen(fd, "rb") as lock:
            info = os.fstat(lock.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError("unsafe cc lock")
            fcntl.flock(lock, fcntl.LOCK_EX)
            return self._dispatch_locked(intent, key, registry, observation, now, retry_absent)

    def _authorize(self, intent, registry, observation, now):
        decision = registry.authorize(intent.route_id, intent.purpose, observation, now,
                                      needs_attachments=bool(intent.attachments))
        if not decision.allowed:
            return DeliveryReceipt(DeliveryStatus.HELD, intent.key,
                                   DeliveryHold.ROUTE_NOT_AUTHORIZED, decision.reason)
        entry = decision.entry
        policy = entry.attachments
        # The route may have been narrowed since the plan was made: re-apply its current
        # content and attachment limits before any stub call. A revision that keeps the
        # same limits does not hold.
        if (entry.destination != (intent.workspace_id, intent.conversation_id)
                or entry.audience != intent.audience
                or entry.sender.bot_user_id != intent.sender_bot_id
                or intent.content_class not in entry.content_classes
                or len(intent.attachments) > policy.max_count
                or any(a.attachment_class not in policy.classes or a.size_bytes > policy.max_bytes
                       for a in intent.attachments)):
            return DeliveryReceipt(DeliveryStatus.HELD, intent.key, DeliveryHold.APPROVAL_INVALIDATED)
        return None

    def _dispatch_locked(self, intent, key, registry, observation, now, retry_absent):
        record = self.status(key)
        if record is not None:
            if record["payload_digest"] != intent.payload_digest:
                return self._receipt(record, DeliveryStatus.HELD, DeliveryHold.PAYLOAD_CHANGED)
            status, hold = self._outcome(record)
            if status is DeliveryStatus.DELIVERED:
                return self._receipt(record, status)
        held = self._authorize(intent, registry, observation, now)
        if held is not None:
            return held
        if record is None:
            record = {
                "version": 1, "key": key, "request_id": intent.request_id,
                "route_id": intent.route_id, "workspace_id": intent.workspace_id,
                "conversation_id": intent.conversation_id, "entry_version": intent.entry_version,
                "rule_version": intent.rule_version, "payload_digest": intent.payload_digest,
                "parent": {"state": PartState.NOT_ATTEMPTED.value, "ts": None, "marker": key},
                "parts": [{"index": a.index, "attachment_id": a.attachment_id,
                           "state": PartState.NOT_ATTEMPTED.value, "file_id": None,
                           "marker": f"{key}:{a.index}"} for a in intent.attachments],
            }
            self._save(record)
        # An interrupted call is unknown, never assumed sent or unsent.
        for part in [record["parent"], *record["parts"]]:
            if part["state"] == PartState.DISPATCHING.value:
                part["state"] = PartState.UNCERTAIN.value
        destination = (intent.workspace_id, intent.conversation_id)
        parent = record["parent"]
        if self._advance(record, parent, "ts", retry_absent,
                         lambda: self.stub.find_parent(*destination, parent["marker"]),
                         lambda: self.stub.post_parent(*destination, intent.summary, parent["marker"])):
            staged = {a.index: a for a in intent.attachments}
            for part in record["parts"]:
                attachment = staged[part["index"]]
                if not self._advance(
                        record, part, "file_id", retry_absent,
                        lambda: self.stub.find_file(*destination, parent["ts"], part["marker"]),
                        lambda: self.stub.upload_file(*destination, parent["ts"], attachment,
                                                      part["marker"])):
                    break
        self._save(record)
        status, hold = self._outcome(record)
        return self._receipt(record, status, hold)

    def _advance(self, record, part, receipt_field, retry_absent, lookup, effect) -> bool:
        """Move one part toward confirmed. Returns True only when it is confirmed."""
        if part["state"] == PartState.UNCERTAIN.value:
            try:
                found, value = lookup()
            except Exception:
                found, value = Lookup.UNKNOWN, None
            if found is Lookup.FOUND and isinstance(value, str) and value:
                part["state"], part[receipt_field] = PartState.CONFIRMED.value, value
            elif found is Lookup.ABSENT:
                part["state"] = PartState.ABSENT.value
            else:
                return False
            self._save(record)
        if part["state"] == PartState.ABSENT.value:
            if not retry_absent:
                return False
            part["state"] = PartState.NOT_ATTEMPTED.value
        if part["state"] == PartState.NOT_ATTEMPTED.value:
            part["state"] = PartState.DISPATCHING.value
            self._save(record)
            try:
                value = effect()
            except StubRejected:
                part["state"] = PartState.ABSENT.value
            except Exception:
                part["state"] = PartState.UNCERTAIN.value
            else:
                if isinstance(value, str) and value:
                    part["state"], part[receipt_field] = PartState.CONFIRMED.value, value
                else:
                    part["state"] = PartState.UNCERTAIN.value
            self._save(record)
        return part["state"] == PartState.CONFIRMED.value
