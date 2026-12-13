import tempfile
import unittest
from pathlib import Path

from supervisor.ledger import Conflict, Ledger


class LedgerTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "ledger.sqlite"
        self.store = Ledger(self.path)
        self.addCleanup(self.store.close)

    def submit(self, channel="app", message="m1", command="c1", goal="test",
               host="linux", resources=("repo:example/project:refs/heads/demo",),
               actor="owner"):
        return self.store.submit(actor, channel, message, command, goal, host, resources)

    def test_retries_across_channels_return_same_assignment_and_one_delivery(self):
        first = self.submit()
        second = self.submit(channel="direct", message="m2")
        restarted = Ledger(self.path)
        self.addCleanup(restarted.close)
        self.assertEqual(first, second)
        self.assertEqual(first, restarted.submit("owner", "direct", "m2", "c1",
                                               "test", "linux",
                                               ("repo:example/project:refs/heads/demo",)))
        self.assertEqual(1, len(restarted.snapshot()["work"]))
        self.assertEqual(1, len(restarted.updates(0)))

    def test_inbox_keys_are_scoped_to_principal_and_channel(self):
        a = self.submit()
        b = self.submit(actor="second", resources=("repo:example/project:refs/heads/second",))
        self.assertNotEqual(a["id"], b["id"])
        self.assertEqual(2, len(self.store.snapshot()["work"]))

    def test_duplicate_ids_cannot_change_goal_or_reuse_message(self):
        self.submit()
        with self.assertRaises(Conflict):
            self.submit(channel="direct", message="m2", goal="another goal")
        with self.assertRaises(Conflict):
            self.submit(command="c2", goal="another goal")
        self.assertEqual(1, len(self.store.updates(0)))

    def test_overlapping_resource_bundle_cannot_reserve_a_second_owner(self):
        shared = "repo:example/project:refs/heads/demo"
        self.submit(resources=(shared, "pr:example/project:948"))
        with self.assertRaises(Conflict):
            self.submit(message="m2", command="c2", host="mac",
                        resources=("checkout:fixture-worktree", shared))
        self.assertEqual(1, len(self.store.snapshot()["work"]))
        self.submit(message="m2", command="c2", resources=("checkout:fixture-worktree",))
        self.assertEqual(2, len(self.store.snapshot()["work"]))

    def test_rollback_leaves_no_inbox_claim_or_partial_delivery(self):
        self.store.db.execute("""CREATE TRIGGER crash BEFORE INSERT ON outbox
            BEGIN SELECT RAISE(ABORT, 'fixture crash'); END""")
        with self.assertRaisesRegex(Exception, "fixture crash"):
            self.submit()
        self.assertEqual([], self.store.snapshot()["work"])
        self.assertEqual([], self.store.updates(0))
        self.store.db.execute("DROP TRIGGER crash")
        self.submit()
        self.assertEqual(1, len(self.store.updates(0)))

    def test_out_of_order_evidence_updates_only_after_gap_closes(self):
        work = self.submit()["id"]
        cursor = self.store.snapshot()["cursor"]
        self.assertEqual(0, self.store.record(work, 1, 2, "event-2", "digest-2"))
        self.assertEqual([], self.store.updates(cursor))
        self.assertEqual(2, self.store.record(work, 1, 1, "event-1", "digest-1"))
        self.assertEqual(2, self.store.record(work, 1, 2, "event-2", "digest-2"))
        self.assertEqual(["digest-1", "digest-2"],
                         [event["data"]["evidence"] for event in self.store.updates(cursor)])
        self.assertEqual(2, self.store.snapshot()["work"][0]["acked_seq"])
        with self.assertRaises(Conflict):
            self.store.record(work, 1, 2, "event-2", "changed")

    def test_wrong_generation_cannot_advance_visible_evidence(self):
        work = self.submit()["id"]
        with self.assertRaises(Conflict):
            self.store.record(work, 2, 1, "forged-future-event", "digest")
        self.assertEqual(0, self.store.snapshot()["work"][0]["acked_seq"])

    def test_stop_is_conditional_and_does_not_release_resources(self):
        work = self.submit()
        stopped = self.store.stop(work["id"], work["revision"])
        self.assertEqual("stop_requested", stopped["desired"])
        with self.assertRaises(Conflict):
            self.store.stop(work["id"], work["revision"])
        with self.assertRaises(Conflict):
            self.submit(message="m2", command="c2")


if __name__ == "__main__":
    unittest.main()
