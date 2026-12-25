"""Durable, one-shot delivery bookkeeping for explicit Mairon decisions.

Transports are injected by the caller. This module never discovers credentials,
configures notifications, or sends anything unless a caller supplies a transport.
"""

from __future__ import annotations

import fcntl
import json
import os
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

CHANNELS = ("ios_push", "instinct_imessage")
_NAMESPACE = uuid.UUID("5a6d05e7-3f1d-47fb-9e04-9172b1bb0358")
_PROCESS_ID = str(uuid.uuid4())
_MAX_ATTEMPTS_PER_REFRESH = 8
_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="mairon-decision")
_FUTURES_LOCK = threading.Lock()
_FUTURES: dict[tuple[str, str], list[Future[None]]] = {}
_SLOTS = threading.BoundedSemaphore(8)
Transport = Callable[[dict[str, str]], bool]


class DecisionDeliveryError(RuntimeError):
    """The local delivery journal cannot be safely read or written."""


def channel_status(transports: dict[str, Transport] | None = None) -> dict[str, str]:
    """Report each channel as ``configured`` or an explicit ``unconfigured``."""
    transports = transports or {}
    return {
        channel: "configured" if channel in transports else "unconfigured"
        for channel in CHANNELS
    }


def decision_id(repository: str, number: int, head: str) -> str:
    """Stable identifier for one repository, PR, and exact revision."""
    return str(uuid.uuid5(_NAMESPACE, f"{repository}#{number}@{head.lower()}"))


def _paths(state: Path) -> tuple[Path, Path]:
    root = Path(state).resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    journal = root / "decision-deliveries.json"
    lock = root / "decision-deliveries.lock"
    if journal.is_symlink() or lock.is_symlink():
        raise DecisionDeliveryError("Decision delivery state is invalid")
    return journal, lock


def _read(path: Path) -> dict[str, Any]:
    if path.is_symlink():
        raise DecisionDeliveryError("Decision delivery journal is invalid")
    if not path.exists():
        return {"version": 1, "decisions": {}}
    try:
        with path.open("r", encoding="utf-8") as source:
            value = json.load(source)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DecisionDeliveryError("Decision delivery journal is unavailable") from exc
    if (
        not isinstance(value, dict)
        or set(value) != {"version", "decisions"}
        or type(value.get("version")) is not int
        or value.get("version") != 1
        or not isinstance(value.get("decisions"), dict)
    ):
        raise DecisionDeliveryError("Decision delivery journal is invalid")
    for key, item in value["decisions"].items():
        if (
            not isinstance(key, str)
            or not isinstance(item, dict)
            or item.get("id") != key
            or item.get("state") not in ("pending", "resolved", "cancelled")
            or not isinstance(item.get("repository"), str)
            or isinstance(item.get("number"), bool)
            or not isinstance(item.get("number"), int)
            or not isinstance(item.get("head"), str)
            or not isinstance(item.get("channels"), dict)
            or set(item["channels"]) != set(CHANNELS)
            or any(
                not isinstance(channel, dict)
                or channel.get("state")
                not in (
                    "not_attempted",
                    "dispatching",
                    "uncertain",
                    "accepted",
                    "failed",
                    "unavailable",
                )
                for channel in item["channels"].values()
            )
        ):
            raise DecisionDeliveryError("Decision delivery journal is invalid")
    return value


def _write(path: Path, value: dict[str, Any]) -> None:
    fd, temporary = tempfile.mkstemp(prefix="decision-deliveries-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(value, output, ensure_ascii=True, separators=(",", ":"))
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _alert(item: dict[str, Any]) -> dict[str, str]:
    # Do not include the PR title, body, evidence, owner identity, or credentials.
    return {
        "decision_id": item["id"],
        "kind": "review_decision",
        "repository": item["repository"],
        "number": str(item["number"]),
        "head": item["head"],
    }


def _public_pending(records: dict[str, Any]) -> list[dict[str, Any]]:
    result = []
    for item in records.values():
        if item["state"] != "pending":
            continue
        visible = dict(item)
        visible["channels"] = {
            name: {"state": channel["state"]}
            for name, channel in item["channels"].items()
        }
        result.append(visible)
    return result


def synchronize(
    state: Path,
    requests: list[dict[str, Any]],
    transports: dict[str, Transport] | None = None,
) -> list[dict[str, Any]]:
    """Persist pending decisions and concurrently attempt their first alerts.

    Each alert is claimed durably before transport invocation. A restart therefore
    never repeats an uncertain send. Delivery failure does not close the decision.
    """
    path, lock_path = _paths(state)
    transports = transports or {}
    if set(transports) - set(CHANNELS) or any(
        not callable(v) for v in transports.values()
    ):
        raise ValueError("Unsupported decision delivery transport")

    current: dict[str, dict[str, Any]] = {}
    for request in requests:
        if (
            not isinstance(request, dict)
            or not isinstance(request.get("repository"), str)
            or not isinstance(request.get("number"), int)
            or isinstance(request.get("number"), bool)
            or request["number"] <= 0
            or not isinstance(request.get("head"), str)
            or len(request["head"]) not in (40, 64)
        ):
            raise ValueError("Invalid active decision identity")
        key = decision_id(request["repository"], request["number"], request["head"])
        current[key] = {
            "id": key,
            "repository": request["repository"],
            "number": request["number"],
            "head": request["head"].lower(),
        }

    attempts: dict[tuple[str, str], tuple[dict[str, str], Transport]] = {}
    with lock_path.open("a", encoding="utf-8") as lock:
        os.chmod(lock_path, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        journal = _read(path)
        records = journal["decisions"]

        # A claim owned by an earlier process may have reached the provider
        # before that process stopped. Preserve uncertainty and never resend.
        for item in records.values():
            for channel in item["channels"].values():
                if (
                    channel.get("state") == "dispatching"
                    and channel.get("process_id") != _PROCESS_ID
                ):
                    channel.clear()
                    channel["state"] = "uncertain"

        # Requests omitted from a complete current snapshot are no longer actionable.
        for key, item in records.items():
            if item["state"] == "pending" and key not in current:
                item["state"] = "resolved"

        for key, identity in current.items():
            item = records.get(key)
            if item is None:
                item = {
                    **identity,
                    "state": "pending",
                    "channels": {
                        channel: {"state": "not_attempted"} for channel in CHANNELS
                    },
                }
                records[key] = item
            if item["state"] != "pending":
                continue
            for channel in CHANNELS:
                if (
                    channel not in transports
                    and item["channels"][channel]["state"] == "not_attempted"
                ):
                    item["channels"][channel] = {"state": "unavailable"}
            configured = [
                channel
                for channel in CHANNELS
                if channel in transports
                and item["channels"][channel]["state"] == "not_attempted"
            ]
            # Do not send only half of a configured pair when the bounded dispatch
            # budget is exhausted. The next ordinary refresh can start both.
            if len(attempts) + len(configured) > _MAX_ATTEMPTS_PER_REFRESH:
                continue
            reserved = 0
            while reserved < len(configured) and _SLOTS.acquire(blocking=False):
                reserved += 1
            if reserved != len(configured):
                for _ in range(reserved):
                    _SLOTS.release()
                continue
            for channel in configured:
                item["channels"][channel] = {
                    "state": "dispatching",
                    "process_id": _PROCESS_ID,
                }
                attempts[(key, channel)] = (_alert(item), transports[channel])
        _write(path, journal)

    if attempts:
        futures = []
        for (key, channel), (payload, transport) in attempts.items():
            try:
                future = _POOL.submit(
                    _deliver_one, path, lock_path, key, channel, payload, transport
                )
            except RuntimeError:
                _SLOTS.release()
                continue
            futures.append((key, future))
        with _FUTURES_LOCK:
            for key, future in futures:
                _FUTURES.setdefault((str(path), key), []).append(future)

    with lock_path.open("a", encoding="utf-8") as lock:
        os.chmod(lock_path, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        journal = _read(path)
        return _public_pending(journal["decisions"])


def _deliver_one(
    path: Path,
    lock_path: Path,
    key: str,
    channel_name: str,
    alert: dict[str, str],
    transport: Transport,
) -> None:
    try:
        try:
            accepted = transport(alert) is True
        except Exception:  # noqa: BLE001 - injected provider boundary; persist failure
            accepted = False
        with lock_path.open("a", encoding="utf-8") as lock:
            os.chmod(lock_path, 0o600)
            fcntl.flock(lock, fcntl.LOCK_EX)
            journal = _read(path)
            item = journal["decisions"].get(key)
            if item:
                channel = item["channels"][channel_name]
                if (
                    channel.get("state") == "dispatching"
                    and channel.get("process_id") == _PROCESS_ID
                ):
                    item["channels"][channel_name] = {
                        "state": "accepted" if accepted else "failed"
                    }
                    _write(path, journal)
    finally:
        _SLOTS.release()


def wait_for_deliveries(state: Path, identifier: str, timeout: float = 5.0) -> None:
    """Wait for already-started injected transports, primarily for deterministic tests."""
    path, _ = _paths(state)
    with _FUTURES_LOCK:
        futures = list(_FUTURES.get((str(path), identifier), ()))
    deadline = time.monotonic() + timeout
    for future in futures:
        future.result(timeout=max(0.0, deadline - time.monotonic()))
    with _FUTURES_LOCK:
        _FUTURES.pop((str(path), identifier), None)


def pending_decisions(state: Path) -> list[dict[str, Any]]:
    """Return durable open items without dispatching or mutating them."""
    path, lock_path = _paths(state)
    with lock_path.open("a", encoding="utf-8") as lock:
        os.chmod(lock_path, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        journal = _read(path)
        return _public_pending(journal["decisions"])


def resolve(state: Path, repository: str, number: int, head: str) -> None:
    """Close an open delivery record after an explicitly recorded resolution."""
    path, lock_path = _paths(state)
    key = decision_id(repository, number, head)
    with lock_path.open("a", encoding="utf-8") as lock:
        os.chmod(lock_path, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        journal = _read(path)
        item = journal["decisions"].get(key)
        if item and item["state"] == "pending":
            item["state"] = "resolved"
            _write(path, journal)
