import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.mairon_reviews import ReviewError, handle


class MaironReviewTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.state = Path(self.temporary.name)
        self.repositories = {
            "example-org/mairon": {
                "workflow": "Mairon staged review",
                "decisions": True,
            },
            "example-org/roadmap": {"workflow": "Roadmap review", "decisions": False},
        }
        (self.state / "repositories.json").write_text(json.dumps(self.repositories))
        self.head = "a" * 40

    def request_decision(self, number=12, head=None):
        (self.state / "decision-requests.json").write_text(json.dumps([{
            "repository":"example-org/mairon", "number":number,
            "head":head or self.head, "ownerType":"human", "owner":"jeffrey",
            "state":"unresolved",
        }]))

    def test_reviews_are_allowlisted_and_include_head_bound_evidence(self):
        calls = []

        def gh(*args):
            calls.append(args)
            if args[0] == "pr":
                repo = args[args.index("--repo") + 1]
                return [
                    {
                        "number": 12,
                        "title": "Mairon repair",
                        "headRefOid": self.head,
                        "url": f"https://github.com/{repo}/pull/12",
                        "body": "Stage 4 review is ready.\nBearer secret-value\nEvidence: 18 tests pass.",
                        "statusCheckRollup": [
                            {
                                "headSha": self.head,
                                "name": "contract-tests",
                                "status": "completed",
                                "conclusion": "success",
                            },
                            {
                                "headSha": "b" * 40,
                                "name": "stale",
                                "status": "completed",
                                "conclusion": "failure",
                            },
                        ],
                    }
                ]
            self.fail(f"unexpected GitHub request: {args}")

        with patch("scripts.mairon_reviews._run_gh", side_effect=gh):
            status, response = handle(self.state, {"op": "reviews"})

        self.assertEqual(status, 200)
        self.assertEqual(len(response["cards"]), 2)
        self.assertEqual(response["cards"][0]["workflow"], "Mairon staged review")
        self.assertTrue(response["cards"][0]["decisions"])
        self.assertEqual(response["cards"][1]["workflow"], "Roadmap review")
        evidence = response["cards"][0]["evidence"]
        self.assertTrue(evidence[0].startswith("PR body claim (unverified):"))
        self.assertIn("Stage 4 review is ready.", evidence[0])
        self.assertIn("Evidence: 18 tests pass.", evidence[0])
        self.assertFalse(any("secret-value" in item for item in evidence))
        self.assertTrue(
            any(
                f"contract-tests: success (at {self.head})" in item for item in evidence
            )
        )
        self.assertTrue(
            any(
                f"stale: failure (at different revision {'b' * 40})" in item
                for item in evidence
            )
        )
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(args[0] == "pr" for args in calls))
        fields = calls[0][calls[0].index("--json") + 1]
        self.assertIn("isDraft", fields)

    def test_different_workflow_on_same_head_does_not_record_decision(self):
        request = {
            "op": "decide",
            "repository": "example-org/mairon",
            "number": 12,
            "head": self.head,
            "action": "approve",
            "workflow": "old policy",
        }
        with patch("scripts.mairon_reviews._run_gh") as call:
            self.assertEqual(handle(self.state, request)[0], 409)
            call.assert_not_called()
        self.assertFalse((self.state / "reviews/history.json").exists())

    def test_decision_records_locally_after_live_open_head_check(self):
        calls = []
        self.request_decision()

        def gh(*args):
            calls.append(args)
            return {"state": "open", "draft": False, "head": {"sha": self.head}}

        body = {
            "op": "decide",
            "repository": "example-org/mairon",
            "number": 12,
            "head": self.head,
            "action": "approve",
        }
        with patch("scripts.mairon_reviews._run_gh", side_effect=gh):
            status, response = handle(self.state, body)
        self.assertEqual((status, response), (200, {"ok": True}))
        self.assertEqual(calls, [("api", "repos/example-org/mairon/pulls/12")] * 2)
        history = json.loads((self.state / "reviews/history.json").read_text())
        self.assertEqual(
            {
                key: history[0][key]
                for key in ("repository", "number", "head", "action")
            },
            {
                "repository": "example-org/mairon",
                "number": 12,
                "head": self.head,
                "action": "approve",
            },
        )
        self.assertIsInstance(history[0]["at"], int)
        request = json.loads((self.state / "decision-requests.json").read_text())[0]
        self.assertEqual(request["state"], "resolved")
        self.assertEqual(
            (self.state / "reviews/history.json").stat().st_mode & 0o777, 0o600
        )

    def test_stale_or_closed_pull_request_fails_without_history(self):
        for live in (
            {"state": "open", "draft": False, "head": {"sha": "b" * 40}},
            {"state": "closed", "draft": False, "head": {"sha": self.head}},
        ):
            with (
                self.subTest(live=live),
                patch("scripts.mairon_reviews._run_gh", side_effect=[live]),
            ):
                self.request_decision()
                status, response = handle(
                    self.state,
                    {
                        "op": "decide",
                        "repository": "example-org/mairon",
                        "number": 12,
                        "head": self.head,
                        "action": "request changes",
                    },
                )
            self.assertEqual(status, 409)
            self.assertIn("head has changed", response["error"])
            self.assertFalse((self.state / "reviews/history.json").exists())

    def test_offline_github_fails_closed_without_history(self):
        with patch(
            "scripts.mairon_reviews._run_gh",
            side_effect=ReviewError(503, "GitHub could not be reached"),
        ):
            self.request_decision()
            status, _ = handle(
                self.state,
                {
                    "op": "decide",
                    "repository": "example-org/mairon",
                    "number": 12,
                    "head": self.head,
                    "action": "approve",
                },
            )
        self.assertEqual(status, 503)
        self.assertFalse((self.state / "reviews/history.json").exists())

    def test_unlisted_or_decision_disabled_repo_is_never_queried(self):
        for repository in ("someone/else", "example-org/roadmap"):
            with (
                self.subTest(repository=repository),
                patch("scripts.mairon_reviews._run_gh") as gh,
            ):
                status, _ = handle(
                    self.state,
                    {
                        "op": "decide",
                        "repository": repository,
                        "number": 1,
                        "head": self.head,
                        "action": "approve",
                    },
                )
            self.assertEqual(status, 403)
            gh.assert_not_called()

    def test_invalid_request_and_repository_config_are_rejected(self):
        status, _ = handle(self.state, {"op": "reviews", "repository": "outside/repo"})
        self.assertEqual(status, 400)
        (self.state / "repositories.json").write_text(
            json.dumps({"outside/repo": {"workflow": "ok", "decisions": "yes"}})
        )
        status, response = handle(self.state, {"op": "reviews"})
        self.assertEqual(status, 500)
        self.assertIn("configuration is invalid", response["error"])

    def test_check_failure_is_reported_without_hiding_live_card(self):
        def gh(*args):
            if args[0] == "pr":
                repo = args[args.index("--repo") + 1]
                return [
                    {
                        "number": 12,
                        "title": "Review",
                        "headRefOid": self.head,
                        "url": f"https://github.com/{repo}/pull/12",
                        "body": "",
                        "statusCheckRollup": None,
                    }
                ]
            self.fail(f"unexpected GitHub request: {args}")

        with patch("scripts.mairon_reviews._run_gh", side_effect=gh):
            status, response = handle(self.state, {"op": "reviews"})
        self.assertEqual(status, 200)
        self.assertEqual(len(response["cards"]), 2)
        self.assertTrue(response["errors"])
        self.assertIn(
            "Checks unavailable for this commit", response["cards"][0]["evidence"]
        )

    def test_queue_requires_explicit_owner_request_for_exact_current_revision(self):
        current = self.head
        stale = "b" * 40
        pull_numbers = [12, 13, 14, 15, 16]
        rows = [
            {"repository":"example-org/mairon", "number":12, "head":current,
             "ownerType":"human", "owner":"jeffrey", "state":"unresolved"},
            {"repository":"example-org/mairon", "number":13, "head":stale,
             "ownerType":"human", "owner":"jeffrey", "state":"unresolved"},
            {"repository":"example-org/mairon", "number":14, "head":current,
             "ownerType":"human", "owner":"jeffrey", "state":"resolved"},
            {"repository":"example-org/mairon", "number":15, "head":current,
             "ownerType":"human", "owner":"jeffrey", "state":"unresolved"},
        ]
        (self.state / "decision-requests.json").write_text(json.dumps(rows))

        def gh(*args):
            repo = args[args.index("--repo") + 1]
            if repo != "example-org/mairon":
                return []
            return [
                {
                    "number": number,
                    "title": "Review",
                    "headRefOid": current,
                    "url": f"https://github.com/{repo}/pull/{number}",
                    "body": "",
                    "statusCheckRollup": [],
                    "isDraft": number == 15,
                }
                for number in pull_numbers
            ]

        with patch("scripts.mairon_reviews._run_gh", side_effect=gh):
            status, response = handle(self.state, {"op": "reviews"})
        self.assertEqual(status, 200)
        cards = {card["number"]: card for card in response["cards"]}
        self.assertTrue(cards[12]["needsDecision"])
        self.assertFalse(cards[13]["needsDecision"], "old head request must be stale")
        self.assertFalse(cards[14]["needsDecision"], "resolved request is routine history")
        self.assertFalse(cards[15]["needsDecision"], "draft is not an actionable decision")
        self.assertFalse(cards[16]["needsDecision"], "repo action flag alone is not a request")

    def test_missing_request_source_is_verified_no_decision(self):
        def gh(*args):
            repo = args[args.index("--repo") + 1]
            if repo == "example-org/mairon":
                return [{"number": 12, "title": "Review", "headRefOid": self.head,
                         "url": f"https://github.com/{repo}/pull/12", "body": "",
                         "statusCheckRollup": [], "isDraft": False,
                         "reviewRequests": [{"login":"reviewer", "type":"User"}]}]
            return []
        with patch("scripts.mairon_reviews._run_gh", side_effect=gh):
            status, response = handle(self.state, {"op": "reviews"})
        self.assertEqual(status, 200)
        self.assertFalse(response["cards"][0]["needsDecision"])
        self.assertFalse((self.state / "decision-requests.json").exists())

    def test_invalid_request_source_fails_queue_closed_with_visible_error(self):
        for owner_type, owner in (("bot", "reviewer[bot]"), ("human", "")):
            with self.subTest(owner_type=owner_type):
                (self.state / "decision-requests.json").write_text(
                    json.dumps([{"repository":"example-org/mairon", "number":12,
                                 "head":self.head, "ownerType":owner_type,
                                 "owner":owner, "state":"unresolved"}])
                )
                with patch("scripts.mairon_reviews._run_gh", return_value=[]):
                    status, response = handle(self.state, {"op":"reviews"})
                self.assertEqual(status, 200)
                self.assertTrue(any("Explicit decision request records are invalid" in e
                                    for e in response["errors"]))
                self.assertTrue(all(not card["needsDecision"] for card in response["cards"]))

    def test_media_is_local_metadata_bound_to_exact_repository_number_and_head(self):
        key = f"example-org/mairon#12@{self.head}"
        old_key = f"example-org/mairon#12@{'b' * 40}"
        turn_id = "12345678-1234-4234-8234-123456789abc"
        (self.state / "review-media.json").write_text(
            json.dumps(
                {
                    key: [
                        {
                            "lane": "visual_review",
                            "turnID": turn_id,
                            "attachments": [
                                {"id": "asset_123", "kind": "image", "label": "before"},
                                {"id": "clip-234", "kind": "video", "label": "after"},
                            ],
                        }
                    ],
                    old_key: [
                        {
                            "lane": "visual_review",
                            "turnID": turn_id,
                            "attachments": [
                                {"id": "old_asset", "kind": "image", "label": None}
                            ],
                        }
                    ],
                    f"example-org/roadmap#12@{self.head}": [
                        {
                            "lane": "visual_review",
                            "turnID": turn_id,
                            "attachments": [
                                {
                                    "id": "https://example.test/before.png",
                                    "kind": "image",
                                    "label": "before",
                                }
                            ],
                        }
                    ],
                }
            )
        )

        def gh(*args):
            repo = args[args.index("--repo") + 1]
            return [
                {
                    "number": 12,
                    "title": "Review",
                    "headRefOid": self.head,
                    "url": f"https://github.com/{repo}/pull/12",
                    "body": "Evidence: ![screenshot](https://example.test/before.png)",
                    "statusCheckRollup": [],
                }
            ]

        with patch("scripts.mairon_reviews._run_gh", side_effect=gh):
            status, response = handle(self.state, {"op": "reviews"})
        self.assertEqual(status, 200)
        mairon_card = next(
            card
            for card in response["cards"]
            if card["repository"] == "example-org/mairon"
        )
        roadmap_card = next(
            card
            for card in response["cards"]
            if card["repository"] == "example-org/roadmap"
        )
        self.assertEqual(
            mairon_card["media"],
            [
                {
                    "lane": "visual_review",
                    "turnID": turn_id,
                    "attachments": [
                        {"id": "asset_123", "kind": "image", "label": "before"},
                        {"id": "clip-234", "kind": "video", "label": "after"},
                    ],
                }
            ],
        )
        self.assertNotIn("media", roadmap_card)
        self.assertTrue(response["errors"])
        self.assertTrue(any("[link]" in item for item in roadmap_card["evidence"]))

    def test_review_history_filters_removed_repositories_and_latest_same_second_wins(
        self,
    ):
        history = [
            {
                "repository": "example-org/mairon",
                "number": 12,
                "head": self.head,
                "action": "approve",
                "at": 100,
            },
            {
                "repository": "example-org/mairon",
                "number": 12,
                "head": self.head,
                "action": "request changes",
                "at": 100,
            },
            {
                "repository": "removed/private",
                "number": 1,
                "head": self.head,
                "action": "approve",
                "at": 101,
            },
        ]
        (self.state / "reviews").mkdir()
        (self.state / "reviews/history.json").write_text(json.dumps(history))

        def gh(*args):
            repo = args[args.index("--repo") + 1]
            return [
                {
                    "number": 12,
                    "title": "Review",
                    "headRefOid": self.head,
                    "url": f"https://github.com/{repo}/pull/12",
                    "body": "",
                    "statusCheckRollup": [],
                }
            ]

        with patch("scripts.mairon_reviews._run_gh", side_effect=gh):
            status, response = handle(self.state, {"op": "reviews"})
        self.assertEqual(status, 200)
        self.assertEqual(len(response["history"]), 2)
        self.assertTrue(
            all(
                entry["repository"] in self.repositories
                for entry in response["history"]
            )
        )
        card = next(
            card
            for card in response["cards"]
            if card["repository"] == "example-org/mairon"
        )
        self.assertEqual(card["decision"], "request changes")

    def test_checks_without_sha_are_unverified_and_all_failures_survive_summary(self):
        checks = [
            {"name": f"passing-{index}", "status": "completed", "conclusion": "success"}
            for index in range(32)
        ]
        checks.extend(
            [
                {
                    "name": "late-failure",
                    "status": "completed",
                    "conclusion": "failure",
                },
                {
                    "headSha": "b" * 40,
                    "name": "other-revision-failure",
                    "status": "completed",
                    "conclusion": "failure",
                },
                None,
            ]
        )

        def gh(*args):
            repo = args[args.index("--repo") + 1]
            return [
                {
                    "number": 12,
                    "title": "Review",
                    "headRefOid": self.head,
                    "url": f"https://github.com/{repo}/pull/12",
                    "body": "",
                    "statusCheckRollup": checks,
                }
            ]

        with patch("scripts.mairon_reviews._run_gh", side_effect=gh):
            status, response = handle(self.state, {"op": "reviews"})
        self.assertEqual(status, 200)
        evidence = response["cards"][0]["evidence"]
        self.assertTrue(
            any(
                "late-failure: failure (revision unverified)" in item
                for item in evidence
            )
        )
        self.assertTrue(
            any(
                "other-revision-failure: failure (at different revision" in item
                for item in evidence
            )
        )
        self.assertTrue(
            any("Coverage note: 2 additional non-failing" in item for item in evidence)
        )
        self.assertTrue(
            any("Coverage incomplete: 1 malformed" in item for item in evidence)
        )
        self.assertFalse(any("passing-31" in item for item in evidence))

    def test_card_decision_uses_history_older_than_display_page(self):
        history = [
            {
                "repository": "example-org/mairon",
                "number": 12,
                "head": self.head,
                "action": "approve",
                "at": 1,
            }
        ]
        history.extend(
            {
                "repository": "example-org/mairon",
                "number": number,
                "head": "b" * 40,
                "action": "request changes",
                "at": number,
            }
            for number in range(1, 1101)
        )
        (self.state / "reviews").mkdir()
        (self.state / "reviews/history.json").write_text(json.dumps(history))

        def gh(*args):
            repo = args[args.index("--repo") + 1]
            return [
                {
                    "number": 12,
                    "title": "Review",
                    "headRefOid": self.head,
                    "url": f"https://github.com/{repo}/pull/12",
                    "body": "",
                    "statusCheckRollup": [],
                }
            ]

        with patch("scripts.mairon_reviews._run_gh", side_effect=gh):
            status, response = handle(self.state, {"op": "reviews"})
        self.assertEqual(status, 200)
        self.assertEqual(len(response["history"]), 100)
        card = next(
            card
            for card in response["cards"]
            if card["repository"] == "example-org/mairon"
        )
        self.assertEqual(card["decision"], "approve")

    def test_new_decision_retains_complete_local_history(self):
        (self.state / "reviews").mkdir()
        history = [
            {
                "repository": "example-org/mairon",
                "number": number,
                "head": self.head,
                "action": "approve",
                "at": number,
            }
            for number in range(1, 1002)
        ]
        (self.state / "reviews/history.json").write_text(json.dumps(history))
        self.request_decision(number=2000)
        with patch(
            "scripts.mairon_reviews._run_gh",
            return_value={"state": "open", "draft": False, "head": {"sha": self.head}},
        ):
            status, _ = handle(
                self.state,
                {
                    "op": "decide",
                    "repository": "example-org/mairon",
                    "number": 2000,
                    "head": self.head,
                    "action": "request changes",
                },
            )
        self.assertEqual(status, 200)
        written = json.loads((self.state / "reviews/history.json").read_text())
        self.assertEqual(len(written), 1002)
        self.assertEqual(written[0]["number"], 1)
        self.assertEqual(written[-1]["number"], 2000)


if __name__ == "__main__":
    unittest.main()


class DecisionDeliveryImportTests(unittest.TestCase):
    def test_missing_delivery_module_fails_at_import_not_mid_request(self):
        # The per-function imports left DecisionDeliveryError unbound in the except
        # clause, so a missing module surfaced as UnboundLocalError during a request.
        import importlib.util
        import sys

        spec = importlib.util.spec_from_file_location(
            "mairon_reviews_isolated", Path(__file__).parents[1] / "scripts" / "mairon_reviews.py"
        )
        module = importlib.util.module_from_spec(spec)
        hidden = {"mairon_decision_delivery": None, "scripts.mairon_decision_delivery": None}
        with patch.dict(sys.modules, hidden), self.assertRaises(ImportError):
            spec.loader.exec_module(module)
