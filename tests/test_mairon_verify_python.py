import contextlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts.mairon_verify_python import sha, verify


class VerificationTest(unittest.TestCase):
    def test_regression_cannot_pass_using_state_from_baseline(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            root = Path(tmp)
            target = root / "subject.py"
            target.write_text("value = 0")
            tests = root / "tests/test_subject.py"
            tests.parent.mkdir()
            tests.touch()
            git = subprocess.check_output
            git(["git", "init", "-q"])
            git(["git", "add", "."])
            git(
                [
                    "git",
                    "-c",
                    "user.name=test",
                    "-c",
                    "user.email=test@example.invalid",
                    "commit",
                    "-qm",
                    "baseline",
                    "--no-gpg-sign",
                ]
            )
            candidate = root / "candidate"
            candidate.write_bytes(b"value = 1")
            args = SimpleNamespace(
                mairon="queue-cli",
                state="state",
                id="job",
                target="subject.py",
                test_file="tests/test_subject.py",
                case="test_value",
                regression=tests,
                candidate=candidate,
                approved_sha256=sha(candidate.read_bytes()),
                revision=git(["git", "rev-parse", "HEAD"], text=True).strip(),
            )

            def respond(cmd, **kwargs):
                if cmd[0] != args.mairon:
                    return git(cmd, **kwargs)
                request = json.loads(kwargs["input"])
                if request["op"] == "list":
                    return json.dumps(
                        {
                            "jobs": [
                                {
                                    "id": "job",
                                    "status": "complete",
                                    "proposal": True,
                                    "grant": {
                                        "remaining": 0,
                                        "local_patch": {"source": "value = 0"},
                                    },
                                    "evidence": [
                                        {
                                            "sha256": "a" * 64,
                                            "value": {"output": "proposal\nvalue = 1"},
                                        }
                                    ],
                                }
                            ]
                        }
                    )
                return json.dumps({"job": request})

            with patch("subprocess.check_output", side_effect=respond):
                tests.write_text("""import unittest
from pathlib import Path
class T(unittest.TestCase):
    def test_value(self):
        marker = Path('cached')
        seen = marker.exists()
        marker.touch()
        self.assertTrue(seen)
""")
                self.assertEqual(verify(args), 1)
                tests.write_text("""import unittest
import subject
class T(unittest.TestCase):
    def test_value(self):
        self.assertEqual(subject.value, 1)
""")
                self.assertEqual(verify(args), 0)
            self.assertEqual(target.read_text(), "value = 0")
