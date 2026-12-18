#!/usr/bin/env python3
"""Operator commands for one nudger round: enroll, retire, retry-now, prune."""

import argparse
import fcntl
import json
import os
import plistlib
import re
import shlex
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import ExitStack, closing
from datetime import datetime, timezone
from pathlib import Path
from xml.parsers.expat import ExpatError

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pr_nudger_intake import Intake  # noqa: E402
from pr_owner_nudger import (  # noqa: E402
    CHECK_ERRORS,
    DEFAULT_PRUNE_AFTER_HOURS,
    DEFAULT_PRUNE_CLOSED_AFTER_HOURS,
    _enrollment_fields_changed,
    checkout,
    config_lock,
    github,
    pr_status,
    prune_config_targets,
    prune_hours,
    repo_slug,
    save_config,
)
from render_pr_owner_nudger import DEFAULT_NAME, lane_targets  # noqa: E402

HOME = Path.home()
CONFIG = HOME / ".config/pr-owner-nudger/config.json"
LAUNCHD_PLIST = HOME / "Library/LaunchAgents/org.prw.pr-owner-nudger.plist"


def default_config(plist=LAUNCHD_PLIST, fallback=CONFIG):
    """The config the installed launchd scheduler reads, else the shared default.

    Enrolling into a different file than the scheduler's leaves the PR unnudged.
    """
    try:
        with open(plist, "rb") as handle:
            job = plistlib.load(handle)
        args = job.get("ProgramArguments", []) if isinstance(job, dict) else []
        if not isinstance(args, list):
            return fallback
        config = args[args.index("--config") + 1]
        return Path(config) if isinstance(config, str) else fallback
    except (OSError, ValueError, IndexError, plistlib.InvalidFileException, ExpatError):
        return fallback


def lane_plist(name):
    """The launchd plist that the installed scheduler of lane ``name`` would use."""
    label, _ = lane_targets(name)
    return HOME / "Library/LaunchAgents" / f"{label}.plist"

PROFILES = Path(os.environ.get("XDG_STATE_HOME", HOME / ".local/state")) / "pr-owner-nudger/profiles"
POLICY = Path(os.environ.get("CODEX_HOME", HOME / ".codex")) / "AGENTS.md"
AGY_POLICY = HOME / ".gemini/GEMINI.md"
WRAPPER = """#!/bin/bash
set -eu
end={end}
remaining=$((end - $(date +%s)))
((remaining>0)) || exit 124
exec {timeout} --kill-after=2 "${{remaining}}s" {cli} "$@"
"""
# Env vars the calling coding agent advertises its own model through, most specific first.
# A nudger enrolled without `--model`/`--cli` inherits the caller's model, and derives the CLI
# from that model's family, so the PR owner runs as the same agent that dispatched it.
CALLER_MODEL_ENV = (
    "PR_NUDGER_MODEL",
    "PI_MODEL",
    "CLAUDEWA_MODEL",
    "CLAUDE_MODEL",
    "CODEX_MODEL",
    "AGY_MODEL",
    "GEMINI_MODEL",
)

# Used only when the caller advertises neither a CLI nor a model. agy is the documented
# default, and the fallback names an agy-served model.
AGY_FALLBACK_MODEL = "gemini-4-hydrogen-high"
DEFAULT_ENROLL_HOURS = 8.0

SCOPE = """

## Pilot scope (this profile only)
This dedicated owner session owns only {repo} PR #{number} (branch `{branch}`). The run ends {end_utc} ({end_local}). Work on this host only. Do not merge. Drive the PR to /pr final approval (Stage 5).
When Stage 5 is complete so the nudger stops waking you, set `stage:5-final-approval` as the only `stage:*` label, keep one `## PR Stage` or `## Execution Record` section in the PR body with no active `blocker:` (omit or `blocker: none`), and emit unindented lines (with the exact 40-char head SHA, unquoted):
status: FINAL_READY
candidate: <40-char-sha>
owner: <owner>
next_action: none
Fresh repro required: per evidence-standards § Evidence Sequencing, reproduce the failure on the exact pre-change revision on the real boundary, run the same scenario at the current head, and publish both to the existing evidence store.
Apply the repository PR overlay that /pr loads (the repository's `.claude/pr-overlay.md`, else the operator overlay).
"""


def caller_model(environ=None):
    """Return the caller's own advertised model (first variable set), or "".

    The caller's identity is taken at face value here: the CLI is then derived from this
    model's family, so both halves of the route come from the same declaration instead of
    being picked from different variables on a host that advertises several models.
    """
    environ = os.environ if environ is None else environ
    for name in CALLER_MODEL_ENV:
        value = environ.get(name, "").strip()
        if value:
            return value
    return ""


# Models only the codex CLI can run. Anything not matched here or by the agy family below is
# treated as codex-compatible (the permissive default), so this list encodes the exclusions we
# actually know about rather than an invented allowlist of every codex model.
CLAUDE_MODEL_PREFIXES = ("claude", "opus", "sonnet", "haiku")


def model_family(model):
    """Classify `model` as "agy", "claude" or "codex".

    `agy` serves gemini-*. Claude identifiers are their own family because neither enrolled CLI
    can run them here: agy is gemini-only and codex exec --model rejects a Claude name. Treating
    "not gemini" as "codex" is what let `--cli codex` inherit `claude-opus-5-5` and enrol an
    owner whose CLI would fail at bootstrap.
    """
    name = model.strip().lower()
    if name.startswith("gemini"):
        return "agy"
    if name.startswith(CLAUDE_MODEL_PREFIXES):
        return "claude"
    return "codex"


def cli_for_model(model):
    """Which enrolled CLI serves `model`? "" when no enrolled CLI can run it."""
    family = model_family(model)
    return "" if family == "claude" else family


def family_matches(model, cli):
    """Does `model` belong to the family `cli` serves?"""
    return cli_for_model(model) == cli


def resolve_route(args, environ=None):
    """Resolve the (cli, model) pair an enrollment will use.

    Precedence: an explicit flag wins; anything unstated is inherited from the caller.
      - `--cli` and `--model` both given: used as-is.
      - `--cli` only: model comes from the caller when it suits that CLI, else the CLI's own
        fallback (agy: AGY_FALLBACK_MODEL; codex: refuse, since it has no safe default).
      - `--model` only: CLI is derived from that model's family (unsupported models return "", "").
      - neither: the caller's model decides both; unsupported or missing caller models fall
        back to agy + AGY_FALLBACK_MODEL.
    """
    environ = os.environ if environ is None else environ
    explicit_cli = getattr(args, "cli", None)
    explicit_model = getattr(args, "model", None)

    if explicit_model:
        if explicit_cli:
            return explicit_cli, explicit_model
        derived = cli_for_model(explicit_model)
        if derived:
            return derived, explicit_model
        # A model no enrolled CLI can run, given without --cli, has no valid route.
        return "", ""

    inherited = caller_model(environ)
    if explicit_cli:
        if inherited and family_matches(inherited, explicit_cli):
            return explicit_cli, inherited
        return explicit_cli, (AGY_FALLBACK_MODEL if explicit_cli == "agy" else "")

    if inherited:
        derived = cli_for_model(inherited)
        if derived:
            return derived, inherited
        # e.g. CLAUDE_MODEL on a host with no agent-specific var: no enrolled CLI runs it, so
        # fall back rather than hand agy or codex a model it will reject at bootstrap.
        return "agy", AGY_FALLBACK_MODEL
    return "agy", AGY_FALLBACK_MODEL


def load(path):
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"enabled": False, "targets": []}
    except (OSError, ValueError) as exc:
        raise ValueError("round configuration must be readable UTF-8 JSON") from exc
    if not isinstance(config, dict):
        raise ValueError("invalid round configuration: expected an object")
    targets = config.get("targets", [])
    if not isinstance(targets, list) or any(
        not isinstance(item, dict)
        or not isinstance(item.get("repo"), str)
        or not item["repo"].strip()
        or type(item.get("number")) is not int
        or item["number"] <= 0
        for item in targets
    ):
        raise ValueError("invalid round configuration: expected named positive PR targets")
    return config


def save(path, config):
    save_config(path, config)


def target(config, repo, number):
    for item in config.setdefault("targets", []):
        if (item["repo"], item["number"]) == (repo, number):
            return item
    item = {"repo": repo, "number": number, "observe_only": True}
    config["targets"].append(item)
    return item


def enroll(args):
    cwd = Path(args.cwd).resolve(strict=True)
    head_repo, branch, _ = checkout(cwd)
    cli, model = resolve_route(args)
    if not model or not cli:
        if args.model:
            sys.exit(
                f"enroll: model {args.model!r} has no supported enrolled CLI; "
                "pass --cli explicitly to override"
            )
        sys.exit(f"enroll needs --model, or a caller that advertises a {cli}-family model "
                 f"via {'/'.join(CALLER_MODEL_ENV)} (codex has no safe default)")
    end = int(time.time() + args.hours * 3600)
    profile = (args.profiles_dir / f"{args.repo.replace('/', '__')}-{args.pr}").resolve()
    profile.mkdir(parents=True, exist_ok=True)
    if cli == "codex":
        auth = profile / "auth.json"
        if not (auth.is_symlink() or auth.exists()):
            auth.symlink_to(Path(os.environ.get("CODEX_HOME", HOME / ".codex")) / "auth.json")
    if args.policy is not None:
        policy_text = args.policy.read_text().rstrip()
    elif cli == "agy":
        policy_text = AGY_POLICY.read_text().rstrip() if AGY_POLICY.is_file() else ""
    else:
        policy_text = POLICY.read_text().rstrip()
    stamp = datetime.fromtimestamp(end, timezone.utc)
    scope = SCOPE.format(repo=args.repo, number=args.pr, branch=branch,
                         end_utc=stamp.strftime("%Y-%m-%dT%H:%MZ"),
                         end_local=stamp.astimezone().strftime("%-I:%M %p %Z"))
    extra = Path(args.scope_file).read_text() if args.scope_file else ""
    (profile / "scope.md").write_text(scope.lstrip() + extra)
    agents_body = (policy_text + scope + extra) if policy_text else (scope.lstrip() + extra)
    (profile / "AGENTS.md").write_text(agents_body)
    timeout = shutil.which("timeout") or shutil.which("gtimeout")
    cli_bin = args.cli_bin or (args.codex if cli == "codex" else None) or shutil.which(cli)
    if not timeout or not cli_bin:
        sys.exit(f"enroll needs `timeout` (coreutils) and the {cli} CLI on PATH")
    # A new path per enrollment makes the nudger retire the old session (enrollment_changed).
    wrapper = profile / f"{cli}-deadline-{end}"
    wrapper.write_text(WRAPPER.format(end=end, timeout=timeout, cli=shlex.quote(cli_bin)))
    wrapper.chmod(0o755)
    with config_lock(args.config):
        config = load(args.config)
        item = target(config, args.repo, args.pr)
        item["observe_only"] = False
        enrollment = {
            "host": socket.gethostname(), "cwd": str(cwd), "head_repo": head_repo, "branch": branch,
            "cli": cli, "cli_bin": str(wrapper), "profile_dir": str(profile), "model": model,
            "managed_exclusive": True, "launch_authorized": True,
        }
        if cli == "codex":
            enrollment["resume_sandbox"] = "danger-full-access"
        if args.headless_only:
            enrollment["headless_only"] = True
        item["enrollment"] = enrollment
        save(args.config, config)
    print(f"enrolled {args.repo}#{args.pr} ({cli}) on {branch} until {stamp.astimezone():%-I:%M %p %Z}")
    if not config.get("enabled"):
        print("note: the config has enabled=false, so ticks will not dispatch until you enable it")


def retire(args):
    with config_lock(args.config):
        config = load(args.config)
        if not any((t["repo"], t["number"]) == (args.repo, args.pr) for t in config.get("targets", [])):
            sys.exit(f"{args.repo}#{args.pr} is not a target in {args.config}")
        target(config, args.repo, args.pr)["observe_only"] = True
        save(args.config, config)
    print(f"{args.repo}#{args.pr} is observe-only")


def retry_now(args):
    state_dir = load(args.config).get("state_dir")
    state = Path(state_dir).expanduser() / "receipts.sqlite3" if state_dir else None
    if state and state.is_file():
        with sqlite3.connect(state) as db:
            db.execute("UPDATE target SET next_due=? WHERE repo=? AND number=?",
                       (time.time(), args.repo, args.pr))
    elif not args.kick:
        sys.exit("retry-now needs the config's state_dir with a receipts.sqlite3 from an earlier tick")
    if args.kick:
        label, service = lane_targets(args.name)
        uid = os.getuid()
        command = (["launchctl", "kickstart", f"gui/{uid}/{label}"]
                   if sys.platform == "darwin" else ["systemctl", "--user", "start", service])
        subprocess.run(command, check=True, timeout=30)
    print(f"{args.repo}#{args.pr} is due now")


def _table_columns(db, table):
    if db is None:
        return set()
    return {row[1] for row in db.execute(f"PRAGMA table_info({table})").fetchall()}


def _deadline_epoch(enrollment):
    """Extract unix-epoch deadline >= 1_000_000_000 (epoch-seconds guard) from wrapper path, else None."""
    if not isinstance(enrollment, dict):
        return None
    match = re.search(r"-deadline-(\d+)$", str(enrollment.get("cli_bin", "")))
    if not match:
        return None
    deadline = int(match.group(1))
    return deadline if deadline >= 1_000_000_000 else None


def _enrollment_restarted(item, repo, number, db, now, ttl_seconds):
    if item.get("observe_only"):
        return False
    enrollment = item.get("enrollment")
    if not isinstance(enrollment, dict):
        return False
    deadline = _deadline_epoch(enrollment)
    if deadline is not None:
        return deadline > now or now - deadline < ttl_seconds
    if db is None:
        return False
    if "owner" in _table_columns(db, "delivery"):
        row = db.execute("SELECT owner FROM delivery WHERE repo=? AND number=?", (repo, number)).fetchone()
        if row and row[0]:
            try:
                if _enrollment_fields_changed(json.loads(row[0]), enrollment):
                    return True
            except (TypeError, ValueError):
                pass
    if "owner" in _table_columns(db, "binding"):
        binding_cols = _table_columns(db, "binding")
        if {"cwd", "branch"} <= binding_cols and enrollment.get("cwd") and enrollment.get("branch"):
            rows = db.execute(
                "SELECT owner FROM binding WHERE cwd=? AND repo=? AND number=? AND branch=?",
                (enrollment["cwd"], repo, number, enrollment["branch"]),
            ).fetchall()
        else:
            rows = db.execute("SELECT owner FROM binding WHERE repo=? AND number=?", (repo, number)).fetchall()
        for (raw_owner,) in rows:
            if not raw_owner:
                continue
            try:
                if _enrollment_fields_changed(json.loads(raw_owner), enrollment):
                    return True
            except (TypeError, ValueError):
                pass
    return False


def _prune_reason_for_target(item, repo, number, db, now, ttl_seconds, closed_grace_seconds, *, dry_run=False):
    try:
        pr = github(Path.cwd(), f"repos/{repo}/pulls/{number}", inspection=True)
    except CHECK_ERRORS:
        print(f"warning: skipping {repo}#{number}: GitHub verification unavailable", file=sys.stderr)
        return None
    status_name = pr_status(pr)
    if status_name == "closed":
        if closed_grace_seconds == 0:
            return "closed"
        cols = _table_columns(db, "target")
        closed_at = None
        if "closed_at" in cols:
            row = db.execute("SELECT closed_at FROM target WHERE repo=? AND number=?", (repo, number)).fetchone()
            closed_at = row[0] if row else None
            if closed_at is None and not dry_run:
                if "next_action" in cols:
                    db.execute(
                        "INSERT OR IGNORE INTO target(repo, number, next_action) VALUES (?, ?, 'refresh_pr')",
                        (repo, number),
                    )
                else:
                    db.execute(
                        "INSERT OR IGNORE INTO target(repo, number) VALUES (?, ?)",
                        (repo, number),
                    )
                if "reason" in cols:
                    db.execute(
                        "UPDATE target SET reason='closed', closed_at=? WHERE repo=? AND number=? AND closed_at IS NULL",
                        (now, repo, number),
                    )
                else:
                    db.execute(
                        "UPDATE target SET closed_at=? WHERE repo=? AND number=? AND closed_at IS NULL",
                        (now, repo, number),
                    )
        if closed_at is not None and now - closed_at >= closed_grace_seconds:
            return "closed"
        return None
    if db is not None and not dry_run:
        cols = _table_columns(db, "target")
        if "closed_at" in cols:
            if "reason" in cols:
                db.execute(
                    "UPDATE target SET closed_at=NULL, reason=CASE WHEN reason='closed' THEN NULL ELSE reason END"
                    " WHERE repo=? AND number=? AND (closed_at IS NOT NULL OR reason='closed')",
                    (repo, number),
                )
            else:
                db.execute("UPDATE target SET closed_at=NULL WHERE repo=? AND number=? AND closed_at IS NOT NULL", (repo, number))
    if status_name != "actionable":
        return None
    if _enrollment_restarted(item, repo, number, db, now, ttl_seconds):
        return None

    target_cols = _table_columns(db, "target")
    expired_at = None
    is_expired = False
    target_row = None
    if {"reason", "expired_at"} <= target_cols:
        target_row = db.execute("SELECT reason, expired_at FROM target WHERE repo=? AND number=?", (repo, number)).fetchone()
        if target_row and target_row[0] == "expired":
            is_expired = True
            expired_at = target_row[1]
    elif "reason" in target_cols:
        target_row = db.execute("SELECT reason FROM target WHERE repo=? AND number=?", (repo, number)).fetchone()
        is_expired = bool(target_row and target_row[0] == "expired")

    # Authoritative target.reason!='expired' (including 'observing'/reopened) must not be
    # overridden by historical delivery expiry rows.
    if (is_expired and expired_at is None) or (target_row is None or "reason" not in target_cols):
        delivery_cols = _table_columns(db, "delivery")
        if {"status", "time"} <= delivery_cols:
            row = db.execute(
                "SELECT status, time FROM delivery WHERE repo=? AND number=?", (repo, number)
            ).fetchone()
            if row and row[0] == "expired":
                is_expired = True
                if expired_at is None:
                    expired_at = row[1]

    if is_expired and expired_at is not None and now - expired_at >= ttl_seconds:
        return "expired"

    if not item.get("observe_only"):
        deadline = _deadline_epoch(item.get("enrollment"))
        if deadline is not None and now - deadline >= ttl_seconds:
            return "expired_deadline"
    return None


def prune(args):
    config = load(args.config)
    overrides = {}
    if args.prune_after_hours is not None:
        overrides["prune_after_hours"] = args.prune_after_hours
    if args.prune_closed_after_hours is not None:
        overrides["prune_closed_after_hours"] = args.prune_closed_after_hours
    merged_cfg = {**config, **overrides}
    try:
        ttl_seconds = prune_hours(merged_cfg, "prune_after_hours", DEFAULT_PRUNE_AFTER_HOURS) * 3600
        closed_grace_seconds = prune_hours(
            merged_cfg, "prune_closed_after_hours", DEFAULT_PRUNE_CLOSED_AFTER_HOURS
        ) * 3600
    except ValueError as exc:
        sys.exit(f"prune: {exc}")

    state_dir = config.get("state_dir", "~/.local/state/pr-owner-nudger")
    state_path = Path(state_dir).expanduser().resolve()
    db_path = state_path / "receipts.sqlite3"
    now = time.time()
    prune_snapshots = {}
    pruned = []
    with ExitStack() as stack:
        use_db = db_path.is_file() or (not args.dry_run and closed_grace_seconds > 0 and bool(config.get("targets")))
        if not args.dry_run and use_db:
            state_path.mkdir(mode=0o700, parents=True, exist_ok=True)
            lock = stack.enter_context((state_path / "tick.lock").open("a"))
            fcntl.flock(lock, fcntl.LOCK_EX)
        db = stack.enter_context(closing(sqlite3.connect(db_path, isolation_level=None))) if use_db else None
        if db is not None and not args.dry_run:
            Intake(db, state_path, now).prepare([])
        for item in config.get("targets", []):
            repo, number = repo_slug(item["repo"]), item["number"]
            reason = _prune_reason_for_target(
                item, repo, number, db, now, ttl_seconds, closed_grace_seconds, dry_run=args.dry_run
            )
            if reason:
                prune_snapshots[repo, number] = item
                pruned.append((repo, number, reason))
        if pruned and not args.dry_run:
            actually_pruned = prune_config_targets(args.config, prune_snapshots, db)
            pruned = [entry for entry in pruned if entry[:2] in actually_pruned]

    if not pruned:
        print("no targets to prune")
        return
    verb = "would prune" if args.dry_run else "pruned"
    for repo, number, reason in pruned:
        print(f"{verb} {repo}#{number} ({reason})")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=None,
                        help="defaults to the config the installed launchd scheduler reads")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("enroll", "retire", "retry-now"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--repo", required=True)
        cmd.add_argument("--pr", type=int, required=True)
        if name == "enroll":
            cmd.add_argument("--cwd", required=True, help="dedicated worktree on the PR's head branch")
            cmd.add_argument("--cli", choices=("codex", "agy"),
                             help="enrolled CLI; defaults to the calling agent's model family "
                                  "(gemini-* -> agy; claude*/opus*/sonnet*/haiku* have no "
                                  "enrolled CLI and fall back to agy + default model when "
                                  "inherited; other models -> codex)")
            cmd.add_argument("--model",
                             help="model for the enrolled CLI; defaults to the calling agent's "
                                  f"model from {'/'.join(CALLER_MODEL_ENV)}")
            cmd.add_argument("--hours", type=float, default=DEFAULT_ENROLL_HOURS,
                             help="owner execution window in hours (default: %(default)g)")
            cmd.add_argument("--scope-file", help="per-PR scope and proof lines appended to the profile")
            cmd.add_argument("--policy", type=Path)
            cmd.add_argument("--profiles-dir", type=Path, default=PROFILES)
            cmd.add_argument("--cli-bin", help="path to the enrolled CLI executable")
            cmd.add_argument("--codex")
            cmd.add_argument("--headless-only", action="store_true",
                             help="enroll for a headless host without cmux")
        if name == "retry-now":
            cmd.add_argument("--kick", action="store_true", help="also start a tick now")
            cmd.add_argument("--name", default=DEFAULT_NAME,
                             help="unit/label name of the nudger lane to kick")
    prune_cmd = sub.add_parser("prune", help="remove closed/merged and expired targets from config")
    prune_cmd.add_argument("--dry-run", action="store_true", help="report targets without modifying files")
    prune_cmd.add_argument("--prune-after-hours", type=float,
                           help="hours after expiry before pruning (default: config or 24)")
    prune_cmd.add_argument("--prune-closed-after-hours", type=float,
                           help="hours after close/merge before pruning (default: config or 0)")
    args = parser.parse_args(argv)
    if args.command == "retry-now":
        try:
            lane_targets(args.name)
        except ValueError as exc:
            parser.error(str(exc))
    if args.config is None:
        if args.command == "retry-now" and args.name != DEFAULT_NAME:
            # Another lane has its own config and state; the shared default would mark the
            # wrong lane's receipt due.
            args.config = default_config(lane_plist(args.name), fallback=None)
            if args.config is None:
                parser.error(f"retry-now --name {args.name} needs --config: no installed "
                             f"launchd job for that lane names one")
        else:
            args.config = default_config()
    try:
        {"enroll": enroll, "retire": retire, "retry-now": retry_now, "prune": prune}[args.command](args)
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
