"""Desktop proxy against a fake relay that goes down, comes back, or answers badly.

Standalone and offline: a raw-socket fake relay on loopback, the real server.py handler,
and (when node is installed) the desktop's own failedDeliveryState from chatState.ts.

Contract under test: once the proxy has forwarded a chat request upstream, any failure
it reports must read as "uncertain" on the desktop, never "not sent", because the relay
may already have accepted the turn. The desktop maps HTTP 400 to "not sent"
(chatState.failedDeliveryState), so a forwarded request must never come back as 400.
The proxy must also never retry a send, and must recover as soon as the relay is back.
"""

import http.client
import json
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from mairon.desktop.server import create_handler

CHAT_BEARER = "outage-chat-bearer-that-is-long-enough-000000"
WORK_BEARER = "outage-work-bearer-that-is-long-enough-000000"
WORK_ORIGIN = "https://work.example.invalid"
TURN = "12345678-1234-4234-8234-123456789abc"
DESKTOP = Path(__file__).resolve().parent


class FakeRelay:
    """Loopback relay whose behaviour after reading each request is set by `mode`."""

    def __init__(self, port=0):
        self.requests = []
        self.mode = "ok"
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", port))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        self.running = True
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        while self.running:
            try:
                connection, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self.handle, args=(connection,), daemon=True).start()

    def handle(self, connection):
        with connection:
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = connection.recv(65536)
                if not chunk:
                    return
                data += chunk
            head, body = data.split(b"\r\n\r\n", 1)
            length = 0
            for line in head.split(b"\r\n")[1:]:
                name, _, value = line.partition(b":")
                if name.strip().lower() == b"content-length":
                    length = int(value.strip())
            while len(body) < length:
                body += connection.recv(65536)
            self.requests.append(json.loads(body))
            ok = json.dumps({"id": TURN, "lane": "instinct", "text": "hi",
                             "state": "pending", "reply": None}).encode()
            mode = self.mode
            if mode == "ok":
                payload = ok
                reply = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                         b"Content-Length: " + str(len(payload)).encode() + b"\r\n\r\n" + payload)
            elif mode == "drop":            # accepted the request, then died
                return
            elif mode == "truncated":       # died mid-body, Content-Length set
                reply = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                         b"Content-Length: " + str(len(ok)).encode() + b"\r\n\r\n" + ok[:10])
            elif mode == "unframed":        # died mid-body, no Content-Length
                reply = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                         b"Connection: close\r\n\r\n" + ok[:10])
            elif mode == "garbled":         # full length, not JSON
                payload = b"{not json"
                reply = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                         b"Content-Length: " + str(len(payload)).encode() + b"\r\n\r\n" + payload)
            elif mode == "not_utf8":        # full length, invalid UTF-8
                payload = b'{"id": "\xff\xfe"}'
                reply = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                         b"Content-Length: " + str(len(payload)).encode() + b"\r\n\r\n" + payload)
            else:
                raise AssertionError(mode)
            connection.sendall(reply)

    def close(self):
        self.running = False
        try:
            self.sock.shutdown(socket.SHUT_RDWR)   # wakes the blocked accept on Linux
        except OSError:
            pass
        self.sock.close()
        self.thread.join(timeout=2)


def desktop_state(status, body):
    """The desktop's own verdict for a submitted send that failed with this response."""
    node = shutil.which("node")
    if node is None:
        return None
    script = (
        "import {failedDeliveryState} from " + json.dumps(str(DESKTOP / "src/chatState.ts")) + ";"
        "const b = " + json.dumps(body) + ";"
        "console.log(failedDeliveryState(true, {status: " + str(status) + ","
        " notSent: b.not_sent === true}));"
    )
    result = subprocess.run(
        [node, "--experimental-strip-types", "--no-warnings", "--input-type=module", "-e", script],
        capture_output=True, text=True, timeout=60, check=True,
    )
    return result.stdout.strip()


class ProxyOutageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        dist = Path(self.temporary.name) / "dist"
        dist.mkdir()
        (dist / "index.html").write_text("<h1>Mairon</h1>")
        self.relay = FakeRelay()
        self.addCleanup(lambda: self.relay.close())
        from http.server import ThreadingHTTPServer
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            create_handler(dist, CHAT_BEARER, WORK_ORIGIN, WORK_BEARER,
                           chat_port=self.relay.port),
        )
        self.server.daemon_threads = True
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def post(self, body):
        port = self.server.server_port
        connection = http.client.HTTPConnection("localhost", port, timeout=30)
        raw = json.dumps(body).encode()
        connection.request("POST", "/v1/chat", body=raw, headers={
            "Host": f"localhost:{port}", "Origin": f"http://localhost:{port}",
            "Content-Type": "application/json", "Content-Length": str(len(raw)),
            "X-Mairon-Client": "desktop",
        })
        response = connection.getresponse()
        payload = response.read()
        connection.close()
        return response.status, json.loads(payload)

    def send(self):
        return self.post({"op": "send", "id": TURN, "text": "hi"})

    def assert_uncertain(self, status, body):
        self.assertNotEqual(status, 400, body)
        self.assertGreaterEqual(status, 500, body)
        self.assertNotIn("not_sent", body)
        verdict = desktop_state(status, body)
        if verdict is not None:
            self.assertEqual(verdict, "uncertain", (status, body))

    def test_relay_down_then_back_recovers_without_a_restart(self):
        port = self.relay.port
        self.relay.close()
        status, body = self.send()
        self.assertEqual((status, body), (502, {"error": "upstream unavailable"}))
        self.assert_uncertain(status, body)
        status, _ = self.post({"op": "status", "id": TURN})
        self.assertEqual(status, 502)
        self.relay = FakeRelay(port)                     # same port, as after a relaunch
        status, body = self.post({"op": "status", "id": TURN})
        self.assertEqual((status, body["state"]), (200, "pending"))
        self.assertEqual([r["op"] for r in self.relay.requests], ["status"])

    def test_forwarded_send_failures_read_as_uncertain_and_are_never_retried(self):
        for mode in ("drop", "truncated", "unframed", "garbled", "not_utf8"):
            with self.subTest(mode=mode):
                self.relay.requests.clear()
                self.relay.mode = mode
                status, body = self.send()
                self.assert_uncertain(status, body)
                self.assertEqual([r["op"] for r in self.relay.requests], ["send"])

    def test_a_rejected_request_never_reaches_the_relay_and_stays_not_sent(self):
        status, body = self.post({"op": "send", "id": "not-a-turn-id", "text": "hi"})
        self.assertEqual(status, 400)
        self.assertEqual(self.relay.requests, [])
        verdict = desktop_state(status, body)
        if verdict is not None:
            self.assertEqual(verdict, "not_sent")


if __name__ == "__main__":
    unittest.main()
