"""Structural tests for the effective startup-policy audit."""

import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / ".claude/skills/up/scripts/sync_shared_policy.py"
SPEC = importlib.util.spec_from_file_location("sync_shared_policy", SCRIPT)
POLICY = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(POLICY)


class EffectivePolicyReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name)
        self.shared_dir = self.home / ".claude"
        self.shared_dir.mkdir()
        self.minimal = (SCRIPT.parents[1] / "references/codexa.md").read_text()
        self.shared = "shared\n"
        self._write(".claude/SHARED.md", self.shared)
        self._write(".claude/CLAUDE.md", "@~/.claude/SHARED.md\nclaude\n")
        self._write(".codex/AGENTS.md", self._synced(self.shared))
        self._write(".codex/AGENTS.override.md", "~/.claude/SHARED.md\n")
        self._write(".codex/codexa/AGENTS.md", self.minimal)
        self._write(".gemini/GEMINI.md", self._synced(self.shared))
        self._write(".gemini/config/rules/runtime.md", "---\ntrigger: always_on\n---\nruntime\n")
        self._write(".cursor/rules/env-preferences.mdc", "---\nalwaysApply: true\n---\nRead shared policy from ~/.claude/SHARED.md on demand.\ncursor\n")
        self._write(".hermes/workspace/AGENTS.md", "shared source ~/.claude/SHARED.md\n")
        self._write(".hermes/workspace/SOUL.md", "~/.claude/SHARED.md\n")
        (self.home / ".hermes/SOUL.md").symlink_to("workspace/SOUL.md")
        self._write(".hermes/workspace/USER.md", "user\n")
        self._write(".config/opencode/AGENTS.md", "shared source ~/.claude/SHARED.md\n")
        self._write(".config/opencode/opencode.json", "{}\n")
        self.pi = self.home / ".pi/agent/AGENTS.md"
        self.pi.parent.mkdir(parents=True)
        self.pi.symlink_to(self.home / ".claude/SHARED.md")
        self.patches = [
            patch.dict("os.environ", OPENCODE_CONFIG="", OPENCODE_CONFIG_DIR="", OPENCODE_CONFIG_CONTENT=""),
            patch.object(POLICY, "HOME", self.home),
            patch.object(POLICY, "CLAUDE_INCLUDE", "@~/.claude/SHARED.md"),
            patch.object(POLICY, "SHARED_PATH", self.home / ".claude/SHARED.md"),
            patch.object(POLICY, "CLAUDE_PATH", self.home / ".claude/CLAUDE.md"),
            patch.object(POLICY, "CODEX_PATH", self.home / ".codex/AGENTS.md"),
            patch.object(POLICY, "CODEX_OVERRIDE_PATH", self.home / ".codex/AGENTS.override.md"),
            patch.object(POLICY, "CODEXA_PATH", self.home / ".codex/codexa/AGENTS.md"),
            patch.object(POLICY, "GEMINI_PATH", self.home / ".gemini/GEMINI.md"),
            patch.object(POLICY, "GEMINI_RULES_DIR", self.home / ".gemini/config/rules"),
            patch.object(POLICY, "PI_PATH", self.pi),
            patch.object(POLICY, "CURSOR_RULES_DIR", self.home / ".cursor/rules"),
            patch.object(POLICY, "HERMES_DIR", self.home / ".hermes/workspace"),
            patch.object(POLICY, "MANAGED_OPENCODE", self.home / "managed"),
            patch.object(POLICY, "OPENCODE_DIR", self.home / ".config/opencode"),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.temp.cleanup()

    def _write(self, relative, text):
        path = self.home / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    @staticmethod
    def _synced(shared):
        return f"{POLICY.BEGIN_MARKER}\n{shared.rstrip()}\n{POLICY.END_MARKER}\n"

    def test_report_counts_expanded_import_and_runtime_startup_files(self):
        report = POLICY.collect_report()
        self.assertTrue(report["ok"], report["errors"])
        surfaces = {item["name"]: item for item in report["surfaces"]}
        self.assertEqual(surfaces["Claude"]["effective_lines"], 2)
        self.assertEqual(surfaces["Gemini and AGY"]["effective_lines"], 7)
        self.assertEqual(surfaces["Cursor"]["effective_lines"], 5)
        self.assertEqual(surfaces["Hermes"]["effective_lines"], 3)
        self.assertEqual(surfaces["OpenCode"]["effective_lines"], 1)
        self.assertNotIn(str(self.home), str(report))

    def test_broken_pi_link_cannot_pass_by_normalization(self):
        broken = self.home / "broken.md"
        broken.symlink_to(self.shared_dir / "missing/../SHARED.md")
        self.assertFalse(broken.is_file())
        with patch.object(POLICY, "PI_PATH", broken):
            self.assertFalse(POLICY.collect_report()["ok"])
            with self.assertRaisesRegex(ValueError, "Pi"):
                POLICY.sync()

    def test_illustrated_heading_does_not_hide_peer_drift(self):
        heading = "## Codex-only runtime configuration and delegation"
        example = f"~/.claude/SHARED.md\n```md\n{heading}\n```\n"

        def report(common, local):
            POLICY.CODEX_OVERRIDE_PATH.write_text(f"{example}{common}\n{heading}\n{local}\n")
            result = POLICY.collect_report()
            self.assertTrue(result["ok"], result["errors"])
            return result

        first = report("common A", "Mac")
        self.assertEqual(POLICY.compare_reports(first, report("common A", "Linux")), [])
        self.assertIn("host drift: Main Codex common policy prefix differs",
                      POLICY.compare_reports(first, report("common B", "Linux")))

    def test_unreadable_override_cannot_select_generated_fallback(self):
        dangling = self.home / "dangling.md"
        dangling.symlink_to(self.home / "absent")
        for path in (dangling, self.shared_dir):
            with self.subTest(path=path), patch.object(POLICY, "CODEX_OVERRIDE_PATH", path):
                self.assertFalse(POLICY.collect_report()["ok"])

    def test_peer_comparison_ignores_host_adapter_bytes_but_checks_canonical_hashes(self):
        local = POLICY.collect_report()
        peer = POLICY.collect_report()
        main = next(item for item in peer["surfaces"] if item["name"] == "Main Codex")
        main["files"][0]["sha256"] = "host-specific-adapter"
        self.assertEqual(POLICY.compare_reports(local, peer), [])
        peer["codexa_policy"]["sha256"] = "different"
        self.assertTrue(any("codexa_policy" in error for error in POLICY.compare_reports(local, peer)))

    def test_every_effective_surface_must_stay_below_two_hundred_lines(self):
        self._write(".cursor/rules/large.mdc", "---\nalwaysApply: true\n---\n" + "x\n" * 200)
        report = POLICY.collect_report()
        self.assertFalse(report["ok"])
        cursor = next(item for item in report["surfaces"] if item["name"] == "Cursor")
        self.assertFalse(cursor["within_budget"])
        self.assertGreaterEqual(cursor["effective_lines"], POLICY.MAX_LINES)


    def test_boundary_counts_multiple_files_and_unterminated_last_line(self):
        rules = ".cursor/rules/budget.mdc"
        header = "---\nalwaysApply: true\n---\n"
        self._write(rules, header + "line\n" * 191)
        self.assertTrue(POLICY.collect_report()["ok"])
        self._write(rules, header + "line\n" * 191 + "last")
        self.assertFalse(POLICY.collect_report()["ok"])

    def test_stale_home(self):
        self._write("AGENTS.md", "stale")
        self.assertFalse(POLICY.collect_report()["ok"])

    def test_shadowed_projection_is_checked(self):
        self._write(".codex/AGENTS.md", self._synced(self.shared) + "line\n" * 200)
        self.assertFalse(POLICY.collect_report()["ok"])

    def test_sync_preflights_projections_and_preserves_minimal_profile(self):
        self._write(".claude/SHARED.md", "updated\n")
        bad = self._write(".gemini/GEMINI.md", POLICY.END_MARKER + POLICY.BEGIN_MARKER)
        with self.assertRaises(ValueError):
            POLICY.sync()
        self.assertEqual(POLICY.CODEX_PATH.read_text(), self._synced(self.shared))
        bad.write_text(self._synced(self.shared))
        POLICY.sync()
        self.assertEqual(POLICY.CODEXA_PATH.read_text(), self.minimal)
        self.assertTrue(POLICY.collect_report()["ok"])


    def test_combined_rule_budget_blocks_writes_first(self):
        original = POLICY.CODEX_PATH.read_bytes()
        self._write(".claude/SHARED.md", "new\n" * 194)
        with self.assertRaises(ValueError):
            POLICY.sync()
        self.assertEqual(POLICY.CODEX_PATH.read_bytes(), original)

    def test_expanded_claude_counts_empty_final_line(self):
        self._write(".claude/CLAUDE.md", "@~/.claude/SHARED.md\n" + "line\n"*198 + "\n")
        self.assertFalse(POLICY.collect_report()["ok"])

    def test_additional_import_is_not_a_verified_budget(self):
        self._write(".claude/CLAUDE.md", "@~/.claude/SHARED.md\n@other.md\n")
        self.assertFalse(POLICY.collect_report()["ok"])


    def test_inline_import_cannot_hide_extra_instructions(self):
        self._write(".claude/CLAUDE.md", "@~/.claude/SHARED.md\nAlso read @extra.md\n")
        self.assertFalse(POLICY.collect_report()["ok"])

    def test_fenced_copy_counts_toward_the_budget(self):
        self._write(".claude/CLAUDE.md", "@~/.claude/SHARED.md\n```\n@~/.claude/SHARED.md\n```\n" + "a\n" * 196)
        self.assertFalse(POLICY.collect_report()["ok"])

    def test_isolated_profile_rejects_unmarked_shared_copy(self):
        self._write(".codex/codexa/AGENTS.md", self.shared)
        self.assertFalse(POLICY.collect_report()["ok"])

    def test_fenced_import_does_not_activate_policy(self):
        self._write(".claude/CLAUDE.md", "```\n@~/.claude/SHARED.md\n```\n")
        self.assertFalse(POLICY.collect_report()["ok"])

    def test_yaml_comments_and_crlf_byte_budget(self):
        self._write(".gemini/config/rules/runtime.md",
                    "---\r\ntrigger: always_on # active\r\n---\r\n" + "x" * 23965)
        self.assertFalse(POLICY.collect_report()["ok"])

    def test_missing_workspace_guide_fails(self):
        with patch.object(POLICY, "HERMES_DIR", self.home / ".hermes/missing"):
            (self.home / ".hermes/missing").mkdir()
            self.assertFalse(POLICY.collect_report()["ok"])

    def test_stale_hermes_does_not_block_independent_updates(self):
        self._write(".hermes/workspace/SOUL.md", "x\n" * 210)
        self._write(".claude/SHARED.md", "updated\n")
        POLICY.sync()
        self.assertEqual(POLICY.CODEX_PATH.read_text(), self._synced("updated\n"))
        self.assertFalse(POLICY.collect_report()["ok"])

    def test_empty_isolated_guide_and_wrong_pointer_are_rejected(self):
        self._write(".codex/codexa/AGENTS.md", "")
        self.assertFalse(POLICY.collect_report()["ok"])
        self._write(".codex/codexa/AGENTS.md", self.minimal)
        self._write(".codex/AGENTS.override.md", "~/.claude/SHARED.md.bak")
        self.assertFalse(POLICY.collect_report()["ok"])

    def test_indented_example_is_not_an_import(self):
        self._write(".claude/CLAUDE.md", "    @~/.claude/SHARED.md\n")
        self.assertFalse(POLICY.collect_report()["ok"])

    def test_pi_must_not_create_an_ambient_home_policy(self):
        with patch.object(POLICY, "PI_PATH", self.home / "AGENTS.md"):
            with self.assertRaises(ValueError):
                POLICY.sync()
            self.assertFalse(POLICY.PI_PATH.exists())

    def test_late_write_error_restores_first_projection(self):
        original = POLICY.CODEX_PATH.read_bytes()
        write = Path.write_bytes
        def write_projection(path, data):
            if path.parent.parent == POLICY.GEMINI_PATH.parent:
                write(path, data[:3])
                raise OSError("write failed")
            return write(path, data)
        self._write(".claude/SHARED.md", "updated\n")
        with patch.object(Path, "write_bytes", write_projection), self.assertRaises(OSError):
            POLICY.sync()
        self.assertEqual(POLICY.CODEX_PATH.read_bytes(), original)
        self.assertEqual(POLICY.GEMINI_PATH.read_bytes(), original)

    def test_opencode_combines_both_configuration_files(self):
        self._write("extra/AGENTS.md", "x\n" * 199)
        self._write(".config/opencode/opencode.jsonc", '{"instructions": ["~/extra/AGENTS.md"]}')
        self.assertFalse(POLICY.collect_report()["ok"])

    def test_configured_opencode_extras_do_not_remove_fallback(self):
        self._write("extra/AGENTS.md", "~/.claude/SHARED.md\n" * 199)
        self._write("other/opencode.json", '{"instructions": ["~/extra/AGENTS.md"]}')
        with patch.object(POLICY, "OPENCODE_DIR", self.home / "other"):
            report = POLICY.collect_report()
        self.assertFalse(report["ok"])
        self.assertGreater(next(s["effective_lines"] for s in report["surfaces"] if s["name"] == "OpenCode"), 199)

    def test_linked_hermes_guide_counts_in_each_directory(self):
        (self.home / ".hermes/AGENTS.md").symlink_to("workspace/AGENTS.md")
        self._write(".hermes/workspace/AGENTS.md", "x\n" * 99)
        report = POLICY.collect_report()
        self.assertEqual(next(s["effective_lines"] for s in report["surfaces"] if s["name"] == "Hermes"), 200)
        self.assertFalse(report["ok"])

    def test_managed_opencode_and_hidden_home_are_counted(self):
        self._write("extra/AGENTS.md", "x\n" * 199)
        for directory in ("managed", ".opencode"):
            config = self._write(directory + "/opencode.json", '{"instructions":["~/extra/AGENTS.md"]}')
            self.assertFalse(POLICY.collect_report()["ok"])
            config.write_text("{}")

    def test_old_policy_and_shared_override_are_not_isolated(self):
        self._write(".codex/codexa/AGENTS.md", "# Shared\n## Policy\nold\n")
        self.assertFalse(POLICY.collect_report()["ok"])
        linked = self.home / "isolated.md"
        linked.symlink_to(POLICY.CODEX_OVERRIDE_PATH)
        with patch.object(POLICY, "CODEXA_PATH", linked):
            self.assertFalse(POLICY.collect_report()["ok"])

    def test_peer_must_report_success(self):
        report = POLICY.collect_report()
        self.assertTrue(POLICY.compare_reports(report, dict(report, ok=False)))

    def test_unreadable_rules_never_pass_or_allow_projection_writes(self):
        original = POLICY.CODEX_PATH.read_bytes()
        self._write(".claude/SHARED.md", "updated\n")
        with patch("os.scandir", side_effect=PermissionError("unreadable")):
            with self.assertRaises(PermissionError):
                POLICY.collect_report()
            with self.assertRaises(PermissionError):
                POLICY.sync()
        self.assertEqual(POLICY.CODEX_PATH.read_bytes(), original)

    def test_rule_directory_loop_cannot_be_certified(self):
        (POLICY.GEMINI_RULES_DIR / "loop").symlink_to(POLICY.GEMINI_RULES_DIR)
        with self.assertRaises(ValueError):
            POLICY.collect_report()

    def test_legacy_policy_with_deeper_headings_cannot_replace_codexa(self):
        old = (REPO_ROOT / "md_files/AGENTS.shared.md").read_text()
        for heading in ("# ", "## ", "### ", ""):
            self._write(".codex/codexa/AGENTS.md", old.replace("## ", heading))
            self.assertFalse(POLICY.collect_report()["ok"])
            with self.assertRaises(ValueError):
                POLICY.sync()

    def test_cursor_pointer_must_be_in_active_owner(self):
        self._write(".cursor/rules/env-preferences.mdc", "---\nalwaysApply: true\n---\n")
        for name in ("other.md", "other.mdc"):
            self._write(".cursor/rules/" + name, "---\nalwaysApply: true\n---\n~/.claude/SHARED.md")
        self.assertFalse(POLICY.collect_report()["ok"])

    def test_clean_benchmark_guide_with_config_link_is_preserved(self):
        self._write(".codex/codexa/AGENTS.md", "")
        self._write(".codex/config.toml", "")
        (self.home / ".codex/codexa/config.toml").symlink_to("../config.toml")
        POLICY.sync()
        self.assertTrue(POLICY.collect_report()["ok"])
        self.assertEqual(POLICY.CODEXA_PATH.read_bytes(), b"")

    def test_cursor_metadata_and_comments_cannot_supply_a_pointer(self):
        for hidden in ("<!-- ~/.claude/SHARED.md -->", "```\n~/.claude/SHARED.md\n```", ""):
            self._write(".cursor/rules/env-preferences.mdc",
                        "---\nalwaysApply: true # ~/.claude/SHARED.md\n---\n" + hidden)
            self.assertFalse(POLICY.collect_report()["ok"])

    def test_whitespace_hermes_override_uses_actual_guide(self):
        self._write(".hermes/workspace/AGENTS.override.md", "  \n")
        self._write(".hermes/workspace/AGENTS.md", "x\n" * 200)
        self.assertFalse(POLICY.collect_report()["ok"])

    def test_ambient_override_blocks_writes(self):
        self._write("AGENTS.override.md", "local")
        with self.assertRaises(ValueError):
            POLICY.sync()

    def test_example_markers_never_replace_local_instructions(self):
        begin, end = POLICY.BEGIN_MARKER, POLICY.END_MARKER
        for content in (f"Use `{begin}`\nLOCAL POLICY\nthen `{end}`\n",
                        f"```md\n{begin}\nLOCAL POLICY\n{end}\n```\n",
                        f"    {begin}\n    LOCAL POLICY\n    {end}\n"):
            with self.subTest(content=content):
                POLICY.CODEX_PATH.write_text(content)
                original = POLICY.GEMINI_PATH.read_bytes()
                with self.assertRaisesRegex(ValueError, "marker"):
                    POLICY.sync()
                self.assertEqual(POLICY.CODEX_PATH.read_text(), content)
                self.assertEqual(POLICY.GEMINI_PATH.read_bytes(), original)

    def test_case_alias_of_linked_rule_follows_filesystem(self):
        guide = POLICY.CODEX_PATH
        alias = guide.with_name("agents.md")
        rules = self.home / ".claude/rules"
        rules.mkdir()
        (rules / "linked.md").symlink_to(alias)
        original = guide.read_bytes()
        self._write(".claude/SHARED.md", "x\n" * 110)
        if alias.exists() and alias.samefile(guide):
            with self.assertRaisesRegex(ValueError, "Claude startup Markdown"):
                POLICY.sync()
            self.assertEqual(guide.read_bytes(), original)
        else:
            alias.write_bytes(original)
            POLICY.sync()
            self.assertEqual(alias.read_bytes(), original)
            self.assertTrue(POLICY.collect_report()["ok"])

    def test_distinct_hard_link_keeps_old_bytes_after_replacement(self):
        rules = self.home / ".claude/rules"
        rules.mkdir()
        linked = rules / "old.md"
        linked.hardlink_to(POLICY.CODEX_PATH)
        original = linked.read_bytes()
        self._write(".claude/SHARED.md", "x\n" * 110)
        POLICY.sync()
        self.assertEqual(linked.read_bytes(), original)
        self.assertTrue(POLICY.collect_report()["ok"])

    def test_linked_rule_budget_uses_proposed_bytes(self):
        rules = self.home / ".claude/rules"
        rules.mkdir()
        (rules / "linked.md").symlink_to(POLICY.CODEX_PATH)
        original = POLICY.CODEX_PATH.read_bytes()
        self._write(".claude/SHARED.md", "x\n" * 110)
        with self.assertRaises(ValueError):
            POLICY.sync()
        self.assertEqual(POLICY.CODEX_PATH.read_bytes(), original)

    def test_hidden_text_cannot_establish_an_active_profile(self):
        self._write(".codex/codexa/AGENTS.md", "<!-- diskm worktree-new diskm scratch-new SKILL.md -->")
        self.assertFalse(POLICY.collect_report()["ok"])
        self._write(".codex/codexa/AGENTS.md", "")
        (self.home / ".codex/codexa/config.toml").symlink_to("../config.toml")
        self.assertFalse(POLICY.collect_report()["ok"])

    def test_comment_is_not_a_claude_import(self):
        self._write(".claude/CLAUDE.md", "<!--\n@~/.claude/SHARED.md\n-->\n")
        self.assertFalse(POLICY.collect_report()["ok"])

    def test_pi_cannot_add_a_rule_after_preflight(self):
        path = self.home / ".claude/rules/AGENTS.md"
        with patch.object(POLICY, "PI_PATH", path), self.assertRaises(ValueError):
            POLICY.sync()
        self.assertFalse(path.exists())

    def test_inline_comment_example_does_not_hide_import(self):
        self._write(".claude/CLAUDE.md", "@~/.claude/SHARED.md\nUse `<!--`.\n@other.md\n")
        self.assertFalse(POLICY.collect_report()["ok"])

    def test_reformatted_shared_policy_is_not_an_isolated_guide(self):
        shared = (REPO_ROOT / "md_files/AGENTS.shared.md").read_text()
        self._write(".claude/SHARED.md", shared)
        self._write(".codex/AGENTS.md", self._synced(shared))
        self._write(".gemini/GEMINI.md", self._synced(shared))
        self.assertTrue(POLICY.collect_report()["ok"])
        header = "# codexa\n- diskm worktree-new, diskm scratch-new, SKILL.md\n"
        bullets = "\n".join("- " + line.lstrip("# ") for line in shared.splitlines() if line.strip())
        self._write(".codex/codexa/AGENTS.md", header + bullets)
        self.assertFalse(POLICY.collect_report()["ok"])
        with self.assertRaises(ValueError):
            POLICY.sync()

    def test_renaming_policy_title_cannot_bypass_profile_isolation(self):
        shared = (REPO_ROOT / "md_files/AGENTS.shared.md").read_text()
        self._write(".claude/SHARED.md", shared)
        self._write(".codex/AGENTS.md", self._synced(shared))
        self._write(".gemini/GEMINI.md", self._synced(shared))
        self.assertTrue(POLICY.collect_report()["ok"])
        original = POLICY.CODEXA_PATH.read_text()
        bullets = "\n".join("- " + line.lstrip("# ") for line in shared.splitlines()[1:] if line.strip())
        POLICY.CODEXA_PATH.write_text(original + "\n- Earlier policy\n" + bullets)
        self.assertFalse(POLICY.collect_report()["ok"])
        with self.assertRaises(ValueError):
            POLICY.sync()

    def test_linked_cursor_rule_uses_proposed_projection_before_writes(self):
        header = "---\nalwaysApply: true\n---\n"
        guide = self._write(".codex/AGENTS.md", header + self._synced(self.shared))
        (POLICY.CURSOR_RULES_DIR / "linked.mdc").symlink_to(guide)
        self._write(".cursor/rules/other.mdc", header + "x\n" * 90)
        self.assertTrue(POLICY.collect_report()["ok"])
        original = guide.read_bytes()
        self._write(".claude/SHARED.md", "updated\n" * 110)
        with self.assertRaises(ValueError):
            POLICY.sync()
        self.assertEqual(guide.read_bytes(), original)

    def test_linked_hermes_guide_uses_proposed_projection(self):
        guide = POLICY.CODEX_PATH
        (POLICY.HERMES_DIR.parent / "AGENTS.md").symlink_to(guide)
        self._write(".hermes/workspace/AGENTS.md", "x\n" * 95)
        self.assertTrue(POLICY.collect_report()["ok"])
        self._write(".claude/SHARED.md", "updated\n" * 110)
        with self.assertRaises(ValueError):
            POLICY.sync()

    def test_multiline_span_cannot_shift_an_import(self):
        adapter = "`example\n@~/.claude/SHARED.md\n`\n@other.md\n"
        self._write(".claude/CLAUDE.md", adapter)
        self._write(".claude/other.md", "x\n" * 201)
        self._write(".claude/SHARED.md", "updated\n")
        original = POLICY.CODEX_PATH.read_bytes()
        with self.assertRaisesRegex(ValueError, "additional Claude import"):
            POLICY.sync()
        self.assertEqual(POLICY.CODEX_PATH.read_bytes(), original)
        self.assertEqual(POLICY.active_imports(adapter), {3: "@other.md"})
        self.assertEqual(POLICY.active_imports("`example\ntext`\n@~/.claude/SHARED.md"), {2: POLICY.CLAUDE_INCLUDE})

    def test_outside_home_owner_requires_absolute_pointer(self):
        with patch.object(POLICY, "HOME", self.home / "other"):
            self.assertFalse(POLICY.has_pointer("[wrong](SHARED.md)"))
            self.assertTrue(POLICY.has_pointer(f"[policy]({POLICY.SHARED_PATH})"))

    def test_import_before_separator_cannot_mask_an_extra_import(self):
        self._write(".claude/CLAUDE.md", "@~/.claude/SHARED.md\n---\nnotes:\n  - Read @extra.md\n---\n")
        self._write(".claude/extra.md", "extra\n" * 20)
        self._write(".claude/SHARED.md", "updated\n" * 185)
        original = {p: p.read_bytes() for p in (POLICY.CODEX_PATH, POLICY.GEMINI_PATH)}
        with self.assertRaisesRegex(ValueError, "additional Claude import"):
            POLICY.sync()
        for path, content in original.items():
            self.assertEqual(path.read_bytes(), content)

    def test_split_pointer_suffix_cannot_change_filename(self):
        for path in ("~/.claude/SHARED.md<!-- -->.bak", "~/.claude/SHARED.md`.bak`",
                     "`~/.claude/SHARED.md`.bak", "~/.claude/SHARED.md**.old**"):
            with self.subTest(path=path):
                self._write(".codex/AGENTS.override.md", "Read " + path)
                with self.assertRaisesRegex(ValueError, "pointer"):
                    POLICY.sync()

    def test_pointer_destinations(self):
        for value in ("Read [policy](~/.claude/SHARED.md)", "See ~/.claude/SHARED.md, then proceed.",
                      "Read `~/.claude/SHARED.md`.", "See (~/.claude/SHARED.md)."):
            with self.subTest(value=value):
                self.assertTrue(POLICY.has_pointer(value))

    def test_misleading_pointer_is_not_canonical(self):
        for value in ("Read `~/.claude/SHARED.md,old`", "Read ~/.claude/SHARED.md:backup",
                      "[~/.claude/SHARED.md](other.md)", "Read `~/.claude/SHARED.md.`",
                      "See [old](~/.claude/SHARED.md,old)"):
            with self.subTest(value=value):
                self._write(".codex/AGENTS.override.md", value)
                with self.assertRaisesRegex(ValueError, "pointer"):
                    POLICY.sync()

    def test_sync_rejects_implicit_codexa_profile(self):
        isolated = self.home / "fresh/codexa"
        with (patch.object(POLICY, "CODEXA_PATH", isolated / "AGENTS.md"),
              patch.object(POLICY, "PI_PATH", isolated / "child/AGENTS.md")):
            with self.assertRaisesRegex(ValueError, "codexa startup file missing"):
                POLICY.sync()
        self.assertFalse(isolated.exists())

    def test_sync_checks_created_runtime_directories(self):
        for relative, runtime in (("new-hermes/workspace", "Hermes"),
                                  ("new-cursor/profile", "Cursor"),
                                  ("new-opencode/profile", "OpenCode")):
            with (self.subTest(runtime=runtime),
                patch.object(POLICY, "HERMES_DIR", self.home / "new-hermes/workspace"),
                patch.object(POLICY, "CURSOR_RULES_DIR", self.home / "new-cursor/rules"),
                patch.object(POLICY, "OPENCODE_DIR", self.home / "new-opencode"),
                patch.object(POLICY, "PI_PATH", self.home / relative / "AGENTS.md"),
            ):
                with self.assertRaisesRegex(ValueError, runtime):
                    POLICY.sync()
                self.assertFalse(POLICY.PI_PATH.exists())

    def test_unresolved_opencode_config_preserves_projections(self):
        self._write(".config/opencode/opencode.jsonc",
                    '// generated\n{"instructions":["~/.codex/AGENTS.md"]}')
        self._write(".config/opencode/AGENTS.md", "~/.claude/SHARED.md\n" + "x\n" * 96)
        self.assert_opencode_preflight_preserves_files()

    def test_opencode_pi_link_before_and_after_install(self):
        self._write(".config/opencode/opencode.json",
                    '{"instructions":["~/.pi/agent/AGENTS.md"]}')
        self.assertFalse(POLICY.collect_report()["ok"])
        proposed = self.home / "newpi/AGENTS.md"
        self._write(".config/opencode/opencode.json",
                    '{"instructions":["~/newpi/AGENTS.md"]}')
        with patch.object(POLICY, "PI_PATH", proposed):
            self.assert_opencode_preflight_preserves_files()
        self.assertFalse(proposed.is_symlink())

    def assert_opencode_preflight_preserves_files(self):
        original = {p: p.read_bytes() for p in (POLICY.CODEX_PATH, POLICY.GEMINI_PATH)}
        self._write(".claude/SHARED.md", "updated\n" * 110)
        with self.assertRaisesRegex(ValueError, "OpenCode"):
            POLICY.sync()
        for path, content in original.items():
            self.assertEqual(path.read_bytes(), content)

    def test_opencode_configured_projection_counts_before_writes(self):
        self._write(".config/opencode/opencode.json", '{"instructions":["~/.codex/AGENTS.md"]}')
        self._write(".config/opencode/AGENTS.md", "~/.claude/SHARED.md\n" + "x\n" * 94)
        self.assertTrue(POLICY.collect_report()["ok"])
        original = POLICY.CODEX_PATH.read_bytes()
        self._write(".claude/SHARED.md", "updated\n" * 110)
        with self.assertRaises(ValueError):
            POLICY.sync()
        self.assertEqual(POLICY.CODEX_PATH.read_bytes(), original)

    def test_isolated_guide_crlf_is_equivalent(self):
        POLICY.CODEXA_PATH.write_bytes(self.minimal.replace("\n", "\r\n").encode())
        self.assertTrue(POLICY.collect_report()["ok"])

    def test_separator_pair_does_not_hide_an_import(self):
        self._write(".claude/CLAUDE.md", "---\n\n@extra.md\n\n---\n@~/.claude/SHARED.md\n")
        self.assertFalse(POLICY.collect_report()["ok"])

    def test_alternate_home(self):
        with patch.dict("os.environ", {"CODEX_HOME": str(self.home / "other")}):
            self.assertEqual(POLICY.runtime_home("CODEX_HOME", self.home), self.home / "other")


if __name__ == "__main__":
    unittest.main()
