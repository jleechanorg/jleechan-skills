"""Exercise /up in disposable homes without touching installed profiles."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

UP = Path(__file__).resolve().parents[1] / ".claude/skills/up"
SCRIPT = UP / "scripts/sync_shared_policy.py"


class SharedPolicyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.owner = self.write(".claude/SHARED.md", "shared\n")
        self.write(".claude/CLAUDE.md", "@~/.claude/SHARED.md\nadapter\n")
        (self.home / ".pi/agent").mkdir(parents=True)
        (self.home / ".pi/agent/AGENTS.md").symlink_to(self.owner)
        block = "<!-- BEGIN SHARED: ~/.claude/SHARED.md -->\nold\n<!-- END SHARED: ~/.claude/SHARED.md -->\n"
        self.codex = self.write(".codex/AGENTS.md", block + "local\n")
        self.gemini = self.write(".gemini/GEMINI.md", "local\n" + block)
        self.profile = self.write(".codex/codexa/AGENTS.md", (UP / "references/codexa.md").read_text())

    def write(self, name, text):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def run_sync(self, *args, status=0):
        result = subprocess.run([sys.executable, str(SCRIPT), "--json", *args],
                                env=dict(os.environ, HOME=str(self.home)), text=True, capture_output=True)
        self.assertEqual(result.returncode, status, result.stderr + result.stdout)
        return json.loads(result.stdout) if result.stdout else None

    def test_backups_and_idempotence(self):
        before = {path: path.read_bytes() for path in (self.codex, self.gemini)}
        minimal = self.profile.read_bytes()
        self.run_sync("--check", status=1)
        self.assertFalse((self.home / ".local").exists())
        self.run_sync()
        saved, = (self.home / ".local/state/up-backups").iterdir()
        for path, original in before.items():
            self.assertEqual((saved / path.name).read_bytes(), original)
            self.assertEqual(path.read_bytes(), original.replace(b"old", b"shared"))
        self.run_sync("--check")
        self.run_sync()
        self.assertEqual(list(saved.parent.iterdir()), [saved])
        self.assertEqual(self.profile.read_bytes(), minimal)

    def test_standard_startup_counts(self):
        self.write(".codex/AGENTS.override.md", "override\n")
        self.write(".cursor/rules/global.mdc", "---\nalwaysApply: true\n---\nrule\n")
        self.write(".cursor/rules/manual.mdc", "---\nalwaysApply: false\n---\nmanual\n")
        self.write(".gemini/config/rules/global.md", "---\ntrigger: always_on\n---\nrule\n")
        self.write(".hermes/SOUL.md", "identity\n")
        self.write(".hermes/workspace/USER.md", "user\n")
        self.write(".config/opencode/AGENTS.md", "guide\n")
        totals = self.run_sync()["lines"]
        self.assertEqual(totals, {"Claude": 2, "Main Codex": 1, "codexa": len(self.profile.read_text().splitlines()), "Pi": 1,
                                  "Gemini and AGY": 8, "Cursor": 4, "Hermes": 2, "OpenCode": 1})

    def test_combined_budget_before_writes(self):
        original = self.codex.read_bytes()
        self.write(".claude/rules/extra.md", "x\n" * 198)
        self.run_sync(status=1)
        self.assertEqual(self.codex.read_bytes(), original)
        self.write(".claude/rules/extra.md", "x\n" * 197)
        self.assertEqual(self.run_sync()["lines"]["Claude"], 199)

    def test_invalid_minimal_profile_is_never_repaired_by_sync(self):
        self.profile.write_text("custom\n")
        self.run_sync(status=1)
        self.assertEqual(self.profile.read_text(), "custom\n")

    def test_ambiguous_markers_preserve_both_guides(self):
        self.gemini.write_text("```\n" + self.gemini.read_text() + "```\n")
        original = [path.read_bytes() for path in (self.codex, self.gemini)]
        self.run_sync(status=1)
        self.assertEqual([path.read_bytes() for path in (self.codex, self.gemini)], original)

    @unittest.skipIf(os.geteuid() == 0, "root bypasses directory permissions")
    def test_unreadable_rules_abort_before_writes(self):
        blocked = self.home / ".claude/rules/private"
        blocked.mkdir(parents=True)
        (blocked / "rule.md").write_text("line\n" * 200)
        originals = [path.read_bytes() for path in (self.codex, self.gemini)]
        blocked.chmod(0)
        try:
            self.run_sync(status=1)
            self.assertEqual([path.read_bytes() for path in (self.codex, self.gemini)], originals)
        finally:
            blocked.chmod(0o700)

    def test_source_digest_tracks_exact_bytes(self):
        first = self.run_sync()["shared_sha256"]
        self.owner.write_bytes(b"shared\r\n")
        self.assertNotEqual(self.run_sync()["shared_sha256"], first)
