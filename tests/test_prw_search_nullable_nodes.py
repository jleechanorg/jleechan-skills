"""Nullable search rows should not abort adjacent valid records."""
from pathlib import Path
import runpy
import unittest


SEARCH = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "prw_metrics.py"))["_search_pages"]
PR = {"__typename": "PullRequest", "number": 42}


def run_search(nodes, count):
    state = {"pages": 0}
    def runner(_args):
        return {"data": {"search": {
            "nodes": nodes, "issueCount": count, "pageInfo": {"hasNextPage": False},
        }}}
    return list(SEARCH("org/repo", "fixture", runner, state)), state["pages"]


class SearchNullableRowsTests(unittest.TestCase):
    def test_null_neighbor_does_not_hide_an_actual_pr(self):
        self.assertEqual(run_search([None, PR], 1), ([PR], 1))

    def test_nonobject_neighbor_is_not_a_record(self):
        self.assertEqual(run_search(["old", PR], 1), ([PR], 1))

    def test_count_gap_still_marks_the_search_incomplete(self):
        with self.assertRaisesRegex(RuntimeError, "search truncated"):
            run_search([None, PR], 2)

    def test_no_rows_remains_a_successful_single_page(self):
        self.assertEqual(run_search([], 0), ([], 1))
