"""Closing frontmatter is required in both validator modes."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.validate_thin_commands import validate_commands


class ThinCommandFrontmatterBoundaries(unittest.TestCase):
    def setUp(self):
        sandbox = TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        root = Path(sandbox.name)
        self.commands = root / "commands"
        self.commands.mkdir()
        self.skills = root / "skills"
        target = self.skills / "example"
        target.mkdir(parents=True)
        (target / "SKILL.md").write_text("fixture\n", encoding="utf-8")

    def write_command(self, filename, document):
        command = self.commands / filename
        command.parent.mkdir(parents=True, exist_ok=True)
        command.write_text(document, encoding="utf-8")

    def test_top_level_reports_unclosed_frontmatter(self):
        self.write_command("broken.md", "---\ndescription: fixture\n"
                           "Read ~/.claude/skills/example/SKILL.md with $ARGUMENTS.\n")
        result = validate_commands(self.commands, self.skills)
        self.assertEqual(result.dispatcher_count, 0)
        self.assertEqual(result.errors, ["broken.md: unclosed YAML frontmatter"])

    def test_recursive_rejects_indented_and_prefixed_non_delimiters(self):
        for filename, line in (("indented.md", "  ---"), ("prefixed.md", "---not-a-delimiter")):
            self.write_command("extended-library/" + filename,
                               "---\ndescription: fixture\n" + line + "\n"
                               "Read ~/.claude/skills/example/SKILL.md with $ARGUMENTS.\n")
        result = validate_commands(self.commands, self.skills, top_level_only=False)
        self.assertEqual(result.dispatcher_count, 0)
        self.assertEqual(result.errors, [
            "extended-library/indented.md: unclosed YAML frontmatter",
            "extended-library/prefixed.md: unclosed YAML frontmatter",
        ])

    def test_valid_delimiter_preserves_routing_and_counts(self):
        self.write_command("valid.md", "---\ndescription: multi-line fixture\n---   \n"
                           "Read ~/.claude/skills/example/SKILL.md with $ARGUMENTS.\n")
        for top_level_only in (True, False):
            with self.subTest(top_level_only=top_level_only):
                result = validate_commands(self.commands, self.skills, top_level_only)
                self.assertEqual((result.command_count, result.dispatcher_count, result.errors), (1, 1, []))
