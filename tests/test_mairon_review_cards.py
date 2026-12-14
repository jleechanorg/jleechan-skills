import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.mairon_reviews import handle

REPO = "example-org/mairon"
OLD, NEW = "a" * 40, "b" * 40


class MaironReviewCardTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.state = Path(temporary.name)
        self.head = OLD
        self.write_config({"workflow": "Staged review", "decisions": True})
        self.request(OLD)

    def write_config(self, settings):
        (self.state / "repositories.json").write_text(json.dumps({REPO: settings}))

    def request(self, head):
        (self.state / "decision-requests.json").write_text(json.dumps([{
            "repository": REPO, "number": 7, "head": head, "ownerType": "human",
            "owner": "reviewer", "state": "unresolved",
        }]))

    def gh(self, *args):
        if args[0] == "pr":
            return [{
                "number": 7, "title": "Change", "headRefOid": self.head, "isDraft": False,
                "url": f"https://github.com/{REPO}/pull/7", "body": "Evidence: tests pass.",
                "statusCheckRollup": [
                    {"headSha": self.head, "name": "unit", "status": "completed", "conclusion": "success"},
                    {"headSha": OLD, "name": "lint", "status": "completed", "conclusion": "success"},
                ],
            }]
        return {"state": "open", "draft": False, "head": {"sha": self.head}}

    def cards(self):
        with patch("scripts.mairon_reviews._run_gh", side_effect=self.gh):
            return handle(self.state, {"op": "reviews"})[1]["cards"]

    def decide(self, head):
        body = {"op": "decide", "repository": REPO, "number": 7, "head": head, "action": "approve"}
        with patch("scripts.mairon_reviews._run_gh", side_effect=self.gh):
            return handle(self.state, body)

    def test_card_links_pr_and_carries_evidence_for_its_head(self):
        card = self.cards()[0]
        self.assertEqual(card["url"], f"https://github.com/{REPO}/pull/7")
        self.assertEqual(card["head"], OLD)
        self.assertTrue(any(line.startswith("PR body claim") for line in card["evidence"]))

    def test_approval_is_bound_to_head_and_goes_stale_on_a_new_head(self):
        self.assertEqual(self.decide(OLD)[0], 200)
        self.assertEqual(self.cards()[0]["decision"], "approve")
        self.head = NEW
        card = self.cards()[0]
        self.assertEqual(card["head"], NEW)
        self.assertNotIn("decision", card)
        self.assertFalse(card["needsDecision"])
        self.assertEqual(self.decide(NEW)[0], 409)

    def test_unresolved_request_for_an_old_head_cannot_be_approved_after_a_push(self):
        self.head = NEW
        status, response = self.decide(OLD)
        self.assertEqual(status, 409)
        self.assertIn("head has changed", response["error"])

    def test_required_checks_are_judged_at_the_card_head_only(self):
        self.write_config({
            "workflow": "Staged review", "decisions": True,
            "rules": {"requiredChecks": ["unit", "lint", "e2e"]},
        })
        evidence = self.cards()[0]["evidence"]
        self.assertIn(f"Required check unit: passed at {OLD}", evidence)
        self.assertIn(f"Required check lint: passed at {OLD}", evidence)
        self.assertIn(f"Required check e2e: missing at {OLD}", evidence)
        self.head = NEW
        evidence = self.cards()[0]["evidence"]
        self.assertIn(f"Required check lint: missing at {NEW}", evidence)

    def test_invalid_rules_fail_configuration_closed(self):
        for rules in ({"requiredChecks": "unit"}, {"requiredChecks": [""]}, {"other": []}, []):
            with self.subTest(rules=rules):
                self.write_config({"workflow": "Staged review", "decisions": True, "rules": rules})
                self.assertEqual(handle(self.state, {"op": "reviews"})[0], 500)
