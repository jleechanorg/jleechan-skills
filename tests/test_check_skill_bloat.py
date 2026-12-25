"""Unit tests for scripts/check_skill_bloat.py."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "check_skill_bloat.py"
DEFAULT_BASELINE = REPO_ROOT / "tests" / "fixtures" / "skill_bloat_baseline.json"


def _write_skill(root: Path, rel_path: str, line_count: int) -> Path:
    path = root / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(f"line {i}" for i in range(1, line_count + 1)) + "\n", encoding="utf-8")
    return path


def _write_baseline(path: Path, entries: dict[str, int]) -> Path:
    path.write_text(json.dumps(entries, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def _run_check(root: Path, baseline: Path, max_lines: int = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--root",
            str(root),
            "--baseline",
            str(baseline),
            "--max-lines",
            str(max_lines),
        ],
        capture_output=True,
        text=True,
        check=False,
    )


class TestCheckSkillBloat(unittest.TestCase):
    def test_within_limit_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_skill(root, ".claude/skills/ok/SKILL.md", 300)
            _write_skill(root, "plugins/demo/skills/small/SKILL.md", 50)
            baseline = _write_baseline(root / "baseline.json", {})

            result = _run_check(root, baseline)

            self.assertEqual(result.returncode, 0, msg=result.stdout + result.stderr)

    def test_new_offender_over_limit_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_skill(root, ".claude/skills/new-big/SKILL.md", 301)
            baseline = _write_baseline(root / "baseline.json", {})

            result = _run_check(root, baseline)

            self.assertEqual(result.returncode, 1, msg=result.stdout + result.stderr)
            self.assertIn(".claude/skills/new-big/SKILL.md", result.stdout)
            self.assertIn("301", result.stdout)

    def test_grandfathered_file_at_baseline_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rel = ".claude/skills/legacy/SKILL.md"
            _write_skill(root, rel, 420)
            baseline = _write_baseline(root / "baseline.json", {rel: 420})

            result = _run_check(root, baseline)

            self.assertEqual(result.returncode, 0, msg=result.stdout + result.stderr)

    def test_grandfathered_file_growing_over_baseline_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rel = "plugins/demo/skills/legacy/SKILL.md"
            _write_skill(root, rel, 421)
            baseline = _write_baseline(root / "baseline.json", {rel: 420})

            result = _run_check(root, baseline)

            self.assertEqual(result.returncode, 1, msg=result.stdout + result.stderr)
            self.assertIn(rel, result.stdout)
            self.assertIn("420", result.stdout)
            self.assertIn("421", result.stdout)

    def test_grandfathered_file_shrinking_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rel = ".claude/skills/shrinking/SKILL.md"
            _write_skill(root, rel, 350)
            baseline = _write_baseline(root / "baseline.json", {rel: 400})

            result = _run_check(root, baseline)

            self.assertEqual(result.returncode, 0, msg=result.stdout + result.stderr)

    def test_repo_baseline_passes_and_matches_30_files(self) -> None:
        data = json.loads(DEFAULT_BASELINE.read_text(encoding="utf-8"))
        self.assertEqual(len(data), 30)

        result = _run_check(REPO_ROOT, DEFAULT_BASELINE)

        self.assertEqual(result.returncode, 0, msg=result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
