import http.client
from hashlib import sha256
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import ssl
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from scripts.mairon_device_thread import (
    CONTRACT, PATH, IssuedIncarnation, PageSnapshot, Seat, Snapshot, make_handler, project,
)
from scripts.mairon_thread_provenance import ProviderPlaceholderWithdrawal

TURN = "00000000-0000-4000-8000-000000000001"
OLD = "00000000-0000-4000-8000-000000000002"
NEW = "00000000-0000-4000-8000-000000000003"
SEAT = Seat("device", "account", "conversation", "epoch-a")


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.scope = SEAT.scope("cert-a")
        self.old = IssuedIncarnation(TURN, OLD, "retired")
        self.new = IssuedIncarnation(TURN, NEW, "pending")
        self.claim = ProviderPlaceholderWithdrawal(self.scope, TURN, OLD, "recorded-event")

    def test_exact_old_incarnation_does_not_withdraw_new_pending(self):
        row = project(self.scope, Snapshot(self.scope, (self.old, self.new), (self.claim,)))
        self.assertEqual(row["withdrawn"], [{"guid": "turn:" + TURN, "incarnation": OLD}])
        self.assertEqual(row["issued"], [{"guid": "turn:" + TURN, "incarnation": NEW}])

    def test_missing_omitted_ambiguous_or_wrong_scope_cannot_withdraw(self):
        wrong = ProviderPlaceholderWithdrawal(SEAT.scope("cert-b"), TURN, OLD, "outside")
        wrong_account = Seat("device", "other", "conversation", "epoch-a").scope("cert-a")
        wrong_chat = Seat("device", "account", "other", "epoch-a").scope("cert-a")
        self.assertEqual(project(self.scope, Snapshot(self.scope, (self.old,), ()))["withdrawn"], [])
        for state in (
            None,
            Snapshot(wrong_account, (self.old,), (self.claim,)),
            Snapshot(wrong_chat, (self.old,), (self.claim,)),
            Snapshot(self.scope, (self.new,), (self.claim,)),
            Snapshot(self.scope, (self.old,), (wrong,)),
            Snapshot(self.scope, (self.old,), (self.claim, wrong)),
            Snapshot(self.scope, (self.old, self.old), (self.claim,)),
            Snapshot(self.scope, (IssuedIncarnation(TURN, OLD, "pending"),), (self.claim,)),
        ):
            self.assertIsNone(project(self.scope, state), state)


class MutualTLSTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.directory = Path(cls.temp.name)

        def openssl(*args):
            subprocess.run(["openssl", *args], cwd=cls.directory, check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        openssl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
                "-nodes", "-subj", "/CN=Disposable Mairon Test CA", "-days", "1", "-keyout", "ca.key", "-out", "ca.crt",
                "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign",
                "-addext", "subjectKeyIdentifier=hash")
        for name in ("server", "enrolled", "other"):
            openssl("req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                    "-subj", f"/CN={name}", "-keyout", name + ".key", "-out", name + ".csr")
            extension = "extendedKeyUsage=clientAuth\n" if name != "server" else (
                "extendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1\n")
            (cls.directory / "extensions").write_text(
                "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
                "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\n" + extension)
            openssl("x509", "-req", "-CA", "ca.crt", "-CAkey", "ca.key", "-CAcreateserial",
                    "-days", "1", "-in", name + ".csr", "-out", name + ".crt", "-extfile", "extensions")
        cls.fingerprint = sha256(ssl.PEM_cert_to_DER_cert((cls.directory / "enrolled.crt").read_text())).hexdigest()

    def setUp(self):
        self.seats = {self.fingerprint: SEAT}
        self.reads = []
        self.revoke_during_read = False
        self.wrong_scope = False
        self.bad_receipt = False
        self.wrong_issuance = False
        self.handler = make_handler(self.seats.get, self.source, bytes(range(32)))

    def source(self, seat, scope, request):
        self.reads.append(seat)
        if self.revoke_during_read:
            del self.seats[self.fingerprint]
        if self.wrong_scope:
            scope = Seat("device", "other-account", "same-chat", "epoch-a").scope(self.fingerprint)
        if request.after is None:
            row = {"guid": "turn:" + TURN, "ts": 123, "origin": "mairon", "from_me": True,
                   "turn": {"id": TURN, "state": "pending"}, "text": "Fixture pending"}
            provenance = Snapshot(scope, (IssuedIncarnation(TURN, OLD, "pending"),), ())
            return PageSnapshot(scope, request, (row,), next_after="cursor-a", prev_before="older-a",
                                provenance=provenance,
                                row_incarnations=((row["guid"], NEW if self.wrong_issuance else OLD),))
        seen = "fixture-event" if not self.bad_receipt else ":bad-receipt"
        provenance = Snapshot(scope, (IssuedIncarnation(TURN, OLD, "retired"),),
                              (ProviderPlaceholderWithdrawal(scope, TURN, OLD, seen),))
        return PageSnapshot(scope, request, (), next_after="cursor-b", provenance=provenance)

    def launch(self, tls=True):
        server = ThreadingHTTPServer(("127.0.0.1", 0), self.handler)
        if tls:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(self.directory / "server.crt", self.directory / "server.key")
            context.load_verify_locations(cafile=self.directory / "ca.crt")
            context.verify_mode = ssl.CERT_REQUIRED
            server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_port

    def post(self, port, cert="enrolled", body=None, tls=True):
        con = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        if tls:
            context = ssl.create_default_context(cafile=self.directory / "ca.crt")
            if cert is not None:
                context.load_cert_chain(self.directory / (cert + ".crt"), self.directory / (cert + ".key"))
            con = http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=3)
        try:
            con.request("POST", PATH, body or json.dumps({"contract": CONTRACT}),
                        headers={"Authorization": "Bearer legacy-token", "X-Device-ID": "device"})
            response = con.getresponse()
            self.last_response = response.read()
            return response.status, json.loads(self.last_response)
        finally:
            con.close()

    def test_live_tls_gets_only_enrolled_scope(self):
        port = self.launch()
        status, body = self.post(port)
        self.assertEqual(status, 200)
        self.assertEqual(body["scope"], SEAT.scope(self.fingerprint).binding)
        self.assertEqual(body["epoch"], body["page"]["epoch"])
        self.assertEqual(body["page"]["placeholder_proof"]["issued"], [{"guid": "turn:" + TURN, "incarnation": OLD}])
        self.assertEqual(self.post(port, cert="other")[0], 401)
        self.assertEqual(self.post(port, body=json.dumps({"contract": CONTRACT, "account": "substitution"}))[0], 400)
        self.assertEqual(self.post(port, body=json.dumps({"contract": CONTRACT, "conversation": "substitution"}))[0], 400)
        self.assertEqual(self.post(port, body='{"contract": "fake", "contract": "' + CONTRACT + '"}')[0], 400)
        self.assertEqual(self.reads, [SEAT])
        self.wrong_issuance = True
        self.assertNotIn("placeholder_proof", self.post(port)[1]["page"])

    def test_two_real_handler_pages_issue_then_withdraw_same_pending_incarnation(self):
        port = self.launch()
        status, a = self.post(port)
        self.assertEqual(status, 200)
        self.assertEqual(a["request"], {"after": None, "before": None, "limit": 100})
        wire_a = self.last_response
        cursor = a["page"]["next_after"]
        ask = json.dumps({"contract": CONTRACT, "after": cursor})
        status, b = self.post(port, body=ask)
        self.assertEqual(status, 200)
        self.assertEqual(b["scope"], a["scope"])
        self.assertEqual(b["epoch"], a["epoch"])
        self.assertEqual(b["request"]["after"], cursor)
        self.assertEqual(b["page"]["items"], [])
        self.assertEqual(b["page"]["placeholder_proof"]["withdrawn"], a["page"]["placeholder_proof"]["issued"])
        # A scratch-only capture for the Swift fixture, never for production.
        if dest := os.environ.get("MAIRON_DEVICE_THREAD_TEST_CAPTURE_DIR"):
            for label, raw in (("a", wire_a), ("b", self.last_response)):
                (Path(dest) / ("device-thread-page-" + label + ".json")).write_bytes(raw)
        self.assertEqual(self.post(port, body=json.dumps({"contract": CONTRACT, "before": cursor}))[0], 400)
        self.assertEqual(self.post(port, body=json.dumps({"contract": CONTRACT, "after": "legacy-cursor"}))[0], 400)
        self.bad_receipt = True
        self.assertNotIn("placeholder_proof", self.post(port, body=ask)[1]["page"])
        self.bad_receipt = False
        self.wrong_scope = True
        self.assertEqual(self.post(port, body=ask)[0], 503)
        self.wrong_scope = False
        self.seats[self.fingerprint] = Seat("device", "account", "conversation", "epoch-b")
        self.assertEqual(self.post(port, body=ask)[0], 400)
        self.assertEqual(self.post(port)[1]["epoch"], "epoch-b")

    def test_plain_and_missing_certificate_cannot_use_legacy_credentials(self):
        with self.assertRaises((ssl.SSLError, ConnectionError, http.client.RemoteDisconnected)):
            port = self.launch()
            context = ssl.create_default_context(cafile=self.directory / "ca.crt")
            con = http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=3)
            try:
                con.request("POST", PATH, json.dumps({"contract": CONTRACT}), headers={"Authorization": "Bearer legacy-token"})
                con.getresponse()
            finally:
                con.close()
        self.assertEqual(self.post(self.launch(tls=False), tls=False)[0], 401)
        self.assertEqual(self.reads, [])

    def test_revocation_during_provider_read_releases_no_proof(self):
        self.revoke_during_read = True
        port = self.launch()
        self.assertEqual(self.post(port), (401, {"error": "unauthorized"}))
        self.assertEqual(self.post(port)[0], 401)
        self.assertEqual(self.reads, [SEAT])


if __name__ == "__main__":
    unittest.main()
