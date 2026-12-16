#!/usr/bin/env python3
"""Run a disposable Mairon smoke test. No live listener or engine is used."""

import argparse
from contextlib import contextmanager
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import multiprocessing
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time
import uuid

if __package__:
    from .mairon_orchestrator import Orchestrator, create_handler
else:
    from mairon_orchestrator import Orchestrator, create_handler

LANE = "fixture"
PROMPT = "synthetic smoke prompt"
REPLY = "synthetic smoke reply"
START_TIMEOUT = 5
REPLY_TIMEOUT = 5
HTTP_TIMEOUT = 0.5
STOP_TIMEOUT = 3


def _serve_fixture(root, endpoint, stop):
    def fake_engine(command, **kwargs):
        if command[1] != "exec" or kwargs.get("input") != PROMPT:
            raise ValueError("unexpected call to the fixture engine")
        with (root / "calls").open("a", encoding="utf-8") as calls:
            calls.write("exec\n")
        Path(command[command.index("-o") + 1]).write_text(REPLY, encoding="utf-8")
        frame = {"type": "thread.started", "thread_id": str(uuid.uuid4())}
        return subprocess.CompletedProcess(command, 0, json.dumps(frame), "")

    with endpoint, ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as server:
        service = Orchestrator(
            root / "bearer", LANE, root, sys.executable, fake_engine, claim_listener=True
        )
        server.RequestHandlerClass = create_handler(service, mode="fixture")
        server.timeout = 0.1
        endpoint.send(server.server_port)
        while not stop.is_set():
            server.handle_request()


@contextmanager
def _listener(root):
    ctx = multiprocessing.get_context("spawn")
    ready, endpoint = ctx.Pipe(duplex=False)
    stop = ctx.Event()
    child = ctx.Process(target=_serve_fixture, args=(root, endpoint, stop))
    with ready, endpoint:
        child.start()
        endpoint.close()
        try:
            if not ready.poll(START_TIMEOUT):
                raise RuntimeError("fixture listener startup timed out")
            try:
                port = ready.recv()
            except EOFError as exc:
                raise RuntimeError("fixture listener exited before startup") from exc
            yield port
        finally:
            stop.set()
            child.join(STOP_TIMEOUT)
            forced = child.is_alive()
            if forced:
                child.kill()
                child.join(STOP_TIMEOUT)
            if child.is_alive():
                raise RuntimeError("fixture listener still alive after forced shutdown")
            try:
                if forced:
                    raise RuntimeError("fixture listener did not shut down cleanly")
                if child.exitcode != 0:
                    raise RuntimeError(f"fixture listener exited {child.exitcode}")
            finally:
                child.close()


def _post(port, bearer, op, *, authenticated=True, **fields):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=HTTP_TIMEOUT)
    headers = {"Content-Type": "application/json"}
    if authenticated:
        headers["Authorization"] = f"Bearer {bearer}"
    try:
        body = json.dumps({"op": op, "lane": LANE, **fields})
        connection.request("POST", "/v1/chat", body, headers)
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def _wait_for_reply(status_request, *, timeout=REPLY_TIMEOUT):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        code, data = status_request()
        if (code, data.get("state")) == (200, "replied"):
            return data
        if (code, data.get("state")) != (200, "pending"):
            raise RuntimeError("unexpected fixture status while waiting for the reply")
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(0.025, remaining))
    raise RuntimeError("fixture reply polling timed out")


def _require(condition, failure):
    if not condition:
        raise RuntimeError(failure)


def fixture_smoke():
    with tempfile.TemporaryDirectory(prefix="mairon-fixture-smoke-") as temp:
        root = Path(temp)
        bearer = secrets.token_urlsafe(32)  # Disposable, valid only inside this fixture.
        fd = os.open(root / "bearer", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(bearer)
        turn, unknown = str(uuid.uuid4()), str(uuid.uuid4())
        payload = {"id": turn, "text": PROMPT}

        with _listener(root) as port:
            _require(_post(port, bearer, "health", authenticated=False)[0] == 401,
                     "unauthenticated health was not rejected")
            code, health = _post(port, bearer, "health")
            _require(code == 200 and health.get("ok") is True and health.get("lane") == LANE,
                     "fixture health check failed")
            _require(_post(port, bearer, "status", id=unknown)[0] == 404,
                     "unknown ID was not rejected")
            for attempt in ("initial", "duplicate"):
                _require(_post(port, bearer, "send", **payload)[0] == 200,
                         f"{attempt} send failed")
            reply = _wait_for_reply(lambda: _post(port, bearer, "status", id=turn))
            _require(reply.get("reply") == REPLY and reply.get("id") == turn,
                     "fixture reply was not the expected synthetic result")
            _require(_post(port, bearer, "send", id=turn, text="different")[0] == 400,
                     "changed payload was not rejected")

        with _listener(root) as port:
            _require(_post(port, bearer, "status", id=turn) == (200, reply),
                     "reply did not survive restart")
            _require(_post(port, bearer, "send", **payload) == (200, reply),
                     "duplicate did not resolve to the saved reply after restart")

        calls = (root / "calls").read_text(encoding="utf-8").splitlines()
        _require(calls == ["exec"], "fixture engine did not execute exactly once")
        return {
            "ok": True,
            "fixture_only": True,
            "fake_executions": len(calls),
            "unknown_id_status": 404,
            "changed_payload_status": 400,
            "restart_replayed": False,
            "children_stopped": 2,
        }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture-smoke", action="store_true", required=True)
    parser.parse_args(argv)
    try:
        print(json.dumps(fixture_smoke(), sort_keys=True))
    except (OSError, ValueError, RuntimeError, http.client.HTTPException) as exc:
        parser.exit(1, f"fixture smoke failed: {exc}\n")


if __name__ == "__main__":
    main()
