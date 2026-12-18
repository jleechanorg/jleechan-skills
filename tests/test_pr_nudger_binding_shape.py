"""Parse synthetic cmux owner claims without running cmux or dispatching work."""
from pathlib import Path
import runpy
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/pr_nudger_discovery.py"
OWNERS = runpy.run_path(str(SCRIPT))["_surface_owners"]
ROOT = Path("/tmp/fixture-worktree").resolve()


def claims(record):
    return list(OWNERS({ROOT}, "ws:1", "sf:1", {"resume_binding": record}))


class BindingShapeTest(unittest.TestCase):
    def test_nonobject_binding_is_not_treated_as_absent(self):
        for row in (["malformed"], []):
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "session binding"):
                claims(row)

    def test_malformed_optional_caller_environment_is_rejected(self):
        for fields in ({"launch_command": ["bad"]}, {"launch_command": {"environment": []}},
                       {"environment": "bad"}):
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, "session binding"):
                claims({"kind": "claude", "checkpoint_id": "fixture", "cwd": str(ROOT), **fields})

    def test_normal_binding_preserves_exact_claim_and_profile(self):
        found = claims({"kind": "claude", "checkpoint_id": "fixture", "cwd": str(ROOT),
                        "environment": {"CLAUDE_CONFIG_DIR": "/tmp/fixture-profile"}})
        self.assertEqual((found[0]["cwd"], found[0]["session"], found[0]["profile_dir"]),
                         (str(ROOT), "fixture", "/tmp/fixture-profile"))

    def test_null_binding_is_still_absent(self):
        self.assertEqual(claims(None), [])


if __name__ == "__main__":
    unittest.main()
