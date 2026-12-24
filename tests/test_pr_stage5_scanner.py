import hashlib
import json
import plistlib
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import pr_owner_nudger  # noqa: E402
import pr_stage5_scanner as scanner  # noqa: E402

HEAD_SHA = "a" * 40
NEW_SHA = "b" * 40
NOW_EPOCH = 1_766_509_200.0  # 2025-12-23T17:00:00Z
OLD_COMMIT_ISO = "2025-12-23T16:40:00Z"  # 20 min before NOW_EPOCH
RECENT_COMMIT_ISO = "2025-12-23T16:50:00Z"  # 10 min before NOW_EPOCH
EXACT_15M_COMMIT_ISO = "2025-12-23T16:45:00Z"  # exactly 15 min before NOW_EPOCH


def _stage5_body(head_sha=HEAD_SHA, extra=""):
    return (
        "## PR Stage\n"
        "status: FINAL_READY\n"
        f"candidate: {head_sha}\n"
        "owner: codex\n"
        "next_action: none\n"
        f"{extra}"
    )


def _pr_node(
    *,
    number=101,
    title="feat: clean change",
    body="",
    state="OPEN",
    is_draft=False,
    head_sha=HEAD_SHA,
    labels=(),
    files=None,
    mergeable="MERGEABLE",
    merge_state="CLEAN",
    review_decision="APPROVED",
    checks=None,
    files_truncated=False,
    labels_truncated=False,
    committed_date=OLD_COMMIT_ISO,
):
    if files is None:
        files = [{"path": "src/app.py", "additions": 20, "deletions": 10}]
    if checks is None:
        checks = [{"name": "ci", "status": "COMPLETED", "conclusion": "SUCCESS"}]
    commit_obj = {
        "oid": head_sha,
        "statusCheckRollup": {
            "contexts": {
                "pageInfo": {"hasNextPage": False},
                "nodes": checks,
            }
        },
    }
    if committed_date is not None:
        commit_obj["committedDate"] = committed_date
    return {
        "number": number,
        "title": title,
        "body": body,
        "state": state,
        "isDraft": is_draft,
        "url": f"https://github.com/jleechanorg/demo/pull/{number}",
        "headRefName": "feat/demo",
        "headRefOid": head_sha,
        "baseRefName": "main",
        "mergeable": mergeable,
        "mergeStateStatus": merge_state,
        "reviewDecision": review_decision,
        "labels": {
            "nodes": [{"name": name} for name in labels],
            "pageInfo": {"hasNextPage": labels_truncated},
        },
        "files": {
            "nodes": files,
            "pageInfo": {"hasNextPage": files_truncated},
        },
        "commits": {"nodes": [{"commit": commit_obj}]},
    }


def _ok_proc(stdout=""):
    return subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")


def _fail_proc(returncode=1, stderr="boom"):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout="", stderr=stderr)


class ClassificationTest(unittest.TestCase):
    def test_needs_cloud_review_when_stage5_missing(self):
        node = _pr_node(body="No stage block yet", labels=("stage:4-review",), committed_date=EXACT_15M_COMMIT_ISO)
        finding = scanner.classify_pr("jleechanorg/demo", node, now=NOW_EPOCH)
        self.assertEqual(finding["classification"], scanner.NEEDS_CLOUD_REVIEW)
        self.assertEqual(finding["reason"], "missing_stage5_review_receipt")
        self.assertEqual(finding["prod_lines"], 30)
        self.assertEqual(finding["idle_seconds"], 900.0)
        self.assertFalse(finding["non_prod_only"])

    def test_waiting_grace_under_15m_then_needs_cloud_review(self):
        recent = _pr_node(body="No stage block yet", labels=("stage:4-review",), committed_date=RECENT_COMMIT_ISO)
        finding = scanner.classify_pr("jleechanorg/demo", recent, now=NOW_EPOCH)
        self.assertEqual(finding["classification"], scanner.WAITING_GRACE)
        self.assertEqual(finding["reason"], "review_idle_grace_window")
        self.assertEqual(finding["idle_seconds"], 600.0)
        self.assertNotIn(scanner.WAITING_GRACE, scanner.ACTIONABLE_CLASSES)

        # At exact threshold (15 min) it promotes to NEEDS_CLOUD_REVIEW.
        exact = _pr_node(body="No stage block yet", labels=("stage:4-review",), committed_date=EXACT_15M_COMMIT_ISO)
        promoted = scanner.classify_pr("jleechanorg/demo", exact, now=NOW_EPOCH)
        self.assertEqual(promoted["classification"], scanner.NEEDS_CLOUD_REVIEW)
        self.assertEqual(promoted["reason"], "missing_stage5_review_receipt")

        # Configurable shorter review_idle_minutes promotes immediately.
        custom = scanner.classify_pr("jleechanorg/demo", recent, now=NOW_EPOCH, review_idle_minutes=5)
        self.assertEqual(custom["classification"], scanner.NEEDS_CLOUD_REVIEW)

        # review_idle_minutes=0 disables the grace window even for fresh commits.
        disabled = scanner.classify_pr("jleechanorg/demo", recent, now=NOW_EPOCH, review_idle_minutes=0)
        self.assertEqual(disabled["classification"], scanner.NEEDS_CLOUD_REVIEW)

    def test_missing_commit_timestamp_fails_safe_to_needs_cloud_review(self):
        node = _pr_node(body="No stage block yet", labels=("stage:4-review",), committed_date=None)
        finding = scanner.classify_pr("jleechanorg/demo", node, now=NOW_EPOCH)
        self.assertEqual(finding["classification"], scanner.NEEDS_CLOUD_REVIEW)
        self.assertEqual(finding["reason"], "missing_stage5_review_receipt_commit_time_unavailable")
        self.assertIsNone(finding["last_commit_at"])

    def test_invalid_review_idle_minutes_rejected(self):
        node = _pr_node(body="No stage block yet")
        for bad in (-1, float("nan"), float("inf"), True, "15"):
            with self.assertRaises(ValueError):
                scanner.classify_pr("jleechanorg/demo", node, now=NOW_EPOCH, review_idle_minutes=bad)

    def test_auto_merge_eligible_docs_ci_tests_logging_only(self):
        node = _pr_node(
            body=_stage5_body(),
            labels=("stage:5-final-approval",),
            files=[
                {"path": "docs/guide.md", "additions": 200, "deletions": 100},
                {"path": ".github/workflows/ci.yml", "additions": 10, "deletions": 2},
                {"path": "./.github/workflows/lint.yml", "additions": 5, "deletions": 1},
                {"path": "tests/test_guide.py", "additions": 50, "deletions": 5},
                {"path": "logging/audit.py", "additions": 20, "deletions": 0},
            ],
        )
        finding = scanner.classify_pr("jleechanorg/demo", node)
        self.assertEqual(finding["classification"], scanner.AUTO_MERGE_ELIGIBLE)
        self.assertEqual(finding["reason"], "docs_ci_tests_logging_only")
        self.assertEqual(finding["prod_lines"], 0)
        self.assertTrue(finding["non_prod_only"])

    def test_auto_merge_eligible_prod_lines_at_threshold_150(self):
        node = _pr_node(
            body=_stage5_body(),
            labels=("stage:5-final-approval",),
            files=[{"path": "src/service.py", "additions": 100, "deletions": 50}],
        )
        finding = scanner.classify_pr("jleechanorg/demo", node)
        self.assertEqual(finding["classification"], scanner.AUTO_MERGE_ELIGIBLE)
        self.assertEqual(finding["reason"], "prod_lines_le_150")
        self.assertEqual(finding["prod_lines"], 150)

    def test_needs_human_over_150_prod_lines(self):
        node = _pr_node(
            body=_stage5_body(),
            labels=("stage:5-final-approval",),
            files=[{"path": "src/service.py", "additions": 101, "deletions": 50}],
        )
        finding = scanner.classify_pr("jleechanorg/demo", node)
        self.assertEqual(finding["classification"], scanner.NEEDS_HUMAN)
        self.assertEqual(finding["reason"], "prod_lines_over_150")
        self.assertEqual(finding["prod_lines"], 151)

    def test_needs_human_hold_title_markers_and_labels(self):
        for title in ("[blocked] fix", "[HOLD] refactor", "[waiting] api"):
            node = _pr_node(title=title, body=_stage5_body(), labels=("stage:5-final-approval",))
            finding = scanner.classify_pr("jleechanorg/demo", node)
            self.assertEqual(finding["classification"], scanner.NEEDS_HUMAN, title)
            self.assertTrue(finding["reason"].startswith("hold_title:"))

        for label in ("hold", "do-not-merge", "blocked", "waiting-human"):
            node = _pr_node(body=_stage5_body(), labels=("stage:5-final-approval", label))
            finding = scanner.classify_pr("jleechanorg/demo", node)
            self.assertEqual(finding["classification"], scanner.NEEDS_HUMAN, label)
            self.assertEqual(finding["reason"], f"hold_label:{label}")

    def test_needs_human_prod_deploy_and_payments_switch_keywords(self):
        for title in ("Run prod deploy for v2", "Flip payments switch on checkout"):
            node = _pr_node(title=title, body=_stage5_body(), labels=("stage:5-final-approval",))
            finding = scanner.classify_pr("jleechanorg/demo", node)
            self.assertEqual(finding["classification"], scanner.NEEDS_HUMAN, title)
            self.assertTrue(finding["reason"].startswith("sensitive_keyword:"))

        # Negated body checklist lines must not false-positive.
        node = _pr_node(
            body=_stage5_body(extra="\n- No prod deploy required.\n- Not a payments switch.\n"),
            labels=("stage:5-final-approval",),
        )
        finding = scanner.classify_pr("jleechanorg/demo", node)
        self.assertEqual(finding["classification"], scanner.AUTO_MERGE_ELIGIBLE)

    def test_draft_closed_non_clean_and_failing_ci_skipped(self):
        self.assertEqual(
            scanner.classify_pr("jleechanorg/demo", _pr_node(is_draft=True))["classification"],
            scanner.SKIPPED_DRAFT,
        )
        self.assertEqual(
            scanner.classify_pr("jleechanorg/demo", _pr_node(state="CLOSED"))["classification"],
            scanner.SKIPPED_CLOSED,
        )
        self.assertEqual(
            scanner.classify_pr("jleechanorg/demo", _pr_node(merge_state="DIRTY"))["classification"],
            scanner.NOT_READY,
        )
        self.assertEqual(
            scanner.classify_pr(
                "jleechanorg/demo",
                _pr_node(checks=[{"name": "ci", "status": "COMPLETED", "conclusion": "FAILURE"}]),
            )["classification"],
            scanner.NOT_READY,
        )
        self.assertEqual(
            scanner.classify_pr(
                "jleechanorg/demo",
                _pr_node(
                    body=_stage5_body(),
                    labels=("stage:5-final-approval",),
                    review_decision="CHANGES_REQUESTED",
                ),
            )["classification"],
            scanner.NOT_READY,
        )

    def test_truncated_files_or_labels_fail_closed_to_needs_human(self):
        self.assertEqual(
            scanner.classify_pr(
                "jleechanorg/demo",
                _pr_node(body=_stage5_body(), labels=("stage:5-final-approval",), files_truncated=True),
            )["reason"],
            "diff_files_truncated",
        )
        self.assertEqual(
            scanner.classify_pr(
                "jleechanorg/demo",
                _pr_node(body=_stage5_body(), labels=("stage:5-final-approval",), labels_truncated=True),
            )["reason"],
            "labels_truncated",
        )

    def test_missing_diff_stats_fails_closed_to_needs_human(self):
        node = _pr_node(body=_stage5_body(), labels=("stage:5-final-approval",))
        node["files"] = None
        finding = scanner.classify_pr("jleechanorg/demo", node)
        self.assertEqual(finding["classification"], scanner.NEEDS_HUMAN)
        self.assertEqual(finding["reason"], "diff_stats_unavailable")


class TransportAndDedupTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state_dir = Path(tmp.name) / "state"

    def _base_config(self, **extra):
        cfg = {
            "enabled": True,
            "state_dir": str(self.state_dir),
            "repos": ["jleechanorg/demo"],
            "coordinator": {
                "transport": "auto",
                "cmux_workspace": "workspace:1",
                "cmux_surface": "surface:2",
                "tmux_target": "coord:0.0",
            },
        }
        cfg.update(extra)
        return cfg

    def test_transport_selection_macos_cmux_vs_linux_tmux(self):
        fake_which = lambda name: f"/usr/bin/{name}" if name in {"cmux", "tmux"} else None
        coords = self._base_config()["coordinator"]

        mac_kind, mac_target = scanner.resolve_coordinator_transport(
            coords, platform_name="darwin", which=fake_which
        )
        self.assertEqual(mac_kind, "cmux")
        self.assertEqual(mac_target["workspace"], "workspace:1")
        self.assertEqual(mac_target["surface"], "surface:2")

        linux_kind, linux_target = scanner.resolve_coordinator_transport(
            coords, platform_name="linux", which=fake_which
        )
        self.assertEqual(linux_kind, "tmux")
        self.assertEqual(linux_target["target"], "coord:0.0")

        # Linux headless works even when cmux is absent.
        headless_which = lambda name: "/usr/bin/tmux" if name == "tmux" else None
        kind, target = scanner.resolve_coordinator_transport(
            coords, platform_name="linux", which=headless_which
        )
        self.assertEqual(kind, "tmux")
        self.assertEqual(target["target"], "coord:0.0")

    def test_send_notification_cmux_and_tmux_commands(self):
        calls = []

        def recorder(cmd):
            calls.append(tuple(cmd))
            return _ok_proc()

        ok_cmux = scanner.send_notification(
            "cmux",
            {"bin": "/usr/bin/cmux", "workspace": "workspace:1", "surface": "surface:2"},
            "[stage5-scan] hello\nworld",
            run=recorder,
        )
        self.assertTrue(ok_cmux)
        self.assertEqual(
            calls[0],
            ("/usr/bin/cmux", "send", "--workspace", "workspace:1", "--surface", "surface:2", "[stage5-scan] hello world"),
        )
        self.assertEqual(
            calls[1],
            ("/usr/bin/cmux", "send-key", "--workspace", "workspace:1", "--surface", "surface:2", "enter"),
        )

        calls.clear()
        ok_tmux = scanner.send_notification(
            "tmux",
            {"bin": "/usr/bin/tmux", "target": "coord:0.0"},
            "[stage5-scan] linux ping",
            run=recorder,
        )
        self.assertTrue(ok_tmux)
        self.assertEqual(calls[0], ("/usr/bin/tmux", "send-keys", "-t", "coord:0.0", "-l", "[stage5-scan] linux ping"))
        self.assertEqual(calls[1], ("/usr/bin/tmux", "send-keys", "-t", "coord:0.0", "Enter"))

    def test_sha256_dedup_suppresses_unchanged_and_fires_on_change(self):
        sent = []
        fake_which = lambda name: f"/usr/bin/{name}"
        send_fn = lambda t, tgt, msg: (sent.append((t, tgt, msg)) or True)
        node_v1 = _pr_node(body="missing receipt", labels=("stage:4-review",), committed_date=EXACT_15M_COMMIT_ISO)

        # Before 15-min grace expires, run_scan emits skipped WAITING_GRACE and sends nothing.
        grace = scanner.run_scan(
            self._base_config(review_idle_minutes=15),
            apply=True,
            fetch_fn=lambda _r: [node_v1],
            send_fn=send_fn,
            platform_name="linux",
            which=fake_which,
            now_fn=lambda: NOW_EPOCH - 60.0,
        )
        self.assertEqual(len(sent), 0)
        self.assertEqual(grace[0]["classification"], scanner.WAITING_GRACE)
        self.assertEqual(grace[0]["action"], "skipped")

        first = scanner.run_scan(
            self._base_config(),
            apply=True,
            fetch_fn=lambda _r: [node_v1],
            send_fn=send_fn,
            platform_name="linux",
            which=fake_which,
            now_fn=lambda: NOW_EPOCH,
        )
        self.assertEqual(len(sent), 1)
        self.assertEqual(first[0]["action"], "notified")
        self.assertEqual(sent[0][0], "tmux")
        expected_fp = hashlib.sha256(
            json.dumps(
                {
                    "classification": "NEEDS_CLOUD_REVIEW",
                    "head_sha": HEAD_SHA,
                    "non_prod_only": False,
                    "number": 101,
                    "prod_lines": 30,
                    "reason": "missing_stage5_review_receipt",
                    "repo": "jleechanorg/demo",
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        self.assertEqual(first[0]["fingerprint"], expected_fp)

        # Unchanged second tick is suppressed even though idle_seconds grew.
        second = scanner.run_scan(
            self._base_config(),
            apply=True,
            fetch_fn=lambda _r: [node_v1],
            send_fn=send_fn,
            platform_name="linux",
            which=fake_which,
            now_fn=lambda: NOW_EPOCH + 600.0,
        )
        self.assertEqual(len(sent), 1)
        self.assertEqual(second[0]["action"], "unchanged")
        self.assertTrue(second[0]["deduped"])

        # State change (Stage 5 passed) fires again.
        node_v2 = _pr_node(body=_stage5_body(), labels=("stage:5-final-approval",))
        third = scanner.run_scan(
            self._base_config(),
            apply=True,
            fetch_fn=lambda _r: [node_v2],
            send_fn=send_fn,
            platform_name="linux",
            which=fake_which,
            now_fn=lambda: NOW_EPOCH + 1200.0,
        )
        self.assertEqual(len(sent), 2)
        self.assertEqual(third[0]["action"], "notified")
        self.assertEqual(third[0]["classification"], scanner.AUTO_MERGE_ELIGIBLE)

        # New SHA fires again.
        node_v3 = _pr_node(head_sha=NEW_SHA, body=_stage5_body(NEW_SHA), labels=("stage:5-final-approval",))
        fourth = scanner.run_scan(
            self._base_config(),
            apply=True,
            fetch_fn=lambda _r: [node_v3],
            send_fn=send_fn,
            platform_name="linux",
            which=fake_which,
            now_fn=lambda: NOW_EPOCH + 1800.0,
        )
        self.assertEqual(len(sent), 3)
        self.assertEqual(fourth[0]["action"], "notified")

    def test_failed_notify_does_not_record_fingerprint_and_fetch_error_preserves_state(self):
        fake_which = lambda name: f"/usr/bin/{name}"
        node = _pr_node(body="missing receipt")

        failed = scanner.run_scan(
            self._base_config(),
            apply=True,
            fetch_fn=lambda _r: [node],
            send_fn=lambda *_args: False,
            platform_name="darwin",
            which=fake_which,
        )
        self.assertEqual(failed[0]["action"], "notify_failed")
        self.assertFalse(failed[0]["notified"])

        # Retry succeeds because fingerprint was not persisted.
        retried = scanner.run_scan(
            self._base_config(),
            apply=True,
            fetch_fn=lambda _r: [node],
            send_fn=lambda *_args: True,
            platform_name="darwin",
            which=fake_which,
        )
        self.assertEqual(retried[0]["action"], "notified")

        # Fetch error must NOT wipe existing dedup state.
        errored = scanner.run_scan(
            self._base_config(),
            apply=True,
            fetch_fn=lambda _r: (_ for _ in ()).throw(RuntimeError("gh down")),
            send_fn=lambda *_args: True,
            platform_name="darwin",
            which=fake_which,
        )
        self.assertEqual(errored[0]["status"], "fetch_error")

        after = scanner.run_scan(
            self._base_config(),
            apply=True,
            fetch_fn=lambda _r: [node],
            send_fn=lambda *_args: True,
            platform_name="darwin",
            which=fake_which,
        )
        self.assertTrue(after[0]["deduped"])

        # Leaving actionable set clears row, so re-entering notifies again.
        scanner.run_scan(
            self._base_config(),
            apply=True,
            fetch_fn=lambda _r: [_pr_node(merge_state="DIRTY")],
            send_fn=lambda *_args: True,
            platform_name="darwin",
            which=fake_which,
        )
        reentered = scanner.run_scan(
            self._base_config(),
            apply=True,
            fetch_fn=lambda _r: [node],
            send_fn=lambda *_args: True,
            platform_name="darwin",
            which=fake_which,
        )
        self.assertEqual(reentered[0]["action"], "notified")

    def test_observe_only_default_never_sends_writes_db_or_merges(self):
        sent, merged = [], []
        node = _pr_node(body=_stage5_body(), labels=("stage:5-final-approval",))
        events = scanner.run_scan(
            self._base_config(auto_merge=True),
            apply=False,
            auto_merge=False,
            fetch_fn=lambda _r: [node],
            send_fn=lambda *a: (sent.append(a) or True),
            merge_fn=lambda *a: (merged.append(a) or True),
            platform_name="darwin",
            which=lambda name: f"/usr/bin/{name}",
        )
        self.assertEqual(events[0]["action"], "would_notify")
        self.assertEqual(sent, [])
        self.assertEqual(merged, [])
        self.assertFalse((self.state_dir / "stage5_scanner.sqlite3").exists())

    def test_opt_in_auto_merge_behavior(self):
        sent, merged = [], []
        eligible = _pr_node(number=1, body=_stage5_body(), labels=("stage:5-final-approval",))
        needs_human = _pr_node(
            number=2,
            body=_stage5_body(),
            labels=("stage:5-final-approval",),
            files=[{"path": "src/big.py", "additions": 200, "deletions": 0}],
        )
        fake_which = lambda name: f"/usr/bin/{name}"

        # --apply without --auto-merge never merges.
        scanner.run_scan(
            self._base_config(auto_merge=True),
            apply=True,
            auto_merge=False,
            fetch_fn=lambda _r: [eligible, needs_human],
            send_fn=lambda *a: (sent.append(a) or True),
            merge_fn=lambda f, m: (merged.append((f["number"], m)) or True),
            platform_name="linux",
            which=fake_which,
        )
        self.assertEqual(merged, [])

        # Fresh state_dir + config auto_merge=False blocks even with --auto-merge flag.
        cfg_blocked = self._base_config(state_dir=str(self.state_dir / "s2"), auto_merge=False)
        scanner.run_scan(
            cfg_blocked,
            apply=True,
            auto_merge=True,
            fetch_fn=lambda _r: [eligible, needs_human],
            send_fn=lambda *a: True,
            merge_fn=lambda f, m: (merged.append((f["number"], m)) or True),
            platform_name="linux",
            which=fake_which,
        )
        self.assertEqual(merged, [])

        # Explicit flag + config not false merges ONLY AUTO_MERGE_ELIGIBLE.
        cfg_ok = self._base_config(state_dir=str(self.state_dir / "s3"), auto_merge=True)
        events = scanner.run_scan(
            cfg_ok,
            apply=True,
            auto_merge=True,
            fetch_fn=lambda _r: [eligible, needs_human],
            send_fn=lambda *a: True,
            merge_fn=lambda f, m: (merged.append((f["number"], m)) or True),
            platform_name="linux",
            which=fake_which,
        )
        self.assertEqual(merged, [(1, "squash")])
        by_num = {e["number"]: e for e in events}
        self.assertTrue(by_num[1]["auto_merged"])
        self.assertFalse(by_num[2]["auto_merged"])

    def test_merge_pr_uses_match_head_commit(self):
        captured = []
        finding = {"repo": "jleechanorg/demo", "number": 77, "head_sha": HEAD_SHA}
        ok = scanner.merge_pr(finding, method="squash", run=lambda cmd: (captured.append(cmd) or _ok_proc()))
        self.assertTrue(ok)
        self.assertEqual(
            captured[0],
            ["gh", "pr", "merge", "77", "-R", "jleechanorg/demo", "--squash", "--match-head-commit", HEAD_SHA],
        )


class IntegrationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.stage = Path(tmp.name)
        self.config = self.stage / "config.json"
        self.config.write_text(json.dumps({"enabled": False, "repos": ["jleechanorg/demo"]}))

    def test_pr_owner_nudger_delegates_stage5_scan(self):
        with patch.object(scanner, "main", return_value=0) as mock_main:
            rc = pr_owner_nudger.main(["--config", str(self.config), "--stage5-scan", "--apply", "--auto-merge"])
        self.assertEqual(rc, 0)
        mock_main.assert_called_once_with(["--config", str(self.config), "--apply", "--auto-merge"])

    def test_render_stage5_mode_reuses_launchd_and_systemd_templates(self):
        render = ROOT / "scripts/render_pr_owner_nudger.py"
        subprocess.run(
            [
                sys.executable, render, "launchd",
                "--mode", "stage5-scan", "--name", "pr-stage5-scanner",
                "--config", self.config, "--output", self.stage, "--apply",
            ],
            check=True, timeout=15,
        )
        plist_path = self.stage / "org.prw.pr-stage5-scanner.plist"
        job = plistlib.loads(plist_path.read_bytes())
        self.assertEqual(job["StartInterval"], 600)
        self.assertEqual(job["ProcessType"], "Interactive")
        self.assertEqual(job["ProgramArguments"][-2:], ["--stage5-scan", "--apply"])
        self.assertNotIn("--auto-merge", job["ProgramArguments"])
        if sys.platform == "darwin":
            subprocess.run(["/usr/bin/plutil", "-lint", plist_path], check=True, timeout=15)

        subprocess.run(
            [
                sys.executable, render, "systemd",
                "--mode", "stage5-scan", "--name", "pr-stage5-scanner",
                "--config", self.config, "--output", self.stage, "--apply", "--auto-merge",
            ],
            check=True, timeout=15,
        )
        service = (self.stage / "pr-stage5-scanner.service").read_text()
        timer = (self.stage / "pr-stage5-scanner.timer").read_text()
        self.assertIn("OnCalendar=*:0/10", timer.splitlines())
        self.assertIn("Unit=pr-stage5-scanner.service", timer.splitlines())
        self.assertIn("--stage5-scan --apply --auto-merge", service)

        # Safety guard: --auto-merge without --apply or without stage5-scan fails.
        for bad_args in (
            ["launchd", "--mode", "stage5-scan", "--auto-merge", "--config", str(self.config), "--output", str(self.stage)],
            ["systemd", "--mode", "nudger", "--apply", "--auto-merge", "--config", str(self.config), "--output", str(self.stage)],
        ):
            proc = subprocess.run([sys.executable, render, *bad_args], capture_output=True, text=True, timeout=15)
            self.assertNotEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
