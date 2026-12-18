"""Sync preflight against disposable local repositories only."""
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/sync_branch.sh"


def git(root, *args):
    return subprocess.run(("git", *args), cwd=root, check=True,
                          capture_output=True, text=True).stdout.strip()


class SyncBranchHeadTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.local, self.remote = self.root / "local", self.root / "origin.git"
        self.local.mkdir()
        self.remote.mkdir()
        git(self.local, "init", "-b", "main")
        git(self.remote, "init", "--bare", "-b", "main")

    def commit(self):
        git(self.local, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
            "commit", "--allow-empty", "-m", "fixture")
        return git(self.local, "rev-parse", "HEAD")

    def sync(self):
        return subprocess.run(("bash", str(SCRIPT), "fixture", "main"), cwd=self.local,
                              capture_output=True, text=True, timeout=15)

    def test_detached_head_is_rejected_before_fetch_or_branch_change(self):
        sha = self.commit()
        git(self.local, "remote", "add", "origin", str(self.remote))
        git(self.local, "push", "origin", "main")
        git(self.local, "checkout", "--detach", sha)
        result = self.sync()
        self.assertEqual(result.returncode, 1)
        self.assertIn("detached HEAD", result.stderr)
        self.assertNotIn("Fetching", result.stdout)
        self.assertEqual(git(self.local, "rev-parse", "HEAD"), sha)
        self.assertEqual(git(self.local, "branch", "--show-current"), "")

    def test_unborn_branch_stops_before_fetch(self):
        git(self.local, "remote", "add", "origin", str(self.remote))
        result = self.sync()
        self.assertEqual(result.returncode, 1)
        self.assertIn("no commits", result.stderr)
        self.assertNotIn("Fetching", result.stdout)

    def test_missing_origin_keeps_existing_diagnostic(self):
        self.commit()
        result = self.sync()
        self.assertEqual(result.returncode, 1)
        self.assertIn("Remote 'origin' does not exist", result.stderr)


if __name__ == "__main__":
    unittest.main()
