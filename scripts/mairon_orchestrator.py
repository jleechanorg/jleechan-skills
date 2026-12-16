#!/usr/bin/env python3
"""Loopback conversational adapter for an explicitly authorized Codex lane."""

from __future__ import annotations

import argparse
import base64
import binascii
import ctypes
import fcntl
import hashlib
import hmac
import locale
import json
import math
import logging
import os
import queue
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - Python < 3.9
    ZoneInfo = None

ENGINES = ("codex", "claude", "agy")
# User policy: agy always runs an explicit Gemini 4 Hydrogen model, never a Pro model.
AGY_MODEL = "gemini-4-hydrogen-high"
USAGE_LIMIT = re.compile(
    r"usage[ _]limit|(?:weekly|daily|hourly|session|5-hour|five[ -]hour) limit"
    r"|quota (?:exceeded|exhausted|reached)|RESOURCE_EXHAUSTED",
    re.IGNORECASE,
)
USAGE_LIMIT_REASON = "usage limit reported"
_CLOCK = r"(\d{1,2})(?::(\d\d))?\s*([AaPp][Mm])"
_RESET_EPOCH = re.compile(r"\|(\d{10})\b")
_RESET_ISO = re.compile(r"\b(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)Z\b")
_RESET_DATE = re.compile(
    r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?,?\s+(?:at\s+)?"
    + _CLOCK
    + r"(?:\s*\(([A-Za-z_]+(?:/[A-Za-z_+-]+)+)\))?"
)
_RESET_TIME = re.compile(
    r"(?:resets?|again|until)\s+(?:at\s+)?" + _CLOCK + r"(?:\s*\(([A-Za-z_]+(?:/[A-Za-z_+-]+)+)\))?",
    re.IGNORECASE,
)
MAX_TASK_ATTEMPTS = 5
TASK_ID_STATES = ("accepted", "running", "succeeded", "failed", "interrupted", "unavailable")
OUTPUT_TAIL = 4000


class _TaskCommandResult:
    def __init__(self, completed, descendants_active=False, timed_out=False):
        self.completed = completed
        self.descendants_active = descendants_active
        self.timed_out = timed_out


class _TaskExecutionAmbiguous(subprocess.SubprocessError):
    """A launched command has no trustworthy supervisor outcome."""


def _task_process_group_exists(process_group):
    try:
        os.killpg(process_group, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _task_process_ids():
    if sys.platform.startswith("linux"):
        return [int(entry.name) for entry in Path("/proc").iterdir() if entry.name.isdigit()]
    if sys.platform == "darwin":
        libproc = ctypes.CDLL("/usr/lib/libproc.dylib")
        libproc.proc_listpids.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_int]
        size = libproc.proc_listpids(1, 0, None, 0)
        if size < 0:
            raise OSError(ctypes.get_errno(), "could not enumerate processes")
        while True:
            buffer = (ctypes.c_int * (size // ctypes.sizeof(ctypes.c_int) + 64))()
            capacity = ctypes.sizeof(buffer)
            actual = libproc.proc_listpids(1, 0, buffer, capacity)
            if actual < 0:
                raise OSError(ctypes.get_errno(), "could not enumerate processes")
            if actual < capacity:
                return [pid for pid in buffer[:actual // ctypes.sizeof(ctypes.c_int)] if pid > 0]
            size = actual
    raise OSError("task session monitoring is unsupported on this platform")


def _task_process_start_token(pid):
    if sys.platform.startswith("linux"):
        try:
            stat_line = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
        except FileNotFoundError:
            return None
        fields = stat_line[stat_line.rfind(")") + 2:].split()
        return fields[19]
    if sys.platform == "darwin":
        class ProcBsdInfo(ctypes.Structure):
            _fields_ = [
                ("flags", ctypes.c_uint32), ("status", ctypes.c_uint32),
                ("xstatus", ctypes.c_uint32), ("pid", ctypes.c_uint32),
                ("ppid", ctypes.c_uint32), ("uid", ctypes.c_uint32),
                ("gid", ctypes.c_uint32), ("ruid", ctypes.c_uint32),
                ("rgid", ctypes.c_uint32), ("svuid", ctypes.c_uint32),
                ("svgid", ctypes.c_uint32), ("rfu", ctypes.c_uint32),
                ("comm", ctypes.c_char * 16), ("name", ctypes.c_char * 32),
                ("nfiles", ctypes.c_uint32), ("pgid", ctypes.c_uint32),
                ("pjobc", ctypes.c_uint32), ("tdev", ctypes.c_uint32),
                ("tpgid", ctypes.c_uint32), ("nice", ctypes.c_int32),
                ("start_sec", ctypes.c_uint64), ("start_usec", ctypes.c_uint64),
            ]
        info = ProcBsdInfo()
        libproc = ctypes.CDLL("/usr/lib/libproc.dylib")
        libproc.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
        size = ctypes.sizeof(info)
        actual = libproc.proc_pidinfo(pid, 3, 0, ctypes.byref(info), size)
        if actual != size:
            return None
        return f"{info.start_sec}:{info.start_usec}"
    raise OSError("task session identity is unsupported on this platform")


def _task_session_has_other_processes(session_id, exclude_pid):
    # A process can fork a replacement and exit before getsid. Check newly
    # observed PIDs after such a race, without counting unrelated churn as work.
    seen = {exclude_pid}
    while True:
        candidates = set(_task_process_ids()) - seen
        vanished = False
        for pid in candidates:
            try:
                if os.getsid(pid) == session_id:
                    return True
            except ProcessLookupError:
                vanished = True
        if not vanished:
            return False
        seen.update(candidates)


def _task_session_has_other_processes_safely(session_id, exclude_pid):
    try:
        return _task_session_has_other_processes(session_id, exclude_pid)
    except OSError:
        return True


def _write_task_session_lease(task_lock_fd, session_id, start_token):
    payload = f"{session_id}:{start_token}\n".encode("ascii")
    os.ftruncate(task_lock_fd, 0)
    if os.pwrite(task_lock_fd, payload, 0) != len(payload):
        raise OSError("could not persist task session lease")


def _read_task_session_lease(task_lock_fd):
    value = os.pread(task_lock_fd, 128, 0).decode("ascii").strip()
    if not value:
        return None
    try:
        raw_session, start_token = value.split(":", 1)
        session_id = int(raw_session)
        if session_id < 1 or not start_token:
            raise ValueError
        return session_id, start_token
    except ValueError as exc:
        raise LaneUnavailable("task session lease is invalid") from exc


def _read_task_command_config(config_fd):
    chunks = []
    while True:
        chunk = os.read(config_fd, 65536)
        if not chunk:
            break
        chunks.append(chunk)
    return json.loads(b"".join(chunks).decode("utf-8"))


def _task_process_supervisor(config_fd, task_lock_fd):
    """Run one task command; retain the task lock until its process group ends."""
    process_group = None
    session_id = None
    try:
        config = _read_task_command_config(config_fd)
        os.close(config_fd)
        command = config["command"]
        capture_output = bool(config.get("capture_output"))
        input_value = config.get("input")
        encoding = config.get("encoding") or locale.getpreferredencoding(False)
        encoded_input = input_value.encode(encoding) if isinstance(input_value, str) else input_value
        session_id = os.getsid(0)
        session_start = _task_process_start_token(os.getpid())
        if session_start is None:
            raise OSError("could not identify task supervisor session")
        _write_task_session_lease(task_lock_fd, session_id, session_start)
        stdout_file = tempfile.TemporaryFile() if capture_output else None
        stderr_file = tempfile.TemporaryFile() if capture_output else None
        try:
            child = subprocess.Popen(
                command,
                cwd=config["cwd"],
                stdin=subprocess.PIPE if encoded_input is not None else None,
                stdout=stdout_file if capture_output else subprocess.DEVNULL,
                stderr=stderr_file if capture_output else subprocess.DEVNULL,
                pass_fds=tuple(config.get("pass_fds", ())),
                process_group=0,
            )
            process_group = child.pid
            timed_out = False
            try:
                if encoded_input is None:
                    child.wait(timeout=config.get("timeout"))
                else:
                    child.communicate(input=encoded_input, timeout=config.get("timeout"))
            except subprocess.TimeoutExpired:
                timed_out = True
                child.kill()
                child.wait()

            def capture(stream):
                if stream is None:
                    return None
                stream.flush()
                size = os.fstat(stream.fileno()).st_size
                stream.seek(0)
                return stream.read(size)

            stdout = capture(stdout_file)
            stderr = capture(stderr_file)
            result = {
                "returncode": child.returncode,
                "stdout": base64.b64encode(stdout or b"").decode("ascii") if stdout is not None else None,
                "stderr": base64.b64encode(stderr or b"").decode("ascii") if stderr is not None else None,
                "capture_output": capture_output,
                "timed_out": timed_out,
                "descendants_active": (
                    _task_process_group_exists(process_group)
                    or _task_session_has_other_processes_safely(session_id, os.getpid())
                ),
            }
        except BaseException:
            if process_group is not None and child.stdin is not None:
                try:
                    child.stdin.close()
                except OSError:
                    pass
            if process_group is not None and child.poll() is None:
                try:
                    child.kill()
                except ProcessLookupError:
                    pass
            if process_group is not None:
                child.wait()
            raise
        finally:
            if stdout_file is not None:
                stdout_file.close()
            if stderr_file is not None:
                stderr_file.close()
    except Exception as exc:  # a launcher failure must return to the existing task error path
        result = {
            "error": {"type": type(exc).__name__, "errno": getattr(exc, "errno", None), "message": str(exc)},
            "launched": process_group is not None,
            "descendants_active": process_group is not None and (
                _task_process_group_exists(process_group)
                or _task_session_has_other_processes_safely(session_id, os.getpid())
            ),
        }

    try:
        try:
            sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
            sys.stdout.flush()
        except BaseException:
            try:
                sys.stdout.close()
            except BaseException:
                pass
            try:
                os.close(1)
            except OSError:
                pass
            raise
    finally:
        # The process group is ours: never kill it. A detached setsid descendant
        # is outside this monitor's claim; ordinary descendants remain watched.
        if process_group is not None:
            while _task_process_group_exists(process_group):
                time.sleep(0.025)
            while _task_session_has_other_processes_safely(session_id, os.getpid()):
                time.sleep(1)


def _decode_task_capture(value, *, text, encoding, errors):
    if value is None or not text:
        return value
    decoded = value.decode(encoding or locale.getpreferredencoding(False), errors or "strict")
    return decoded.replace("\r\n", "\n").replace("\r", "\n")


def _run_task_subprocess(run, command, task_lock_fd, **kwargs):
    """Supervise only default subprocess.run calls; injected test runners stay direct."""
    if run is not subprocess.run:
        return _TaskCommandResult(run(command, **kwargs))

    config = {
        "command": command,
        "cwd": os.fspath(kwargs.get("cwd")) if kwargs.get("cwd") is not None else None,
        "input": kwargs.get("input"),
        "capture_output": kwargs.get("capture_output", False),
        "text": kwargs.get("text", kwargs.get("universal_newlines", False)),
        "encoding": kwargs.get("encoding"),
        "errors": kwargs.get("errors"),
        "timeout": kwargs.get("timeout"),
        "pass_fds": tuple(kwargs.get("pass_fds", (task_lock_fd,))),
    }
    config_read, config_write = os.pipe()
    root = str(Path(__file__).resolve().parent.parent)
    supervisor_code = (
        "import sys;sys.path.insert(0," + repr(root) + ");"
        "from scripts.mairon_orchestrator import _task_process_supervisor;"
        "_task_process_supervisor(int(sys.argv[1]),int(sys.argv[2]))"
    )
    inherited = tuple(dict.fromkeys((task_lock_fd, config_read)))
    try:
        supervisor = subprocess.Popen(
            [sys.executable, "-c", supervisor_code, str(config_read), str(task_lock_fd)],
            stdin=None,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            pass_fds=inherited,
            start_new_session=True,
        )
    except BaseException:
        os.close(config_read)
        os.close(config_write)
        raise
    os.close(config_read)
    write_error = None
    try:
        payload = json.dumps(config, ensure_ascii=False).encode("utf-8")
        view = memoryview(payload)
        while view:
            written = os.write(config_write, view)
            view = view[written:]
    except OSError as exc:
        write_error = exc
    finally:
        os.close(config_write)

    try:
        line = supervisor.stdout.readline() if supervisor.stdout is not None else ""
        if not line:
            detail = f" ({type(write_error).__name__})" if write_error is not None else ""
            raise _TaskExecutionAmbiguous("task process supervisor exited without a result" + detail)
        message = json.loads(line)
        if not isinstance(message, dict) or not isinstance(message.get("descendants_active"), bool):
            raise _TaskExecutionAmbiguous("task process supervisor result is incomplete")
    except _TaskExecutionAmbiguous:
        raise
    except (OSError, ValueError, TypeError) as exc:
        raise _TaskExecutionAmbiguous("task process supervisor result is invalid") from exc
    finally:
        try:
            if supervisor.stdout is not None:
                supervisor.stdout.close()
        except BaseException:
            try:
                os.close(supervisor.stdout.fileno())
            except BaseException:
                pass
        finally:
            threading.Thread(target=supervisor.wait, daemon=True, name="mairon-task-process-monitor").start()
    descendants_active = message.get("descendants_active", False)
    timed_out = message.get("timed_out")
    if "error" in message:
        if descendants_active:
            return _TaskCommandResult(None, descendants_active=True, timed_out=timed_out)
        error = message["error"]
        if message.get("launched") is not False:
            raise _TaskExecutionAmbiguous("task command launched but supervisor could not capture its result")
        if (
            set(message) != {"error", "launched", "descendants_active"}
            or not isinstance(error, dict)
            or not isinstance(error.get("type"), str)
            or not isinstance(error.get("message"), str)
        ):
            raise _TaskExecutionAmbiguous("task process supervisor error result is invalid")
        if error.get("errno") is not None:
            raise OSError(error["errno"], error.get("message", "task subprocess failed"))
        raise subprocess.SubprocessError(error.get("message", "task subprocess failed"))
    try:
        if (
            type(timed_out) is not bool
            or type(message.get("returncode")) is not int
            or type(message.get("capture_output")) is not bool
            or message["capture_output"] != config["capture_output"]
        ):
            raise _TaskExecutionAmbiguous("task process supervisor result is incomplete")
        if any(key not in message for key in ("stdout", "stderr")):
            raise _TaskExecutionAmbiguous("task process supervisor output is invalid")
        if message["capture_output"]:
            if not all(isinstance(message[key], str) for key in ("stdout", "stderr")):
                raise _TaskExecutionAmbiguous("captured task output is missing")
        elif message["stdout"] is not None or message["stderr"] is not None:
            raise _TaskExecutionAmbiguous("uncaptured task output is unexpected")
        stdout = base64.b64decode(message["stdout"], validate=True) if message["stdout"] is not None else None
        stderr = base64.b64decode(message["stderr"], validate=True) if message["stderr"] is not None else None
        if timed_out and descendants_active:
            return _TaskCommandResult(None, descendants_active=True, timed_out=True)
        if timed_out:
            raise subprocess.TimeoutExpired(
                command, config["timeout"], output=stdout, stderr=stderr,
            )
        text = config["text"]
        stdout = _decode_task_capture(stdout, text=text, encoding=config["encoding"], errors=config["errors"])
        stderr = _decode_task_capture(stderr, text=text, encoding=config["encoding"], errors=config["errors"])
    except _TaskExecutionAmbiguous:
        raise
    except (KeyError, TypeError, ValueError, UnicodeError) as exc:
        if descendants_active:
            return _TaskCommandResult(None, descendants_active=True)
        raise _TaskExecutionAmbiguous("task process supervisor output is untrustworthy") from exc
    completed = subprocess.CompletedProcess(
        command,
        message["returncode"],
        stdout,
        stderr,
    )
    return _TaskCommandResult(completed, descendants_active=descendants_active, timed_out=timed_out)

LANE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
MAX_BODY = 45 * 1024 * 1024
MAX_TEXT = 12000
# Owner request: support up to 20 attachments; this is the per-message ceiling.
MAX_ATTACHMENTS = 20
MAX_ATTACHMENT_BYTES = 32 * 1024 * 1024


def _zone(name):
    if name and ZoneInfo is not None:
        try:
            return ZoneInfo(name)
        except Exception:  # noqa: BLE001 - unknown zone name; treat as unparseable
            return None
    return datetime.now().astimezone().tzinfo


def _clock_hour(hour, minute, meridiem):
    hour = int(hour)
    if not 1 <= hour <= 12:
        return None
    return hour % 12 + (12 if meridiem.lower() == "pm" else 0), int(minute or 0)


def parse_usage_limit_reset(text, now=None):
    """Return the epoch second at which a usage-limit message says the lane resets.

    Returns None when the message carries no parseable future time, so the caller
    keeps the latch until an operator clears it.
    """
    now = time.time() if now is None else now
    epoch = _RESET_EPOCH.search(text)
    if epoch and int(epoch.group(1)) > now:
        return int(epoch.group(1))
    iso = _RESET_ISO.search(text)
    if iso:
        moment = datetime.fromisoformat(iso.group(1)).replace(tzinfo=timezone.utc)
        if moment.timestamp() > now:
            return int(moment.timestamp())
    zone_now = datetime.fromtimestamp(now).astimezone()
    match = _RESET_DATE.search(text)
    if match:
        months = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
        name = match.group(1)[:3].lower()
        number = months.index(name) + 1 if name in months else None
        clock = _clock_hour(match.group(4), match.group(5), match.group(6))
        zone = _zone(match.group(7))
        if number and clock and zone:
            year = int(match.group(3)) if match.group(3) else zone_now.year
            try:
                moment = datetime(year, number, int(match.group(2)), *clock, tzinfo=zone)
                if not match.group(3) and moment.timestamp() <= now:
                    moment = moment.replace(year=year + 1)
            except ValueError:
                moment = None
            if moment and moment.timestamp() > now:
                return int(moment.timestamp())
    match = _RESET_TIME.search(text)
    if match:
        clock = _clock_hour(match.group(1), match.group(2), match.group(3))
        zone = _zone(match.group(4))
        if clock and zone:
            local = datetime.fromtimestamp(now, zone)
            moment = local.replace(hour=clock[0], minute=clock[1], second=0, microsecond=0)
            if moment.timestamp() <= now:
                moment += timedelta(days=1)
            return int(moment.timestamp())
    return None


def usage_limit_in(text, now=None):
    """None when text is not a usage-limit message, else (reason, reset epoch or None)."""
    if not USAGE_LIMIT.search(text):
        return None
    return USAGE_LIMIT_REASON, parse_usage_limit_reset(text, now)


class AdapterError(Exception):
    pass


class LaneUnavailable(AdapterError):
    pass


class TaskRecordUnavailable(LaneUnavailable):
    pass


class UnsupportedAttachment(AdapterError):
    pass


def repository_identity(repo):
    info = repo.stat()
    identity = {"path": str(repo), "device": info.st_dev, "inode": info.st_ino}
    marker = repo / ".git"
    try:
        marker_info = marker.lstat()
    except FileNotFoundError:
        identity["git_marker"] = None
    else:
        if stat.S_ISLNK(marker_info.st_mode):
            target_path = marker.resolve(strict=True)
            target_info = target_path.stat()
            marker_value = {
                "kind": "symlink",
                "target": str(target_path),
                "target_device": target_info.st_dev,
                "target_inode": target_info.st_ino,
            }
        elif stat.S_ISDIR(marker_info.st_mode):
            marker_value = {"kind": "directory"}
        elif stat.S_ISREG(marker_info.st_mode):
            target = marker.read_text(encoding="utf-8").strip()
            marker_value = {
                "kind": "file",
                "target": target,
            }
            if target.startswith("gitdir:"):
                target_path = Path(target.partition(":")[2].strip())
                if not target_path.is_absolute():
                    target_path = repo / target_path
                target_path = target_path.resolve(strict=True)
                target_info = target_path.stat()
                marker_value.update(
                    {
                        "target": str(target_path),
                        "target_device": target_info.st_dev,
                        "target_inode": target_info.st_ino,
                    }
                )
        else:
            marker_value = {"kind": "other"}
        marker_value.update({"device": marker_info.st_dev, "inode": marker_info.st_ino})
        identity["git_marker"] = marker_value
    return identity


def prepare_ledger_directory(state_dir):
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    if state_dir.is_symlink() or state_dir.stat().st_uid != os.getuid():
        raise AdapterError("orchestrator state directory is unsafe")
    os.chmod(state_dir, 0o700)


def claim_listener_ledger(state_dir):
    """Claim the state directory, not the HTTP port, for this process."""
    prepare_ledger_directory(state_dir)
    fd = os.open(state_dir / "listener.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) & 0o077
        ):
            raise AdapterError("orchestrator ledger lock is unsafe")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise AdapterError("orchestrator ledger already owned by another process") from exc
        return fd
    except BaseException:
        os.close(fd)
        raise


class Ledger:
    """Owner-only turn and per-lane recent-thread storage."""

    def __init__(self, state_dir: Path, scope, clock=time.time):
        self.clock = clock
        self.directory = state_dir
        self.path = state_dir / "turns.json"
        self.lock = threading.RLock()
        self.scope = scope
        prepare_ledger_directory(state_dir)
        self.data = self._load()
        if "scope" not in self.data:
            if self.data["turns"] or self.data["threads"] or self.data["unavailable"]:
                raise AdapterError(
                    "existing orchestrator state is unbound; use a new bearer file"
                )
            self.data["scope"] = scope
            self._save()
        elif self.data["scope"] != scope:
            raise AdapterError(
                "orchestrator state belongs to a different lane or checkout"
            )
        if any(
            not isinstance(item, dict) or item.get("lane") != scope["lane"]
            for item in self.data["turns"].values()
        ):
            raise AdapterError("orchestrator state contains work for another lane")
        if any(lane != scope["lane"] for lane in self.data["threads"]):
            raise AdapterError("orchestrator state contains context for another lane")
        if any(lane != scope["lane"] for lane in self.data["unavailable_until"]):
            raise AdapterError(
                "orchestrator state contains availability for another lane"
            )
        if any(lane != scope["lane"] for lane in self.data["unavailable"]):
            raise AdapterError(
                "orchestrator state contains availability for another lane"
            )
        # An interrupted request may already have reached the model. Never retry it.
        changed = False
        for item in self.data["turns"].values():
            if item.get("attempted") and item.get("state") == "pending":
                item["state"] = "uncertain"
                changed = True
        if changed:
            self._save()

    def _load(self):
        try:
            if self.path.is_symlink():
                raise AdapterError("orchestrator state is unsafe")
            info = self.path.stat()
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
                raise AdapterError("orchestrator state must be owner-only")
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {"turns": {}, "threads": {}, "unavailable": {}}
        except (OSError, json.JSONDecodeError) as exc:
            raise AdapterError("orchestrator state is unreadable") from exc
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("turns"), dict)
            or not isinstance(data.get("threads"), dict)
        ):
            raise AdapterError("orchestrator state is invalid")
        data.setdefault("unavailable", {})
        data.setdefault("unavailable_until", {})
        if not isinstance(data["unavailable"], dict) or not isinstance(
            data["unavailable_until"], dict
        ):
            raise AdapterError("orchestrator availability state is invalid")
        return data

    def _save(self):
        fd, temporary = tempfile.mkstemp(prefix=".turns-", dir=self.directory)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(self.data, stream, ensure_ascii=False)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
            os.chmod(self.path, 0o600)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass

    def get(self, identifier):
        with self.lock:
            item = self.data["turns"].get(identifier)
            return dict(item) if item else None

    def thread(self, lane):
        with self.lock:
            return self.data["threads"].get(lane)

    def unavailable(self, lane):
        with self.lock:
            return lane in self.data["unavailable"]

    def latch_expired(self, lane):
        """True when the lane's latch carries a reset time that has passed."""
        with self.lock:
            until = self.data["unavailable_until"].get(lane)
            return (
                lane in self.data["unavailable"]
                and isinstance(until, (int, float))
                and until <= self.clock()
            )

    def mark_unavailable(self, lane, reason, until=None):
        with self.lock:
            self.data["unavailable"][lane] = reason
            if until:
                self.data["unavailable_until"][lane] = until
            else:
                self.data["unavailable_until"].pop(lane, None)
            self._save()

    def create(self, identifier, lane, text, attachments):
        with self.lock:
            if lane != self.scope["lane"]:
                raise ValueError("turn lane does not match the configured lane")
            old = self.data["turns"].get(identifier)
            if old:
                if (
                    old["lane"] != lane
                    or old["text"] != text
                    or old.get("attachments", []) != attachments
                ):
                    raise ValueError("id already belongs to a different turn")
                return dict(old), False
            if lane in self.data["unavailable"]:
                raise LaneUnavailable(
                    "configured Codex lane is unavailable; operator recheck required"
                )
            item = {
                "id": identifier,
                "lane": lane,
                "text": text,
                "state": "pending",
                "reply": None,
                "attempted": False,
                "attachments": attachments,
            }
            self.data["turns"][identifier] = item
            self._save()
            return dict(item), True

    def begin(self, identifier):
        with self.lock:
            item = self.data["turns"][identifier]
            item["attempted"] = True
            self._save()

    def finish(
        self,
        identifier,
        state,
        reply=None,
        thread_id=None,
        unavailable_reason=None,
        unavailable_until=None,
    ):
        with self.lock:
            item = self.data["turns"][identifier]
            item["state"] = state
            item["reply"] = reply
            if thread_id:
                self.data["threads"][item["lane"]] = thread_id
            if unavailable_reason:
                self.data["unavailable"][item["lane"]] = unavailable_reason
                if unavailable_until:
                    self.data["unavailable_until"][item["lane"]] = unavailable_until
                else:
                    self.data["unavailable_until"].pop(item["lane"], None)
            self._save()


class Orchestrator:
    def __init__(
        self,
        state_file,
        lane,
        repo,
        codex="codex",
        run=subprocess.run,
        dispatch=True,
        engine="codex",
        clock=time.time,
        *,
        claim_listener=False,
    ):
        if engine not in ENGINES:
            raise AdapterError("engine is invalid")
        self.engine = engine
        self.clock = clock
        self.state_file = Path(state_file)
        self.lane = lane
        self.repo = Path(repo).resolve(strict=True)
        self.run = run
        if not LANE.fullmatch(lane):
            raise AdapterError("lane is invalid")
        if not self.repo.is_dir():
            raise AdapterError("repo must be a directory")
        scope = {
            "lane": lane,
            "repo": repository_identity(self.repo),
        }
        try:
            if self.state_file.is_symlink():
                raise AdapterError("bearer file is unsafe")
            info = self.state_file.stat()
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
                raise AdapterError("bearer file must be owner-only")
            self.bearer = self.state_file.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise AdapterError("bearer file is unavailable") from exc
        if len(self.bearer) < 32:
            raise AdapterError("bearer credential is invalid")
        resolved = (
            shutil.which(codex)
            if os.path.sep not in str(codex)
            else str(Path(codex).resolve())
        )
        if (
            not resolved
            or not os.path.isfile(resolved)
            or not os.access(resolved, os.X_OK)
        ):
            raise AdapterError("configured engine executable is unavailable")
        self.codex = resolved
        self.image_supported = False
        state_dir = self.state_file.parent / (
            "." + self.state_file.name + ".orchestrator"
        )
        self.listener_lock = claim_listener_ledger(state_dir) if claim_listener else None
        try:
            self.ledger = Ledger(state_dir, scope, clock)
        except BaseException:
            if self.listener_lock is not None:
                os.close(self.listener_lock)
            raise
        self.jobs = queue.Queue()
        self.dispatch = dispatch
        self.worker = None
        self.tasks = None
        self.decision_transports = {}
        if not dispatch:
            return
        self.recheck_expired_latch()
        self.tasks = TaskRunner(self)
        self.worker = threading.Thread(target=self._work, daemon=True)
        self.worker.start()
        with self.ledger.lock:
            resumable = [
                identifier
                for identifier, item in self.ledger.data["turns"].items()
                if item.get("state") == "pending"
                and not item.get("attempted")
                and item.get("lane") == self.lane
                and item.get("lane") not in self.ledger.data["unavailable"]
            ]
        for identifier in resumable:
            self.jobs.put(identifier)

    def response(self, item):
        return {key: item[key] for key in ("id", "text", "state", "reply", "lane")}

    def recheck_expired_latch(self):
        """Clear a usage-limit latch whose reset time has passed, after a login recheck."""
        if self.ledger.latch_expired(self.lane):
            return self.clear_unavailable(requeue=self.dispatch)
        return False

    def ping(self):
        self.recheck_expired_latch()
        if self.ledger.unavailable(self.lane):
            return False
        if not self.login_status():
            return False
        if self.engine in ("claude", "agy"):
            self.image_supported = False
            return {
                "ok": True,
                "attachments": False,
                "multiple_attachments": False,
                "attachment_kinds": [],
            }
        try:
            help_result = self.run(
                [self.codex, "exec", "--help"],
                cwd=self.repo,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.image_supported = (
                help_result.returncode == 0
                and re.search(r"(?m)^\s+-i,\s+--image\b", help_result.stdout)
                is not None
            )
        except (OSError, subprocess.SubprocessError):
            self.image_supported = False
        return {
            "ok": True,
            "attachments": self.image_supported,
            "multiple_attachments": self.image_supported,
            "max_attachments": MAX_ATTACHMENTS if self.image_supported else 0,
            "attachment_kinds": ["image"] if self.image_supported else [],
        }

    def login_status(self):
        try:
            result = self.run(
                [self.codex, *self._login_command()],
                cwd=self.repo,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return result.returncode == 0

    def _prepare_attachments(self, identifier, attachments):
        if attachments is None:
            return [], None
        if (
            not isinstance(attachments, list)
            or not 1 <= len(attachments) <= MAX_ATTACHMENTS
        ):
            raise ValueError("attachments are invalid")
        root = self.ledger.directory / "attachments"
        if root.exists() and (root.is_symlink() or not root.is_dir()):
            raise AdapterError("attachment storage is unsafe")
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(root, 0o700)
        staging = Path(tempfile.mkdtemp(prefix=".upload-", dir=root))
        os.chmod(staging, 0o700)
        prepared = []
        total = 0
        try:
            for index, value in enumerate(attachments):
                if not isinstance(value, dict) or set(value) != {
                    "name",
                    "kind",
                    "data",
                }:
                    raise ValueError("attachment is invalid")
                name, kind, encoded = value["name"], value["kind"], value["data"]
                if (
                    not isinstance(name, str)
                    or not name
                    or name != name.strip()
                    or len(name.encode("utf-8")) > 255
                    or name in (".", "..")
                    or "/" in name
                    or "\\" in name
                    or any(ord(char) < 32 or ord(char) == 127 for char in name)
                ):
                    raise ValueError("attachment name is invalid")
                if kind != "image":
                    raise UnsupportedAttachment("Codex accepts image attachments only")
                if not isinstance(encoded, str):
                    raise TypeError("attachment data is invalid")
                try:
                    data = base64.b64decode(encoded, validate=True)
                except (ValueError, binascii.Error) as exc:
                    raise ValueError("attachment data is invalid") from exc
                total += len(data)
                if not data or total > MAX_ATTACHMENT_BYTES:
                    raise ValueError("attachments exceed the size limit")
                digest = hashlib.sha256(data).hexdigest()
                path = staging / str(index)
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
                if hasattr(os, "O_NOFOLLOW"):
                    flags |= os.O_NOFOLLOW
                fd = os.open(path, flags, 0o600)
                with os.fdopen(fd, "wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                prepared.append(
                    {
                        "name": name,
                        "kind": kind,
                        "sha256": digest,
                        "path": str(
                            self.ledger.directory
                            / "attachments"
                            / identifier
                            / str(index)
                        ),
                    }
                )
            return prepared, staging
        except Exception:
            self._remove_path(staging)
            raise

    @staticmethod
    def _remove_path(directory):
        if directory.is_symlink() or not directory.exists() or not directory.is_dir():
            return
        for path in directory.iterdir():
            if path.is_file() and not path.is_symlink():
                path.unlink()
        try:
            directory.rmdir()
        except OSError:
            pass

    def submit(self, identifier, lane, text, attachments=None):
        if not self.dispatch:
            raise AdapterError("orchestrator dispatch is disabled")
        if attachments and not self.image_supported:
            raise UnsupportedAttachment("Codex image input is unavailable")
        self.recheck_expired_latch()
        with self.ledger.lock:
            prepared, staging = self._prepare_attachments(identifier, attachments)
            old = self.ledger.data["turns"].get(identifier)
            if old:
                if (
                    old["lane"] != lane
                    or old["text"] != text
                    or old.get("attachments", []) != prepared
                ):
                    if staging:
                        self._remove_path(staging)
                    raise ValueError("id already belongs to a different turn")
                if staging:
                    self._remove_path(staging)
                return self.response(dict(old))
            final = self.ledger.directory / "attachments" / identifier
            try:
                if staging:
                    if final.exists() or final.is_symlink():
                        raise AdapterError("attachment storage is unsafe")
                    os.replace(staging, final)
                item, created = self.ledger.create(identifier, lane, text, prepared)
            except Exception:
                if staging:
                    self._remove_path(staging)
                self._remove_path(final)
                raise
            if created:
                self.jobs.put(identifier)
        return self.response(item)

    def _remove_attachments(self, identifier):
        self._remove_path(self.ledger.directory / "attachments" / identifier)

    def clear_unavailable(self, requeue=True):
        if not self.login_status():
            return False
        with self.ledger.lock:
            self.ledger.data["unavailable"].pop(self.lane, None)
            self.ledger.data["unavailable_until"].pop(self.lane, None)
            self.ledger._save()
            resumable = [
                identifier
                for identifier, item in self.ledger.data["turns"].items()
                if item.get("state") == "pending"
                and not item.get("attempted")
                and item.get("lane") == self.lane
            ]
        if requeue and self.dispatch:
            for identifier in resumable:
                self.jobs.put(identifier)
        return True

    def decisions(self, requests):
        """Persist decisions and attempt delivery over only the configured transports.

        Channels with no transport are reported as "unconfigured"; nothing is sent
        through a channel nobody configured.
        """
        try:
            from .mairon_decision_delivery import channel_status, synchronize
        except ImportError:
            from mairon_decision_delivery import channel_status, synchronize
        pending = synchronize(
            self.ledger.directory / "decisions", requests, self.decision_transports
        )
        return {
            "pending": pending,
            "delivery": channel_status(self.decision_transports),
        }

    def status(self, identifier):
        item = self.ledger.get(identifier)
        return self.response(item) if item else None

    def _work(self):
        while True:
            identifier = self.jobs.get()
            try:
                self._execute(identifier)
            except Exception:  # noqa: BLE001 - keep the worker alive on an adapter failure
                try:
                    item = self.ledger.get(identifier)
                    if item and item["attempted"] and item["state"] == "pending":
                        self.ledger.finish(
                            identifier,
                            "uncertain",
                            unavailable_reason="Codex exec failed; operator recheck required",
                        )
                except (OSError, ValueError, KeyError):
                    logging.getLogger(__name__).error(
                        "Failed to persist the interrupted turn"
                    )
            finally:
                self.jobs.task_done()

    def _login_command(self):
        return {
            "claude": ["auth", "status"],
            "agy": ["usage"],
        }.get(self.engine, ["login", "status"])

    def _command(self, output, thread_id, prompt=None):
        if self.engine == "agy":
            # agy takes the prompt as the value of --print, not on stdin.
            command = [
                self.codex,
                "--model",
                AGY_MODEL,
                "--output-format",
                "json",
                "--mode",
                "accept-edits",
            ]
            if thread_id:
                command.extend(["--conversation", thread_id])
            command.append("--print=" + (prompt or ""))
            return command
        if self.engine == "claude":
            command = [
                self.codex,
                "-p",
                "--output-format",
                "json",
                "--permission-mode",
                "acceptEdits",
            ]
            if thread_id:
                command.extend(["--resume", thread_id])
            return command
        if thread_id:
            return [self.codex, "exec", "resume", "--json", "-o", str(output), thread_id, "-"]
        return [self.codex, "exec", "--json", "-o", str(output), "-"]

    def _interpret(self, result, output):
        """Return (reply, observed thread id, usage-limit (reason, reset) or None)."""
        observed_thread, reply = None, ""
        if self.engine == "agy":
            frame = None
            stdout = result.stdout or ""
            for text in (stdout, *reversed(stdout.splitlines())):
                try:
                    frame = json.loads(text)
                except (TypeError, json.JSONDecodeError):
                    continue
                if isinstance(frame, dict):
                    break
                frame = None
            if frame:
                if isinstance(frame.get("response"), str) and frame.get("status") == "SUCCESS":
                    reply = frame["response"].strip()
                value = frame.get("conversation_id")
                try:
                    if str(uuid.UUID(value)) == value:
                        observed_thread = value
                except (ValueError, TypeError, AttributeError):
                    pass
        elif self.engine == "claude":
            for line in reversed((result.stdout or "").splitlines()):
                try:
                    frame = json.loads(line)
                except (TypeError, json.JSONDecodeError):
                    continue
                if isinstance(frame, dict) and frame.get("type") == "result":
                    if isinstance(frame.get("result"), str) and not frame.get("is_error"):
                        reply = frame["result"].strip()
                    value = frame.get("session_id")
                    try:
                        if str(uuid.UUID(value)) == value:
                            observed_thread = value
                    except (ValueError, TypeError, AttributeError):
                        pass
                    break
        else:
            for line in result.stdout.splitlines():
                try:
                    frame = json.loads(line)
                except (TypeError, json.JSONDecodeError):
                    continue
                if isinstance(frame, dict) and frame.get("type") == "thread.started":
                    value = frame.get("thread_id")
                    try:
                        if str(uuid.UUID(value)) == value:
                            observed_thread = value
                    except (ValueError, TypeError, AttributeError):
                        pass
            reply = output.read_text(encoding="utf-8").strip() if output.is_file() else ""
        limit = None
        if not reply or result.returncode:
            limit = usage_limit_in(
                f"{result.stdout or ''}\n{result.stderr or ''}", self.clock()
            )
        return reply, observed_thread, limit

    def _execute(self, identifier):
        item = self.ledger.get(identifier)
        if not item or item["state"] != "pending" or item["attempted"]:
            return
        self.recheck_expired_latch()
        if self.ledger.unavailable(item["lane"]):
            return
        self.ledger.begin(identifier)
        thread_id = self.ledger.thread(item["lane"])
        output = self.ledger.directory / (identifier + ".reply")
        command = self._command(output, thread_id, item["text"])
        attachments = item.get("attachments", [])
        attachment_root = self.ledger.directory / "attachments" / identifier
        for index, attachment in enumerate(attachments):
            path = Path(attachment.get("path", ""))
            expected = attachment_root / str(index)
            if (
                path != expected
                or attachment_root.is_symlink()
                or attachment_root.parent.is_symlink()
                or path.is_symlink()
                or not path.is_file()
                or path.stat().st_size > MAX_ATTACHMENT_BYTES
                or hashlib.sha256(path.read_bytes()).hexdigest()
                != attachment.get("sha256")
            ):
                self.ledger.finish(identifier, "uncertain", None, thread_id)
                self._remove_attachments(identifier)
                return
            command.extend(["--image", str(path)])
        try:
            result = self.run(
                command,
                cwd=self.repo,
                input=item["text"]
                or (
                    "Review the attached image and describe what it shows."
                    if attachments
                    else item["text"]
                ),
                capture_output=True,
                text=True,
                timeout=None,
                check=False,
            )
            reply, observed_thread, limit = self._interpret(result, output)
            current_thread = observed_thread or thread_id
            if result.returncode == 0 and reply and current_thread:
                self.ledger.finish(identifier, "replied", reply, current_thread)
            elif limit:
                self.ledger.finish(
                    identifier, "uncertain", None, current_thread, *limit
                )
            elif result.returncode:
                self.ledger.finish(
                    identifier,
                    "uncertain",
                    None,
                    current_thread,
                    "Codex exec failed; operator recheck required",
                )
            else:
                self.ledger.finish(identifier, "uncertain", None, current_thread)
        except (OSError, subprocess.SubprocessError, UnicodeError):
            self.ledger.finish(
                identifier,
                "uncertain",
                None,
                thread_id,
                "Codex exec failed; operator recheck required",
            )
        finally:
            try:
                output.unlink()
            except FileNotFoundError:
                pass
            if attachments:
                self._remove_attachments(identifier)


class TaskRunner:
    """Agent loop: engine turn, verify command, bounded retry, one worktree per task.

    A task reports success only when its verify command exits 0 in the task's own
    git worktree. Progress is an ordered, durable event list that clients read by
    cursor, so a dropped connection or restarted worker resumes without loss.
    """

    def __init__(self, orchestrator, verify_run=subprocess.run):
        self.owner = orchestrator
        self.verify_run = verify_run
        self.directory = orchestrator.ledger.directory / "tasks"
        self.directory.mkdir(mode=0o700, exist_ok=True)
        os.chmod(self.directory, 0o700)
        self.lock = threading.RLock()
        self.queue = queue.Queue()
        self.queued = set()
        self.active = set()
        self.pending_recovery = {}
        for path in self.directory.glob("*.json"):
            try:
                record = self._load(path.stem)
            except TaskRecordUnavailable as exc:
                self._remember_interrupted_id(
                    path.stem, "task record could not be read during recovery"
                )
                logging.getLogger(__name__).error(
                    "Task %s could not be read during recovery (%s)",
                    path.stem, type(exc).__name__,
                )
                continue
            if record and record["state"] in ("accepted", "running"):
                try:
                    self._event(record, "interrupted", "interrupted", note="worker stopped mid-task")
                except Exception as exc:
                    self._remember_interrupted(
                        record, "task interruption could not be persisted during recovery"
                    )
                    logging.getLogger(__name__).error(
                        "Task %s remains interrupted; recovery save failed (%s)",
                        path.stem, type(exc).__name__,
                    )
        self.worker = threading.Thread(target=self._work, daemon=True)
        self.worker.start()

    def _path(self, identifier):
        return self.directory / (identifier + ".json")

    def _load(self, identifier):
        try:
            text = self._path(identifier).read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except (OSError, UnicodeError) as exc:
            raise TaskRecordUnavailable("task record is unreadable") from exc
        try:
            record = json.loads(text)
        except (ValueError, RecursionError) as exc:
            raise TaskRecordUnavailable("task record is malformed") from exc
        if (
            not isinstance(record, dict)
            or record.get("id") != identifier
            or not isinstance(record.get("lane"), str)
            or not record["lane"].strip()
            or not isinstance(record.get("spec"), dict)
            or not isinstance(record.get("spec", {}).get("acceptance"), str)
            or not isinstance(record.get("spec", {}).get("verify"), str)
            or isinstance(record.get("spec", {}).get("max_attempts"), bool)
            or not isinstance(record.get("spec", {}).get("max_attempts"), int)
            or not 1 <= record["spec"]["max_attempts"] <= MAX_TASK_ATTEMPTS
            or record.get("state") not in TASK_ID_STATES
            or isinstance(record.get("attempts"), bool)
            or not isinstance(record.get("attempts"), int)
            or record["attempts"] < 0
            or isinstance(record.get("max_attempts"), bool)
            or not isinstance(record.get("max_attempts"), int)
            or record["max_attempts"] < 1
            or record["max_attempts"] != record["spec"]["max_attempts"]
            or record["attempts"] > record["max_attempts"]
            or "result" not in record
            or (record["result"] is not None and not isinstance(record["result"], dict))
            or "thread" not in record
            or (record.get("thread") is not None and not isinstance(record["thread"], str))
            or not isinstance(record.get("events"), list)
            or any(
                not isinstance(event, dict)
                or isinstance(event.get("seq"), bool)
                or not isinstance(event.get("seq"), int)
                or event["seq"] != index
                or isinstance(event.get("ts"), bool)
                or not isinstance(event.get("ts"), (int, float))
                or (isinstance(event["ts"], float) and not math.isfinite(event["ts"]))
                or not isinstance(event.get("type"), str)
                or not event["type"]
                for index, event in enumerate(record["events"], start=1)
            )
        ):
            raise TaskRecordUnavailable("task record is malformed")
        return record

    def _save(self, record):
        fd, temporary = tempfile.mkstemp(prefix=".task-", dir=self.directory)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(record, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self._path(record["id"]))
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass

    def _event(self, record, kind, state=None, **fields):
        with self.lock:
            updated = dict(record)
            updated["events"] = list(record["events"])
            if state:
                updated["state"] = state
                if state in ("accepted", "running", "interrupted"):
                    updated["result"] = None
            updated["events"].append(
                {"seq": len(record["events"]) + 1, "ts": self.owner.clock(), "type": kind, **fields}
            )
            self._save(updated)
            record.clear()
            record.update(updated)

    def view(self, record, since=0):
        events = [e for e in record["events"] if e["seq"] > since]
        value = {
            key: record[key]
            for key in ("id", "lane", "state", "attempts", "max_attempts", "result")
        }
        if (
            record["state"] != "succeeded"
            and isinstance(record["result"], dict)
            and record["result"].get("passed") is True
        ):
            value["result"] = None
        value["events"] = events
        value["next"] = events[-1]["seq"] if events else since
        return value

    def submit(self, identifier, lane, spec):
        acceptance, verify = spec.get("acceptance"), spec.get("verify")
        attempts = spec.get("max_attempts", 3)
        if (
            not isinstance(acceptance, str)
            or not acceptance.strip()
            or len(acceptance) > MAX_TEXT
            or not isinstance(verify, str)
            or not shlex.split(verify)
            or isinstance(attempts, bool)
            or not isinstance(attempts, int)
            or not 1 <= attempts <= MAX_TASK_ATTEMPTS
        ):
            raise ValueError("task is invalid")
        identity = {"acceptance": acceptance, "verify": verify, "max_attempts": attempts}
        with self.lock:
            pending = self._persist_pending_recovery(identifier)
            if pending is not None and identifier in self.pending_recovery:
                if pending["spec"] != identity:
                    raise ValueError("id already belongs to a different task")
                return self.view(pending)
            record = self._load(identifier)
            if record:
                if record["spec"] != identity:
                    raise ValueError("id already belongs to a different task")
                if identifier in self.queued or identifier in self.active:
                    return self.view(record)
                if record["state"] in ("accepted", "running"):
                    try:
                        self._event(
                            record, "interrupted", "interrupted",
                            note="task is no longer queued or active",
                        )
                    except Exception as exc:
                        pending = self._remember_interrupted(
                            record, "failure status could not be saved"
                        )
                        logging.getLogger(__name__).error(
                            "Task %s remains interrupted; could not persist recovery status (%s)",
                            identifier, type(exc).__name__,
                        )
                        return self.view(pending)
                if record["state"] == "interrupted":
                    if record["attempts"] >= record["max_attempts"]:
                        if not record["events"] or record["events"][-1]["type"] != "resume_unavailable":
                            try:
                                self._event(
                                    record, "resume_unavailable",
                                    note="attempt limit reached; no attempts remain",
                                )
                            except OSError as exc:
                                raise LaneUnavailable("task state could not be saved") from exc
                        return self.view(record)
                    if not self._lock_available(identifier):
                        try:
                            self._event(
                                record, "resume_deferred",
                                note="previous task process is still active",
                            )
                            return self.view(record)
                        except Exception as exc:
                            durable = self._load(identifier)
                            if durable is not None:
                                logging.getLogger(__name__).error(
                                    "Task %s remains interrupted; could not persist resume status (%s)",
                                    identifier, type(exc).__name__,
                                )
                                return self.view(durable)
                            pending = self._remember_interrupted(
                                record, "resume deferral could not be saved"
                            )
                            return self.view(pending)
                    return self._enqueue_record(
                        record, "resumed", attempts_done=record["attempts"]
                    )
                return self.view(record)
            if self.owner.ledger.unavailable(lane):
                raise LaneUnavailable(
                    "configured Codex lane is unavailable; operator recheck required"
                )
            if not self._lock_available(identifier):
                raise LaneUnavailable("task lock is already held")
            record = {
                "id": identifier, "lane": lane, "spec": identity, "state": "accepted",
                "attempts": 0, "max_attempts": attempts, "result": None,
                "thread": None, "events": [],
            }
            return self._enqueue_record(record, "accepted", verify=verify)

    def _enqueue_record(self, record, event, **fields):
        identifier = record["id"]
        try:
            self.queue.put(identifier)
        except Exception as exc:
            raise LaneUnavailable("task queue is unavailable") from exc
        self.queued.add(identifier)
        try:
            if event == "accepted":
                self._event(record, event, verify=fields["verify"])
            else:
                self._event(record, event, "accepted", **fields)
        except Exception as exc:
            self.queued.discard(identifier)
            durable = self._load(identifier)
            if durable is not None and durable["state"] == "accepted":
                self.queued.add(identifier)
                return self.view(durable)
            raise LaneUnavailable("task state could not be saved") from exc
        return self.view(record)

    def _remember_interrupted(self, record, note):
        self._remember_interrupted_id(record["id"], note)
        visible = dict(record)
        visible["events"] = list(record["events"])
        visible["state"] = "interrupted"
        visible["result"] = None
        return visible

    def _remember_interrupted_id(self, identifier, note):
        with self.lock:
            self.pending_recovery[identifier] = note
            return note

    def _persist_pending_recovery(self, identifier):
        note = self.pending_recovery.get(identifier)
        if note is None:
            return None
        record = self._load(identifier)
        if record is None:
            self.pending_recovery.pop(identifier, None)
            return None
        if record["state"] in ("succeeded", "failed", "unavailable"):
            self.pending_recovery.pop(identifier, None)
            return record
        pending = dict(record)
        pending["events"] = list(record["events"])
        pending["state"] = "interrupted"
        pending["result"] = None
        pending["events"].append(
            {
                "seq": max((event["seq"] for event in pending["events"]), default=0) + 1,
                "ts": self.owner.clock(),
                "type": "interrupted",
                "note": note,
            }
        )
        try:
            self._save(pending)
        except Exception as exc:
            logging.getLogger(__name__).error(
                "Task %s remains interrupted; could not persist recovery status (%s)",
                identifier, type(exc).__name__,
            )
            visible = dict(record)
            visible["state"] = "interrupted"
            visible["result"] = None
            return visible
        self.pending_recovery.pop(identifier, None)
        return pending

    def status(self, identifier, since=0):
        with self.lock:
            pending = self._persist_pending_recovery(identifier)
            if identifier in self.pending_recovery:
                return self.view(pending, since)
            record = self._load(identifier)
            return self.view(record, since) if record else None

    def _work(self):
        while True:
            identifier = self.queue.get()
            with self.lock:
                self.queued.discard(identifier)
                try:
                    started = self._load(identifier)
                except TaskRecordUnavailable as exc:
                    self._remember_interrupted_id(
                        identifier, "task record could not be read before execution"
                    )
                    logging.getLogger(__name__).error(
                        "Task %s remains recoverable; initial record read failed (%s)",
                        identifier, type(exc).__name__,
                    )
                    continue
                if not started or started["state"] != "accepted":
                    continue
                self.active.add(identifier)
            try:
                self._run(identifier)
            except TaskRecordUnavailable as exc:
                self._remember_interrupted_id(
                    identifier, "task record became unreadable during execution"
                )
                logging.getLogger(__name__).error(
                    "Task %s remains recoverable; record read failed (%s)",
                    identifier, type(exc).__name__,
                )
            except Exception as exc:  # noqa: BLE001 - keep the worker alive
                try:
                    record = self._load(identifier)
                except TaskRecordUnavailable as read_exc:
                    self._remember_interrupted_id(
                        identifier, "task record could not be read while recording failure"
                    )
                    logging.getLogger(__name__).error(
                        "Task %s remains recoverable; failure record read failed (%s)",
                        identifier, type(read_exc).__name__,
                    )
                else:
                    if record and record["state"] in ("accepted", "running"):
                        record["result"] = {"passed": False, "error": type(exc).__name__}
                        try:
                            self._event(record, "failed", "failed", error=type(exc).__name__)
                        except Exception as persist_exc:  # noqa: BLE001
                            try:
                                durable = self._load(identifier)
                            except TaskRecordUnavailable as read_exc:
                                self._remember_interrupted_id(
                                    identifier, "task record could not be read after failure"
                                )
                                logging.getLogger(__name__).error(
                                    "Task %s remains recoverable; failure record read failed (%s)",
                                    identifier, type(read_exc).__name__,
                                )
                            else:
                                if durable is not None:
                                    self._remember_interrupted(
                                        durable, "task failed but terminal status could not be saved"
                                    )
                                logging.getLogger(__name__).error(
                                    "Task %s failed (%s); could not persist failure status (%s)",
                                    identifier, type(exc).__name__, type(persist_exc).__name__,
                                )
                    elif record is None:
                        logging.getLogger(__name__).error(
                            "Task %s failed (%s); task record is unavailable",
                            identifier, type(exc).__name__,
                        )
            finally:
                with self.lock:
                    self.active.discard(identifier)

    def _claim_task_lock(self, identifier):
        lock_path = self.directory / (identifier + ".lock")
        flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW
        try:
            fd = os.open(lock_path, flags, 0o600)
        except OSError as exc:
            raise LaneUnavailable("task lock is unavailable") from exc
        try:
            try:
                info = os.fstat(fd)
            except OSError as exc:
                raise LaneUnavailable("task lock is unavailable") from exc
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) & 0o077
            ):
                raise LaneUnavailable("task lock is unsafe")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                os.close(fd)
                return None
            except OSError as exc:
                raise LaneUnavailable("task lock is unavailable") from exc
            lease = _read_task_session_lease(fd)
            if lease is not None:
                session_id, start_token = lease
                current_start = _task_process_start_token(session_id)
                if current_start is not None and current_start != start_token:
                    # The session leader PID was reused after its session ended.
                    os.ftruncate(fd, 0)
                elif _task_session_has_other_processes_safely(session_id, os.getpid()):
                    os.close(fd)
                    return None
                else:
                    os.ftruncate(fd, 0)
            return fd
        except BaseException:
            os.close(fd)
            raise

    def _lock_available(self, identifier):
        fd = self._claim_task_lock(identifier)
        if fd is None:
            return False
        os.close(fd)
        return True

    def _git(self, *args, cwd, pass_fds=()):
        return subprocess.run(
            ["git", "-c", "user.name=mairon", "-c", "user.email=mairon@localhost", *args],
            cwd=cwd, capture_output=True, text=True, timeout=120, check=False,
            pass_fds=pass_fds,
        )

    def _worktree(self, record, pass_fds=()):
        path = self.owner.ledger.directory / "worktrees" / record["id"]
        if path.is_dir():
            return path
        path.parent.mkdir(mode=0o700, exist_ok=True)
        made = self._git(
            "worktree", "add", "--detach", str(path), "HEAD", cwd=self.owner.repo,
            pass_fds=pass_fds,
        )
        if made.returncode:
            return None
        return path

    def _run(self, identifier):
        record = self._load(identifier)
        if not record or record["state"] != "accepted":
            return
        task_lock = self._claim_task_lock(identifier)
        if task_lock is None:
            try:
                self._event(
                    record, "resume_deferred", "interrupted",
                    note="previous task process is still active",
                )
            except Exception as exc:
                durable = self._load(identifier)
                if durable is None:
                    durable = record
                self._remember_interrupted(
                    durable, "resume deferral could not be saved"
                )
                logging.getLogger(__name__).error(
                    "Task %s remains interrupted; could not persist resume status (%s)",
                    identifier, type(exc).__name__,
                )
            return
        try:
            self._run_locked(identifier, record, task_lock)
        finally:
            os.close(task_lock)

    def _run_locked(self, identifier, record, task_lock):
        owner, spec = self.owner, record["spec"]
        record["state"] = "running"
        self._save(record)
        inherited_lock = (task_lock,)

        def interrupt_uncertain(phase, note):
            if record["attempts"] >= record["max_attempts"]:
                note += "; no attempts remain"
            else:
                note += "; explicit resume required"
            try:
                self._event(record, "interrupted", "interrupted", phase=phase, note=note)
            except Exception as exc:
                self._remember_interrupted(
                    record, f"{note}; interruption status could not be saved ({type(exc).__name__})"
                )

        tree = self._worktree(record, pass_fds=inherited_lock)
        if tree is None:
            record["result"] = {"passed": False, "error": "worktree unavailable"}
            self._event(record, "failed", "failed", error="worktree unavailable")
            return
        self._event(record, "worktree_ready")
        last_output = ""
        command = shlex.split(spec["verify"])
        while record["attempts"] < spec["max_attempts"]:
            owner.recheck_expired_latch()
            if owner.ledger.unavailable(record["lane"]):
                self._event(record, "unavailable", "unavailable", note="lane unavailable")
                return
            record["attempts"] += 1
            number = record["attempts"]
            self._event(record, "attempt_started", attempt=number)
            prompt = (
                "Make the change below in this repository checkout. Do not commit.\n"
                f"Acceptance criteria:\n{spec['acceptance']}\n"
                f"The change is accepted only when this command exits 0: {spec['verify']}\n"
            )
            if last_output:
                prompt += f"The last verify run failed with:\n{last_output}\n"
            output = owner.ledger.directory / f"{identifier}.{uuid.uuid4().hex}.task-reply"
            try:
                engine_result = _run_task_subprocess(
                    owner.run,
                    owner._command(output, record["thread"], prompt), cwd=tree, input=prompt,
                    capture_output=True, text=True, timeout=None, check=False,
                    task_lock_fd=task_lock, pass_fds=inherited_lock,
                )
                if engine_result.descendants_active:
                    interrupt_uncertain(
                        "engine", "engine process group still active",
                    )
                    return
                result = engine_result.completed
                try:
                    reply, thread, limit = owner._interpret(result, output)
                except (OSError, UnicodeError) as exc:
                    raise _TaskExecutionAmbiguous("engine reply could not be read") from exc
            except _TaskExecutionAmbiguous as exc:
                interrupt_uncertain(
                    "engine", f"engine result is uncertain ({type(exc).__name__})",
                )
                return
            except (OSError, subprocess.SubprocessError, UnicodeError):
                result, reply, thread, limit = None, "", None, None
            finally:
                try:
                    output.unlink()
                except FileNotFoundError:
                    pass
            record["thread"] = thread or record["thread"]
            if limit:
                owner.ledger.mark_unavailable(record["lane"], *limit)
                self._event(record, "unavailable", "unavailable", reason=limit[0], until=limit[1])
                return
            engine_ok = bool(result and result.returncode == 0 and reply)
            self._event(record, "engine_finished", attempt=number, ok=engine_ok)
            if not engine_ok:
                interrupt_uncertain("engine", "engine did not confirm completion")
                return
            self._event(record, "verify_started", attempt=number)
            try:
                verify_result = _run_task_subprocess(
                    self.verify_run,
                    command, cwd=tree, capture_output=True, text=True,
                    timeout=600, check=False, task_lock_fd=task_lock, pass_fds=inherited_lock,
                )
                if verify_result.descendants_active:
                    interrupt_uncertain(
                        "verify", "verify process group still active",
                    )
                    return
                check = verify_result.completed
                passed, code = check.returncode == 0, check.returncode
                last_output = ((check.stdout or "") + (check.stderr or ""))[-OUTPUT_TAIL:]
            except _TaskExecutionAmbiguous as exc:
                interrupt_uncertain(
                    "verify", f"verify supervisor result is uncertain ({type(exc).__name__})",
                )
                return
            except (OSError, subprocess.SubprocessError) as exc:
                passed, code, last_output = False, None, type(exc).__name__
            if passed:
                self._finish_success(record, tree, last_output, inherited_lock)
                return
            self._event(record, "verify_failed", attempt=number, exit=code, output=last_output)
            if record["attempts"] < spec["max_attempts"]:
                self._event(record, "retrying", next_attempt=number + 1)
        record["result"] = {"passed": False, "attempts": record["attempts"], "output": last_output}
        self._event(record, "failed", "failed", attempts=record["attempts"])

    def _finish_success(self, record, tree, output, pass_fds=()):
        self._git("add", "-A", cwd=tree, pass_fds=pass_fds).check_returncode()
        staged = self._git("diff", "--cached", "--quiet", cwd=tree, pass_fds=pass_fds)
        if staged.returncode == 1:
            self._git(
                "commit", "-q", "-m", "mairon task " + record["id"], cwd=tree, pass_fds=pass_fds,
            ).check_returncode()
        else:
            staged.check_returncode()
        head = self._git("rev-parse", "--verify", "HEAD", cwd=tree, pass_fds=pass_fds)
        head.check_returncode()
        commit = head.stdout.strip()
        self._git(
            "update-ref", "refs/mairon/tasks/" + record["id"], commit,
            cwd=self.owner.repo, pass_fds=pass_fds,
        ).check_returncode()
        record["result"] = {"passed": True, "attempts": record["attempts"], "commit": commit, "output": output}
        self._event(record, "verify_passed", attempt=record["attempts"], output=output)
        self._event(record, "succeeded", "succeeded", commit=commit)


def verify_pinned(repo, commit, verify, run=subprocess.run, timeout=600):
    """Re-run verify in a fresh detached checkout of one exact commit."""
    repo = Path(repo)
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
        raise ValueError("commit must be a full object id")
    scratch = Path(tempfile.mkdtemp(prefix="mairon-pinned-"))
    tree = scratch / "tree"
    try:
        made = subprocess.run(
            ["git", "worktree", "add", "--detach", str(tree), commit],
            cwd=repo, capture_output=True, text=True, timeout=120, check=False,
        )
        if made.returncode:
            return {"passed": False, "commit": commit, "error": "checkout failed"}
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=tree, capture_output=True, text=True, check=False
        ).stdout.strip()
        check = run(shlex.split(verify), cwd=tree, capture_output=True, text=True, timeout=timeout, check=False)
        return {
            "passed": check.returncode == 0 and head == commit,
            "commit": head,
            "exit": check.returncode,
            "output": ((check.stdout or "") + (check.stderr or ""))[-OUTPUT_TAIL:],
        }
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(tree)], cwd=repo, capture_output=True, check=False)
        shutil.rmtree(scratch, ignore_errors=True)


def create_handler(orchestrator, *, mode="managed"):
    if mode not in ("managed", "fixture"):
        raise ValueError("invalid orchestrator mode")

    class Handler(BaseHTTPRequestHandler):
        server_version = "MaironOrchestrator/1"

        def log_message(self, _format, *_args):
            pass

        def respond(self, status, value):
            body = json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if self.path != "/v1/chat":
                return self.respond(404, {"error": "not found"})
            auth = self.headers.get("Authorization", "")
            if not auth.isascii() or not hmac.compare_digest(
                auth, "Bearer " + orchestrator.bearer
            ):
                return self.respond(401, {"error": "unauthorized"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 2 <= length <= MAX_BODY:
                    raise ValueError
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise TypeError
                op = body.get("op")
                if op == "health":
                    lane = body.get("lane")
                    if not isinstance(lane, str) or not LANE.fullmatch(lane):
                        raise ValueError
                    if lane != orchestrator.lane:
                        return self.respond(409, {"error": "lane mismatch"})
                    # Liveness is independent of the agent process and persisted latch.
                    # No verified install manifest is available to this listener yet.
                    return self.respond(200, {
                        "ok": True, "lane": orchestrator.lane, "protocol_version": 1,
                        "revision": "unknown", "mode": mode,
                    })
                if op == "ping":
                    if body.get("lane", orchestrator.lane) != orchestrator.lane:
                        return self.respond(409, {"error": "lane mismatch"})
                    capabilities = orchestrator.ping()
                    if not capabilities:
                        return self.respond(
                            503, {"error": "configured Codex lane is unavailable"}
                        )
                    return self.respond(200, capabilities)
                lane = body.get("lane")
                if lane != orchestrator.lane:
                    return self.respond(409, {"error": "lane mismatch"})
                if op == "decisions":
                    if not isinstance(body.get("requests"), list):
                        raise TypeError
                    return self.respond(200, orchestrator.decisions(body["requests"]))
                if not isinstance(body.get("id"), str):
                    raise TypeError
                identifier = str(uuid.UUID(body["id"]))
                if identifier != body.get("id"):
                    raise ValueError
                if op == "send":
                    text = body.get("text")
                    attachments = body.get("attachments")
                    if attachments is None and "attachment" in body:
                        attachments = [body["attachment"]]
                    if (
                        not isinstance(text, str)
                        or (not text.strip() and not attachments)
                        or len(text) > MAX_TEXT
                    ):
                        raise ValueError
                    try:
                        result = orchestrator.submit(
                            identifier, lane, text, attachments
                        )
                    except UnsupportedAttachment:
                        return self.respond(
                            422,
                            {
                                "not_sent": True,
                                "id": identifier,
                                "lane": lane,
                                "error": "unsupported_attachment",
                            },
                        )
                    return self.respond(200, result)
                if op in ("task", "task_status"):
                    if orchestrator.tasks is None:
                        raise AdapterError("orchestrator dispatch is disabled")
                    if op == "task":
                        return self.respond(
                            200, orchestrator.tasks.submit(identifier, lane, body)
                        )
                    since = body.get("since", 0)
                    if isinstance(since, bool) or not isinstance(since, int) or since < 0:
                        raise ValueError
                    result = orchestrator.tasks.status(identifier, since)
                    return (
                        self.respond(200, result)
                        if result
                        else self.respond(404, {"error": "task not found"})
                    )
                if op == "status":
                    result = orchestrator.status(identifier)
                    return (
                        self.respond(200, result)
                        if result
                        else self.respond(404, {"error": "turn not found"})
                    )
                return self.respond(400, {"error": "invalid operation"})
            except (ValueError, TypeError, json.JSONDecodeError):
                return self.respond(400, {"error": "invalid request"})
            except LaneUnavailable as exc:
                return self.respond(503, {"error": str(exc)})
            except AdapterError:
                return self.respond(
                    503, {"error": "configured Codex lane is unavailable"}
                )

    return Handler


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--state", required=True, type=Path, help="owner-only bearer file"
    )
    parser.add_argument("--lane", required=True, help="this host's lane ID")
    parser.add_argument(
        "--repo", required=True, type=Path, help="repository used as Codex cwd"
    )
    parser.add_argument("--port", type=int, default=18798)
    parser.add_argument(
        "--engine",
        choices=ENGINES,
        default="codex",
        help="agent CLI this lane runs: codex exec, claude -p or agy --print",
    )
    parser.add_argument(
        "--codex",
        default=None,
        help="configured engine executable (default: the engine name)",
    )
    parser.add_argument(
        "--clear-unavailable",
        action="store_true",
        help="recheck login, clear the persisted unavailable latch, and exit",
    )
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    def build_orchestrator():
        return Orchestrator(
            args.state,
            args.lane,
            args.repo,
            args.codex or args.engine,
            dispatch=not args.clear_unavailable,
            engine=args.engine,
            claim_listener=True,
        )

    try:
        if args.clear_unavailable:
            orchestrator = build_orchestrator()
            try:
                if not orchestrator.clear_unavailable(requeue=False):
                    parser.exit(
                        1,
                        "mairon_orchestrator: Codex login recheck failed; lane remains unavailable\n",
                    )
            finally:
                os.close(orchestrator.listener_lock)
            return 0
        # Bind before dispatch so a failed bind cannot start recovery or workers.
        with ThreadingHTTPServer(("127.0.0.1", args.port), BaseHTTPRequestHandler) as server:
            orchestrator = build_orchestrator()
            server.RequestHandlerClass = create_handler(orchestrator)
            # Keep the non-inheritable lock FD until process exit. Daemon workers
            # may still write after serve_forever stops, so do not unlock here.
            server.serve_forever()
    except (OSError, AdapterError) as exc:
        parser.exit(1, f"mairon_orchestrator: {exc}\n")


if __name__ == "__main__":
    main()
