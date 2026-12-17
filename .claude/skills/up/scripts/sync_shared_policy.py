#!/usr/bin/env python3
"""Sync the two existing shared blocks and count the standard /up layout."""

import argparse
import hashlib
import json
import os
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


def rule_texts(directory, key=None, value=None):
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
            text = (Path(root) / name).read_bytes().decode()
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

    def count(name, files, imported=0):
        totals[name] = sum(len(text.splitlines()) for text in files) - imported
        if totals[name] >= 200:  # Shared global policy, combined startup Markdown.
            errors.append(f"{name} reaches the 200-line limit")

    for path in (home / CODEX, home / GEMINI):
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"expected existing regular guide: {path}")
        original = path.read_bytes().decode()
        updated = project(original, shared)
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
    count("Cursor", rule_texts(home / ".cursor/rules", "alwaysApply", True))
    hermes = home / ".hermes"
    if hermes.is_dir():
        files = [hermes / "SOUL.md", hermes / "AGENTS.md", hermes / "workspace/AGENTS.md", hermes / "workspace/USER.md"]
        identity = hermes / "workspace/SOUL.md"
        if identity.resolve() != (hermes / "SOUL.md").resolve():
            files.append(identity)
        count("Hermes", [read(p) for p in files if p.exists()])
    opencode = home / ".config/opencode/AGENTS.md"
    if opencode.is_file():
        count("OpenCode", [read(opencode)])

    if updates and not apply:
        errors.extend(f"stale block: {path.relative_to(home)}" for path in updates)
    if apply and updates and not errors:
        backup = home / ".local/state/up-backups"
        backup.mkdir(parents=True, exist_ok=True)
        saved = Path(tempfile.mkdtemp(dir=backup))
        for path in updates:
            shutil.copy2(path, saved / path.name)
        print(f"Backups: {saved}", file=sys.stderr)
        for path, text in updates.items():
            with tempfile.TemporaryDirectory(dir=path.parent) as work:
                staged = Path(work) / path.name
                staged.write_bytes(text.encode())
                shutil.copymode(path, staged)
                # Global AGENTS.md:46, preserve edits made after the preflight.
                if path.is_symlink() or path.read_bytes() != originals[path].encode():
                    raise ValueError(f"guide changed during sync: {path}")
                staged.replace(path)
    return {"lines": totals, "shared_sha256": hashlib.sha256(shared.encode()).hexdigest(), "errors": errors}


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
