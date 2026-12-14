import contextlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts.mairon_verify_python import sha, verify

OUTPUT_PREFIX = "Proposed edit for review (local inference, no provider charge):\n"
REAL_CHECK_OUTPUT = subprocess.check_output


class VerificationTest(unittest.TestCase):
    def make_case(self, source="value = 0", candidate="value = 0"):
        temporary = tempfile.TemporaryDirectory()
        root = Path(temporary.name)
        target = root / "subject.py"
        target.write_text(source)
        test_file = root / "tests/test_subject.py"
        test_file.parent.mkdir()
        test_file.touch()
        git_dir = root / ".git"
        git_env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("GIT_")
        }

        def git(arguments, **kwargs):
            return REAL_CHECK_OUTPUT(
                [
                    "git",
                    f"--git-dir={git_dir}",
                    f"--work-tree={root}",
                    *arguments,
                ],
                cwd=root,
                env=git_env,
                **kwargs,
            )

        git(["init", "-q"])
        (root / ".gitattributes").write_text("tracked.cfg export-ignore\n")
        (root / "tracked.cfg").write_text("enabled")
        git(["add", "--", "tracked.cfg", ".gitattributes"])
        git(["add", "--", "subject.py", "tests/test_subject.py"])
        git(
            [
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
        candidate_file = root / "candidate.py"
        candidate_file.write_text(candidate)
        args = SimpleNamespace(
            mairon="queue-cli",
            state="state",
            id="job",
            target="subject.py",
            test_file="tests/test_subject.py",
            case="test_value",
            regression=test_file,
            candidate=candidate_file,
            approved_sha256=sha(candidate_file.read_bytes()),
            revision=git(["rev-parse", "HEAD"], text=True).strip(),
        )
        return temporary, root, target, test_file, candidate_file, args

    @staticmethod
    def queue_mock(args, source, candidate, calls):
        def respond(command, **kwargs):
            if command[0] != args.mairon:
                return REAL_CHECK_OUTPUT(command, **kwargs)
            request = json.loads(kwargs["input"])
            calls.append(request)
            if request["op"] == "list":
                return json.dumps(
                    {
                        "jobs": [
                            {
                                "id": args.id,
                                "kind": "agent",
                                "status": "complete",
                                "proposal": True,
                                "grant": {
                                    "remaining": 0,
                                    "local_patch": {"source": source},
                                },
                                "evidence": [
                                    {
                                        "sha256": "a" * 64,
                                        "value": {"output": OUTPUT_PREFIX + candidate},
                                    }
                                ],
                            }
                        ]
                    }
                )
            return json.dumps({"job": {"verification": request["verification"]}})

        return respond

    def test_parent_side_effect_from_baseline_does_not_reach_candidate(self):
        temporary, root, target, tests, _, args = self.make_case()
        calls = []
        try:
            tests.write_text(
                """import unittest
from pathlib import Path
class T(unittest.TestCase):
    def test_value(self):
        marker = Path.cwd().parent / "cached"
        seen = marker.exists()
        marker.touch()
        self.assertTrue(seen)
"""
            )
            with (
                contextlib.chdir(root),
                patch(
                    "subprocess.check_output",
                    side_effect=self.queue_mock(args, "value = 0", "value = 0", calls),
                ),
            ):
                self.assertEqual(verify(args), 1)
            self.assertEqual([call["op"] for call in calls], ["list", "verify"])
            self.assertEqual(calls[-1]["verification"]["outcome"], "rejected")
            self.assertEqual(target.read_text(), "value = 0")
        finally:
            temporary.cleanup()

    def test_candidate_error_leaves_verification_unwritten(self):
        temporary, root, target, tests, _, args = self.make_case(candidate="value = 1")
        calls = []
        try:
            tests.write_text(
                """import unittest
class T(unittest.TestCase):
    def test_value(self):
        if __import__("subject").value == 0:
            self.fail("original failure")
    def setUp(self):
        if __import__("subject").value == 1:
            raise OSError("candidate setup failed")
"""
            )
            with (
                contextlib.chdir(root),
                patch(
                    "subprocess.check_output",
                    side_effect=self.queue_mock(args, "value = 0", "value = 1", calls),
                ),
                self.assertRaisesRegex(RuntimeError, "test runner error"),
            ):
                verify(args)
            self.assertEqual([call["op"] for call in calls], ["list"])
            self.assertEqual(target.read_text(), "value = 0")
        finally:
            temporary.cleanup()

    def test_failing_test_identity_cannot_be_replaced_by_another_test(self):
        temporary, root, target, tests, _, args = self.make_case(candidate="value = 1")
        calls = []
        try:
            tests.write_text(
                """import unittest
import subject
class T(unittest.TestCase):
    if subject.value == 0:
        def test_value(self):
            self.fail("original failure")
    else:
        def test_value_other(self):
            pass
"""
            )
            with (
                contextlib.chdir(root),
                patch(
                    "subprocess.check_output",
                    side_effect=self.queue_mock(args, "value = 0", "value = 1", calls),
                ),
                self.assertRaisesRegex(RuntimeError, "test identity"),
            ):
                verify(args)
            self.assertEqual([call["op"] for call in calls], ["list"])
            self.assertEqual(target.read_text(), "value = 0")
        finally:
            temporary.cleanup()

    def test_proposal_output_prefix_must_match_exact_worker_contract(self):
        temporary, root, _, tests, _, args = self.make_case(candidate="value = 1")
        tests.write_text(
            """import unittest
class T(unittest.TestCase):
    def test_value(self):
        self.fail("must not run")
"""
        )
        calls = []
        response = self.queue_mock(args, "value = 0", "value = 1", calls)

        def wrong_prefix(command, **kwargs):
            output = response(command, **kwargs)
            if (
                command[0] == args.mairon
                and json.loads(kwargs["input"])["op"] == "list"
            ):
                data = json.loads(output)
                data["jobs"][0]["evidence"][0]["value"]["output"] = (
                    "different-prefix:\nvalue = 1"
                )
                return json.dumps(data)
            return output

        try:
            with (
                contextlib.chdir(root),
                patch("subprocess.check_output", side_effect=wrong_prefix),
                self.assertRaisesRegex(ValueError, "worker output"),
            ):
                verify(args)
            self.assertEqual([call["op"] for call in calls], ["list"])
        finally:
            temporary.cleanup()

    def test_overlapping_excerpt_occurrences_are_ambiguous(self):
        temporary, root, _, tests, _, args = self.make_case(
            source="value = 111", candidate="12"
        )
        tests.write_text("import unittest\n")
        calls = []
        response = self.queue_mock(args, "11", "12", calls)

        def overlapping_source(command, **kwargs):
            output = response(command, **kwargs)
            if (
                command[0] == args.mairon
                and json.loads(kwargs["input"])["op"] == "list"
            ):
                data = json.loads(output)
                data["jobs"][0]["grant"]["local_patch"]["source"] = "11"
                data["jobs"][0]["evidence"][0]["value"]["output"] = OUTPUT_PREFIX + "12"
                return json.dumps(data)
            return output

        try:
            with (
                contextlib.chdir(root),
                patch("subprocess.check_output", side_effect=overlapping_source),
                self.assertRaisesRegex(ValueError, "exactly once"),
            ):
                verify(args)
            self.assertEqual([call["op"] for call in calls], ["list"])
        finally:
            temporary.cleanup()

    def test_legacy_completed_local_proposal_is_eligible(self):
        temporary, root, target, tests, _, args = self.make_case(candidate="value = 1")
        calls = []
        try:
            tests.write_text(
                """import unittest
import subject
class T(unittest.TestCase):
    def test_value(self):
        self.assertEqual(subject.value, 1)
"""
            )
            response = self.queue_mock(args, "value = 0", "value = 1", calls)

            def legacy_job(command, **kwargs):
                result = response(command, **kwargs)
                if (
                    command[0] == args.mairon
                    and json.loads(kwargs["input"])["op"] == "list"
                ):
                    job = json.loads(result)["jobs"][0]
                    job.pop("proposal", None)
                    return json.dumps({"jobs": [job]})
                return result

            with (
                contextlib.chdir(root),
                patch("subprocess.check_output", side_effect=legacy_job),
            ):
                self.assertEqual(verify(args), 0)
            self.assertEqual(calls[-1]["verification"]["outcome"], "verified")
            self.assertEqual(target.read_text(), "value = 0")
        finally:
            temporary.cleanup()

    def test_setup_assertion_and_redefined_test_cannot_verify(self):
        for body in (
            """    def setUp(self):
        self.assertEqual(subject.value, 1)
    def test_value(self):
        pass
""",
            """    if subject.value == 0:
        def test_value(self):
            self.fail("original failure")
    else:
        def test_value(self):
            self.assertEqual(subject.value, 1)
""",
        ):
            temp, root, _, tests, _, args = self.make_case(candidate="value = 1")
            self.addCleanup(temp.cleanup)
            tests.write_text(
                "import unittest, subject\nclass T(unittest.TestCase):\n" + body
            )
            calls = []
            with (
                self.subTest(body=body),
                contextlib.chdir(root),
                patch(
                    "subprocess.check_output",
                    side_effect=self.queue_mock(args, "value = 0", "value = 1", calls),
                ),
            ):
                with self.assertRaises((ValueError, RuntimeError)):
                    verify(args)
                self.assertEqual([call["op"] for call in calls], ["list"])

    def test_passing_candidate_cannot_drop_another_test(self):
        temp, root, _, tests, _, args = self.make_case(candidate="value = 1")
        self.addCleanup(temp.cleanup)
        tests.write_text("""import unittest
import subject
class T(unittest.TestCase):
    def test_value(self):
        self.assertEqual(subject.value, 1)
    if subject.value == 0:
        def test_existing(self):
            pass
""")
        calls = []
        with (
            contextlib.chdir(root),
            patch(
                "subprocess.check_output",
                side_effect=self.queue_mock(args, "value = 0", "value = 1", calls),
            ),
            self.assertRaisesRegex(RuntimeError, "suite collection"),
        ):
            verify(args)
        self.assertEqual([call["op"] for call in calls], ["list"])

    def test_unexpected_success_never_verifies_a_failing_suite(self):
        temp, root, _, tests, _, args = self.make_case(candidate="value = 1")
        self.addCleanup(temp.cleanup)
        tests.write_text("""import unittest
import subject
class T(unittest.TestCase):
    def test_value(self):
        self.assertEqual(subject.value, 1)
    @unittest.expectedFailure
    def test_known_issue(self):
        self.assertEqual(subject.value, 1)
""")
        calls = []
        with (
            contextlib.chdir(root),
            patch(
                "subprocess.check_output",
                side_effect=self.queue_mock(args, "value = 0", "value = 1", calls),
            ),
            self.assertRaisesRegex(RuntimeError, "suite collection"),
        ):
            verify(args)
        self.assertEqual([call["op"] for call in calls], ["list"])

    def test_failing_subtest_must_run_on_candidate(self):
        temp, root, _, tests, _, args = self.make_case(candidate="value = 1")
        self.addCleanup(temp.cleanup)
        tests.write_text("""import unittest
import subject
class T(unittest.TestCase):
    def test_value(self):
        for value in range(subject.value, 1):
            with self.subTest(value=value):
                self.assertGreater(value, 0)
""")
        calls = []
        with (
            contextlib.chdir(root),
            patch(
                "subprocess.check_output",
                side_effect=self.queue_mock(args, "value = 0", "value = 1", calls),
            ),
            self.assertRaisesRegex(RuntimeError, "subtest"),
        ):
            verify(args)
        self.assertEqual([call["op"] for call in calls], ["list"])

    def test_indistinguishable_subtests_or_bypassed_selector_leave_no_decision(self):
        for body in (
            """class T(unittest.TestCase):
    def test_value(self):
        if subject.value == 0:
            with self.subTest():
                self.fail("original regression")
        else:
            with self.subTest():
                self.assertTrue(True)
""",
            """class T(unittest.TestCase):
    def test_value(self):
        for value in (0, 1):
            with self.subTest(label="identical"):
                self.assertEqual(subject.value, 1)
""",
            """class T(unittest.TestCase):
    def test_unrelated(self):
        self.assertEqual(subject.value, 1)
def load_tests(loader, tests, pattern):
    return unittest.TestSuite([T("test_unrelated")])
""",
        ):
            temp, root, _, tests, _, args = self.make_case(candidate="value = 1")
            self.addCleanup(temp.cleanup)
            tests.write_text("import unittest, subject\n" + body)
            calls = []
            with (
                self.subTest(body=body),
                contextlib.chdir(root),
                patch(
                    "subprocess.check_output",
                    side_effect=self.queue_mock(args, "value = 0", "value = 1", calls),
                ),
            ):
                with self.assertRaises((ValueError, RuntimeError)):
                    verify(args)
                self.assertEqual([call["op"] for call in calls], ["list"])

    def test_export_rules_cannot_hide_tracked_files(self):
        temp, root, _, tests, _, args = self.make_case(candidate="value = 1")
        self.addCleanup(temp.cleanup)
        tests.write_text("""import unittest, subject
from pathlib import Path
class T(unittest.TestCase):
    def test_value(self):
        self.assertFalse(Path("tracked.cfg").exists())
        self.assertEqual(subject.value, 1)
""")
        calls = []
        with (
            contextlib.chdir(root),
            patch(
                "subprocess.check_output",
                side_effect=self.queue_mock(args, "value = 0", "value = 1", calls),
            ),
        ):
            self.assertEqual(verify(args), 1)
        self.assertEqual(calls[-1]["verification"]["outcome"], "rejected")

    def test_runner_uses_reviewed_source_over_stale_unchecked_bytecode(self):
        import py_compile

        from scripts.mairon_verify_python import run_tests

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            subject = root / "subject.py"
            test = root / "test_example.py"
            subject.write_text("value = 1")
            test.write_text("""import unittest, subject
class T(unittest.TestCase):
    def test_value(self):
        self.assertEqual(subject.value, 1)
""")
            for file in (subject, test):
                py_compile.compile(
                    file,
                    doraise=True,
                    invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH,
                )
            test.write_text(
                test.read_text().replace("subject.value, 1", "subject.value, 2")
            )
            self.assertTrue(
                run_tests(root, test, "test_value", root / "first")["failures"]
            )
            subject.write_text("value = 2")
            self.assertFalse(
                run_tests(root, test, "test_value", root / "second")["failures"]
            )

    def test_runner_preserves_package_context_for_relative_imports(self):
        from scripts.mairon_verify_python import run_tests

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            package = root / "tests"
            package.mkdir()
            (package / "__init__.py").write_text("VALUE = 7\n")
            (package / "helpers.py").write_text("EXPECTED = 7\n")
            test = package / "test_subject.py"
            test.write_text(
                """import unittest
from .helpers import EXPECTED
class T(unittest.TestCase):
    def test_value(self):
        self.assertEqual(EXPECTED, 7)
"""
            )
            result = run_tests(root, test, "test_value", root / "private")
            self.assertEqual(result["ids"], ["tests.test_subject.T.test_value:4"])
            self.assertEqual(result["failures"], [])
            self.assertEqual(result["errors"], [])
            self.assertEqual(list(package.rglob("*.pyc")), [])
