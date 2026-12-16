"""Real subprocess-tree coverage for the Mairon task lock lifetime."""

import fcntl
import io
import json
import os
import select
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

from scripts import mairon_orchestrator
from scripts.mairon_orchestrator import (
    Orchestrator, TaskRunner, _TaskCommandResult, _TaskExecutionAmbiguous,
    _run_task_subprocess,
    _task_process_supervisor,
)


ROOT = Path(__file__).resolve().parents[1]
TASK_ID = "11111111-1111-4111-8111-111111111111"
VERIFY_TASK_ID = "22222222-2222-4222-8222-222222222222"
SESSION_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


class TaskProcessLifetimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="mairon-task-lifetime-")
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git(self.repo, "init", "-q")
        (self.repo / "value.txt").write_text("bad\n")
        (self.repo / "check.py").write_text(
            "import pathlib,sys; sys.exit(0 if pathlib.Path('value.txt').read_text().strip() == 'good' else 1)\n"
        )
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                 "commit", "-q", "-m", "seed")
        self.state = self.root / "bearer"
        self.state.write_text("a" * 48)
        self.state.chmod(0o600)
        self.started = self.root / "descendant-started"
        self.finished = self.root / "descendant-finished"
        self.launcher_exited = self.root / "launcher-exited"
        self.listener_exit = self.root / "listener-exit"
        self.launcher_pid = self.root / "launcher-pid"
        self.descendant_pid = self.root / "descendant-pid"
        self.stop = self.root / "stop-descendant"
        self.verify_finished = None
        self.verify_stop = None

        child_code = (
            "import pathlib,sys,time; "
            "started,finished,stop=map(pathlib.Path,sys.argv[1:]); "
            "started.write_text('started'); "
            "exec(\"while not stop.exists(): time.sleep(.01)\"); "
            "finished.write_text('finished')"
        )
        launcher = self.root / "engine-launcher"
        launcher.write_text(
            "#!/usr/bin/env python3\n"
            "import json,os,pathlib,subprocess,sys\n"
            f"child=subprocess.Popen([sys.executable, '-c', {child_code!r}, {str(self.started)!r}, {str(self.finished)!r}, {str(self.stop)!r}], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
            f"pathlib.Path({str(self.descendant_pid)!r}).write_text(str(child.pid))\n"
            f"pathlib.Path({str(self.launcher_pid)!r}).write_text(str(os.getpid()))\n"
            "print(json.dumps({'type':'result','is_error':False,'result':'done','session_id':"
            f"{SESSION_ID!r}" + "}), flush=True)\n"
            f"pathlib.Path({str(self.launcher_exited)!r}).write_text('exited')\n"
        )
        launcher.chmod(0o700)
        self.launcher = launcher
        self.listener = None
        self.restarted = None
        self.engine_calls = []

    def tearDown(self):
        self.listener_exit.touch(exist_ok=True)
        if self.listener is not None and self.listener.poll() is None:
            self.listener.terminate()
            self.listener.wait(timeout=3)
        self.stop.touch(exist_ok=True)
        if self.verify_stop is not None:
            self.verify_stop.touch(exist_ok=True)
        # The launcher may finish before the child writes its first marker.
        if self.descendant_pid.exists() or self.started.exists():
            self.wait_for_path(self.finished)
        if self.verify_finished is not None and (self.root / "verify-spawned-once").exists():
            self.wait_for_path(self.verify_finished)
        if self.restarted is not None:
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                record = self.restarted.tasks.status(TASK_ID)
                if record and record["state"] in ("succeeded", "failed", "interrupted"):
                    break
                time.sleep(0.01)
        self.tmp.cleanup()

    @staticmethod
    def git(cwd, *args):
        return subprocess.run(
            ["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
            cwd=cwd, check=True, capture_output=True, text=True,
        ).stdout.strip()

    def spec(self):
        return {
            "acceptance": "value.txt must say good",
            "verify": f"{sys.executable} check.py",
            "max_attempts": 2,
        }

    def start_listener(self):
        code = """
import os,pathlib,sys,time
from scripts.mairon_orchestrator import Orchestrator
state,repo,engine,listener_exit=sys.argv[1:]
service=Orchestrator(state,'linux',repo,codex=engine,engine='claude')
service._interpret=lambda result,output: os._exit(0)
service.tasks.submit('11111111-1111-4111-8111-111111111111','linux',{
  'acceptance':'value.txt must say good','verify':sys.executable+' check.py','max_attempts':2
})
while not pathlib.Path(listener_exit).exists(): time.sleep(.01)
"""
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        self.listener = subprocess.Popen(
            [sys.executable, "-c", code, str(self.state), str(self.repo), str(self.launcher), str(self.listener_exit)],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    def wait_for_path(self, path, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if path.exists():
                return
            time.sleep(0.01)
        record = self.state.parent / ("." + self.state.name + ".orchestrator") / "tasks" / (TASK_ID + ".json")
        detail = record.read_text() if record.exists() else "task record missing"
        self.fail(f"expected subprocess marker did not appear: {path.name}; task={detail}")

    def wait_pid_gone(self, path, timeout=4):
        pid = int(path.read_text())
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.01)
        self.fail("engine launcher did not exit")

    def probe_lock_until_free(self, runner, identifier=TASK_ID, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            fd = runner._claim_task_lock(identifier)
            if fd is not None:
                os.close(fd)
                return
            time.sleep(0.02)
        self.fail("task lock stayed held after all task descendants exited")

    def test_default_popen_descendant_keeps_same_id_resume_deferred_after_listener_exit(self):
        self.start_listener()
        self.wait_for_path(self.started)
        self.wait_for_path(self.launcher_exited)
        self.wait_pid_gone(self.launcher_pid)

        # The launcher exited, but its default-Popen child remains in the process tree.
        self.listener_exit.touch()
        self.listener.wait(timeout=5)
        self.restarted = Orchestrator(
            self.state, "linux", self.repo, codex=self.launcher, engine="claude",
            run=self.resumed_engine,
        )
        record = self.restarted.tasks.status(TASK_ID)
        self.assertEqual(record["state"], "interrupted", record)
        self.assertEqual(record["attempts"], 1)

        deferred = self.restarted.tasks.submit(TASK_ID, "linux", self.spec())
        self.assertEqual(deferred["state"], "interrupted")
        self.assertEqual(deferred["events"][-1]["type"], "resume_deferred")
        self.assertEqual(self.engine_calls, [], "a held task must not automatically replay")

        self.stop.touch()
        self.wait_for_path(self.finished)
        self.probe_lock_until_free(self.restarted.tasks)
        resumed = self.restarted.tasks.submit(TASK_ID, "linux", self.spec())
        self.assertEqual(resumed["events"][-1]["type"], "resumed")
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            result = self.restarted.tasks.status(TASK_ID)
            if result["state"] == "succeeded":
                break
            time.sleep(0.01)
        self.assertEqual(result["state"], "succeeded", result)
        self.assertEqual(len(self.engine_calls), 1)

    def test_verify_descendant_defers_commit_and_resume_until_group_exit(self):
        start = self.root / "verify-descendant-started"
        finished = self.root / "verify-descendant-finished"
        stop = self.root / "stop-verify-descendant"
        self.verify_finished, self.verify_stop = finished, stop
        once = self.root / "verify-spawned-once"
        child_code = (
            "import pathlib,sys,time; "
            "started,finished,stop=map(pathlib.Path,sys.argv[1:]); "
            "started.write_text('started'); "
            "exec(\"while not stop.exists(): time.sleep(.01)\"); "
            "finished.write_text('finished')"
        )
        verify_script = self.repo / "verify_lifetime.py"
        verify_script.write_text(
            "import pathlib,subprocess,sys\n"
            "start,finished,stop,once=map(pathlib.Path,sys.argv[1:])\n"
            "if not once.exists():\n"
            "  once.write_text('1')\n"
            f"  child=subprocess.Popen([sys.executable,'-c',{child_code!r},str(start),str(finished),str(stop)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n"
            "sys.exit(0 if pathlib.Path('value.txt').read_text().strip() == 'good' else 1)\n"
        )
        self.git(self.repo, "add", "verify_lifetime.py")
        self.git(self.repo, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                 "commit", "-q", "-m", "seed verifier process fixture")

        def engine(command, **kwargs):
            self.engine_calls.append(list(command))
            (Path(kwargs["cwd"]) / "value.txt").write_text("good\n")
            return subprocess.CompletedProcess(
                command, 0,
                json.dumps({"type": "result", "is_error": False, "result": "done", "session_id": SESSION_ID}) + "\n",
                "",
            )

        service = Orchestrator(self.state, "linux", self.repo, codex=self.launcher, run=engine, engine="claude")
        spec = {
            "acceptance": "value.txt must say good",
            "verify": f"{sys.executable} verify_lifetime.py {start} {finished} {stop} {once}",
            "max_attempts": 2,
        }
        service.tasks.submit(VERIFY_TASK_ID, "linux", spec)
        deadline = time.monotonic() + 6
        record = None
        while time.monotonic() < deadline:
            record = service.tasks.status(VERIFY_TASK_ID)
            if record and record["state"] == "interrupted":
                break
            time.sleep(0.01)
        self.assertIsNotNone(record)
        self.assertEqual(record["state"], "interrupted", record)
        self.assertIn("verify", record["events"][-1].get("phase", ""))
        self.assertIsNone(record["result"])
        self.assertNotIn("succeeded", [event["type"] for event in record["events"]])

        reopened = Orchestrator(self.state, "linux", self.repo, codex=self.launcher, run=engine, engine="claude")
        deferred = reopened.tasks.submit(VERIFY_TASK_ID, "linux", spec)
        self.assertEqual(deferred["events"][-1]["type"], "resume_deferred")
        self.assertEqual(len(self.engine_calls), 1)

        stop.touch()
        self.wait_for_path(finished)
        self.probe_lock_until_free(reopened.tasks, VERIFY_TASK_ID)
        resumed = reopened.tasks.submit(VERIFY_TASK_ID, "linux", spec)
        self.assertEqual(resumed["events"][-1]["type"], "resumed")
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            result = reopened.tasks.status(VERIFY_TASK_ID)
            if result["state"] == "succeeded":
                break
            time.sleep(0.01)
        self.assertEqual(result["state"], "succeeded", result)
        self.assertEqual(len(self.engine_calls), 2)

    def test_direct_timeout_is_preserved_and_supervisor_releases_task_lock(self):
        lock_path = self.root / "verify-timeout.lock"
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        command = [sys.executable, "-c", "import time; print('started', flush=True); time.sleep(10)"]
        try:
            with self.assertRaises(subprocess.TimeoutExpired) as timeout:
                _run_task_subprocess(
                    subprocess.run, command, lock_fd,
                    cwd=self.root, capture_output=True, text=True, timeout=0.1,
                    check=False, pass_fds=(lock_fd,),
                )
            self.assertEqual(timeout.exception.timeout, 0.1)
            self.assertIn(b"started", timeout.exception.output)
        finally:
            os.close(lock_fd)

        probe = "import fcntl,os,sys; fd=os.open(sys.argv[1],os.O_RDWR); fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)"
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            check = subprocess.run([sys.executable, "-c", probe, str(lock_path)], check=False)
            if check.returncode == 0:
                return
            time.sleep(0.02)
        self.fail("timed-out child/supervisor were not reaped and task lock stayed held")

    def test_supervisor_spawn_error_releases_inherited_task_lock(self):
        lock_path = self.root / "spawn-error.lock"
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            with self.assertRaises(FileNotFoundError):
                _run_task_subprocess(
                    subprocess.run, [str(self.root / "missing-engine")], lock_fd,
                    cwd=self.root, capture_output=True, text=True, timeout=None,
                    check=False, pass_fds=(lock_fd,),
                )
        finally:
            os.close(lock_fd)

        probe = "import fcntl,os,sys; fd=os.open(sys.argv[1],os.O_RDWR); fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)"
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            check = subprocess.run([sys.executable, "-c", probe, str(lock_path)], check=False)
            if check.returncode == 0:
                return
            time.sleep(0.02)
        self.fail("failed supervisor remained alive with the inherited task lock")

    def test_interruption_save_failure_never_runs_verify_or_succeeds(self):
        verify_marker = self.root / "verify-ran-after-interruption-save-failed"
        verify = f"{sys.executable} -c \"from pathlib import Path; Path('{verify_marker}').write_text('ran')\""
        service = Orchestrator(
            self.state, "linux", self.repo, codex=self.launcher, engine="claude", dispatch=False
        )
        service.tasks = TaskRunner(service)
        original_event = service.tasks._event

        def fail_interruption_save(record, kind, *args, **kwargs):
            if kind == "interrupted":
                raise OSError("synthetic ENOSPC while saving interruption")
            return original_event(record, kind, *args, **kwargs)

        service.tasks._event = fail_interruption_save
        record = {
            "id": TASK_ID, "lane": "linux",
            "spec": {"acceptance": "synthetic", "verify": verify, "max_attempts": 2},
            "state": "running", "attempts": 1, "max_attempts": 2,
            "result": None, "thread": None, "events": [],
        }
        (service.ledger.directory / "worktrees").mkdir(mode=0o700, exist_ok=True)
        (service.ledger.directory / "worktrees" / TASK_ID).symlink_to(self.repo)
        task_lock = service.tasks._claim_task_lock(TASK_ID)
        with mock.patch(
            "scripts.mairon_orchestrator._run_task_subprocess",
            side_effect=[
                _TaskCommandResult(None, descendants_active=True),
                _TaskCommandResult(subprocess.CompletedProcess(["verify"], 0, "", "")),
            ],
        ) as run_command:
            service.tasks._run_locked(TASK_ID, record, task_lock)
        os.close(task_lock)

        self.assertEqual(run_command.call_count, 1)
        pending = service.tasks.status(TASK_ID)
        self.assertFalse(verify_marker.exists(), pending)
        self.assertEqual(pending["state"], "interrupted", pending)
        self.assertNotIn("succeeded", [event["type"] for event in pending["events"]])

    def test_lost_supervisor_result_keeps_task_interrupted_without_verify(self):
        verify_marker = self.root / "verify-ran-after-supervisor-eof"
        verify = f"{sys.executable} -c \"from pathlib import Path; Path('{verify_marker}').write_text('ran')\""
        service = Orchestrator(
            self.state, "linux", self.repo, codex=self.launcher, engine="claude"
        )
        real_popen = subprocess.Popen

        class LostResultPipe:
            def __init__(self, stream):
                self.stream = stream

            def readline(self):
                self.stream.readline()
                return ""

            def close(self):
                self.stream.close()

        lost = False

        def lose_supervisor_result(*args, **kwargs):
            nonlocal lost
            process = real_popen(*args, **kwargs)
            if not lost and len(args[0]) > 2 and "_task_process_supervisor" in args[0][2]:
                lost = True
                process.stdout = LostResultPipe(process.stdout)
            return process

        with mock.patch("scripts.mairon_orchestrator.subprocess.Popen", side_effect=lose_supervisor_result):
            service.tasks.submit(TASK_ID, "linux", {
                "acceptance": "synthetic", "verify": verify, "max_attempts": 2,
            })
            deadline = time.monotonic() + 5
            result = None
            while time.monotonic() < deadline:
                result = service.tasks.status(TASK_ID)
                if result and result["state"] in ("interrupted", "succeeded", "failed"):
                    break
                time.sleep(0.01)

        self.assertFalse(verify_marker.exists(), result)
        self.assertEqual(result["state"], "interrupted", result)
        self.assertNotIn("succeeded", [event["type"] for event in result["events"]])

    def test_post_launch_capture_error_is_uncertain_and_does_not_verify(self):
        sitecustomize = self.root / "sitecustomize.py"
        sitecustomize.write_text(
            "import os, tempfile\n"
            "if os.environ.get('MAIRON_TEST_CAPTURE_FAILURE') == '1':\n"
            "  original = tempfile.TemporaryFile\n"
            "  class FailingRead:\n"
            "    def __init__(self, stream): self.stream = stream\n"
            "    def __getattr__(self, name): return getattr(self.stream, name)\n"
            "    def read(self, size=-1): raise OSError(5, 'synthetic capture failure after launch')\n"
            "  tempfile.TemporaryFile = lambda *args, **kwargs: FailingRead(original(*args, **kwargs))\n"
        )
        engine = self.root / "completed-engine"
        engine.write_text(
            "#!/usr/bin/env python3\n"
            "import json\n"
            f"print(json.dumps({{'type':'result','is_error':False,'result':'done','session_id':{SESSION_ID!r}}}), flush=True)\n"
        )
        engine.chmod(0o700)
        verify_marker = self.root / "verify-ran-after-capture-error"
        verify = f"{sys.executable} -c \"from pathlib import Path; Path('{verify_marker}').write_text('ran')\""
        service = Orchestrator(
            self.state, "linux", self.repo, codex=engine, engine="claude"
        )
        previous_path = os.environ.get("PYTHONPATH", "")
        with mock.patch.dict(os.environ, {
            "PYTHONPATH": str(self.root) + os.pathsep + previous_path,
            "MAIRON_TEST_CAPTURE_FAILURE": "1",
        }):
            service.tasks.submit(TASK_ID, "linux", {
                "acceptance": "synthetic", "verify": verify, "max_attempts": 2,
            })
            deadline = time.monotonic() + 5
            result = None
            while time.monotonic() < deadline:
                result = service.tasks.status(TASK_ID)
                if result and result["state"] in ("interrupted", "succeeded", "failed"):
                    break
                time.sleep(0.01)

        self.assertFalse(verify_marker.exists(), result)
        self.assertEqual(result["state"], "interrupted", result)
        self.assertEqual(result["events"][-1].get("phase"), "engine", result)
        self.assertNotIn("succeeded", [event["type"] for event in result["events"]])

    def test_invalid_engine_utf8_is_uncertain_and_does_not_verify(self):
        engine = self.root / "invalid-utf8-engine"
        engine.write_text("#!/usr/bin/env python3\nimport os; os.write(1, b'\\xff')\n")
        engine.chmod(0o700)
        verify_marker = self.root / "verify-ran-after-invalid-utf8"
        verify = f"{sys.executable} -c \"from pathlib import Path; Path('{verify_marker}').write_text('ran')\""
        service = Orchestrator(
            self.state, "linux", self.repo, codex=engine, engine="claude"
        )
        service.tasks.submit(TASK_ID, "linux", {
            "acceptance": "synthetic", "verify": verify, "max_attempts": 2,
        })
        deadline = time.monotonic() + 5
        result = None
        while time.monotonic() < deadline:
            result = service.tasks.status(TASK_ID)
            if result and result["state"] in ("interrupted", "succeeded", "failed"):
                break
            time.sleep(0.01)

        self.assertFalse(verify_marker.exists(), result)
        self.assertEqual(result["state"], "interrupted", result)
        self.assertEqual(result["events"][-1].get("phase"), "engine", result)

    def test_input_encoding_fails_before_spawn_and_releases_task_lock(self):
        started = self.root / "encoding-child-started"
        child_pid = self.root / "encoding-child-pid"
        lock_path = self.root / "encoding.lock"
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        command = [sys.executable, "-c", (
            "import os,pathlib,sys; "
            f"pathlib.Path({str(started)!r}).write_text('started'); "
            f"pathlib.Path({str(child_pid)!r}).write_text(str(os.getpid())); "
            "sys.stdin.buffer.read()"
        )]
        try:
            with self.assertRaises(subprocess.SubprocessError):
                _run_task_subprocess(
                    subprocess.run, command, lock_fd, cwd=self.root,
                    input="non-ascii: é", encoding="ascii", capture_output=True,
                    text=True, timeout=None, check=False, pass_fds=(lock_fd,),
                )
        finally:
            deadline = time.monotonic() + 0.5
            while time.monotonic() < deadline and not child_pid.exists():
                time.sleep(0.01)
            if child_pid.exists():
                try:
                    os.kill(int(child_pid.read_text()), signal.SIGKILL)
                except ProcessLookupError:
                    pass
            os.close(lock_fd)

        self.assertFalse(started.exists(), "input encoding must fail before engine launch")
        probe = "import fcntl,os,sys; fd=os.open(sys.argv[1],os.O_RDWR); fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)"
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            check = subprocess.run([sys.executable, "-c", probe, str(lock_path)], check=False)
            if check.returncode == 0:
                return
            time.sleep(0.02)
        self.fail("encoding failure left a task supervisor holding the lock")

    def test_exception_after_spawn_closes_stdin_kills_and_reaps_child(self):
        config_read, config_write = os.pipe()
        os.write(config_write, json.dumps({
            "command": ["synthetic-engine"], "cwd": str(self.root),
            "input": "prompt", "capture_output": False,
            "timeout": None, "pass_fds": [],
        }).encode())
        os.close(config_write)
        task_lock_fd = os.open(self.root / "supervisor-child.lock", os.O_CREAT | os.O_RDWR, 0o600)

        class FakeStdin:
            closed = False

            def close(self):
                self.closed = True

        class FakeChild:
            pid = 43210
            returncode = None

            def __init__(self):
                self.stdin = FakeStdin()
                self.killed = False
                self.wait_calls = 0

            def communicate(self, **kwargs):
                raise OSError("synthetic communication failure")

            def poll(self):
                return self.returncode

            def kill(self):
                self.killed = True

            def wait(self, **kwargs):
                self.wait_calls += 1
                self.returncode = -9
                return self.returncode

        child = FakeChild()
        output = io.StringIO()
        try:
            with mock.patch("scripts.mairon_orchestrator.subprocess.Popen", return_value=child), \
                 mock.patch("scripts.mairon_orchestrator._task_process_group_exists", return_value=False), \
                 mock.patch("scripts.mairon_orchestrator._task_session_has_other_processes_safely", return_value=False), \
                 mock.patch("scripts.mairon_orchestrator.sys.stdout", output):
                _task_process_supervisor(config_read, task_lock_fd)
        finally:
            try:
                os.close(config_read)
            except OSError:
                pass
            os.close(task_lock_fd)

        result = json.loads(output.getvalue())
        self.assertTrue(result["launched"])
        self.assertFalse(result["descendants_active"])
        self.assertTrue(child.stdin.closed)
        self.assertTrue(child.killed)
        self.assertEqual(child.wait_calls, 1)

    def test_untrustworthy_supervisor_response_shapes_are_ambiguous(self):
        responses = (
            '{"error":{},"launched":false,"returncode":0,"stdout":"","stderr":"","descendants_active":false,"timed_out":false,"capture_output":true}\n',
            '{"returncode":false,"stdout":"","stderr":"","descendants_active":false,"timed_out":false,"capture_output":true}\n',
            '{"returncode":0,"stdout":"%%%","stderr":"","descendants_active":false,"timed_out":false,"capture_output":true}\n',
            '{"returncode":0,"stderr":"","descendants_active":false,"timed_out":false,"capture_output":true}\n',
            '{"returncode":0,"stdout":"","stderr":"","descendants_active":false,"capture_output":true}\n',
            '{"returncode":0,"stdout":null,"stderr":null,"descendants_active":false,"timed_out":false,"capture_output":true}\n',
            '{"returncode":0,"stdout":"","stderr":"","descendants_active":false,"timed_out":false,"capture_output":false}\n',
        )
        for response in responses:
            with self.subTest(response=response):
                lock_fd = os.open(self.root / "shape.lock", os.O_CREAT | os.O_RDWR, 0o600)

                class FakeSupervisor:
                    def __init__(self):
                        self.stdout = io.StringIO(response)

                    def wait(self):
                        return 0

                try:
                    with mock.patch(
                        "scripts.mairon_orchestrator.subprocess.Popen", return_value=FakeSupervisor()
                    ), self.assertRaises(_TaskExecutionAmbiguous):
                        _run_task_subprocess(
                            subprocess.run, ["synthetic-engine"], lock_fd,
                            cwd=self.root, capture_output=True, text=True, timeout=None,
                            check=False, pass_fds=(lock_fd,),
                        )
                finally:
                    os.close(lock_fd)

    def test_result_delivery_oserror_closes_pipe_and_keeps_monitoring(self):
        config_read, config_write = os.pipe()
        os.write(config_write, json.dumps({
            "command": ["synthetic-engine"], "cwd": str(self.root),
            "input": None, "capture_output": False,
            "timeout": None, "pass_fds": [],
        }).encode())
        os.close(config_write)
        task_lock_fd = os.open(self.root / "delivery-supervisor.lock", os.O_CREAT | os.O_RDWR, 0o600)

        class FakeChild:
            pid = 54321
            returncode = 0
            stdin = None

            def wait(self, **kwargs):
                return self.returncode

        class FailingStdout:
            closed = False

            def write(self, value):
                raise OSError(5, "synthetic result delivery failure")

            def flush(self):
                raise AssertionError("flush must not run after write failed")

            def close(self):
                self.closed = True

        writer = FailingStdout()
        group_exists = mock.Mock(side_effect=(True, True, False))
        pipe_read, pipe_write = os.pipe()
        saved_stdout = os.dup(1)
        os.dup2(pipe_write, 1)
        os.close(pipe_write)
        eof_before_restore = False
        try:
            with mock.patch("scripts.mairon_orchestrator.subprocess.Popen", return_value=FakeChild()), \
                 mock.patch("scripts.mairon_orchestrator._task_process_group_exists", group_exists), \
                 mock.patch("scripts.mairon_orchestrator._task_session_has_other_processes_safely", return_value=False), \
                 mock.patch("scripts.mairon_orchestrator.time.sleep"), \
                 mock.patch("scripts.mairon_orchestrator.sys.stdout", writer):
                with self.assertRaises(OSError):
                    _task_process_supervisor(config_read, task_lock_fd)
                readable, _, _ = select.select([pipe_read], [], [], 0.2)
                eof_before_restore = bool(readable and os.read(pipe_read, 1) == b"")
        finally:
            os.dup2(saved_stdout, 1)
            os.close(saved_stdout)
            try:
                os.close(config_read)
            except OSError:
                pass
            os.close(task_lock_fd)

        try:
            self.assertTrue(writer.closed, "failed delivery must close the pipe so its reader sees EOF")
            self.assertEqual(group_exists.call_count, 3, "monitoring must continue after the delivery error")
            self.assertTrue(eof_before_restore, "closing the result descriptor must unblock the reader")
        finally:
            os.close(pipe_read)

    def test_supervisor_pipe_close_error_preserves_ambiguity_and_reaps(self):
        responses = (
            "",
            '{"returncode":0,"stdout":null,"stderr":null,"descendants_active":true,"timed_out":false,"capture_output":false}\n',
        )
        for response in responses:
            with self.subTest(response=response):
                pipe_read, pipe_write = os.pipe()
                lock_fd = os.open(self.root / "close-error.lock", os.O_CREAT | os.O_RDWR, 0o600)
                reaped = threading.Event()

                class FailingClosePipe:
                    def readline(self):
                        return response

                    def close(self):
                        raise OSError("synthetic supervisor pipe close failure")

                    def fileno(self):
                        return pipe_read

                class FakeSupervisor:
                    def __init__(self):
                        self.stdout = FailingClosePipe()

                    def wait(self):
                        reaped.set()
                        return 0

                try:
                    with mock.patch(
                        "scripts.mairon_orchestrator.subprocess.Popen", return_value=FakeSupervisor()
                    ):
                        if not response:
                            with self.assertRaises(_TaskExecutionAmbiguous):
                                _run_task_subprocess(
                                    subprocess.run, ["synthetic-engine"], lock_fd,
                                    cwd=self.root, capture_output=False, text=False,
                                    timeout=None, check=False, pass_fds=(lock_fd,),
                                )
                        else:
                            result = _run_task_subprocess(
                                subprocess.run, ["synthetic-engine"], lock_fd,
                                cwd=self.root, capture_output=False, text=False,
                                timeout=None, check=False, pass_fds=(lock_fd,),
                            )
                            self.assertTrue(result.descendants_active)
                    self.assertTrue(reaped.wait(1), "supervisor wait thread was not started")
                    with self.assertRaises(OSError):
                        os.fstat(pipe_read)
                finally:
                    os.close(lock_fd)
                    for fd in (pipe_read, pipe_write):
                        try:
                            os.close(fd)
                        except OSError:
                            pass

    def test_process_group_zero_child_stays_owned_in_supervisor_session(self):
        start = self.root / "same-session-started"
        finished = self.root / "same-session-finished"
        stop = self.root / "same-session-stop"
        child_pid = self.root / "same-session-pid"
        launcher_child_pid = self.root / "same-session-launcher-child-pid"
        child_code = (
            "import os,pathlib,sys,time\n"
            "start,finished,stop,pid=map(pathlib.Path,sys.argv[1:])\n"
            "start.write_text('started')\n"
            "pid.write_text(str(os.getpid()))\n"
            "while not stop.exists(): time.sleep(.01)\n"
            "finished.write_text('finished')\n"
        )
        launcher = self.root / "same-session-launcher"
        launcher.write_text(
            "#!/usr/bin/env python3\n"
            "import pathlib,subprocess,sys\n"
            f"child=subprocess.Popen([sys.executable,'-c',{child_code!r},{str(start)!r},{str(finished)!r},{str(stop)!r},{str(child_pid)!r}],process_group=0,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n"
            f"pathlib.Path({str(launcher_child_pid)!r}).write_text(str(child.pid))\n"
        )
        launcher.chmod(0o700)
        lock_dir = self.root / "same-session-locks"
        lock_dir.mkdir(mode=0o700)
        runner = object.__new__(TaskRunner)
        runner.directory = lock_dir
        lock_fd = os.open(lock_dir / (TASK_ID + ".lock"), os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            result = _run_task_subprocess(
                subprocess.run, [str(launcher)], lock_fd, cwd=self.root,
                capture_output=False, text=False, timeout=None, check=False,
                pass_fds=(lock_fd,),
            )
            self.assertEqual(result.completed.returncode, 0)
            self.assertTrue(result.descendants_active, "new process group in the same session escaped monitoring")
            self.assertTrue(launcher_child_pid.exists(), result)
            self.wait_for_path(start)
            os.close(lock_fd)
            lock_fd = None
            self.assertIsNone(runner._claim_task_lock(TASK_ID), "live same-session child must retain task ownership")
            stop.touch()
            self.wait_for_path(finished)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                resumed_fd = runner._claim_task_lock(TASK_ID)
                if resumed_fd is not None:
                    os.close(resumed_fd)
                    return
                time.sleep(0.05)
            self.fail("task lock remained held after the same-session child exited")
        finally:
            stop.touch(exist_ok=True)
            if lock_fd is not None:
                os.close(lock_fd)
            if child_pid.exists() and not finished.exists():
                try:
                    os.kill(int(child_pid.read_text()), signal.SIGKILL)
                except ProcessLookupError:
                    pass

    def test_supervisor_crash_lease_defers_recovery_for_same_session_child(self):
        child_start = self.root / "crash-child-started"
        child_finished = self.root / "crash-child-finished"
        child_stop = self.root / "crash-child-stop"
        child_pid = self.root / "crash-child-pid"
        launcher_stop = self.root / "crash-launcher-stop"
        launcher_exited = self.root / "crash-launcher-exited"
        child_code = (
            "import os,pathlib,sys,time\n"
            "start,finished,stop,pid=map(pathlib.Path,sys.argv[1:])\n"
            "start.write_text('started')\n"
            "pid.write_text(str(os.getpid()))\n"
            "while not stop.exists(): time.sleep(.01)\n"
            "finished.write_text('finished')\n"
        )
        launcher = self.root / "crash-session-launcher"
        launcher.write_text(
            "#!/usr/bin/env python3\n"
            "import pathlib,subprocess,sys,time\n"
            f"subprocess.Popen([sys.executable,'-c',{child_code!r},{str(child_start)!r},{str(child_finished)!r},{str(child_stop)!r},{str(child_pid)!r}],process_group=0,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n"
            f"while not pathlib.Path({str(launcher_stop)!r}).exists(): time.sleep(.01)\n"
            f"pathlib.Path({str(launcher_exited)!r}).write_text('exited')\n"
        )
        launcher.chmod(0o700)
        lock_dir = self.root / "crash-session-locks"
        lock_dir.mkdir(mode=0o700)
        runner = object.__new__(TaskRunner)
        runner.directory = lock_dir
        lock_fd = os.open(lock_dir / (TASK_ID + ".lock"), os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        real_popen = subprocess.Popen
        supervisors = []
        outcome = []

        def capture_supervisor(*args, **kwargs):
            process = real_popen(*args, **kwargs)
            if len(args[0]) > 2 and "_task_process_supervisor" in args[0][2]:
                supervisors.append(process)
            return process

        def invoke():
            try:
                outcome.append(_run_task_subprocess(
                    subprocess.run, [str(launcher)], lock_fd, cwd=self.root,
                    capture_output=False, text=False, timeout=None, check=False,
                    pass_fds=(lock_fd,),
                ))
            except BaseException as exc:
                outcome.append(exc)

        thread = threading.Thread(target=invoke)
        try:
            with mock.patch("scripts.mairon_orchestrator.subprocess.Popen", side_effect=capture_supervisor):
                thread.start()
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not child_start.exists() and not outcome:
                    time.sleep(0.01)
                if not child_start.exists():
                    supervisor_status = supervisors[0].poll() if supervisors else None
                    self.fail(
                        f"same-session child did not start; outcome={outcome}; supervisor={supervisor_status}; "
                        f"launcher-exited={launcher_exited.exists()}; child-pid={child_pid.exists()}; script={launcher.read_text()}"
                    )
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline and not supervisors:
                    time.sleep(0.01)
                self.assertTrue(supervisors, "supervisor process was not captured")
                os.kill(supervisors[0].pid, signal.SIGKILL)
                thread.join(timeout=4)
                self.assertFalse(thread.is_alive(), "listener did not receive supervisor EOF")
            self.assertEqual(len(outcome), 1)
            self.assertIsInstance(outcome[0], _TaskExecutionAmbiguous)
            launcher_stop.touch()
            self.wait_for_path(launcher_exited)
            os.close(lock_fd)
            lock_fd = None
            self.assertIsNone(
                runner._claim_task_lock(TASK_ID),
                "recovery must defer while a new-group child remains in the recorded session",
            )
            child_stop.touch()
            self.wait_for_path(child_finished)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                resumed_fd = runner._claim_task_lock(TASK_ID)
                if resumed_fd is not None:
                    os.close(resumed_fd)
                    return
                time.sleep(0.05)
            self.fail("recovery stayed deferred after the session became empty")
        finally:
            launcher_stop.touch(exist_ok=True)
            child_stop.touch(exist_ok=True)
            if lock_fd is not None:
                os.close(lock_fd)
            if supervisors and supervisors[0].poll() is None:
                supervisors[0].kill()
                supervisors[0].wait(timeout=3)
            if thread.is_alive():
                thread.join(timeout=3)
            if child_pid.exists() and not child_finished.exists():
                try:
                    os.kill(int(child_pid.read_text()), signal.SIGKILL)
                except ProcessLookupError:
                    pass

    def test_session_scan_does_not_release_ownership_during_a_process_handoff(self):
        with mock.patch.object(mairon_orchestrator, "_task_process_ids",
                               side_effect=[[10, 11], [10, 12]]), \
             mock.patch.object(os, "getsid", side_effect=[ProcessLookupError(), 10]):
            self.assertTrue(mairon_orchestrator._task_session_has_other_processes_safely(10, 10))
        with mock.patch.object(mairon_orchestrator, "_task_process_ids", return_value=[10, 11]), \
             mock.patch.object(os, "getsid", side_effect=PermissionError()):
            self.assertTrue(mairon_orchestrator._task_session_has_other_processes_safely(10, 10))

    def test_unrelated_short_lived_processes_do_not_interrupt_the_task(self):
        with mock.patch.object(mairon_orchestrator, "_task_process_ids",
                               side_effect=[[10, 11], [10, 12], [10, 13]]), \
             mock.patch.object(os, "getsid", side_effect=[ProcessLookupError(), ProcessLookupError(), 42]):
            self.assertFalse(mairon_orchestrator._task_session_has_other_processes_safely(10, 10))

    def test_task_session_scan_excludes_self_and_pid_reuse(self):
        current_pid = os.getpid()
        session_id = os.getsid(0)
        with mock.patch("scripts.mairon_orchestrator._task_process_ids", return_value=[current_pid]), \
             mock.patch("scripts.mairon_orchestrator.os.getsid", return_value=session_id):
            self.assertFalse(mairon_orchestrator._task_session_has_other_processes(session_id, current_pid))

        lock_dir = self.root / "reused-session-locks"
        lock_dir.mkdir(mode=0o700)
        runner = object.__new__(TaskRunner)
        runner.directory = lock_dir
        lock_path = lock_dir / (TASK_ID + ".lock")
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        os.pwrite(lock_fd, f"{current_pid}:old-start-token\n".encode(), 0)
        os.close(lock_fd)
        claimed = None
        try:
            with mock.patch("scripts.mairon_orchestrator._task_process_start_token", return_value="new-start-token"), \
                 mock.patch("scripts.mairon_orchestrator._task_session_has_other_processes_safely", side_effect=AssertionError("reused session must not be treated as task-owned")):
                claimed = runner._claim_task_lock(TASK_ID)
            self.assertIsNotNone(claimed)
            self.assertEqual(os.pread(claimed, 128, 0), b"")
        finally:
            if claimed is not None:
                os.close(claimed)

    def resumed_engine(self, command, **kwargs):
        self.engine_calls.append(list(command))
        (Path(kwargs["cwd"]) / "value.txt").write_text("good\n")
        return subprocess.CompletedProcess(
            command, 0,
            json.dumps({"type": "result", "is_error": False, "result": "done", "session_id": SESSION_ID}) + "\n",
            "",
        )


if __name__ == "__main__":
    unittest.main()
