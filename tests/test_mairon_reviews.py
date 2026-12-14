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
            "jleechanorg/mairon": {
                "workflow": "Mairon staged review",
                "decisions": True,
            },
            "jleechanorg/roadmap": {"workflow": "Roadmap review", "decisions": False},
        }
        (self.state / "repositories.json").write_text(json.dumps(self.repositories))
        self.head = "a" * 40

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
        self.assertIn("PR body: Stage 4 review is ready.", evidence)
        self.assertIn("PR body: Evidence: 18 tests pass.", evidence)
        self.assertFalse(any("secret-value" in item for item in evidence))
        self.assertTrue(any("contract-tests: success" in item for item in evidence))
        self.assertFalse(any("stale" in item for item in evidence))
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(args[0] == "pr" for args in calls))

    def test_decision_records_locally_after_live_open_head_check(self):
        calls = []

        def gh(*args):
            calls.append(args)
            return {"state": "open", "head": {"sha": self.head}}

        body = {
            "op": "decide",
            "repository": "jleechanorg/mairon",
            "number": 12,
            "head": self.head,
            "action": "approve",
        }
        with patch("scripts.mairon_reviews._run_gh", side_effect=gh):
            status, response = handle(self.state, body)
        self.assertEqual((status, response), (200, {"ok": True}))
        self.assertEqual(calls, [("api", "repos/jleechanorg/mairon/pulls/12")])
        history = json.loads((self.state / "reviews/history.json").read_text())
        self.assertEqual(
            {
                key: history[0][key]
                for key in ("repository", "number", "head", "action")
            },
            {
                "repository": "jleechanorg/mairon",
                "number": 12,
                "head": self.head,
                "action": "approve",
            },
        )
        self.assertIsInstance(history[0]["at"], int)
        self.assertEqual(
            (self.state / "reviews/history.json").stat().st_mode & 0o777, 0o600
        )

    def test_stale_or_closed_pull_request_fails_without_history(self):
        for live in (
            {"state": "open", "head": {"sha": "b" * 40}},
            {"state": "closed", "head": {"sha": self.head}},
        ):
            with (
                self.subTest(live=live),
                patch("scripts.mairon_reviews._run_gh", return_value=live),
            ):
                status, response = handle(
                    self.state,
                    {
                        "op": "decide",
                        "repository": "jleechanorg/mairon",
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
            status, _ = handle(
                self.state,
                {
                    "op": "decide",
                    "repository": "jleechanorg/mairon",
                    "number": 12,
                    "head": self.head,
                    "action": "approve",
                },
            )
        self.assertEqual(status, 503)
        self.assertFalse((self.state / "reviews/history.json").exists())

    def test_unlisted_or_decision_disabled_repo_is_never_queried(self):
        for repository in ("someone/else", "jleechanorg/roadmap"):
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

    def test_media_is_local_metadata_bound_to_exact_repository_number_and_head(self):
        key = f"jleechanorg/mairon#12@{self.head}"
        old_key = f"jleechanorg/mairon#12@{'b' * 40}"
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
                    f"jleechanorg/roadmap#12@{self.head}": [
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
            if card["repository"] == "jleechanorg/mairon"
        )
        roadmap_card = next(
            card
            for card in response["cards"]
            if card["repository"] == "jleechanorg/roadmap"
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
                "repository": "jleechanorg/mairon",
                "number": 12,
                "head": self.head,
                "action": "approve",
                "at": 100,
            },
            {
                "repository": "jleechanorg/mairon",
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
            if card["repository"] == "jleechanorg/mairon"
        )
        self.assertEqual(card["decision"], "request changes")


if __name__ == "__main__":
    unittest.main()
