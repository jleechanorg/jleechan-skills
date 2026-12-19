"""Run exact Git path enumeration against a disposable index."""
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "scripts/sync_live_config.py"
API = runpy.run_path(str(SOURCE))


class GitPathRecordsTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.git("init", "-q")
        self.git("config", "core.quotePath", "true")

    def git(self, *args):
        subprocess.run(("git", *args), cwd=self.root, check=True,
                       capture_output=True, text=True)

    def add(self, name):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fixture", encoding="utf-8")
        self.git("add", "--", name)

    def test_utf8_paths_match_the_exact_index_name(self):
        name = ".claude/skills/café/SKILL.md"
        self.add(name)
        self.assertEqual(API["git_tracked_files"](self.root, ".claude"), [name])

    def test_cached_membership_uses_the_same_path_representation(self):
        name = ".claude/skills/café/SKILL.md"
        self.add(name)
        self.assertTrue(API["_is_git_tracked"](self.root, name))

    def test_empty_scope_and_spaces(self):
        name = ".claude/skills/demo/example note.md"
        self.add(name)
        self.assertEqual(API["git_tracked_files"](self.root, ".missing"), [])
        self.assertEqual(API["git_tracked_files"](self.root, ".claude"), [name])


if __name__ == "__main__":
    unittest.main()
