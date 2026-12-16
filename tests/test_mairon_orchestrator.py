import base64
import errno
import fcntl
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path

from scripts.mairon_orchestrator import (
    AdapterError,
    LaneUnavailable,
    Orchestrator,
    TaskRecordUnavailable,
    create_handler,
    parse_usage_limit_reset,
    verify_pinned,
)
import scripts.mairon_orchestrator as orchestrator_module

TOKEN = "a" * 48
ID1 = "11111111-1111-4111-8111-111111111111"
ID2 = "22222222-2222-4222-8222-222222222222"
THREAD1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
THREAD2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
AGY_CONVERSATION = "f7db9b7c-ddec-4723-abfb-30494c8326f9"
IMAGE1 = {
    "name": "first.png",
    "kind": "image",
    "data": base64.b64encode(b"synthetic image one").decode(),
}
IMAGE2 = {
    "name": "second.jpg",
    "kind": "image",
    "data": base64.b64encode(b"synthetic image two").decode(),
}


class FakeCodex:
    def __init__(self):
        self.calls = []
        self.replies = ["answer one", "answer two"]
        self.threads = [THREAD1, THREAD2]
        self.lock = threading.Lock()
        self.started = threading.Event()
        self.release = threading.Event()
        self.block = False
        self.returncode = 0
        self.images = []

    def __call__(self, command, **kwargs):
        with self.lock:
            self.calls.append((list(command), dict(kwargs)))
            index = (
                len(
                    [
                        call
                        for call in self.calls
                        if len(call[0]) > 2
                        and call[0][1] == "exec"
                        and call[0][2] != "--help"
                    ]
                )
                - 1
            )
        if command[1:3] == ["login", "status"]:
            return subprocess.CompletedProcess(command, self.returncode, "", "")
        if command[1:3] == ["exec", "--help"]:
            return subprocess.CompletedProcess(
                command, self.returncode, "  -i, --image <FILE>\n", ""
            )
        if self.block:
            self.started.set()
            self.release.wait(2)
        output = Path(command[command.index("-o") + 1])
        image_paths = [
            Path(command[index + 1])
            for index, arg in enumerate(command[:-1])
            if arg == "--image"
        ]
        self.images.append([path.read_bytes() for path in image_paths])
        output.write_text(self.replies[min(index, len(self.replies) - 1)])
        thread = self.threads[min(index, len(self.threads) - 1)]
        stdout = json.dumps({"type": "thread.started", "thread_id": thread}) + "\n"
        return subprocess.CompletedProcess(command, self.returncode, stdout, "")


class OrchestratorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.state = self.root / "bearer"
        self.state.write_text(TOKEN)
        self.state.chmod(0o600)
        self.codex_path = self.root / "codex"
        self.codex_path.write_text("#!/bin/sh\nexit 0\n")
        self.codex_path.chmod(0o700)
        self.fake = FakeCodex()
        self.service = Orchestrator(
            self.state, "mac", self.repo, self.codex_path, self.fake
        )
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), create_handler(self.service)
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1/chat"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.fake.release.set()
        self.tmp.cleanup()

    def post(self, body, token=TOKEN):
        headers = {"Content-Type": "application/json"}
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        request = urllib.request.Request(
            self.url, data=json.dumps(body).encode(), headers=headers, method="POST"
        )
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)

    def wait_for_state(self, identifier, state):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            code, value = self.post({"op": "status", "lane": "mac", "id": identifier})
            if code == 200 and value["state"] == state:
                return value
            time.sleep(0.01)
        self.fail(f"turn {identifier} did not reach {state}")

    def test_listener_locks_ledger_across_ports_and_restart_does_not_replay(self):
        calls = self.root / "engine-calls"
        self.codex_path.write_text(
            f"#!{sys.executable}\n"
            "import sys\nfrom pathlib import Path\n"
            f"with Path({str(calls)!r}).open('a') as log: log.write('executed\\n')\n"
            "Path(sys.argv[sys.argv.index('-o') + 1]).write_text('synthetic reply')\n"
            f"print({json.dumps({'type': 'thread.started', 'thread_id': THREAD1})!r})\n"
        )
        script = Path(__file__).resolve().parents[1] / "scripts/mairon_orchestrator.py"
        command = [sys.executable, str(script), "--state", str(self.state),
                   "--lane", "mac", "--repo", str(self.repo),
                   "--codex", str(self.codex_path)]
        with ThreadingHTTPServer(("127.0.0.1", 0), create_handler(self.service)) as a:
            with ThreadingHTTPServer(("127.0.0.1", 0), create_handler(self.service)) as b:
                port1, port2 = a.server_port, b.server_port

        def stop(proc):
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
            proc.stderr.close()

        def start(port):
            proc = subprocess.Popen(
                [*command, "--port", str(port)],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            )
            self.addCleanup(stop, proc)
            self.url = f"http://127.0.0.1:{port}/v1/chat"
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    self.fail(proc.stderr.read().decode())
                try:
                    if self.post({"op": "health", "lane": "mac"})[0] == 200:
                        return proc
                except (OSError, urllib.error.URLError):
                    time.sleep(0.02)
            self.fail("synthetic listener did not start")

        request = {"op": "send", "lane": "mac", "id": ID1, "text": "synthetic"}
        first = start(port1)
        self.assertEqual(self.post(request)[0], 200)
        self.assertEqual(self.wait_for_state(ID1, "replied")["reply"], "synthetic reply")
        for flags in (["--port", str(port2)], ["--clear-unavailable"]):
            with self.subTest(flags=flags):
                refused = subprocess.run(
                    [*command, *flags], capture_output=True, text=True, timeout=2,
                )
                self.assertEqual(refused.returncode, 1)
                self.assertIn("ledger already owned", refused.stderr)
        stop(first)

        # Model an abrupt exit after the attempted bit was durably saved.
        ledger_path = self.service.ledger.path
        ledger = json.loads(ledger_path.read_text())
        ledger["turns"][ID2] = {
            "id": ID2, "lane": "mac", "text": "interrupted", "reply": None,
            "state": "pending", "attempted": True,
        }
        ledger_path.write_text(json.dumps(ledger))

        start(port2)
        self.assertEqual(self.post(request)[1]["state"], "replied")
        status = {"op": "status", "lane": "mac", "id": ID2}
        self.assertEqual(self.post(status)[1]["state"], "uncertain")
        self.assertEqual(
            self.post({**request, "id": ID2, "text": "interrupted"})[1]["state"],
            "uncertain",
        )
        self.assertEqual(calls.read_text().splitlines(), ["executed"])

    def exec_calls(self):
        return [
            (command, kwargs)
            for command, kwargs in self.fake.calls
            if len(command) > 2 and command[1] == "exec" and command[2] != "--help"
        ]

    def test_health_requires_auth_and_exact_lane_without_engine_calls(self):
        valid = {"op": "health", "lane": "mac"}
        self.service.ledger.mark_unavailable("mac", "fixture limit", until=time.time() - 1)
        before = self.service.ledger.path.read_bytes()
        for token in (None, "incorrect"):
            with self.subTest(auth="missing" if token is None else "invalid"):
                self.assertEqual(self.post(valid, token)[0], 401)
        for lane in ({}, {"lane": None}, {"lane": "bad lane"}, {"lane": []}):
            with self.subTest(lane=lane):
                self.assertEqual(self.post({"op": "health", **lane})[0], 400)
        self.assertEqual(self.post({"op": "health", "lane": "linux"})[0], 409)
        self.assertEqual(
            self.post({**valid, "revision": "caller-revision", "mode": "caller-mode"}),
            (200, {"ok": True, "lane": "mac", "protocol_version": 1,
                   "revision": "unknown", "mode": "managed"}),
        )
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(self.service.ledger.path.read_bytes(), before)

    def test_ping_authenticates_and_checks_the_configured_codex_login(self):
        self.assertEqual(self.post({"op": "ping", "lane": "mac"}, "wrong")[0], 401)
        self.assertEqual(
            self.post({"op": "ping", "lane": "mac"}),
            (
                200,
                {
                    "ok": True,
                    "attachments": True,
                    "multiple_attachments": True,
                    "max_attachments": 20,
                    "attachment_kinds": ["image"],
                },
            ),
        )
        command, kwargs = self.fake.calls[0]
        self.assertEqual(command, [str(self.codex_path.resolve()), "login", "status"])
        self.assertEqual(kwargs["cwd"], self.repo.resolve())
        self.assertEqual(self.post({"op": "ping", "lane": "linux"})[0], 409)

    def test_send_is_idempotent_uses_stdin_and_resumes_only_its_lane_thread(self):
        first = {"op": "send", "lane": "mac", "id": ID1, "text": "first prompt"}
        code, queued = self.post(first)
        self.assertEqual(code, 200)
        self.assertEqual(queued["state"], "pending")
        done = self.wait_for_state(ID1, "replied")
        self.assertEqual(done["reply"], "answer one")
        self.assertEqual(self.post(first)[1], done)
        self.assertEqual(len(self.exec_calls()), 1)

        second = {"op": "send", "lane": "mac", "id": ID2, "text": "second prompt"}
        self.post(second)
        self.assertEqual(self.wait_for_state(ID2, "replied")["reply"], "answer two")
        exec_calls = [
            (command, kwargs)
            for command, kwargs in self.fake.calls
            if "exec" in command
        ]
        self.assertEqual(
            exec_calls[0][0][1:], ["exec", "--json", "-o", exec_calls[0][0][4], "-"]
        )
        self.assertEqual(exec_calls[0][1]["input"], "first prompt")
        self.assertEqual(exec_calls[0][1]["cwd"], self.repo.resolve())
        self.assertEqual(exec_calls[1][0][1:3], ["exec", "resume"])
        self.assertEqual(
            exec_calls[1][0][exec_calls[1][0].index("--json") + 3], THREAD1
        )
        self.assertEqual(exec_calls[1][1]["input"], "second prompt")
        self.assertEqual(self.service.ledger.thread("mac"), THREAD2)
        self.assertEqual(self.service.ledger.thread("linux"), None)

    def test_multiple_images_are_one_private_idempotent_codex_turn(self):
        self.post({"op": "ping", "lane": "mac"})
        request = {
            "op": "send",
            "lane": "mac",
            "id": ID1,
            "text": "Compare these",
            "attachments": [IMAGE1, IMAGE2],
        }
        self.assertEqual(self.post(request)[0], 200)
        self.assertEqual(self.wait_for_state(ID1, "replied")["reply"], "answer one")
        calls = self.exec_calls()
        self.assertEqual(len(calls), 1)
        command, kwargs = calls[0]
        indices = [i for i, arg in enumerate(command) if arg == "--image"]
        self.assertEqual(len(indices), 2)
        self.assertTrue(
            all(
                Path(command[i + 1]).parent.parent.parent
                == self.service.ledger.directory
                for i in indices
            )
        )
        self.assertEqual(kwargs["input"], "Compare these")
        self.assertEqual(
            self.fake.images[0], [b"synthetic image one", b"synthetic image two"]
        )
        deadline = time.monotonic() + 1
        stored = self.service.ledger.directory / "attachments" / ID1
        while time.monotonic() < deadline and stored.exists():
            time.sleep(0.01)
        self.assertFalse(stored.exists())
        self.assertEqual(self.post(request)[0], 200)
        self.assertEqual(len(self.exec_calls()), 1)
        changed = {**request, "attachments": [IMAGE2, IMAGE1]}
        self.assertEqual(self.post(changed)[0], 400)

    def test_twenty_images_are_passed_in_order_and_twenty_one_are_refused(self):
        code, capability = self.post({"op": "ping", "lane": "mac"})
        self.assertEqual(code, 200)
        self.assertEqual(capability["max_attachments"], 20)
        images = [{**IMAGE1, "name": f"frame-{i:02d}.png",
                   "data": base64.b64encode(f"fixture-{i:02d}".encode()).decode()}
                  for i in range(21)]
        request = {"op": "send", "lane": "mac", "id": ID1, "text": "Compare frames"}
        self.assertEqual(self.post({**request, "attachments": images})[0], 400)
        self.assertEqual(self.exec_calls(), [])
        request["attachments"] = images[:20]
        self.assertEqual(self.post(request)[0], 200)
        self.assertEqual(self.wait_for_state(ID1, "replied")["reply"], "answer one")
        self.assertEqual(self.fake.images[0], [f"fixture-{i:02d}".encode() for i in range(20)])
        self.assertEqual(self.post(request)[0], 200)
        self.assertEqual(len(self.exec_calls()), 1)

    def test_attachment_only_image_turn_uses_one_image_input(self):
        self.post({"op": "ping", "lane": "mac"})
        request = {
            "op": "send",
            "lane": "mac",
            "id": ID1,
            "text": "",
            "attachments": [IMAGE1],
        }
        self.assertEqual(self.post(request)[0], 200)
        self.assertEqual(self.wait_for_state(ID1, "replied")["state"], "replied")
        call = self.exec_calls()[0]
        self.assertEqual(
            call[1]["input"], "Review the attached image and describe what it shows."
        )
        self.assertEqual(len(self.fake.images[0]), 1)

    def test_video_or_file_fails_closed_before_codex_dispatch(self):
        self.post({"op": "ping", "lane": "mac"})
        for kind, name, identifier in (
            ("video", "clip.mp4", ID1),
            ("file", "notes.txt", ID2),
        ):
            upload = {"name": name, "kind": kind, "data": IMAGE1["data"]}
            code, value = self.post(
                {
                    "op": "send",
                    "lane": "mac",
                    "id": identifier,
                    "text": "Review",
                    "attachments": [upload],
                }
            )
            self.assertEqual(code, 422)
            self.assertEqual(
                value,
                {
                    "not_sent": True,
                    "id": identifier,
                    "lane": "mac",
                    "error": "unsupported_attachment",
                },
            )
        self.assertEqual(self.exec_calls(), [])
        root = self.service.ledger.directory / "attachments"
        self.assertFalse(root.exists() and list(root.iterdir()))

    def test_attachment_name_and_total_size_are_validated_before_dispatch(self):
        self.post({"op": "ping", "lane": "mac"})
        bad_name = {**IMAGE1, "name": "../x.png"}
        self.assertEqual(
            self.post(
                {
                    "op": "send",
                    "lane": "mac",
                    "id": ID1,
                    "text": "Review",
                    "attachments": [bad_name],
                }
            )[0],
            400,
        )
        large = {
            "name": "large.png",
            "kind": "image",
            "data": base64.b64encode(b"x" * (32 * 1024 * 1024 + 1)).decode(),
        }
        self.assertEqual(
            self.post(
                {
                    "op": "send",
                    "lane": "mac",
                    "id": ID2,
                    "text": "Review",
                    "attachments": [large],
                }
            )[0],
            400,
        )
        self.assertEqual(self.exec_calls(), [])

    def test_same_id_with_different_text_and_unknown_status_fail_closed(self):
        self.post({"op": "send", "lane": "mac", "id": ID1, "text": "prompt"})
        self.assertEqual(
            self.post({"op": "send", "lane": "mac", "id": ID1, "text": "changed"})[0],
            400,
        )
        self.assertEqual(self.post({"op": "status", "lane": "mac", "id": ID2})[0], 404)
        self.assertEqual(
            self.post({"op": "status", "lane": "linux", "id": ID1})[0], 409
        )

    def test_failure_is_uncertain_and_never_retries_same_id(self):
        self.fake.returncode = 2
        request = {"op": "send", "lane": "mac", "id": ID1, "text": "prompt"}
        self.post(request)
        result = self.wait_for_state(ID1, "uncertain")
        self.assertIsNone(result["reply"])
        self.post(request)
        self.assertEqual(len([c for c, _ in self.fake.calls if "exec" in c]), 1)
        self.assertEqual(self.post({"op": "ping", "lane": "mac"})[0], 503)
        self.assertEqual(
            self.post(
                {"op": "send", "lane": "mac", "id": ID2, "text": "another prompt"}
            )[0],
            503,
        )
        restarted = Orchestrator(
            self.state, "mac", self.repo, self.codex_path, self.fake
        )
        self.assertTrue(restarted.ledger.unavailable("mac"))
        self.fake.returncode = 0
        self.assertTrue(restarted.clear_unavailable())
        self.assertTrue(restarted.ping())
        restarted.submit(ID2, "mac", "another prompt")
        self.assertEqual(
            self.wait_for_service_state(restarted, ID2, "replied")["reply"],
            "answer two",
        )

    def wait_for_service_state(self, service, identifier, state):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            value = service.status(identifier)
            if value and value["state"] == state:
                return value
            time.sleep(0.01)
        self.fail(f"turn {identifier} did not reach {state}")

    def test_status_reports_pending_while_background_turn_is_running(self):
        self.fake.block = True
        self.post({"op": "send", "lane": "mac", "id": ID1, "text": "prompt"})
        self.assertTrue(self.fake.started.wait(1))
        self.assertEqual(
            self.post({"op": "status", "lane": "mac", "id": ID1})[1]["state"], "pending"
        )
        self.fake.release.set()
        self.assertEqual(self.wait_for_state(ID1, "replied")["reply"], "answer one")

    def test_interrupted_attempt_becomes_uncertain_without_requeue(self):
        state_dir = self.state.parent / ".bearer.orchestrator"
        state_dir.mkdir(mode=0o700, exist_ok=True)
        data = {
            "turns": {
                ID1: {
                    "id": ID1,
                    "lane": "mac",
                    "text": "sent?",
                    "reply": None,
                    "state": "pending",
                    "attempted": True,
                }
            },
            "threads": {},
            "scope": self.service.ledger.scope,
        }
        (state_dir / "turns.json").write_text(json.dumps(data))
        (state_dir / "turns.json").chmod(0o600)
        service = Orchestrator(self.state, "mac", self.repo, self.codex_path, self.fake)
        self.assertEqual(service.status(ID1)["state"], "uncertain")
        self.assertEqual(self.fake.calls, [])

    def test_durable_unattempted_queue_resumes_after_restart(self):
        data = {
            "turns": {
                ID1: {
                    "id": ID1,
                    "lane": "mac",
                    "text": "not started yet",
                    "reply": None,
                    "state": "pending",
                    "attempted": False,
                }
            },
            "threads": {},
            "scope": self.service.ledger.scope,
        }
        self.service.ledger.data = data
        self.service.ledger._save()
        restarted = Orchestrator(
            self.state, "mac", self.repo, self.codex_path, self.fake
        )
        deadline = time.monotonic() + 3
        while (
            time.monotonic() < deadline and restarted.status(ID1)["state"] == "pending"
        ):
            time.sleep(0.01)
        self.assertEqual(restarted.status(ID1)["state"], "replied")
        self.assertEqual(len([c for c, _ in self.fake.calls if "exec" in c]), 1)

    def test_pending_state_cannot_be_recovered_in_another_lane_or_checkout(self):
        self.service.ledger.data["turns"][ID1] = {
            "id": ID1,
            "lane": "mac",
            "text": "pending from the original scope",
            "reply": None,
            "state": "pending",
            "attempted": False,
        }
        self.service.ledger._save()
        with self.assertRaises(AdapterError):
            Orchestrator(self.state, "linux", self.repo, self.codex_path, self.fake)
        other_repo = self.root / "other-repo"
        other_repo.mkdir()
        with self.assertRaises(AdapterError):
            Orchestrator(self.state, "mac", other_repo, self.codex_path, self.fake)
        self.service.ledger.data["turns"][ID1]["lane"] = "linux"
        self.service.ledger._save()
        with self.assertRaises(AdapterError):
            Orchestrator(self.state, "mac", self.repo, self.codex_path, self.fake)
        self.assertEqual(self.fake.calls, [])

    def test_unbound_pending_state_fails_closed_without_reexecution(self):
        data = {
            "turns": {
                ID1: {
                    "id": ID1,
                    "lane": "mac",
                    "text": "ambiguous old prompt",
                    "reply": None,
                    "state": "pending",
                    "attempted": False,
                }
            },
            "threads": {},
        }
        self.service.ledger.data = data
        self.service.ledger._save()
        with self.assertRaises(AdapterError):
            Orchestrator(self.state, "mac", self.repo, self.codex_path, self.fake)
        self.assertEqual(self.fake.calls, [])

    def test_checkout_metadata_change_invalidates_recovery_scope(self):
        self.service.ledger.data["turns"][ID1] = {
            "id": ID1,
            "lane": "mac",
            "text": "pending from the previous checkout",
            "reply": None,
            "state": "pending",
            "attempted": False,
        }
        self.service.ledger._save()
        (self.repo / ".git").mkdir()
        with self.assertRaises(AdapterError):
            Orchestrator(self.state, "mac", self.repo, self.codex_path, self.fake)
        self.assertEqual(self.fake.calls, [])

    def test_clear_unavailable_mode_checks_login_before_creating_a_worker(self):
        self.service.ledger.data["unavailable"]["mac"] = "usage limit"
        self.service.ledger.data["turns"][ID1] = {
            "id": ID1,
            "lane": "mac",
            "text": "queued before outage",
            "reply": None,
            "state": "pending",
            "attempted": False,
        }
        self.service.ledger._save()
        self.fake.returncode = 1
        maintenance = Orchestrator(
            self.state,
            "mac",
            self.repo,
            self.codex_path,
            self.fake,
            dispatch=False,
        )
        self.assertIsNone(maintenance.worker)
        self.assertFalse(maintenance.clear_unavailable(requeue=False))
        self.assertTrue(maintenance.ledger.unavailable("mac"))
        self.assertEqual(
            [command[1:] for command, _ in self.fake.calls], [["login", "status"]]
        )

    def test_bearer_file_must_be_owner_only_and_codex_must_exist(self):
        self.state.chmod(0o644)
        with self.assertRaises(AdapterError):
            Orchestrator(self.state, "mac", self.repo, self.codex_path, self.fake)
        self.state.chmod(0o600)
        with self.assertRaises(AdapterError):
            Orchestrator(self.state, "mac", self.repo, "/missing/codex", self.fake)

    def test_turn_storage_is_owner_only(self):
        self.post({"op": "send", "lane": "mac", "id": ID1, "text": "private prompt"})
        self.wait_for_state(ID1, "replied")
        directory = self.service.ledger.directory
        self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.service.ledger.path.stat().st_mode & 0o777, 0o600)


CLAUDE_SESSION = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"


class LatchAndEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.state = self.root / "bearer"
        self.state.write_text(TOKEN)
        self.state.chmod(0o600)
        self.exe = self.root / "agent"
        self.exe.write_text("#!/bin/sh\nexit 0\n")
        self.exe.chmod(0o700)
        self.now = 1_800_000_000.0
        self.calls = []
        self.limit_text = None

    def tearDown(self):
        self.tmp.cleanup()

    def run_fake(self, command, **kwargs):
        self.calls.append(list(command))
        if command[1:3] == ["auth", "status"] or command[1:3] == ["login", "status"]:
            return subprocess.CompletedProcess(command, 0, "", "")
        if self.limit_text:
            body = json.dumps({"type": "result", "is_error": True, "result": self.limit_text})
            return subprocess.CompletedProcess(command, 1, body, "")
        body = json.dumps(
            {"type": "result", "is_error": False, "result": "claude says hi", "session_id": CLAUDE_SESSION}
        )
        return subprocess.CompletedProcess(command, 0, body, "")

    def service(self, engine="claude", dispatch=True):
        return Orchestrator(
            self.state, "linux", self.repo, self.exe, self.run_fake,
            dispatch=dispatch, engine=engine, clock=lambda: self.now,
        )

    def wait(self, service, state):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            item = service.status(ID1)
            if item and item["state"] == state:
                return item
            time.sleep(0.01)
        self.fail("turn did not reach " + state)

    def test_claude_engine_runs_print_mode_and_resumes_its_session(self):
        service = self.service()
        self.assertTrue(service.ping()["ok"])
        service.submit(ID1, "linux", "hello")
        self.assertEqual(self.wait(service, "replied")["reply"], "claude says hi")
        run = next(c for c in self.calls if "-p" in c)
        self.assertEqual(run[1:3], ["-p", "--output-format"])
        self.assertNotIn("exec", run)
        self.assertEqual(service.ledger.thread("linux"), CLAUDE_SESSION)
        service.submit(ID2, "linux", "again")
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not any("--resume" in c for c in self.calls):
            time.sleep(0.01)
        self.assertIn(CLAUDE_SESSION, next(c for c in self.calls if "--resume" in c))

    def agy_run(self, command, **kwargs):
        self.calls.append(list(command))
        if command[1:] == ["usage"]:
            return subprocess.CompletedProcess(command, 0, "", "")
        if self.limit_text:
            body = json.dumps(
                {"conversation_id": "", "status": "ERROR", "response": "", "error": self.limit_text}
            )
            return subprocess.CompletedProcess(command, 1, body, "error: " + self.limit_text)
        # Shape captured from agy 1.5.30 `--output-format json`.
        body = json.dumps(
            {"conversation_id": AGY_CONVERSATION, "status": "SUCCESS", "response": "PONG\n",
             "duration_seconds": 2.47, "num_turns": 1, "usage": {"total_tokens": 34590}}
        )
        return subprocess.CompletedProcess(command, 0, body, "")

    def test_agy_engine_pins_model_passes_prompt_and_resumes_conversation(self):
        service = Orchestrator(
            self.state, "linux", self.repo, self.exe, self.agy_run, engine="agy",
            clock=lambda: self.now,
        )
        self.assertTrue(service.ping()["ok"])
        service.submit(ID1, "linux", "hello")
        self.assertEqual(self.wait(service, "replied")["reply"], "PONG")
        run = next(c for c in self.calls if any(a.startswith("--print=") for a in c))
        self.assertEqual(run[run.index("--model") + 1], "gemini-4-hydrogen-high")
        self.assertEqual(run[run.index("--mode") + 1], "accept-edits")
        self.assertEqual(run[run.index("--output-format") + 1], "json")
        self.assertIn("--print=hello", run)
        self.assertNotIn("--conversation", run)
        self.assertEqual(service.ledger.thread("linux"), AGY_CONVERSATION)
        service.submit(ID2, "linux", "again")
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not any("--conversation" in c for c in self.calls):
            time.sleep(0.01)
        resumed = next(c for c in self.calls if "--conversation" in c)
        self.assertEqual(resumed[resumed.index("--conversation") + 1], AGY_CONVERSATION)

    def test_agy_quota_error_latches_lane_with_iso_reset_time(self):
        self.limit_text = "Gemini Models Five Hour Limit Remaining 0% resets 2026-12-14T23:14:56Z"
        self.now = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc).timestamp()
        service = Orchestrator(
            self.state, "linux", self.repo, self.exe, self.agy_run, engine="agy",
            clock=lambda: self.now,
        )
        service.submit(ID1, "linux", "hello")
        self.wait(service, "uncertain")
        self.assertEqual(service.ledger.data["unavailable"]["linux"], "usage limit reported")
        self.assertEqual(
            service.ledger.data["unavailable_until"]["linux"],
            int(datetime(2026, 12, 14, 23, 14, 56, tzinfo=timezone.utc).timestamp()),
        )

    def test_parseable_usage_limit_latch_expires_and_unparseable_persists(self):
        self.limit_text = "You've hit your weekly limit · resets 7pm (America/Los_Angeles)"
        service = self.service()
        service.submit(ID1, "linux", "hello")
        self.wait(service, "uncertain")
        until = service.ledger.data["unavailable_until"]["linux"]
        self.assertGreater(until, self.now)
        self.assertEqual(service.ledger.data["unavailable"]["linux"], "usage limit reported")
        self.assertFalse(service.ping())
        self.now = until + 1
        self.limit_text = None
        self.assertTrue(service.ping()["ok"])
        self.assertFalse(service.ledger.unavailable("linux"))
        self.assertNotIn("linux", service.ledger.data["unavailable_until"])

    def test_fresh_latch_without_reset_time_persists_until_operator_clears(self):
        self.limit_text = "You've hit your usage limit. Try again later."
        service = self.service()
        service.submit(ID1, "linux", "hello")
        self.wait(service, "uncertain")
        self.assertNotIn("linux", service.ledger.data["unavailable_until"])
        self.now += 10 * 86400
        self.limit_text = None
        self.assertFalse(service.ping())
        self.assertTrue(service.clear_unavailable(requeue=False))
        self.assertTrue(service.ping()["ok"])

    def test_reset_time_formats(self):
        now = 1_800_000_000.0
        self.assertEqual(parse_usage_limit_reset("usage limit reached|1800003600", now), 1_800_003_600)
        self.assertIsNone(parse_usage_limit_reset("usage limit reached|1700000000", now))
        self.assertIsNone(parse_usage_limit_reset("You've hit your usage limit.", now))
        stamp = parse_usage_limit_reset(
            "You've hit your usage limit. Try again at Dec 18th, 2030 8:37 PM.", now
        )
        self.assertGreater(stamp, now)
        self.assertEqual(
            parse_usage_limit_reset("resets 7pm (America/Los_Angeles)", 1_800_000_000.0) % 3600, 0
        )


def git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=cwd, check=True, capture_output=True, text=True,
    ).stdout.strip()


class AgentLoopTests(unittest.TestCase):
    """Real git worktrees and a real verify command; only the model engine is faked."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        (self.repo / "value.txt").write_text("bad\n")
        (self.repo / "check.py").write_text(
            "import sys\nsys.exit(0 if open('value.txt').read().strip() == 'good' else 1)\n"
        )
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "seed failing regression")
        self.base = git(self.repo, "rev-parse", "HEAD")
        self.state = self.root / "bearer"
        self.state.write_text(TOKEN)
        self.state.chmod(0o600)
        self.exe = self.root / "agent"
        self.exe.write_text("#!/bin/sh\nexit 0\n")
        self.exe.chmod(0o700)
        self.fix_on_attempt = 2
        self.turns = []
        self.engine_pass_fds = []
        self.die = False
        self.spawn_child = False
        self.child_process = None
        self.child_started = self.root / "engine-child-started"
        self.child_stop = self.root / "engine-child-stop"
        self.verify = f"{sys.executable} check.py"

    def tearDown(self):
        self.tmp.cleanup()

    def engine(self, command, **kwargs):
        if command[1:3] == ["auth", "status"]:
            return subprocess.CompletedProcess(command, 0, "", "")
        if self.spawn_child:
            self.engine_pass_fds.append(kwargs.get("pass_fds"))
            self.turns.append(Path(kwargs["cwd"]))
            child_code = (
                "import pathlib,sys,time;"
                "pathlib.Path(sys.argv[1]).write_text('started');"
                "stop=pathlib.Path(sys.argv[2]);"
                "\nwhile not stop.exists(): time.sleep(.02)"
            )
            self.child_process = subprocess.Popen(
                [sys.executable, "-c", child_code, str(self.child_started), str(self.child_stop)],
                pass_fds=tuple(kwargs.get("pass_fds", ())),
            )
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and not self.child_started.exists():
                time.sleep(0.02)
            if not self.child_started.exists():
                raise RuntimeError("synthetic engine child did not start")
            raise SystemExit
        if self.die:
            raise SystemExit
        self.engine_pass_fds.append(kwargs.get("pass_fds"))
        self.turns.append(Path(kwargs["cwd"]))
        if len(self.turns) >= self.fix_on_attempt:
            (Path(kwargs["cwd"]) / "value.txt").write_text("good\n")
        body = json.dumps(
            {"type": "result", "is_error": False, "result": "done", "session_id": CLAUDE_SESSION}
        )
        return subprocess.CompletedProcess(command, 0, body, "")

    def service(self):
        return Orchestrator(
            self.state, "linux", self.repo, self.exe, self.engine, engine="claude"
        )

    def finish(self, service, state):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            value = service.tasks.status(ID1)
            if value and value["state"] == state:
                return value
            time.sleep(0.02)
        self.fail(f"task did not reach {state}: {service.tasks.status(ID1)}")

    def spec(self, attempts=3):
        return {"acceptance": "value.txt must say good", "verify": self.verify, "max_attempts": attempts}

    def kinds(self, value):
        return [event["type"] for event in value["events"]]

    def test_incomplete_engine_result_cannot_authorize_verification(self):
        def incomplete(command, **kwargs):
            if command[1:3] in (["login", "status"], ["auth", "status"]):
                return subprocess.CompletedProcess(command, 0, "", "")
            (Path(kwargs["cwd"]) / "value.txt").write_text("good\n")
            return subprocess.CompletedProcess(command, 0, "unusable", "")

        for engine in ("codex", "claude", "agy"):
            with self.subTest(engine=engine):
                state = self.root / ("state-" + engine)
                state.write_text(TOKEN)
                state.chmod(0o600)
                service = Orchestrator(state, "linux", self.repo, self.exe, incomplete, engine=engine)
                # An earlier listener could exit after writing its reply but before cleanup.
                (service.ledger.directory / (ID1 + ".task-reply")).write_text("prior attempt")
                service.tasks.submit(ID1, "linux", self.spec(attempts=1))
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    value = service.tasks.status(ID1)
                    if value["state"] not in ("accepted", "running"):
                        break
                    time.sleep(0.02)
                self.assertNotIn("verify_started", self.kinds(value))
                self.assertEqual(value["state"], "interrupted")
                self.assertIsNone(value["result"])

    def test_unreadable_codex_task_reply_cannot_authorize_verification(self):
        def invalid_reply(command, **kwargs):
            if "-o" in command:
                self.turns.append(Path(kwargs["cwd"]))
                (self.turns[-1] / "value.txt").write_text("good\n")
                Path(command[command.index("-o") + 1]).write_bytes(b"\xff")
            return subprocess.CompletedProcess(command, 0, "", "")

        service = Orchestrator(self.state, "linux", self.repo, self.exe, invalid_reply, engine="codex")
        service.tasks.submit(ID1, "linux", self.spec(attempts=1))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            value = service.tasks.status(ID1)
            if value["state"] not in ("accepted", "running"):
                break
            time.sleep(0.02)
        self.assertEqual(value["state"], "interrupted", value)
        self.assertEqual(len(self.turns), 1)
        self.assertNotIn("verify_started", self.kinds(value))
        self.assertIsNone(value["result"])
        self.assertNotIn("explicit resume required", value["events"][-1]["note"])

    def test_failed_git_persistence_cannot_report_the_prior_commit_as_success(self):
        self.fix_on_attempt = 1
        service = self.service()
        git_run = service.tasks._git

        def reject_commit(*args, **kwargs):
            if args[0] == "commit":
                return subprocess.CompletedProcess(args, 1, "", "synthetic commit failure")
            return git_run(*args, **kwargs)

        with patch.object(service.tasks, "_git", side_effect=reject_commit):
            service.tasks.submit(ID1, "linux", self.spec())
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                result = service.tasks.status(ID1)
                if result["state"] not in ("accepted", "running"):
                    break
                time.sleep(0.02)
        self.assertEqual(result["state"], "failed", result)
        self.assertNotIn("succeeded", self.kinds(result))
        self.assertFalse(result["result"]["passed"])
        self.assertEqual(self.turns[0].joinpath("value.txt").read_text().strip(), "good")
        self.assertEqual(len(self.turns), 1)

    def test_failing_verify_retries_then_passes_in_a_separate_worktree(self):
        service = self.service()
        service.tasks.submit(ID1, "linux", self.spec())
        value = self.finish(service, "succeeded")
        self.assertEqual(
            self.kinds(value),
            ["accepted", "worktree_ready",
             "attempt_started", "engine_finished", "verify_started", "verify_failed", "retrying",
             "attempt_started", "engine_finished", "verify_started", "verify_passed", "succeeded"],
        )
        self.assertEqual([e["seq"] for e in value["events"]], list(range(1, 13)))
        self.assertTrue(value["result"]["passed"])
        self.assertIn("attempts", value["result"])
        self.assertEqual(value["attempts"], 2)
        self.assertTrue(all(turn != self.repo.resolve() for turn in self.turns))
        self.assertEqual((self.repo / "value.txt").read_text(), "bad\n")
        pinned = verify_pinned(self.repo, value["result"]["commit"], self.verify)
        self.assertTrue(pinned["passed"])
        self.assertEqual(pinned["commit"], value["result"]["commit"])
        self.assertFalse(verify_pinned(self.repo, self.base, self.verify)["passed"])
        self.assertEqual(service.tasks.status(ID1, since=10)["events"][0]["seq"], 11)

    def test_task_that_never_passes_verify_is_never_reported_as_success(self):
        self.fix_on_attempt = 99
        service = self.service()
        service.tasks.submit(ID1, "linux", self.spec(attempts=2))
        value = self.finish(service, "failed")
        self.assertEqual(value["attempts"], 2)
        self.assertFalse(value["result"]["passed"])
        self.assertNotIn("succeeded", self.kinds(value))

    def test_interrupted_worker_reconnects_and_resumes_without_losing_events(self):
        self.die = True
        service = self.service()
        service.tasks.submit(ID1, "linux", self.spec())
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not any(
            e["type"] == "attempt_started" for e in service.tasks.status(ID1)["events"]
        ):
            time.sleep(0.02)
        time.sleep(0.2)
        self.die = False
        restarted = self.service()
        seen = restarted.tasks.status(ID1)
        self.assertEqual(seen["state"], "interrupted")
        cursor = seen["next"]
        with self.assertRaises(ValueError):
            restarted.tasks.submit(ID1, "linux", self.spec(attempts=4))
        restarted.tasks.submit(ID1, "linux", self.spec())
        self.finish(restarted, "succeeded")
        later = [e["type"] for e in restarted.tasks.status(ID1, since=cursor)["events"]]
        self.assertEqual(later[0], "resumed")
        self.assertEqual(later[-1], "succeeded")

    def test_interrupted_task_resume_waits_for_inherited_child_lock(self):
        self.spawn_child = True
        original = self.service()
        original.tasks.submit(ID1, "linux", self.spec())
        try:
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and not self.child_started.exists():
                time.sleep(0.02)
            self.assertTrue(self.child_started.exists())
            original.tasks.worker.join(timeout=3)
            self.assertFalse(original.tasks.worker.is_alive())
            self.assertTrue(self.child_process.poll() is None)
            engine_calls_before_resume = list(self.turns)

            probe_fd = os.open(original.tasks.directory / (ID1 + ".lock"), os.O_RDWR)
            try:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(probe_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(probe_fd)

            self.spawn_child = False
            restarted = self.service()
            self.assertEqual(restarted.tasks.status(ID1)["state"], "interrupted")
            restarted.tasks.submit(ID1, "linux", self.spec())
            deferred = restarted.tasks.status(ID1)
            self.assertEqual(deferred["state"], "interrupted")
            self.assertEqual(deferred["events"][-1]["type"], "resume_deferred")
            deferred_cursor = deferred["next"]
            self.assertEqual(restarted.tasks.queue.qsize(), 0)

            save_event = restarted.tasks._event
            failed_deferral_save = False

            def fail_deferral_save_once(record, kind, state=None, **fields):
                nonlocal failed_deferral_save
                if record["id"] == ID1 and kind == "resume_deferred" and not failed_deferral_save:
                    failed_deferral_save = True
                    raise OSError(errno.ENOSPC, "synthetic deferral save failure")
                return save_event(record, kind, state, **fields)

            with patch.object(
                restarted.tasks, "_event", side_effect=fail_deferral_save_once
            ):
                restarted.tasks.submit(ID1, "linux", self.spec())
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    value = restarted.tasks.status(ID1)
                    if value["state"] in ("interrupted", "failed"):
                        break
                    time.sleep(0.02)
            self.assertEqual(value["state"], "interrupted")
            self.assertEqual(self.turns, engine_calls_before_resume)
            self.assertEqual(value["attempts"], 1)
            self.assertTrue(failed_deferral_save, value)
            self.assertNotIn("failed", [event["type"] for event in value["events"]])
            self.assertNotIn("resumed", [event["type"] for event in value["events"]])
            self.assertEqual(value["events"][-1]["type"], "resume_deferred")
            self.assertEqual(value["next"], deferred_cursor)
        finally:
            if self.child_process is not None:
                self.child_stop.touch()
                self.child_process.wait(timeout=3)

        restarted.tasks.submit(ID1, "linux", self.spec())
        self.assertTrue(self.finish(restarted, "succeeded")["result"]["passed"])
        self.assertEqual(len(self.engine_pass_fds), 2)
        self.assertTrue(all(value for value in self.engine_pass_fds))

    def test_task_lock_errors_do_not_accept_or_queue_task(self):
        service = self.service()
        scenarios = ("enospc", "unsafe", "flock", "save")
        for scenario in scenarios:
            with self.subTest(scenario=scenario):
                identifier = str(uuid.uuid4())
                lock_path = service.tasks.directory / (identifier + ".lock")
                if scenario == "unsafe":
                    lock_path.write_text("unsafe fixture")
                    lock_path.chmod(0o644)

                real_open = os.open

                def open_lock(path, flags, mode=0o777):
                    if Path(path) == lock_path and scenario == "enospc":
                        raise OSError(errno.ENOSPC, "synthetic lock creation disk full")
                    return real_open(path, flags, mode)

                with patch.object(orchestrator_module.os, "open", side_effect=open_lock):
                    if scenario == "flock":
                        with patch.object(
                            orchestrator_module.fcntl, "flock",
                            side_effect=OSError(errno.EIO, "synthetic flock failure"),
                        ):
                            with self.assertRaises(AdapterError):
                                service.tasks.submit(identifier, "linux", self.spec())
                    elif scenario == "save":
                        with patch.object(
                            service.tasks, "_event",
                            side_effect=OSError(errno.ENOSPC, "synthetic accepted record disk full"),
                        ):
                            with self.assertRaises(AdapterError):
                                service.tasks.submit(identifier, "linux", self.spec())
                    else:
                        with self.assertRaises(AdapterError):
                            service.tasks.submit(identifier, "linux", self.spec())

                self.assertIsNone(service.tasks.status(identifier))
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline and service.tasks.queue.qsize():
                    time.sleep(0.02)
                self.assertEqual(service.tasks.queue.qsize(), 0)
        self.assertEqual(self.turns, [])

    def test_enqueue_failure_does_not_accept_fresh_task(self):
        fresh = self.service()
        with patch.object(fresh.tasks.queue, "put", side_effect=MemoryError("synthetic queue full")):
            with self.assertRaises(AdapterError):
                fresh.tasks.submit(ID1, "linux", self.spec())
        self.assertIsNone(fresh.tasks.status(ID1))
        self.assertEqual(fresh.tasks.queue.qsize(), 0)

    def test_enqueue_failure_preserves_interrupted_task(self):
        self.die = True
        original = self.service()
        original.tasks.submit(ID2, "linux", self.spec())
        original.tasks.worker.join(timeout=3)
        self.assertFalse(original.tasks.worker.is_alive())
        self.die = False
        restarted = self.service()
        self.assertEqual(restarted.tasks.status(ID2)["state"], "interrupted")
        with patch.object(restarted.tasks.queue, "put", side_effect=MemoryError("synthetic queue full")):
            with self.assertRaises(AdapterError):
                restarted.tasks.submit(ID2, "linux", self.spec())
        value = restarted.tasks.status(ID2)
        self.assertEqual(value["state"], "interrupted")
        self.assertNotIn("resumed", [event["type"] for event in value["events"]])
        self.assertEqual(restarted.tasks.queue.qsize(), 0)
        self.assertEqual(self.turns, [])

    def test_task_lock_fstat_error_is_reported_as_adapter_error(self):
        service = self.service()
        with patch.object(
            orchestrator_module.os, "fstat", side_effect=OSError(errno.EIO, "synthetic fstat failure")
        ):
            with self.assertRaises(AdapterError):
                service.tasks.submit(ID1, "linux", self.spec())
        self.assertIsNone(service.tasks.status(ID1))
        self.assertEqual(service.tasks.queue.qsize(), 0)

    def test_unpersisted_failure_is_interrupted_until_explicit_resume(self):
        service = self.service()
        save_record = service.tasks._save
        create_worktree = service.tasks._worktree
        save_count = 0

        def fail_work(record, pass_fds=()):
            if record["id"] == ID1:
                raise OSError(errno.ENOSPC, "synthetic task work failure")
            return create_worktree(record, pass_fds)

        def fail_terminal_save(record):
            nonlocal save_count
            if record["id"] == ID1:
                save_count += 1
                if save_count >= 3:
                    raise OSError(errno.ENOSPC, "synthetic task state disk full")
            return save_record(record)

        with patch.object(
            service.tasks, "_worktree", side_effect=fail_work
        ), patch.object(service.tasks, "_save", side_effect=fail_terminal_save):
            service.tasks.submit(ID1, "linux", self.spec())
            value = self._wait_for_task_state(service, ID1)
            self.assertEqual(value["state"], "interrupted")
            self.assertEqual(service.tasks._load(ID1)["state"], "running")

        self.assertEqual(value["state"], "interrupted")
        self.assertIsNone(value["result"])
        self.assertEqual(value["attempts"], 0)
        self.assertEqual(self.turns, [])
        self.assertEqual(service.tasks.queue.qsize(), 0)

        durable = service.tasks.status(ID1)
        self.assertEqual(durable["state"], "interrupted")
        self.assertEqual(service.tasks._load(ID1)["state"], "interrupted")
        service.tasks.submit(ID1, "linux", self.spec())
        self.assertTrue(self.finish(service, "succeeded")["result"]["passed"])

    def test_initial_task_record_read_failure_keeps_work_recoverable(self):
        service = self.service()
        load_record = service.tasks._load
        failed_read = False

        def fail_initial_read_once(identifier):
            nonlocal failed_read
            record = load_record(identifier)
            if identifier == ID1 and record and record["state"] == "accepted" and not failed_read:
                failed_read = True
                raise TaskRecordUnavailable("synthetic transient record read failure")
            return record

        with patch.object(service.tasks, "_load", side_effect=fail_initial_read_once):
            service.tasks.submit(ID1, "linux", self.spec())
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and not failed_read:
                time.sleep(0.02)
            self.assertTrue(failed_read)
            time.sleep(0.05)
            self.assertTrue(service.tasks.worker.is_alive())
            value = service.tasks.status(ID1)

        self.assertEqual(value["state"], "interrupted")
        self.assertEqual(value["attempts"], 0)
        self.assertEqual(self.turns, [])
        service.tasks.submit(ID1, "linux", self.spec())
        self.assertTrue(self.finish(service, "succeeded")["result"]["passed"])

    def test_malformed_task_record_is_not_reported_as_missing(self):
        service = self.service()
        path = service.tasks._path(ID1)
        path.write_bytes(b"{broken")
        with self.assertRaises(TaskRecordUnavailable):
            service.tasks.status(ID1)
        with self.assertRaises(TaskRecordUnavailable):
            service.tasks.submit(ID1, "linux", self.spec())

        path.write_text(json.dumps({
            "id": ID1,
            "lane": "linux",
            "spec": self.spec(),
            "state": "interrupted",
            "attempts": 0,
            "max_attempts": 3,
            "result": None,
            "thread": None,
            "events": [{"seq": 1, "ts": 1, "type": "accepted"}],
        }))
        value = service.tasks.status(ID1)
        self.assertEqual(value["state"], "interrupted")
        self.assertEqual(self.turns, [])
        service.tasks.submit(ID1, "linux", self.spec())
        self.assertTrue(self.finish(service, "succeeded")["result"]["passed"])

    def test_malformed_persisted_fields_and_events_are_rejected_before_enqueue(self):
        service = self.service()
        record = {
            "id": ID1,
            "lane": "linux",
            "spec": self.spec(),
            "state": "interrupted",
            "attempts": 0,
            "max_attempts": 3,
            "result": None,
            "thread": None,
            "events": [{"seq": 1, "ts": 1, "type": "accepted"}],
        }
        malformed_records = []
        missing_result = dict(record)
        missing_result.pop("result")
        malformed_records.append(missing_result)
        malformed_events = dict(record)
        malformed_events["events"] = [{}]
        malformed_records.append(malformed_events)
        noncontiguous_events = dict(record)
        noncontiguous_events["events"] = [
            {"seq": 2, "ts": 1, "type": "accepted"}
        ]
        malformed_records.append(noncontiguous_events)
        inconsistent_attempt_limit = dict(record)
        inconsistent_attempt_limit["spec"] = dict(record["spec"], max_attempts=2)
        malformed_records.append(inconsistent_attempt_limit)
        boolean_attempts = dict(record, attempts=True)
        malformed_records.append(boolean_attempts)

        for malformed in malformed_records:
            service.tasks._path(ID1).write_text(json.dumps(malformed))
            with self.subTest(record=malformed):
                with self.assertRaises(TaskRecordUnavailable):
                    service.tasks.status(ID1)
                with self.assertRaises(TaskRecordUnavailable):
                    service.tasks.submit(ID1, "linux", self.spec())
                self.assertEqual(service.tasks.queue.qsize(), 0)
        self.assertEqual(self.turns, [])

    def test_exhausted_interrupted_task_does_not_advertise_unexecutable_resume(self):
        service = self.service()
        record = {
            "id": ID1,
            "lane": "linux",
            "spec": self.spec(attempts=1),
            "state": "interrupted",
            "attempts": 1,
            "max_attempts": 1,
            "result": None,
            "thread": None,
            "events": [
                {"seq": 1, "ts": 1, "type": "accepted"},
                {"seq": 2, "ts": 2, "type": "attempt_started"},
                {"seq": 3, "ts": 3, "type": "interrupted"},
            ],
        }
        service.tasks._save(record)

        with patch.object(service.tasks, "_save", side_effect=OSError("disk full")):
            with self.assertRaises(LaneUnavailable):
                service.tasks.submit(ID1, "linux", self.spec(attempts=1))
        self.assertEqual(service.tasks.status(ID1)["next"], 3)
        first = service.tasks.submit(ID1, "linux", self.spec(attempts=1))
        second = service.tasks.submit(ID1, "linux", self.spec(attempts=1))

        self.assertEqual(first["state"], "interrupted")
        self.assertEqual(first["attempts"], 1)
        self.assertIsNone(first["result"])
        self.assertEqual(first, second)
        self.assertEqual(self.kinds(first)[-1], "resume_unavailable")
        self.assertIn("no attempts remain", first["events"][-1]["note"])
        self.assertEqual(service.tasks.queue.qsize(), 0)
        self.assertEqual(self.turns, [])

    def test_cold_recovery_clears_stale_success_result_from_running_record(self):
        service = self.service()
        record = {
            "id": ID1,
            "lane": "linux",
            "spec": self.spec(),
            "state": "running",
            "attempts": 1,
            "max_attempts": 3,
            "result": {"passed": True, "commit": "stale"},
            "thread": None,
            "events": [
                {"seq": 1, "ts": 1, "type": "accepted"},
                {"seq": 2, "ts": 2, "type": "attempt_started"},
                {"seq": 3, "ts": 3, "type": "verify_passed"},
            ],
        }
        service.tasks._save(record)

        recovered = self.service().tasks.status(ID1)

        self.assertEqual(recovered["state"], "interrupted")
        self.assertIsNone(recovered["result"])
        self.assertEqual(self.turns, [])

    def test_failed_record_does_not_project_a_stale_success_result(self):
        service = self.service()
        record = {
            "id": ID1,
            "lane": "linux",
            "spec": self.spec(),
            "state": "failed",
            "attempts": 1,
            "max_attempts": 3,
            "result": {"passed": True, "commit": "stale"},
            "thread": None,
            "events": [{"seq": 1, "ts": 1, "type": "failed"}],
        }
        service.tasks._save(record)

        recovered = service.tasks.status(ID1)

        self.assertEqual(recovered["state"], "failed")
        self.assertIsNone(recovered["result"])
        self.assertEqual(self.turns, [])

    def test_json_numeric_decode_errors_are_reported_as_unavailable_records(self):
        service = self.service()
        path = service.tasks._path(ID1)
        path.write_text("{" + "\"id\": " + "9" * 5000 + "}")
        with self.assertRaises(TaskRecordUnavailable):
            service.tasks.status(ID1)
        self.assertEqual(service.tasks.queue.qsize(), 0)

    def test_recovery_marker_does_not_reopen_terminal_task(self):
        service = self.service()
        service.tasks.submit(ID1, "linux", self.spec())
        succeeded = self.finish(service, "succeeded")
        calls_before_recovery = list(self.turns)
        service.tasks._remember_interrupted_id(ID1, "simulated transient startup read")

        recovered = service.tasks.status(ID1)
        self.assertEqual(recovered["state"], "succeeded")
        self.assertEqual(recovered["result"], succeeded["result"])
        self.assertEqual(recovered["next"], succeeded["next"])
        self.assertEqual(service.tasks.submit(ID1, "linux", self.spec())["state"], "succeeded")
        self.assertEqual(self.turns, calls_before_recovery)

    def test_failed_interruption_save_does_not_fabricate_event_cursors(self):
        self.die = True
        service = self.service()
        service.tasks.submit(ID1, "linux", self.spec())
        service.tasks.worker.join(timeout=3)
        self.assertFalse(service.tasks.worker.is_alive())
        durable = service.tasks._load(ID1)
        self.assertEqual(durable["state"], "running")
        self.assertEqual(durable["attempts"], 1)
        cursor = durable["events"][-1]["seq"]

        save_record = service.tasks._save
        failed_save = False

        def fail_interruption_save_once(record):
            nonlocal failed_save
            if record["id"] == ID1 and not failed_save:
                failed_save = True
                raise OSError(errno.ENOSPC, "synthetic interruption save failure")
            return save_record(record)

        with patch.object(service.tasks, "_save", side_effect=fail_interruption_save_once):
            with self.assertRaises(OSError):
                service.tasks._event(
                    durable, "interrupted", "interrupted", note="synthetic recovery"
                )
            service.tasks._remember_interrupted(durable, "synthetic recovery")
            visible = service.tasks.status(ID1)

        self.assertEqual(visible["state"], "interrupted")
        self.assertEqual(visible["attempts"], 1)
        self.assertEqual(visible["next"], cursor + 1)
        self.assertEqual([event["seq"] for event in visible["events"]], list(range(1, cursor + 2)))
        self.assertEqual(
            sum(event["type"] == "interrupted" for event in visible["events"]), 1
        )

    def test_record_read_failure_recovery_uses_latest_attempt_and_cursor(self):
        service = self.service()
        original_run = service.run
        original_load = service.tasks._load
        fail_engine = True
        fail_read = True

        def engine_once_fails(command, **kwargs):
            nonlocal fail_engine
            if fail_engine:
                fail_engine = False
                raise RuntimeError("synthetic engine result was interrupted")
            return original_run(command, **kwargs)

        def read_after_attempt_fails_once(identifier):
            nonlocal fail_read
            record = original_load(identifier)
            if (
                identifier == ID1
                and fail_read
                and record
                and any(event["type"] == "attempt_started" for event in record["events"])
            ):
                fail_read = False
                raise TaskRecordUnavailable("synthetic transient record read failure")
            return record

        service.run = engine_once_fails
        with patch.object(service.tasks, "_load", side_effect=read_after_attempt_fails_once):
            service.tasks.submit(ID1, "linux", self.spec())
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and fail_read:
                time.sleep(0.02)
            self.assertFalse(fail_read)
            value = service.tasks.status(ID1)

        event_types = [event["type"] for event in value["events"]]
        self.assertEqual(value["state"], "interrupted")
        self.assertEqual(value["attempts"], 1)
        self.assertIn("attempt_started", event_types)
        self.assertEqual(event_types[-1], "interrupted")
        self.assertEqual([event["seq"] for event in value["events"]], list(range(1, value["next"] + 1)))
        self.assertEqual(self.turns, [])
        service.tasks.submit(ID1, "linux", self.spec())
        result = self.finish(service, "succeeded")
        self.assertEqual(result["attempts"], 3)

    def test_failure_record_persistence_error_does_not_stop_next_task(self):
        service = self.service()
        save_event = service.tasks._event
        create_worktree = service.tasks._worktree

        def fail_first_worktree(record, pass_fds=()):
            if record["id"] == ID1:
                raise OSError(errno.ENOSPC, "synthetic worktree setup disk full")
            return create_worktree(record, pass_fds)

        def event_with_failed_save(record, kind, state=None, **fields):
            if record["id"] == ID1 and kind == "failed":
                raise OSError(errno.ENOSPC, "synthetic terminal record disk full")
            return save_event(record, kind, state, **fields)

        with patch.object(
            service.tasks, "_worktree", side_effect=fail_first_worktree
        ), patch.object(service.tasks, "_event", side_effect=event_with_failed_save):
            service.tasks.submit(ID1, "linux", self.spec())
            service.tasks.submit(ID2, "linux", self.spec())
            later = self._wait_for_task_state(service, ID2)
            failed = service.tasks.status(ID1)

        self.assertEqual(later["state"], "succeeded")
        self.assertTrue(later["result"]["passed"])
        self.assertEqual(failed["state"], "interrupted")
        self.assertIsNone(failed["result"])
        self.assertEqual(failed["attempts"], 0)
        self.assertTrue(self.turns)
        self.assertTrue(all(path.name == ID2 for path in self.turns))

    def _wait_for_task_state(self, service, identifier):
        deadline = time.monotonic() + 20
        value = service.tasks.status(identifier)
        while time.monotonic() < deadline and value["state"] not in (
            "failed", "interrupted", "succeeded"
        ):
            time.sleep(0.02)
            value = service.tasks.status(identifier)
        return value

    def test_http_task_ops_and_unconfigured_decision_delivery(self):
        service = self.service()
        server = ThreadingHTTPServer(("127.0.0.1", 0), create_handler(service))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def post(body):
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.server_port}/v1/chat",
                data=json.dumps(body).encode(),
                headers={"Authorization": "Bearer " + TOKEN},
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=5) as response:
                return json.load(response)

        accepted = post({"op": "task", "lane": "linux", "id": ID1, **self.spec()})
        self.assertEqual(accepted["state"], "accepted")
        self.finish(service, "succeeded")
        self.assertEqual(post({"op": "task_status", "lane": "linux", "id": ID1})["state"], "succeeded")
        head = "a" * 40
        result = post(
            {"op": "decisions", "lane": "linux",
             "requests": [{"repository": "o/r", "number": 1, "head": head}]}
        )
        self.assertEqual(
            result["delivery"], {"ios_push": "unconfigured", "instinct_imessage": "unconfigured"}
        )
        self.assertEqual(len(result["pending"]), 1)


if __name__ == "__main__":
    unittest.main()
