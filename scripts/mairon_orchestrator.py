#!/usr/bin/env python3
"""Loopback conversational adapter for an explicitly authorized Codex lane."""

from __future__ import annotations

import argparse
import hmac
import json
import logging
import os
import queue
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

LANE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
MAX_BODY = 32768
MAX_TEXT = 12000


class AdapterError(Exception):
    pass


class LaneUnavailable(AdapterError):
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


class Ledger:
    """Owner-only turn and per-lane recent-thread storage."""

    def __init__(self, state_dir: Path, scope):
        self.directory = state_dir
        self.path = state_dir / "turns.json"
        self.lock = threading.RLock()
        self.scope = scope
        state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        if state_dir.is_symlink() or state_dir.stat().st_uid != os.getuid():
            raise AdapterError("orchestrator state directory is unsafe")
        os.chmod(state_dir, 0o700)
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
        if any(lane != scope["lane"] for lane in self.data["unavailable"]):
            raise AdapterError("orchestrator state contains availability for another lane")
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
        if not isinstance(data["unavailable"], dict):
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

    def create(self, identifier, lane, text):
        with self.lock:
            if lane != self.scope["lane"]:
                raise ValueError("turn lane does not match the configured lane")
            old = self.data["turns"].get(identifier)
            if old:
                if old["lane"] != lane or old["text"] != text:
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
        self, identifier, state, reply=None, thread_id=None, unavailable_reason=None
    ):
        with self.lock:
            item = self.data["turns"][identifier]
            item["state"] = state
            item["reply"] = reply
            if thread_id:
                self.data["threads"][item["lane"]] = thread_id
            if unavailable_reason:
                self.data["unavailable"][item["lane"]] = unavailable_reason
            self._save()


class Orchestrator:
    def __init__(
        self, state_file, lane, repo, codex="codex", run=subprocess.run, dispatch=True
    ):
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
            raise AdapterError("configured Codex executable is unavailable")
        self.codex = resolved
        state_dir = self.state_file.parent / (
            "." + self.state_file.name + ".orchestrator"
        )
        self.ledger = Ledger(state_dir, scope)
        self.jobs = queue.Queue()
        self.dispatch = dispatch
        self.worker = None
        if not dispatch:
            return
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

    def ping(self):
        if self.ledger.unavailable(self.lane):
            return False
        return self.login_status()

    def login_status(self):
        try:
            result = self.run(
                [self.codex, "login", "status"],
                cwd=self.repo,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return result.returncode == 0

    def submit(self, identifier, lane, text):
        if not self.dispatch:
            raise AdapterError("orchestrator dispatch is disabled")
        item, created = self.ledger.create(identifier, lane, text)
        if created:
            self.jobs.put(identifier)
        return self.response(item)

    def clear_unavailable(self, requeue=True):
        if not self.login_status():
            return False
        with self.ledger.lock:
            self.ledger.data["unavailable"].pop(self.lane, None)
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

    def _execute(self, identifier):
        item = self.ledger.get(identifier)
        if not item or item["state"] != "pending" or item["attempted"]:
            return
        if self.ledger.unavailable(item["lane"]):
            return
        self.ledger.begin(identifier)
        thread_id = self.ledger.thread(item["lane"])
        output = self.ledger.directory / (identifier + ".reply")
        if thread_id:
            command = [
                self.codex,
                "exec",
                "resume",
                "--json",
                "-o",
                str(output),
                thread_id,
                "-",
            ]
        else:
            command = [self.codex, "exec", "--json", "-o", str(output), "-"]
        observed_thread = None
        try:
            result = self.run(
                command,
                cwd=self.repo,
                input=item["text"],
                capture_output=True,
                text=True,
                timeout=None,
                check=False,
            )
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
            reply = (
                output.read_text(encoding="utf-8").strip() if output.is_file() else ""
            )
            current_thread = observed_thread or thread_id
            if result.returncode == 0 and reply and current_thread:
                self.ledger.finish(identifier, "replied", reply, current_thread)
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
                observed_thread or thread_id,
                "Codex exec failed; operator recheck required",
            )
        finally:
            try:
                output.unlink()
            except FileNotFoundError:
                pass


def create_handler(orchestrator):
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
                if op == "ping":
                    if body.get("lane", orchestrator.lane) != orchestrator.lane:
                        return self.respond(409, {"error": "lane mismatch"})
                    if not orchestrator.ping():
                        return self.respond(
                            503, {"error": "configured Codex lane is unavailable"}
                        )
                    return self.respond(200, {"ok": True})
                lane = body.get("lane")
                if lane != orchestrator.lane:
                    return self.respond(409, {"error": "lane mismatch"})
                if not isinstance(body.get("id"), str):
                    raise TypeError
                identifier = str(uuid.UUID(body["id"]))
                if identifier != body.get("id"):
                    raise ValueError
                if op == "send":
                    text = body.get("text")
                    if (
                        not isinstance(text, str)
                        or not text.strip()
                        or len(text) > MAX_TEXT
                    ):
                        raise ValueError
                    return self.respond(
                        200, orchestrator.submit(identifier, lane, text)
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
    parser.add_argument("--codex", default="codex", help="configured Codex executable")
    parser.add_argument(
        "--clear-unavailable",
        action="store_true",
        help="recheck login, clear the persisted unavailable latch, and exit",
    )
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    try:
        orchestrator = Orchestrator(
            args.state,
            args.lane,
            args.repo,
            args.codex,
            dispatch=not args.clear_unavailable,
        )
        if args.clear_unavailable:
            if not orchestrator.clear_unavailable(requeue=False):
                parser.exit(
                    1,
                    "mairon_orchestrator: Codex login recheck failed; lane remains unavailable\n",
                )
            return 0
        ThreadingHTTPServer(
            ("127.0.0.1", args.port), create_handler(orchestrator)
        ).serve_forever()
    except (OSError, AdapterError) as exc:
        parser.exit(1, f"mairon_orchestrator: {exc}\n")


if __name__ == "__main__":
    main()
