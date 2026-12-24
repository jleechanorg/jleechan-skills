"""One overflowing UTC timestamp must not abort a PR metrics import."""
import json
from pathlib import Path
import runpy
import tempfile
import unittest


LOAD = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "prw_metrics.py"))["load_usage_feeds"]
VALID = "2026-12-18T14:00:00Z"
OVERFLOW = "9999-12-31T23:59:59-01:00"


class UsageFeedTimestampTests(unittest.TestCase):
    def load(self, generated=VALID, sessions=()):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "fixture.json"
            source.write_text(json.dumps({
                "schema": "prw-local-usage.v1", "machine": "fixture",
                "generated_at": generated, "sessions": sessions,
            }), encoding="utf-8")
            return LOAD([str(source)])

    def session(self, key, last=VALID):
        return {"tool": "fixture", "session_id": key, "first_at": VALID,
                "last_at": last, "active_sec": 0, "models": {}}

    def test_overflowing_feed_header_is_skipped(self):
        feeds, problems = self.load(generated=OVERFLOW)
        self.assertEqual(feeds, [])
        self.assertEqual(problems, ["fixture.json: unreadable (OverflowError)"])

    def test_overflowing_session_does_not_hide_valid_sibling(self):
        valid = self.session("good")
        feeds, problems = self.load(sessions=[self.session("bad", OVERFLOW), valid])
        self.assertEqual(feeds[0]["sessions"], [valid])
        self.assertEqual(problems, ["fixture.json: dropped 1 invalid sessions"])

    def test_valid_feed_has_no_errors(self):
        valid = self.session("good")
        feeds, problems = self.load(sessions=[valid])
        self.assertEqual(feeds[0]["sessions"], [valid])
        self.assertEqual(problems, [])
