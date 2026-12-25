"""The profile router rejects malformed defaults without producing entries."""

from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import sys
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/install_profiles.py"


class InstallProfileDefaultType(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        (self.root / "shared").mkdir()
        skill = self.root / ".claude/skills/example"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("fixture\n", encoding="utf-8")

    def command(self, default, *args):
        manifest = {"default_profile": default, "profiles": {"portable": {"skills": ["example"]}},
                    "closure_excluded": ["excluded-fixture"]}
        (self.root / "shared/install-profiles.json").write_text(json.dumps(manifest), encoding="utf-8")
        return subprocess.run([sys.executable, str(SCRIPT), str(self.root), *args],
                              capture_output=True, text=True, check=False)

    def test_non_scalar_defaults_fail_closed_without_a_traceback(self):
        for default in (["portable"], {"name": "portable"}):
            for args in (("--default",), ("--resolve", "portable")):
                with self.subTest(default=default, args=args):
                    result = self.command(default, *args)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertEqual(result.stdout, "")
                    self.assertIn("profiles/default_profile", result.stderr)
                    self.assertNotIn("Traceback", result.stderr)

    def test_unknown_scalar_default_is_also_rejected(self):
        result = self.command("unknown", "--default")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("profiles/default_profile", result.stderr)

    def test_valid_default_still_resolves_the_requested_skill(self):
        default = self.command("portable", "--default")
        self.assertEqual((default.returncode, default.stdout.strip()), (0, "portable"))
        resolved = self.command("portable", "--resolve", "portable")
        self.assertEqual((resolved.returncode, resolved.stdout.splitlines()), (0, ["skills/example"]))
