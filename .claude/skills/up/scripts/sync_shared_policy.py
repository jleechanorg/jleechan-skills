#!/usr/bin/env python3
"""Sync shared policy projections and count the standard /up layout."""

import argparse
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import sys
import tempfile

import yaml

OWNER = ".claude/SHARED.md"
CODEX = ".codex/AGENTS.md"
GEMINI = ".gemini/GEMINI.md"
MINIMAL = ".codex/codexa/AGENTS.md"
BEGIN = "<!-- BEGIN SHARED: ~/.claude/SHARED.md -->"
END = "<!-- END SHARED: ~/.claude/SHARED.md -->"
CURSOR = ".cursor/rules/shared-policy.mdc"
OPEN_CODE = ".config/opencode/AGENTS.md"
POINTER = "Read and apply ~/.claude/SHARED.md (SHA256: {digest})."
CURSOR_HEADER = "---\nalwaysApply: true\n---\n"


def pointer_project(original, digest, cursor=False):
    line = POINTER.format(digest=digest)
    pattern = re.escape(POINTER).replace(re.escape("{digest}"), "[0-9a-f]{64}")
    if cursor:
        if original is not None and not re.fullmatch(re.escape(CURSOR_HEADER) + pattern + r"\n", original):
            raise ValueError("unexpected content in Cursor shared-policy.mdc")
        return CURSOR_HEADER + line + "\n"
    text = original or ""
    updated, matches = re.subn("^" + pattern + r"(?=\r?$)", line, text, flags=re.MULTILINE)
    if matches > 1 or matches != text.count("Read and apply ~/.claude/SHARED.md (SHA256:"):
        raise ValueError("ambiguous Hermes shared-policy pointer")
    if matches:
        return updated
    return text + ("" if not text or text.endswith("\n") else "\n") + line + "\n"


def project(original, shared):
    # Global AGENTS.md:46, preserve local instructions outside one managed block.
    lines = original.splitlines(keepends=True)
    markers = [i for i, line in enumerate(lines) if line.rstrip("\r\n") in (BEGIN, END)]
    if len(markers) != 2 or original.count(BEGIN) != 1 or original.count(END) != 1:
        raise ValueError("expected one standalone pair of shared policy markers")
    start, stop = markers
    if not lines[start].startswith(BEGIN) or any(line.lstrip().startswith(("```", "~~~")) for line in lines[:start]):
        raise ValueError("ambiguous shared block, inspect the adapter manually")
    return "".join(lines[:start + 1]) + shared.rstrip() + "\n" + "".join(lines[stop:])


def rule_texts(directory, key=None, value=None, skip=None):
    # A partial scan cannot establish the combined budget (/up SKILL.md:105).
    def fail(error):
        raise error

    try:
        directory.stat()
    except FileNotFoundError:
        return
    for root, _, files in os.walk(directory, onerror=fail):
        for name in files:
            if not name.endswith((".md", ".mdc") if key else ".md"):
                continue
            path = Path(root) / name
            if path == skip:
                continue
            text = path.read_bytes().decode()
            if key is None:
                yield text
                continue
            front, end, _ = text.replace("\r\n", "\n").partition("\n---")
            metadata = yaml.safe_load(front) if end and front.startswith("---\n") else None
            if isinstance(metadata, dict) and metadata.get(key) == value:
                yield text


def audit(home, apply=False):
    home = home.resolve()
    shared = (home / OWNER).read_bytes().decode()
    if not shared.strip() or BEGIN in shared or END in shared:
        raise ValueError("expected nonempty, unmarked shared policy")
    originals, updates, totals, errors = {}, {}, {}, []
    digest = hashlib.sha256(shared.encode()).hexdigest()

    def count(name, files, imported=0):
        totals[name] = sum(len(text.splitlines()) for text in files) - imported
        if totals[name] >= 200:  # Shared global policy, combined startup Markdown.
            errors.append(f"{name} reaches the 200-line limit")

    cursor = home / CURSOR
    opencode = home / OPEN_CODE
    hermes = home / ".hermes"
    guide = hermes / "AGENTS.md"
    workspace = hermes / "workspace/AGENTS.md"
    targets = [home / CODEX, home / GEMINI]
    if cursor.parent.parent.is_dir():
        targets.append(cursor)
    if hermes.is_dir():
        if guide.is_symlink():
            if guide.resolve() != workspace:
                raise ValueError("unexpected Hermes AGENTS link")
            guide = workspace
        elif not guide.exists() and workspace.parent.is_dir():
            guide = workspace
        targets.append(guide)
        if guide != workspace and (workspace.exists() or workspace.is_symlink()):
            targets.append(workspace)
    if opencode.parent.is_dir():
        targets.append(opencode)

    for path in targets:
        if path.is_symlink() or path.resolve() != path or (path.exists() and not path.is_file()):
            raise ValueError(f"expected regular guide: {path}")
        original = path.read_bytes().decode() if path.exists() else None
        if path in (cursor, guide, workspace):
            updated = pointer_project(original, digest, cursor=path == cursor)
        else:
            if original is None and path != opencode:
                raise ValueError(f"missing guide: {path}")
            text = original or ""
            if path == opencode and BEGIN not in text and END not in text:
                if text and not text.endswith("\n"):
                    text += "\n"
                text += f"{BEGIN}\n{END}\n"
            updated = project(text, shared)
        if len(updated.splitlines()) >= 200:
            errors.append(f"generated guide reaches 200 lines: {path.name}")
        if original != updated:
            originals[path] = original
            updates[path] = updated

    # ponytail: count the standard installed files. Custom loaders are audited separately.
    def read(path):
        return updates[path] if apply and path in updates else path.read_bytes().decode()

    adapter = read(home / ".claude/CLAUDE.md")
    if adapter.splitlines().count("@~/.claude/SHARED.md") != 1:
        errors.append("expected one Claude shared policy import")
    count("Claude", [shared, adapter, *rule_texts(home / ".claude/rules")], imported=1)
    override = home / ".codex/AGENTS.override.md"
    selected = read(override) if override.exists() or override.is_symlink() else ""
    count("Main Codex", [selected if selected.strip() else read(home / CODEX)])
    isolated = home / MINIMAL
    if isolated.parent.is_dir():
        text = read(isolated)
        count("codexa", [text])
        reference = Path(__file__).resolve().parents[1] / "references/codexa.md"
        config = isolated.with_name("config.toml")
        blank = not text and config.is_symlink() and config.resolve(strict=True) == home / ".codex/config.toml"
        if isolated.is_symlink() or isolated.with_name(override.name).exists() or not (blank or text == reference.read_text(encoding="utf-8")):
            errors.append("review isolated codexa profile separately")

    gemini = [read(home / GEMINI), *rule_texts(home / ".gemini/config/rules", "trigger", "always_on")]
    count("Gemini and AGY", gemini)
    if any(len(text.encode()) >= 24000 for text in gemini):
        errors.append("Gemini policy reaches its 24,000-byte limit")
    pi = home / ".pi/agent/AGENTS.md"
    if not pi.is_symlink() or pi.resolve(strict=True) != home / OWNER:
        errors.append("expected Pi link to shared policy")
    else:
        count("Pi", [shared])
    skip = cursor if apply and cursor in updates else None
    rules = list(rule_texts(cursor.parent, "alwaysApply", True, skip=skip))
    if skip:
        rules.append(updates[cursor])
    count("Cursor", rules)
    if hermes.is_dir():
        files = [hermes / "SOUL.md", hermes / "AGENTS.md", workspace,
                 workspace.parent / "USER.md", workspace.parent / "SOUL.md"]
        unique = {p.resolve() for p in files}
        count("Hermes", [read(p) for p in unique if p.exists() or (apply and p in updates)])
    if opencode.is_file() or (apply and opencode in updates):
        count("OpenCode", [read(opencode)])

    if updates and not apply:
        errors.extend(f"stale block: {path.relative_to(home)}" for path in updates)
    if apply and updates and not errors:
        backup = home / ".local/state/up-backups"
        backup.mkdir(parents=True, exist_ok=True)
        saved = Path(tempfile.mkdtemp(dir=backup))
        for path in updates:
            if originals[path] is not None:
                name = path.name if path in (home / CODEX, home / GEMINI) else "__".join(path.relative_to(home).parts)
                shutil.copy2(path, saved / name)
        print(f"Backups: {saved}", file=sys.stderr)
        for path, text in updates.items():
            if path.resolve() != path:
                raise ValueError(f"guide path changed during sync: {path}")
            path.parent.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(dir=path.parent) as work:
                staged = Path(work) / path.name
                staged.write_bytes(text.encode())
                if path.exists():
                    shutil.copymode(path, staged)
                # Global AGENTS.md:46, preserve edits made after the preflight.
                if (path.is_symlink() or path.resolve() != path
                        or (path.read_bytes().decode() if path.exists() else None) != originals[path]):
                    raise ValueError(f"guide changed during sync: {path}")
                staged.replace(path)
    return {"lines": totals, "shared_sha256": digest, "errors": errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="report without writing")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = audit(Path.home(), apply=not args.check)
    print(json.dumps(report, indent=2) if args.json else report["lines"])
    if not args.json and report["errors"]:
        print("\n".join(report["errors"]), file=sys.stderr)
    return int(bool(report["errors"]))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, yaml.YAMLError) as exc:
        sys.exit(str(exc))
