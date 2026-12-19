"""Malformed optional title data must not interrupt report collection."""
from pathlib import Path
import runpy
import unittest


PARSE = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "prw_metrics.py"))["parse_operational_title"]


class OperationalTitleTests(unittest.TestCase):
    def test_object_title_is_unknown(self):
        self.assertIsNone(PARSE({"title": "[ready]"}))

    def test_numeric_title_is_unknown(self):
        self.assertIsNone(PARSE(42))

    def test_absent_and_unrecognized_titles_are_unknown(self):
        self.assertIsNone(PARSE(None))
        self.assertIsNone(PARSE("[not-a-status] title"))

    def test_recognized_title_keeps_existing_normalization(self):
        self.assertEqual(PARSE("  [ READY ] Title"), "ready")
