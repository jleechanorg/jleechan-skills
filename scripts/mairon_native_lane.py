#!/usr/bin/env python3
"""Run one Mairon native job at a time on this Mac, and clean up its simulator.

Usage: mairon_native_lane.py [--sim NAME] -- <command...>

The wrapper takes an exclusive lock (MAIRON_NATIVE_LOCK) so native builds,
simulator tests and device installs on the Mac never overlap. With --sim NAME,
it shuts that simulator down afterwards only if the job booted it: a simulator
that was already booted before the job, or any other simulator, is left alone.
It logs start, end and exit to MAIRON_NATIVE_LOG and returns the job's own exit
code. Standard library only.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_DIR = Path.home() / ".cache" / "mairon-native"


def _path(var: str, name: str) -> Path:
    value = os.environ.get(var, "").strip()
    return Path(value).expanduser() if value else DEFAULT_DIR / name


def _log(log_path: Path, message: str) -> None:
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(f"{stamp} pid={os.getpid()} {message}\n")


def _devices(booted_only: bool) -> list[dict]:
    cmd = ["xcrun", "simctl", "list", "devices"]
    if booted_only:
        cmd.append("booted")
    cmd.append("-j")
    out = subprocess.run(cmd, check=True, capture_output=True, text=True).stdout
    data = json.loads(out).get("devices", {})
    return [device for runtime in data.values() for device in runtime]


def _booted_udids() -> set[str]:
    return {d["udid"] for d in _devices(booted_only=True) if d.get("state") == "Booted"}


def _resolve(name: str) -> str:
    matches = sorted({d["udid"] for d in _devices(booted_only=False) if d.get("name") == name})
    if not matches:
        raise SystemExit(f"mairon_native_lane: no simulator named {name!r}")
    if len(matches) > 1:
        raise SystemExit(
            f"mairon_native_lane: simulator name {name!r} is ambiguous ({', '.join(matches)}); rename one"
        )
    return matches[0]


def main(argv: list[str]) -> int:
    if "--" not in argv:
        print("usage: mairon_native_lane.py [--sim NAME] -- <command...>", file=sys.stderr)
        return 2
    split = argv.index("--")
    parser = argparse.ArgumentParser(prog="mairon_native_lane.py")
    parser.add_argument("--sim", help="simulator name to shut down if this job booted it")
    opts = parser.parse_args(argv[:split])
    job = argv[split + 1:]
    if not job:
        print("mairon_native_lane: no command after --", file=sys.stderr)
        return 2

    lock_path = _path("MAIRON_NATIVE_LOCK", "lane.lock")
    log_path = _path("MAIRON_NATIVE_LOG", "lane.log")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    udid = _resolve(opts.sim) if opts.sim else None

    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        before = _booted_udids() if udid else set()
        _log(log_path, f"start sim={opts.sim or '-'} cmd={job!r}")
        try:
            code = subprocess.run(job).returncode
        except OSError as exc:
            print(f"mairon_native_lane: could not run job: {exc}", file=sys.stderr)
            code = 127
        if udid:
            try:
                after = _booted_udids()
                if udid in after and udid not in before:
                    result = subprocess.run(["xcrun", "simctl", "shutdown", udid],
                                            capture_output=True, text=True)
                    if result.returncode:
                        _log(log_path, f"shutdown failed udid={udid} exit={result.returncode}")
                    else:
                        _log(log_path, f"shutdown udid={udid}")
            except (OSError, subprocess.CalledProcessError, ValueError) as exc:
                _log(log_path, f"simulator check failed: {exc}")
        _log(log_path, f"end exit={code}")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
