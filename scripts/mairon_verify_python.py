"""Verify a reviewed Python proposal against one unittest file in a fresh Git snapshot.

Run in a disposable environment trusted to execute the revision, test and approved
candidate. A temporary checkout isolates file changes, not arbitrary code execution.
The queue worker never invokes this coordinator tool.
"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

RUN_TESTS = """
import json, sys, unittest
from pathlib import Path

test, case, output = sys.argv[1:]
sys.path.insert(0, str(Path.cwd()))
loader = unittest.TestLoader()
if case:
    loader.testNamePatterns = ["*" + case + "*"]
suite = loader.discover(str(Path(test).parent), pattern=Path(test).name)
result = unittest.TextTestRunner().run(suite)
Path(output).write_text(json.dumps({
    "ran": result.testsRun,
    "failed": bool(result.failures),
    "errors": bool(result.errors),
    "passed": result.wasSuccessful() and not result.skipped and not result.expectedFailures,
}))
"""


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verify(args):
    def queue(**request):
        result = subprocess.check_output(
            [args.mairon, "queue", args.state], input=json.dumps(request).encode()
        )
        return json.loads(result)

    job = next(j for j in queue(op="list")["jobs"] if j["id"] == args.id)
    if job.get("verification") is not None:
        raise ValueError("job already has an immutable verification receipt")
    source = job["grant"]["local_patch"]["source"].encode()
    report = job["evidence"][-1]
    candidate = args.candidate.read_bytes()
    test = args.regression.read_bytes()
    if (
        job["status"] != "complete"
        or not job.get("proposal")
        or job["grant"]["remaining"] != 0
        or not source
        or not candidate.strip()
        or len(report["value"]["output"]) >= 8192
        or not re.fullmatch(r"[A-Za-z0-9_.]+", args.case)
        or sha(candidate) != args.approved_sha256
        or report["value"]["output"].partition("\n")[2].encode() != candidate
    ):
        raise ValueError("expected a complete proposal matching the approved bytes")
    rev = subprocess.check_output(
        [
            "git",
            "--no-replace-objects",
            "rev-parse",
            "--verify",
            "--end-of-options",
            args.revision + "^{commit}",
        ],
        text=True,
    ).strip()
    if rev != args.revision:
        raise ValueError("pin the full Git commit ID")

    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryFile() as archive:
        subprocess.run(
            ["git", "--no-replace-objects", "archive", rev], stdout=archive, check=True
        )

        def snapshot(name):
            root = Path(tmp).resolve() / name
            root.mkdir()
            archive.seek(0)
            with tarfile.open(fileobj=archive) as tree:
                tree.extractall(root, filter="data")
            return root

        root = snapshot("baseline")

        def regular(root, name):
            path = root / name
            if (
                not path.is_relative_to(root)
                or path.resolve() != path
                or not path.is_file()
            ):
                raise ValueError("expected a regular file in the pinned tree")
            return path

        target = regular(root, args.target)
        tests = regular(root, args.test_file)
        original = target.read_bytes()
        if (
            target == tests
            or not re.fullmatch(r"\w+\.py", tests.name)
            or original.count(source) != 1
        ):
            raise ValueError(
                "the granted excerpt must identify exactly one source location"
            )
        tests.write_bytes(test)

        def run(root, tests, case):
            # A new interpreter keeps imports and bytecode from the baseline
            # out of the candidate run. Read unittest results, never log text.
            with tempfile.TemporaryDirectory() as results:
                report_path = Path(results) / "result.json"
                subprocess.run(
                    [
                        sys.executable,
                        "-I",
                        "-B",
                        "-c",
                        RUN_TESTS,
                        str(tests),
                        case,
                        str(report_path),
                    ],
                    cwd=root,
                    check=True,
                    timeout=180,
                )
                return json.loads(report_path.read_bytes())

        baseline = run(root, tests, args.case)
        if baseline["ran"] != 1 or not baseline["failed"] or baseline["errors"]:
            raise ValueError("expected one failing regression without setup errors")
        if target.read_bytes() != original or tests.read_bytes() != test:
            raise ValueError("baseline changed the source or regression")
        updated = original.replace(source, candidate)
        outcome, summary = "rejected", "Candidate did not compile"
        try:
            compile(updated, args.target, "exec")
        except SyntaxError as error:
            print(error, file=sys.stderr)
        else:
            for case, label in [(args.case, "Regression"), ("", "Test suite")]:
                root = snapshot(label)
                target = regular(root, args.target)
                tests = regular(root, args.test_file)
                tests.write_bytes(test)
                target.write_bytes(updated)
                result = run(root, tests, case)
                summary = f"{label} failed or incomplete"
                if (
                    not result["passed"]
                    or not result["ran"]
                    or (case and result["ran"] != 1)
                    or tests.read_bytes() != test
                    or target.read_bytes() != updated
                ):
                    break
            else:
                outcome, summary = "verified", f"{args.case} and {tests.name} passed"

    receipt = {
        "outcome": outcome,
        "summary": summary,
        "revision": rev,
        "source_sha256": sha(source),
        "candidate_sha256": sha(candidate),
        "regression_sha256": sha(test),
        "evidence_sha256": report["sha256"],
    }
    saved = queue(op="verify", id=args.id, verification=receipt)["job"]["verification"]
    print(json.dumps(saved, indent=2))
    return 0 if saved["outcome"] == "verified" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in (
        "mairon",
        "state",
        "id",
        "revision",
        "target",
        "test-file",
        "case",
        "approved-sha256",
    ):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--regression", type=Path, required=True)
    sys.exit(verify(parser.parse_args()))
