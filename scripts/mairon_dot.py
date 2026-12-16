#!/usr/bin/env python3
"""Idempotent, account-bound Mairon transport through the installed Dot CLI.

The adapter never calls a provider API or another model. Dot credentials remain
in its configured browser profile. Reply acceptance requires structured message
records from Dot with sender, message ID, timestamp and text fields.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
READ_MARKER = "DOT_READ_MESSAGES "


class AdapterError(Exception):
    """Expected fail-closed adapter error."""


def _load_dot_identity(alias: str) -> tuple[str, str]:
    config_path = Path(
        os.environ.get("DOT_CONFIG_FILE", "~/.config/dot/config.json")
    ).expanduser()
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AdapterError("Dot configuration is unavailable or invalid") from exc

    accounts = config.get("accounts")
    aliases = config.get("aliases", {})
    if not isinstance(accounts, dict) or not isinstance(aliases, dict):
        raise AdapterError("Dot account map is unavailable")
    account = aliases.get(alias, alias)
    if not isinstance(account, str) or account not in accounts:
        raise AdapterError("Dot account alias is not configured")
    email_aliases = [
        key
        for key, target in aliases.items()
        if target == account and isinstance(key, str) and "@" in key
    ]
    if len(email_aliases) != 1:
        raise AdapterError("Dot identity alias is ambiguous or missing")
    expected_digest = hashlib.sha256(email_aliases[0].encode("utf-8")).hexdigest()
    return account, expected_digest


def _run_dot(
    dot: Path, account: str, operation: str, *args: str, timeout: int = 90
) -> subprocess.CompletedProcess[str]:
    if not dot.is_file() or not os.access(dot, os.X_OK):
        raise AdapterError("Dot CLI path is unavailable or not executable")
    try:
        env = os.environ.copy()
        env["DOT_ROTATE_ON_LIMIT"] = "0"
        return subprocess.run(
            [str(dot), "--account", account, operation, *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AdapterError("Dot CLI did not return a verifiable result") from exc


def _structured_reader_available(dot: Path, account: str) -> bool:
    """Require an advertised nonce-bound typed reader before any send."""
    if not dot.is_file() or not os.access(dot, os.X_OK):
        return False
    env = os.environ.copy()
    env["DOT_ROTATE_ON_LIMIT"] = "0"
    try:
        result = subprocess.run(
            [str(dot), "--account", account],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    output = result.stdout + "\n" + result.stderr
    return (
        "read-structured <nonce>" in output and "DOT_READ_MESSAGES <nonce> " in output
    )


def _probe(dot: Path, account: str, expected_digest: str) -> str:
    """Return healthy, busy (another session holds the profile) or down."""
    if not _structured_reader_available(dot, account):
        return "down"
    try:
        result = _run_dot(dot, account, "probe", expected_digest, timeout=90)
    except AdapterError:
        return "down"
    for line in result.stdout.splitlines():
        if not line.startswith("DOT_SESSION_PROBE "):
            continue
        try:
            probe = json.loads(line[len("DOT_SESSION_PROBE ") :])
        except json.JSONDecodeError:
            return "down"
        if result.returncode != 0:
            return "down"
        if probe.get("status") == "busy":
            return "busy"
        healthy = (
            probe.get("status") == "authenticated"
            and probe.get("identity_match") is True
            and probe.get("composer_available") is True
        )
        return "healthy" if healthy else "down"
    return "down"


def _health(dot: Path, account: str, expected_digest: str) -> bool:
    """Sends stay gated on a real authenticated probe; busy is not healthy."""
    return _probe(dot, account, expected_digest) == "healthy"


def _ensure_state_dir(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise AdapterError("State path must be an owned directory")
    if info.st_mode & 0o077:
        raise AdapterError("State directory permissions must be 0700")


def _state_path(root: Path, work_id: str) -> Path:
    return root / (hashlib.sha256(work_id.encode("utf-8")).hexdigest() + ".json")


def _read_record(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise AdapterError("State record must be a private, owned regular file")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AdapterError("State record is unreadable or invalid") from exc
    if not isinstance(value, dict):
        raise AdapterError("State record is invalid")
    return value


def _write_record(path: Path, record: dict[str, Any]) -> None:
    fd, name = tempfile.mkstemp(prefix=".mairon-dot-", dir=path.parent)
    temp_path = Path(name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(record, stream, ensure_ascii=False, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass


def _lock(root: Path, work_id: str):
    lock_path = root / (hashlib.sha256(work_id.encode("utf-8")).hexdigest() + ".lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    os.fchmod(fd, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


def _message(lane: str, work_id: str, text: str) -> str:
    return (
        f"MAIRON-DIRECT lane={lane} id={work_id}\n"
        f"{text}\n\n"
        "Mairon SOUL: "
        "https://github.com/jleechanorg/jleechan-skills/blob/main/mairon/SOUL.md\n\n"
        f"If you reply, begin with the exact line MAIRON-REPLY {work_id}. "
        "Keep the reply scoped to this work item."
    )


def _parse_messages(stdout: str, nonce: str) -> list[dict[str, Any]]:
    prefix = f"{READ_MARKER}{nonce} "
    records = [
        line[len(prefix) :] for line in stdout.splitlines() if line.startswith(prefix)
    ]
    if len(records) != 1:
        raise AdapterError("Dot read lacks one nonce-bound structured sender record")
    try:
        payload = json.loads(records[0])
    except json.JSONDecodeError as exc:
        raise AdapterError("Dot returned malformed structured messages") from exc
    messages = payload.get("messages") if isinstance(payload, dict) else None
    if not isinstance(messages, list) or any(
        not isinstance(item, dict) for item in messages
    ):
        raise AdapterError("Dot structured read has no message list")
    return messages


def _matching_reply(
    messages: list[dict[str, Any]], record: dict[str, Any]
) -> str | None:
    marker = f"MAIRON-REPLY {re.escape(record['id'])}"
    header = re.compile(rf"(?m)^{marker}(?:\s|$)")
    # Page timestamps are often absent, so bind to conversation order: only
    # assistant messages after our own sent MAIRON-DIRECT message qualify.
    sent = re.compile(rf"(?m)^MAIRON-DIRECT lane=\S+ id={re.escape(record['id'])}$")
    anchor = None
    for index, message in enumerate(messages):
        text = message.get("text")
        if message.get("role") == "user" and isinstance(text, str) and sent.search(text):
            anchor = index
    if anchor is None:
        return None
    matches: list[str] = []
    for message in messages[anchor + 1 :]:
        if message.get("sender") != "assistant" or message.get("role") != "assistant":
            continue
        message_id = message.get("message_id")
        text = message.get("text")
        if (
            not isinstance(message_id, str)
            or not message_id
            or message_id == record.get("message_id")
        ):
            continue
        if not isinstance(text, str):
            continue
        found = header.search(text)
        if found:
            reply = text[found.end() :].strip()
            if reply:
                matches.append(reply)
    return matches[0] if len(matches) == 1 else None


def _output(
    record: dict[str, Any], state: str | None = None, reply: str | None = None
) -> dict[str, Any]:
    return {
        "id": record["id"],
        "lane": record["lane"],
        "text": record["text"],
        "state": state or record["state"],
        "reply": reply if state == "replied" else record.get("reply"),
    }


def _status(
    dot: Path, account: str, expected_digest: str, record: dict[str, Any]
) -> tuple[dict[str, Any], bool]:
    if not _health(dot, account, expected_digest):
        print(
            "Dot identity and composer probe failed; status is uncertain",
            file=sys.stderr,
        )
        record["state"] = "uncertain"
        return _output(record), False
    try:
        nonce = os.urandom(16).hex()
        result = _run_dot(dot, account, "read-structured", nonce)
        if result.returncode != 0:
            raise AdapterError("Dot structured read failed")
        messages = _parse_messages(result.stdout, nonce)
    except AdapterError as exc:
        print(str(exc), file=sys.stderr)
        record["state"] = "uncertain"
        return _output(record), False

    reply = _matching_reply(messages, record)
    if reply is None:
        record["state"] = "pending" if record.get("phase") == "sent" else "uncertain"
        return _output(record), True
    record["state"] = "replied"
    record["reply"] = reply
    return _output(record), True


def _dispatch(dot: Path, account: str, state_dir: Path, record: dict[str, Any]) -> None:
    temp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=state_dir, prefix=".message-", delete=False
        ) as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(_message(record["lane"], record["id"], record["text"]))
            temp_name = stream.name
        result = _run_dot(dot, account, "send-once", temp_name)
        if result.returncode == 0 and "DOT_SENT_VERIFIED" in result.stdout:
            record["state"] = "pending"
            record["phase"] = "sent"
            record["sent_at"] = time.time()
        else:
            record["state"] = "uncertain"
            record["phase"] = "sent_or_uncertain"
    except AdapterError:
        record["state"] = "uncertain"
        record["phase"] = "sent_or_uncertain"
    finally:
        if temp_name:
            try:
                Path(temp_name).unlink()
            except FileNotFoundError:
                pass


def _send(
    args: argparse.Namespace, request: dict[str, Any]
) -> tuple[dict[str, Any], int]:
    work_id = request.get("id")
    lane = request.get("lane")
    text = request.get("text")
    if not isinstance(work_id, str) or not SAFE_ID.fullmatch(work_id):
        raise AdapterError("A valid work id is required")
    if lane != args.lane or not isinstance(lane, str) or not SAFE_ID.fullmatch(lane):
        raise AdapterError("Request lane does not match the configured lane")
    if not isinstance(text, str) or not text.strip() or len(text) > 12000:
        raise AdapterError("Message text is empty or too long")

    _ensure_state_dir(args.state)
    record_path = _state_path(args.state, work_id)
    lock_fd = _lock(args.state, work_id)
    try:
        record = _read_record(record_path)
        if record is not None:
            if (
                record.get("id") != work_id
                or record.get("lane") != lane
                or record.get("text") != text
            ):
                raise AdapterError("Work id is already bound to different content")
            if record.get("phase") in ("dispatching", "preflight_failed"):
                if record["phase"] == "preflight_failed":
                    if not _health(args.dot, args.account, args.expected_digest):
                        return _output(record, "uncertain"), 2
                    record["phase"] = "dispatching"
                    record["sent_at"] = time.time()
                    _write_record(record_path, record)
                else:
                    record["state"] = "uncertain"
                    _write_record(record_path, record)
                    return _output(record), 2
            if record.get("phase") == "dispatching":
                _dispatch(args.dot, args.account, args.state, record)
                _write_record(record_path, record)
            if record.get("phase") in ("sent", "sent_or_uncertain"):
                output, ok = _status(
                    args.dot, args.account, args.expected_digest, record
                )
                _write_record(record_path, record)
                return output, 0 if ok and record["state"] in (
                    "pending",
                    "replied",
                ) else 2
            _write_record(record_path, record)
            return _output(record), 2

        record = {
            "id": work_id,
            "lane": lane,
            "text": text,
            "state": "uncertain",
            "phase": "preflight_failed",
            "created_at": time.time(),
            "sent_at": None,
            "message_id": None,
            "reply": None,
        }
        if not _health(args.dot, args.account, args.expected_digest):
            _write_record(record_path, record)
            print(
                "Dot identity and composer probe failed; message was not sent",
                file=sys.stderr,
            )
            return _output(record), 2

        record["phase"] = "dispatching"
        record["sent_at"] = time.time()
        _write_record(record_path, record)
        _dispatch(args.dot, args.account, args.state, record)
        _write_record(record_path, record)
        if record.get("phase") == "sent":
            return _output(record), 0
        if record.get("phase") == "sent_or_uncertain":
            output, ok = _status(args.dot, args.account, args.expected_digest, record)
            _write_record(record_path, record)
            return output, 0 if ok and record["state"] in ("pending", "replied") else 2
        return _output(record), 2
    finally:
        os.close(lock_fd)


def handle(
    args: argparse.Namespace, request: dict[str, Any]
) -> tuple[dict[str, Any], int]:
    op = request.get("op")
    if op == "ping":
        state = _probe(args.dot, args.account, args.expected_digest)
        if state == "busy":
            return {"ok": True, "busy": True}, 0
        return {"ok": state == "healthy"}, 0
    if op not in ("send", "status"):
        raise AdapterError("Unsupported operation")
    if op == "send":
        return _send(args, request)

    work_id = request.get("id")
    if not isinstance(work_id, str) or not SAFE_ID.fullmatch(work_id):
        raise AdapterError("A valid work id is required")
    _ensure_state_dir(args.state)
    lock_fd = _lock(args.state, work_id)
    try:
        record = _read_record(_state_path(args.state, work_id))
        if record is None or record.get("lane") != args.lane:
            record = {
                "id": work_id,
                "lane": args.lane,
                "text": "",
                "state": "uncertain",
                "phase": "unknown",
                "sent_at": None,
                "message_id": None,
                "reply": None,
            }
            return _output(record), 2
        if record.get("state") == "replied":
            return _output(record), 0
        if record.get("phase") not in ("sent", "sent_or_uncertain"):
            record["state"] = "uncertain"
            _write_record(_state_path(args.state, work_id), record)
            return _output(record), 2
        output, ok = _status(args.dot, args.account, args.expected_digest, record)
        _write_record(_state_path(args.state, work_id), record)
        return output, 0 if ok and record["state"] in ("pending", "replied") else 2
    finally:
        os.close(lock_fd)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account", required=True, help="Configured Dot account alias")
    parser.add_argument(
        "--dot", type=Path, required=True, help="Installed Dot CLI path"
    )
    parser.add_argument(
        "--state", type=Path, required=True, help="Private durable state directory"
    )
    parser.add_argument("--lane", required=True, help="Stable lane identifier")
    args = parser.parse_args()
    try:
        args.account, args.expected_digest = _load_dot_identity(args.account)
        raw = sys.stdin.read(1_000_001)
        if len(raw) > 1_000_000:
            raise AdapterError("Request is too large")
        request = json.loads(raw)
        if not isinstance(request, dict):
            raise AdapterError("Request must be a JSON object")
        result, code = handle(args, request)
    except (AdapterError, json.JSONDecodeError, OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        if "request" in locals() and request.get("op") == "ping":
            result, code = {"ok": False}, 2
        elif "request" in locals():
            result = {
                "id": request.get("id", ""),
                "lane": request.get("lane", args.lane),
                "text": request.get("text", ""),
                "state": "uncertain",
                "reply": None,
            }
            code = 2
        else:
            result, code = {"ok": False}, 2
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
