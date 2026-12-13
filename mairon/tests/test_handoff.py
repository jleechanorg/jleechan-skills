import tempfile
import unittest
from pathlib import Path

from supervisor.grants import Budget, Denied
from supervisor.handoff import handoff
from supervisor.ledger import Conflict, Ledger


class HandoffTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = Ledger(Path(tmp.name) / "ledger.sqlite")
        self.addCleanup(self.ledger.close)
        self.work = self.ledger.submit("fixture", "app", "m1", "c1", "baseline", "linux",
                                       ["checkout:fixture"])["id"]
        self.proof = dict(host="linux", generation=1, kind="released", quiescent=True,
                          writes_reconciled=True, usage_reconciled=True)

    def transfer(self, expect, proof=None):
        return handoff(self.ledger, self.work, expect, "mac", proof or self.proof,
                       lambda work, artifact: artifact)

    def test_stop_pending_and_timeout_do_not_transfer(self):
        with self.assertRaises(Denied):
            self.transfer(1)
        self.ledger.stop(self.work, 1)
        with self.assertRaises(Denied):
            self.transfer(2, self.proof | {"kind": "timed_out"})
        self.assertEqual("linux", self.ledger.snapshot()["work"][0]["host"])

    def test_unsettled_reservation_blocks_then_cas_holds_resource(self):
        budget = Budget(self.ledger, self.work, 4)
        budget.allocate("linux", 4)
        budget.reserve("linux", "test", 1)
        self.ledger.stop(self.work, 1)
        with self.assertRaises(Denied):
            self.transfer(2)
        budget.settle("linux", "test", 1)
        state = self.transfer(2)
        self.assertEqual(("mac", 2, "awaiting_grant"), (state["host"], state["generation"], state["desired"]))
        with self.assertRaises(Conflict):
            self.transfer(2)
        with self.assertRaises(Conflict):
            self.ledger.submit("fixture", "app", "m2", "c2", "racing", "linux", ["checkout:fixture"])
        cursor = self.ledger.snapshot()["cursor"]
        self.assertEqual(0, self.ledger.record(self.work, 1, 1, "late", "old"))
        self.assertEqual([], self.ledger.updates(cursor))
        self.assertEqual(0, self.ledger.snapshot()["work"][0]["acked_seq"])
        self.assertEqual(1, self.ledger.db.execute(
            "SELECT COUNT(*) FROM evidence WHERE event_id='late'").fetchone()[0])

    def test_release_must_bind_to_old_owner_and_generation(self):
        self.ledger.stop(self.work, 1)
        with self.assertRaises(Denied):
            self.transfer(2, self.proof | {"generation": 99})
        self.assertEqual("linux", self.ledger.snapshot()["work"][0]["host"])
