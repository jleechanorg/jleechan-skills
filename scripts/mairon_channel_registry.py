"""Offline registry of Mairon cc destinations. No network, adapter or credential access.

Each entry binds a stable route ID to immutable workspace/conversation/sender IDs and
the purpose, audience and attachment authority an owner granted. Aliases are for
display only; routing always uses the route ID and is re-checked at point of use
against a fresh observation of the destination. Only credential *references* are
stored, never values.
"""
from dataclasses import dataclass
from enum import Enum
import math
import re
from typing import Iterable

SCHEMA_VERSION = 1
MAX_OBSERVATION_AGE = 300.0
MAX_VERIFICATION_AGE = 7 * 86400.0
# Smallest grant a cc can use: post to a known channel, optionally upload into it.
ALLOWED_SCOPES = frozenset({"chat:write", "files:write"})
ATTACHMENT_SCOPE = "files:write"

_WORKSPACE_ID = re.compile(r"[TE][A-Z0-9]{2,20}")
# Channel or private group only: no DMs ("D...") and no display names.
_CONVERSATION_ID = re.compile(r"[CG][A-Z0-9]{2,20}")
_BOT_ID = re.compile(r"[BU][A-Z0-9]{2,20}")
_ROUTE_ID = re.compile(r"[a-z0-9][a-z0-9-]{1,63}")
_CREDENTIAL_REF = re.compile(r"secretref:[a-z0-9][a-z0-9-]{0,63}")
# "sk-" counts only at the start of a token, so words such as "task-bot" or
# "Disk-full" are not mistaken for a secret key.
_SECRET_SHAPES = re.compile(r"(xox[a-z]-|xapp-|ghp_|gho_|(?<![A-Za-z0-9])sk-|bearer\s)", re.IGNORECASE)


class RegistryError(ValueError):
    """A registration is malformed, unsafe, or conflicts with another entry."""


class RouteState(str, Enum):
    DRAFT = "draft"
    ACTIVE = "active"
    PAUSED = "paused"
    REVOKED = "revoked"


class Direction(str, Enum):
    OUTBOUND_CC = "outbound_cc"


class Purpose(str, Enum):
    BUG_CC = "bug_cc"
    FEATURE_CC = "feature_cc"


class Provenance(str, Enum):
    OWNER_CONFIGURED = "owner_configured"
    ALIAS_INFERRED = "alias_inferred"
    REVIEWER_REGISTRATION = "reviewer_registration"


class AttachmentClass(str, Enum):
    IMAGE = "image"
    VIDEO = "video"
    FILE = "file"


class HoldReason(str, Enum):
    NOT_REGISTERED = "not_registered"
    NOT_ACTIVE = "not_active"
    REVOKED = "revoked"
    NOT_ENABLED = "not_enabled"
    NOT_VERIFIED = "not_verified"
    STALE = "stale"
    UNTRUSTED_PROVENANCE = "untrusted_provenance"
    PURPOSE_NOT_ALLOWED = "purpose_not_allowed"
    IDENTITY_MISMATCH = "identity_mismatch"
    NOT_MEMBER = "not_member"
    AUDIENCE_CHANGED = "audience_changed"
    SCOPES_CHANGED = "scopes_changed"
    ATTACHMENTS_NOT_AUTHORIZED = "attachments_not_authorized"


@dataclass(frozen=True)
class AttachmentPolicy:
    classes: frozenset
    max_bytes: int
    max_count: int
    upload_authorized: bool


@dataclass(frozen=True)
class SenderBinding:
    bot_user_id: str
    credential_ref: str
    scopes: frozenset


@dataclass(frozen=True)
class RouteEntry:
    route_id: str
    version: int
    adapter: str
    workspace_id: str
    conversation_id: str
    alias: str
    direction: Direction
    purposes: frozenset
    audience: str
    content_classes: frozenset
    attachments: AttachmentPolicy
    sender: SenderBinding
    state: RouteState
    provenance: Provenance
    owner: str
    verified_at: float | None
    enabled: bool = False

    @property
    def destination(self) -> tuple[str, str]:
        return (self.workspace_id, self.conversation_id)


@dataclass(frozen=True)
class Observation:
    """What a read-only check of the destination saw. Supplied by fixtures here."""
    workspace_id: str
    conversation_id: str
    sender_bot_id: str
    sender_member: bool
    installation_verified: bool
    audience: str
    scopes: frozenset
    observed_at: float


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: HoldReason | None
    entry: RouteEntry | None

    def public(self) -> dict:
        """Sanitized view: no credential reference or owner-private binding."""
        value = {"allowed": self.allowed, "reason": self.reason.value if self.reason else None}
        if self.entry is not None:
            value.update(route_id=self.entry.route_id, version=self.entry.version,
                         alias=self.entry.alias)
        return value


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _text(value, limit=200) -> bool:
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable()


def validate_entry(item: RouteEntry) -> RouteEntry:
    def fail(message):
        raise RegistryError(f"{getattr(item, 'route_id', '?')}: {message}")

    if not isinstance(item, RouteEntry):
        raise RegistryError("registry entries must be RouteEntry values")
    if not isinstance(item.route_id, str) or not _ROUTE_ID.fullmatch(item.route_id):
        fail("route ID must be a stable lowercase identifier")
    if not _is_int(item.version) or item.version < 1:
        fail("version must be a positive integer")
    if item.adapter != "slack":
        fail("unsupported adapter")
    if not isinstance(item.workspace_id, str) or not _WORKSPACE_ID.fullmatch(item.workspace_id):
        fail("workspace must be an immutable ID")
    if not isinstance(item.conversation_id, str) or not _CONVERSATION_ID.fullmatch(item.conversation_id):
        fail("conversation must be an immutable channel ID")
    if not _text(item.alias, 80):
        fail("alias must be a short display label")
    if not isinstance(item.direction, Direction):
        fail("direction must be outbound cc")
    if (not isinstance(item.purposes, frozenset) or not item.purposes
            or not all(isinstance(p, Purpose) for p in item.purposes)):
        fail("purposes must be a non-empty set of Purpose")
    if not _text(item.audience, 80):
        fail("audience class is required")
    if (not isinstance(item.content_classes, frozenset) or not item.content_classes
            or not all(_text(c, 80) for c in item.content_classes)):
        fail("content classes are required")
    policy = item.attachments
    if (not isinstance(policy, AttachmentPolicy) or not isinstance(policy.classes, frozenset)
            or not all(isinstance(c, AttachmentClass) for c in policy.classes)
            or not _is_int(policy.max_bytes) or policy.max_bytes < 1
            or not _is_int(policy.max_count) or policy.max_count < 0
            or not isinstance(policy.upload_authorized, bool)):
        fail("attachment policy needs explicit classes and positive limits")
    sender = item.sender
    if (not isinstance(sender, SenderBinding) or not isinstance(sender.bot_user_id, str)
            or not _BOT_ID.fullmatch(sender.bot_user_id)):
        fail("sender must be bound by immutable bot ID")
    if (not isinstance(sender.credential_ref, str) or _SECRET_SHAPES.search(sender.credential_ref)
            or not _CREDENTIAL_REF.fullmatch(sender.credential_ref)):
        fail("sender must hold a credential reference, never a credential value")
    if (not isinstance(sender.scopes, frozenset) or "chat:write" not in sender.scopes
            or not sender.scopes <= ALLOWED_SCOPES):
        fail("sender scopes exceed the minimal cc grant")
    if not isinstance(item.state, RouteState):
        fail("state must be a RouteState")
    if not isinstance(item.provenance, Provenance):
        fail("provenance must be a Provenance")
    if not _text(item.owner, 80):
        fail("owner is required")
    if item.verified_at is not None and (
            not isinstance(item.verified_at, (int, float)) or isinstance(item.verified_at, bool)
            or not math.isfinite(item.verified_at)):
        fail("verification time must be finite")
    if not isinstance(item.enabled, bool):
        fail("enabled must be a boolean")
    for value in (item.alias, item.audience, item.owner, *item.content_classes):
        if _SECRET_SHAPES.search(value):
            fail("registry text must not carry credentials")
    return item


class Registry:
    """Immutable set of validated entries, keyed by stable route ID."""

    def __init__(self, entries: Iterable[RouteEntry], *, schema_version: int = SCHEMA_VERSION):
        if schema_version != SCHEMA_VERSION:
            raise RegistryError("unsupported registry schema version")
        self._entries: dict[str, RouteEntry] = {}
        destinations: dict[tuple[str, str], str] = {}
        for item in entries:
            validate_entry(item)
            if item.route_id in self._entries:
                raise RegistryError(f"duplicate route ID {item.route_id}")
            if item.destination in destinations:
                raise RegistryError(f"{item.route_id}: destination already registered as "
                                    f"{destinations[item.destination]}")
            self._entries[item.route_id] = item
            destinations[item.destination] = item.route_id

    def get(self, route_id: str) -> RouteEntry | None:
        return self._entries.get(route_id)

    def entries(self) -> tuple[RouteEntry, ...]:
        return tuple(self._entries.values())

    def by_destination(self, workspace_id: str, conversation_id: str) -> RouteEntry | None:
        for item in self._entries.values():
            if item.destination == (workspace_id, conversation_id):
                return item
        return None

    def resolve_alias(self, alias: str, *, workspace_id: str | None = None) -> RouteEntry:
        """Display lookup only. Never used for routing and never promotes an entry."""
        matches = [item for item in self._entries.values() if item.alias == alias
                   and (workspace_id is None or item.workspace_id == workspace_id)]
        if len(matches) != 1:
            raise RegistryError("alias is unknown or ambiguous")
        return matches[0]

    def authorize(self, route_id: str, purpose: Purpose, observation: Observation, now: float, *,
                  needs_attachments: bool, max_observation_age: float = MAX_OBSERVATION_AGE,
                  max_verification_age: float = MAX_VERIFICATION_AGE) -> Decision:
        """Point-of-use check: verified, active, enabled, and matching what is observed now."""
        item = self._entries.get(route_id) if isinstance(route_id, str) else None

        def hold(reason):
            return Decision(False, reason, item)

        if item is None:
            return Decision(False, HoldReason.NOT_REGISTERED, None)
        if item.state is RouteState.REVOKED:
            return hold(HoldReason.REVOKED)
        if item.state is not RouteState.ACTIVE:
            return hold(HoldReason.NOT_ACTIVE)
        if item.enabled is not True:
            return hold(HoldReason.NOT_ENABLED)
        if item.provenance is not Provenance.OWNER_CONFIGURED:
            return hold(HoldReason.UNTRUSTED_PROVENANCE)
        if purpose not in item.purposes:
            return hold(HoldReason.PURPOSE_NOT_ALLOWED)
        if not isinstance(now, (int, float)) or not math.isfinite(now):
            return hold(HoldReason.STALE)
        if item.verified_at is None:
            return hold(HoldReason.NOT_VERIFIED)
        if not 0 <= now - item.verified_at <= max_verification_age:
            return hold(HoldReason.STALE)
        if not isinstance(observation, Observation):
            return hold(HoldReason.NOT_VERIFIED)
        at = observation.observed_at
        if (not isinstance(at, (int, float)) or not math.isfinite(at)
                or not 0 <= now - at <= max_observation_age):
            return hold(HoldReason.STALE)
        if (observation.workspace_id != item.workspace_id
                or observation.conversation_id != item.conversation_id
                or observation.sender_bot_id != item.sender.bot_user_id
                or observation.installation_verified is not True):
            return hold(HoldReason.IDENTITY_MISMATCH)
        if observation.sender_member is not True:
            return hold(HoldReason.NOT_MEMBER)
        if observation.audience != item.audience:
            return hold(HoldReason.AUDIENCE_CHANGED)
        if observation.scopes != item.sender.scopes:
            return hold(HoldReason.SCOPES_CHANGED)
        if needs_attachments and (
                not item.attachments.upload_authorized or not item.attachments.classes
                or item.attachments.max_count < 1 or ATTACHMENT_SCOPE not in item.sender.scopes):
            return hold(HoldReason.ATTACHMENTS_NOT_AUTHORIZED)
        return Decision(True, None, item)
