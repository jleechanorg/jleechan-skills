"""Branch sync exit semantics with fake Git, without contacting a remote."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/sync_branch.sh"
FAKE_GIT = """#!/bin/sh
printf '%s\\n' "$*" >> "$TRACE"
case "$1:$2" in
    rev-parse:--abbrev-ref) echo original ;;
    symbolic-ref:--quiet) echo original ;;
    pull:*) exit "$PULL_STATUS" ;;
    push:*) exit "$PUSH_STATUS" ;;
esac
exit 0
"""


class SyncExitTest(unittest.TestCase):
    def invoke(self, pull=0, push=0):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            command = folder / "git"
            command.write_text(FAKE_GIT, encoding="utf-8")
            command.chmod(0o700)
            trace = folder / "trace"
            env = dict(os.environ, PATH=str(folder) + os.pathsep + os.environ["PATH"],
                       TRACE=str(trace), PULL_STATUS=str(pull), PUSH_STATUS=str(push))
            result = subprocess.run(["bash", str(SCRIPT), "work", "target"], cwd=folder,
                                    env=env, capture_output=True, text=True, timeout=10)
            return result, trace.read_text().splitlines()

    def test_pull_failure_is_propagated_and_never_pushes(self):
        result, calls = self.invoke(pull=17)
        self.assertEqual(result.returncode, 17)
        self.assertFalse(any(call.startswith("push ") for call in calls))
        self.assertNotIn("checkout original", calls)
        self.assertNotIn("Synchronization process completed", result.stdout)

    def test_push_failure_is_propagated_and_not_reported_as_success(self):
        result, calls = self.invoke(push=23)
        self.assertEqual(result.returncode, 23)
        self.assertIn("push origin work:target", calls)
        self.assertNotIn("Synchronization process completed", result.stdout)

    def test_success_keeps_explicit_refspec_and_returns_to_original(self):
        result, calls = self.invoke()
        self.assertEqual(result.returncode, 0)
        self.assertIn("push origin work:target", calls)
        self.assertEqual(calls[-1], "checkout original")


if __name__ == "__main__":
    unittest.main()
