"""Invalid continuation pages must not modify the retained timeline."""

import ast
from pathlib import Path
import unittest


def complete(node, pages):
    path = Path(__file__).resolve().parents[1] / "scripts" / "prw_metrics.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_complete_timeline")
    scope = {"_MAX_EXTRA_TIMELINE_PAGES": 5, "_NODE_QUERY": "fixture"}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(path), "exec"), scope)
    page_iter = iter(pages)
    scope[fn.name](node, lambda _args: {"data": {"node": {"timelineItems": next(page_iter)}}})


def initial():
    return {"id": "fixture", "timelineItems": {
        "nodes": [{"id": "first"}], "pageInfo": {"hasNextPage": True, "endCursor": "a"}
    }}


class TimelinePageAtomicity(unittest.TestCase):
    def test_missing_page_info_cannot_append_events(self):
        node = initial()
        complete(node, [{"nodes": [{"id": "unverified"}]}])
        self.assertEqual(node, initial())

    def test_wrong_nodes_shape_cannot_replace_good_page(self):
        node = initial()
        complete(node, [{"nodes": "invalid", "pageInfo": {"hasNextPage": False}}])
        self.assertEqual(node, initial())

    def test_non_boolean_next_page_flag_cannot_mark_complete(self):
        node = initial()
        complete(node, [{"nodes": [{"id": "unverified"}], "pageInfo": {"hasNextPage": 0}}])
        self.assertEqual(node, initial())

    def test_valid_page_is_appended_and_completes_timeline(self):
        node = initial()
        complete(node, [{"nodes": [{"id": "second"}], "pageInfo": {"hasNextPage": False}}])
        self.assertEqual(node["timelineItems"]["nodes"], [{"id": "first"}, {"id": "second"}])
        self.assertIs(node["timelineItems"]["pageInfo"]["hasNextPage"], False)


if __name__ == "__main__":
    unittest.main()
