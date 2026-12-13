"""Small, isolated three-stage workload for exercising supervisor recovery.

The baseline deliberately exposes a one-unit calculation defect. Diagnosis
must be derived from the captured failing test, and recovery reruns that test
using the diagnosed correction. All persistent data is confined to STATE_DIR.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import subprocess
import sys
import time
from pathlib import Path


def _canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def _digest(value: object) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _paths(state: Path) -> tuple[Path, Path]:
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    return state / "exercise.json", state / "receipts.jsonl"


def _read_fixture(state: Path) -> dict:
    fixture_path, _ = _paths(state)
    return json.loads(fixture_path.read_text())


def _probe(state: Path) -> int:
    """Run the fixed calculation assertion as a child process probe."""
    fixture = _read_fixture(state)
    observed = fixture["input"] * 2 + fixture["defect"] - fixture["correction"]
    expected = fixture["input"] * 2
    print(json.dumps({"input": fixture["input"], "observed": observed,
                      "expected": expected, "correction": fixture["correction"]},
                     sort_keys=True))
    if observed != expected:
        print("calculation mismatch", file=sys.stderr)
        return 1
    return 0


def _append(receipt_path: Path, receipt: dict) -> None:
    with receipt_path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(receipt, sort_keys=True) + "\n")


def _receipts(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def _run_probe(state: Path) -> tuple[int, str, str]:
    result = subprocess.run(
        [sys.executable, "-m", "supervisor.exercise", "--probe", str(state)],
        capture_output=True, text=True, check=False, cwd=Path(__file__).resolve().parents[1],
    )
    return result.returncode, result.stdout.strip(), result.stderr.strip()


def run_stage(state_dir: str | Path, stage: str) -> int:
    state = Path(state_dir).expanduser().resolve()
    fixture_path, receipt_path = _paths(state)
    receipts = _receipts(receipt_path)

    if stage == "baseline":
        if receipts or fixture_path.exists():
            raise ValueError("baseline can only initialize an empty state directory")
        fixture = {"input": secrets.randbelow(1_000_000) + 1,
                   "defect": secrets.randbelow(9) + 1, "correction": 0}
        fixture_path.write_text(json.dumps(fixture, sort_keys=True) + "\n")
        code, stdout, stderr = _run_probe(state)
        if code != 1:
            raise RuntimeError(f"baseline was expected to fail, got exit {code}")
        proof = {"exit_code": code, "stdout": stdout, "stderr": stderr}
        receipt = {"stage": stage, "at": time.time(), "proof": proof,
                   "proof_sha256": _digest(proof)}
        _append(receipt_path, receipt)
        print(json.dumps(receipt, sort_keys=True))
        return 1

    if stage == "diagnose":
        if len(receipts) != 1 or receipts[0].get("stage") != "baseline":
            raise ValueError("diagnose requires exactly one baseline receipt")
        baseline = receipts[0]
        if _digest(baseline["proof"]) != baseline.get("proof_sha256"):
            raise ValueError("baseline proof digest mismatch")
        observed = json.loads(baseline["proof"]["stdout"])
        correction = observed["observed"] - observed["expected"]
        if not 1 <= correction <= 9:
            raise ValueError("baseline result does not support the expected diagnosis")
        fixture = _read_fixture(state)
        fixture["correction"] = correction
        fixture_path.write_text(json.dumps(fixture, sort_keys=True) + "\n")
        proof = {"baseline_receipt_sha256": _digest(baseline),
                 "observed": observed["observed"], "expected": observed["expected"],
                 "correction": correction}
        receipt = {"stage": stage, "at": time.time(), "proof": proof,
                   "proof_sha256": _digest(proof)}
        _append(receipt_path, receipt)
        print(json.dumps(receipt, sort_keys=True))
        return 0

    if stage == "recover":
        if len(receipts) != 2 or [item.get("stage") for item in receipts] != ["baseline", "diagnose"]:
            raise ValueError("recover requires verified baseline and diagnosis receipts")
        for item in receipts:
            if _digest(item["proof"]) != item.get("proof_sha256"):
                raise ValueError(f"{item['stage']} proof digest mismatch")
        diagnosis = receipts[1]
        if diagnosis["proof"].get("baseline_receipt_sha256") != _digest(receipts[0]):
            raise ValueError("diagnosis is not bound to this baseline")
        fixture = _read_fixture(state)
        if fixture.get("correction") != diagnosis["proof"].get("correction"):
            raise ValueError("fixture correction does not match diagnosis")
        code, stdout, stderr = _run_probe(state)
        if code != 0:
            raise RuntimeError(f"recovery test failed with exit {code}: {stderr}")
        proof = {"diagnosis_receipt_sha256": _digest(diagnosis), "exit_code": code,
                 "stdout": stdout, "stderr": stderr}
        receipt = {"stage": stage, "at": time.time(), "proof": proof,
                   "proof_sha256": _digest(proof)}
        _append(receipt_path, receipt)
        print(json.dumps(receipt, sort_keys=True))
        return 0
    raise ValueError(f"unknown stage {stage!r}")


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 2 and args[0] == "--probe":
        return _probe(Path(args[1]))
    if len(args) != 2 or args[0] in {"-h", "--help"}:
        print("usage: python3 -m supervisor.exercise STATE_DIR baseline|diagnose|recover",
              file=sys.stderr)
        return 2
    try:
        return run_stage(args[0], args[1])
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"exercise blocked: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
