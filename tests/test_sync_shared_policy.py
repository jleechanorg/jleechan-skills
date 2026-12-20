"""Exercise /up in disposable homes without touching installed profiles."""

import hashlib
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
                                  "Gemini and AGY": 8, "Cursor": 8, "Hermes": 3, "OpenCode": 4})

    def test_all_runtime_guides_sync_and_refresh_without_touching_codexa(self):
        cursor = self.write(".cursor/rules/global.mdc", "---\nalwaysApply: true\n---\nglobal\n")
        hermes_workspace = self.home / ".hermes/workspace"
        hermes_workspace.mkdir(parents=True)
        hermes_root = self.home / ".hermes/AGENTS.md"
        hermes_root.symlink_to("workspace/AGENTS.md")
        hermes_agents = self.write(".hermes/workspace/AGENTS.md", "workspace\n")
        hermes_soul = self.write(".hermes/workspace/SOUL.md", "identity\n")
        self.write(".hermes/SOUL.md", "identity\n")
        opencode = self.write(".config/opencode/AGENTS.md", "local OpenCode guidance\n")
        codexa = self.profile.read_bytes()

        first = self.run_sync()
        digest = hashlib.sha256(self.owner.read_bytes()).hexdigest()
        cursor_shared = self.home / ".cursor/rules/shared-policy.mdc"
        cursor_text = cursor_shared.read_text()
        self.assertIn("alwaysApply: true", cursor_text)
        self.assertIn(digest, cursor_text)
        self.assertIn("global", cursor.read_text())
        self.assertIn(digest, hermes_agents.read_text())
        self.assertEqual(hermes_root.resolve(), hermes_agents.resolve())
        self.assertIn("identity", hermes_soul.read_text())
        opencode_text = opencode.read_text()
        self.assertIn("<!-- BEGIN SHARED: ~/.claude/SHARED.md -->", opencode_text)
        self.assertIn("<!-- END SHARED: ~/.claude/SHARED.md -->", opencode_text)
        self.assertIn("local OpenCode guidance", opencode_text)
        self.assertEqual(self.profile.read_bytes(), codexa)

        self.run_sync("--check")
        second = self.run_sync()
        self.assertEqual(first["lines"], second["lines"])
        self.assertEqual(cursor_shared.read_text().count(digest), 1)
        self.assertEqual(hermes_agents.read_text().count(digest), 1)
        self.assertEqual(opencode.read_text().count("<!-- BEGIN SHARED: ~/.claude/SHARED.md -->"), 1)

        self.owner.write_text("new shared policy\n")
        self.run_sync("--check", status=1)
        self.run_sync()
        new_digest = hashlib.sha256(self.owner.read_bytes()).hexdigest()
        self.assertIn(new_digest, cursor_shared.read_text())
        self.assertIn(new_digest, hermes_agents.read_text())
        self.assertEqual(self.profile.read_bytes(), codexa)

    def test_hermes_dangling_alias_is_repaired_at_workspace_target(self):
        workspace = self.home / ".hermes/workspace"
        workspace.mkdir(parents=True)
        self.write(".hermes/SOUL.md", "identity\n")
        root_guide = self.home / ".hermes/AGENTS.md"
        root_guide.symlink_to("workspace/AGENTS.md")
        result = self.run_sync()
        target = workspace / "AGENTS.md"
        self.assertTrue(target.is_file())
        self.assertEqual(root_guide.resolve(), target.resolve())
        self.assertEqual(result["lines"]["Hermes"], 2)  # SOUL plus one aliased AGENTS file

    def test_configured_homes_without_guides_and_independent_hermes_files(self):
        (self.home / ".cursor").mkdir()
        (self.home / ".config/opencode").mkdir(parents=True)
        workspace = self.write(".hermes/workspace/AGENTS.md", "local\n")
        self.run_sync("--check", status=1)
        self.assertFalse((self.home / ".cursor/rules").exists())
        self.run_sync()
        self.assertTrue((self.home / ".cursor/rules/shared-policy.mdc").is_file())
        self.assertIn(self.owner.read_text(), (self.home / ".config/opencode/AGENTS.md").read_text())
        root = self.write(".hermes/AGENTS.md", "other\n")
        self.owner.write_text("changed\n")
        self.run_sync()
        for path in (root, workspace):
            self.assertIn(hashlib.sha256(self.owner.read_bytes()).hexdigest(), path.read_text())
        self.run_sync("--check")

    def test_cursor_collision_aborts_without_changing_other_guides(self):
        self.write(".cursor/rules/shared-policy.mdc", "manual rule\n")
        original = self.codex.read_bytes()
        self.run_sync(status=1)
        self.assertEqual(self.codex.read_bytes(), original)

    def test_nested_cursor_rules_count_before_creating_a_pointer(self):
        self.write(".cursor/rules/group/rule.md", "---\nalwaysApply: true\n---\n" + "x\n" * 193)
        original = self.codex.read_bytes()
        self.assertEqual(self.run_sync(status=1)["lines"]["Cursor"], 200)
        self.assertEqual(self.codex.read_bytes(), original)

    def test_unexpected_hermes_link_cannot_redirect_writes(self):
        (self.home / ".hermes").mkdir()
        (self.home / ".hermes/AGENTS.md").symlink_to(self.profile)
        original = self.profile.read_bytes()
        self.run_sync(status=1)
        self.assertEqual(self.profile.read_bytes(), original)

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
