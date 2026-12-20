"""Emit real relay response bytes from a synthetic, loopback-only transcript."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tests"))
from test_mairon_thread_provenance import CapableTranscriptTests, ProviderFixture, T1
from mairon_thread_provenance import ProofScope, ProviderAssociation


def capture():
    fixture = CapableTranscriptTests()
    fixture.setUp()
    try:
        provider = ProviderFixture()
        fixture.turn(T1, "Synthetic original")
        _, guid = fixture.header_row(T1)
        fixture.chat.msg("Unrelated synthetic transcript row")
        fixture.serve(thread_provenance_source=provider)
        handshake = fixture.see()
        scope = ProofScope(handshake["scope"]["binding"], handshake["scope"]["epoch"])
        provider.events = [ProviderAssociation(scope, "out", T1, guid, "synthetic-original")]
        status, lanes = fixture.post({"op": "lanes"})
        fixture.assertEqual(status, 200)
        (lane,) = lanes["lanes"]
        request = {"op": "thread", "lane": "instinct", **fixture.protocol}
        status, body = fixture.post(request, raw=True)
        fixture.assertEqual(status, 200)
        newest = fixture.thread(**fixture.protocol, limit=1)
        fixture.assertNotIn("app_reply_links", fixture.thread(**fixture.protocol, before=newest["prev_before"]))
        fixture.assertNotIn("app_reply_links", fixture.thread(**fixture.protocol, after=newest["next_after"]))
        fixture.assertNotIn("app_reply_links", fixture.thread())
        fixture.assertNotIn("app_reply_links", fixture.thread(transcript_contract="unknown"))
        fixture.assertEqual(fixture.post(request, token="unpaired")[0], 401)
        provider.available = False
        status, missing = fixture.post(request, raw=True)
        fixture.assertEqual(status, 200)
        fixture.assertNotIn("app_reply_links", json.loads(missing))
        fixture.assertEqual(fixture.runner.calls, ["chats"])
        return {"body": body.decode(), "missing": missing.decode(), "parent": T1,
                "guid": guid, "epoch": scope.epoch, "binding": scope.binding,
                "revision": lane["revision"], "threadedReplies": lane["threaded_replies"]}
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    print(json.dumps(capture()))
