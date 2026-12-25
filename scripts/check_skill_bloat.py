#!/usr/bin/env python3
"""Ratchet check preventing SKILL.md files from exceeding 300 lines or growing past baseline."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

DEFAULT_MAX_LINES = 300
DEFAULT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BASELINE = DEFAULT_ROOT / "tests" / "fixtures" / "skill_bloat_baseline.json"
SKILL_GLOBS = (".claude/skills/**/SKILL.md", "plugins/*/skills/**/SKILL.md")


def count_lines(path: Path) -> int:
    return len(path.read_text(encoding="utf-8").splitlines())


def find_skill_files(root: Path) -> list[Path]:
    found: set[Path] = set()
    for pattern in SKILL_GLOBS:
        for path in root.glob(pattern):
            if path.is_file():
                found.add(path)
    return sorted(found, key=lambda p: p.relative_to(root).as_posix())


def load_baseline(path: Path) -> dict[str, int]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not all(
        isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool)
        for k, v in data.items()
    ):
        raise ValueError(f"Baseline must be a JSON object mapping relative paths to int line counts: {path}")
    return data


def build_baseline(root: Path, max_lines: int) -> dict[str, int]:
    entries: dict[str, int] = {}
    for path in find_skill_files(root):
        lines = count_lines(path)
        if lines > max_lines:
            entries[path.relative_to(root).as_posix()] = lines
    return entries


def check_skills(root: Path, baseline: dict[str, int], max_lines: int) -> tuple[int, list[str]]:
    files = find_skill_files(root)
    violations: list[str] = []
    for path in files:
        rel = path.relative_to(root).as_posix()
        lines = count_lines(path)
        if lines <= max_lines:
            continue
        if rel in baseline:
            allowed = baseline[rel]
            if lines > allowed:
                violations.append(f"{rel}: {lines} lines (grew past baseline {allowed})")
        else:
            violations.append(f"{rel}: {lines} lines (new offender > {max_lines})")
    return len(files), violations


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT, help="Repository root to scan")
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE, help="Baseline allowlist JSON path")
    parser.add_argument("--max-lines", type=int, default=DEFAULT_MAX_LINES, help="Max allowed lines for new skills")
    parser.add_argument("--write-baseline", action="store_true", help="Write current >max-lines counts to --baseline")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    root = args.root.resolve()
    baseline_path = args.baseline.resolve()

    if args.write_baseline:
        entries = build_baseline(root, args.max_lines)
        baseline_path.parent.mkdir(parents=True, exist_ok=True)
        baseline_path.write_text(json.dumps(entries, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"Wrote {len(entries)} baseline entries to {baseline_path}")
        return 0

    try:
        baseline = load_baseline(baseline_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Error loading baseline: {exc}", file=sys.stderr)
        return 2

    scanned, violations = check_skills(root, baseline, args.max_lines)
    if violations:
        print(f"FAIL: {len(violations)} SKILL.md bloat violation(s) across {scanned} files:")
        for line in violations:
            print(f"  - {line}")
        return 1

    print(f"OK: {scanned} SKILL.md files checked ({len(baseline)} grandfathered, max {args.max_lines} lines for new files).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
