"""Join agent sessions to PRs through the hook-written session binding ledger.

Ledger format: one JSON object per line (see the session-to-PR binding design).
`load` builds, per session, a timeline of the active PR; `binding_at` looks up
the active PR at an instant.  Never raises on ledger content.
"""

from __future__ import annotations

import json
import re
from bisect import bisect_right
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

_PR_RE = re.compile(r"^([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#([0-9]+)$")
DEFAULT_BRANCHES = frozenset({"main", "master", "develop", "trunk", "HEAD"})


def build_branch_pr_map(prs: Iterable | None) -> dict[tuple[str, str], str]:
    """Build unambiguous (repo.lower(), branch) -> 'owner/name#N' map from PR records."""
    candidates: dict[tuple[str, str], dict[tuple[str, int], str]] = {}
    for pr in prs or ():
        if not isinstance(pr, dict):
            continue
        repo = pr.get("repo")
        number = pr.get("number")
        if not isinstance(repo, str) or not isinstance(number, int) or isinstance(number, bool) or number <= 0:
            continue
        pr_id = f"{repo}#{number}"
        if not _PR_RE.match(pr_id):
            continue
        head = pr.get("head")
        branch = (
            pr.get("headRefName")
            or pr.get("head_ref_name")
            or pr.get("head_branch")
            or (head.get("ref") if isinstance(head, dict) else None)
        )
        if not isinstance(branch, str) or not branch or branch in DEFAULT_BRANCHES:
            continue
        key = (repo.lower(), branch)
        candidates.setdefault(key, {}).setdefault((repo.lower(), number), pr_id)
    return {key: next(iter(found.values())) for key, found in candidates.items() if len(found) == 1}


def _normalize_branch_pr_map(branch_pr_map) -> dict[tuple[str, str], str]:
    if branch_pr_map is None:
        return {}
    if isinstance(branch_pr_map, dict):
        if "prs" in branch_pr_map and isinstance(branch_pr_map.get("prs"), list) and all(
            not isinstance(k, tuple) for k in branch_pr_map
        ):
            return build_branch_pr_map(branch_pr_map["prs"])
        candidates: dict[tuple[str, str], dict[tuple[str, int], str]] = {}
        ambiguous: set[tuple[str, str]] = set()
        for raw_key, value in branch_pr_map.items():
            if not isinstance(raw_key, tuple) or len(raw_key) != 2:
                continue
            repo, branch = raw_key
            if not isinstance(repo, str) or not repo or not isinstance(branch, str) or not branch:
                continue
            if branch in DEFAULT_BRANCHES:
                continue
            key = (repo.lower(), branch)
            items = [value] if isinstance(value, str) else (
                list(value) if isinstance(value, (list, tuple, set, frozenset)) else None
            )
            if not items:
                ambiguous.add(key)
                continue
            bucket = candidates.setdefault(key, {})
            for item in items:
                m = _PR_RE.match(item) if isinstance(item, str) else None
                if not m or int(m[2]) <= 0:
                    ambiguous.add(key)
                    break
                bucket.setdefault((m[1].lower(), int(m[2])), f"{m[1]}#{int(m[2])}")
        return {
            key: next(iter(found.values()))
            for key, found in candidates.items()
            if key not in ambiguous and len(found) == 1
        }
    if isinstance(branch_pr_map, Iterable) and not isinstance(branch_pr_map, (str, bytes)):
        return build_branch_pr_map(branch_pr_map)
    return {}


def _parse_ts(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def _clean_record(obj):
    """Return (ts, session, kind, pr, repo, branch, source, ts_text) or None when malformed."""
    if not isinstance(obj, dict) or obj.get("v") != 1:
        return None
    ts = _parse_ts(obj.get("ts"))
    session = obj.get("session_id")
    kind = obj.get("kind")
    if ts is None or not isinstance(session, str) or not session or not isinstance(kind, str):
        return None
    pr = obj.get("pr")
    if kind == "pr_binding":
        if not isinstance(pr, str) or not _PR_RE.match(pr):
            return None
    repo = obj.get("repo") if isinstance(obj.get("repo"), str) else None
    branch = obj.get("branch") if isinstance(obj.get("branch"), str) else None
    source = obj.get("source") if isinstance(obj.get("source"), str) else None
    return ts, session, kind, pr if kind == "pr_binding" else None, repo, branch, source, obj["ts"]


def load(paths: Iterable, branch_pr_map=None) -> tuple[dict, dict]:
    """Return (index, stats).  index maps session_id -> (timestamps, active PRs)."""
    stats = {
        "session_binding_records": 0,
        "session_binding_malformed": 0,
        "session_binding_missing_files": 0,
    }
    branch_map = _normalize_branch_pr_map(branch_pr_map)
    per_session: dict[str, list] = {}
    for path in paths or ():
        try:
            handle = open(Path(path), "r", encoding="utf-8", errors="replace")
        except OSError:
            stats["session_binding_missing_files"] += 1
            continue
        with handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    stats["session_binding_malformed"] += 1
                    continue
                rec = _clean_record(obj)
                if rec is None:
                    stats["session_binding_malformed"] += 1
                    continue
                stats["session_binding_records"] += 1
                per_session.setdefault(rec[1], []).append(rec)

    index = {}
    for session, recs in per_session.items():
        recs.sort(key=lambda r: r[0])  # stable: file order breaks ties
        times, states = [], []
        active = None  # (pr, bound_repo, bound_branch, ts_text, source, is_direct)
        for ts, _s, kind, pr, repo, branch, source, ts_text in recs:
            if kind == "pr_binding":
                # Later branch records carry the checkout's origin, so compare against
                # the origin recorded with the binding (a fork), not the PR's repository.
                bound = (repo or pr.split("#", 1)[0]).lower()
                active = (pr, bound, branch, ts_text, source, True)
            elif kind == "branch":
                norm_repo = repo.lower() if repo is not None else None
                if active is not None and active[5]:
                    _pr, bound_repo, bound_branch = active[:3]
                    if norm_repo is not None and norm_repo != bound_repo:
                        active = None
                    elif norm_repo == bound_repo and (
                        branch is None or bound_branch is None or branch != bound_branch
                    ):
                        # An unknown branch on either side (detached HEAD, binding
                        # without a branch) cannot show the session is still on the PR.
                        active = None
                elif active is not None:
                    _pr, bound_repo, bound_branch = active[:3]
                    if norm_repo != bound_repo or branch != bound_branch:
                        active = None
                if active is None and branch_map and norm_repo and branch and branch not in DEFAULT_BRANCHES:
                    mapped_pr = branch_map.get((norm_repo, branch))
                    if mapped_pr:
                        active = (mapped_pr, norm_repo, branch, ts_text, "branch_pr_lookup", False)
            elif kind == "session_start" and branch_map and (active is None or not active[5]):
                norm_repo = repo.lower() if repo is not None else None
                if active is not None and (norm_repo != active[1] or branch != active[2]):
                    active = None
                if active is None and norm_repo and branch and branch not in DEFAULT_BRANCHES:
                    mapped_pr = branch_map.get((norm_repo, branch))
                    if mapped_pr:
                        active = (mapped_pr, norm_repo, branch, ts_text, "branch_pr_lookup", False)
            else:
                continue
            state = (active[0], active[3], active[4]) if active else None
            if not states and state is None:
                continue
            times.append(ts)
            states.append(state)
        index[session] = (times, states)
    return index, stats


def binding_record_at(index: dict, session_id, at: datetime):
    """(pr, ledger ts text, source) of the pr_binding record active at `at`, or None."""
    if not session_id or not isinstance(session_id, str) or at is None:
        return None
    entry = index.get(session_id)
    if not entry or at.tzinfo is None:
        return None
    times, states = entry
    pos = bisect_right(times, at)
    return states[pos - 1] if pos else None


def binding_at(index: dict, session_id, at: datetime):
    """Active `owner/name#N` for the session at instant `at`, or None."""
    found = binding_record_at(index, session_id, at)
    return found[0] if found else None
