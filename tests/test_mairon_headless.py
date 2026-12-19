"""Black-box tests for scripts/mairon_headless.py.

Everything runs on loopback with OS-picked ports, temporary state and
generated fixture-only bearers. No provider, network or real Mairon state.
"""

import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from scripts.mairon_orchestrator import Orchestrator, create_handler

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "mairon_headless.py"


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, command, **kwargs):
        self.calls.append(list(command))
        raise AssertionError("health must not run the engine")


class HeadlessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.token = secrets.token_hex(24)
        self.bearer = self.write_bearer("bearer", self.token)
        engine = self.root / "engine"
        engine.write_text("#!/bin/sh\nexit 97\n")
        engine.chmod(0o700)
        self.engine = Recorder()
        self.service = Orchestrator(
            self.bearer, "mac", self.repo, engine, self.engine, dispatch=False
        )
        self.hits = []
        self.port = self.serve(create_handler(self.service))
        self.origin = f"http://127.0.0.1:{self.port}"

    def write_bearer(self, name, value):
        path = self.root / name
        path.write_text(value + "\n")
        path.chmod(0o600)
        return path

    def serve(self, handler):
        hits = self.hits

        class Counting(handler):
            def do_POST(self):
                hits.append((self.server.server_port, self.path))
                return super().do_POST()

        server = ThreadingHTTPServer(("127.0.0.1", 0), Counting)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_port

    def run_cli(self, *args, timeout=30):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            env={"PATH": os.environ.get("PATH", os.defpath), "HOME": str(self.root)},
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
        )
        for secret in (self.token,):
            self.assertNotIn(secret, result.stdout + result.stderr)
        return result

    def health(self, *, lane="mac", origin=None, bearer=None):
        return self.run_cli(
            "health", "--lane", lane, "--origin", origin or self.origin,
            "--bearer-file", str(bearer or self.bearer),
        )

    def receipt(self, result):
        return json.loads(result.stdout)

    # Fixture mode -----------------------------------------------------------

    def test_fixture_smoke_serves_the_real_handler_with_one_stub_turn(self):
        for lane in ("mac", "linux"):
            with self.subTest(lane=lane):
                result = self.run_cli("fixture-smoke", "--lane", lane, timeout=90)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                receipt = self.receipt(result)
                self.assertEqual(receipt["command"], "fixture-smoke")
                self.assertEqual(receipt["result"], "ok")
                self.assertEqual(receipt["lane"], lane)
                self.assertRegex(receipt["revision"], r"^(?:[0-9a-f]{40}|unknown)$")
                steps = {step["step"]: step for step in receipt["steps"]}
                expected = {
                    "health": 200, "ping": 200, "send": 200, "poll": 200,
                    "duplicate": 200, "conflict": 400, "unknown": 404,
                    "restart_health": 200, "restart_status": 200,
                }
                self.assertEqual(
                    {name: steps[name]["status"] for name in expected}, expected
                )
                self.assertTrue(all(step["ok"] for step in receipt["steps"]))
                self.assertEqual(steps["health"]["lane"], lane)
                self.assertEqual(steps["health"]["mode"], "fixture")
                self.assertEqual(steps["poll"]["state"], "replied")
                self.assertEqual(steps["restart_status"]["state"], "replied")
                self.assertEqual(
                    receipt["reply"], f"fixture reply ({lane}): headless fixture ping"
                )
                self.assertEqual(receipt["stub_turn_calls"], 1)
                self.assertEqual(len(receipt["children"]), 2)
                for pid in receipt["children"]:
                    with self.assertRaises(ProcessLookupError):
                        os.kill(pid, 0)
                self.assertNotIn("Bearer", result.stdout + result.stderr)
                # The generated bearer is 43 URL-safe characters; only the
                # 40-hex source revision may be that long in the output.
                output = (result.stdout + result.stderr).replace(receipt["revision"], "")
                self.assertNotRegex(output, r"[A-Za-z0-9_-]{40,}")

    def test_fixture_smoke_takes_only_a_known_lane_and_no_live_target(self):
        for args in (
            ("fixture-smoke", "--lane", "windows"),
            ("fixture-smoke",),
            ("fixture-smoke", "--lane", "mac", "--origin", self.origin),
        ):
            with self.subTest(args=args):
                result = self.run_cli(*args)
                self.assertEqual(result.returncode, 2)
                self.assertIn("usage: mairon_headless", result.stderr)
        self.assertEqual(self.hits, [])

    def test_fixture_child_refuses_non_loopback_network(self):
        probe = (
            "import socket, sys; sys.path.insert(0, sys.argv[1]);"
            "import mairon_headless as m; m._loopback_only()\n"
            "for call in (lambda: socket.create_connection(('192.0.2.1', 9), timeout=1),"
            "             lambda: socket.getaddrinfo('example.com', 443)):\n"
            "    try: call()\n"
            "    except OSError as exc: print(exc)\n"
            "socket.create_connection(('127.0.0.1', int(sys.argv[2])), timeout=1).close()\n"
            "print('loopback ok')\n"
        )
        result = subprocess.run(
            [sys.executable, "-E", "-s", "-c", probe, str(SCRIPT.parent), str(self.port)],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            ["fixture refuses non-loopback network access"] * 2 + ["loopback ok"],
        )

    # Live health mode -----------------------------------------------------

    def test_health_reports_the_exact_lane_without_engine_calls(self):
        result = self.health()
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = self.receipt(result)
        self.assertEqual(receipt["result"], "ok")
        self.assertEqual(receipt["http_status"], 200)
        self.assertEqual(
            receipt["health"],
            {"ok": True, "lane": "mac", "protocol": 1, "revision": "unknown", "mode": "service"},
        )
        self.assertEqual(self.hits, [(self.port, "/v1/chat")])
        self.assertEqual(self.engine.calls, [])

    def test_health_wrong_target_is_reported_once_and_not_retried(self):
        result = self.health(lane="linux")
        self.assertEqual(result.returncode, 1)
        receipt = self.receipt(result)
        self.assertEqual(receipt["result"], "wrong_destination")
        self.assertEqual(receipt["http_status"], 409)
        self.assertEqual(len(self.hits), 1)

    def test_health_wrong_bearer_is_unauthorized_and_never_printed(self):
        other = secrets.token_hex(24)
        result = self.health(bearer=self.write_bearer("other", other))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.receipt(result)["result"], "unauthorized")
        self.assertNotIn(other, result.stdout + result.stderr)
        self.assertEqual(len(self.hits), 1)

    def test_health_does_not_follow_redirects(self):
        target = self.origin

        class Redirect(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                self.send_response(307)
                self.send_header("Location", target + "/v1/chat")
                self.send_header("Content-Length", "0")
                self.end_headers()

        redirect_port = self.serve(Redirect)
        result = self.health(origin=f"http://127.0.0.1:{redirect_port}")
        self.assertEqual(result.returncode, 1)
        receipt = self.receipt(result)
        self.assertEqual(receipt["result"], "redirect_refused")
        self.assertEqual(receipt["http_status"], 307)
        self.assertEqual(self.hits, [(redirect_port, "/v1/chat")])

    def test_health_rejects_unapproved_origins_before_connecting(self):
        for origin in (
            f"http://localhost:{self.port}",
            f"http://127.0.0.1:{self.port}/v1/chat",
            f"http://127.0.0.1:{self.port}?next=1",
            f"http://127.0.0.1:{self.port}#x",
            f"http://user:pass@127.0.0.1:{self.port}",
            f"https://127.0.0.1:{self.port}",
            "http://127.0.0.1",
            "http://mac-mini.tail1234.ts.net",
            "https://example.com",
            "https://ts.net",
            "https://evil.ts.net.example.com",
            f"ftp://127.0.0.1:{self.port}",
        ):
            with self.subTest(origin=origin):
                result = self.health(origin=origin)
                self.assertEqual(result.returncode, 2)
                self.assertIn("origin is not approved", result.stderr)
        self.assertEqual(self.hits, [])

    def test_tailnet_https_origin_is_accepted_before_the_bearer_is_read(self):
        # Passing origin validation is shown by reaching the bearer check,
        # which fails here because the file does not exist: no connection.
        result = self.health(
            origin="https://mac-mini.tail1234.ts.net",
            bearer=self.root / "missing-bearer",
        )
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("origin is not approved", result.stderr)
        self.assertIn("bearer file is unavailable", result.stderr)

    def test_health_bearer_file_must_be_owner_only(self):
        self.bearer.chmod(0o644)
        result = self.health()
        self.assertEqual(result.returncode, 2)
        self.assertIn("bearer file must be owner-only", result.stderr)
        self.assertEqual(self.hits, [])

    def test_live_mode_offers_no_send_or_status(self):
        for command in ("send", "status", "ping", "task"):
            with self.subTest(command=command):
                result = self.run_cli(
                    command, "--lane", "mac", "--origin", self.origin,
                    "--bearer-file", str(self.bearer),
                )
                self.assertEqual(result.returncode, 2)
                self.assertIn("usage: mairon_headless", result.stderr)
        result = self.run_cli(
            "health", "--lane", "mac", "--origin", self.origin,
            "--bearer-file", str(self.bearer), "--op", "send",
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.hits, [])


if __name__ == "__main__":
    unittest.main()
