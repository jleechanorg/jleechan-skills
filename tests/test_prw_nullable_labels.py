"""Nullable label nodes must not abort a valid PR snapshot."""
from pathlib import Path
import runpy
import unittest


RECORD = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "prw_metrics.py"))["_record"]


def record(labels):
    return RECORD("org/repo", {
        "number": 7, "url": "https://example.test/pull/7", "title": "[ready] Fixture",
        "createdAt": "2026-12-18T12:00:00Z", "closedAt": None, "mergedAt": None,
        "isDraft": True, "labels": {"nodes": labels},
        "timelineItems": {"nodes": [], "pageInfo": {"hasNextPage": False}},
    })


class NullableLabelsTests(unittest.TestCase):
    def test_null_entries_do_not_hide_valid_labels(self):
        row = record([None, {"name": "stage:2-evidence"}])
        self.assertEqual(row["labels"], ["stage:2-evidence"])
        self.assertEqual(row["status"], "ready")

    def test_nontext_and_missing_names_are_omitted(self):
        self.assertEqual(record([{"name": []}, {}, "old"])["labels"], [])

    def test_known_label_order_is_unchanged(self):
        self.assertEqual(record([{"name": "first"}, {"name": "second"}])["labels"],
                         ["first", "second"])

    def test_no_labels_stays_empty(self):
        self.assertEqual(record([])["labels"], [])
