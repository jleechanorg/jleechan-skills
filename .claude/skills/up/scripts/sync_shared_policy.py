#!/usr/bin/env python3
"""Sync and validate ~/.claude/SHARED.md across Claude, Codex, Gemini, and Pi."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

HOME = Path.home()
SHARED_PATH = HOME / ".claude" / "SHARED.md"
CLAUDE_PATH = HOME / ".claude" / "CLAUDE.md"
CODEX_PATH = HOME / ".codex" / "AGENTS.md"
GEMINI_PATH = HOME / ".gemini" / "GEMINI.md"
PI_PATH = HOME / ".pi" / "agent" / "AGENTS.md"
CODEX_OVERRIDE_PATH = HOME / ".codex" / "AGENTS.override.md"
CODEXA_PATH = HOME / ".codex" / "codexa" / "AGENTS.md"
GEMINI_RULES_DIR = HOME / ".gemini" / "config" / "rules"
CURSOR_RULES_DIR = HOME / ".cursor" / "rules"
HERMES_DIR = HOME / ".hermes" / "workspace"
OPENCODE_DIR = HOME / ".config" / "opencode"

BEGIN_MARKER = "<!-- BEGIN SHARED: ~/.claude/SHARED.md -->"
END_MARKER = "<!-- END SHARED: ~/.claude/SHARED.md -->"
CLAUDE_INCLUDE = "@~/.claude/SHARED.md"
MAX_LINES = 200  # Strictly < 200 lines


def count_lines(text: str) -> int:
    return len(text.splitlines())


def project(content: str, shared: str) -> str:
    if content.count(BEGIN_MARKER) != 1 or content.count(END_MARKER) != 1:
        raise ValueError("expected exactly one pair of shared-policy markers")
    before, rest = content.split(BEGIN_MARKER)
    if END_MARKER not in rest:
        raise ValueError("reversed shared-policy markers")
    return before + BEGIN_MARKER + "\n" + shared.rstrip() + "\n" + END_MARKER + rest.split(END_MARKER)[1]


def sync() -> None:
    # Stage both projections before writing. Preserve local adapters and existing Pi files.
    shared = SHARED_PATH.read_text(encoding="utf-8")
    if not shared.strip():
        raise ValueError("empty shared policy")
    staged = {}
    for path in (CODEX_PATH, GEMINI_PATH):
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"expected regular file: {path}")
        original = path.read_text(encoding="utf-8")
        updated = project(original, shared)
        if count_lines(updated) >= MAX_LINES or (path == GEMINI_PATH and len(updated.encode()) >= 24000):
            raise ValueError(f"projection over budget: {path}")
        if updated != original:
            staged[path] = updated
    if PI_PATH.is_symlink() or PI_PATH.exists():
        if not PI_PATH.is_symlink() or PI_PATH.resolve() != SHARED_PATH.resolve():
            raise ValueError("reconcile existing Pi guide before syncing")
    else:
        PI_PATH.parent.mkdir(parents=True, exist_ok=True)
        PI_PATH.symlink_to(SHARED_PATH)
    for path, updated in staged.items():
        path.write_text(updated, encoding="utf-8")


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None


def _display_path(path: Path) -> str:
    try:
        return "~/" + path.relative_to(HOME).as_posix()
    except ValueError:
        return path.name


def _file_entry(path: Path, text: str) -> dict:
    return {"path": _display_path(path), "lines": count_lines(text),
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}


def _surface(name: str, files: list[tuple[Path, str]], configured: bool = True) -> dict:
    entries = [_file_entry(path, text) for path, text in files]
    total = sum(entry["lines"] for entry in entries)
    return {"name": name, "configured": configured, "files": entries,
            "effective_lines": total, "max_lines_exclusive": MAX_LINES,
            "within_budget": total < MAX_LINES}


def _always_on_markdown(directory: Path, key: str, value: str) -> list[tuple[Path, str]]:
    result = []
    if directory.is_dir():
        for path in sorted(directory.iterdir()):
            if path.suffix not in {".md", ".mdc"} or not path.is_file():
                continue
            text = _read(path)
            parts = text.split("---", 2) if text is not None else []
            if len(parts) == 3 and re.search(rf"(?m)^{re.escape(key)}:\s*{re.escape(value)}\s*$", parts[1]):
                result.append((path, text))
    return result


def collect_report() -> dict:
    errors: list[str] = []
    surfaces: list[dict] = []
    shared = _read(SHARED_PATH)

    def required(path: Path, runtime: str) -> str | None:
        text = _read(path)
        if text is None:
            errors.append(f"{runtime} startup file missing or unreadable: {_display_path(path)}")
        return text

    if not shared or not shared.strip():
        errors.append("canonical shared policy is missing or unreadable")

    claude = required(CLAUDE_PATH, "Claude")
    if claude is not None and shared is not None:
        imports = sum(line.strip() == CLAUDE_INCLUDE for line in claude.splitlines())
        if imports != 1:
            errors.append("Claude adapter must import ~/.claude/SHARED.md exactly once")
        if "@~/.codex/AGENTS.md" in claude:
            errors.append("Claude adapter references the former Codex policy owner")
        adapter = "\n".join(line for line in claude.splitlines() if line.strip() != CLAUDE_INCLUDE)
        surfaces.append(_surface("Claude", [(SHARED_PATH, shared), (CLAUDE_PATH, adapter)]))

    def projection(path: Path, name: str) -> str | None:
        text = required(path, name)
        if text is not None and shared is not None:
            try:
                if project(text, shared) != text:
                    errors.append(f"{name} shared block differs from SHARED.md")
            except ValueError as exc:
                errors.append(f"{name}: {exc}")
            if count_lines(text) >= MAX_LINES:
                errors.append(f"{name} generated file exceeds the line budget")
        return text

    generated = projection(CODEX_PATH, "Codex")
    override = required(CODEX_OVERRIDE_PATH, "Main Codex") if CODEX_OVERRIDE_PATH.exists() else None
    active = bool(override and override.strip())
    codex = override if active else generated
    if codex is not None:
        surfaces.append(_surface("Main Codex", [(CODEX_OVERRIDE_PATH if active else CODEX_PATH, codex)]))
        if active and "~/.claude/SHARED.md" not in codex:
            errors.append("Main Codex override lacks the shared policy pointer")

    codexa = required(CODEXA_PATH, "codexa") if CODEXA_PATH.parent.is_dir() else None
    if codexa is not None:
        surfaces.append(_surface("codexa", [(CODEXA_PATH, codexa)]))
        if CODEXA_PATH.with_name("AGENTS.override.md").exists() or BEGIN_MARKER in codexa:
            errors.append("isolated codexa profile has an override or a full policy projection")

    gemini = projection(GEMINI_PATH, "Gemini")
    gemini_files = [(GEMINI_PATH, gemini)] if gemini is not None else []
    gemini_files.extend(_always_on_markdown(GEMINI_RULES_DIR, "trigger", "always_on"))
    for path, text in gemini_files:
        if len(text.encode()) >= 24_000:
            errors.append(f"{_display_path(path)} reaches the Gemini byte cap")
    if gemini_files:
        surfaces.append(_surface("Gemini and AGY", gemini_files))

    if PI_PATH.is_symlink() and PI_PATH.resolve() == SHARED_PATH.resolve():
        if shared is not None:
            surfaces.append(_surface("Pi", [(SHARED_PATH, shared)]))
    else:
        pi = required(PI_PATH, "Pi")
        if pi is not None:
            surfaces.append(_surface("Pi", [(PI_PATH, pi)]))
        errors.append("Pi AGENTS.md must point directly to canonical SHARED.md")

    cursor_files = _always_on_markdown(CURSOR_RULES_DIR, "alwaysApply", "true")
    if CURSOR_RULES_DIR.is_dir():
        surfaces.append(_surface("Cursor", cursor_files))
        if not any("~/.claude/SHARED.md" in text for _, text in cursor_files):
            errors.append("Cursor always-apply rules lack an on-demand SHARED.md pointer")

    # Hermes startup reads AGENTS, SOUL, and USER; detailed common rules stay on demand.
    hermes_paths = [HERMES_DIR / name for name in ("AGENTS.md", "SOUL.md", "USER.md")]
    hermes_files = [(path, text) for path in hermes_paths if (text := _read(path)) is not None]
    if hermes_files:
        surfaces.append(_surface("Hermes", hermes_files))
        if not any(p.name == "SOUL.md" and "~/.claude/SHARED.md" in text for p, text in hermes_files):
            errors.append("Hermes startup files lack an on-demand SHARED.md pointer")

    opencode_config = next((p for p in (OPENCODE_DIR / "opencode.json", OPENCODE_DIR / "opencode.jsonc") if p.is_file()), None)
    config = {}
    if opencode_config is not None:
        try:
            config = json.loads(opencode_config.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            errors.append("OpenCode config is unreadable JSON")
    if not isinstance(config, dict):
        errors.append("OpenCode config must be an object")
        config = {}
    configured = config.get("instructions", [])
    if isinstance(configured, str):
        configured = [configured]
    opencode_paths = []
    if not isinstance(configured, list):
        errors.append("invalid OpenCode instruction list")
    else:
        for item in configured:
            if not isinstance(item, str):
                errors.append("OpenCode instruction entry has an unsupported type")
                continue
            candidate = HOME / item[2:] if item.startswith("~/") else Path(item)
            if not candidate.is_absolute() or candidate.name != "AGENTS.md" or candidate.is_symlink():
                errors.append("OpenCode instruction source is unverified; only absolute AGENTS.md files are audited")
                continue
            try:
                candidate.resolve().relative_to(HOME.resolve())
            except (OSError, ValueError):
                errors.append("OpenCode instruction source outside HOME is unverified and was not read")
                continue
            if not candidate.is_file():
                errors.append("configured OpenCode instruction file missing")
            else:
                opencode_paths.append(candidate)
    local_agent = OPENCODE_DIR / "AGENTS.md"
    if local_agent.is_file():
        opencode_paths.append(local_agent)
    home_agent = HOME / "AGENTS.md"
    opencode_paths = list(dict.fromkeys(opencode_paths))
    if opencode_config is not None or local_agent.exists():
        opencode_files = [(p, text) for p in opencode_paths if (text := _read(p)) is not None]
        surfaces.append(_surface("OpenCode", opencode_files, configured=bool(opencode_files)))
        if not opencode_files:
            errors.append("OpenCode is installed but no global startup instructions are configured")
        elif not any("~/.claude/SHARED.md" in text for _, text in opencode_files):
            errors.append("OpenCode startup instructions lack an on-demand SHARED.md pointer")

    # This file is automatically discovered by several CLIs launched from HOME.
    if home_agent.is_file():
        errors.append("home-level AGENTS.md is an ambient startup policy; reconcile it with the runtime owner")

    for surface in surfaces:
        if not surface["within_budget"]:
            errors.append(f"{surface['name']} startup Markdown is {surface['effective_lines']} lines; max is {MAX_LINES - 1}")

    common_codex = None
    if codex is not None:
        runtime_section = "## Codex-only runtime configuration and delegation"
        common_codex = codex.split(runtime_section, 1)[0] if runtime_section in codex else codex
    return {
        "schema": 1,
        "shared_policy": {"lines": count_lines(shared) if shared is not None else None,
                          "sha256": hashlib.sha256(shared.encode()).hexdigest() if shared is not None else None},
        "codexa_policy": {"sha256": hashlib.sha256(codexa.encode()).hexdigest() if codexa is not None else None},
        "main_codex": {
            "override_active": active,
            "common_prefix_sha256": hashlib.sha256(common_codex.encode()).hexdigest() if common_codex is not None else None,
        },
        "surfaces": surfaces, "errors": sorted(set(errors)), "ok": not errors,
    }


def compare_reports(local: dict, peer: dict) -> list[str]:
    errors = []
    if not isinstance(peer, dict) or peer.get("schema") != 1:
        return ["peer report has unsupported schema"]
    for key in ("shared_policy", "codexa_policy"):
        if local.get(key, {}).get("sha256") != peer.get(key, {}).get("sha256"):
            errors.append(f"host drift: {key} differs")
    if local.get("main_codex", {}).get("override_active") != peer.get("main_codex", {}).get("override_active"):
        errors.append("host drift: Main Codex override presence differs")
    if local.get("main_codex", {}).get("common_prefix_sha256") != peer.get("main_codex", {}).get("common_prefix_sha256"):
        errors.append("host drift: Main Codex common policy prefix differs")
    left = {item["name"]: item for item in local.get("surfaces", [])}
    right = {item["name"]: item for item in peer.get("surfaces", [])}
    for name in sorted(set(left) | set(right)):
        if name not in left or name not in right:
            errors.append(f"host drift: {name} configured on one host only")
        elif left[name].get("configured") != right[name].get("configured"):
            errors.append(f"host drift: {name} configured state differs")
        elif left[name].get("within_budget") != right[name].get("within_budget"):
            errors.append(f"host drift: {name} budget state differs")
    errors.extend(f"local: {error}" for error in local.get("errors", []))
    errors.extend(f"peer: {error}" for error in peer.get("errors", []))
    return sorted(set(errors))


def run_check(json_output: bool = False, compare: Path | None = None) -> int:
    report = collect_report()
    if compare is not None:
        try:
            peer = json.loads(compare.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            print(f"FAIL: cannot read peer report: {error}", file=sys.stderr)
            return 1
        errors = compare_reports(report, peer)
        report["comparison"] = {"ok": not errors, "errors": errors}
        if errors:
            report["errors"] = sorted(set(report["errors"] + errors))
            report["ok"] = False
    if json_output:
        print(json.dumps(report, sort_keys=True, indent=2))
    else:
        for surface in report["surfaces"]:
            state = "OK" if surface["within_budget"] else "OVER"
            print(f"{state:4} {surface['name']}: {surface['effective_lines']} / <{MAX_LINES} lines")
            for item in surface["files"]:
                print(f"      {item['lines']:3} {item['path']}")
        for error in report["errors"]:
            print(f"FAIL: {error}", file=sys.stderr)
        if report["ok"]:
            print(f"OK: all detected startup surfaces are below {MAX_LINES} lines")
    return 0 if report["ok"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify sync and <200-line budget without modifying files.",
    )
    parser.add_argument("--json", action="store_true", help="Emit the deterministic audit report.")
    parser.add_argument("--compare", type=Path, help="Compare with another host's --check --json report.")
    args = parser.parse_args()

    if not args.check and (args.json or args.compare):
        parser.error("--json and --compare require --check")
    try:
        if not args.check:
            sync()
        return run_check(args.json, args.compare)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
