"""Read the last assistant sentence from selected Linux tmux Codex workers."""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path


def last_sentence(text):
    lines = [
        line
        for line in text.splitlines()
        if not re.fullmatch(r"`?/[^\s`]+`?", line.strip())
    ]
    text = " ".join(" ".join(lines).split())
    return re.split(r"(?<=[.!?])\s+", text)[-1]


def summarize(path):
    result = {
        "sentence": "",
        "timestamp": None,
        "last_tool": None,
        "event": None,
        "model": None,
        "effort": None,
    }
    with path.open("rb") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except (ValueError, UnicodeError):
                continue  # A live writer can be partway through the last line.
            data = row.get("payload", {})
            kind = data.get("type")
            if row.get("type") == "turn_context":
                result.update(model=data.get("model"), effort=data.get("effort"))
            elif (
                row.get("type") == "response_item"
                and kind == "message"
                and data.get("role") == "assistant"
            ):
                text = " ".join(part.get("text", "") for part in data["content"])
                if text.strip():
                    result.update(
                        sentence=last_sentence(text),
                        timestamp=row["timestamp"],
                        event="message",
                    )
            elif kind in ("function_call_output", "custom_tool_call_output"):
                result.update(last_tool=row["timestamp"], event=kind)
            elif kind in ("task_started", "task_complete", "turn_aborted"):
                result["event"] = kind
    return result


def transcript(pid, cwd):
    # tmux may start Codex directly or under a wrapper shell.
    pending = [pid]
    while pending:
        matches = set()
        children = []
        for current in pending:
            proc = Path("/proc") / current
            try:
                children.extend(
                    (proc / "task" / current / "children").read_text().split()
                )
                if (proc / "comm").read_text().strip() != "codex":
                    continue
                # A background CLI can share both the tty and the checkout.
                stat = (proc / "stat").read_text().rsplit(") ", 1)[1].split()
                if os.getpgid(int(current)) != int(stat[5]):
                    continue
                for fd in (proc / "fd").iterdir():
                    path = fd.resolve()
                    if not path.match("rollout-*.jsonl") or not path.is_file():
                        continue
                    with path.open("rb") as stream:
                        meta = json.loads(stream.readline())["payload"]
                    if meta.get("source") == "cli" and meta.get("cwd") == cwd:
                        matches.add(path)
            except (FileNotFoundError, ProcessLookupError):
                continue
        if len(matches) == 1:
            return matches.pop()
        if matches:
            raise ValueError("multiple matching CLI transcripts")
        pending = children
    raise ValueError("no matching open CLI transcript")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sessions", nargs="+", help="exact tmux session names")
    args = parser.parse_args()
    fmt = "#{session_name}\t#{pane_id}\t#{pane_pid}\t#{pane_dead}\t#{pane_current_path}"
    try:
        panes = subprocess.check_output(
            ["tmux", "list-panes", "-a", "-F", fmt], text=True,
            stderr=subprocess.PIPE,
        )
    except FileNotFoundError:
        print("error: tmux executable not found", file=sys.stderr)
        return 2
    except subprocess.CalledProcessError as error:
        print(f"error: tmux pane listing failed (exit {error.returncode})", file=sys.stderr)
        return 2
    missing = set(args.sessions)
    failed = False
    for line in panes.splitlines():
        session, pane, pid, dead, cwd = line.split("\t", 4)
        if session not in args.sessions:
            continue
        missing.discard(session)
        row = {"session": session, "pane": pane, "cwd": cwd, "pid": pid}
        try:
            if dead != "0":
                raise ValueError("dead pane")
            path = transcript(pid, cwd)
            row.update(summarize(path), size=path.stat().st_size, rollout=path.name)
            if not row["timestamp"]:
                raise ValueError("no assistant message")
        except (OSError, ValueError, KeyError) as error:
            row["error"] = str(error)
            failed = True
        print(json.dumps(row, ensure_ascii=False))
    for name in sorted(missing):
        print(json.dumps({"session": name, "error": "missing session"}))
    return int(failed or bool(missing))


if __name__ == "__main__":
    raise SystemExit(main())
