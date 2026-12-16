"""Executable and bounded-shutdown checks for the fixture-only smoke driver."""

from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch

from scripts import mairon_headless as headless

COMMAND = [sys.executable, str(Path(headless.__file__).resolve())]


class MaironHeadlessTests(unittest.TestCase):
    def test_fixture_smoke_executable(self):
        with tempfile.TemporaryDirectory() as root:
            result = subprocess.run(
                [*COMMAND, "--fixture-smoke"],
                env={"HOME": root, "TMPDIR": root, "PATH": os.defpath,
                     "PYTHONDONTWRITEBYTECODE": "1"},
                capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(list(Path(root).iterdir()), [])
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt, {
            "ok": True, "fixture_only": True, "unknown_id_status": 404,
            "changed_payload_status": 400, "fake_executions": 1,
            "restart_replayed": False, "children_stopped": 2,
        })

    def test_no_live_target_flags(self):
        result = subprocess.run(
            [*COMMAND, "--fixture-smoke", "--port", "12345"],
            capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("unrecognized arguments", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_worker_only_connects_to_current_owned_listener(self):
        active = set()
        operations = set()
        connections = []
        opened = []
        listener = headless._listener
        connect = socket.socket.connect
        request = http.client.HTTPConnection.request

        @contextmanager
        def track_listener(root):
            with listener(root) as port:
                target = ("127.0.0.1", port)
                opened.append(target)
                active.add(target)
                try:
                    yield port
                finally:
                    active.remove(target)

        def fixture_connect(sock, address):
            self.assertIn(address, active)
            connections.append(address)
            return connect(sock, address)

        def fixture_request(client, method, path, body=None, headers=None):
            self.assertIn((client.host, client.port), active)
            self.assertEqual((method, path), ("POST", "/v1/chat"))
            payload = json.loads(body)
            self.assertEqual(payload["lane"], headless.LANE)
            self.assertIn(payload["op"], {"health", "send", "status"})
            operations.add(payload["op"])
            return request(client, method, path, body, headers)

        with patch.object(headless, "_listener", track_listener), \
             patch.object(socket.socket, "connect", fixture_connect), \
             patch.object(http.client.HTTPConnection, "request", fixture_request):
            self.assertEqual(headless.fixture_smoke()["fake_executions"], 1)

        self.assertEqual(operations, {"health", "send", "status"})
        self.assertEqual(len(opened), 2)
        self.assertEqual(set(connections), set(opened))
        self.assertFalse(active)

    def test_real_handler_refuses_non_chat_path_without_dispatch(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bearer = "fixture-only" * 4
            (root / "bearer").write_text(bearer, encoding="utf-8")
            (root / "bearer").chmod(0o600)
            turn = str(uuid.uuid4())
            body = json.dumps({
                "op": "send", "id": turn, "lane": headless.LANE,
                "text": headless.PROMPT,
            })
            with headless._listener(root) as port:
                # This is the fixture's ephemeral loopback port, never a live route.
                client = http.client.HTTPConnection("127.0.0.1", port, timeout=0.5)
                try:
                    client.request("POST", "/health", body,
                                   {"Authorization": f"Bearer {bearer}"})
                    response = client.getresponse()
                    self.assertEqual(response.status, 404)
                    self.assertEqual(json.loads(response.read()), {"error": "not found"})
                finally:
                    client.close()
                self.assertEqual(headless._post(port, bearer, "status", id=turn)[0], 404)
            self.assertFalse((root / "calls").exists())

    def test_live_health_command_refused_before_dispatch(self):
        with patch.object(headless, "fixture_smoke") as smoke:
            with self.assertRaises(SystemExit) as exit_code:
                with patch("sys.stderr"):
                    headless.main(["health"])
        self.assertEqual(exit_code.exception.code, 2)
        smoke.assert_not_called()

    def test_pending_reply_polling_stops_at_deadline(self):
        with patch.object(headless.time, "monotonic", side_effect=[0, 0, 0.01, 0.05]):
            with patch.object(headless.time, "sleep") as sleep:
                with self.assertRaisesRegex(RuntimeError, "polling timed out"):
                    headless._wait_for_reply(lambda: (200, {"state": "pending"}), timeout=0.05)
        sleep.assert_called_once_with(0.025)

    def test_child_socket_is_closed_even_if_caller_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "bearer").write_text("synthetic" * 8)
            (root / "bearer").chmod(0o600)
            with self.assertRaisesRegex(ValueError, "^fixture test failure$"):
                with headless._listener(root) as port:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                        pass
                    raise ValueError("fixture test failure")
            with self.assertRaises(ConnectionRefusedError):
                with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                    self.fail("fixture child socket is still open")
