from __future__ import annotations

import json
import stat
import tempfile
import threading
import time
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

from scripts.mairon_decision_delivery import (
    CHANNELS,
    DecisionDeliveryError,
    channel_status,
    decision_id,
    pending_decisions,
    resolve,
    synchronize,
    wait_for_deliveries,
)
from scripts.mairon_reviews import ReviewError, handle

HEAD = "a" * 40
REQUEST = {"repository": "example-org/mairon", "number": 12, "head": HEAD}


class DecisionDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.state = Path(self.temporary.name)
        self.state.chmod(0o700)

    def test_both_channels_start_concurrently_once_and_recover_after_restart(self):
        barrier = threading.Barrier(2)
        lock = threading.Lock()
        calls = []

        def transport(channel: str) -> Callable[[dict[str, str]], bool]:
            def send(alert):
                self.assertEqual(
                    set(alert), {"decision_id", "kind", "repository", "number", "head"}
                )
                self.assertNotIn("title", alert)
                self.assertNotIn("body", alert)
                barrier.wait(timeout=3)
                with lock:
                    calls.append((channel, dict(alert)))
                return True

            return send

        result = synchronize(
            self.state,
            [REQUEST],
            {channel: transport(channel) for channel in CHANNELS},
        )
        wait_for_deliveries(self.state, result[0]["id"])
        result = pending_decisions(self.state)
        self.assertEqual(len(calls), 2)
        self.assertEqual({entry[0] for entry in calls}, set(CHANNELS))
        self.assertEqual(len({entry[1]["decision_id"] for entry in calls}), 1)
        self.assertEqual(result[0]["state"], "pending")
        self.assertEqual(
            {channel: result[0]["channels"][channel]["state"] for channel in CHANNELS},
            {channel: "accepted" for channel in CHANNELS},
        )

        # Repeated refresh and process restart do not repeat accepted alerts.
        again = synchronize(
            self.state, [REQUEST], {channel: self.fail for channel in CHANNELS}
        )
        self.assertEqual(len(calls), 2)
        self.assertEqual(again, result)

        journal = self.state / "decision-deliveries.json"
        self.assertEqual(stat.S_IMODE(journal.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o700)

    def test_no_configured_transport_keeps_decision_open_without_sending(self):
        result = synchronize(self.state, [REQUEST])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["state"], "pending")
        self.assertEqual(
            {channel: result[0]["channels"][channel]["state"] for channel in CHANNELS},
            {channel: "unavailable" for channel in CHANNELS},
        )
        self.assertEqual(pending_decisions(self.state), result)

    def test_failed_transports_leave_one_open_item_and_are_not_retried(self):
        calls = []

        def fail(alert):
            calls.append(alert["decision_id"])
            raise RuntimeError("transport detail must not be persisted")

        first = synchronize(
            self.state, [REQUEST], {channel: fail for channel in CHANNELS}
        )
        wait_for_deliveries(self.state, first[0]["id"])
        first = pending_decisions(self.state)
        second = synchronize(
            self.state, [REQUEST], {channel: self.fail for channel in CHANNELS}
        )
        self.assertEqual(len(calls), 2)
        self.assertEqual(first[0]["state"], "pending")
        self.assertEqual(second, first)
        serialized = (self.state / "decision-deliveries.json").read_text()
        self.assertNotIn("transport detail", serialized)
        self.assertTrue(
            all(value["state"] == "failed" for value in first[0]["channels"].values())
        )

    def test_slow_transports_do_not_hold_up_refresh_and_do_not_repeat(self):
        barrier = threading.Barrier(2)
        release = threading.Event()
        calls = []
        calls_lock = threading.Lock()

        def slow(alert):
            barrier.wait(timeout=3)
            with calls_lock:
                calls.append(alert["decision_id"])
            release.wait(timeout=4)
            return True

        started = time.monotonic()
        first = synchronize(
            self.state, [REQUEST], {channel: slow for channel in CHANNELS}
        )
        self.assertLess(time.monotonic() - started, 1.0)
        # Both callbacks rendezvous before blocking, proving the routes were
        # submitted together. A second status refresh remains independent.
        deadline = time.monotonic() + 3
        while len(calls) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(calls), 2)
        second = synchronize(
            self.state, [REQUEST], {channel: self.fail for channel in CHANNELS}
        )
        self.assertEqual(second[0]["id"], first[0]["id"])
        self.assertEqual(len(calls), 2)
        release.set()
        wait_for_deliveries(self.state, first[0]["id"])
        self.assertTrue(
            all(
                c["state"] == "accepted"
                for c in pending_decisions(self.state)[0]["channels"].values()
            )
        )

    def test_uncertain_dispatch_is_not_replayed_after_restart(self):
        synchronize(self.state, [REQUEST])
        path = self.state / "decision-deliveries.json"
        journal = json.loads(path.read_text())
        item = next(iter(journal["decisions"].values()))
        item["channels"]["ios_push"] = {
            "state": "dispatching",
            "process_id": "previous-process",
        }
        path.write_text(json.dumps(journal))
        calls = []

        def must_not_send(alert):
            calls.append(alert)
            return True

        active = synchronize(
            self.state, [REQUEST], {channel: must_not_send for channel in CHANNELS}
        )
        self.assertEqual(calls, [])
        self.assertEqual(active[0]["channels"]["ios_push"]["state"], "uncertain")

    def test_resolution_closes_record_and_absent_request_stays_quiet(self):
        first = synchronize(self.state, [REQUEST])
        resolve(self.state, REQUEST["repository"], REQUEST["number"], REQUEST["head"])
        self.assertEqual(pending_decisions(self.state), [])
        calls = []
        self.assertEqual(
            synchronize(
                self.state, [], {channel: calls.append for channel in CHANNELS}
            ),
            [],
        )
        self.assertEqual(calls, [])
        journal = json.loads((self.state / "decision-deliveries.json").read_text())
        self.assertEqual(journal["decisions"][first[0]["id"]]["state"], "resolved")

    def test_identity_is_bound_to_exact_revision(self):
        self.assertEqual(
            decision_id("example-org/mairon", 12, HEAD),
            decision_id("example-org/mairon", 12, HEAD.upper()),
        )
        self.assertNotEqual(
            decision_id("example-org/mairon", 12, HEAD),
            decision_id("example-org/mairon", 12, "b" * 40),
        )
        first = synchronize(self.state, [REQUEST])
        second = synchronize(self.state, [{**REQUEST, "head": "b" * 40}])
        journal = json.loads((self.state / "decision-deliveries.json").read_text())
        self.assertEqual(journal["decisions"][first[0]["id"]]["state"], "resolved")
        self.assertEqual(len(second), 1)
        self.assertNotEqual(first[0]["id"], second[0]["id"])

    def test_invalid_journal_symlink_fails_closed(self):
        path = self.state / "decision-deliveries.json"
        target = self.state / "outside.json"
        target.write_text('{"version":1,"decisions":{}}')
        path.symlink_to(target)
        with self.assertRaises(DecisionDeliveryError):
            synchronize(self.state, [REQUEST])

    def test_reviews_integrates_two_injected_transports_only_for_explicit_current_request(
        self,
    ):
        repositories = {
            "example-org/mairon": {"workflow": "Mairon review", "decisions": True},
            "example-org/roadmap": {"workflow": "Read only", "decisions": False},
        }
        (self.state / "repositories.json").write_text(json.dumps(repositories))
        (self.state / "decision-requests.json").write_text(
            json.dumps(
                [
                    {
                        **REQUEST,
                        "ownerType": "human",
                        "owner": "operator",
                        "state": "unresolved",
                    }
                ]
            )
        )
        barrier = threading.Barrier(2)
        calls = []
        calls_lock = threading.Lock()

        def transport(channel):
            def send(alert):
                barrier.wait(timeout=3)
                with calls_lock:
                    calls.append((channel, alert))
                return True

            return send

        def gh(*args):
            if args[0] != "pr":
                self.fail("a reviews refresh must not perform a decision action")
            repository = args[args.index("--repo") + 1]
            if repository != "example-org/mairon":
                return []
            return [
                {
                    "number": 12,
                    "title": "Private title is not sent",
                    "headRefOid": HEAD,
                    "url": "https://github.com/example-org/mairon/pull/12",
                    "body": "Private body is not sent",
                    "statusCheckRollup": [],
                    "isDraft": False,
                }
            ]

        with patch("scripts.mairon_reviews._run_gh", side_effect=gh):
            status, response = handle(
                self.state,
                {"op": "reviews"},
                decision_transports={
                    channel: transport(channel) for channel in CHANNELS
                },
            )
        self.assertEqual(status, 200)
        wait_for_deliveries(self.state, response["pending_decisions"][0]["id"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(response["pending_decisions"]), 1)
        self.assertTrue(response["cards"][0]["needsDecision"])
        payload_text = json.dumps([alert for _, alert in calls])
        self.assertNotIn("Private title", payload_text)
        self.assertNotIn("Private body", payload_text)

    def test_partial_review_refresh_does_not_send_or_resolve(self):
        repositories = {"example-org/mairon": {"workflow": "Mairon", "decisions": True}}
        (self.state / "repositories.json").write_text(json.dumps(repositories))
        (self.state / "decision-requests.json").write_text(
            json.dumps(
                [
                    {
                        **REQUEST,
                        "ownerType": "human",
                        "owner": "operator",
                        "state": "unresolved",
                    }
                ]
            )
        )
        calls = []

        def gh(*args):
            raise ReviewError(503, "injected API error")

        with patch("scripts.mairon_reviews._run_gh", side_effect=gh):
            status, response = handle(
                self.state,
                {"op": "reviews"},
                decision_transports={channel: calls.append for channel in CHANNELS},
            )
        self.assertEqual(status, 200)
        self.assertEqual(calls, [])
        self.assertTrue(response["errors"])

    def test_decision_disabled_repository_never_dispatches_even_with_request_record(
        self,
    ):
        repositories = {
            "example-org/mairon": {"workflow": "Mairon", "decisions": False},
        }
        (self.state / "repositories.json").write_text(json.dumps(repositories))
        (self.state / "decision-requests.json").write_text(
            json.dumps(
                [
                    {
                        **REQUEST,
                        "ownerType": "human",
                        "owner": "operator",
                        "state": "unresolved",
                    }
                ]
            )
        )
        calls = []

        def gh(*args):
            return [
                {
                    "number": 12,
                    "title": "Current",
                    "headRefOid": HEAD,
                    "url": "https://github.com/example-org/mairon/pull/12",
                    "body": "",
                    "statusCheckRollup": [],
                    "isDraft": False,
                }
            ]

        with patch("scripts.mairon_reviews._run_gh", side_effect=gh):
            status, response = handle(
                self.state,
                {"op": "reviews"},
                decision_transports={channel: calls.append for channel in CHANNELS},
            )
        self.assertEqual(status, 200)
        self.assertEqual(calls, [])
        self.assertFalse(response["cards"][0]["needsDecision"])
        self.assertEqual(response["pending_decisions"], [])

    def test_answer_closes_delivery_and_late_second_answer_returns_recorded_outcome(
        self,
    ):
        repositories = {"example-org/mairon": {"workflow": "Mairon", "decisions": True}}
        (self.state / "repositories.json").write_text(json.dumps(repositories))
        (self.state / "decision-requests.json").write_text(
            json.dumps(
                [
                    {
                        **REQUEST,
                        "ownerType": "human",
                        "owner": "operator",
                        "state": "unresolved",
                    }
                ]
            )
        )
        pending = synchronize(self.state, [REQUEST])
        first = {"op": "decide", **REQUEST, "action": "approve", "workflow": "Mairon"}

        def gh(*args):
            self.assertEqual(args, ("api", "repos/example-org/mairon/pulls/12"))
            return {"state": "open", "draft": False, "head": {"sha": HEAD}}

        with patch("scripts.mairon_reviews._run_gh", side_effect=gh) as mocked:
            status, result = handle(self.state, first)
            self.assertEqual((status, result), (200, {"ok": True}))
            duplicate = {**first, "action": "request changes"}
            status, result = handle(self.state, duplicate)
        self.assertEqual(status, 200)
        self.assertEqual(
            result,
            {"ok": True, "already_recorded": True, "decision": "approve"},
        )
        self.assertEqual(mocked.call_count, 2)
        history = json.loads((self.state / "reviews/history.json").read_text())
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["action"], "approve")
        self.assertEqual(
            json.loads((self.state / "decision-requests.json").read_text())[0]["state"],
            "resolved",
        )
        self.assertEqual(pending_decisions(self.state), [])
        journal = json.loads((self.state / "decision-deliveries.json").read_text())
        self.assertEqual(journal["decisions"][pending[0]["id"]]["state"], "resolved")

    def test_durable_history_prevents_duplicate_when_request_file_update_failed(self):
        repositories = {"example-org/mairon": {"workflow": "Mairon", "decisions": True}}
        (self.state / "repositories.json").write_text(json.dumps(repositories))
        (self.state / "decision-requests.json").write_text(
            json.dumps(
                [
                    {
                        **REQUEST,
                        "ownerType": "human",
                        "owner": "operator",
                        "state": "unresolved",
                    }
                ]
            )
        )
        body = {
            "op": "decide",
            **REQUEST,
            "action": "approve",
            "workflow": "Mairon",
        }

        def gh(*_args):
            return {"state": "open", "draft": False, "head": {"sha": HEAD}}

        # Simulate a crash/error after history is durable but before the request
        # source can be marked resolved. The request remains unresolved on disk.
        with (
            patch("scripts.mairon_reviews._run_gh", side_effect=gh),
            patch(
                "scripts.mairon_reviews._write_json_array",
                side_effect=OSError("simulated request-file write failure"),
            ),self.assertRaises(OSError)
        ):
            handle(self.state, body)
        source = json.loads((self.state / "decision-requests.json").read_text())
        self.assertEqual(source[0]["state"], "unresolved")
        self.assertEqual(
            len(json.loads((self.state / "reviews/history.json").read_text())), 1
        )

        with patch("scripts.mairon_reviews._run_gh", side_effect=gh) as mocked:
            status, result = handle(
                self.state,
                {**body, "action": "request changes"},
            )
        self.assertEqual(status, 200)
        self.assertEqual(
            result,
            {"ok": True, "already_recorded": True, "decision": "approve"},
        )
        # The retry performs only the initial live-read check, then returns the
        # already durable outcome while holding the decision-history lock.
        self.assertEqual(mocked.call_count, 1)
        self.assertEqual(
            len(json.loads((self.state / "reviews/history.json").read_text())), 1
        )


class ChannelStatusTests(unittest.TestCase):
    def test_unset_transports_are_reported_unconfigured(self):
        self.assertEqual(
            channel_status(), {channel: "unconfigured" for channel in CHANNELS}
        )
        self.assertEqual(
            channel_status({"ios_push": lambda alert: True}),
            {"ios_push": "configured", "instinct_imessage": "unconfigured"},
        )


if __name__ == "__main__":
    unittest.main()
