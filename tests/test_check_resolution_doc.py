"""Checker accepts a normal Markdown conflict record and still rejects gaps."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".claude/skills/resolving-merge-conflicts/scripts/check_resolution_doc.sh"
ENV = os.environ.copy()
ENV.update({
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
})
GOOD = """# Merge resolution: side

## `src/app.txt`
- Hunk group 1: **Kept both** — union.

## Tests
- Before: `true` → pass
- After: `true` → pass
"""


class CheckResolutionDocTests(unittest.TestCase):
    def make_repo(self, files):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name)

        def git(*args, check=True):
            result = subprocess.run(
                ["git", "-C", repo, *args],
                text=True,
                capture_output=True,
                env=ENV,
            )
            if check and result.returncode != 0:
                raise AssertionError(result.stderr)
            return result

        git("init", "-b", "main")
        (repo / "src").mkdir()
        (repo / "src" / "app.txt").write_text("base\n")
        git("add", "src/app.txt")
        git("commit", "-m", "init")
        base = git("rev-parse", "HEAD").stdout.strip()
        git("checkout", "-b", "side")
        (repo / "src" / "app.txt").write_text("side\n")
        git("add", "src/app.txt")
        git("commit", "-m", "side")
        git("checkout", "main")
        (repo / "src" / "app.txt").write_text("main\n")
        git("add", "src/app.txt")
        git("commit", "-m", "main")
        merged = git("merge", "--no-commit", "side", check=False)
        self.assertNotEqual(merged.returncode, 0)
        (repo / "src" / "app.txt").write_text("both\n")
        doc_dir = repo / "docs" / "conflicts"
        doc_dir.mkdir(parents=True)
        for name, body in files:
            (doc_dir / name).write_text(body)
        git("add", "-A")
        git("commit", "-m", "merge")
        return repo, base

    def check(self, repo, base):
        return subprocess.run(
            ["bash", str(SCRIPT), base, "docs/conflicts"],
            cwd=repo,
            text=True,
            capture_output=True,
            env=ENV,
        )

    def test_normal_markdown_record_is_accepted(self):
        repo, base = self.make_repo([
            ("2026-11-04-merge.md", GOOD + ("pad\n" * 20000)),
            ("notes.txt", "not a resolution record\n"),
        ])
        result = self.check(repo, base)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("OK:", result.stdout)

    def test_non_markdown_missing_heading_and_markers_are_rejected(self):
        cases = [
            ([("notes.txt", GOOD)], "no resolution doc"),
            ([("2026-11-04-merge.md", GOOD.replace("## `src/app.txt`", "## `other.txt`"))], "no heading"),
            ([("2026-11-04-merge.md", GOOD.replace("**Kept both**", "**Merged**").replace("- Before:", "- Earlier:").replace("- After:", "- Later:"))], "missing required element"),
        ]
        for files, expected in cases:
            with self.subTest(expected=expected):
                repo, base = self.make_repo(files)
                result = self.check(repo, base)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(expected, result.stderr)
