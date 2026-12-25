"""Synthetic contract tests for Instinct chat grouping invariants.

Production grouping MUST remain disabled while no live role/edge evidence is
available. This test only validates the synthetic fixture and reference
predicate; it does not enable grouping or touch live data.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

FIXTURE_PATH = (
    Path(__file__).resolve().parent.parent
    / "mairon"
    / "fixtures"
    / "instinct-chat-grouping.json"
)


def evaluate_grouping(rows: list[dict]) -> tuple[list[str], dict[str, str]]:
    """Reference predicate for synthetic Instinct chat grouping invariants.

    Only a verified same-chat agent reply paired unambiguously with a verified
    agent request may collapse into that request. Personal, unknown,
    unverified, ambiguous, orphan, or cross-chat rows stay visible.
    """
    by_id = {row["id"]: row for row in rows}
    candidates_by_parent: dict[str, list[dict]] = {}

    for row in rows:
        parent_id = row.get("parent_id")
        if not parent_id:
            continue
        parent = by_id.get(parent_id)
        if parent is None:
            continue
        if row.get("role") != "agent_reply":
            continue
        if parent.get("role") != "agent_request":
            continue
        if row.get("verified_edge") is not True or parent.get("verified_edge") is not True:
            continue
        if row.get("chat_id") != parent.get("chat_id"):
            continue
        if row.get("transport") == "imessage":
            # iMessage stays flat; Reply points to the original in-app only.
            continue
        candidates_by_parent.setdefault(parent_id, []).append(row)

    collapsed_into: dict[str, str] = {}
    for parent_id, replies in candidates_by_parent.items():
        if len(replies) == 1:
            collapsed_into[replies[0]["id"]] = parent_id

    visible_ids = [row["id"] for row in rows if row["id"] not in collapsed_into]
    return visible_ids, collapsed_into


class InstinctChatGroupingFixtureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

    def test_production_grouping_remains_disabled(self) -> None:
        self.assertIs(self.data["production_grouping_enabled"], False)
        self.assertEqual(self.data["imessage_delivery"], "flat")
        self.assertEqual(self.data["reply_scope"], "in_app_original_only")
        self.assertTrue(self.data["reason"])

    def test_fixture_cases_satisfy_grouping_invariants(self) -> None:
        cases = self.data["cases"]
        self.assertGreaterEqual(len(cases), 8)
        names = [case["name"] for case in cases]
        self.assertEqual(len(names), len(set(names)), "duplicate fixture case name")

        required = {
            "verified_same_chat_agent_pair_may_collapse",
            "personal_row_stays_visible",
            "unknown_role_stays_visible",
            "ambiguous_multiple_replies_stay_visible",
            "unverified_edge_stays_visible",
            "cross_chat_reply_stays_visible",
            "missing_parent_reply_stays_visible",
            "imessage_flat_reply_stays_visible",
        }
        self.assertTrue(required.issubset(set(names)))

        for case in cases:
            with self.subTest(case=case["name"]):
                visible, collapsed = evaluate_grouping(case["rows"])
                self.assertEqual(visible, case["expected_visible_ids"])
                self.assertEqual(collapsed, case["expected_collapsed_into"])
                self.assertEqual(bool(collapsed), case["expected_collapsed"])

    def test_imessage_rows_never_claim_native_thread_nesting(self) -> None:
        for case in self.data["cases"]:
            for row in case["rows"]:
                if row.get("transport") == "imessage":
                    with self.subTest(case=case["name"], row=row["id"]):
                        self.assertIsNone(row.get("imessage_thread_originator"))


if __name__ == "__main__":
    unittest.main()
