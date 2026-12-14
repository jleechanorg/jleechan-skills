"""Read allowlisted pull requests and record local review decisions."""

from __future__ import annotations

import fcntl
import json
import os
import re
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
_FULL_SHA = re.compile(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})\Z")
_MEDIA_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,159}\Z")
_MEDIA_KEY = re.compile(
    r"([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#([1-9][0-9]*)@([0-9a-fA-F]{40}|[0-9a-fA-F]{64})\Z"
)
_SECRET = re.compile(
    r"(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"(?i:bearer)\s+\S+|(?i:api[_-]?key|access[_-]?token|token|secret|password|credential)"
    r"\s*(?:[:=]|\s)\s*\S+)"
)
_URL = re.compile(r"https?://\S+", re.IGNORECASE)
_FAILED_STATES = {
    "failure",
    "failed",
    "error",
    "timed_out",
    "cancelled",
    "action_required",
    "startup_failure",
    "stale",
}


class ReviewError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _run_gh(*args: str) -> Any:
    try:
        result = subprocess.run(
            ["gh", *args], capture_output=True, text=True, timeout=25, check=False
        )
    except (OSError, UnicodeError, subprocess.TimeoutExpired) as exc:
        raise ReviewError(503, "GitHub CLI is unavailable") from exc
    if result.returncode:
        raise ReviewError(503, "GitHub could not be reached")
    try:
        return json.loads(result.stdout)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ReviewError(503, "GitHub returned invalid review data") from exc


def _repositories(state: Path) -> dict[str, dict[str, Any]]:
    try:
        value = json.loads((state / "repositories.json").read_text())
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ReviewError(
            500, "Review repository configuration is unavailable"
        ) from exc
    if not isinstance(value, dict) or not value:
        raise ReviewError(500, "Review repository configuration is invalid")
    for repository, settings in value.items():
        owner, _, name = (
            repository.partition("/") if isinstance(repository, str) else ("", "", "")
        )
        if (
            not isinstance(repository, str)
            or not _REPOSITORY.fullmatch(repository)
            or owner in (".", "..")
            or name in (".", "..")
            or not isinstance(settings, dict)
            or not isinstance(settings.get("workflow"), str)
            or not settings["workflow"].strip()
            or len(settings["workflow"]) > 120
            or not isinstance(settings.get("decisions"), bool)
            or not _valid_rules(settings.get("rules"))
        ):
            raise ReviewError(500, "Review repository configuration is invalid")
    return value


def _valid_rules(rules: Any) -> bool:
    """Optional per-repository rules: {"requiredChecks": ["check name", ...]}."""
    if rules is None:
        return True
    required = rules.get("requiredChecks") if isinstance(rules, dict) else None
    return (
        set(rules) == {"requiredChecks"}
        and isinstance(required, list)
        and len(required) <= 20
        and all(isinstance(name, str) and 0 < len(name) <= 80 for name in required)
    )


def _safe_text(value: Any, limit: int = 240) -> str:
    if not isinstance(value, str):
        return ""
    value = _SECRET.sub("[redacted]", value)
    value = _URL.sub("[link]", value)
    value = re.sub(r"(?:/Users/|/home/|[A-Za-z]:\\)[^\s]+", "[path]", value)
    value = re.sub(r"[\x00-\x1f\x7f]", " ", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value[:limit]


def _body_evidence(body: Any) -> list[str]:
    if not isinstance(body, str):
        return []
    safe = _safe_text(body, 800)
    if not safe:
        return []
    truncated = len(_safe_text(body, len(body) + 1)) > 800
    suffix = " [PR body excerpt truncated]" if truncated else ""
    return [f"PR body claim (unverified): {safe}{suffix}"]


def _decision_requests(
    root: Path, repositories: dict[str, dict[str, Any]]
) -> tuple[set[tuple[str, int, str]], list[str]]:
    """Load explicit owner-managed requests. GitHub reviewer requests are routine reviews."""
    path = root / "decision-requests.json"
    if not path.exists():
        return set(), []
    if path.is_symlink():
        return set(), ["Explicit decision request records are invalid"]
    try:
        value = json.loads(path.read_text())
    except (OSError, UnicodeError, json.JSONDecodeError):
        return set(), ["Explicit decision request records are unavailable"]
    if not isinstance(value, list) or len(value) > 5000:
        return set(), ["Explicit decision request records are invalid"]
    current = set()
    seen = set()
    for item in value:
        if (
            not isinstance(item, dict)
            or set(item)
            != {"repository", "number", "head", "ownerType", "owner", "state"}
            or not isinstance(item["repository"], str)
            or item["repository"] not in repositories
            or isinstance(item["number"], bool)
            or not isinstance(item["number"], int)
            or item["number"] <= 0
            or not isinstance(item["head"], str)
            or not _FULL_SHA.fullmatch(item["head"])
            or not isinstance(item["owner"], str)
            or not item["owner"].strip()
            or len(item["owner"].strip()) > 120
            or item["ownerType"] != "human"
            or item["state"] not in ("unresolved", "resolved", "cancelled")
        ):
            return set(), ["Explicit decision request records are invalid"]
        key = (item["repository"], item["number"], item["head"].lower())
        if key in seen:
            return set(), ["Explicit decision request records are ambiguous"]
        seen.add(key)
        if item["state"] == "unresolved":
            current.add(key)
    return current, []


def _write_json_array(path: Path, value: list[dict[str, Any]]) -> None:
    fd, temporary = tempfile.mkstemp(prefix="requests-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(value, output, ensure_ascii=True, separators=(",", ":"))
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _check_evidence(result: Any, head: str) -> tuple[list[str], str | None]:
    if not isinstance(result, list):
        return [
            "Checks unavailable for this commit"
        ], "GitHub returned invalid check data"
    failures = []
    other = []
    malformed = 0
    for item in result:
        if not isinstance(item, dict):
            malformed += 1
            continue
        item_sha = item.get("headSha") or item.get("head_sha")
        if not isinstance(item_sha, str) or not _FULL_SHA.fullmatch(item_sha):
            attribution = "revision unverified"
        elif item_sha == head:
            attribution = f"at {head}"
        else:
            attribution = f"at different revision {item_sha}"
        name = (
            _safe_text(item.get("name") or item.get("context"), 80) or "Unnamed check"
        )
        state = _safe_text(
            item.get("conclusion") or item.get("status") or item.get("state"),
            40,
        )
        check = f"Check {name}: {state or 'unknown'} ({attribution})"
        if (state or "").lower() in _FAILED_STATES:
            failures.append(check)
        else:
            other.append(check)
    evidence = failures + other[:30]
    omitted = len(other) - 30
    if omitted > 0:
        evidence.append(
            f"Coverage note: {omitted} additional non-failing check records omitted; all reported failures are shown"
        )
    if malformed:
        evidence.append(
            f"Coverage incomplete: {malformed} malformed check records could not be interpreted"
        )
    if not result:
        evidence.append(f"No check runs reported for {head}")
    return evidence, None


def _required_check_evidence(result: Any, head: str, required: list[str]) -> list[str]:
    """Report each required check's state at this exact head; a check at another head never counts."""
    runs = [item for item in result if isinstance(item, dict)] if isinstance(result, list) else []
    lines = []
    for name in required:
        states = [
            str(item.get("conclusion") or item.get("status") or item.get("state") or "").lower()
            for item in runs
            if (item.get("name") or item.get("context")) == name
            and (item.get("headSha") or item.get("head_sha")) == head
        ]
        if not states:
            outcome = "missing"
        elif any(state in _FAILED_STATES for state in states):
            outcome = "failed"
        elif all(state in ("success", "neutral", "skipped") for state in states):
            outcome = "passed"
        else:
            outcome = "pending"
        lines.append(f"Required check {_safe_text(name, 80)}: {outcome} at {head}")
    return lines


def _state_root(state: Path) -> Path:
    root = state.resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def _history_path(root: Path) -> Path:
    directory = root / "reviews"
    directory.mkdir(mode=0o700, exist_ok=True)
    if not directory.resolve().is_relative_to(root):
        raise ReviewError(500, "Review history path is invalid")
    path = directory / "history.json"
    if path.is_symlink():
        raise ReviewError(500, "Review history path is invalid")
    return path


def _read_history(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        value = json.loads(path.read_text())
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ReviewError(500, "Local review history is unreadable") from exc
    if not isinstance(value, list) or any(
        not isinstance(item, dict)
        or not isinstance(item.get("repository"), str)
        or not _REPOSITORY.fullmatch(item["repository"])
        or isinstance(item.get("number"), bool)
        or not isinstance(item.get("number"), int)
        or item["number"] <= 0
        or not isinstance(item.get("head"), str)
        or not _FULL_SHA.fullmatch(item["head"])
        or item.get("action") not in ("approve", "request changes")
        or isinstance(item.get("at"), bool)
        or not isinstance(item.get("at"), int)
        or item["at"] < 0
        for item in value
    ):
        raise ReviewError(500, "Local review history is invalid")
    return value


def _write_history(path: Path, history: list[dict[str, Any]]) -> None:
    fd, temporary = tempfile.mkstemp(prefix="history-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(history, output, ensure_ascii=True, separators=(",", ":"))
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _history_for_cards(root: Path) -> list[dict[str, Any]]:
    entries = list(enumerate(_read_history(_history_path(root))))
    entries.sort(key=lambda pair: (pair[1]["at"], pair[0]), reverse=True)
    return [item for _, item in entries]


def _recorded_decision(
    history: list[dict[str, Any]],
    repository: str,
    number: int,
    head: str,
    workflow: str,
) -> dict[str, Any] | None:
    matching = [
        item
        for item in history
        if item["repository"] == repository
        and item["number"] == number
        and item["head"].lower() == head.lower()
        and item.get("workflow") == workflow
    ]
    return matching[-1] if matching else None


def _media_for_cards(
    root: Path, repositories: dict[str, dict[str, Any]]
) -> tuple[dict[str, list[dict[str, Any]]], list[str]]:
    path = root / "review-media.json"
    if not path.exists():
        return {}, []
    if path.is_symlink():
        return {}, ["Review media metadata path is invalid"]
    try:
        value = json.loads(path.read_text())
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}, ["Review media metadata is invalid"]
    if not isinstance(value, dict):
        return {}, ["Review media metadata is invalid"]
    media: dict[str, list[dict[str, Any]]] = {}
    errors = []
    for key, records in value.items():
        match = _MEDIA_KEY.fullmatch(key) if isinstance(key, str) else None
        if (
            not match
            or match.group(1) not in repositories
            or not isinstance(records, list)
        ):
            errors.append("Ignored invalid review media metadata")
            continue
        clean_records = []
        for record in records:
            if (
                not isinstance(record, dict)
                or set(record) != {"lane", "turnID", "attachments"}
                or not isinstance(record["lane"], str)
                or not record["lane"].strip()
                or len(record["lane"]) > 100
                or not isinstance(record["turnID"], str)
                or not isinstance(record["attachments"], list)
            ):
                errors.append("Ignored invalid review media metadata")
                continue
            try:
                turn_id = str(uuid.UUID(record["turnID"]))
            except (ValueError, AttributeError):
                errors.append("Ignored invalid review media metadata")
                continue
            if turn_id != record["turnID"].lower():
                errors.append("Ignored invalid review media metadata")
                continue
            attachments = []
            for attachment in record["attachments"]:
                if (
                    not isinstance(attachment, dict)
                    or set(attachment) != {"id", "kind", "label"}
                    or not isinstance(attachment["id"], str)
                    or not _MEDIA_ID.fullmatch(attachment["id"])
                    or attachment["kind"] not in ("image", "video")
                    or attachment["label"] not in ("before", "after", None)
                ):
                    errors.append("Ignored invalid review media metadata")
                    attachments = []
                    break
                attachments.append(
                    {
                        "id": attachment["id"],
                        "kind": attachment["kind"],
                        "label": attachment["label"],
                    }
                )
            if attachments:
                clean_records.append(
                    {
                        "lane": record["lane"].strip(),
                        "turnID": turn_id,
                        "attachments": attachments,
                    }
                )
        if clean_records:
            media[key] = clean_records
    return media, errors


def _list_cards(
    repository: str,
    settings: dict[str, Any],
    media: dict[str, list[dict[str, Any]]],
    decision_requests: set[tuple[str, int, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    try:
        prs = _run_gh(
            "pr",
            "list",
            "--repo",
            repository,
            "--state",
            "open",
            "--limit",
            "100",
            "--json",
            "number,title,headRefOid,url,body,statusCheckRollup,isDraft",
        )
    except ReviewError as exc:
        return [], [f"{repository}: {exc}"]
    if not isinstance(prs, list):
        return [], [f"{repository}: GitHub returned invalid pull request data"]
    cards = []
    errors = []
    for pr in prs:
        if not isinstance(pr, dict):
            continue
        number, head, title, url = (
            pr.get("number"),
            pr.get("headRefOid"),
            pr.get("title"),
            pr.get("url"),
        )
        if (
            isinstance(number, bool)
            or not isinstance(number, int)
            or number <= 0
            or not isinstance(head, str)
            or not _FULL_SHA.fullmatch(head)
            or not isinstance(title, str)
            or not isinstance(url, str)
            or url != f"https://github.com/{repository}/pull/{number}"
        ):
            errors.append(f"{repository}: skipped a pull request with invalid metadata")
            continue
        checks, check_error = _check_evidence(pr.get("statusCheckRollup"), head)
        if check_error:
            errors.append(f"{repository} #{number}: {check_error}")
        evidence = _body_evidence(pr.get("body")) + checks
        required = (settings.get("rules") or {}).get("requiredChecks", [])
        if required:
            evidence += _required_check_evidence(pr.get("statusCheckRollup"), head, required)
        cards.append(
            {
                "repository": repository,
                "number": number,
                "title": _safe_text(title, 200),
                "head": head,
                "url": url,
                "workflow": _safe_text(settings["workflow"], 120),
                "decisions": settings["decisions"],
                "needsDecision": (
                    settings["decisions"]
                    and pr.get("isDraft") is False
                    and (repository, number, head.lower()) in decision_requests
                ),
                "evidence": evidence,
            }
        )
        media_key = f"{repository}#{number}@{head}"
        if media_key in media:
            cards[-1]["media"] = media[media_key]
    return cards, errors


def _reviews(
    state: Path,
    root: Path,
    repositories: dict[str, dict[str, Any]],
    decision_transports: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cards: list[dict[str, Any]] = []
    errors: list[str] = []
    media, media_errors = _media_for_cards(root, repositories)
    errors.extend(media_errors)
    decision_requests, decision_errors = _decision_requests(root, repositories)
    errors.extend(decision_errors)
    for repository, settings in repositories.items():
        repository_cards, repository_errors = _list_cards(
            repository, settings, media, decision_requests
        )
        cards.extend(repository_cards)
        errors.extend(repository_errors)
    history = [
        entry
        for entry in _history_for_cards(root)
        if entry["repository"] in repositories
    ]
    latest = {}
    for entry in history:
        latest.setdefault((entry["repository"], entry["number"], entry["head"]), entry)
    for card in cards:
        entry = latest.get((card["repository"], card["number"], card["head"]))
        if entry and entry.get("workflow", card["workflow"]) == card["workflow"]:
            card["decision"] = entry["action"]
    # Alert only from a complete, current review snapshot. A failed or partial
    # refresh must not create an alert from stale or ambiguous request state.
    try:
        if not errors:
            try:
                from .mairon_decision_delivery import DecisionDeliveryError, synchronize
            except ImportError:
                from mairon_decision_delivery import DecisionDeliveryError, synchronize
            open_decisions = [
                {
                    "repository": card["repository"],
                    "number": card["number"],
                    "head": card["head"],
                }
                for card in cards
                if (
                    card.get("decisions") is True
                    and card.get("needsDecision") is True
                    and card.get("decision") is None
                )
            ]
            pending = synchronize(root, open_decisions, decision_transports)
        else:
            try:
                from .mairon_decision_delivery import (
                    DecisionDeliveryError,
                    pending_decisions,
                )
            except ImportError:
                from mairon_decision_delivery import (
                    DecisionDeliveryError,
                    pending_decisions,
                )
            pending = pending_decisions(root)
    except (DecisionDeliveryError, OSError, ValueError):
        # Delivery bookkeeping must never hide review cards or mark a decision
        # delivered. The next complete refresh can safely reconcile it.
        errors.append("Local decision delivery status is unavailable")
        pending = []
    return {
        "cards": cards,
        "history": history[:100],
        "errors": errors,
        "pending_decisions": pending,
    }


def _decide(
    state: Path,
    root: Path,
    repositories: dict[str, dict[str, Any]],
    body: dict[str, Any],
) -> tuple[int, dict[str, Any]]:
    repository = body.get("repository")
    number = body.get("number")
    head = body.get("head")
    action = body.get("action")
    if (
        not isinstance(repository, str)
        or repository not in repositories
        or not repositories[repository]["decisions"]
    ):
        raise ReviewError(403, "Review decisions are disabled for this repository")
    if (
        isinstance(number, bool)
        or not isinstance(number, int)
        or number <= 0
        or not isinstance(head, str)
        or not _FULL_SHA.fullmatch(head)
        or action not in ("approve", "request changes")
    ):
        raise ReviewError(400, "Review decision fields are invalid")
    if "workflow" in body and body["workflow"] != _safe_text(
        repositories[repository]["workflow"], 120
    ):
        raise ReviewError(409, "Workflow changed. Refresh the review card.")
    decision_requests, errors = _decision_requests(root, repositories)
    request_key = (repository, number, head.lower())
    if errors:
        raise ReviewError(
            409, "Explicit decision request needs repair. Refresh the review card."
        )
    if request_key not in decision_requests:
        existing = _recorded_decision(
            _read_history(_history_path(root)),
            repository,
            number,
            head,
            _safe_text(repositories[repository]["workflow"], 120),
        )
        if existing:
            return 200, {
                "ok": True,
                "already_recorded": True,
                "decision": existing["action"],
            }
        raise ReviewError(
            409, "No unresolved human decision request exists for this revision"
        )
    try:
        pr = _run_gh("api", f"repos/{repository}/pulls/{number}")
    except ReviewError as exc:
        raise ReviewError(503, str(exc)) from exc
    if (
        not isinstance(pr, dict)
        or pr.get("state") != "open"
        or pr.get("draft") is not False
        or not isinstance(pr.get("head"), dict)
        or pr["head"].get("sha") != head
    ):
        raise ReviewError(409, "Pull request is closed or its head has changed")
    history_path = _history_path(root)
    lock_path = root / "reviews" / "history.lock"
    if lock_path.is_symlink():
        raise ReviewError(500, "Review history lock path is invalid")
    with lock_path.open("a") as lock:
        os.chmod(lock_path, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        if _repositories(state).get(repository) != repositories[repository]:
            raise ReviewError(
                409, "Repository rules changed while checking the revision"
            )
        history = _read_history(history_path)
        # History is the durable action record. Check it before trusting the
        # request file because the process may have stopped after writing history
        # but before marking the request resolved, or the exact request may later
        # be recreated by configuration repair.
        existing = _recorded_decision(
            history,
            repository,
            number,
            head,
            _safe_text(repositories[repository]["workflow"], 120),
        )
        if existing:
            return 200, {
                "ok": True,
                "already_recorded": True,
                "decision": existing["action"],
            }
        # The request may have been resolved or replaced while GitHub was checked.
        fresh_requests, errors = _decision_requests(root, repositories)
        if errors or request_key not in fresh_requests:
            raise ReviewError(409, "Decision request changed. Refresh the review card.")
        try:
            current_pr = _run_gh("api", f"repos/{repository}/pulls/{number}")
        except ReviewError as exc:
            raise ReviewError(503, str(exc)) from exc
        if (
            not isinstance(current_pr, dict)
            or current_pr.get("state") != "open"
            or current_pr.get("draft") is not False
            or not isinstance(current_pr.get("head"), dict)
            or current_pr["head"].get("sha") != head
        ):
            raise ReviewError(
                409, "Pull request is closed, draft, or its head has changed"
            )
        history.append(
            {
                "repository": repository,
                "number": number,
                "head": head,
                "action": action,
                "workflow": _safe_text(repositories[repository]["workflow"], 120),
                "at": int(time.time()),
            }
        )
        _write_history(history_path, history)
        request_path = root / "decision-requests.json"
        request_rows = json.loads(request_path.read_text())
        for item in request_rows:
            if (
                item["repository"],
                item["number"],
                item["head"].lower(),
            ) == request_key:
                item["state"] = "resolved"
                break
        _write_json_array(request_path, request_rows)
    # The decision is already durably recorded. Closing the alert record is
    # best-effort so a damaged notification journal cannot undo the decision.
    try:
        try:
            from .mairon_decision_delivery import DecisionDeliveryError, resolve
        except ImportError:
            from mairon_decision_delivery import DecisionDeliveryError, resolve
        resolve(root, repository, number, head)
    except (DecisionDeliveryError, OSError):
        pass
    return 200, {"ok": True}


def handle(
    state: Path,
    body: dict[str, Any],
    *,
    decision_transports: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    """Handle an authenticated bridge request without writing to GitHub."""
    try:
        if not isinstance(body, dict):
            raise ReviewError(400, "Request must be an object")
        root = _state_root(Path(state))
        repositories = _repositories(root)
        operation = body.get("op")
        if operation == "reviews":
            if set(body) != {"op"}:
                raise ReviewError(400, "Unexpected review request fields")
            return 200, _reviews(Path(state), root, repositories, decision_transports)
        if operation == "decide":
            if set(body) - {"workflow"} != {
                "op",
                "repository",
                "number",
                "head",
                "action",
            }:
                raise ReviewError(400, "Unexpected review decision fields")
            return _decide(Path(state), root, repositories, body)
        raise ReviewError(400, "Unsupported review operation")
    except ReviewError as exc:
        return exc.status, {"error": str(exc)}
