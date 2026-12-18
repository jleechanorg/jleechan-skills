"""Exercise the exact local apply entry point against disposable config roots."""
import argparse
import importlib.util
import io
from contextlib import redirect_stdout
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "scripts/sync_live_config.py"
SPEC = importlib.util.spec_from_file_location("sync_config_under_test", SOURCE)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)
REL = ".claude/skills/fixture/SKILL.md"


class LocalApplyTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo, self.home = self.root / "repo", self.root / "home"
        self.src, self.dst = self.repo / REL, self.home / REL
        for path in (self.src, self.dst):
            path.parent.mkdir(parents=True)
        self.src.write_bytes(b"new config")
        self.src.chmod(0o640)
        self.dst.write_bytes(b"old config")

    def apply_config(self, direction="repo-to-live"):
        args = argparse.Namespace(
            home=str(self.home), paths=[REL], remote=None, direction=direction,
            dry_run=False,
        )
        with patch.object(MODULE, "repo_root", return_value=self.repo):
            with redirect_stdout(io.StringIO()):
                return MODULE.cmd_apply(args)

    def test_partial_copy_failure_keeps_live_destination_and_cleans_temp(self):
        def fail_after_write(_src, dst):
            Path(dst).write_bytes(b"partial")
            raise OSError("simulated interrupted copy")

        with patch.object(MODULE.shutil, "copy2", side_effect=fail_after_write):
            with self.assertRaisesRegex(OSError, "interrupted copy"):
                self.apply_config()
        self.assertEqual(self.dst.read_bytes(), b"old config")
        self.assertEqual(list(self.dst.parent.iterdir()), [self.dst])

    def test_partial_copy_failure_keeps_repo_destination(self):
        def fail_after_write(_src, dst):
            Path(dst).write_bytes(b"partial")
            raise OSError("simulated interrupted copy")

        with patch.object(MODULE.shutil, "copy2", side_effect=fail_after_write):
            with self.assertRaises(OSError):
                self.apply_config("live-to-repo")
        self.assertEqual(self.src.read_bytes(), b"new config")
        self.assertEqual(list(self.src.parent.iterdir()), [self.src])

    def test_success_preserves_bytes_and_mode(self):
        self.assertEqual(self.apply_config(), 0)
        self.assertEqual(self.dst.read_bytes(), b"new config")
        self.assertEqual(stat.S_IMODE(self.dst.stat().st_mode), 0o640)
        self.assertEqual(list(self.dst.parent.iterdir()), [self.dst])

    def test_directory_destination_retains_copy_basename_behavior(self):
        self.dst.unlink()
        self.dst.mkdir()
        self.assertEqual(self.apply_config(), 0)
        self.assertEqual((self.dst / self.src.name).read_bytes(), b"new config")


if __name__ == "__main__":
    unittest.main()
