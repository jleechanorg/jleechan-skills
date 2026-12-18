"""Cover marketplace-declared owner roots with a synthetic checkout."""
import json
from pathlib import Path
import tempfile
import unittest

from scripts.skill_portability_scan import owner_roots, scan_owners


class SkillPortabilityOwnerRootsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.default = self.repo / ".claude" / "skills"
        self.default.mkdir(parents=True)

    def manifest(self, *sources):
        path = self.repo / ".claude-plugin" / "marketplace.json"
        path.parent.mkdir()
        path.write_text(
            json.dumps({"plugins": [{"source": source} for source in sources]}),
            encoding="utf-8",
        )

    def skill(self, root, name):
        package = root / name
        package.mkdir(parents=True)
        (package / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Synthetic package\n---\n",
            encoding="utf-8",
        )

    def test_falls_back_to_default_owner_without_marketplace(self):
        self.skill(self.default, "default-skill")
        self.skill(self.repo / "undeclared" / "skills", "ignored")
        self.assertEqual(owner_roots(self.repo), [self.default])
        self.assertEqual(scan_owners(self.repo)["proper"], ["default-skill"])

    def test_includes_only_declared_sources_with_a_skills_directory(self):
        plugin = self.repo / "plugins" / "selected" / "skills"
        self.skill(plugin, "selected")
        self.skill(self.repo / "plugins" / "unlisted" / "skills", "unlisted")
        (self.repo / "plugins" / "empty").mkdir()
        self.manifest("./plugins/selected", "./plugins/empty", "./plugins/missing", {})
        self.assertEqual(owner_roots(self.repo), [self.default, plugin])
        self.assertEqual(scan_owners(self.repo)["proper"], ["selected"])

    def test_unions_buckets_across_declared_owners_without_repeated_names(self):
        plugin = self.repo / "plugins" / "selected" / "skills"
        self.manifest("./plugins/selected")
        for name in ("zulu", "shared"):
            self.skill(self.default, name)
        for name in ("shared", "alpha"):
            self.skill(plugin, name)
        for root in (self.default, plugin):
            for name in ("shared", "orphan"):
                (root / f"{name}.md").write_text("Synthetic loose command", encoding="utf-8")
        broken = plugin / "broken" / "SKILL.md"
        broken.parent.mkdir()
        broken.write_text("---\nname: broken\n---\n", encoding="utf-8")
        self.assertEqual(
            scan_owners(self.repo),
            {
                "proper": ["alpha", "shared", "zulu"],
                "improper": {"broken": "missing description"},
                "orphan": ["orphan"],
                "duplicate": ["shared"],
            },
        )
