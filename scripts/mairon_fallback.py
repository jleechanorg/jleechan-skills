#!/usr/bin/env python3
"""Caller-side Linux fallback policy for the Mairon chat orchestrator.

The policy is pure: it classifies typed `health` outcomes (see
`mairon_headless.probe`) and chooses one host for a request before its first
dispatch. It opens no connection, sends nothing and retries nothing.

Rules:
- Linux is chosen for new work only when the work is explicitly portable
  ("either"), the Mac route has failed two bounded availability checks
  (timeout, DNS, connect, 502/503/504, at most 10 seconds apart, the latest
  at most 30 seconds old), and Linux has a fresh compatible health result
  with the declared capabilities (and pinned revision, if any).
- Authentication, TLS, redirect, wrong lane/identity/mode, protocol or schema
  problems fail closed: nothing is chosen, even if Linux is healthy.
- Explicit Mac, unknown and device-bound work stays on Mac. Explicit Linux
  work is independent of Mac health.
- A request that is already bound keeps its first lane whatever the health.
- Failback (`Failback`): once in fallback, Mac is preferred again for new
  portable work only after an unbroken run of compatible Mac health successes
  whose first and latest are at least 15 seconds apart, the latest at most
  30 seconds old. Any Mac failure resets the run. Until then portable work
  stays on Linux. Bound requests never move, and nothing is replayed.
- `health` is process and routing proof, not engine, login or quota proof.

Binding (`BindingStore`, `Dispatcher`): before the first send the caller
atomically persists the request UUID, chosen lane and origin and a
dispatch-started marker in its own owner-only store. From then on the request
is sent at most once, only to that lane, and later read only with `status`
on that exact route. A lost reply, crash, busy answer or later 404 leaves it
uncertain on its first lane; it never moves to the other host. Resolving it
is an owner decision. The store keeps routing metadata only: no message
body, reply or bearer. There is no cross-host shared ledger.

Only loopback fixture origins are ever sent to. For a live route the
selection is advisory: nothing is claimed or sent. The dispatcher has no
network code of its own; the transport and prober are injected.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import secrets
import stat
import threading
import uuid
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

try:
    from .mairon_headless import HEALTH_KEYS, HEALTH_PROBE_TIMEOUT, UsageError, approved_origin
except ImportError:
    from mairon_headless import HEALTH_KEYS, HEALTH_PROBE_TIMEOUT, UsageError, approved_origin

MAC, LINUX = "mac", "linux"
PORTABLE = "either"
SUPPORTED_PROTOCOLS = frozenset({1})
FRESH_SECONDS = 30
ATTEMPT_GAP_SECONDS = 10
RECOVERY_GAP_SECONDS = 15
PROBE_TIMEOUT = HEALTH_PROBE_TIMEOUT
AVAILABILITY_ERRORS = frozenset({"timeout", "dns", "connect"})
AVAILABILITY_STATUSES = frozenset({502, 503, 504})

REACHABLE, UNAVAILABLE, REJECTED = "reachable", "unavailable", "rejected"


@dataclass(frozen=True)
class Route:
    """One configured host route. `bearer_ref` names a credential; never a value."""

    lane: str
    origin: str
    bearer_ref: str
    mode: str = "service"
    capabilities: frozenset = field(default_factory=frozenset)


@dataclass(frozen=True)
class Work:
    """A request to place. `target` is mac, linux or either; anything else is pinned to Mac."""

    request_id: str
    target: str = "unknown"
    capabilities: frozenset = field(default_factory=frozenset)
    revision: str | None = None


@dataclass(frozen=True)
class Check:
    """One classified health observation of one lane at caller time `at`."""

    lane: str
    at: float
    kind: str
    reason: str
    revision: str = "unknown"


@dataclass(frozen=True)
class Decision:
    request_id: str
    lane: str | None
    origin: str | None
    reason: str
    fallback: bool = False

    def receipt(self):
        return {
            "request_id": self.request_id, "lane": self.lane, "origin": self.origin,
            "reason": self.reason, "fallback": self.fallback,
        }


def _verified(route):
    try:
        return approved_origin(route.origin) == route.origin
    except UsageError:
        return False


def assess(route, outcome, at):
    """Classify one typed health outcome for `route`: reachable, unavailable or rejected."""

    def check(kind, reason, revision="unknown"):
        return Check(route.lane, at, kind, reason, revision)

    if not _verified(route):
        return check(REJECTED, "origin_not_verified")
    if outcome.origin != route.origin:
        return check(REJECTED, "origin_mismatch")
    if outcome.lane != route.lane:
        return check(REJECTED, "lane_mismatch")
    if outcome.error is not None:
        if outcome.error in AVAILABILITY_ERRORS:
            return check(UNAVAILABLE, outcome.error)
        return check(REJECTED, "tls" if outcome.error == "tls" else "transport_" + outcome.error)
    status = outcome.http_status
    if status in AVAILABILITY_STATUSES:
        return check(UNAVAILABLE, f"http_{status}")
    if isinstance(status, int) and 300 <= status < 400:
        return check(REJECTED, "redirect")
    if status in (401, 403):
        return check(REJECTED, f"auth_{status}")
    if status == 409:
        return check(REJECTED, "wrong_lane")
    if status != 200:
        return check(REJECTED, f"unexpected_status_{status}")
    value = outcome.health
    if not isinstance(value, dict) or set(value) != HEALTH_KEYS or value["ok"] is not True:
        return check(REJECTED, "schema")
    if value["lane"] != route.lane:
        return check(REJECTED, "wrong_lane")
    if value["protocol"] not in SUPPORTED_PROTOCOLS or isinstance(value["protocol"], bool):
        return check(REJECTED, "protocol")
    if value["mode"] != route.mode:
        return check(REJECTED, "mode")
    revision = value["revision"] if isinstance(value["revision"], str) else "unknown"
    return check(REACHABLE, "health_ok", revision)


def lane_status(checks, now):
    """reachable, degraded, unreachable, rejected or unknown (no fresh check)."""
    if not checks:
        return "unknown"
    latest = checks[-1]
    if not 0 <= now - latest.at <= FRESH_SECONDS:
        return "unknown"
    if latest.kind == REACHABLE:
        return "reachable"
    if latest.kind == REJECTED:
        return "rejected"
    if len(checks) >= 2:
        previous = checks[-2]
        if previous.kind == UNAVAILABLE and 0 <= latest.at - previous.at <= ATTEMPT_GAP_SECONDS:
            return "unreachable"
    return "degraded"


def _latest_reason(checks):
    return checks[-1].reason if checks else "none"


def _eligible(work, route, checks):
    """None if `route` satisfies the work's declared needs, else the reason."""
    missing = set(work.capabilities) - set(route.capabilities)
    if missing:
        return "ineligible:capabilities"
    if work.revision is not None:
        revision = checks[-1].revision if checks else "unknown"
        if revision == "unknown" or revision != work.revision:
            return "ineligible:revision"
    return None


def _ready(lane, work, routes, checks, now):
    """(True, None) if `lane` may take the work now, else (False, reason)."""
    route = routes.get(lane)
    if route is None:
        return False, f"{lane}_unconfigured"
    lane_checks = checks.get(lane, [])
    status = lane_status(lane_checks, now)
    if status == "rejected":
        return False, f"{lane}_rejected:{_latest_reason(lane_checks)}"
    if status != "reachable":
        return False, f"{lane}_{status}"
    problem = _eligible(work, route, lane_checks)
    if problem:
        return False, f"{lane}_{problem}"
    return True, None


def _misconfigured(routes):
    for lane, route in routes.items():
        if route.lane != lane:
            return "misconfigured:route_lane"
    mac, linux = routes.get(MAC), routes.get(LINUX)
    if mac and linux and (mac.origin == linux.origin or mac.bearer_ref == linux.bearer_ref):
        return "misconfigured:shared_route"
    return None


class Failback:
    """Caller-local failback hysteresis, fed by the caller's own Mac probes."""

    def __init__(self, active=False):
        self.active = bool(active)
        self._first = self._latest = None

    def enter(self):
        self.active = True
        self._first = self._latest = None

    def leave(self):
        self.active = False
        self._first = self._latest = None

    def observe(self, check):
        if check.lane != MAC:
            return
        if check.kind == REACHABLE and (self._latest is None or check.at >= self._latest):
            self._first = check.at if self._first is None else self._first
            self._latest = check.at
        else:
            self._first = self._latest = None

    def recovered(self, now):
        return (
            self._first is not None
            and self._latest - self._first >= RECOVERY_GAP_SECONDS
            and 0 <= now - self._latest <= FRESH_SECONDS
        )


def choose(work, routes, checks, now, bound=None, failback=None):
    """Choose one lane for `work` before its first dispatch.

    `checks` maps lane to its classified health history, oldest first. `bound`
    is an existing binding (anything with `lane` and `origin`); when present the
    request keeps that lane and nothing is re-evaluated. `failback` is the
    caller's `Failback` state, if it keeps one.
    """
    identifier = str(uuid.UUID(work.request_id))
    if identifier != work.request_id:
        raise ValueError("request id must be a canonical UUID")

    def decide(lane, reason, fallback=False):
        origin = routes[lane].origin if lane else None
        return Decision(identifier, lane, origin, reason, fallback)

    if bound is not None:
        return Decision(identifier, bound.lane, bound.origin, "bound_to_first_lane")
    problem = _misconfigured(routes)
    if problem:
        return decide(None, problem)
    if work.target == LINUX:
        ready, why = _ready(LINUX, work, routes, checks, now)
        return decide(LINUX, "explicit_linux") if ready else decide(None, why)
    if work.target != PORTABLE:
        ready, why = _ready(MAC, work, routes, checks, now)
        reason = "explicit_mac" if work.target == MAC else "pinned_mac"
        return decide(MAC, reason) if ready else decide(None, why)

    mac_ready, mac_why = _ready(MAC, work, routes, checks, now)
    mac_status = lane_status(checks.get(MAC, []), now)
    if MAC not in routes or mac_status == "rejected":
        return decide(None, mac_why)
    in_fallback = failback is not None and failback.active
    recovering = in_fallback and not failback.recovered(now)
    if mac_ready and not recovering:
        return decide(MAC, "mac_recovered" if in_fallback else "mac_preferred")
    if mac_status != "unreachable" and not recovering:
        return decide(None, mac_why)
    linux_ready, linux_why = _ready(LINUX, work, routes, checks, now)
    if not linux_ready:
        return decide(None, linux_why)
    why = "mac_unreachable" if mac_status == "unreachable" else "mac_recovering"
    return decide(LINUX, f"linux_fallback:{why}", fallback=True)


# Binding a request to one host before the first send ------------------------

FIXTURE_ORIGIN = re.compile(r"http://127\.0\.0\.1:[0-9]{1,5}")
# Answers the orchestrator gives before it records a turn.
DEFINITE_REFUSALS = frozenset({400, 401, 403, 409, 422})
REMOTE_STATE = re.compile(r"[a-z_]{1,32}")
HISTORY = 8
BINDING_FIELDS = (
    "request_id", "lane", "origin", "state", "reason", "fallback",
    "claimed_at", "updated_at", "http_status", "remote_state",
)


class StoreError(Exception):
    pass


@dataclass(frozen=True)
class Binding:
    """Routing metadata for one request. No body, reply or credential."""

    request_id: str
    lane: str
    origin: str
    state: str
    reason: str
    fallback: bool
    claimed_at: float
    updated_at: float
    http_status: int | None = None
    remote_state: str | None = None


def _canonical(identifier):
    if not isinstance(identifier, str) or str(uuid.UUID(identifier)) != identifier:
        raise ValueError("request id must be a canonical UUID")
    return identifier


class BindingStore:
    """The caller's own owner-only request store, one JSON file per request UUID.

    `claim` is an atomic exclusive create (write, fsync, then hard-link into
    place), so exactly one claim per UUID wins, across threads and processes.
    """

    def __init__(self, directory):
        directory = Path(directory)
        if directory.is_symlink():
            raise StoreError("request store is unsafe")
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = directory.stat()
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise StoreError("request store must be owner-only")
        self.directory = directory

    def _path(self, identifier):
        return self.directory / f"{_canonical(identifier)}.json"

    def _write_temporary(self, record):
        temporary = self.directory / f".{record['request_id']}.{os.getpid()}.{secrets.token_hex(6)}.tmp"
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(record, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        return temporary

    def _sync_directory(self):
        descriptor = os.open(self.directory, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    @contextlib.contextmanager
    def _locked(self):
        descriptor = os.open(self.directory / ".lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            os.close(descriptor)

    def failback_active(self):
        try:
            value = json.loads((self.directory / "routing.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            return False
        return value.get("failback_active") is True

    def set_failback(self, active):
        with self._locked():
            record = {"request_id": "routing", "failback_active": bool(active)}
            os.replace(self._write_temporary(record), self.directory / "routing.json")
            self._sync_directory()

    def get(self, identifier):
        path = self._path(identifier)
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        return Binding(**{key: record.get(key) for key in BINDING_FIELDS})

    def claim(self, identifier, lane, origin, reason, fallback, at):
        """Persist the dispatch-started claim. Returns (binding, created)."""
        binding = Binding(_canonical(identifier), lane, origin, "dispatch_started", reason,
                          bool(fallback), at, at)
        temporary = self._write_temporary(asdict(binding))
        try:
            os.link(temporary, self._path(identifier))
        except FileExistsError:
            return self.get(identifier), False
        finally:
            os.unlink(temporary)
        self._sync_directory()
        return binding, True

    def update(self, identifier, at, **changes):
        unknown = set(changes) - {"state", "reason", "http_status", "remote_state"}
        if unknown:
            raise ValueError("lane, origin and claim are immutable")
        with self._locked():
            binding = self.get(identifier)
            if binding is None:
                raise StoreError("request has no claim")
            binding = replace(binding, updated_at=at, **changes)
            os.replace(self._write_temporary(asdict(binding)), self._path(identifier))
            self._sync_directory()
        return binding


class Dispatcher:
    """One caller's dispatch owner: probe, choose, claim, send once, reconcile.

    `transport(route, body)` returns (HTTP status, decoded JSON) or raises
    OSError; `prober(route)` returns a typed health outcome. Both are injected.
    """

    def __init__(self, routes, store, transport, prober, clock):
        self.routes = dict(routes)
        self.store = store
        self.transport = transport
        self.prober = prober
        self.clock = clock
        self.checks = {lane: [] for lane in self.routes}
        self.failback = Failback(active=store.failback_active())
        self._lock = threading.Lock()

    def probe(self, lane):
        route = self.routes[lane]
        outcome = self.prober(route)
        with self._lock:
            check = assess(route, outcome, self.clock())
            history = self.checks.setdefault(lane, [])
            history.append(check)
            del history[:-HISTORY]
            self.failback.observe(check)
        return check

    def decide(self, work):
        with self._lock:
            checks = {lane: list(history) for lane, history in self.checks.items()}
        return choose(
            work, self.routes, checks, self.clock(),
            bound=self.store.get(work.request_id), failback=self.failback,
        )

    @staticmethod
    def _receipt(binding, reason=None, sent=False):
        return {
            "request_id": binding.request_id, "lane": binding.lane, "origin": binding.origin,
            "reason": reason or binding.reason, "fallback": binding.fallback,
            "state": binding.state, "remote_state": binding.remote_state,
            "http_status": binding.http_status, "sent": sent,
        }

    @staticmethod
    def _not_dispatched(decision, reason=None):
        return {
            **decision.receipt(), "reason": reason or decision.reason, "state": "not_dispatched",
            "remote_state": None, "http_status": None, "sent": False,
        }

    def dispatch(self, work, text):
        """Send `work` at most once, to one lane. Returns a routing receipt."""
        decision = self.decide(work)
        if decision.reason == "bound_to_first_lane":
            return self._receipt(self.store.get(work.request_id), decision.reason)
        if decision.lane is None:
            return self._not_dispatched(decision)
        route = self.routes[decision.lane]
        if not FIXTURE_ORIGIN.fullmatch(route.origin):
            return self._not_dispatched(
                decision, decision.reason + ";advisory_only:live_dispatch_disabled"
            )
        binding, created = self.store.claim(
            decision.request_id, decision.lane, route.origin, decision.reason,
            decision.fallback, self.clock(),
        )
        if not created:
            return self._receipt(binding, "bound_to_first_lane")
        with self._lock:
            if decision.fallback and not self.failback.active:
                self.failback.enter()
                self.store.set_failback(True)
            elif decision.reason == "mac_recovered" and self.failback.active:
                self.failback.leave()
                self.store.set_failback(False)
        body = {"op": "send", "lane": binding.lane, "id": binding.request_id, "text": text}
        try:
            status, value = self.transport(route, body)
        except OSError:
            binding = self.store.update(
                binding.request_id, self.clock(), state="uncertain",
                reason=binding.reason + ";no_response",
            )
            return self._receipt(binding, sent=True)
        remote = None
        if (
            status == 200 and isinstance(value, dict)
            and value.get("id") == binding.request_id and value.get("lane") == binding.lane
        ):
            state = "accepted"
            remote = value.get("state")
        elif status in DEFINITE_REFUSALS:
            state = "not_accepted"
        else:
            state = "uncertain"
        if not (isinstance(remote, str) and REMOTE_STATE.fullmatch(remote)):
            remote = None
        binding = self.store.update(
            binding.request_id, self.clock(), state=state, http_status=status, remote_state=remote,
        )
        return self._receipt(binding, sent=True)

    def reconcile(self, request_id):
        """Read a bound request with `status` on its first lane only. Never sends."""
        binding = self.store.get(request_id)
        if binding is None:
            return {"request_id": request_id, "lane": None, "state": "unknown",
                    "reason": "no_binding", "sent": False}
        route = self.routes.get(binding.lane)
        if route is None or route.origin != binding.origin:
            return self._receipt(binding, "route_changed:owner_decision_required")
        if not FIXTURE_ORIGIN.fullmatch(route.origin):
            return self._receipt(binding, "advisory_only:live_dispatch_disabled")
        body = {"op": "status", "lane": binding.lane, "id": binding.request_id}
        try:
            status, value = self.transport(route, body)
        except OSError:
            return self._receipt(binding, "first_lane_unreachable")
        now = self.clock()
        if (
            status == 200 and isinstance(value, dict)
            and value.get("id") == binding.request_id and value.get("lane") == binding.lane
        ):
            remote = value.get("state")
            remote = remote if isinstance(remote, str) and REMOTE_STATE.fullmatch(remote) else None
            binding = self.store.update(
                binding.request_id, now, state="accepted", http_status=status,
                remote_state=remote, reason="confirmed_on_first_lane",
            )
        elif status == 404 and binding.state != "accepted":
            binding = self.store.update(
                binding.request_id, now, state="uncertain", http_status=status,
                reason="remote_not_found:owner_decision_required",
            )
        else:
            binding = self.store.update(
                binding.request_id, now, http_status=status, reason="status_unconfirmed",
            )
        return self._receipt(binding)
