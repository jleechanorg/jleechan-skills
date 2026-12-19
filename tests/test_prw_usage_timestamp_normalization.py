"""An unrepresentable UTC timestamp should be skipped like any invalid row."""

from datetime import UTC, datetime
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "prw_local_usage.py"
with patch.object(sys, "path", [str(SCRIPT.parent), *sys.path]):
    PARSE = runpy.run_path(str(SCRIPT))["parse_ts"]


class UsageTimestampNormalization(unittest.TestCase):
    def test_upper_bound_overflows_in_utc(self):
        self.assertIsNone(PARSE("9999-12-31T23:59:59-01:00"))

    def test_lower_bound_overflows_in_utc(self):
        self.assertIsNone(PARSE("0001-01-01T00:00:00+01:00"))

    def test_normal_offset_converts_to_utc(self):
        self.assertEqual(PARSE("2026-01-01T03:00:00+03:00"), datetime(2026, 1, 1, tzinfo=UTC))

    def test_invalid_and_naive_inputs_keep_existing_contract(self):
        self.assertIsNone(PARSE("not a timestamp"))
        self.assertEqual(PARSE("2026-01-01T00:00:00"), datetime(2026, 1, 1, tzinfo=UTC))


if __name__ == "__main__":
    unittest.main()
