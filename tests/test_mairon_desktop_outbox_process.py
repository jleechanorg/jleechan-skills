"""Kill a disposable local worker before/after its no-op transport acceptance."""
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import tempfile
import unittest

from scripts.mairon_desktop_outbox import DesktopOutbox, Turn

ID = "10000000-0000-4000-8000-000000000001"
REV = "a" * 64
CHILD = """
from pathlib import Path
import os, sys
from scripts.mairon_desktop_outbox import DesktopOutbox
root = Path(sys.argv[1])
def fake_transport(turn):
    if sys.argv[3] == 'after':
        with (root / 'fake-transport-count').open('a') as f:
            f.write(turn.id + chr(10))
            f.flush()
            os.fsync(f.fileno())
    print('claimed', flush=True)
    sys.stdin.read()
    return True
with DesktopOutbox(root).worker() as worker:
    worker.drain_one(sys.argv[2], fake_transport)
"""


class ProcessTests(unittest.TestCase):
    def test_sigkill_releases_owner_and_never_replays_claim(self):
        for scenario in ("before", "after"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "outbox"
                initial = DesktopOutbox(root)
                initial.enqueue(Turn(ID, REV, "synthetic crash turn"))
                with subprocess.Popen([sys.executable, "-B", "-c", CHILD, str(root), REV, scenario],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
                    try:
                        with selectors.DefaultSelector() as ready:
                            ready.register(child.stdout, selectors.EVENT_READ)
                            self.assertTrue(ready.select(5), "child did not commit claim")
                        self.assertEqual(child.stdout.readline(), b"claimed\n")
                        self.assertEqual(initial.status(ID, REV)["state"], "dispatching")
                        with self.assertRaises(BlockingIOError), initial.worker():
                            self.fail("competing process acquired the sender lock")
                    finally:
                        if child.poll() is None:
                            child.kill()
                        self.assertEqual(child.wait(timeout=5), -signal.SIGKILL)
                reopened = DesktopOutbox(root)
                with reopened.worker() as worker:
                    self.assertIsNone(worker.drain_one(REV, lambda _: self.fail("replayed interrupted claim")))
                receipt = reopened.status(ID, REV)
                self.assertEqual((receipt["state"], receipt["reason"]), ("needs_attention", "interrupted"))
                count = root / "fake-transport-count"
                observed = count.read_text().splitlines() if count.exists() else []
                self.assertEqual(observed, [ID] if scenario == "after" else [])

    def test_worker_reentrancy_and_destination_mismatch_are_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            outbox = DesktopOutbox(Path(tmp) / "outbox")
            outbox.enqueue(Turn(ID, REV, "synthetic"))
            with outbox.worker() as worker:
                with self.assertRaises(ValueError):
                    worker.drain_one("bad-revision", lambda _: self.fail("invalid revision dispatched"))
                self.assertEqual(outbox.status(ID, REV)["state"], "queued")
                worker.drain_one("b" * 64, lambda _: self.fail("stale destination dispatched"))
                self.assertFalse(outbox.verified_reply(ID, REV))
                self.assertEqual(outbox.status(ID, REV)["reason"], "destination_changed")
