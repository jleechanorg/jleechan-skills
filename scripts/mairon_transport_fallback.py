"""Offline model of transport selection. No live provider, auth or network implementation."""
from dataclasses import dataclass
from enum import Enum
import fcntl
import json
import math
import os
from pathlib import Path
import stat
import tempfile
from typing import Callable
import uuid


class Transport(str, Enum):
    IMESSAGE = "imessage"
    SLACK = "slack"


@dataclass(frozen=True)
class BridgeSample:
    state: str
    at: float
    authenticated: bool
    exact_origin: bool


def bridge_observation(samples: list[BridgeSample], now: float) -> str:
    """A lost bridge route is advisory, and is never evidence of service readiness."""
    if not samples or not math.isfinite(now):
        return "unknown"
    def trusted(sample):
        return sample.authenticated is True and sample.exact_origin is True and math.isfinite(sample.at)
    latest = samples[-1]
    if not trusted(latest) or not 0 <= now - latest.at <= 30:
        return "unknown"
    if latest.state in ("ready", "unavailable"):
        return latest.state
    if len(samples) >= 3:
        baseline, first, second = samples[-3:]
        if (all(trusted(s) for s in (baseline, first, second)) and baseline.state == "ready"
                and first.state == second.state == "route_unreachable"
                and baseline.at <= first.at and 0 < second.at - first.at <= 10
                and 0 <= now - first.at <= 30):
            return "bridge_route_unreachable"
    return "unknown"


def choose_transport(samples: list[BridgeSample], now: float, *, recovering: bool = False):
    """Only authenticated, recent bridge facts are sufficient to simulate dispatch."""
    def fresh(sample):
        return (sample.authenticated is True and sample.exact_origin is True
                and math.isfinite(sample.at) and 0 <= now - sample.at <= 30)

    if not samples or not math.isfinite(now) or not fresh(samples[-1]):
        return None
    latest = samples[-1]
    if latest.state == "unavailable":
        return Transport.SLACK
    if latest.state != "ready":
        return None
    if recovering and (len(samples) < 2 or not fresh(samples[-2])
                       or samples[-2].state != "ready" or latest.at - samples[-2].at < 15):
        return None
    return Transport.IMESSAGE


@dataclass(frozen=True)
class SlackBinding:
    workspace: str = "fixture-workspace"
    bot: str = "fixture-fallback-bot"
    channel: str = "fixture-channel"
    token_type: str = "bot"
    scopes: frozenset = frozenset({"chat:write"})
    member: bool = True
    active: bool = True
    audience: str = "fixture-only"
    content_class: str = "synthetic"
    identity_verified: bool = True
    revoked: bool = False
    expires_at: float | None = None

    def valid(self, now: float = 0):
        return (self.workspace == "fixture-workspace" and self.bot == "fixture-fallback-bot"
                and self.channel == "fixture-channel" and self.token_type == "bot"
                and self.scopes == frozenset({"chat:write"}) and self.member is True
                and self.active is True and self.identity_verified is True and self.revoked is False
                and self.audience == "fixture-only" and self.content_class == "synthetic"
                and (self.expires_at is None or (math.isfinite(self.expires_at) and now < self.expires_at)))


@dataclass(frozen=True)
class Claim:
    request_id: str
    lane: str
    transport: Transport
    destination: str


class FixtureRouter:
    """Persist metadata only. The injected callable gets a claim, never a message or bearer."""
    def __init__(self, directory: Path):
        directory = Path(directory)
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Fixture directory must be owner-only")
        self.directory = directory

    @staticmethod
    def _id(value):
        if not isinstance(value, str) or str(uuid.UUID(value)) != value:
            raise ValueError("Expected canonical fixture UUID")
        return value

    @staticmethod
    def _claim(request_id, transport):
        if transport is Transport.SLACK:
            return Claim(request_id, "linux", transport, "fixture-channel")
        return Claim(request_id, "mac", transport, "fixture-imessage")

    def status(self, request_id):
        path = self.directory / (self._id(request_id) + ".json")
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, "r", encoding="utf-8") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError("Unsafe fixture receipt")
            record = json.loads(stream.read(1024))
        claim = self._claim(request_id, Transport(record["transport"]))
        if record != {**claim.__dict__, "state": "dispatch_started"}:
            raise ValueError("Invalid fixture receipt")
        return claim

    def dispatch(self, request_id, samples, now, binding: SlackBinding,
                 send_synthetic: Callable[[Claim], None], *, eligible: bool, fixture: bool = True,
                 recovering: bool = False):
        if fixture is not True or eligible is not True:
            return None
        request_id = self._id(request_id)
        lock = self.directory / ".claim.lock"
        fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError("Unsafe fixture lock")
            fcntl.flock(stream, fcntl.LOCK_EX)
            existing = self.status(request_id)
            if existing is not None:
                return existing
            transport = choose_transport(samples, now, recovering=recovering)
            if transport is None or (transport is Transport.SLACK and not binding.valid(now)):
                return None
            claim = self._claim(request_id, transport)
            with tempfile.NamedTemporaryFile(dir=self.directory, mode="w", encoding="utf-8", delete=False) as tmp:
                temporary = Path(tmp.name)
                try:
                    json.dump({**claim.__dict__, "state": "dispatch_started"}, tmp)
                    tmp.flush()
                    os.fsync(tmp.fileno())
                    os.replace(temporary, self.directory / (request_id + ".json"))
                    directory = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
                    try:
                        os.fsync(directory)
                    finally:
                        os.close(directory)
                finally:
                    temporary.unlink(missing_ok=True)
        try:
            send_synthetic(claim)
        except OSError:
            # The durable receipt pins this unresolved attempt to its original destination.
            pass
        return claim
