import tempfile
import unittest
from pathlib import Path

from supervisor.journal import Journal
from supervisor.ledger import Conflict
from supervisor.worker import inspect_attempt


class WorkerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "host.sqlite"
        self.journal = Journal(self.path)
        self.addCleanup(self.journal.close)
        self.assignment = {"id": "w1", "host": "linux", "generation": 1, "grant": "fixture"}
        self.key = ("w1", 1, "baseline")
        self.sha = "a" * 40
        self.receipt = {"argv": ["test"], "exit_code": 0, "checkout": self.sha,
                        "artifact_digest": "b" * 64}

    def prepare(self):
        self.journal.accept(self.assignment)
        self.journal.prepare(*self.key, ["test"], self.sha, "unsent input")

    def test_acceptance_is_durable_before_return_and_dedupe_after_restart(self):
        self.assertTrue(self.journal.accept(self.assignment))
        reopened = Journal(self.path)
        self.addCleanup(reopened.close)
        self.assertFalse(reopened.accept(self.assignment))
        self.assertEqual(["accepted"], [e["kind"] for e in reopened.outbox("w1", 1)])
        with self.assertRaises(Conflict):
            reopened.accept(self.assignment | {"host": "mac"})

    def test_uncertain_attempt_never_resubmits_or_overwrites_unsent_input(self):
        self.prepare()
        reopened = Journal(self.path)
        self.addCleanup(reopened.close)
        self.assertFalse(reopened.prepare(*self.key, ["test"], self.sha, "unsent input"))
        with self.assertRaises(Conflict):
            reopened.prepare(*self.key, ["test"], self.sha, "overwritten")
        self.assertEqual("unsent input", reopened.attempt(*self.key)["draft"])
        self.assertEqual("reconcile", inspect_attempt(reopened, *self.key, {"final_reply": "done"}))

    def test_only_independently_verified_receipt_can_complete_attempt(self):
        self.prepare()
        self.assertEqual("reattach", inspect_attempt(
            self.journal, *self.key, {"active_attempt": self.key}))
        self.assertEqual("reconcile", inspect_attempt(
            self.journal, *self.key, {"pid": 42, "receipt": self.receipt}))
        self.assertEqual("reconcile", inspect_attempt(
            self.journal, *self.key, {"receipt": self.receipt | {"checkout": "c" * 40},
                                     "observed_digest": "b" * 64}))
        self.assertEqual("verified", inspect_attempt(
            self.journal, *self.key, {"receipt": self.receipt, "observed_digest": "b" * 64}))
        self.assertFalse(self.journal.evidence(*self.key, self.receipt))
        self.assertEqual([1, 2, 3], [e["seq"] for e in self.journal.outbox("w1", 1)])
