"""ISO UTC formatting and parsing share a portable four-digit year."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import runpy
import unittest


MODULE = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "prw_metrics.py"))
FORMAT = MODULE["format_iso_utc"]
PARSE = MODULE["parse_iso_utc"]


class UTCYearPaddingTests(unittest.TestCase):
    def test_early_year_has_required_padding(self):
        self.assertEqual(FORMAT(datetime(42, 1, 2, tzinfo=timezone.utc)), "0042-01-02T00:00:00Z")

    def test_early_year_round_trips(self):
        value = datetime(1, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(PARSE(FORMAT(value)), value)

    def test_current_year_and_second_precision_stay_same(self):
        value = datetime(2026, 12, 18, 15, 0, 1, 123456, tzinfo=timezone.utc)
        self.assertEqual(FORMAT(value), "2026-12-18T15:00:01Z")

    def test_offsets_are_converted_to_utc(self):
        value = datetime(2026, 12, 18, 8, tzinfo=timezone(timedelta(hours=-8)))
        self.assertEqual(FORMAT(value), "2026-12-18T16:00:00Z")
