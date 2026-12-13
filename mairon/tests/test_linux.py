import tempfile
import unittest
from pathlib import Path

from supervisor.deadline import remaining
from supervisor.linux import host_lock, observe


class LinuxTest(unittest.TestCase):
    def test_suspend_elapsed_boot_change_supervisor_or_watchdog_loss(self):
        basis = {"boot_id": "boot", "boottime": 20, "deadline": 30}
        self.assertEqual(5, remaining(basis, boot_id="boot", boottime=25, watchdog=True))
        for observed in ({"boot_id": "other", "boottime": 25, "watchdog": True},
                         {"boot_id": "boot", "boottime": 32, "watchdog": True},
                         {"boot_id": "boot", "boottime": 19, "watchdog": True},
                         {"boot_id": "boot", "boottime": 25, "watchdog": False}):
            with self.subTest(observed=observed):
                self.assertEqual(0, remaining(basis, **observed))

    def test_lock_prevents_duplicate_instance_and_releases_at_close(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d) / "stable"
            with host_lock(state) as owner:
                self.assertTrue(owner)
                with host_lock(state) as duplicate:
                    self.assertFalse(duplicate)
            with host_lock(state) as restarted:
                self.assertTrue(restarted)

    def test_no_unattended_launch_even_if_controls_are_claimed_by_caller(self):
        self.assertEqual("reattach", observe("verified-active", {}))
        self.assertEqual("reconcile", observe("unknown", {}))
        self.assertEqual("observation-only", observe(
            "free", {"isolated": True, "watchdog": True, "boot_verified": True}))
