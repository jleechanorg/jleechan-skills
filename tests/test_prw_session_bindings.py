"""Session-to-PR binding ledger join."""

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from scripts.prw_session_bindings import binding_at, binding_record_at, build_branch_pr_map, load


def T(h, m=0):
    return datetime(2026, 11, 9, h, m, tzinfo=timezone.utc)


def rec(ts, kind, session="s1", **kw):
    r = {"v": 1, "ts": ts, "runtime": "claude", "session_id": session, "kind": kind}
    r.update(kw)
    return r


def pr(ts, number=42, session="s1", repo="acme/app", branch="feat"):
    return rec(ts, "pr_binding", session, pr=f"{repo}#{number}", repo=repo, branch=branch)


class SessionBindingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "ledger.jsonl"

    def index(self, records, extra_lines=(), branch_pr_map=None):
        lines = [json.dumps(r) if isinstance(r, dict) else r for r in records]
        self.path.write_text("\n".join(list(lines) + list(extra_lines)) + "\n")
        return load([self.path], branch_pr_map=branch_pr_map)

    def test_window_start(self):
        idx, _ = self.index([pr("2026-11-09T10:00:00Z")])
        self.assertIsNone(binding_at(idx, "s1", T(9, 59)))
        self.assertEqual(binding_at(idx, "s1", T(10, 0)), "acme/app#42")
        self.assertEqual(binding_at(idx, "s1", T(10, 5)), "acme/app#42")

    def test_second_binding_replaces(self):
        idx, _ = self.index([pr("2026-11-09T10:00:00Z"), pr("2026-11-09T11:00:00Z", 43)])
        self.assertEqual(binding_at(idx, "s1", T(10, 59)), "acme/app#42")
        self.assertEqual(binding_at(idx, "s1", T(11, 0)), "acme/app#43")

    def test_record_carries_ledger_ts_and_source(self):
        idx, _ = self.index([pr("2026-11-09T10:00:00Z") | {"source": "gh_pr_create"},
                             pr("2026-11-09T11:00:00Z", 43) | {"source": "gh_pr_checkout"}])
        self.assertEqual(binding_record_at(idx, "s1", T(10, 5)),
                         ("acme/app#42", "2026-11-09T10:00:00Z", "gh_pr_create"))
        self.assertEqual(binding_record_at(idx, "s1", T(11, 5)),
                         ("acme/app#43", "2026-11-09T11:00:00Z", "gh_pr_checkout"))
        self.assertIsNone(binding_record_at(idx, "s1", T(9)))

    def test_branch_other_same_repo_clears(self):
        idx, _ = self.index([pr("2026-11-09T10:00:00Z"),
                             rec("2026-11-09T10:30:00Z", "branch", repo="acme/app", branch="other")])
        self.assertEqual(binding_at(idx, "s1", T(10, 29)), "acme/app#42")
        self.assertIsNone(binding_at(idx, "s1", T(10, 30)))

    def test_branch_other_repo_clears(self):
        idx, _ = self.index([pr("2026-11-09T10:00:00Z"),
                             rec("2026-11-09T10:30:00Z", "branch", repo="acme/lib", branch="feat")])
        self.assertIsNone(binding_at(idx, "s1", T(10, 31)))

    def test_branch_same_keeps(self):
        idx, _ = self.index([pr("2026-11-09T10:00:00Z"),
                             rec("2026-11-09T10:30:00Z", "branch", repo="acme/app", branch="feat")])
        self.assertEqual(binding_at(idx, "s1", T(11)), "acme/app#42")

    def test_unknown_branch_on_either_side_clears(self):
        no_branch = rec("2026-11-09T10:00:00Z", "pr_binding", pr="acme/app#42", repo="acme/app")
        for first, later in ((no_branch, rec("2026-11-09T10:30:00Z", "branch", repo="acme/app", branch="feat")),
                             (pr("2026-11-09T10:00:00Z"), rec("2026-11-09T10:30:00Z", "branch", repo="acme/app"))):
            with self.subTest(first=first, later=later):
                idx, _ = self.index([first, later])
                self.assertEqual(binding_at(idx, "s1", T(10, 29)), "acme/app#42")
                self.assertIsNone(binding_at(idx, "s1", T(10, 30)))

    def test_rebind_after_clear(self):
        idx, _ = self.index([pr("2026-11-09T10:00:00Z"),
                             rec("2026-11-09T10:30:00Z", "branch", repo="acme/app", branch="other"),
                             pr("2026-11-09T11:00:00Z", 50, branch="other")])
        self.assertIsNone(binding_at(idx, "s1", T(10, 45)))
        self.assertEqual(binding_at(idx, "s1", T(11, 1)), "acme/app#50")

    def test_start_and_stop_ignored(self):
        idx, _ = self.index([pr("2026-11-09T10:00:00Z"),
                             rec("2026-11-09T10:10:00Z", "session_start", repo="acme/lib", branch="x"),
                             rec("2026-11-09T10:20:00Z", "stop", repo="acme/lib", branch="y")])
        self.assertEqual(binding_at(idx, "s1", T(11)), "acme/app#42")

    def test_other_session_and_unknown(self):
        idx, _ = self.index([pr("2026-11-09T10:00:00Z")])
        self.assertIsNone(binding_at(idx, "s2", T(11)))
        self.assertIsNone(binding_at(idx, "", T(11)))
        self.assertIsNone(binding_at(idx, None, T(11)))

    def test_out_of_order(self):
        idx, _ = self.index([rec("2026-11-09T10:30:00Z", "branch", repo="acme/app", branch="other"),
                             pr("2026-11-09T10:00:00Z")])
        self.assertEqual(binding_at(idx, "s1", T(10, 15)), "acme/app#42")
        self.assertIsNone(binding_at(idx, "s1", T(10, 45)))

    def test_malformed_counted(self):
        bad = [
            "not json",
            "[1, 2]",
            json.dumps(pr("2026-11-09T10:00:00Z") | {"v": 2}),
            json.dumps(pr("yesterday")),
            json.dumps(pr("2026-11-09T10:00:00Z") | {"pr": "nonsense"}),
        ]
        idx, stats = self.index([pr("2026-11-09T10:00:00Z")], bad)
        self.assertEqual(stats["session_binding_malformed"], 5)
        self.assertEqual(stats["session_binding_records"], 1)
        self.assertEqual(binding_at(idx, "s1", T(11)), "acme/app#42")

    def test_out_of_range_timestamp_is_malformed(self):
        idx, stats = self.index([pr("2026-11-09T10:00:00Z")],
                                [json.dumps(pr("0001-01-01T00:00:00+01:00"))])
        self.assertEqual(stats["session_binding_malformed"], 1)
        self.assertEqual(binding_at(idx, "s1", T(11)), "acme/app#42")

    def test_fork_push_keeps_upstream_binding(self):
        idx, _ = self.index([
            rec("2026-11-09T10:00:00Z", "pr_binding", pr="up/repo#5", repo="me/fork", branch="feat"),
            rec("2026-11-09T10:10:00Z", "branch", repo="me/fork", branch="feat"),
            rec("2026-11-09T10:20:00Z", "branch", repo="Me/Fork", branch="feat"),
        ])
        self.assertEqual(binding_at(idx, "s1", T(10, 30)), "up/repo#5")

    def test_missing_file(self):
        idx, stats = load([Path(self.tmp.name) / "nope.jsonl"])
        self.assertEqual(stats["session_binding_missing_files"], 1)
        self.assertIsNone(binding_at(idx, "s1", T(11)))

    def test_branch_pr_lookup_binds_unique_session_start_and_updates_on_switch(self):
        bmap = build_branch_pr_map([
            {"repo": "acme/app", "number": 42, "headRefName": "feat/x"},
            {"repo": "acme/app", "number": 43, "headRefName": "feat/y"},
        ])
        idx, _ = self.index([
            rec("2026-11-09T09:00:00Z", "session_start", repo="Acme/App", branch="feat/x"),
            rec("2026-11-09T09:30:00Z", "branch", repo="acme/app", branch="feat/x"),
            rec("2026-11-09T10:00:00Z", "branch", repo="acme/app", branch="feat/y"),
            rec("2026-11-09T10:30:00Z", "branch", repo="acme/app", branch="main"),
        ], branch_pr_map=bmap)
        self.assertIsNone(binding_record_at(idx, "s1", T(8, 59)))
        self.assertEqual(
            binding_record_at(idx, "s1", T(9, 45)),
            ("acme/app#42", "2026-11-09T09:00:00Z", "branch_pr_lookup"),
        )
        self.assertEqual(
            binding_record_at(idx, "s1", T(10, 15)),
            ("acme/app#43", "2026-11-09T10:00:00Z", "branch_pr_lookup"),
        )
        self.assertIsNone(binding_record_at(idx, "s1", T(10, 30)))

    def test_branch_pr_lookup_excludes_defaults_ambiguous_and_cross_repo(self):
        prs = [
            {"repo": "acme/app", "number": 1, "headRefName": "main"},
            {"repo": "acme/app", "number": 2, "headRefName": "master"},
            {"repo": "acme/app", "number": 3, "headRefName": "develop"},
            {"repo": "acme/app", "number": 4, "headRefName": "trunk"},
            {"repo": "acme/app", "number": 5, "headRefName": "HEAD"},
            {"repo": "acme/app", "number": 10, "headRefName": "reused"},
            {"repo": "acme/app", "number": 11, "headRefName": "reused"},
            {"repo": "acme/app", "number": 20, "headRefName": "dup-same-pr"},
            {"repo": "Acme/App", "number": 20, "headRefName": "dup-same-pr"},
            {"repo": "other/repo", "number": 99, "headRefName": "shared-name"},
        ]
        bmap = build_branch_pr_map(prs)
        self.assertEqual(bmap, {
            ("acme/app", "dup-same-pr"): "acme/app#20",
            ("other/repo", "shared-name"): "other/repo#99",
        })
        for branch in ("main", "master", "develop", "trunk", "HEAD", "reused", "shared-name"):
            with self.subTest(branch=branch):
                idx, _ = self.index(
                    [rec("2026-11-09T09:00:00Z", "session_start", repo="acme/app", branch=branch)],
                    branch_pr_map=bmap,
                )
                self.assertIsNone(binding_at(idx, "s1", T(9, 5)))
        idx_dup, _ = self.index(
            [rec("2026-11-09T09:00:00Z", "session_start", repo="acme/app", branch="dup-same-pr")],
            branch_pr_map=bmap,
        )
        self.assertEqual(binding_at(idx_dup, "s1", T(9, 5)), "acme/app#20")

    def test_direct_pr_binding_precedes_branch_pr_lookup(self):
        bmap = {("acme/app", "feat"): "acme/app#42", ("acme/app", "next"): "acme/app#43"}
        idx, _ = self.index([
            rec("2026-11-09T09:00:00Z", "session_start", repo="acme/app", branch="feat"),
            pr("2026-11-09T09:30:00Z", 99, repo="acme/app", branch="feat") | {"source": "gh_pr_create"},
            rec("2026-11-09T09:45:00Z", "branch", repo="acme/app", branch="feat"),
            rec("2026-11-09T10:00:00Z", "branch", repo="acme/app", branch="next"),
        ], branch_pr_map=bmap)
        self.assertEqual(
            binding_record_at(idx, "s1", T(9, 15)),
            ("acme/app#42", "2026-11-09T09:00:00Z", "branch_pr_lookup"),
        )
        self.assertEqual(
            binding_record_at(idx, "s1", T(9, 50)),
            ("acme/app#99", "2026-11-09T09:30:00Z", "gh_pr_create"),
        )
        self.assertEqual(
            binding_record_at(idx, "s1", T(10, 5)),
            ("acme/app#43", "2026-11-09T10:00:00Z", "branch_pr_lookup"),
        )


if __name__ == "__main__":
    unittest.main()
