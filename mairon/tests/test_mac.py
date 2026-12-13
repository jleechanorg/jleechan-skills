import unittest

from supervisor.mac import observe


class MacObservationTest(unittest.TestCase):
    def test_full_matching_captures_only_classify_existing_work(self):
        first = dict(at=20, session="session-1", full=True, transcript_bytes=260, process=False)
        self.assertEqual("observation-only", observe(first, first | {"at": 45}))
        self.assertEqual("reattach", observe(first, first | {"at": 45, "transcript_bytes": 300}))
        self.assertEqual("reattach", observe(first, first | {"at": 45, "process": True}))

    def test_incomplete_wrong_interval_or_missing_route_never_dispatches(self):
        first = dict(at=20, session="session-1", full=True, transcript_bytes=260, process=False)
        for second in (first | {"at": 29}, first | {"at": 45, "full": False},
                       first | {"at": 45, "session": "different"},
                       first | {"at": 45, "transcript_bytes": 120}):
            with self.subTest(second=second):
                self.assertEqual("reconcile", observe(first, second))
        self.assertEqual("unavailable", observe(first, first | {"at": 45}, resource_available=False))
