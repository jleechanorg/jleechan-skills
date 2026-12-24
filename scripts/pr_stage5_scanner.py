#!/usr/bin/env python3
"""Optional zero-LLM PR Stage 5 scanner extending pr-owner-nudger.

Classifies open PRs deterministically, deduplicates coordinator pings by
SHA-256 fingerprint, routes notifications to cmux (macOS) or tmux (Linux
headless), and keeps auto-merge strictly opt-in.
"""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from pr_owner_nudger import _ci_states, pr_status, repo_slug  # noqa: E402

NEEDS_CLOUD_REVIEW = "NEEDS_CLOUD_REVIEW"
WAITING_GRACE = "WAITING_GRACE"
AUTO_MERGE_ELIGIBLE = "AUTO_MERGE_ELIGIBLE"
NEEDS_HUMAN = "NEEDS_HUMAN"
SKIPPED_DRAFT = "SKIPPED_DRAFT"
SKIPPED_CLOSED = "SKIPPED_CLOSED"
NOT_READY = "NOT_READY"

ACTIONABLE_CLASSES = frozenset({NEEDS_CLOUD_REVIEW, AUTO_MERGE_ELIGIBLE, NEEDS_HUMAN})
PROD_LINE_THRESHOLD = 150
DEFAULT_REVIEW_IDLE_MINUTES = 15
ALLOWED_MERGE_METHODS = frozenset({"squash", "merge", "rebase"})

HOLD_LABELS = frozenset({
    "hold",
    "do-not-merge",
    "do not merge",
    "blocked",
    "waiting",
    "waiting-human",
    "status:hold",
    "status:blocked",
    "status:waiting",
})

SENSITIVE_LABELS = frozenset({
    "prod-deploy",
    "production-deploy",
    "payments-switch",
    "payment-switch",
})

HOLD_TITLE_RE = re.compile(
    r"\[(?:blocked|hold|waiting(?:\s+human)?|wip|do[- ]not[- ]merge)\]",
    re.IGNORECASE,
)

SENSITIVE_KEYWORD_RE = re.compile(
    r"\b(?:prod(?:uction)?\s+deploy|payments?\s+switch|stripe\s+live)\b",
    re.IGNORECASE,
)

NEGATED_PREFIX_RE = re.compile(
    r"(?:\bno|\bnot(?:\s+a)?|\bwithout|\bnone:?)\s+$",
    re.IGNORECASE,
)

NON_PROD_PATH_RES = (
    re.compile(r"(?:^|/)docs/", re.IGNORECASE),
    re.compile(r"\.(?:md|mdx|rst|adoc|txt|log)$", re.IGNORECASE),
    re.compile(
        r"(?:^|/)(?:README|CHANGELOG|CONTRIBUTING|LICENSE|NOTICE)(?:\.[^/]+)?$",
        re.IGNORECASE,
    ),
    re.compile(r"^\.(?:github|circleci|buildkite)/", re.IGNORECASE),
    re.compile(r"^\.gitlab-ci\.ya?ml$", re.IGNORECASE),
    re.compile(
        r"(?:^|/)(?:tests?|__tests__|spec|e2e|integration_tests|logs?|logging)/",
        re.IGNORECASE,
    ),
    re.compile(r"(?:^|/)test_[^/]+\.py$", re.IGNORECASE),
    re.compile(r"_test\.(?:py|go|rs|c|cc|cpp|h|swift|kt|java|rb|sh)$", re.IGNORECASE),
    re.compile(r"\.(?:test|spec)\.(?:[cm]?[jt]sx?|py|rb)$", re.IGNORECASE),
)

TMUX_TARGET_RE = re.compile(r"^[A-Za-z0-9_.:@%-]+$")

OPEN_PRS_QUERY = """
query($owner: String!, $repo: String!, $cursor: String) {
  repository(owner: $owner, name: $repo) {
    pullRequests(states: OPEN, first: 50, after: $cursor, orderBy: {field: UPDATED_AT, direction: DESC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number
        title
        body
        state
        isDraft
        url
        headRefName
        headRefOid
        baseRefName
        mergeable
        mergeStateStatus
        reviewDecision
        baseRepository { nameWithOwner }
        headRepository { nameWithOwner }
        labels(first: 100) { nodes { name } pageInfo { hasNextPage } }
        files(first: 100) {
          nodes { path additions deletions }
          pageInfo { hasNextPage }
        }
        commits(last: 1) {
          nodes {
            commit {
              oid
              committedDate
              authoredDate
              statusCheckRollup {
                contexts(first: 100) {
                  pageInfo { hasNextPage }
                  nodes {
                    ... on CheckRun {
                      name status conclusion startedAt
                      checkSuite { createdAt app { slug } workflowRun { workflow { databaseId } } }
                    }
                    ... on StatusContext { state }
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
"""


def is_non_prod_path(path: str) -> bool:
    """Return True for docs, CI, tests, or logging-only paths."""
    normalized = (path or "").replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    normalized = normalized.lstrip("/")
    if not normalized:
        return False
    return any(pattern.search(normalized) for pattern in NON_PROD_PATH_RES)


def _match_unnegated_sensitive(text: str) -> Optional[str]:
    for line in (text or "").splitlines():
        for match in SENSITIVE_KEYWORD_RE.finditer(line):
            prefix = line[: match.start()]
            if NEGATED_PREFIX_RE.search(prefix):
                continue
            return match.group(0)
    return None


def _hold_or_sensitive_reason(pr: Dict[str, Any]) -> Optional[str]:
    labels = [
        str(item.get("name", "")).strip().lower()
        for item in ((pr.get("labels") or {}).get("nodes") or [])
        if isinstance(item, dict)
    ]
    for label in labels:
        if label in HOLD_LABELS:
            return f"hold_label:{label}"
        if label in SENSITIVE_LABELS:
            return f"sensitive_label:{label}"

    title = str(pr.get("title") or "")
    hold_match = HOLD_TITLE_RE.search(title)
    if hold_match:
        return f"hold_title:{hold_match.group(0).lower()}"

    title_sensitive = _match_unnegated_sensitive(title)
    if title_sensitive:
        return f"sensitive_keyword:{title_sensitive.lower()}"

    body_sensitive = _match_unnegated_sensitive(str(pr.get("body") or ""))
    if body_sensitive:
        return f"sensitive_keyword:{body_sensitive.lower()}"

    return None


def ci_status_from_node(node: Dict[str, Any]) -> str:
    """Evaluate exact-head CI rollup using pr_owner_nudger._ci_states."""
    commits = ((node.get("commits") or {}).get("nodes") or [])
    if not commits:
        return "no_checks_observed"
    commit = (commits[-1] or {}).get("commit") or {}
    if commit.get("oid") != node.get("headRefOid"):
        return "stale_head"
    rollup = commit.get("statusCheckRollup")
    if rollup is None:
        return "no_checks_observed"
    contexts = rollup.get("contexts") or {}
    if (contexts.get("pageInfo") or {}).get("hasNextPage"):
        return "incomplete"
    states = _ci_states(contexts.get("nodes") or [])
    if states & {"ACTION_REQUIRED", "CANCELLED", "ERROR", "FAILURE", "STALE", "STARTUP_FAILURE", "TIMED_OUT"}:
        return "failing"
    if states & {"EXPECTED", "IN_PROGRESS", "PENDING", "QUEUED", "REQUESTED", "WAITING"}:
        return "pending"
    if states - {"SUCCESS", "NEUTRAL", "SKIPPED"}:
        return "unavailable"
    if "SUCCESS" not in states:
        return "no_checks_observed"
    if node.get("mergeStateStatus") == "BLOCKED":
        return "unverified_required_checks"
    return "reported_success"


def _to_rest_pr(node: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "number": node.get("number"),
        "state": "open" if str(node.get("state", "")).upper() == "OPEN" else "closed",
        "title": node.get("title") or "",
        "body": node.get("body") or "",
        "labels": (node.get("labels") or {}).get("nodes") or [],
        "head": {"ref": node.get("headRefName") or "", "sha": node.get("headRefOid") or ""},
        "base": {"ref": node.get("baseRefName") or ""},
    }


def compute_diff_stats(node: Dict[str, Any]) -> Tuple[Optional[int], bool, Optional[str]]:
    """Return (prod_lines, non_prod_only, error_reason)."""
    files_obj = node.get("files")
    if not isinstance(files_obj, dict):
        return None, False, "diff_stats_unavailable"
    if (files_obj.get("pageInfo") or {}).get("hasNextPage"):
        return None, False, "diff_files_truncated"
    nodes = files_obj.get("nodes")
    if not isinstance(nodes, list):
        return None, False, "diff_stats_unavailable"
    prod_lines = 0
    non_prod_only = bool(nodes)
    for item in nodes:
        if not isinstance(item, dict):
            return None, False, "diff_stats_unavailable"
        path = str(item.get("path") or "")
        additions = item.get("additions")
        deletions = item.get("deletions")
        if not isinstance(additions, int) or not isinstance(deletions, int) or additions < 0 or deletions < 0:
            return None, False, "diff_stats_unavailable"
        if not is_non_prod_path(path):
            prod_lines += additions + deletions
            non_prod_only = False
    return prod_lines, non_prod_only, None


def compute_fingerprint(finding: Dict[str, Any]) -> str:
    """Return lowercase SHA-256 hex fingerprint for dedup on state changes."""
    payload = {
        "repo": finding["repo"],
        "number": finding["number"],
        "head_sha": finding["head_sha"],
        "classification": finding["classification"],
        "reason": finding["reason"],
        "prod_lines": finding["prod_lines"],
        "non_prod_only": finding["non_prod_only"],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def validate_review_idle_minutes(value: Any) -> float:
    """Validate non-negative finite review_idle_minutes config value."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError("review_idle_minutes must be a non-negative finite number")
    return float(value)


def _last_commit_epoch(node: Dict[str, Any]) -> Optional[float]:
    """Return Unix epoch of the latest head commit (committedDate, else authoredDate)."""
    commits = ((node.get("commits") or {}).get("nodes") or [])
    if not commits:
        return None
    commit = (commits[-1] or {}).get("commit") or {}
    if commit.get("oid") != node.get("headRefOid"):
        return None
    raw = commit.get("committedDate") or commit.get("authoredDate")
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def classify_pr(
    repo: str,
    node: Dict[str, Any],
    *,
    now: Optional[float] = None,
    review_idle_minutes: float = DEFAULT_REVIEW_IDLE_MINUTES,
) -> Dict[str, Any]:
    """Deterministically classify a GitHub GraphQL pullRequest node."""
    idle_minutes = validate_review_idle_minutes(review_idle_minutes)
    current_time = time.time() if now is None else now
    slug = repo_slug(repo)
    number = int(node["number"])
    head_sha = str(node.get("headRefOid") or "")
    title = str(node.get("title") or "")
    url = str(node.get("url") or f"https://github.com/{slug}/pull/{number}")
    ci_status = ci_status_from_node(node)
    prod_lines, non_prod_only, diff_error = compute_diff_stats(node)
    last_commit_at = _last_commit_epoch(node)
    idle_seconds = round(current_time - last_commit_at, 1) if last_commit_at is not None else None

    def result(classification: str, reason: str) -> Dict[str, Any]:
        finding = {
            "repo": slug,
            "number": number,
            "url": url,
            "title": title,
            "head_sha": head_sha,
            "ci_status": ci_status,
            "mergeable": node.get("mergeable"),
            "merge_state_status": node.get("mergeStateStatus"),
            "review_decision": node.get("reviewDecision"),
            "prod_lines": prod_lines,
            "non_prod_only": non_prod_only,
            "last_commit_at": last_commit_at,
            "idle_seconds": idle_seconds,
            "review_idle_minutes": idle_minutes,
            "classification": classification,
            "reason": reason,
        }
        finding["fingerprint"] = compute_fingerprint(finding)
        return finding

    if str(node.get("state", "")).upper() != "OPEN":
        return result(SKIPPED_CLOSED, "not_open")
    if node.get("isDraft") is True:
        return result(SKIPPED_DRAFT, "draft")

    hold_reason = _hold_or_sensitive_reason(node)
    if hold_reason:
        return result(NEEDS_HUMAN, hold_reason)

    if node.get("mergeable") != "MERGEABLE" or node.get("mergeStateStatus") != "CLEAN":
        return result(NOT_READY, "not_mergeable_clean")
    if ci_status != "reported_success":
        return result(NOT_READY, f"ci_{ci_status}")
    if node.get("reviewDecision") == "CHANGES_REQUESTED":
        return result(NOT_READY, "changes_requested")

    labels_obj = node.get("labels") or {}
    if (labels_obj.get("pageInfo") or {}).get("hasNextPage"):
        return result(NEEDS_HUMAN, "labels_truncated")
    if diff_error:
        return result(NEEDS_HUMAN, diff_error)
    if prod_lines is not None and prod_lines > PROD_LINE_THRESHOLD:
        return result(NEEDS_HUMAN, "prod_lines_over_150")

    stage5_passed = pr_status(_to_rest_pr(node)) == "final_ready"
    if not stage5_passed:
        idle_threshold_seconds = idle_minutes * 60.0
        if idle_threshold_seconds > 0:
            if last_commit_at is None:
                return result(NEEDS_CLOUD_REVIEW, "missing_stage5_review_receipt_commit_time_unavailable")
            if current_time - last_commit_at < idle_threshold_seconds:
                return result(WAITING_GRACE, "review_idle_grace_window")
        return result(NEEDS_CLOUD_REVIEW, "missing_stage5_review_receipt")

    eligible_reason = "docs_ci_tests_logging_only" if non_prod_only else "prod_lines_le_150"
    return result(AUTO_MERGE_ELIGIBLE, eligible_reason)


def _sanitize_line(text: str) -> str:
    cleaned = " ".join((text or "").splitlines()).strip()
    return "".join(ch if ch.isprintable() else " " for ch in cleaned)


def format_notification(finding: Dict[str, Any]) -> str:
    """Format a single printable line for cmux or tmux coordinator delivery."""
    lines_label = (
        "non-prod-only"
        if finding.get("non_prod_only")
        else (f"prod_lines={finding['prod_lines']}" if finding.get("prod_lines") is not None else "prod_lines=unknown")
    )
    sha7 = (finding.get("head_sha") or "")[:7]
    msg = (
        f"[stage5-scan] {finding['classification']} "
        f"{finding['repo']}#{finding['number']} ({sha7}) "
        f"reason={finding['reason']} {lines_label} {finding['url']}"
    )
    return _sanitize_line(msg)


def resolve_coordinator_transport(
    coordinator: Optional[Dict[str, Any]],
    *,
    platform_name: Optional[str] = None,
    which: Callable[[str], Optional[str]] = shutil.which,
) -> Optional[Tuple[str, Dict[str, str]]]:
    """Select coordinator transport: cmux (macOS) or tmux (Linux headless)."""
    if not isinstance(coordinator, dict):
        return None
    plat = (platform_name or sys.platform).lower()
    requested = str(coordinator.get("transport") or "auto").lower()
    if requested not in {"auto", "cmux", "tmux"}:
        return None

    def cmux_target() -> Optional[Tuple[str, Dict[str, str]]]:
        ws = str(coordinator.get("cmux_workspace") or "").strip()
        sf = str(coordinator.get("cmux_surface") or "").strip()
        cmux_bin = str(coordinator.get("cmux_bin") or "cmux").strip()
        resolved = cmux_bin if Path(cmux_bin).is_absolute() and os.access(cmux_bin, os.X_OK) else which(cmux_bin)
        if ws and sf and resolved:
            return "cmux", {"bin": resolved, "workspace": ws, "surface": sf}
        return None

    def tmux_target() -> Optional[Tuple[str, Dict[str, str]]]:
        target = str(coordinator.get("tmux_target") or "").strip()
        tmux_bin = str(coordinator.get("tmux_bin") or "tmux").strip()
        resolved = tmux_bin if Path(tmux_bin).is_absolute() and os.access(tmux_bin, os.X_OK) else which(tmux_bin)
        if target and TMUX_TARGET_RE.fullmatch(target) and not target.startswith("-") and resolved:
            return "tmux", {"bin": resolved, "target": target}
        return None

    if requested == "cmux":
        return cmux_target()
    if requested == "tmux":
        return tmux_target()

    if plat == "darwin":
        return cmux_target() or tmux_target()
    if plat.startswith("linux"):
        return tmux_target() or cmux_target()
    return cmux_target() or tmux_target()


def _default_run(cmd: Sequence[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=False)


def send_notification(
    transport: str,
    target: Dict[str, str],
    message: str,
    *,
    run: Callable[[Sequence[str]], subprocess.CompletedProcess] = _default_run,
) -> bool:
    """Deliver a single printable line to the coordinator session."""
    line = _sanitize_line(message)
    if not line:
        return False
    if transport == "cmux":
        base = (target["bin"],)
        dest = ("--workspace", target["workspace"], "--surface", target["surface"])
        first = run((*base, "send", *dest, line))
        if first.returncode != 0:
            return False
        second = run((*base, "send-key", *dest, "enter"))
        return second.returncode == 0
    if transport == "tmux":
        first = run((target["bin"], "send-keys", "-t", target["target"], "-l", line))
        if first.returncode != 0:
            return False
        second = run((target["bin"], "send-keys", "-t", target["target"], "Enter"))
        return second.returncode == 0
    return False


def fetch_open_prs(
    repo: str,
    *,
    run: Callable[[Sequence[str]], subprocess.CompletedProcess] = _default_run,
) -> List[Dict[str, Any]]:
    """Fetch all open PR nodes for `repo` via GitHub GraphQL."""
    slug = repo_slug(repo)
    owner, name = slug.split("/")
    nodes: List[Dict[str, Any]] = []
    cursor: Optional[str] = None
    while True:
        cmd = [
            "gh", "api", "graphql", "--hostname", "github.com",
            "-f", f"query={OPEN_PRS_QUERY}",
            "-f", f"owner={owner}",
            "-f", f"repo={name}",
        ]
        if cursor:
            cmd.extend(["-f", f"cursor={cursor}"])
        proc = run(cmd)
        if proc.returncode != 0:
            raise RuntimeError(f"gh api graphql failed for {slug}: rc={proc.returncode}")
        payload = json.loads(proc.stdout)
        if payload.get("errors"):
            raise RuntimeError(f"GitHub GraphQL returned errors for {slug}")
        pr_conn = payload["data"]["repository"]["pullRequests"]
        batch = pr_conn.get("nodes") or []
        nodes.extend(batch)
        page_info = pr_conn.get("pageInfo") or {}
        if not page_info.get("hasNextPage"):
            break
        cursor = page_info.get("endCursor")
        if not cursor:
            break
    return nodes


def merge_pr(
    finding: Dict[str, Any],
    *,
    method: str = "squash",
    run: Callable[[Sequence[str]], subprocess.CompletedProcess] = _default_run,
) -> bool:
    """Opt-in merge guarded by exact --match-head-commit."""
    if method not in ALLOWED_MERGE_METHODS:
        raise ValueError(f"Unsupported merge method: {method}")
    sha = finding.get("head_sha") or ""
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        return False
    cmd = [
        "gh", "pr", "merge", str(finding["number"]),
        "-R", finding["repo"],
        f"--{method}",
        "--match-head-commit", sha,
    ]
    return run(cmd).returncode == 0


def open_state_db(state_dir: Path, *, create: bool) -> Optional[sqlite3.Connection]:
    db_path = state_dir / "stage5_scanner.sqlite3"
    if not create and not db_path.is_file():
        return None
    if create:
        state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    uri = db_path.resolve().as_uri() + ("" if create else "?mode=ro")
    conn = sqlite3.connect(uri, uri=True, isolation_level=None)
    if create:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS scan_state (
                repo TEXT NOT NULL,
                number INTEGER NOT NULL,
                fingerprint TEXT NOT NULL,
                classification TEXT NOT NULL,
                head_sha TEXT NOT NULL,
                notified_at REAL NOT NULL,
                PRIMARY KEY (repo, number)
            )
            """
        )
    return conn


def _get_fingerprint(db: Optional[sqlite3.Connection], repo: str, number: int) -> Optional[str]:
    if db is None:
        return None
    try:
        row = db.execute(
            "SELECT fingerprint FROM scan_state WHERE repo=? AND number=?",
            (repo, number),
        ).fetchone()
    except sqlite3.Error:
        return None
    return row[0] if row else None


def _record_fingerprint(db: sqlite3.Connection, finding: Dict[str, Any], now: float) -> None:
    db.execute(
        "INSERT OR REPLACE INTO scan_state (repo, number, fingerprint, classification, head_sha, notified_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            finding["repo"],
            finding["number"],
            finding["fingerprint"],
            finding["classification"],
            finding["head_sha"],
            now,
        ),
    )


def _prune_inactive(db: sqlite3.Connection, repo: str, active_numbers: Set[int]) -> None:
    existing = db.execute("SELECT number FROM scan_state WHERE repo=?", (repo,)).fetchall()
    for (number,) in existing:
        if number not in active_numbers:
            db.execute("DELETE FROM scan_state WHERE repo=? AND number=?", (repo, number))


def configured_repos(config: Dict[str, Any], cli_repos: Optional[Sequence[str]] = None) -> List[str]:
    raw = list(cli_repos) if cli_repos else list(config.get("repos") or [])
    if not raw:
        for target in config.get("targets") or []:
            if isinstance(target, dict) and target.get("repo"):
                raw.append(target["repo"])
    seen: Set[str] = set()
    repos: List[str] = []
    for item in raw:
        slug = repo_slug(str(item))
        if slug not in seen:
            seen.add(slug)
            repos.append(slug)
    return repos


def run_scan(
    config: Dict[str, Any],
    *,
    apply: bool = False,
    auto_merge: bool = False,
    repos_override: Optional[Sequence[str]] = None,
    coordinator_override: Optional[Dict[str, Any]] = None,
    fetch_fn: Callable[[str], List[Dict[str, Any]]] = fetch_open_prs,
    send_fn: Callable[[str, Dict[str, str], str], bool] = send_notification,
    merge_fn: Callable[[Dict[str, Any], str], bool] = lambda f, m: merge_pr(f, method=m),
    platform_name: Optional[str] = None,
    which: Callable[[str], Optional[str]] = shutil.which,
    now_fn: Callable[[], float] = time.time,
) -> List[Dict[str, Any]]:
    """Run one zero-LLM Stage 5 scan tick and return structured event dicts."""
    if auto_merge and not apply:
        raise ValueError("auto_merge requires apply=True")
    if apply and config.get("enabled") is not True:
        return [{"status": "disabled"}]

    allow_merge = auto_merge and apply and config.get("auto_merge") is not False
    review_idle_minutes = validate_review_idle_minutes(
        config.get("review_idle_minutes", DEFAULT_REVIEW_IDLE_MINUTES)
    )
    merge_method = str(config.get("merge_method") or "squash")
    if merge_method not in ALLOWED_MERGE_METHODS:
        raise ValueError(f"Unsupported merge_method: {merge_method}")

    repos = configured_repos(config, repos_override)
    if not repos:
        return [{"status": "no_repos_configured"}]

    coordinator = coordinator_override if coordinator_override is not None else config.get("coordinator")
    resolved_transport = resolve_coordinator_transport(coordinator, platform_name=platform_name, which=which)
    state_dir = Path(config.get("state_dir", "~/.local/state/pr-owner-nudger")).expanduser().resolve()

    lock_file = None
    db: Optional[sqlite3.Connection] = None
    results: List[Dict[str, Any]] = []
    try:
        if apply:
            state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            lock_file = (state_dir / "stage5_scanner.lock").open("a")
            try:
                fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return [{"status": "overlapping_tick"}]
        db = open_state_db(state_dir, create=apply)
        now = now_fn()

        for repo in repos:
            try:
                pr_nodes = fetch_fn(repo)
            except Exception as exc:
                results.append({"repo": repo, "status": "fetch_error", "error": type(exc).__name__})
                continue

            active_numbers: Set[int] = set()
            for node in pr_nodes:
                finding = classify_pr(repo, node, now=now, review_idle_minutes=review_idle_minutes)
                cls = finding["classification"]
                if cls not in ACTIONABLE_CLASSES:
                    results.append({**finding, "action": "skipped", "notified": False, "deduped": False})
                    continue

                active_numbers.add(finding["number"])
                prev_fp = _get_fingerprint(db, finding["repo"], finding["number"])
                if prev_fp == finding["fingerprint"]:
                    event = {**finding, "action": "unchanged", "notified": False, "deduped": True}
                    results.append(event)
                    continue

                if not apply:
                    event = {
                        **finding,
                        "action": "would_notify",
                        "notified": False,
                        "deduped": False,
                        "transport": resolved_transport[0] if resolved_transport else None,
                    }
                    results.append(event)
                    continue

                merged = False
                if allow_merge and cls == AUTO_MERGE_ELIGIBLE:
                    merged = bool(merge_fn(finding, merge_method))

                notified = False
                status = "coordinator_unavailable"
                transport_name = None
                if resolved_transport is not None:
                    transport_name, target = resolved_transport
                    message = format_notification(finding)
                    if merged:
                        message = _sanitize_line(f"{message} action=auto_merged")
                    notified = bool(send_fn(transport_name, target, message))
                    status = "notified" if notified else "notify_failed"

                if notified and db is not None:
                    _record_fingerprint(db, finding, now)

                results.append({
                    **finding,
                    "action": status,
                    "notified": notified,
                    "deduped": False,
                    "transport": transport_name,
                    "auto_merged": merged,
                })

            if apply and db is not None:
                _prune_inactive(db, repo, active_numbers)
    finally:
        if db is not None:
            db.close()
        if lock_file is not None:
            lock_file.close()

    return results


def _emit(event: Dict[str, Any]) -> None:
    print(json.dumps({"time": datetime.now(timezone.utc).isoformat(), **event}), flush=True)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--apply", action="store_true",
                        help="Send deduped coordinator notifications when config enabled=true")
    parser.add_argument("--auto-merge", action="store_true",
                        help="Opt in to auto-merging AUTO_MERGE_ELIGIBLE PRs (requires --apply)")
    parser.add_argument("--repo", action="append", dest="repos",
                        help="Override configured repos (repeatable)")
    parser.add_argument("--coordinator-transport", choices=("auto", "cmux", "tmux"))
    parser.add_argument("--cmux-workspace")
    parser.add_argument("--cmux-surface")
    parser.add_argument("--tmux-target")
    args = parser.parse_args(argv)

    if args.auto_merge and not args.apply:
        parser.error("--auto-merge requires --apply")

    try:
        config = json.loads(args.config.read_text())
        coordinator_override = None
        if any((args.coordinator_transport, args.cmux_workspace, args.cmux_surface, args.tmux_target)):
            coordinator_override = dict(config.get("coordinator") or {})
            if args.coordinator_transport:
                coordinator_override["transport"] = args.coordinator_transport
            if args.cmux_workspace:
                coordinator_override["cmux_workspace"] = args.cmux_workspace
            if args.cmux_surface:
                coordinator_override["cmux_surface"] = args.cmux_surface
            if args.tmux_target:
                coordinator_override["tmux_target"] = args.tmux_target
        events = run_scan(
            config,
            apply=args.apply,
            auto_merge=args.auto_merge,
            repos_override=args.repos,
            coordinator_override=coordinator_override,
        )
        for event in events:
            _emit(event)
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
        _emit({"status": "blocked_configuration_or_state"})
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
