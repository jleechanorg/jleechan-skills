"""A repeated CLI repository must not redo both searches or overwrite health."""
from pathlib import Path
import runpy
import unittest


COLLECT = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "prw_metrics.py"))["collect"]
CUTOFF = "2026-12-18T12:00:00Z"


class DuplicateRepositoryTests(unittest.TestCase):
    def collect(self, repos):
        searches = []

        def run(args):
            searches.append(next(arg for arg in args if arg.startswith("search=")))
            return {"data": {"search": {
                "issueCount": 0, "nodes": [], "pageInfo": {"hasNextPage": False},
            }}}

        _, health = COLLECT(repos, CUTOFF, run)
        return searches, health

    def test_repeated_repository_only_fetches_two_searches(self):
        searches, health = self.collect(["org/one", "org/one"])
        self.assertEqual(len(searches), 2)
        self.assertEqual(health["org/one"]["pages"], 2)

    def test_distinct_repositories_keep_first_seen_order(self):
        searches, health = self.collect(["org/z", "org/a", "org/z"])
        self.assertEqual([query.split()[0] for query in searches],
                         ["search=repo:org/z"] * 2 + ["search=repo:org/a"] * 2)
        self.assertEqual(list(health), ["org/z", "org/a"])

    def test_empty_input_does_not_search(self):
        self.assertEqual(self.collect([]), ([], {}))
