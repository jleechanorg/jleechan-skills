"""GraphQL nullable timeline nodes never poison adjacent valid events."""
from pathlib import Path
import runpy
import unittest


EVENT = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "prw_metrics.py"))["_event"]


class TimelineNodeTests(unittest.TestCase):
    def test_null_placeholders_do_not_hide_neighboring_event(self):
        valid = {"__typename": "IssueComment", "createdAt": "2026-12-18T14:00:00Z",
                 "author": {"login": "fixture", "__typename": "User"}}
        normalized = [event for node in [None, valid, None] if (event := EVENT(node))]
        self.assertEqual([(event["type"], event["actor"]) for event in normalized],
                         [("comment", "fixture")])

    def test_malformed_nonobject_or_typename_is_unusable(self):
        for node in [[], "placeholder", {"__typename": ["IssueComment"]}]:
            with self.subTest(node=node):
                self.assertIsNone(EVENT(node))

    def test_missing_actor_preserves_event_with_unknown_attribution(self):
        row = {"__typename": "IssueComment", "createdAt": "2026-12-18T14:00:00Z", "author": None}
        event = EVENT(row)
        self.assertEqual(event["type"], "comment")
        self.assertIsNone(event["actor"])


if __name__ == "__main__":
    unittest.main()
