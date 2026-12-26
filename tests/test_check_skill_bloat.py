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


def _write_skill_text(root: Path, rel_path: str, content: str) -> Path:
    path = root / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _write_baseline(path: Path, entries: dict[str, int]) -> Path:
    path.write_text(json.dumps(entries, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def _run_check(
    root: Path,
    baseline: Path,
    max_lines: int = 300,
    extra_args: list[str] | None = None,
) -> subprocess.CompletedProcess[str]:
    cmd = [
        sys.executable,
        str(SCRIPT),
        "--root",
        str(root),
        "--baseline",
        str(baseline),
        "--max-lines",
        str(max_lines),
    ]
    if extra_args:
        cmd.extend(extra_args)
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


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

    def test_portable_and_shared_globs_are_scanned(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_skill(root, "portable/skills/demo/SKILL.md", 120)
            _write_skill(root, "shared/aliases/demo/SKILL.md", 80)
            baseline = _write_baseline(root / "baseline.json", {})

            result = _run_check(root, baseline)

            self.assertEqual(result.returncode, 0, msg=result.stdout + result.stderr)
            self.assertIn("OK: 2 SKILL.md files checked", result.stdout)

    def test_portable_and_shared_over_limit_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_skill(root, "portable/skills/big/SKILL.md", 301)
            _write_skill(root, "shared/aliases/big/SKILL.md", 305)
            baseline = _write_baseline(root / "baseline.json", {})

            result = _run_check(root, baseline)

            self.assertEqual(result.returncode, 1, msg=result.stdout + result.stderr)
            self.assertIn("portable/skills/big/SKILL.md", result.stdout)
            self.assertIn("shared/aliases/big/SKILL.md", result.stdout)

    def test_warn_missing_model_meta_warns_without_failing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_skill_text(
                root,
                "portable/skills/missing/SKILL.md",
                "---\nname: missing\ndisable-model-invocation: true\n---\n# Missing\n",
            )
            _write_skill_text(
                root,
                "portable/skills/empty-meta/SKILL.md",
                "---\nname: empty-meta\nmodel_version: \"\"\n---\n# Empty\n",
            )
            _write_skill_text(
                root,
                "portable/skills/has-model/SKILL.md",
                "---\nname: has-model\nmodel: claude-opus-4-6\n---\n# Has Model\n",
            )
            _write_skill_text(
                root,
                "shared/aliases/nested-meta/SKILL.md",
                "---\nname: nested-meta\nmetadata:\n  model-version: \"2026-12\"\n---\n# Nested\n",
            )
            baseline = _write_baseline(root / "baseline.json", {})

            result = _run_check(root, baseline, extra_args=["--warn-missing-model-meta"])

            self.assertEqual(result.returncode, 0, msg=result.stdout + result.stderr)
            self.assertIn("WARN: 2 SKILL.md file(s) missing model-version metadata:", result.stderr)
            self.assertIn("portable/skills/missing/SKILL.md", result.stderr)
            self.assertIn("portable/skills/empty-meta/SKILL.md", result.stderr)
            self.assertNotIn("portable/skills/has-model/SKILL.md", result.stderr)
            self.assertNotIn("shared/aliases/nested-meta/SKILL.md", result.stderr)

    def test_warn_missing_model_meta_off_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_skill_text(
                root,
                "portable/skills/missing/SKILL.md",
                "---\nname: missing\n---\n# Missing\n",
            )
            baseline = _write_baseline(root / "baseline.json", {})

            result = _run_check(root, baseline)

            self.assertEqual(result.returncode, 0, msg=result.stdout + result.stderr)
            self.assertEqual(result.stderr, "")

    def test_repo_baseline_passes_and_matches_30_files(self) -> None:
        data = json.loads(DEFAULT_BASELINE.read_text(encoding="utf-8"))
        self.assertEqual(len(data), 30)

        result = _run_check(REPO_ROOT, DEFAULT_BASELINE)

        self.assertEqual(result.returncode, 0, msg=result.stdout + result.stderr)
        self.assertIn("OK: 290 SKILL.md files checked (30 grandfathered", result.stdout)


    def test_model_last_eval_block_and_flow_maps_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_skill_text(
                root,
                "portable/skills/block/SKILL.md",
                (
                    "---\n"
                    "name: block\n"
                    "model_last_eval:\n"
                    "  google: gemini-2.5-pro\n"
                    "  anthropic: claude-sonnet-4-5\n"
                    "  openai: gpt-5\n"
                    "---\n# Block\n"
                ),
            )
            _write_skill_text(
                root,
                "portable/skills/flow/SKILL.md",
                (
                    "---\n"
                    "name: flow\n"
                    "model_last_eval: {google: gemini-2.5-pro, openai: gpt-5}\n"
                    "---\n# Flow\n"
                ),
            )
            _write_skill_text(
                root,
                "shared/aliases/nested-eval/SKILL.md",
                (
                    "---\n"
                    "name: nested-eval\n"
                    "metadata:\n"
                    "  model_last_eval:\n"
                    "    anthropic: claude-sonnet-4-5\n"
                    "---\n# Nested Eval\n"
                ),
            )
            _write_skill_text(
                root,
                "portable/skills/commented-valid/SKILL.md",
                "---\nname: commented-valid\nmodel_version: gemini-2.5-pro # pinned\n---\n# Valid\n",
            )
            baseline = _write_baseline(root / "baseline.json", {})

            result = _run_check(root, baseline, extra_args=["--warn-missing-model-meta"])

            self.assertEqual(result.returncode, 0, msg=result.stdout + result.stderr)
            self.assertEqual(result.stderr, "")

    def test_invalid_model_meta_comment_aliases_secrets_and_unknown_provider_warn_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            invalid_cases = {
                "portable/skills/commented-null/SKILL.md": (
                    "---\nname: commented-null\nmodel_version: null # TODO\n---\n# Null\n"
                ),
                "portable/skills/alias-latest/SKILL.md": (
                    "---\nname: alias-latest\nmodel: latest\n---\n# Latest\n"
                ),
                "portable/skills/alias-default/SKILL.md": (
                    "---\nname: alias-default\nmodel: default\n---\n# Default\n"
                ),
                "portable/skills/alias-auto/SKILL.md": (
                    "---\nname: alias-auto\nmodel: auto\n---\n# Auto\n"
                ),
                "portable/skills/suffix-latest/SKILL.md": (
                    "---\nname: suffix-latest\nmodel_last_eval:\n  openai: gpt-5:latest\n---\n# Suffix\n"
                ),
                "portable/skills/suffix-slash/SKILL.md": (
                    "---\nname: suffix-slash\nmodel_last_eval: {google: google/default}\n---\n# Slash\n"
                ),
                "portable/skills/secret-sk/SKILL.md": (
                    "---\nname: secret-sk\nmodel: sk-example-placeholder\n---\n# Secret\n"
                ),
                "portable/skills/secret-ghp/SKILL.md": (
                    "---\nname: secret-ghp\nmodel: ghp_exampleplaceholder\n---\n# Secret\n"
                ),
                "portable/skills/unknown-provider/SKILL.md": (
                    "---\nname: unknown-provider\nmodel_last_eval:\n  acme: acme-1\n---\n# Unknown\n"
                ),
                "portable/skills/no-frontmatter/SKILL.md": "# No Frontmatter\n",
            }
            for rel, content in invalid_cases.items():
                _write_skill_text(root, rel, content)
            baseline = _write_baseline(root / "baseline.json", {})

            result = _run_check(root, baseline, extra_args=["--warn-missing-model-meta"])

            self.assertEqual(result.returncode, 0, msg=result.stdout + result.stderr)
            self.assertIn(
                f"WARN: {len(invalid_cases)} SKILL.md file(s) missing model-version metadata:",
                result.stderr,
            )
            for rel in invalid_cases:
                self.assertIn(rel, result.stderr)

if __name__ == "__main__":
    unittest.main()
