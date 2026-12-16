"""Disposable loopback driver for the real Mairon listener and ledger."""

import contextlib
import errno
import http.client
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from scripts import mairon_orchestrator as orchestrator

LANE = "fixture"
TURN = "a1111111-1111-4111-8111-111111111111"
THREAD = "b2222222-2222-4222-8222-222222222222"
SCRIPT = Path(orchestrator.__file__).resolve()


class LocalFixture:
    def __init__(self, root):
        self.root = root
        self.token = "disposable-fixture-token-" + "x" * 32
        self.state = root / "fixture-bearer"
        fd = os.open(self.state, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(self.token)
        self.ledger = root / ".fixture-bearer.orchestrator" / "turns.json"
        self.calls = root / "fixture-calls.jsonl"
        self.fake = root / "fake-engine"
        self.fake.write_text(
            f"#!{sys.executable}\n"
            "import json, sys\nfrom pathlib import Path\n"
            "if sys.argv[1] != 'exec': raise SystemExit(2)\n"
            f"with Path({str(self.calls)!r}).open('a') as stream:\n"
            "    stream.write(json.dumps(sys.stdin.read()) + '\\n')\n"
            "Path(sys.argv[sys.argv.index('-o') + 1]).write_text('fixture reply')\n"
            f"print(json.dumps({{'type': 'thread.started', 'thread_id': {THREAD!r}}}))\n",
            encoding="utf-8",
        )
        self.fake.chmod(0o700)
        self.port = None

    def args(self, port):
        return [
            "--state", str(self.state), "--lane", LANE, "--repo", str(self.root),
            "--codex", str(self.fake), "--port", str(port),
        ]

    @contextlib.contextmanager
    def listener(self):
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            self.port = reserved.getsockname()[1]
        with tempfile.TemporaryFile() as stderr:
            with subprocess.Popen(
                [sys.executable, str(SCRIPT), *self.args(self.port)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=stderr,
                env={"PATH": os.defpath, "HOME": str(self.root), "PYTHONDONTWRITEBYTECODE": "1"},
            ) as proc:
                try:
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        if proc.poll() is not None:
                            stderr.seek(0)
                            raise AssertionError(stderr.read().decode(errors="replace"))
                        try:
                            status, data = self.post("health")
                        except OSError:
                            time.sleep(0.02)
                            continue
                        if status == 200 and data.get("lane") == LANE:
                            break
                        raise AssertionError(f"unexpected health: {status} {data}")
                    else:
                        raise AssertionError("loopback fixture did not become ready")
                    yield
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            proc.kill()

    def post(self, op, *, authenticated=True, lane=LANE, **payload):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
        headers = {"Content-Type": "application/json"}
        if authenticated:
            headers["Authorization"] = "Bearer " + self.token
        try:
            connection.request(
                "POST", "/v1/chat", json.dumps({"op": op, "lane": lane, **payload}),
                headers,
            )
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def wait_for_reply(self, turn):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            code, value = self.post("status", id=turn)
            if (code, value.get("state")) == (200, "replied"):
                return value
            if (code, value.get("state")) != (200, "pending"):
                raise AssertionError(f"unexpected status: {code} {value}")
            time.sleep(0.02)
        raise AssertionError("synthetic turn remained pending")

    def executions(self):
        if not self.calls.exists():
            return []
        return [json.loads(line) for line in self.calls.read_text().splitlines()]


class MaironLocalFixtureTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.fixture = LocalFixture(Path(home.name))

    def test_listener_health_send_conflict_and_restart(self):
        fixture = self.fixture
        payload = {"id": TURN, "text": "synthetic prompt"}
        with fixture.listener():
            self.assertEqual(fixture.post("health", authenticated=False)[0], 401)
            self.assertEqual(fixture.post("health", lane="other")[0], 409)
            code, health = fixture.post("health")
            self.assertEqual((code, health["ok"], health["protocol_version"]), (200, True, 1))
            self.assertEqual(fixture.executions(), [])
            self.assertEqual(fixture.post("status", id=TURN)[0], 404)
            self.assertEqual(fixture.post("send", **payload)[0], 200)
            self.assertEqual(fixture.post("send", **payload)[0], 200)
            reply = fixture.wait_for_reply(TURN)
            self.assertEqual(reply["reply"], "fixture reply")
            self.assertEqual(fixture.post("send", id=TURN, text="different prompt")[0], 400)
            self.assertEqual(fixture.post("status", id=TURN), (200, reply))
        self.assertEqual(fixture.executions(), ["synthetic prompt"])

        with fixture.listener():
            self.assertEqual(fixture.post("status", id=TURN), (200, reply))
            self.assertEqual(fixture.post("send", **payload), (200, reply))
        self.assertEqual(fixture.executions(), ["synthetic prompt"])

    def test_busy_port_does_not_touch_ledger_or_start_orchestrator(self):
        fixture = self.fixture
        with fixture.listener():
            pass
        before = fixture.ledger.read_bytes()
        before_stat = fixture.ledger.stat()
        with socket.socket() as busy, contextlib.redirect_stderr(io.StringIO()) as stderr:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            with patch.object(orchestrator, "Orchestrator") as constructor:
                with self.assertRaises(SystemExit) as caught:
                    orchestrator.main(fixture.args(busy.getsockname()[1]))
                constructor.assert_not_called()
        self.assertEqual(caught.exception.code, 1)
        self.assertIn(f"[Errno {errno.EADDRINUSE}]", stderr.getvalue())
        after_stat = fixture.ledger.stat()
        self.assertEqual(fixture.ledger.read_bytes(), before)
        self.assertEqual(after_stat.st_mtime_ns, before_stat.st_mtime_ns)
        self.assertEqual(after_stat.st_ino, before_stat.st_ino)
        self.assertEqual(fixture.executions(), [])


if __name__ == "__main__":
    unittest.main()
