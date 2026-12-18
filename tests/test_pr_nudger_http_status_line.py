"""Exact GitHub CLI response parser with synthetic command output only."""
import ast
import json
from pathlib import Path
import re
from types import SimpleNamespace
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "scripts/pr_owner_nudger.py"
NAMES = {"_github_payload", "_rate_reset"}
NODES = [n for n in ast.parse(SOURCE.read_text()).body
         if isinstance(n, ast.FunctionDef) and n.name in NAMES]


class RateLimited(Exception):
    pass


API = dict(json=json, re=re, RateLimited=RateLimited)
exec(compile(ast.Module(body=NODES, type_ignores=[]), str(SOURCE), "exec"), API)
PARSE = API["_github_payload"]


class StatusLineTest(unittest.TestCase):
    def setUp(self):
        self.rates = []
        self.budget = SimpleNamespace(now=100, rate_limit=lambda *args: self.rates.append(args))

    def test_partial_status_line_yields_normal_parse_error(self):
        with self.assertRaisesRegex(ValueError, "response status"):
            PARSE("HTTP/2\r\n\r\n{}", self.budget)
        self.assertEqual(self.rates, [])

    def test_nonnumeric_status_has_stable_error(self):
        with self.assertRaisesRegex(ValueError, "response status"):
            PARSE("HTTP/2 unknown\n\n{}", self.budget)

    def test_valid_http2_and_bare_json_still_parse(self):
        self.assertEqual(PARSE('HTTP/2 200\r\n\r\n{"ok":true}', self.budget), {"ok": True})
        self.assertEqual(PARSE('{"ok":true}', self.budget), {"ok": True})

    def test_429_still_records_the_rate_limit(self):
        with self.assertRaises(RateLimited):
            PARSE("HTTP/2 429\nRetry-After: 7\n\n{}", self.budget)
        self.assertEqual(self.rates, [(107, "secondary")])


if __name__ == "__main__":
    unittest.main()
