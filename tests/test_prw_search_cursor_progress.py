"""A stalled GitHub search cursor should be marked incomplete, not looped."""

import ast
from pathlib import Path
import unittest


def load_search():
    path = Path(__file__).resolve().parents[1] / "scripts" / "prw_metrics.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_search_pages")
    scope = {"_QUERY": "fixture"}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"), scope)
    return scope[node.name]


def page(continuing, end, nodes=()):
    return {"data": {"search": {"issueCount": 0, "nodes": list(nodes),
                                "pageInfo": {"hasNextPage": continuing, "endCursor": end}}}}


class CursorProgress(unittest.TestCase):
    def read(self, pages):
        calls = []
        pending = iter(pages)

        def runner(args):
            calls.append(args)
            result = next(pending, None)
            if result is None:
                raise AssertionError("extra query")
            return result
        return calls, lambda: list(load_search()("example/repo", "query", runner, {"pages": 0}))

    def test_missing_cursor_fails_before_repeating_initial_query(self):
        calls, read = self.read([page(True, None)])
        with self.assertRaisesRegex(RuntimeError, "cursor did not advance"):
            read()
        self.assertEqual(len(calls), 1)

    def test_repeated_cursor_fails_before_making_another_query(self):
        calls, read = self.read([page(True, "c1"), page(True, "c1")])
        with self.assertRaisesRegex(RuntimeError, "cursor did not advance"):
            read()
        self.assertEqual(len(calls), 2)
        self.assertIn("cursor=c1", calls[1])

    def test_advancing_cursor_accepts_final_page(self):
        node = {"__typename": "PullRequest", "number": 1}
        calls, read = self.read([page(True, "c1"), page(False, None, [node])])
        self.assertEqual(read(), [node])
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
