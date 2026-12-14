"""Verify a reviewed Python proposal against one unittest file in pinned Git snapshots.

Run in a disposable environment trusted to execute the revision, tests and approved
candidate. Separate snapshots isolate ordinary test state, not arbitrary code.
The queue worker never invokes this coordinator tool.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

OUTPUT_PREFIX = "Proposed edit for review (local inference, no provider charge):\n"

RUN_TESTS = """
import importlib.util, json, sys, traceback, unittest
from pathlib import Path

test, case, output = sys.argv[1:]
sys.path.insert(0, str(Path.cwd()))
loader = unittest.TestLoader()
if case:
    loader.testNamePatterns = [case, "*." + case]
path = Path(test)
# Authority: mairon/README.md:174-181 requires running the selected test from the pinned snapshot.
# Preserve regular package context while compiling source directly to avoid bytecode.
root = Path.cwd().resolve()
parent = path.parent.resolve()
package_dirs = []
cursor = parent
while cursor != root and cursor.is_relative_to(root):
    if not (cursor / "__init__.py").is_file():
        package_dirs = []
        break
    package_dirs.append(cursor)
    cursor = cursor.parent
if package_dirs and cursor == root:
    package_dirs.reverse()
    parts = [directory.name for directory in package_dirs]
    for index, directory in enumerate(package_dirs, start=1):
        name = ".".join(parts[:index])
        init = directory / "__init__.py"
        package_spec = importlib.util.spec_from_file_location(
            name, init, submodule_search_locations=[str(directory)]
        )
        package = importlib.util.module_from_spec(package_spec)
        sys.modules[name] = package
        exec(compile(init.read_bytes(), str(init), "exec"), package.__dict__)
    module_name = ".".join(parts + [path.stem])
else:
    sys.path.insert(0, str(path.parent))
    module_name = path.stem
spec = importlib.util.spec_from_file_location(module_name, path)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
exec(compile(path.read_bytes(), str(path), "exec"), module.__dict__)
suite = loader.loadTestsFromModule(module)

class TestRun(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.identities = []
        self.subtests = []
        self.ambiguous = False

    def startTest(self, test):
        if case and test.id() != case and not test.id().endswith("." + case):
            raise RuntimeError("test loader ignored the regression selector")
        code = getattr(test, test._testMethodName).__code__
        if Path(code.co_filename).resolve() != path.resolve():
            raise RuntimeError("test method must belong to the reviewed file")
        self.identities.append(f"{test.id()}:{code.co_firstlineno}")
        super().startTest(test)

    def in_test(self, test, err):
        code = getattr(test, test._testMethodName).__code__
        return any(frame.f_code is code for frame, _ in traceback.walk_tb(err[2]))

    def addFailure(self, test, err):
        if self.in_test(test, err):
            super().addFailure(test, err)
        else:
            self.addError(test, err)

    def addSubTest(self, test, subtest, err):
        # Unnamed iterations cannot be matched across runs. Reject duplicate
        # keys and also distinguish identical labels on different source lines.
        code = getattr(test, test._testMethodName).__code__
        line = next((n for frame, n in traceback.walk_stack(sys._getframe())
                     if frame.f_code is code), None)
        if not subtest.params or line is None:
            self.ambiguous = True
        self.subtests.append(f"{subtest.id()}:{line}")
        if err is not None and not self.in_test(test, err):
            self.addError(test, err)
        else:
            super().addSubTest(test, subtest, err)

result = unittest.TextTestRunner(resultclass=TestRun).run(suite)
if result.ambiguous or len(set(result.subtests)) != len(result.subtests):
    raise RuntimeError("subtests need unique and stable parameters")
Path(output).write_text(json.dumps({
    "ids": result.identities,
    "subtests": result.subtests,
    "failures": [test.id() for test, _ in result.failures],
    "errors": [test.id() for test, _ in result.errors] + [test.id() for test in result.unexpectedSuccesses],
    "skipped": [test.id() for test, _ in result.skipped],
    "expected_failures": [test.id() for test, _ in result.expectedFailures],
}))
"""


def sha(data):
    return hashlib.sha256(data).hexdigest()


def occurrences(data, needle):
    if not needle:
        return 0
    count = 0
    start = 0
    while True:
        index = data.find(needle, start)
        if index < 0:
            return count
        count += 1
        start = index + 1


def run_tests(root, test_file, case, private_root):
    temp_root = private_root / "tmp"
    env_root = private_root / "env"
    for name in (
        "tmp",
        "home",
        "cache",
        "config",
        "data",
        "state",
    ):
        (temp_root if name == "tmp" else env_root / name).mkdir(parents=True)

    env = {
        k: v
        for k, v in os.environ.items()
        if k in {"PATH", "LANG", "LC_ALL", "SYSTEMROOT"}
    }
    env.update(
        {
            "HOME": str(env_root / "home"),
            "TMPDIR": str(temp_root),
            "TMP": str(temp_root),
            "TEMP": str(temp_root),
            "XDG_CACHE_HOME": str(env_root / "cache"),
            "XDG_CONFIG_HOME": str(env_root / "config"),
            "XDG_DATA_HOME": str(env_root / "data"),
            "XDG_STATE_HOME": str(env_root / "state"),
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    result_file = private_root / "runner-result.json"
    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-X",
            f"pycache_prefix={private_root / 'bytecode'}",
            "-c",
            RUN_TESTS,
            str(test_file),
            case,
            str(result_file),
        ],
        cwd=root,
        env=env,
        capture_output=True,
        check=False,
        timeout=180,
    )
    if completed.returncode:
        detail = completed.stderr.decode(errors="replace")[-2000:]
        raise RuntimeError(f"test runner error (exit {completed.returncode}): {detail}")
    try:
        result = json.loads(result_file.read_bytes())
    except (OSError, ValueError) as error:
        raise RuntimeError(f"test runner result is unavailable: {error}") from error
    expected = {"ids", "subtests", "failures", "errors", "skipped", "expected_failures"}
    if (
        set(result) != expected
        or any(not isinstance(result[key], list) for key in expected)
        or any(not isinstance(item, str) for key in expected for item in result[key])
    ):
        raise RuntimeError("test runner returned a malformed result")
    return result


def archive_tree(revision, archive):
    """Read pinned blobs directly. Git archive applies export-ignore and export-subst."""
    git = ["git", "--no-replace-objects"]
    entries = subprocess.check_output(
        [*git, "ls-tree", "-rz", "--full-tree", revision]
    ).split(b"\0")
    files = []
    with tempfile.TemporaryFile() as requests:
        for entry in filter(None, entries):
            meta, name = entry.split(b"\t", 1)
            mode, kind, oid = meta.split()
            if kind != b"blob" or mode not in (b"100644", b"100755", b"120000"):
                raise ValueError("verification requires a tree without submodules")
            files.append((mode, oid, os.fsdecode(name)))
            requests.write(oid + b"\n")
        requests.seek(0)
        with (
            subprocess.Popen(
                [*git, "cat-file", "--batch"], stdin=requests, stdout=subprocess.PIPE
            ) as blobs,
            tarfile.open(fileobj=archive, mode="w") as snapshot,
        ):
            for mode, oid, name in files:
                got, kind, size = blobs.stdout.readline().split()
                if got != oid or kind != b"blob":
                    raise ValueError("unexpected Git object")
                info = tarfile.TarInfo(name)
                if mode == b"120000":
                    info.type = tarfile.SYMTYPE
                    info.linkname = os.fsdecode(blobs.stdout.read(int(size)))
                    snapshot.addfile(info)
                else:
                    info.mode = int(mode, 8) & 0o777
                    info.size = int(size)
                    snapshot.addfile(info, blobs.stdout)
                if blobs.stdout.read(1) != b"\n":
                    raise ValueError("incomplete Git object")
            if blobs.wait():
                raise ValueError("could not read the pinned Git tree")


# Authority: mairon/README.md:177-188 requires pinned test execution and receipt provenance checks.
def verify(args):
    def queue(**request):
        result = subprocess.check_output(
            [args.mairon, "queue", args.state], input=json.dumps(request).encode()
        )
        return json.loads(result)

    job = next(j for j in queue(op="list")["jobs"] if j["id"] == args.id)
    if job.get("verification") is not None:
        raise ValueError("job already has an immutable verification receipt")
    grant = job.get("grant") or {}
    local_patch = grant.get("local_patch") or {}
    source_value = local_patch.get("source")
    legacy_proposal = job.get("proposal") is None and isinstance(source_value, str)
    if (
        job.get("kind") != "agent"
        or not (job.get("proposal") is True or legacy_proposal)
        or not isinstance(source_value, str)
        or grant.get("remaining") != 0
        or job.get("status") != "complete"
    ):
        raise ValueError("verification requires a completed local proposal")
    source = source_value.encode("utf-8")
    if not job.get("evidence"):
        raise ValueError("proposal has no worker report")
    report = job["evidence"][-1]
    output = report.get("value", {}).get("output")
    candidate = args.candidate.read_bytes()
    test = args.regression.read_bytes()
    if (
        not source
        or not candidate.strip()
        or not re.fullmatch(r"[A-Za-z0-9_.]+", args.case)
        or sha(candidate) != args.approved_sha256
        or not isinstance(output, str)
        or len(output) >= 8192
        or output.encode("utf-8") != OUTPUT_PREFIX.encode("utf-8") + candidate
    ):
        raise ValueError(
            "worker output must match the approved candidate bytes exactly"
        )
    try:
        candidate.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError("candidate is not UTF-8 Python source") from error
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

    with tempfile.TemporaryFile() as archive:
        archive_tree(rev, archive)

        def extract_snapshot(root):
            root.mkdir(parents=True)
            archive.seek(0)
            with tarfile.open(fileobj=archive) as snapshot:
                snapshot.extractall(root, filter="data")

        def regular(root, name):
            path = root / name
            if (
                not path.is_relative_to(root)
                or path.resolve() != path
                or not path.is_file()
            ):
                raise ValueError("expected a regular file in the pinned tree")
            return path

        def run_snapshot(label, replacement=None, case=""):
            with tempfile.TemporaryDirectory(prefix=f"mairon-verify-{label}-") as temp:
                private_root = Path(temp).resolve()
                root = private_root / "snapshot" / "repo"
                root.parent.mkdir()
                extract_snapshot(root)
                target = regular(root, args.target)
                tests = regular(root, args.test_file)
                if target == tests:
                    raise ValueError("candidate and test must be different files")
                original = target.read_bytes()
                tests.write_bytes(test)
                if replacement is not None:
                    target.write_bytes(replacement)
                result = run_tests(root, tests, case, private_root / "isolation")
                expected_target = replacement if replacement is not None else original
                if target.read_bytes() != expected_target or tests.read_bytes() != test:
                    raise RuntimeError("test run modified the candidate or regression")
                return result

        # Read the pinned bytes in a short-lived isolated checkout. The helper
        # returns only file data, then the directory is discarded.
        with tempfile.TemporaryDirectory(prefix="mairon-verify-source-") as temp:
            private_root = Path(temp).resolve()
            root = private_root / "snapshot" / "repo"
            root.parent.mkdir()
            extract_snapshot(root)
            original_target = regular(root, args.target).read_bytes()
            if not re.fullmatch(r"\w+\.py", Path(args.test_file).name):
                raise ValueError("test file must be a Python unittest module")
            if occurrences(original_target, source) != 1:
                raise ValueError("granted source excerpt must occur exactly once")

        updated = original_target.replace(source, candidate, 1)
        focused = run_snapshot("baseline-regression", case=args.case)
        if (
            len(focused["ids"]) != 1
            or focused["errors"]
            or focused["skipped"]
            or focused["expected_failures"]
            or not focused["failures"]
        ):
            raise ValueError(
                "expected exactly one failing regression without setup errors"
            )
        test_id = focused["ids"][0]

        outcome, summary = "rejected", "Candidate did not compile"
        try:
            compile(updated, args.target, "exec")
        except SyntaxError as error:
            print(error, file=sys.stderr)
        else:
            regression = run_snapshot("candidate-regression", updated, args.case)
            if (
                regression["errors"]
                or regression["skipped"]
                or regression["expected_failures"]
            ):
                raise RuntimeError(
                    "test runner error while checking candidate regression"
                )
            if regression["ids"] != [test_id]:
                raise RuntimeError("candidate regression test identity changed")
            if sorted(regression["subtests"]) != sorted(focused["subtests"]):
                raise RuntimeError("candidate regression subtest coverage changed")
            if regression["failures"]:
                summary = "candidate failed the focused regression"
            else:
                baseline = run_snapshot("baseline-suite")
                suite = run_snapshot("candidate-suite", updated)
                if (
                    baseline["errors"]
                    or sorted(baseline["ids"]) != sorted(suite["ids"])
                    or sorted(baseline["subtests"]) != sorted(suite["subtests"])
                    or not set(focused["subtests"]).issubset(suite["subtests"])
                    or suite["ids"].count(test_id) != 1
                    or suite["errors"]
                    or suite["skipped"]
                    or suite["expected_failures"]
                ):
                    raise RuntimeError(
                        "candidate test suite collection or setup changed"
                    )
                if suite["failures"]:
                    summary = "candidate failed the test file"
                else:
                    outcome = "verified"
                    summary = f"{args.case} and {Path(args.test_file).name} passed"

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
