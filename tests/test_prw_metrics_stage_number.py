"""Display ordering should tolerate legacy or malformed stage labels."""

from pathlib import Path
import runpy
import unittest


MODULE = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "prw_metrics.py"))
NUMBER = MODULE["_stage_number"]


class StageNumber(unittest.TestCase):
    def test_canonical_stage_orders_match_policy(self):
        self.assertEqual([NUMBER(f"stage:{n}-fixture") for n in range(6)], list(range(6)))

    def test_superscript_digit_is_not_a_parser_error(self):
        self.assertEqual(NUMBER("stage:²-review"), 99)

    def test_international_digit_is_not_a_canonical_stage(self):
        self.assertEqual(NUMBER("stage:٣-review"), 99)

    def test_malformed_or_unrelated_label_falls_back(self):
        self.assertEqual(NUMBER("unrelated"), 99)
        self.assertEqual(NUMBER("other:3-review"), 99)
        self.assertEqual(NUMBER("stage:review"), 99)


if __name__ == "__main__":
    unittest.main()
