"""Serve the Mairon web client on loopback and proxy its fixed local APIs."""

from __future__ import annotations

import argparse
import base64
import binascii
import hmac
import http.client
import ipaddress
import json
import mimetypes
import os
import re
import selectors
import shutil
import ssl
import stat
import subprocess
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, unquote, urlsplit

CHAT_HOST = "127.0.0.1"
CHAT_PORT = 18796
CHAT_BEARER_PATH = Path.home() / ".local/share/mairon/chat/bearer"
WORK_ORIGIN_PATH = Path.home() / ".local/share/mairon/desktop/work-origin"
WORK_BEARER_PATH = Path.home() / ".local/share/mairon/desktop/work-bearer"
CMUX_WORKSPACES_PATH = Path.home() / ".local/share/mairon/cmux/workspaces.json"
MAX_CHAT_REQUEST = 46 * 1024 * 1024
MAX_WORK_REQUEST = 64 * 1024
MAX_MEDIA_UPLOAD = 32 * 1024 * 1024
MAX_JSON_RESPONSE = 4 * 1024 * 1024
MAX_MEDIA_RESPONSE = 24 * 1024 * 1024
MAX_STATIC_ASSET = 32 * 1024 * 1024
_LANE = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
_SHA = re.compile(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})\Z")
_FILENAME = re.compile(r"[^/\\\x00-\x1f\x7f]{1,255}\Z")
_TOKEN = re.compile(r"[A-Za-z0-9._~+/=-]{32,512}\Z")
_CMUX_LABEL = re.compile(r"[^\x00-\x1f\x7f]{1,80}\Z")
_CMUX_STATUS = re.compile(r"[A-Za-z0-9_. -]{1,64}\Z")
# cmux's documented todo lifecycle lanes, limited to the public vocabulary.
_CMUX_STATUS_VALUES = frozenset({"todo", "working", "needs-attention", "review", "done"})
MAX_CMUX_CONFIG_BYTES = 8192
MAX_CMUX_WORKSPACES = 16
MAX_CMUX_OUTPUT_BYTES = 4096
CMUX_PROCESS_TIMEOUT = 2.0
CMUX_STATUS_TTL = 30.0


class CmuxConfigError(ValueError):
    pass


class CmuxRevisionConflict(ValueError):
    pass


class CmuxAuthorizationChanged(ValueError):
    pass


class CmuxWorkspaceStore:
    """Read only status for user-authorized cmux workspace UUIDs."""

    def __init__(self, path: Path, executable: Optional[str] = None, popen=subprocess.Popen,
                 now=time.time, monotonic=time.monotonic):
        self.path = path
        self.executable = executable
        self.popen = popen
        self.now = now
        self.monotonic = monotonic
        self.lock = threading.RLock()
        self.revision = 0
        self.generation = 0
        self.authorized: dict[str, str] = {}
        self.config_state = "unconfigured"
        self.cache = {}
        self.active = {}

    def _clear_authorization_locked(self, state: str):
        self.generation += 1
        self.authorized = {}
        self.cache.clear()
        self.config_state = state
        for processes in self.active.values():
            for process in list(processes):
                try:
                    process.terminate()
                except OSError:
                    pass

    @staticmethod
    def _directory_is_private(directory: Path) -> bool:
        try:
            info = directory.lstat()
        except OSError:
            return False
        return (
            stat.S_ISDIR(info.st_mode)
            and info.st_uid == os.getuid()
            and info.st_mode & 0o077 == 0
        )

    @staticmethod
    def validate_workspaces(value):
        if not isinstance(value, list) or len(value) > MAX_CMUX_WORKSPACES:
            raise ValueError
        rows = []
        seen = set()
        for item in value:
            if not isinstance(item, dict) or set(item) != {"id", "label"}:
                raise ValueError
            workspace_id = item["id"]
            label = item["label"]
            if not isinstance(workspace_id, str) or not isinstance(label, str):
                raise ValueError
            try:
                canonical_id = str(uuid.UUID(workspace_id))
            except (ValueError, AttributeError):
                raise ValueError from None
            if workspace_id.lower() != canonical_id or canonical_id in seen:
                raise ValueError
            if not _CMUX_LABEL.fullmatch(label) or label != label.strip():
                raise ValueError
            rows.append({"id": canonical_id, "label": label})
            seen.add(canonical_id)
        return rows

    def _read_config_locked(self):
        if not self.path.parent.exists():
            if self.authorized or self.config_state != "unconfigured":
                self.generation += 1
            self.revision = 0
            self._clear_authorization_locked("unconfigured")
            return {"config_state": "unconfigured", "revision": 0, "workspaces": []}
        if not self._directory_is_private(self.path.parent):
            self._clear_authorization_locked("error")
            raise CmuxConfigError("configuration directory is invalid")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(self.path, flags)
        except FileNotFoundError:
            if self.authorized or self.config_state != "unconfigured":
                self.generation += 1
            self.revision = 0
            self._clear_authorization_locked("unconfigured")
            return {"config_state": "unconfigured", "revision": 0, "workspaces": []}
        except OSError as exc:
            self._clear_authorization_locked("error")
            raise CmuxConfigError("configuration file is unavailable") from exc
        try:
            info = os.fstat(descriptor)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
                or info.st_size > MAX_CMUX_CONFIG_BYTES
            ):
                self._clear_authorization_locked("error")
                raise CmuxConfigError("configuration file is invalid")
            chunks = bytearray()
            while len(chunks) <= MAX_CMUX_CONFIG_BYTES:
                block = os.read(descriptor, min(1024, MAX_CMUX_CONFIG_BYTES + 1 - len(chunks)))
                if not block:
                    break
                chunks.extend(block)
            if len(chunks) > MAX_CMUX_CONFIG_BYTES:
                self._clear_authorization_locked("error")
                raise CmuxConfigError("configuration file is too large")
        except OSError as exc:
            self._clear_authorization_locked("error")
            raise CmuxConfigError("configuration file is unavailable") from exc
        finally:
            os.close(descriptor)
        try:
            value = json.loads(chunks)
            if not isinstance(value, dict) or set(value) != {"revision", "workspaces"}:
                raise ValueError
            revision = value["revision"]
            if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
                raise ValueError
            rows = self.validate_workspaces(value["workspaces"])
        except (ValueError, TypeError, UnicodeError, json.JSONDecodeError):
            with self.lock:
                self._clear_authorization_locked("error")
            raise CmuxConfigError("configuration file is invalid") from None
        authorized = {row["id"]: row["label"] for row in rows}
        if revision != self.revision or authorized != self.authorized:
            self.generation += 1
        self.revision = revision
        removed = set(self.authorized) - {row["id"] for row in rows}
        for workspace_id in removed:
            self.cache.pop(workspace_id, None)
            for process in list(self.active.get(workspace_id, ())):
                try:
                    process.terminate()
                except OSError:
                    pass
        self.authorized = authorized
        self.config_state = "ready"
        return {"config_state": "ready", "revision": revision, "workspaces": rows}

    def configuration(self):
        with self.lock:
            try:
                return self._read_config_locked()
            except CmuxConfigError:
                self.config_state = "error"
                return {"config_state": "error", "revision": None, "workspaces": []}

    def _write_config_locked(self, revision: int, rows):
        parent = self.path.parent
        try:
            parent.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            parent.mkdir(mode=0o700, exist_ok=True)
        except OSError as exc:
            raise CmuxConfigError("configuration directory is unavailable") from exc
        if not self._directory_is_private(parent) or not self._directory_is_private(parent.parent):
            raise CmuxConfigError("configuration directory is invalid")
        payload = json.dumps(
            {"revision": revision, "workspaces": rows},
            separators=(",", ":"),
            ensure_ascii=True,
        ).encode("ascii")
        if len(payload) > MAX_CMUX_CONFIG_BYTES:
            raise CmuxConfigError("configuration file is too large")
        descriptor, temporary = tempfile.mkstemp(prefix=".workspaces-", dir=parent)
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "wb") as output:
                output.write(payload)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, self.path)
            directory_fd = os.open(parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError as exc:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise CmuxConfigError("configuration could not be saved") from exc

    def replace(self, expected_revision: int, rows):
        normalized = self.validate_workspaces(rows)
        with self.lock:
            config = self._read_config_locked()
            if config["revision"] != expected_revision:
                raise CmuxRevisionConflict
            new_revision = expected_revision + 1
            self._write_config_locked(new_revision, normalized)
            new_ids = {item["id"] for item in normalized}
            revoked = set(self.authorized) - new_ids
            for workspace_id in revoked:
                self.cache.pop(workspace_id, None)
                for process in list(self.active.get(workspace_id, ())):
                    try:
                        process.terminate()
                    except OSError:
                        pass
            self.revision = new_revision
            self.generation += 1
            self.authorized = {item["id"]: item["label"] for item in normalized}
            self.config_state = "ready"
            return {"config_state": "ready", "config_revision": new_revision, "workspaces": normalized}

    def _current(self, workspace_id: str, revision: int, generation: int) -> bool:
        with self.lock:
            return self.revision == revision and self.generation == generation and workspace_id in self.authorized

    def _stop_process(self, process):
        if process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=0.1)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    process.kill()
                except OSError:
                    pass
        try:
            process.wait(timeout=0.2)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if process.stdout:
            try:
                process.stdout.close()
            except OSError:
                pass

    def _status_from_output(self, data):
        try:
            value = json.loads(data)
            if isinstance(value, dict) and isinstance(value.get("result"), dict):
                value = value["result"]
            status = value.get("status") if isinstance(value, dict) else None
        except (ValueError, TypeError, json.JSONDecodeError):
            status = None
        if (
            not isinstance(status, str)
            or not _CMUX_STATUS.fullmatch(status)
            or status not in _CMUX_STATUS_VALUES
        ):
            raise CmuxConfigError("unsupported cmux status response")
        return status

    def _run_status(self, workspace_id: str, revision: int, generation: int):
        executable = self.executable or shutil.which("cmux")
        if not executable:
            return None, "cmux_unavailable"
        params = json.dumps({"workspace_id": workspace_id}, separators=(",", ":"))
        with self.lock:
            if self.revision != revision or self.generation != generation or workspace_id not in self.authorized:
                raise CmuxAuthorizationChanged
            process = self.popen(
                [executable, "rpc", "workspace.status.get", params],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                shell=False,
            )
            self.active.setdefault(workspace_id, set()).add(process)
        deadline = self.monotonic() + CMUX_PROCESS_TIMEOUT
        output = bytearray()
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                while True:
                    if not self._current(workspace_id, revision, generation):
                        raise CmuxAuthorizationChanged
                    remaining = deadline - self.monotonic()
                    if remaining <= 0:
                        return None, "timeout"
                    events = selector.select(min(remaining, 0.05))
                    for key, _ in events:
                        chunk = os.read(key.fd, min(1024, MAX_CMUX_OUTPUT_BYTES + 1 - len(output)))
                        if not chunk:
                            selector.unregister(key.fileobj)
                            try:
                                process.wait(timeout=max(0.01, deadline - self.monotonic()))
                            except subprocess.TimeoutExpired:
                                return None, "timeout"
                            if process.returncode != 0:
                                return None, "cmux_unavailable"
                            return self._status_from_output(output), None
                        output.extend(chunk)
                        if len(output) > MAX_CMUX_OUTPUT_BYTES:
                            return None, "unsupported_response"
                    if process.poll() is not None and not events and not selector.get_map():
                        if process.returncode != 0:
                            return None, "cmux_unavailable"
                        return self._status_from_output(output), None
        except CmuxAuthorizationChanged:
            raise
        except (OSError, ValueError, CmuxConfigError):
            return None, "unsupported_response"
        finally:
            self._stop_process(process)
            with self.lock:
                current = self.active.get(workspace_id)
                if current is not None:
                    current.discard(process)
                    if not current:
                        self.active.pop(workspace_id, None)

    def snapshot(self, *, force: bool = False):
        now = int(self.now())
        with self.lock:
            config = self._read_config_locked()
            revision = config["revision"]
            generation = self.generation
            rows = config["workspaces"]
            if config["config_state"] == "unconfigured":
                return {"config_state": "unconfigured", "state": "unconfigured", "config_revision": 0, "observed_at": now, "workspaces": []}
            if not rows:
                return {"config_state": "ready", "state": "empty", "config_revision": revision, "observed_at": now, "workspaces": []}
        results = []
        try:
            for item in rows:
                workspace_id = item["id"]
                with self.lock:
                    if self.revision != revision or self.generation != generation or workspace_id not in self.authorized:
                        raise CmuxAuthorizationChanged
                    cached = self.cache.get(workspace_id)
                age = self.now() - cached["status_observed_at"] if cached else None
                if cached and not force and age <= CMUX_STATUS_TTL:
                    results.append({**item, "status": cached["status"], "status_state": "fresh", "status_observed_at": cached["status_observed_at"], "reason": None})
                    continue
                status, reason = self._run_status(workspace_id, revision, generation)
                if reason is None:
                    observed = int(self.now())
                    with self.lock:
                        if self.revision != revision or self.generation != generation or workspace_id not in self.authorized:
                            raise CmuxAuthorizationChanged
                        self.cache[workspace_id] = {"status": status, "status_observed_at": observed}
                    results.append({**item, "status": status, "status_state": "fresh", "status_observed_at": observed, "reason": None})
                elif cached:
                    results.append({**item, "status": cached["status"], "status_state": "stale", "status_observed_at": cached["status_observed_at"], "reason": reason})
                else:
                    results.append({**item, "status": None, "status_state": "unavailable", "status_observed_at": None, "reason": reason})
        except CmuxAuthorizationChanged:
            raise
        with self.lock:
            if self.revision != revision or self.generation != generation or any(row["id"] not in self.authorized for row in results):
                raise CmuxAuthorizationChanged
        state = "ready" if all(row["status_state"] == "fresh" for row in results) else "partial"
        return {"config_state": "ready", "state": state, "config_revision": revision, "observed_at": int(self.now()), "workspaces": results}


class ServerConfigurationError(ValueError):
    pass


def read_private_value(path: Path, *, kind: str) -> str:
    try:
        info = path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or info.st_size > 4096
        ):
            raise ServerConfigurationError(
                "private configuration file permissions are invalid"
            )
        value = path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError) as exc:
        raise ServerConfigurationError("private configuration is unavailable") from exc
    if kind == "token":
        if not _TOKEN.fullmatch(value):
            raise ServerConfigurationError("private credential is invalid")
        return value
    if kind == "origin":
        try:
            parsed = urlsplit(value)
            _ = parsed.port
        except ValueError as exc:
            raise ServerConfigurationError("private work origin is invalid") from exc
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port == 0
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
            or "?" in value
            or "#" in value
            or "\r" in value
            or "\n" in value
        ):
            raise ServerConfigurationError("private work origin is invalid")
        return f"https://{parsed.netloc}"
    raise ServerConfigurationError("unknown private value type")


def _response_headers(handler: BaseHTTPRequestHandler, content_type: str, length: int):
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(length))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Referrer-Policy", "no-referrer")
    handler.send_header("X-Frame-Options", "DENY")
    handler.send_header(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' blob: data:; media-src 'self' blob:; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'; object-src 'none'",
    )


def _safe_json(value, secrets: tuple[str, ...]):
    if isinstance(value, str):
        for secret in secrets:
            if secret:
                value = value.replace("Bearer " + secret, "[redacted]")
                value = value.replace(secret, "[redacted]")
        return value
    if isinstance(value, list):
        return [_safe_json(item, secrets) for item in value]
    if isinstance(value, dict):
        return {
            _safe_json(key, secrets): _safe_json(item, secrets)
            for key, item in value.items()
        }
    return value


def _validate_chat(body: dict) -> tuple[str, int]:
    op = body.get("op")
    if op == "lanes" or op == "reviews":
        if set(body) != {"op"}:
            raise ValueError
        return op, 200
    if op == "decide":
        if set(body) - {"workflow"} != {"op", "repository", "number", "head", "action"}:
            raise ValueError
        if (
            not isinstance(body["repository"], str)
            or not _REPOSITORY.fullmatch(body["repository"])
            or isinstance(body["number"], bool)
            or not isinstance(body["number"], int)
            or body["number"] < 1
            or not isinstance(body["head"], str)
            or not _SHA.fullmatch(body["head"])
            or body["action"] not in ("approve", "request changes")
        ):
            raise ValueError
        return op, 200
    lane = body.get("lane", "instinct")
    if not isinstance(lane, str) or not _LANE.fullmatch(lane):
        raise ValueError
    if op == "ping":
        if set(body) - {"op", "lane"}:
            raise ValueError
    elif op in ("send", "status", "media"):
        allowed = {"op", "id", "lane"}
        if op == "send":
            allowed.update(("text", "attachment", "revision"))
        elif op == "media":
            allowed.add("attachment")
        if op == "status":
            allowed.add("wait_ms")
        if set(body) - allowed or not {"op", "id"}.issubset(body):
            raise ValueError
        if not isinstance(body["id"], str) or str(uuid.UUID(body["id"])) != body["id"]:
            raise ValueError
        if op == "send":
            text = body.get("text", "")
            if not isinstance(text, str) or len(text) > 12_000:
                raise ValueError
            attachment = body.get("attachment")
            if attachment is None:
                if not text.strip():
                    raise ValueError
            else:
                if (
                    not isinstance(attachment, dict)
                    or set(attachment) != {"name", "kind", "data"}
                    or not isinstance(attachment.get("name"), str)
                    or not _FILENAME.fullmatch(attachment["name"])
                    or attachment["name"] in (".", "..")
                    or attachment["name"].endswith((" ", "."))
                    or attachment.get("kind") not in ("image", "video", "file")
                    or not isinstance(attachment.get("data"), str)
                    or len(attachment["data"]) > 4 * ((MAX_MEDIA_UPLOAD + 2) // 3)
                ):
                    raise ValueError
                try:
                    decoded = base64.b64decode(attachment["data"], validate=True)
                except (ValueError, binascii.Error) as exc:
                    raise ValueError from exc
                if not decoded or len(decoded) > MAX_MEDIA_UPLOAD:
                    raise ValueError
                mime = (
                    mimetypes.guess_type(attachment["name"])[0]
                    or "application/octet-stream"
                )
                if attachment["kind"] == "image" and not mime.startswith("image/"):
                    raise ValueError
                if attachment["kind"] == "video" and not mime.startswith("video/"):
                    raise ValueError
        if op == "status" and "wait_ms" in body:
            wait_ms = body["wait_ms"]
            if (
                isinstance(wait_ms, bool)
                or not isinstance(wait_ms, int)
                or not 0 <= wait_ms <= 10_000
            ):
                raise ValueError
        if op == "media":
            attachment = body.get("attachment")
            if (
                not isinstance(attachment, str)
                or not attachment
                or len(attachment) > 256
            ):
                raise ValueError
    else:
        raise ValueError
    return op, 200


def _validate_work(body: dict) -> tuple[str, int]:
    op = body.get("op")
    if op == "list":
        if set(body) != {"op"}:
            raise ValueError
    elif op == "submit":
        if set(body) != {"op", "id", "kind", "host", "payload"}:
            raise ValueError
        if (
            not isinstance(body["id"], str)
            or str(uuid.UUID(body["id"])) != body["id"]
            or body["kind"] not in ("check", "recovery", "agent")
            or body["host"] not in ("mac", "linux")
            or not isinstance(body["payload"], str)
            or not body["payload"].strip()
            or len(body["payload"]) > 48_000
        ):
            raise ValueError
    elif op == "stop":
        if set(body) != {"op", "id"}:
            raise ValueError
        identifier = body["id"]
        if (
            not isinstance(identifier, str)
            or not identifier
            or len(identifier) > 128
            or any(ord(char) < 33 or ord(char) > 126 for char in identifier)
        ):
            raise ValueError
    else:
        raise ValueError
    return op, 200


def create_handler(
    dist: Path,
    chat_bearer: str,
    work_origin: str,
    work_bearer: str,
    *,
    chat_port: int = CHAT_PORT,
    cmux_config_path: Path = CMUX_WORKSPACES_PATH,
    cmux_executable: Optional[str] = None,
    cmux_popen=subprocess.Popen,
    cmux_now=time.time,
    cmux_monotonic=time.monotonic,
):
    dist = dist.resolve(strict=True)
    if not dist.is_dir():
        raise ServerConfigurationError("web distribution directory is unavailable")
    parsed_work_origin = urlsplit(work_origin)
    work_port = parsed_work_origin.port or 443
    work_host = parsed_work_origin.hostname
    if not work_host or parsed_work_origin.scheme != "https":
        raise ServerConfigurationError("private work origin is invalid")
    cmux_store = CmuxWorkspaceStore(
        cmux_config_path,
        executable=cmux_executable,
        popen=cmux_popen,
        now=cmux_now,
        monotonic=cmux_monotonic,
    )

    class Handler(BaseHTTPRequestHandler):
        server_version = "MaironLocal/1"
        sys_version = ""

        def setup(self):
            super().setup()
            self.connection.settimeout(60)

        def log_message(self, _format, *_args):
            pass

        def respond_json(self, status: int, value):
            payload = json.dumps(
                value, ensure_ascii=False, separators=(",", ":")
            ).encode()
            self.send_response(status)
            _response_headers(self, "application/json; charset=utf-8", len(payload))
            self.end_headers()
            self.wfile.write(payload)

        def respond_bytes(
            self, status: int, payload: bytes, content_type: str, *, head=False
        ):
            self.send_response(status)
            _response_headers(self, content_type, len(payload))
            self.end_headers()
            if not head:
                self.wfile.write(payload)

        def local_host(self) -> Optional[str]:  # noqa: UP045 -- Python 3.9 support
            hosts = self.headers.get_all("Host", [])
            if len(hosts) != 1:
                return None
            allowed = {
                f"localhost:{self.server.server_port}": "localhost",
                f"127.0.0.1:{self.server.server_port}": "127.0.0.1",
            }
            return allowed.get(hosts[0])

        def validate_local_request(self, *, post=False) -> bool:
            try:
                peer = ipaddress.ip_address(self.client_address[0])
            except ValueError:
                return False
            if not peer.is_loopback:
                return False
            host_name = self.local_host()
            if not host_name:
                return False
            origins = self.headers.get_all("Origin", [])
            if post:
                if (
                    len(origins) != 1
                    or origins[0] != f"http://{host_name}:{self.server.server_port}"
                ):
                    return False
                if self.headers.get("Cookie") is not None:
                    return False
                if self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
                    return False
            elif origins and (
                len(origins) != 1
                or origins[0] != f"http://{host_name}:{self.server.server_port}"
            ):
                return False
            return True

        def do_GET(self):
            if not self.validate_local_request():
                return self.respond_json(403, {"error": "forbidden"})
            parsed = urlsplit(self.path)
            if parsed.path == "/v1/cmux":
                query = parse_qs(parsed.query, keep_blank_values=True)
                if set(query) - {"refresh"} or query.get("refresh", ["0"])[0] not in ("0", "1"):
                    return self.respond_json(400, {"error": "invalid request"})
                try:
                    return self.respond_json(
                        200,
                        cmux_store.snapshot(force=query.get("refresh", ["0"])[0] == "1"),
                    )
                except CmuxConfigError:
                    config = cmux_store.configuration()
                    return self.respond_json(
                        200,
                        {
                            "config_state": "error",
                            "state": "config_error",
                            "config_revision": config["revision"],
                            "observed_at": int(cmux_store.now()),
                            "workspaces": [],
                        },
                    )
                except CmuxAuthorizationChanged:
                    config = cmux_store.configuration()
                    return self.respond_json(
                        409,
                        {
                            "config_state": config["config_state"],
                            "state": "authorization_changed",
                            "config_revision": config["revision"],
                            "observed_at": int(cmux_store.now()),
                            "workspaces": [],
                        },
                    )
            if self.path == "/health":
                payload = {"service": "mairon-web", "port": self.server.server_port}
                challenge = self.headers.get("X-Mairon-Challenge")
                if challenge is not None:
                    try:
                        nonce = uuid.UUID(challenge)
                    except ValueError:
                        return self.respond_json(400, {"error": "invalid challenge"})
                    if str(nonce) != challenge.lower():
                        return self.respond_json(400, {"error": "invalid challenge"})
                    message = (
                        f"mairon-web:{self.server.server_port}:{challenge}".encode()
                    )
                    payload["proof"] = hmac.digest(
                        chat_bearer.encode(), message, "sha256"
                    ).hex()
                return self.respond_json(200, payload)
            return self.serve_static(head=False)

        def do_HEAD(self):
            if not self.validate_local_request():
                return self.respond_json(403, {"error": "forbidden"})
            self.serve_static(head=True)

        def serve_static(self, *, head: bool):
            try:
                parsed = urlsplit(self.path)
                if (
                    parsed.scheme
                    or parsed.netloc
                    or parsed.query
                    and self.path.startswith("http")
                ):
                    return self.respond_json(400, {"error": "invalid path"})
                decoded = unquote(parsed.path, errors="strict")
                if not decoded.startswith("/") or "\\" in decoded or "\x00" in decoded:
                    return self.respond_json(400, {"error": "invalid path"})
                if decoded == "/":
                    relative = Path("index.html")
                else:
                    relative = Path(decoded.lstrip("/"))
                if any(part in (".", "..") for part in relative.parts):
                    return self.respond_json(404, {"error": "not found"})
                target = (dist / relative).resolve(strict=True)
                if not target.is_relative_to(dist) or not target.is_file():
                    return self.respond_json(404, {"error": "not found"})
                if target.stat().st_size > MAX_STATIC_ASSET:
                    return self.respond_json(413, {"error": "asset too large"})
                payload = target.read_bytes()
                content_type = (
                    mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                )
                return self.respond_bytes(200, payload, content_type, head=head)
            except FileNotFoundError:
                return self.respond_json(404, {"error": "not found"})
            except (OSError, UnicodeError, ValueError):
                return self.respond_json(400, {"error": "invalid path"})

        def read_json_body(self, limit: int):
            if self.headers.get("Transfer-Encoding") is not None:
                raise OverflowError("transfer encoding is unsupported")
            if self.headers.get("Content-Encoding") is not None:
                raise ValueError
            content_types = self.headers.get_all("Content-Type", [])
            if (
                len(content_types) != 1
                or self.headers.get_content_type() != "application/json"
            ):
                raise ValueError
            lengths = self.headers.get_all("Content-Length", [])
            if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,8}", lengths[0]):
                raise ValueError
            length = int(lengths[0])
            if length < 2:
                raise ValueError
            if length > limit:
                raise OverflowError("request body too large")
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise TypeError
            return value

        def do_POST(self):
            if not self.validate_local_request(post=True):
                return self.respond_json(403, {"error": "forbidden"})
            if self.path == "/v1/cmux":
                if self.headers.get("X-Mairon-Client") != "desktop":
                    return self.respond_json(403, {"error": "forbidden"})
                try:
                    body = self.read_json_body(MAX_CMUX_CONFIG_BYTES)
                    if (
                        set(body) != {"op", "expected_revision", "workspaces"}
                        or body["op"] != "authorize"
                        or isinstance(body["expected_revision"], bool)
                        or not isinstance(body["expected_revision"], int)
                        or body["expected_revision"] < 0
                    ):
                        raise ValueError
                    rows = CmuxWorkspaceStore.validate_workspaces(body["workspaces"])
                    result = cmux_store.replace(body["expected_revision"], rows)
                    return self.respond_json(200, result)
                except CmuxRevisionConflict:
                    config = cmux_store.configuration()
                    return self.respond_json(
                        409,
                        {
                            "error": "configuration_changed",
                            "config_state": config["config_state"],
                            "config_revision": config["revision"],
                        },
                    )
                except CmuxConfigError:
                    return self.respond_json(409, {"error": "configuration_unavailable"})
                except (ValueError, TypeError, KeyError):
                    return self.respond_json(400, {"error": "invalid request"})
            if self.path not in ("/v1/chat", "/v1/work"):
                return self.respond_json(404, {"error": "not found"})
            is_chat = self.path == "/v1/chat"
            limit = MAX_CHAT_REQUEST if is_chat else MAX_WORK_REQUEST
            try:
                body = self.read_json_body(limit)
                if is_chat:
                    op, _ = _validate_chat(body)
                    if op == "send":
                        body.setdefault("text", "")
                    upstream_host = CHAT_HOST
                    upstream_port = chat_port
                    token = chat_bearer
                    endpoint_path = "/v1/chat"
                    is_https = False
                else:
                    op, _ = _validate_work(body)
                    upstream_host = work_host
                    upstream_port = work_port
                    token = work_bearer
                    endpoint_path = "/v1/work"
                    is_https = True
                request_bytes = json.dumps(
                    body, ensure_ascii=False, separators=(",", ":")
                ).encode()
                connection = (
                    http.client.HTTPSConnection(
                        upstream_host,
                        upstream_port,
                        timeout=12,
                        context=ssl.create_default_context(),
                    )
                    if is_https
                    else http.client.HTTPConnection(
                        upstream_host, upstream_port, timeout=12
                    )
                )
                try:
                    connection.request(
                        "POST",
                        endpoint_path,
                        body=request_bytes,
                        headers={
                            "Authorization": "Bearer " + token,
                            "Content-Type": "application/json",
                            "Accept": "application/json, image/*, video/*, application/octet-stream",
                        },
                    )
                    response = connection.getresponse()
                    if 300 <= response.status < 400:
                        return self.respond_json(
                            502, {"error": "upstream redirect refused"}
                        )
                    content_type = (
                        response.getheader("Content-Type", "").split(";", 1)[0].lower()
                    )
                    if is_chat and op == "media" and response.status == 200:
                        if not (
                            content_type.startswith(("image/", "video/"))
                            or content_type == "application/octet-stream"
                        ):
                            return self.respond_json(
                                502, {"error": "upstream media type refused"}
                            )
                        max_bytes = MAX_MEDIA_RESPONSE
                        payload = response.read(max_bytes + 1)
                        if len(payload) > max_bytes:
                            return self.respond_json(
                                413, {"error": "media response too large"}
                            )
                        return self.respond_bytes(200, payload, content_type)
                    if content_type != "application/json":
                        return self.respond_json(
                            502, {"error": "upstream response refused"}
                        )
                    payload = response.read(MAX_JSON_RESPONSE + 1)
                    if len(payload) > MAX_JSON_RESPONSE:
                        return self.respond_json(
                            502, {"error": "upstream response too large"}
                        )
                    result = json.loads(payload)
                    if not isinstance(result, dict):
                        return self.respond_json(
                            502, {"error": "upstream response refused"}
                        )
                    result = _safe_json(result, (chat_bearer, work_bearer, work_origin))
                    return self.respond_json(response.status, result)
                finally:
                    connection.close()
            except OverflowError as exc:
                return self.respond_json(413, {"error": str(exc)})
            except (
                ValueError,
                TypeError,
                KeyError,
                json.JSONDecodeError,
                UnicodeError,
            ):
                return self.respond_json(400, {"error": "invalid request"})
            except (OSError, http.client.HTTPException, ssl.SSLError):
                return self.respond_json(502, {"error": "upstream unavailable"})

        def do_OPTIONS(self):
            return self.respond_json(405, {"error": "method not allowed"})

    return Handler


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18799)
    parser.add_argument("--dist", type=Path, default=Path(__file__).with_name("dist"))
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    try:
        chat_bearer = read_private_value(CHAT_BEARER_PATH, kind="token")
        work_bearer = read_private_value(WORK_BEARER_PATH, kind="token")
        work_origin = read_private_value(WORK_ORIGIN_PATH, kind="origin")
        server = ThreadingHTTPServer(
            ("127.0.0.1", args.port),
            create_handler(args.dist, chat_bearer, work_origin, work_bearer),
        )
        server.daemon_threads = True
        server.serve_forever()
    except (OSError, ServerConfigurationError, ValueError) as exc:
        parser.exit(1, f"mairon-web: {exc}\n")


if __name__ == "__main__":
    main()
