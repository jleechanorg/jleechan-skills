"""A malformed attribution object must not hide a valid timeline event."""
from pathlib import Path
import runpy
import unittest


MODULE = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "prw_metrics.py"))
ACTOR = MODULE["_actor"]
EVENT = MODULE["_event"]


class TimelineActorShapeTests(unittest.TestCase):
    def test_nonobject_actor_leaves_timeline_event_unattributed(self):
        event = EVENT({"__typename": "IssueComment", "createdAt": "2026-12-18T15:00:00Z",
                       "author": ["fixture"]})
        self.assertEqual((event["type"], event["actor"], event["actor_type"]), ("comment", None, None))

    def test_invalid_fields_are_not_published(self):
        self.assertEqual(ACTOR({"login": ["old"], "__typename": {"old": "Bot"}}), (None, None))

    def test_valid_attribution_remains_intact(self):
        self.assertEqual(ACTOR({"login": "fixture", "__typename": "Bot"}), ("fixture", "Bot"))

    def test_null_actor_remains_unattributed(self):
        self.assertEqual(ACTOR(None), (None, None))
