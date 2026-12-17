#!/usr/bin/env python3
"""Headless Mairon orchestrator client.

fixture-smoke  Start an owned orchestrator child on an OS-picked loopback port,
               in disposable state, serving the real /v1/chat handler with a
               deterministic stub engine; run health, ping, send, a bounded
               poll, idempotency and conflict checks, then restart it and read
               the turn back. No live engine, provider or network.
health         One authenticated `health` request to an approved origin. It
               sends nothing else, follows no redirect and never retries.
fallback-smoke Start a Mac and a Linux fixture child (disjoint bearers, ledgers
               and OS-picked loopback ports) and drive the caller-side Linux
               fallback policy through them: Mac-preferred dispatch, fail-closed
               auth, a dropped Mac reply, two-failure fallback for portable work
               only, caller and Mac restarts and failback hysteresis. The policy
               clock is simulated; every request is real loopback HTTP.

Each prints a redacted JSON receipt on stdout. The bearer is never printed.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import secrets
import signal
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import NamedTuple

LANES = ("mac", "linux")
REQUEST_TIMEOUT = 5
HEALTH_PROBE_TIMEOUT = 3
START_TIMEOUT = 15
POLL_TIMEOUT = 10
STOP_TIMEOUT = 5
FIXTURE_TEXT = "headless fixture ping"
FIXTURE_THREAD = "f1f1f1f1-f1f1-4f1f-8f1f-f1f1f1f1f1f1"
HEALTH_KEYS = {"ok", "lane", "protocol", "revision", "mode"}
# A Tailscale MagicDNS name: <machine>.<tailnet>.ts.net.
TAILNET_HOST = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.){2,}ts\.net$")


class UsageError(Exception):
    pass


def fixture_reply(lane, text):
    return f"fixture reply ({lane}): {text}"


def approved_origin(value):
    """Return the origin if it is an approved health target, else raise UsageError.

    Approved: https to a Tailscale MagicDNS host, or plain http to 127.0.0.1 with
    an explicit port (a loopback receipt taken on the host itself). No user info,
    path, query or fragment.
    """
    try:
        parts = urllib.parse.urlsplit(value)
        port = parts.port
    except ValueError:
        parts, port = None, None
    if (
        parts is None
        or parts.username is not None
        or parts.password is not None
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or "#" in value
        or "?" in value
        or not parts.hostname
    ):
        raise UsageError("origin is not approved")
    host = parts.hostname
    if parts.scheme == "https" and TAILNET_HOST.fullmatch(host):
        return f"https://{host}" + (f":{port}" if port else "")
    if parts.scheme == "http" and host == "127.0.0.1" and port:
        return f"http://127.0.0.1:{port}"
    raise UsageError("origin is not approved")


def read_bearer(path):
    path = Path(path)
    try:
        if path.is_symlink():
            raise UsageError("bearer file is unsafe")
        info = path.stat()
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise UsageError("bearer file must be owner-only")
        value = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise UsageError("bearer file is unavailable") from exc
    if len(value) < 32 or not value.isascii() or any(c.isspace() for c in value):
        raise UsageError("bearer file is invalid")
    return value


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def _opener():
    # Direct connection only (no proxy), default TLS verification, no redirects.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def post(opener, origin, bearer, body, timeout=REQUEST_TIMEOUT):
    """One request. Returns (status, decoded JSON or None)."""
    request = urllib.request.Request(
        origin + "/v1/chat",
        data=json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + bearer, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with opener.open(request, timeout=timeout) as response:
            status, raw = response.status, response.read(65536)
    except urllib.error.HTTPError as error:
        with error:
            status, raw = error.code, error.read(65536)
    try:
        return status, json.loads(raw)
    except (ValueError, UnicodeError):
        return status, None


class HealthOutcome(NamedTuple):
    """Typed result of one authenticated health request (no bearer, no body).

    `result` is the receipt classification below. `error` names a transport
    failure with no usable HTTP response: timeout, dns, connect, tls or
    protocol (a malformed answer).
    """

    lane: str
    origin: str
    result: str
    http_status: int | None
    error: str | None
    health: dict | None


def _transport_error(exc):
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(reason, (TimeoutError, socket.timeout)) or isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(reason, (ssl.SSLError, ssl.CertificateError)):
        return "tls"
    if isinstance(reason, socket.gaierror):
        return "dns"
    return "connect"


def probe(lane, origin, bearer, *, opener=None, timeout=REQUEST_TIMEOUT):
    """One health request to an already validated origin. Never retried."""
    try:
        status, value = post(
            opener or _opener(), origin, bearer, {"op": "health", "lane": lane}, timeout
        )
    except http.client.HTTPException:
        return HealthOutcome(lane, origin, "uncertain", None, "protocol", None)
    except (urllib.error.URLError, OSError) as exc:
        error = _transport_error(exc)
        # Receipt results as before: a read timeout is uncertain, anything else
        # without a response is offline, except a TLS failure, which is refused.
        if error == "tls":
            result = "tls_refused"
        elif isinstance(exc, (TimeoutError, socket.timeout)):
            result = "uncertain"
        else:
            result = "offline"
        return HealthOutcome(lane, origin, result, None, error, None)
    if 300 <= status < 400:
        result = "redirect_refused"
    elif status == 401:
        result = "unauthorized"
    elif status == 409:
        result = "wrong_destination"
    elif status == 503:
        result = "not_ready"
    elif status != 200 or not isinstance(value, dict) or set(value) != HEALTH_KEYS:
        result = "uncertain"
    elif value["lane"] != lane:
        result = "wrong_destination"
    elif value["ok"] is not True:
        result = "uncertain"
    else:
        result = "ok"
    return HealthOutcome(
        lane, origin, result, status, None, value if isinstance(value, dict) else None
    )


def health(lane, origin, bearer_file):
    origin = approved_origin(origin)
    bearer = read_bearer(bearer_file)
    outcome = probe(lane, origin, bearer)
    receipt = {
        "command": "health", "lane": lane, "origin": origin,
        "http_status": outcome.http_status, "result": outcome.result,
    }
    if outcome.result == "ok":
        receipt["health"] = outcome.health
    return receipt


def route_prober(route, timeout=HEALTH_PROBE_TIMEOUT):
    """Typed health for a fallback Route. Unapproved origins or bearers fail closed."""
    try:
        origin = approved_origin(route.origin)
        bearer = read_bearer(route.bearer_ref)
    except UsageError:
        return HealthOutcome(route.lane, route.origin, "refused", None, "unapproved", None)
    return probe(route.lane, origin, bearer, timeout=timeout)


LOOPBACK_ORIGIN = re.compile(r"http://127\.0\.0\.1:[0-9]{1,5}")


def loopback_transport(route, body, timeout=REQUEST_TIMEOUT):
    """Fixture-only send/status transport for the fallback dispatcher.

    Refuses any origin other than an explicit 127.0.0.1 port, so it can never
    reach a live host. Returns (status, decoded JSON or None).
    """
    if not LOOPBACK_ORIGIN.fullmatch(route.origin):
        raise UsageError("fixture transport is loopback only")
    if body.get("op") not in ("send", "status"):
        raise UsageError("fixture transport carries send and status only")
    try:
        return post(_opener(), route.origin, read_bearer(route.bearer_ref), body, timeout)
    except http.client.HTTPException as exc:
        # A malformed answer after a send is as uncertain as no answer.
        raise ConnectionError("malformed HTTP answer") from exc


# Fixture mode -------------------------------------------------------------


def source_revision():
    try:
        value = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parent,
            capture_output=True, text=True, timeout=10, check=False,
            env={"PATH": os.environ.get("PATH", os.defpath)},
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return value if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value) else "unknown"


def _loopback_only():
    """Fail any outbound connection or name lookup that is not loopback."""
    allowed = ("127.0.0.1", "::1")

    def check(address):
        host = address[0] if isinstance(address, tuple) else address
        if host not in allowed:
            raise OSError("fixture refuses non-loopback network access")

    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    original_getaddrinfo = socket.getaddrinfo

    def connect(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6):
            check(address)
        return original_connect(self, address)

    def connect_ex(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6):
            check(address)
        return original_connect_ex(self, address)

    def getaddrinfo(host, *args, **kwargs):
        if host is not None:
            check((host,))
        return original_getaddrinfo(host, *args, **kwargs)

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    socket.getaddrinfo = getaddrinfo


def fixture_serve(lane, root, revision, port=0):
    """Child process: own the disposable ledger and serve the real handler."""
    _loopback_only()
    try:
        from .mairon_orchestrator import Orchestrator, serve
    except ImportError:
        from mairon_orchestrator import Orchestrator, serve
    root = Path(root)
    calls = root / "stub-calls.jsonl"

    def record(kind):
        with open(calls, "a", encoding="utf-8") as stream:
            stream.write(json.dumps({"kind": kind}) + "\n")
            stream.flush()
            os.fsync(stream.fileno())

    def stub(command, **kwargs):
        args = list(command[1:])
        if args[:2] == ["login", "status"]:
            record("login")
            return subprocess.CompletedProcess(command, 0, "", "")
        if args[:2] == ["exec", "--help"]:
            record("help")
            return subprocess.CompletedProcess(command, 0, "", "")
        if args[:1] == ["exec"] and "-o" in args:
            record("turn")
            output = Path(args[args.index("-o") + 1])
            output.write_text(fixture_reply(lane, kwargs.get("input") or ""), encoding="utf-8")
            frame = json.dumps({"type": "thread.started", "thread_id": FIXTURE_THREAD})
            return subprocess.CompletedProcess(command, 0, frame + "\n", "")
        record("refused")
        raise OSError("fixture stub refuses an unexpected command")

    def ready(server):
        temporary = root / ".port"
        temporary.write_text(str(server.server_address[1]), encoding="utf-8")
        os.replace(temporary, root / "port")

    def stop(*_args):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    serve(
        root / "bearer",
        port,
        lambda: Orchestrator(
            root / "bearer", lane, root / "checkout", root / "stub-engine", stub,
            mode="fixture", revision=revision,
        ),
        ready,
    )


class FixtureFailure(Exception):
    pass


class FixtureSession:
    def __init__(self, lane):
        self.lane = lane
        self.revision = source_revision()
        self.temporary = tempfile.TemporaryDirectory(prefix="mairon-headless-")
        self.root = Path(self.temporary.name)
        os.chmod(self.root, 0o700)
        (self.root / "checkout").mkdir(mode=0o700)
        self.bearer = secrets.token_urlsafe(32)
        bearer = self.root / "bearer"
        bearer.write_text(self.bearer + "\n", encoding="utf-8")
        bearer.chmod(0o600)
        # Present only so the orchestrator's executable check passes; the
        # injected stub runs instead and this file is never executed.
        engine = self.root / "stub-engine"
        engine.write_text("#!/bin/sh\nexit 97\n", encoding="utf-8")
        engine.chmod(0o700)
        self.child = None
        self.children = []
        self.origin = None
        self.opener = _opener()
        self.steps = []

    def start(self, port=0):
        port_file = self.root / "port"
        try:
            port_file.unlink()
        except FileNotFoundError:
            pass
        with open(self.root / "child.log", "ab") as log:
            self.child = subprocess.Popen(
                [sys.executable, "-E", "-s", str(Path(__file__).resolve()), "_fixture-serve",
                 "--lane", self.lane, "--root", str(self.root), "--revision", self.revision,
                 "--port", str(port)],
                env={"PATH": os.environ.get("PATH", os.defpath), "HOME": str(self.root)},
                stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            )
        self.children.append(self.child.pid)
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline:
            if self.child.poll() is not None:
                raise FixtureFailure("start")
            if port_file.is_file():
                self.origin = "http://127.0.0.1:" + port_file.read_text(encoding="utf-8").strip()
                return
            time.sleep(0.05)
        raise FixtureFailure("start")

    def stop(self):
        child, self.child = self.child, None
        if child is None:
            return
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(STOP_TIMEOUT)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(STOP_TIMEOUT)

    def call(self, name, body, expect, **check):
        try:
            status, value = post(self.opener, self.origin, self.bearer, body)
        except (urllib.error.URLError, OSError) as exc:
            raise FixtureFailure(name) from exc
        value = value if isinstance(value, dict) else {}
        ok = status == expect and all(value.get(k) == v for k, v in check.items())
        step = {"step": name, "status": status, "ok": ok}
        step.update({k: value[k] for k in ("lane", "mode", "state") if k in value})
        self.steps.append(step)
        if not ok:
            raise FixtureFailure(name)
        return value

    def poll(self, identifier, expected_reply):
        deadline = time.monotonic() + POLL_TIMEOUT
        body = {"op": "status", "lane": self.lane, "id": identifier}
        while time.monotonic() < deadline:
            status, value = post(self.opener, self.origin, self.bearer, body)
            if status != 200 or not isinstance(value, dict):
                break
            if value.get("state") != "pending":
                break
            time.sleep(0.05)
        return self.call("poll", body, 200, state="replied", reply=expected_reply)

    def stub_turn_calls(self):
        path = self.root / "stub-calls.jsonl"
        if not path.is_file():
            return 0
        kinds = [json.loads(line)["kind"] for line in path.read_text().splitlines()]
        if "refused" in kinds:
            raise FixtureFailure("stub")
        return kinds.count("turn")

    def run(self):
        lane = self.lane
        identifier = str(uuid.uuid4())
        reply = fixture_reply(lane, FIXTURE_TEXT)
        send = {"op": "send", "lane": lane, "id": identifier, "text": FIXTURE_TEXT}
        self.start()
        self.call("health", {"op": "health", "lane": lane}, 200, ok=True, lane=lane, mode="fixture")
        self.call("ping", {"op": "ping", "lane": lane}, 200, ok=True)
        self.call("send", send, 200, id=identifier, lane=lane)
        self.poll(identifier, reply)
        self.call("duplicate", send, 200, id=identifier, state="replied", reply=reply)
        self.call("conflict", {**send, "text": FIXTURE_TEXT + " changed"}, 400)
        self.call("unknown", {"op": "status", "lane": lane, "id": str(uuid.uuid4())}, 404)
        self.stop()
        self.start()
        self.call("restart_health", {"op": "health", "lane": lane}, 200, lane=lane)
        self.call(
            "restart_status", {"op": "status", "lane": lane, "id": identifier}, 200,
            state="replied", reply=reply,
        )
        self.stop()
        calls = self.stub_turn_calls()
        if calls != 1:
            raise FixtureFailure("stub")
        return identifier, reply, calls

    def receipt(self):
        receipt = {
            "command": "fixture-smoke", "lane": self.lane, "revision": self.revision,
            "steps": self.steps, "children": self.children,
        }
        try:
            identifier, reply, calls = self.run()
        except FixtureFailure as failure:
            return {**receipt, "result": "failed", "failed_step": str(failure)}
        finally:
            self.stop()
            self.temporary.cleanup()
        return {
            **receipt, "result": "ok", "correlation_id": identifier, "reply": reply,
            "stub_turn_calls": calls,
        }


class SimulatedClock:
    """Policy time for the fallback smoke; advanced explicitly, never slept."""

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FallbackSmoke:
    """Two owned fixture children and one caller using mairon_fallback."""

    def __init__(self):
        try:
            from . import mairon_fallback as fallback
        except ImportError:
            import mairon_fallback as fallback
        self.fb = fallback
        self.clock = SimulatedClock()
        self.sessions = {}
        self.caller_dir = tempfile.TemporaryDirectory(prefix="mairon-fallback-caller-")
        self.root = Path(self.caller_dir.name)
        os.chmod(self.root, 0o700)
        self.requests = []
        self.drop_next_reply = False
        self.probes, self.dispatches, self.reconciles = [], [], []
        self.restarts = {"caller": 0, "mac": 0}
        self.routes = {}

    # Caller-side plumbing: every request is recorded, none leaves loopback.

    def transport(self, route, body, timeout=REQUEST_TIMEOUT):
        self.requests.append((route.lane, body.get("op"), body.get("id")))
        status, value = loopback_transport(route, body, timeout)
        if body.get("op") == "send" and self.drop_next_reply:
            self.drop_next_reply = False
            raise ConnectionResetError("fixture dropped the reply in transit")
        return status, value

    def prober(self, route):
        started = time.monotonic()
        outcome = route_prober(route)
        self.elapsed_ms = round((time.monotonic() - started) * 1000)
        return outcome

    def route(self, lane, bearer=None):
        session = self.sessions[lane]
        return self.fb.Route(
            lane, session.origin, str(bearer or session.root / "bearer"), mode="fixture",
            capabilities=frozenset({"fixture"}),
        )

    def caller(self, routes=None, store="requests"):
        return self.fb.Dispatcher(
            routes or self.routes, self.fb.BindingStore(self.root / store), self.transport,
            self.prober, self.clock,
        )

    def work(self, target="either"):
        return self.fb.Work(str(uuid.uuid4()), target=target, capabilities=frozenset({"fixture"}))

    def probe(self, caller, lane, gap=1.0, label=None):
        check = caller.probe(lane)
        self.probes.append({
            "t": self.clock(), "route": label or lane, "kind": check.kind,
            "reason": check.reason, "elapsed_ms": self.elapsed_ms,
        })
        self.clock.advance(gap)
        return check

    def dispatch(self, caller, step, work, text, lane, reason, sent):
        receipt = caller.dispatch(work, text)
        self.dispatches.append({
            "step": step, "t": self.clock(), "request_id": work.request_id,
            **{k: receipt[k] for k in ("lane", "reason", "fallback", "state", "sent")},
        })
        if (receipt["lane"], receipt["reason"], receipt["sent"]) != (lane, reason, sent):
            raise FixtureFailure(step)
        return receipt

    def reconcile(self, caller, step, work, lane):
        deadline = time.monotonic() + POLL_TIMEOUT
        while True:
            receipt = caller.reconcile(work.request_id)
            if receipt.get("remote_state") == "replied" or time.monotonic() > deadline:
                break
            time.sleep(0.05)
        self.reconciles.append({
            "step": step, "request_id": work.request_id,
            **{k: receipt.get(k) for k in ("lane", "state", "remote_state")},
        })
        if (receipt.get("lane"), receipt.get("remote_state")) != (lane, "replied"):
            raise FixtureFailure(step)

    def settle(self, lane, identifier):
        """Harness check, not caller traffic: wait until the fixture finished a turn."""
        session = self.sessions[lane]
        body = {"op": "status", "lane": lane, "id": identifier}
        deadline = time.monotonic() + POLL_TIMEOUT
        while time.monotonic() < deadline:
            status, value = post(session.opener, session.origin, session.bearer, body)
            if status == 200 and isinstance(value, dict) and value.get("state") != "pending":
                return
            time.sleep(0.05)
        raise FixtureFailure(f"{lane}_settle")

    def run(self):
        for lane in LANES:
            self.sessions[lane] = FixtureSession(lane)
            self.sessions[lane].start()
        self.routes = {lane: self.route(lane) for lane in LANES}
        caller = self.caller()

        # Both healthy: portable work goes to Mac.
        self.probe(caller, "mac")
        self.probe(caller, "linux")
        healthy = self.work()
        self.dispatch(caller, "healthy_portable", healthy, "fixture check a", "mac", "mac_preferred", True)
        self.reconcile(caller, "healthy_on_mac", healthy, "mac")

        # A Mac auth rejection fails closed even though Linux is healthy.
        wrong = self.root / "wrong-bearer"
        wrong.write_text(secrets.token_urlsafe(32) + "\n", encoding="utf-8")
        wrong.chmod(0o600)
        checker = self.caller({"mac": self.route("mac", wrong), "linux": self.routes["linux"]}, "auth-check")
        self.probe(checker, "mac", label="mac_wrong_credential")
        self.probe(checker, "linux")
        self.dispatch(checker, "mac_auth_rejected", self.work(), "fixture check b", None,
                      "mac_rejected:auth_401", False)

        # Mac accepts a send whose reply is lost: it stays uncertain on Mac.
        dropped = self.work()
        self.drop_next_reply = True
        receipt = self.dispatch(caller, "mac_reply_dropped", dropped, "fixture check c", "mac",
                                "mac_preferred;no_response", True)
        if receipt["state"] != "uncertain":
            raise FixtureFailure("mac_reply_dropped")
        self.settle("mac", dropped.request_id)

        # The Mac route becomes unreachable: two bounded failures, fresh Linux.
        mac_port = int(self.sessions["mac"].origin.rsplit(":", 1)[1])
        self.sessions["mac"].stop()
        self.probe(caller, "mac", gap=5.0)
        self.probe(caller, "mac")
        self.probe(caller, "linux")
        moved = self.work()
        self.dispatch(caller, "fallback_portable", moved, "fixture check d", "linux",
                      "linux_fallback:mac_unreachable", True)
        self.dispatch(caller, "pinned_mac_held", self.work("mac"), "fixture check e", None,
                      "mac_unreachable", False)
        self.dispatch(caller, "uncertain_stays_on_mac", dropped, "fixture check c", "mac",
                      "bound_to_first_lane", False)

        # Caller restart: same durable store, no in-memory health.
        caller = self.caller()
        self.restarts["caller"] += 1
        self.probe(caller, "linux")
        self.dispatch(caller, "after_caller_restart", dropped, "fixture check c", "mac",
                      "bound_to_first_lane", False)

        # Mac returns on the same ledger and port: hysteresis before failback.
        self.sessions["mac"].start(mac_port)
        self.restarts["mac"] += 1
        self.probe(caller, "mac")
        self.probe(caller, "linux")
        recovering = self.work()
        self.dispatch(caller, "mac_recovering", recovering, "fixture check f", "linux",
                      "linux_fallback:mac_recovering", True)
        self.clock.advance(15.0)
        self.probe(caller, "mac")
        self.probe(caller, "linux")
        recovered = self.work()
        self.dispatch(caller, "mac_recovered", recovered, "fixture check g", "mac",
                      "mac_recovered", True)
        self.reconcile(caller, "dropped_reply_on_mac", dropped, "mac")
        self.reconcile(caller, "linux_work_after_failback", moved, "linux")
        self.reconcile(caller, "new_work_on_mac", recovered, "mac")
        self.settle("linux", recovering.request_id)
        for session in self.sessions.values():
            session.stop()

        lanes_by_id = {}
        for lane, op, identifier in self.requests:
            if op == "send":
                lanes_by_id.setdefault(identifier, []).append(lane)
        bound = {d["request_id"]: d["lane"] for d in self.dispatches if d["sent"]}
        cross_sends = sum(1 for lanes in lanes_by_id.values() if len(set(lanes)) > 1)
        resends = sum(1 for lanes in lanes_by_id.values() if len(lanes) > 1)
        cross_status = sum(
            1 for lane, op, identifier in self.requests
            if op == "status" and bound.get(identifier) not in (None, lane)
        )
        turns = {lane: session.stub_turn_calls() for lane, session in self.sessions.items()}
        sends = {lane: sum(1 for l, op, _i in self.requests if l == lane and op == "send") for lane in LANES}
        if (cross_sends, resends, cross_status) != (0, 0, 0) or turns != {"mac": 3, "linux": 2}:
            raise FixtureFailure("counts")
        return {
            "stub_turn_calls": turns, "send_requests": sends, "cross_route_sends": cross_sends,
            "repeated_sends": resends, "cross_route_status_reads": cross_status,
        }

    def receipt(self):
        receipt = {
            "command": "fallback-smoke", "revision": source_revision(), "policy_clock": "simulated",
            "probes": self.probes, "dispatches": self.dispatches, "reconciles": self.reconciles,
            "restarts": self.restarts,
        }
        try:
            counts = self.run()
        except FixtureFailure as failure:
            return {**receipt, "result": "failed", "failed_step": str(failure),
                    "children": self._children()}
        finally:
            for session in self.sessions.values():
                session.stop()
                session.temporary.cleanup()
            self.caller_dir.cleanup()
        return {**receipt, **counts, "result": "ok", "children": self._children()}

    def _children(self):
        return [pid for session in self.sessions.values() for pid in session.children]


def parse(argv):
    parser = argparse.ArgumentParser(prog="mairon_headless", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(
        dest="command", required=True, metavar="{fixture-smoke,health,fallback-smoke}"
    )
    smoke = commands.add_parser("fixture-smoke", help="owned loopback fixture run")
    smoke.add_argument("--lane", required=True, choices=LANES)
    commands.add_parser("fallback-smoke", help="owned dual-listener fallback fixture run")
    live = commands.add_parser("health", help="one authenticated health request")
    live.add_argument("--lane", required=True, choices=LANES)
    live.add_argument("--origin", required=True, help="approved origin, no path")
    live.add_argument("--bearer-file", required=True, type=Path, help="owner-only bearer file")
    child = commands.add_parser("_fixture-serve")
    child.add_argument("--lane", required=True, choices=LANES)
    child.add_argument("--root", required=True, type=Path)
    child.add_argument("--revision", required=True)
    child.add_argument("--port", type=int, default=0)
    return parser, parser.parse_args(argv)


def main(argv=None):
    parser, args = parse(argv)
    if args.command == "_fixture-serve":
        fixture_serve(args.lane, args.root, args.revision, args.port)
        return 0
    if args.command == "fixture-smoke":
        receipt = FixtureSession(args.lane).receipt()
    elif args.command == "fallback-smoke":
        receipt = FallbackSmoke().receipt()
    else:
        try:
            receipt = health(args.lane, args.origin, args.bearer_file)
        except UsageError as exc:
            parser.exit(2, f"mairon_headless: {exc}\n")
    print(json.dumps(receipt, sort_keys=True))
    return 0 if receipt["result"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
