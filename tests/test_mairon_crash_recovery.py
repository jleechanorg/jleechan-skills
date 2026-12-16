"""Observe durable queue ordering through the real loopback handler."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import multiprocessing
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

from scripts.mairon_headless import LANE, _post, _wait_for_reply
from scripts.mairon_orchestrator import Orchestrator, create_handler

FINISHED = "completed fixture turn"
INTERRUPTED = "interrupted fixture turn"
QUEUED = "queued fixture turn"


def _snapshot(path, identifier):
    record = json.loads(path.read_text(encoding="utf-8"))["turns"].get(identifier)
    if record is None:
        return None
    return {"state": record["state"], "attempted": record["attempted"]}


def _observe(root, boundary, identifier, snapshot):
    record = json.dumps({"at": boundary, "id": identifier, "disk": snapshot})
    with (root / "observations.jsonl").open("a", encoding="utf-8") as log:
        log.write(record + "\n")


def _serve(root, ids, ready, stopped):
    ids_by_prompt = {prompt: identifier for identifier, prompt in ids.items()}
    ledger_path = root / ".bearer.orchestrator" / "turns.json"

    def fake_engine(command, **kwargs):
        prompt = kwargs["input"]
        identifier = ids_by_prompt[prompt]
        _observe(root, "engine", identifier, _snapshot(ledger_path, identifier))
        if prompt == INTERRUPTED:
            # Remain in the call until the test actually kills this process.
            while True:
                time.sleep(1)
        Path(command[command.index("-o") + 1]).write_text(
            "reply for " + prompt, encoding="utf-8"
        )
        frame = {"type": "thread.started", "thread_id": str(uuid.uuid4())}
        return subprocess.CompletedProcess(command, 0, json.dumps(frame), "")

    with ready, ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as server:
        service = Orchestrator(
            root / "bearer", LANE, root, sys.executable, fake_engine, claim_listener=True
        )
        put = service.jobs.put

        def observed_put(identifier):
            _observe(root, "queue", identifier, _snapshot(ledger_path, identifier))
            return put(identifier)

        service.jobs.put = observed_put
        server.RequestHandlerClass = create_handler(service, mode="fixture")
        server.timeout = 0.1
        ready.send(server.server_port)
        while not stopped.is_set():
            server.handle_request()


@contextmanager
def _child(root, ids):
    ctx = multiprocessing.get_context("spawn")
    receive, send = ctx.Pipe(duplex=False)
    stop = ctx.Event()
    proc = ctx.Process(target=_serve, args=(root, ids, send, stop))
    with receive, send:
        proc.start()
        send.close()
        try:
            if not receive.poll(5):
                raise AssertionError("fixture child did not bind")
            yield proc, receive.recv()
        finally:
            if proc.is_alive():
                stop.set()
                proc.join(3)
            if proc.is_alive():
                proc.kill()
                proc.join(3)
            if proc.is_alive():
                raise AssertionError("fixture child did not stop")
            proc.close()


class MaironCrashRecoveryTests(unittest.TestCase):
    def test_save_before_dispatch_and_process_kill_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            self._exercise(Path(directory))

    def _exercise(self, root):
        token = secrets.token_urlsafe(32)
        (root / "bearer").touch(mode=0o600)
        (root / "bearer").write_text(token, encoding="utf-8")
        first, interrupted, queued = [str(uuid.uuid4()) for _ in range(3)]
        ids = {first: FINISHED, interrupted: INTERRUPTED, queued: QUEUED}
        ledger_path = root / ".bearer.orchestrator" / "turns.json"

        def observations():
            log = root / "observations.jsonl"
            if not log.exists():
                return []
            return [json.loads(row) for row in log.read_text().splitlines()]

        def send(port, identifier):
            return _post(port, token, "send", id=identifier, text=ids[identifier])

        def status(port, identifier):
            return _post(port, token, "status", id=identifier)

        with _child(root, ids) as (proc, port):
            self.assertEqual(send(port, first)[0], 200)
            saved_reply = _wait_for_reply(lambda: status(port, first))
            self.assertEqual(saved_reply["reply"], "reply for " + FINISHED)

            self.assertEqual(send(port, interrupted)[0], 200)
            deadline = time.monotonic() + 5
            attempted = {"at": "engine", "id": interrupted,
                         "disk": {"state": "pending", "attempted": True}}
            while attempted not in observations() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertIn(attempted, observations())
            self.assertEqual(send(port, queued)[0], 200)
            self.assertEqual(
                _snapshot(ledger_path, queued), {"state": "pending", "attempted": False}
            )
            self.assertNotIn(queued, [r["id"] for r in observations() if r["at"] == "engine"])
            proc.kill()
            proc.join(3)
            self.assertEqual(proc.exitcode, -signal.SIGKILL)

        with _child(root, ids) as (_, port):
            recovered_reply = _wait_for_reply(lambda: status(port, queued))
            self.assertEqual(recovered_reply["reply"], "reply for " + QUEUED)
            self.assertEqual(send(port, first), (200, saved_reply))
            self.assertEqual(send(port, queued), (200, recovered_reply))
            code, ambiguous = status(port, interrupted)
            self.assertEqual((code, ambiguous["state"], ambiguous["reply"]), (200, "uncertain", None))
            self.assertEqual(send(port, interrupted), (200, ambiguous))

        recorded = observations()
        enqueues = [r for r in recorded if r["at"] == "queue"]
        calls = [r for r in recorded if r["at"] == "engine"]
        self.assertEqual([r["id"] for r in enqueues], [first, interrupted, queued])
        self.assertEqual([r["id"] for r in calls], [first, interrupted, queued])
        self.assertEqual(
            [r["disk"] for r in enqueues], [{"state": "pending", "attempted": False}] * 3
        )
        self.assertEqual(
            [r["disk"] for r in calls], [{"state": "pending", "attempted": True}] * 3
        )


if __name__ == "__main__":
    unittest.main()
