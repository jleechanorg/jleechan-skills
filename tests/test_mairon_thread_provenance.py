"""Wire contract probes over the production relay handler on synthetic loopback."""

import json
import sqlite3
from dataclasses import replace

from test_mairon_thread import BASE_MS, Fixture, OTHER, Runner, T1, T2, T3


class ThreadProvenanceNegotiationTests(Fixture):
    def test_unknown_version_cannot_change_legacy_history(self):
        self.turn(T1, "legacy ledger body")
        _, guid = self.header_row(T1, "native independent body")
        self.turn(T2, "unbound placeholder text", timeline={"accepted": BASE_MS / 1000})
        self.serve(thread_clock=lambda: 123.0)
        legacy = self.thread()
        self.assertEqual({row["guid"]: row["text"] for row in legacy["items"]}[guid], "legacy ledger body")
        self.assertTrue(any(row["guid"] == "turn:" + T2 for row in legacy["items"]))
        code, page = self.post({"op": "thread", "lane": "instinct", "transcript_contract": "not-implemented"})
        self.assertEqual(code, 200)
        self.assertNotIn("transcript_proof", page)
        self.assertEqual(page["items"], legacy["items"])

    def test_legacy_runner_cannot_claim_provenance_by_http_negotiation_alone(self):
        self.turn(T1, "legacy ledger body", message_guid="G00001", reply_guid="G00002")
        self.header_row(T1, "native independent body")
        self.chat.msg(f"MAIRON {T1} | unrelated reply that resembles a receipt")
        self.serve(thread_clock=lambda: 123.0)
        legacy = self.thread()
        code, page = self.post({"op": "thread", "lane": "instinct", "transcript_contract": "scope-receipts-v1"})
        self.assertEqual(code, 200)
        self.assertNotIn("transcript_proof", page)
        self.assertEqual(page["items"], legacy["items"])

    def test_requester_cannot_self_attest_a_guid_or_scope(self):
        self.serve()
        code, _ = self.post({"op": "thread", "lane": "instinct", "transcript_contract": "scope-receipts-v1", "scope": {"verified": True}, "confirmed_guid": "G00001"})
        self.assertEqual(code, 400)
        code, _ = self.post({"op": "thread", "lane": "instinct", "transcript_contract": "scope-receipts-v1"}, token="not-the-authorized-pairing")
        self.assertEqual(code, 401)
        code, _ = self.post({"op": "thread", "lane": "instinct",
                             "transcript_contract": "scope-receipts-v1", "request_role": "agent_request"})
        self.assertEqual(code, 400)


class ProviderFixture:
    """Explicit typed observations; the relay sees no test attestations over HTTP."""

    def __init__(self):
        self.events = []
        self.verified_account = "synthetic-verified-account"
        self.available = True
        self.calls = []
        self.switch_on_observe = None

    def associations(self, scope, native_guids):
        # Discriminating control for the previous page-local implementation.
        return tuple(a for a in self.events if a.guid in native_guids)

    def snapshot(self, scope):
        from mairon_thread_provenance import ProviderSnapshot
        self.calls.append(scope)
        if self.switch_on_observe:
            self.verified_account = self.switch_on_observe
            self.switch_on_observe = None
        return ProviderSnapshot(scope, tuple(self.events)) if self.available else None


class CapableTranscriptTests(Fixture):
    protocol = {"transcript_contract": "scope-receipts-v1"}

    def see(self, **page):
        return self.thread(**self.protocol, **page)["transcript_proof"]

    def test_real_http_split_scope_and_positive_and_negative_receipts(self):
        from mairon_thread_provenance import ProviderAssociation, ProofScope, ledger_digest

        source = ProviderFixture()
        self.turn(T1, "attested ledger body", upload=[["follower.png", "image/png", 10, "a" * 64]])
        self.turn(T2, "stale unbound placeholder", timeline={"accepted": BASE_MS / 1000})
        self.turn(T3, "unattested ledger decoration", reply_guid="FORGED-REPLY")
        header, out = self.header_row(T1, "independent provider body")
        self.chat.attach(header, "independent.png")
        extra, follower = self.chat.msg(me=True)
        self.chat.attach(extra, "follower.png")
        _, incoming = self.chat.msg(f"MAIRON {T3} | Unproved canonical row", guid="FORGED-REPLY")
        _, wrong_peer = self.chat.msg("other account", sender=OTHER, chat=self.chat.chat(OTHER))
        self.serve(thread_provenance_source=source)
        legacy = self.thread()
        self.assertEqual(source.calls, [])
        self.assertIn("turn:" + T2, [row["guid"] for row in legacy["items"]])
        legacy_header = next(row for row in legacy["items"] if row["guid"] == out)
        self.assertEqual(legacy_header["text"], "attested ledger body")
        self.assertEqual([a["name"] for a in legacy_header["attachments"]], ["independent.png", "follower.png"])
        first = self.see()
        scope = ProofScope(first["scope"]["binding"], first["scope"]["epoch"])
        self.assertEqual(scope.epoch, legacy["epoch"])
        self.assertEqual(first["scope"]["destination"], "instinct")
        self.assertNotIn("transcript_proof", self.thread())
        self.assertNotIn("transcript_proof", self.thread(transcript_contract="different-client"))
        self.assertEqual(first["ledger_overlays"], [])
        self.assertEqual(first["same_row_receipts"], [])
        self.assertEqual(first["placeholders"], [])
        rows = {row["guid"]: row for row in first["native_rows"]}
        self.assertEqual(set(rows), {out, incoming, follower})
        self.assertTrue(rows[out]["native_text"].endswith("independent provider body"))
        self.assertEqual([a["name"] for a in rows[out]["native_attachments"]], ["independent.png"])
        self.assertEqual(rows[follower]["native_attachments"][0]["name"], "follower.png")
        self.assertNotIn("turn", rows[incoming])
        good = ProviderAssociation(scope, "out", T1, out, "dispatch-event", ledger_digest(self.ledger["instinct:" + T1]))
        source.events = [good,
                         ProviderAssociation(scope, "out", T2, "turn:" + T2, "synthetic"),
                         ProviderAssociation(scope, "out", T3, incoming, "wrong-direction"),
                         ProviderAssociation(scope, "in", T2, wrong_peer, "foreign-chat"),
                         ProviderAssociation(replace(scope, binding="a" * 64), "in", T3, incoming, "wrong-binding"),
                         ProviderAssociation(replace(scope, epoch="b" * 64), "in", T3, incoming, "wrong-epoch")]
        saved = self.see()
        (receipt,) = saved["same_row_receipts"]
        self.assertEqual((receipt["logical_id"], receipt["canonical_guid"], receipt["direction"]), (T1, out, "out"))
        (overlay,) = saved["ledger_overlays"]
        self.assertEqual((overlay["body"], overlay["receipt"]), ("attested ledger body", receipt["receipt"]))
        self.assertEqual(saved["placeholders"], [])
        source.events = [ProviderAssociation(scope, "in", T3, incoming, "actual-provider-parent-event")]
        linked = [r for r in self.see()["same_row_receipts"] if r["direction"] == "in"]
        self.assertEqual([(r["logical_id"], r["canonical_guid"]) for r in linked], [(T3, incoming)])
        source.verified_account = None
        self.assertNotIn("transcript_proof", self.thread(**self.protocol))
        source.verified_account = "new-verified-account"
        cross_account = self.see()
        self.assertNotEqual(cross_account["scope"]["binding"], scope.binding)
        self.assertEqual(cross_account["same_row_receipts"], [])
        source.available = False
        self.assertNotIn("transcript_proof", self.thread(**self.protocol))

    def test_agent_request_role_requires_current_unambiguous_provider_event(self):
        from mairon_thread_provenance import ProviderAssociation, ProofScope

        source = ProviderFixture()
        # Role-looking prose alone cannot authorize a role even on a bound row.
        _, canonical = self.header_row(T1, "agent request: untrusted body")
        _, competitor = self.header_row(T1, "second independently observed row")
        self.serve(thread_provenance_source=source)
        first = self.see()
        scope = ProofScope(first["scope"]["binding"], first["scope"]["epoch"])
        ordinary = ProviderAssociation(scope, "out", T1, canonical, "event-1")
        source.events = [ordinary]
        (original,) = self.see()["same_row_receipts"]
        self.assertNotIn("request_role", original)
        role = replace(ordinary, request_role="agent_request")
        source.events = [role]
        (verified,) = self.see()["same_row_receipts"]
        self.assertEqual({k: v for k, v in verified.items() if k != "request_role"}, original)
        self.assertEqual(verified["request_role"]["role"], "agent_request")
        self.assertRegex(verified["request_role"]["receipt"], r"^[0-9a-f]{64}$")
        self.assertNotEqual(verified["request_role"]["receipt"], original["receipt"])
        # An old identity receipt can survive disconnection, but the special
        # handling permission cannot survive lost or inconsistent role evidence.
        for events in ([], [ordinary], [replace(role, request_role="some_other_role")],
                       [replace(role, event="other-event")], [role, ordinary],
                       [role, replace(role, guid=competitor, event="conflicting-event")],
                       [replace(role, scope=replace(scope, epoch="e" * 64))]):
            with self.subTest(events=events):
                source.events = events
                self.assertEqual(self.see()["same_row_receipts"], [original])
        source.events = [role]
        self.chat.db.execute("UPDATE message SET date_retracted=1 WHERE guid=?", (canonical,))
        self.chat.db.commit()
        self.assertEqual(self.see()["same_row_receipts"], [original])

    def test_ambiguous_first_claim_refuses_choice_then_durable_mapping_survives_relaunch_and_tombstone(self):
        from mairon_thread_provenance import ProviderAssociation, ProofScope, ledger_digest

        source = ProviderFixture()
        self.turn(T1, "initial ledger body")
        _, old = self.header_row(T1, "initial independent body")
        _, replacement = self.header_row(T1, "different independently sourced row")
        self.serve(thread_provenance_source=source)
        first = self.see()
        scope = ProofScope(first["scope"]["binding"], first["scope"]["epoch"])
        initial = ProviderAssociation(scope, "out", T1, old, "immutable-provider-1", ledger_digest(self.ledger["instinct:" + T1]))
        competing = replace(initial, guid=replacement, event="immutable-provider-2")
        source.events = [initial, competing]
        self.assertEqual(self.see()["same_row_receipts"], [])
        source.events = [initial]
        (recorded,) = self.see()["same_row_receipts"]
        journal = self.state / "thread-associations.sqlite3"
        self.assertEqual(journal.stat().st_mode & 0o777, 0o600)
        self.server.shutdown()
        self.server.server_close()
        self.ledger["instinct:" + T1]["text"] = "changed value must not use the old receipt"
        source2 = ProviderFixture()
        source2.events = [competing]
        self.serve(thread_provenance_source=source2)
        restarted = self.see()
        self.assertEqual(restarted["same_row_receipts"], [recorded])
        self.assertEqual(restarted["ledger_overlays"], [])
        newest = self.thread(**self.protocol, limit=1)
        self.assertEqual(newest["transcript_proof"]["same_row_receipts"], [])
        self.assertEqual(self.see(before=newest["prev_before"], limit=1)["same_row_receipts"], [recorded])
        self.chat.db.execute("UPDATE message SET date_retracted=1 WHERE guid=?", (old,))
        self.chat.db.commit()
        retired = self.see(after=newest["next_after"], limit=1)
        (tombstone,) = [row for row in retired["native_rows"] if row["guid"] == old]
        self.assertIsNone(tombstone["native_text"])
        self.assertEqual(tombstone["native_attachments"], [])
        self.assertTrue(tombstone["retracted"])
        self.assertEqual(retired["ledger_overlays"], [])
        self.assertEqual(retired["same_row_receipts"], [recorded])
        self.chat.db.execute("UPDATE chat SET guid='re-paired-thread' WHERE ROWID=?", (self.chat.chat_id,))
        self.chat.db.commit()
        new_epoch = self.see()
        self.assertNotEqual(new_epoch["scope"]["epoch"], scope.epoch)
        self.assertEqual(new_epoch["same_row_receipts"], [])

    def test_negotiated_cache_does_not_serve_old_account_or_availability(self):
        source = ProviderFixture()
        self.chat.msg("same canonical row across account generations")
        self.serve(thread_provenance_source=source, thread_clock=lambda: 123.0)
        first = self.see()
        source.verified_account = "new-provider-account"
        second = self.see()
        self.assertNotEqual(first["scope"]["binding"], second["scope"]["binding"])
        source.available = False
        self.assertNotIn("transcript_proof", self.thread(**self.protocol))

    def test_account_switch_during_provider_observation_drops_proof(self):
        source = ProviderFixture()
        self.chat.msg("same canonical row while account changes")
        self.serve(thread_provenance_source=source)
        self.assertIn("transcript_proof", self.thread(**self.protocol))
        source.switch_on_observe = "provider-account-during-request"
        self.assertNotIn("transcript_proof", self.thread(**self.protocol))
        self.assertIn("transcript_proof", self.thread(**self.protocol))

    def test_loopback_send_produces_durable_receipt_from_transport_event(self):
        from mairon_thread_provenance import ProviderAssociation, ProofScope, ledger_digest

        source = ProviderFixture()
        db = self.chat

        class ConfirmingRunner(Runner):
            def __init__(self):
                super().__init__()
                self.scope = None

            def __call__(self, command, **kwargs):
                result = super().__call__(command, **kwargs)
                if command[1] != "send":
                    return result
                if self.scope is None or command[command.index("--chat-id") + 1] != str(db.chat_id):
                    raise AssertionError("unbound mock transport")
                sent = command[command.index("--text") + 1]
                logical = sent.splitlines()[0].split()[1]
                body = sent.split("\n\n", 1)[1]
                _, guid = db.msg(sent, me=True, chat=db.chat_id)
                source.events.append(ProviderAssociation(self.scope, "out", logical, guid, "recorded-send-event",
                    ledger_digest({"text": body, "upload": None})))
                return result

        self.runner = ConfirmingRunner()
        self.serve(thread_provenance_source=source)
        empty = self.see()
        self.runner.scope = ProofScope(empty["scope"]["binding"], empty["scope"]["epoch"])
        req = {"op": "send", "lane": "instinct", "id": T1, "text": "Fixture send body"}
        self.assertEqual(self.post(req)[0], 200)
        self.assertEqual(self.post(req)[0], 200)
        self.assertEqual(self.runner.calls.count("send"), 1)
        (event,) = source.events
        proof = self.see()
        (receipt,) = proof["same_row_receipts"]
        self.assertEqual((receipt["logical_id"], receipt["canonical_guid"]), (T1, event.guid))
        self.assertEqual(proof["ledger_overlays"][0]["body"], req["text"])
        source.events.clear()
        self.assertEqual(self.see()["same_row_receipts"], [receipt])

    def check_first_ambiguity_across_pages(self, older_first):
        from mairon_thread_provenance import ProviderAssociation, ProofScope

        source = ProviderFixture()
        _, old = self.header_row(T1, "one claimed row on the earlier page")
        _, new = self.header_row(T1, "different claimed row on the newest page")
        self.serve(thread_provenance_source=source)
        handshake = self.see(limit=1)
        scope = ProofScope(handshake["scope"]["binding"], handshake["scope"]["epoch"])
        cursor = self.thread(limit=1)["prev_before"]
        source.events = [ProviderAssociation(scope, "out", T1, old, "older-provider-event"),
                         ProviderAssociation(scope, "out", T1, new, "newer-provider-event")]
        first = self.see(limit=1, **({"before": cursor} if older_first else {}))
        second = self.see(limit=1, **({} if older_first else {"before": cursor}))
        self.assertEqual(first["same_row_receipts"], [], "first page chose an ambiguous scoped receipt")
        self.assertEqual(second["same_row_receipts"], [], "second page chose an ambiguous scoped receipt")

    def test_earlier_first_cannot_pin_a_cross_page_ambiguity(self):
        self.check_first_ambiguity_across_pages(older_first=True)

    def test_newest_first_cannot_pin_a_cross_page_ambiguity(self):
        self.check_first_ambiguity_across_pages(older_first=False)

    def test_server_key_and_altered_persisted_receipt_are_private_and_fail_closed(self):
        from mairon_thread_provenance import ProviderAssociation, ProofScope

        source = ProviderFixture()
        _, guid = self.header_row(T1, "independently observed row")
        self.serve(thread_provenance_source=source)
        first = self.see()
        scope = ProofScope(first["scope"]["binding"], first["scope"]["epoch"])
        source.events = [ProviderAssociation(scope, "out", T1, guid, "issued-event")]
        (receipt,) = self.see()["same_row_receipts"]
        dbpath = self.state / "thread-associations.sqlite3"
        with sqlite3.connect(dbpath) as db:
            db.execute("UPDATE associations SET logical_id=?", (T2,))
        source.events.clear()
        self.assertEqual(self.see()["same_row_receipts"], [])
        key = self.state / "thread-proof-integrity.key"
        self.assertEqual(key.stat().st_size, 32)
        self.assertEqual(key.stat().st_mode & 0o777, 0o600)
        self.assertEqual(receipt["logical_id"], T1)
