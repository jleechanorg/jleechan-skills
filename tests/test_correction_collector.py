"""Offline tests for the correction collector (fixed clock, injected GraphQL)."""
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / ".claude/skills/correct/scripts"))
from correction_collector import collect, main  # noqa: E402

NOW = datetime(2026, 12, 14, tzinfo=timezone.utc)
TOKEN = "ghp_abcdefghijklmnopqrstuvwxyz0123456789"
C1, C2 = "2026-10-01T00:00:00Z", "2026-11-01T00:00:00Z"


def git(cwd, *args, date=None):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@x",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@x")
    if date:
        env.update(GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
    r = subprocess.run(["git", "-c", "commit.gpgsign=false", *args], cwd=cwd, env=env,
                       check=True, capture_output=True, text=True)
    return r.stdout.strip()


def days_ago(n):
    return (NOW - timedelta(days=n)).strftime("%Y-%m-%dT%H:%M:%SZ")


def bead(bid, labels, n):
    return {"id": bid, "title": "fix " + bid, "labels": labels,
            "created_at": days_ago(n), "updated_at": days_ago(n)}


def cmt(login, typ, body, url, date="2026-12-05T00:00:00Z"):
    return {"url": url, "body": body, "createdAt": date,
            "author": {"__typename": typ, "login": login}}


def conn(name, nodes, total=None, nxt=None):
    c = {"totalCount": len(nodes) if total is None else total,
         "pageInfo": {"hasNextPage": nxt is not None, "endCursor": nxt}, "nodes": nodes}
    return {"data": {"repository": {"pullRequest": {name: c}}}}


def make_fake(mode="ok"):
    calls = []

    def fake(query, v):
        calls.append(v)
        if mode == "raise_first":
            raise RuntimeError("down")
        if "PRList" in query:
            def pr(n, upd):
                return {"number": n, "url": f"https://x/pull/{n}", "updatedAt": upd}
            if mode == "exhaust":
                nodes, nxt = [pr(2, "2026-12-10T00:00:00Z")], None
                return {"data": {"repository": {"pullRequests": {"totalCount": 1,
                        "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}}}}
            nodes = ([pr(2, "2026-12-10T00:00:00Z"), pr(1, "2026-12-01T00:00:00Z")]
                     if v["cursor"] is None else [pr(9, "2026-06-01T00:00:00Z")])
            nxt = "L1" if v["cursor"] is None else "L2"
            return {"data": {"repository": {"pullRequests": {"totalCount": 500,
                    "pageInfo": {"hasNextPage": True, "endCursor": nxt}, "nodes": nodes}}}}
        name = re.search(r"PRConn_(\w+)", query)[1]
        if v["number"] != 2:
            return conn(name, [])
        if name == "reviewThreads":
            thread = {"id": "T1", "comments": {"totalCount": 1,
                      "pageInfo": {"hasNextPage": False, "endCursor": None},
                      "nodes": [cmt("me", "User", f"never do this {TOKEN}", "https://x/pull/2#t1")]}}
            return conn(name, [thread])
        if name == "reviews":
            return conn(name, [cmt("rabbit", "Bot", "summary", "https://x/pull/2#r1")])
        if v["cursor"] is None:
            return conn(name, [cmt("me", "User", "plain note", "https://x/pull/2#c1")], 2, "C1")
        if mode == "fail_page2":
            raise RuntimeError("boom")
        out = conn(name, [cmt("alice", "User", "other voice", "https://x/pull/2#c2")], 2)
        if mode == "errors":
            out["errors"] = [{"message": "partial failure"}]
        return out
    fake.calls = calls
    return fake


@pytest.fixture
def env(tmp_path):
    origin = tmp_path / "origin"
    origin.mkdir()
    git(origin, "init", "-q", "-b", "main")
    claude = origin / "CLAUDE.md"
    claude.write_text("# Heading\n\n- Rule A (PR #1)\n\nRule B line one\nRule B line two\n")
    (origin / "AGENTS.md").write_text("- Rule A (PR #1)\n")
    git(origin, "add", "-A")
    git(origin, "commit", "-qm", "c1", date=C1)
    claude.write_text(claude.read_text().replace("line two", "line two edited"))
    git(origin, "commit", "-qam", "c2", date=C2)
    r1, r2 = tmp_path / "r1", tmp_path / "r2"
    for r in (r1, r2):
        git(tmp_path, "clone", "-q", str(origin), str(r))
    (r1 / "CLAUDE.md").write_text((r1 / "CLAUDE.md").read_text() + "- Rule X\n")
    m1, m2 = tmp_path / "m1", tmp_path / "m2"
    m1.mkdir()
    m2.mkdir()
    (m1 / "a.md").write_text("---\nname: a\ntype: feedback\n---\nAlways test on dev\n")
    (m1 / "c.md").write_text("---\nname: c\ntype: project\n---\nnot feedback\n")
    (m2 / "b.md").write_text("---\nname: b\nmetadata:\n  type: feedback\n---\nNever add gates\n")
    beads = [bead("demo-1", ["demo"], 89), bead("demo-2", ["demo"], 90),
             bead("demo-3", ["demo"], 91), bead("other-1", ["other"], 1)]
    bj = tmp_path / "beads.json"
    bj.write_text(json.dumps(beads))
    return dict(r1=r1, r2=r2, m1=m1, m2=m2, beads=beads, bj=bj, origin=origin, tmp=tmp_path,
                repos=[{"path": r1, "name": "org/demo", "memory_dirs": [m1, m2]}])


def run(env, fake, **kw):
    return collect(repos=env["repos"], beads_json=env["beads"], since_days=90, github=fake,
                   human_logins={"me"}, now=NOW, **kw)


def by(rows, source):
    return [r for r in rows if r["source"] == source]


def test_collect_all_sources(env):
    out = run(env, make_fake())
    rows = out["rows"]
    for r in rows:
        assert set(r) == {"id", "repo", "source", "ref", "date", "date_kind", "author_type",
                          "author_login", "text"}
        assert r["id"] == hashlib.sha256(f"{r['repo']}|{r['source']}|{r['ref']}".encode()).hexdigest()
    ins = by(rows, "instruction")
    assert len(ins) == 3
    assert not any("Heading" in r["text"] or "Rule X" in r["text"] for r in ins)
    assert sum(r["ref"].startswith("CLAUDE.md:") for r in ins) == 2
    ruleb = next(r for r in ins if "Rule B" in r["text"])
    assert ruleb["date"] == C1 and ruleb["date_kind"] == "written"
    assert len(by(rows, "memory")) == 2
    beads = by(rows, "bead")
    assert sorted(r["ref"] for r in beads) == ["demo-1", "demo-2"]
    assert all(r["date_kind"] == "occurred" for r in beads)
    cm = by(rows, "pr_comment")
    mine = next(r for r in cm if r["author_login"] == "me" and "never do this" in r["text"])
    assert mine["author_type"] == "human" and TOKEN not in mine["text"] and "[REDACTED]" in mine["text"]
    assert next(r for r in cm if r["author_login"] == "alice")["author_type"] == "unknown"
    assert not any(r["author_type"] == "bot" for r in rows)
    assert [r["author_login"] for r in out["corroboration"]] == ["rabbit"]
    assert out["corroboration"][0]["author_type"] == "bot"
    rec = out["receipt"]["repos"]["org/demo"]
    assert rec["sha"] == git(env["r1"], "rev-parse", "origin/main")
    gh = rec["github"]
    assert out["receipt"]["github"] == "complete" and gh["status"] == "complete"
    assert gh["pr_list"]["complete"] is True and gh["pr_list"]["reason"] == "cutoff"
    assert gh["pr_list"]["total_count"] == 500
    assert gh["connections"] and all(c["expected"] == c["fetched"] for c in gh["connections"])
    assert rec["memory"]["status"] == "complete"


def test_partial_nested_page(env):
    out = run(env, make_fake("fail_page2"))
    assert len(by(out["rows"], "instruction")) == 3 and len(by(out["rows"], "bead")) == 2
    assert len(by(out["rows"], "pr_comment")) == 2
    assert out["receipt"]["github"] == "partial"
    part = out["receipt"]["repos"]["org/demo"]["github"]["partial"]
    assert part == [{"pr_number": 2, "connection": "comments", "cursor": "C1"}]


def test_unavailable(env):
    out = run(env, make_fake("raise_first"))
    assert out["receipt"]["github"] == "unavailable"
    assert len(by(out["rows"], "instruction")) == 3 and not by(out["rows"], "pr_comment")


def test_pr_list_exhausted(env):
    out = run(env, make_fake("exhaust"))
    pl = out["receipt"]["repos"]["org/demo"]["github"]["pr_list"]
    assert pl["complete"] is True and pl["reason"] == "exhausted"


def test_data_with_errors_kept(env):
    out = run(env, make_fake("errors"))
    assert any(r["author_login"] == "alice" for r in out["rows"])
    gh = out["receipt"]["repos"]["org/demo"]["github"]
    assert gh["status"] == "partial" and gh["errors"]
    assert any(c["connection"] == "comments" and c["status"] == "partial" for c in gh["connections"])


def cli(env, extra, capsys, fake=None):
    receipt = env["tmp"] / "receipt.json"
    argv = ["--repo", str(env["r1"]), "--repo-name", "org/demo", "--memory-dir", str(env["m1"]),
            "--memory-dir", str(env["m2"]), "--repo", str(env["r2"]), "--repo-name", "org/other",
            "--beads-json", str(env["bj"]), "--human-login", "me", "--receipt", str(receipt),
            "--corroboration", str(env["tmp"] / "bots.jsonl"), *extra]
    assert main(argv, github=fake or make_fake(), now=NOW) == 0
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    return rows, json.loads(receipt.read_text())


def test_cli(env, capsys):
    rows, rec = cli(env, ["--since-days", "90", "--with-github"], capsys)
    assert set(rec["repos"]) == {"org/demo", "org/other"}
    assert rec["repos"]["org/demo"]["memory"]["status"] == "complete"
    assert rec["repos"]["org/other"]["memory"]["status"] == "missing"
    assert len(by([r for r in rows if r["repo"] == "org/demo"], "memory")) == 2
    assert not by([r for r in rows if r["repo"] == "org/other"], "memory")
    assert by(rows, "pr_comment") and rec["github"] != "skipped"
    bots = (env["tmp"] / "bots.jsonl").read_text().splitlines()
    assert len(bots) == 2 and {json.loads(b)["author_type"] for b in bots} == {"bot"}  # one per repo
    rows2, _ = cli(env, ["--since-days", "90", "--with-github"], capsys)
    assert [r["id"] for r in rows] == [r["id"] for r in rows2]
    kinds = {(r["source"], r["date_kind"]) for r in rows}
    assert {("bead", "occurred"), ("pr_comment", "occurred"),
            ("instruction", "written"), ("memory", "written")} <= kinds
    rows3, rec3 = cli(env, ["--since-days", "90"], capsys)
    assert rec3["github"] == "skipped" and not by(rows3, "pr_comment")
    rows4, _ = cli(env, ["--since", "2026-09-15T00:00:00Z"], capsys)
    assert sorted(r["ref"] for r in by(rows4, "bead") if r["repo"] == "org/demo") == ["demo-1", "demo-2"]
