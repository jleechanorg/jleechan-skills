"""PR metrics table labels have one display line for all common line endings."""
from pathlib import Path
import runpy
import unittest


CELL = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "prw_metrics.py"))["_cell"]


class DashboardLineEndingsTests(unittest.TestCase):
    def test_windows_line_ending_becomes_one_space(self):
        self.assertEqual(CELL("Work\r\nIn progress"), "Work In progress")

    def test_carriage_return_becomes_space(self):
        self.assertEqual(CELL("Work\rIn progress"), "Work In progress")

    def test_unix_newline_and_pipe_are_still_handled(self):
        self.assertEqual(CELL("One|Two\nThree"), "One\\|Two Three")

    def test_regular_title_is_preserved(self):
        self.assertEqual(CELL("Fix import"), "Fix import")
