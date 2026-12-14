import json
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from scripts.mairon_orchestrator import AdapterError, Orchestrator, create_handler

TOKEN = "a" * 48
ID1 = "11111111-1111-4111-8111-111111111111"
ID2 = "22222222-2222-4222-8222-222222222222"
THREAD1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
THREAD2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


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

    def __call__(self, command, **kwargs):
        with self.lock:
            self.calls.append((list(command), dict(kwargs)))
            index = len([call for call in self.calls if "exec" in call[0]]) - 1
        if command[1:3] == ["login", "status"]:
            return subprocess.CompletedProcess(command, self.returncode, "", "")
        if self.block:
            self.started.set()
            self.release.wait(2)
        output = Path(command[command.index("-o") + 1])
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
        request = urllib.request.Request(
            self.url,
            data=json.dumps(body).encode(),
            headers={
                "Authorization": "Bearer " + token,
                "Content-Type": "application/json",
            },
            method="POST",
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

    def test_ping_authenticates_and_checks_the_configured_codex_login(self):
        self.assertEqual(self.post({"op": "ping", "lane": "mac"}, "wrong")[0], 401)
        self.assertEqual(self.post({"op": "ping", "lane": "mac"}), (200, {"ok": True}))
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
        self.assertEqual(len([c for c, _ in self.fake.calls if "exec" in c]), 1)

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
        self.assertEqual([command[1:] for command, _ in self.fake.calls], [["login", "status"]])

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


if __name__ == "__main__":
    unittest.main()
