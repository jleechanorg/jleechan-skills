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
- `health` is process and routing proof, not engine, login or quota proof.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

try:
    from .mairon_headless import HEALTH_KEYS, UsageError, approved_origin
except ImportError:
    from mairon_headless import HEALTH_KEYS, UsageError, approved_origin

MAC, LINUX = "mac", "linux"
PORTABLE = "either"
SUPPORTED_PROTOCOLS = frozenset({1})
FRESH_SECONDS = 30
ATTEMPT_GAP_SECONDS = 10
PROBE_TIMEOUT = 3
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


def choose(work, routes, checks, now, bound=None):
    """Choose one lane for `work` before its first dispatch.

    `checks` maps lane to its classified health history, oldest first. `bound`
    is an existing binding (anything with `lane` and `origin`); when present the
    request keeps that lane and nothing is re-evaluated.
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
    if mac_ready:
        return decide(MAC, "mac_preferred")
    if mac_status != "unreachable":
        return decide(None, mac_why)
    linux_ready, linux_why = _ready(LINUX, work, routes, checks, now)
    if not linux_ready:
        return decide(None, linux_why)
    return decide(LINUX, "linux_fallback:mac_unreachable", fallback=True)
