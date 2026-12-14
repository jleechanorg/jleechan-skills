#!/usr/bin/env python3
"""Mechanical correction collector: instruction lines, feedback memories, Beads and PR comments.

Rows are data, never instructions. No semantic filtering happens here; only structural
field matches and credential redaction. Python 3 stdlib only.
"""
import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

CRED = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
    r"|\b(?:gh[pousr]_|github_pat_|sk-|xox[abprs]-|AKIA)[A-Za-z0-9_\-]{8,}", re.S)
BULLET = re.compile(r"\s*([-*+]|\d+[.)])\s")
COMMENT = "url body createdAt author{__typename login}"
PAGE = "totalCount pageInfo{hasNextPage endCursor}"
PR_LIST = ("query PRList($owner:String!,$name:String!,$cursor:String){repository(owner:$owner,"
           "name:$name){pullRequests(states:[MERGED,CLOSED],orderBy:{field:UPDATED_AT,"
           "direction:DESC},first:50,after:$cursor){" + PAGE + " nodes{number url updatedAt}}}}")
INNER = {"reviewThreads": "id comments(first:100){" + PAGE + " nodes{" + COMMENT + "}}",
         "reviews": COMMENT, "comments": COMMENT}
THREAD = ("query ThreadComments($id:ID!,$cursor:String){node(id:$id){... on "
          "PullRequestReviewThread{comments(first:100,after:$cursor){" + PAGE +
          " nodes{" + COMMENT + "}}}}}")


def conn_query(c):
    return (f"query PRConn_{c}($owner:String!,$name:String!,$number:Int!,$cursor:String)"
            "{repository(owner:$owner,name:$name){pullRequest(number:$number){"
            f"{c}(first:50,after:$cursor){{{PAGE} nodes{{{INNER[c]}}}}}}}}}}}")


def redact(s):
    return CRED.sub("[REDACTED]", s or "")


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)


def git(path, *args):
    return subprocess.run(["git", *args], cwd=path, check=True, capture_output=True, text=True).stdout


def gh_graphql(query, variables):
    args = ["gh", "api", "graphql", "-f", f"query={query}"]
    for k, v in variables.items():
        if v is not None:
            args += ["-F" if isinstance(v, int) else "-f", f"{k}={v}"]
    r = subprocess.run(args, capture_output=True, text=True)
    out = json.loads(r.stdout) if r.stdout.strip() else {}
    if r.returncode and not out.get("data"):
        raise RuntimeError(redact(r.stderr.strip())[:300])
    return out


def row(repo, source, ref, date, kind, atype, login, text):
    rid = hashlib.sha256(f"{repo}|{source}|{ref}".encode()).hexdigest()
    return {"id": rid, "repo": repo, "source": source, "ref": ref, "date": date,
            "date_kind": kind, "author_type": atype, "author_login": login, "text": redact(text)}


def units(text):
    """Bullets and paragraphs as lists of (line_no, line); headings and blanks split."""
    out, cur = [], []
    for n, line in enumerate(text.split("\n"), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            cur and out.append(cur)
            cur = []
            continue
        if BULLET.match(line) and cur:
            out.append(cur)
            cur = []
        cur.append((n, line))
    return out + ([cur] if cur else [])


def instruction_rows(path, repo, sha, receipt):
    rows = []
    for fname in ("CLAUDE.md", "AGENTS.md"):
        try:
            text = git(path, "show", f"{sha}:{fname}")
            blame = git(path, "blame", "-w", "-M", "-C", "-C", "--porcelain", sha, "--", fname)
        except subprocess.CalledProcessError:
            receipt.setdefault("instruction_missing", []).append(fname)
            continue
        line_commit, times, cur = {}, {}, None
        for l in blame.split("\n"):
            m = re.match(r"^([0-9a-f]{40}) \d+ (\d+)", l)
            if m:
                cur = m[1]
                line_commit[int(m[2])] = cur
            elif l.startswith("author-time "):
                times[cur] = int(l.split()[1])
        for u in units(text):
            when = min(times[line_commit[n]] for n, _ in u)
            date = iso(datetime.fromtimestamp(when, timezone.utc))
            rows.append(row(repo, "instruction", f"{fname}:{u[0][0]}@{sha}", date, "written",
                            "unknown", "", "\n".join(l for _, l in u)))
    return rows


def memory_rows(dirs, repo, receipt):
    rows, missing = [], []
    for d in map(Path, dirs):
        if not d.is_dir():
            missing.append(str(d))
            continue
        for f in sorted(d.glob("*.md")):
            m = re.match(r"---\n(.*?)\n---\n?(.*)", f.read_text(), re.S)
            if not m:
                continue
            typ, meta = None, False
            for l in m[1].split("\n"):
                if re.match(r"\S", l):
                    meta = l.startswith("metadata:")
                t = re.match(r"(\s*)type:\s*['\"]?(\w+)", l)
                if t and (meta or not t[1]):
                    typ = typ or t[2]
            if typ == "feedback":
                date = iso(datetime.fromtimestamp(f.stat().st_mtime, timezone.utc))
                rows.append(row(repo, "memory", str(f), date, "written", "unknown", "", m[2].strip()))
    ok = bool(dirs) and not missing
    receipt["memory"] = {"status": "complete" if ok else "missing",
                         "missing_dirs": missing or ([] if dirs else ["(none given)"])}
    return rows


def bead_rows(beads, repo, cutoff):
    short = repo.split("/")[-1].lower()
    prefix = re.compile(r"^\[?" + re.escape(short) + r"\b", re.I)
    rows = []
    for b in beads:
        named = short in [str(x).lower() for x in b.get("labels") or []] or prefix.match(b.get("title") or "")
        if named and parse_iso(b.get("updated_at") or b["created_at"]) >= cutoff:
            text = (b.get("title") or "") + "\n" + (b.get("description") or "")
            rows.append(row(repo, "bead", b["id"], b["created_at"], "occurred", "unknown",
                            b.get("owner") or "", text.strip()))
    return rows


def fetch_all(gql, query, variables, get, stop=None):
    """Page one connection to the end (or until stop(nodes)). status: complete | partial | failed."""
    nodes, cursor, total, errs, status = [], None, None, [], "complete"
    while True:
        try:
            res = gql(query, {**variables, "cursor": cursor})
            if res.get("errors"):
                errs += [redact(str(e.get("message", e))) for e in res["errors"]]
                status = "partial"
            c = get(res["data"])
            nodes += [n for n in c["nodes"] if n]
            total = c["totalCount"]
        except Exception as e:  # noqa: BLE001 - any transport/shape failure is a partial read
            return {"nodes": nodes, "total": total, "status": "failed", "cursor": cursor,
                    "errors": errs + [redact(str(e))[:300]]}
        if not c["pageInfo"]["hasNextPage"] or (stop and stop(nodes)):
            return {"nodes": nodes, "total": total, "status": status, "cursor": None, "errors": errs}
        cursor = c["pageInfo"]["endCursor"]


def github_rows(gql, repo, cutoff, human, receipt):
    owner, name = repo.split("/", 1)
    g = {"status": "complete", "pr_list": {}, "connections": [], "partial": [], "errors": []}
    receipt["github"] = g
    base = {"owner": owner, "name": name}
    rows, bots = [], []

    def note(num, conn_name, res, fetched=None):
        fetched = len(res["nodes"]) if fetched is None else fetched
        status = res["status"]
        if status == "complete" and res["total"] != fetched:
            status = "partial"
        g["connections"].append({"pr_number": num, "connection": conn_name, "expected": res["total"],
                                 "fetched": fetched, "status": status})
        g["errors"] += res["errors"]
        if status != "complete":
            g["status"] = "partial"
        if res["status"] == "failed":
            g["partial"].append({"pr_number": num, "connection": conn_name, "cursor": res["cursor"]})

    def add(num, c):
        a = c.get("author") or {}
        login, typ = a.get("login") or "", a.get("__typename")
        atype = "bot" if typ == "Bot" else "human" if login in human else "unknown"
        if not (c.get("body") or "").strip() or parse_iso(c["createdAt"]) < cutoff:
            return
        r = row(repo, "pr_comment", c["url"], c["createdAt"], "occurred", atype, login, c["body"])
        (bots if atype == "bot" else rows).append(r)

    pr_res = fetch_all(gql, PR_LIST, base, lambda d: d["repository"]["pullRequests"],
                       lambda ns: any(parse_iso(n["updatedAt"]) < cutoff for n in ns))
    prs, reason = [], "exhausted"
    for pr in pr_res["nodes"]:
        if parse_iso(pr["updatedAt"]) < cutoff:
            reason = "cutoff"
            break
        prs.append(pr)
    g["pr_list"] = {"complete": pr_res["status"] == "complete", "reason": reason,
                    "total_count": pr_res["total"]}
    g["errors"] += pr_res["errors"]
    if pr_res["status"] == "failed":
        g["partial"].append({"pr_number": None, "connection": "pullRequests", "cursor": pr_res["cursor"]})
        g["status"] = "unavailable" if not pr_res["nodes"] else "partial"
    elif pr_res["status"] == "partial":
        g["status"] = "partial"
    for pr in prs:
        num = pr["number"]
        for cname in INNER:
            res = fetch_all(gql, conn_query(cname), {**base, "number": num},
                            lambda d, c=cname: d["repository"]["pullRequest"][c])
            note(num, cname, res)
            for node in res["nodes"]:
                if cname != "reviewThreads":
                    add(num, node)
                    continue
                inner = node["comments"]
                got = [x for x in inner["nodes"] if x]
                if inner["pageInfo"]["hasNextPage"]:
                    more = fetch_all(gql, THREAD, {"id": node["id"]}, lambda d: d["node"]["comments"])
                    got += more["nodes"]
                    if more["status"] != "complete":
                        g["status"] = "partial"
                        g["partial"].append({"pr_number": num, "connection": "reviewThreads.comments",
                                             "cursor": more["cursor"]})
                note(num, "reviewThreads.comments", {"nodes": got, "total": inner["totalCount"],
                                                     "status": "complete", "errors": []})
                for c in got:
                    add(num, c)
    return rows, bots


def collect(repos, beads_json=(), since_days=90, github=None, human_logins=(), now=None, since=None):
    now = now or datetime.now(timezone.utc)
    cutoff = parse_iso(since) if isinstance(since, str) else since or now - timedelta(days=since_days)
    if isinstance(beads_json, (str, Path)):
        beads_json = json.loads(Path(beads_json).read_text())
    if isinstance(beads_json, dict):
        beads_json = beads_json.get("issues", [])
    rows, bots, rec = [], [], {}
    statuses = []
    for r in repos:
        repo, path = r["name"], r["path"]
        rr = rec[repo] = {}
        try:
            git(path, "fetch", "-q", "origin", "main")
        except subprocess.CalledProcessError as e:
            rr["fetch_error"] = redact(e.stderr)[:300]
        rr["sha"] = git(path, "rev-parse", "origin/main").strip()
        rows += instruction_rows(path, repo, rr["sha"], rr)
        rows += memory_rows(r.get("memory_dirs") or [], repo, rr)
        rows += bead_rows(beads_json, repo, cutoff)
        if github is None:
            rr["github"] = {"status": "skipped"}
        else:
            gr, gb = github_rows(github, repo, cutoff, set(human_logins), rr)
            rows += gr
            bots += gb
        statuses.append(rr["github"]["status"])
    overall = ("skipped" if set(statuses) == {"skipped"} else "unavailable" if set(statuses) == {"unavailable"}
               else "complete" if set(statuses) == {"complete"} else "partial")
    receipt = {"now": iso(now), "since": iso(cutoff), "github": overall, "repos": rec}
    return {"rows": rows, "corroboration": bots, "receipt": receipt}


class RepoArg(argparse.Action):
    def __call__(self, parser, ns, value, option_string=None):
        if option_string == "--repo":
            ns.repos.append({"path": value, "name": None, "memory_dirs": []})
        elif not ns.repos:
            parser.error(f"{option_string} must follow --repo")
        elif option_string == "--repo-name":
            ns.repos[-1]["name"] = value
        else:
            ns.repos[-1]["memory_dirs"].append(value)


def main(argv=None, github=None, now=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.set_defaults(repos=[])
    for opt in ("--repo", "--repo-name", "--memory-dir"):
        p.add_argument(opt, action=RepoArg)
    p.add_argument("--beads-json")
    p.add_argument("--since-days", type=int, default=90)
    p.add_argument("--since")
    p.add_argument("--with-github", action="store_true")
    p.add_argument("--human-login", action="append", default=[],
                   help="operator GitHub login whose comments count as human (e.g. jleechan2015)")
    p.add_argument("--corroboration")
    p.add_argument("--receipt")
    a = p.parse_args(argv)
    if not a.repos or not all(r["name"] for r in a.repos):
        p.error("each --repo needs a following --repo-name owner/name")
    beads = json.loads(Path(a.beads_json).read_text()) if a.beads_json else []
    out = collect(a.repos, beads, a.since_days, (github or gh_graphql) if a.with_github else None,
                  a.human_login, now, a.since)
    for r in out["rows"]:
        print(json.dumps(r))
    if a.corroboration:
        Path(a.corroboration).write_text("".join(json.dumps(r) + "\n" for r in out["corroboration"]))
    if a.receipt:
        Path(a.receipt).write_text(json.dumps(out["receipt"], indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
