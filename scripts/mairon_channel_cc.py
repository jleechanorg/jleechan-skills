"""Offline planning for a typed Slack cc of a primary Mairon request.

The primary request and its Queue record are never changed here. A cc is a copy to
a registered audience, not a handoff, a default destination or a failover. Production
default is observe-only: a plan can only become deliverable in explicit fixture mode,
through an active, verified registry entry. No network or credential access.
"""
from dataclasses import dataclass
from enum import Enum
import hashlib
import json
import re
from typing import Iterable, Mapping
import uuid

from scripts.mairon_channel_registry import (
    AttachmentClass, HoldReason, Observation, Purpose, Registry,
)

MAX_SUMMARY = 500
SUPPORTED_FILE_TYPES = frozenset({"application/pdf", "text/plain", "application/json"})
_SAFE_FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ -]{0,120}")
_SECRET_SHAPES = re.compile(r"(xox[a-z]-|xapp-|ghp_|gho_|sk-|bearer\s|secretref:)", re.IGNORECASE)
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
    summary: str
    attachments: tuple
    payload_digest: str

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
        entry.version, rule.rule_id, rule.version, summary, staged,
        payload_digest(request.request_id, entry.workspace_id, entry.conversation_id, summary, staged))
    status = PlanStatus.STAGED if mode is CcMode.FIXTURE else PlanStatus.OBSERVED
    return result(status, intent=intent, **route)
