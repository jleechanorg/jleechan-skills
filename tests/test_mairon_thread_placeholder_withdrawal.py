"""Relay half of e80825b7: a pending turn's placeholder is withdrawn with no correlated row.

The iPhone ThreadStore cached the placeholder from the first page. When a retried send leaves
two header rows for the turn, the relay stops sending the placeholder (the turn is in the header
index) and sends both rows as external, so nothing on a later page ever settles the cached copy.
ThreadStoreTests.testSettledPlaceholderIsDroppedWhenTheRelayStopsSendingIt is the client half.
"""
import unittest

from test_mairon_thread import BASE_MS, T1, Fixture


class PlaceholderWithdrawalTests(Fixture):
    def test_retried_send_withdraws_the_placeholder_without_a_correlated_row(self):
        self.turn(T1, "queued", state="uncertain", timeline={"dispatch": BASE_MS / 1000})
        self.chat.msg("earlier", ms=BASE_MS - 1000)
        self.serve()
        first = self.thread()
        self.assertIn("turn:" + T1, [i["guid"] for i in first["items"]])
        self.header_row(T1, ms=BASE_MS + 1000)
        self.header_row(T1, ms=BASE_MS + 2000)
        forward = self.thread(after=first["next_after"])
        self.assertFalse(forward["has_more"])
        self.assertFalse(forward["stale"])
        self.assertNotIn("turn:" + T1, [i["guid"] for i in forward["items"]])
        self.assertEqual([i["origin"] for i in forward["items"]], ["external", "external"])
        self.assertTrue(all(i["turn"] is None for i in forward["items"]))
        newest = self.thread()
        self.assertNotIn("turn:" + T1, [i["guid"] for i in newest["items"]])
        self.assertFalse(any((i["turn"] or {}).get("id") == T1 for i in newest["items"]))


if __name__ == "__main__":
    unittest.main()
