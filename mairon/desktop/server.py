"""Serve the Mairon web client on loopback and proxy its fixed local APIs."""

from __future__ import annotations

import argparse
import base64
import binascii
from contextlib import contextmanager
from datetime import datetime
import fcntl
import hmac
import http.client
import ipaddress
import json
import mimetypes
import os
import re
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

try:
    from scripts.mairon_send_trace import record as record_send_trace
except ModuleNotFoundError:
    from mairon_send_trace import record as record_send_trace

CHAT_HOST = "127.0.0.1"
CHAT_PORT = 18796
CHAT_BEARER_PATH = Path.home() / ".local/share/mairon/chat/bearer"
WORK_ORIGIN_PATH = Path.home() / ".local/share/mairon/desktop/work-origin"
WORK_BEARER_PATH = Path.home() / ".local/share/mairon/desktop/work-bearer"
CMUX_WORKSPACES_PATH = Path.home() / ".local/share/mairon/cmux/workspaces.json"
MAX_CHAT_REQUEST = 46 * 1024 * 1024
MAX_WORK_REQUEST = 64 * 1024
MAX_MEDIA_UPLOAD = 32 * 1024 * 1024
MAX_ATTACHMENTS = 20
MAX_JSON_RESPONSE = 4 * 1024 * 1024
MAX_MEDIA_RESPONSE = MAX_MEDIA_UPLOAD
MAX_STATIC_ASSET = 32 * 1024 * 1024
# A Dot send is a 45 s ping then a 120 s send in one bridge request
# (scripts/mairon_chat.py DOT_*_TIMEOUT); the proxy must not be the shortest link.
CHAT_UPSTREAM_TIMEOUT = 175
WORK_UPSTREAM_TIMEOUT = 12
_LANE = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
_SHA = re.compile(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})\Z")
_FILENAME = re.compile(r"[^/\\\x00-\x1f\x7f]{1,255}\Z")
_TOKEN = re.compile(r"[A-Za-z0-9._~+/=-]{32,512}\Z")
_CMUX_LABEL = re.compile(r"[^\x00-\x1f\x7f]{1,80}\Z")
MAX_CMUX_CONFIG_BYTES = 8192
MAX_CMUX_WORKSPACES = 16
CMUX_READ_TIMEOUT = 5
MAX_CMUX_OUTPUT = 4 * 1024 * 1024
# cmux 0.65.2's workspace.status.get can clear and persist expired overrides, so
# it is never called. The feed uses only these list and dump commands; any other
# argument vector is refused before a process starts.
_UUID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\Z"
)
_GIT_BRANCH = re.compile(r"[A-Za-z0-9._/@+-]{1,200}\Z")


class CmuxReadError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def cmux_read_argv(command: str, workspace_id: str = "") -> list[str]:
    if command == "workspace-list":
        return ["--json", "workspace", "list"]
    if command == "list-notifications":
        return ["--json", "list-notifications"]
    if command == "sidebar-state" and _UUID.fullmatch(workspace_id):
        return ["sidebar-state", "--workspace", workspace_id]
    raise CmuxReadError("unsupported_response")


def run_cmux_read(argv: list[str]) -> str:
    """Run one allowlisted read-only cmux command and return its stdout."""
    binary = shutil.which("cmux")
    if binary is None:
        raise CmuxReadError("cmux_unavailable")
    try:
        done = subprocess.run(
            [binary, *argv],
            capture_output=True,
            timeout=CMUX_READ_TIMEOUT,
            env={**os.environ, "CMUX_QUIET": "1"},
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise CmuxReadError("timeout") from exc
    except OSError as exc:
        raise CmuxReadError("cmux_unavailable") from exc
    if done.returncode != 0:
        raise CmuxReadError("cmux_unavailable")
    if len(done.stdout) > MAX_CMUX_OUTPUT:
        raise CmuxReadError("unsupported_response")
    return done.stdout.decode("utf-8", "replace")


def _epoch(value) -> Optional[int]:  # noqa: UP045 -- Python 3.9 support
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        return None
    return int(stamp.timestamp())


def read_cmux_activity(ids, runner=run_cmux_read) -> dict:
    """Return branch, latest activity and attention for the given UUIDs only.

    Titles, messages, notification bodies and terminal text are never copied.
    """
    wanted = {item.lower() for item in ids}
    try:
        listing = json.loads(runner(cmux_read_argv("workspace-list")))
        notifications = json.loads(runner(cmux_read_argv("list-notifications")))
    except json.JSONDecodeError as exc:
        raise CmuxReadError("unsupported_response") from exc
    if not isinstance(listing, dict) or not isinstance(listing.get("workspaces"), list):
        raise CmuxReadError("unsupported_response")
    if not isinstance(notifications, list):
        raise CmuxReadError("unsupported_response")
    unread = {
        str(item.get("workspace_id", "")).lower()
        for item in notifications
        if isinstance(item, dict) and item.get("is_read") is False
    }
    rows = {}
    for item in listing["workspaces"]:
        identifier = str(item.get("id", "")).lower() if isinstance(item, dict) else ""
        if identifier not in wanted:
            continue
        branch = None
        for line in runner(cmux_read_argv("sidebar-state", identifier)).splitlines():
            key, _, value = line.partition("=")
            if key == "git_branch" and value != "none" and _GIT_BRANCH.fullmatch(value):
                branch = value
        rows[identifier] = {
            "branch": branch,
            "latest_activity_at": _epoch(item.get("latest_submitted_at")),
            "attention": "needs_attention" if identifier in unread else "clear",
        }
    return rows


class CmuxConfigError(ValueError):
    pass


class CmuxRevisionConflict(ValueError):
    pass


class CmuxWorkspaceStore:
    """Show explicitly authorized cmux workspaces without mutating them."""

    def __init__(self, path: Path, now=time.time, reader=read_cmux_activity):
        self.path = path
        self.now = now
        self.reader = reader
        self.lock = threading.RLock()
        self.revision = 0
        self.authorized: dict[str, str] = {}
        self.config_state = "unconfigured"

    def _clear_authorization_locked(self, state: str):
        self.authorized = {}
        self.config_state = state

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

    @contextmanager
    def _configuration_file_lock(self, *, exclusive: bool):
        parent = self.path.parent
        if exclusive:
            try:
                parent.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                parent.mkdir(mode=0o700, exist_ok=True)
            except OSError as exc:
                raise CmuxConfigError("configuration directory is unavailable") from exc
        elif not parent.exists():
            yield
            return
        if not self._directory_is_private(parent) or not self._directory_is_private(parent.parent):
            raise CmuxConfigError("configuration directory is invalid")
        lock_path = parent / ".workspaces.lock"
        try:
            descriptor = os.open(
                lock_path,
                os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
        except OSError as exc:
            raise CmuxConfigError("configuration lock is unavailable") from exc
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise CmuxConfigError("configuration lock is invalid")
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
            except OSError as exc:
                raise CmuxConfigError("configuration lock is unavailable") from exc
            yield
        finally:
            os.close(descriptor)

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
        self.revision = revision
        self.authorized = authorized
        self.config_state = "ready"
        return {"config_state": "ready", "revision": revision, "workspaces": rows}

    def configuration(self):
        with self.lock:
            try:
                with self._configuration_file_lock(exclusive=False):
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
            with self._configuration_file_lock(exclusive=True):
                config = self._read_config_locked()
                if config["revision"] != expected_revision:
                    raise CmuxRevisionConflict
                new_revision = expected_revision + 1
                self._write_config_locked(new_revision, normalized)
            self.revision = new_revision
            self.authorized = {item["id"]: item["label"] for item in normalized}
            self.config_state = "ready"
            return {"config_state": "ready", "config_revision": new_revision, "workspaces": normalized}

    def snapshot(self, *, force: bool = False):
        now = int(self.now())
        with self.lock:
            with self._configuration_file_lock(exclusive=False):
                config = self._read_config_locked()
                revision = config["revision"]
                rows = config["workspaces"]
                if config["config_state"] == "unconfigured":
                    return {"config_state": "unconfigured", "state": "unconfigured", "config_revision": 0, "observed_at": now, "workspaces": []}
                if not rows:
                    return {"config_state": "ready", "state": "empty", "config_revision": revision, "observed_at": now, "workspaces": []}
                try:
                    activity = self.reader([item["id"] for item in rows])
                    failure = None
                except CmuxReadError as exc:
                    activity, failure = {}, exc.reason
                result_rows = []
                for item in rows:
                    seen = activity.get(item["id"])
                    if seen is None:
                        result_rows.append({
                            **item,
                            "status": None,
                            "branch": None,
                            "latest_activity_at": None,
                            "status_state": "unavailable",
                            "status_observed_at": None,
                            "reason": failure or "unsupported_response",
                        })
                        continue
                    result_rows.append({
                        **item,
                        "status": "Needs attention" if seen["attention"] == "needs_attention" else "No unread alerts",
                        "attention": seen["attention"],
                        "branch": seen["branch"],
                        "latest_activity_at": seen["latest_activity_at"],
                        "status_state": "fresh",
                        "status_observed_at": now,
                        "reason": None,
                    })
                return {
                    "config_state": "ready",
                    "state": "ready" if all(r["status_state"] == "fresh" for r in result_rows) else "partial",
                    "config_revision": revision,
                    "observed_at": now,
                    "workspaces": result_rows,
                }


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


def _token(value, limit: int) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= limit
        and all(32 < ord(char) < 127 for char in value)
    )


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
    elif op in ("app_send", "app_history", "app_remove"):
        base = {"op", "lane", "revision"}
        required = {"app_send": {"id", "text"}, "app_history": set(), "app_remove": {"id"}}[op]
        optional = {"app_send": {"reply_to"}, "app_history": {"cursor"}, "app_remove": set()}[op]
        if (not (base | required) <= set(body) or set(body) - base - required - optional
                or body["lane"] != "instinct" or not _token(body["revision"], 256)):
            raise ValueError
        if "id" in required and (not isinstance(body["id"], str)
                                 or str(uuid.UUID(body["id"])) != body["id"]):
            raise ValueError
        if "cursor" in body and not _token(body["cursor"], 256):
            raise ValueError
        if op == "app_send":
            text = body["text"]
            if not isinstance(text, str) or not text.strip() or len(text) > 12000:
                raise ValueError
            text.encode("utf-8")
            if "reply_to" in body:
                target = body["reply_to"]
                if (not isinstance(target, dict) or set(target) != {"lane", "kind", "id"}
                        or target["lane"] != "instinct" or target["kind"] not in ("message_id", "reply_id")
                        or not _token(target["id"], 512)):
                    raise ValueError
    elif op == "thread":
        if set(body) - {"op", "lane", "after", "before", "limit", "wait_ms"}:
            raise ValueError
        if lane != "instinct" or ("after" in body and "before" in body):
            raise ValueError
        for key in ("after", "before"):
            if key in body and not _token(body[key], 256):
                raise ValueError
        limit = body.get("limit", 1)
        wait_ms = body.get("wait_ms", 0)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 200
            or isinstance(wait_ms, bool)
            or not isinstance(wait_ms, int)
            or not 0 <= wait_ms <= 10_000
        ):
            raise ValueError
    elif op == "media" and "guid" in body:
        if set(body) != {"op", "lane", "guid", "attachment"} or not (
            _token(body["guid"], 200) and _token(body["attachment"], 256)
        ):
            raise ValueError
    elif op in ("send", "status", "media"):
        allowed = {"op", "id", "lane"}
        if op == "send":
            allowed.update(("text", "attachment", "attachments", "revision", "reply_to"))
        elif op == "media":
            allowed.add("attachment")
        if op == "status":
            allowed.update(("wait_ms", "revision"))
        if set(body) - allowed or not {"op", "id"}.issubset(body):
            raise ValueError
        if not isinstance(body["id"], str) or str(uuid.UUID(body["id"])) != body["id"]:
            raise ValueError
        if op == "send":
            text = body.get("text", "")
            if not isinstance(text, str) or len(text) > 12_000:
                raise ValueError
            if "reply_to" in body:
                target = body["reply_to"]
                if (
                    not isinstance(target, dict)
                    or set(target) != {"lane", "kind", "id"}
                    or target["lane"] != lane
                    or target["kind"] not in ("message_id", "reply_id")
                    or not isinstance(target["id"], str)
                    or not target["id"].strip()
                    or len(target["id"]) > 512
                ):
                    raise ValueError
            if "attachments" in body:
                uploads = body["attachments"]
                if "attachment" in body or not isinstance(uploads, list) or not 1 <= len(uploads) <= MAX_ATTACHMENTS:
                    raise ValueError
            else:
                uploads = [body["attachment"]] if "attachment" in body else []
            if not uploads and not text.strip():
                raise ValueError
            remaining = MAX_MEDIA_UPLOAD
            for attachment in uploads:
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
                if not decoded or len(decoded) > remaining:
                    raise ValueError
                remaining -= len(decoded)
                mime = (
                    mimetypes.guess_type(attachment["name"])[0]
                    or "application/octet-stream"
                )
                if attachment["kind"] == "image" and not mime.startswith("image/"):
                    raise ValueError
                if attachment["kind"] == "video" and not mime.startswith("video/"):
                    raise ValueError
        if op == "status" and "revision" in body and (lane != "instinct" or not _token(body["revision"], 256)):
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
    cmux_now=time.time,
    cmux_reader=read_cmux_activity,
    send_trace=None,
):
    dist = dist.resolve(strict=True)
    if not dist.is_dir():
        raise ServerConfigurationError("web distribution directory is unavailable")
    parsed_work_origin = urlsplit(work_origin)
    work_port = parsed_work_origin.port or 443
    work_host = parsed_work_origin.hostname
    if not work_host or parsed_work_origin.scheme != "https":
        raise ServerConfigurationError("private work origin is invalid")
    cmux_store = CmuxWorkspaceStore(cmux_config_path, now=cmux_now, reader=cmux_reader)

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
                if (
                    self.headers.get("X-Mairon-Client") != "desktop"
                    or self.headers.get("Sec-Fetch-Site") not in (None, "same-origin")
                    or self.headers.get("Cookie") is not None
                ):
                    return self.respond_json(403, {"error": "forbidden"})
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
                        timeout=WORK_UPSTREAM_TIMEOUT,
                        context=ssl.create_default_context(),
                    )
                    if is_https
                    else http.client.HTTPConnection(
                        upstream_host, upstream_port, timeout=CHAT_UPSTREAM_TIMEOUT
                    )
                )
                try:
                    if (send_trace is not None and is_chat and op in ("send", "app_send")
                            and body.get("lane", "instinct") == "instinct"
                            and not any(k in body for k in ("attachment", "attachments", "reply_to"))):
                        send_trace("proxy_forward", body.get("id"))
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

    Handler.cmux_store = cmux_store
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
            create_handler(args.dist, chat_bearer, work_origin, work_bearer,
                           send_trace=lambda phase, turn_id: record_send_trace(
                               Path.home() / '.local/state/mairon/send-trace', phase, turn_id)),
        )
        server.daemon_threads = True
        server.serve_forever()
    except (OSError, ServerConfigurationError, ValueError) as exc:
        parser.exit(1, f"mairon-web: {exc}\n")


if __name__ == "__main__":
    main()
