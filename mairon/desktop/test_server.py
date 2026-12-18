import hmac
import http.client
import json
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

from mairon.desktop.server import (
    MAX_CHAT_REQUEST,
    CmuxReadError,
    CmuxWorkspaceStore,
    MAX_MEDIA_UPLOAD,
    ServerConfigurationError,
    create_handler,
    cmux_read_argv,
    read_cmux_activity,
    read_private_value,
)

CHAT_BEARER = "c" * 40
WORK_BEARER = "w" * 40
WORK_ORIGIN = "https://work.example.test:8443"
OTHER_WORKSPACE = "00000000-0000-4000-8000-0000000000ff"


class FakeChat:
    requests: ClassVar[list] = []
    redirect = False
    media_content = b"fake-image-bytes"
    media_type = "image/png"

    @classmethod
    def handler(cls):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                body = json.loads(raw)
                FakeChat.requests.append(
                    (
                        self.path,
                        self.headers.get("Authorization"),
                        body,
                        self.headers.get("Accept"),
                    )
                )
                if body.get("op") == "send" and body.get("text") == "offline":
                    result = {
                        "error": "destination is offline",
                        "not_sent": True,
                        "id": body["id"],
                        "state": "pending",
                        "lane": body.get("lane", "instinct"),
                    }
                    data = json.dumps(result).encode()
                    self.send_response(503)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if FakeChat.redirect:
                    self.send_response(302)
                    self.send_header("Location", "http://evil.test/steal")
                    self.send_header("Set-Cookie", "upstream=secret")
                    self.end_headers()
                    return
                if body.get("op") == "media":
                    data = FakeChat.media_content
                    self.send_response(200)
                    self.send_header("Content-Type", FakeChat.media_type)
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Set-Cookie", "upstream=secret")
                    self.end_headers()
                    self.wfile.write(data)
                    return
                result = {"ok": True, "echo": self.headers.get("Authorization")}
                data = json.dumps(result).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Set-Cookie", "upstream=secret")
                self.end_headers()
                self.wfile.write(data)

        return Handler


class FakeHTTPSResponse:
    def __init__(
        self, status=200, value=None, content_type="application/json", headers=None
    ):
        self.status = status
        self._body = json.dumps(value or {"ok": True, "echo": WORK_BEARER}).encode()
        self._headers = {"Content-Type": content_type, **(headers or {})}

    def getheader(self, name, default=None):
        return self._headers.get(name, default)

    def read(self, size=-1):
        if size < 0:
            return self._body
        data, self._body = self._body[:size], self._body[size:]
        return data


class MaironDesktopServerTests(unittest.TestCase):
    def setUp(self):
        FakeChat.requests = []
        FakeChat.redirect = False
        FakeChat.media_content = b"fake-image-bytes"
        FakeChat.media_type = "image/png"
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.dist = root / "dist"
        (self.dist / "assets").mkdir(parents=True)
        (self.dist / "index.html").write_text("<h1>Mairon</h1>")
        (self.dist / "assets/app.js").write_text("console.log('ready')")
        self.chat = ThreadingHTTPServer(("127.0.0.1", 0), FakeChat.handler())
        self.chat.daemon_threads = True
        self.chat_thread = threading.Thread(target=self.chat.serve_forever, daemon=True)
        self.chat_thread.start()
        self.addCleanup(self.stop_chat)
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            create_handler(
                self.dist,
                CHAT_BEARER,
                WORK_ORIGIN,
                WORK_BEARER,
                chat_port=self.chat.server_port,
            ),
        )
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)

    def stop_chat(self):
        self.chat.shutdown()
        self.chat.server_close()
        self.chat_thread.join(timeout=2)

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    @property
    def port(self):
        return self.server.server_port

    def request(self, method, path, body=None, *, host=None, origin=None, headers=None):
        connection = http.client.HTTPConnection("localhost", self.port, timeout=3)
        request_headers = {"Host": host or f"localhost:{self.port}"}
        if origin is not False:
            request_headers["Origin"] = origin or f"http://localhost:{self.port}"
        if body is not None:
            request_headers["Content-Type"] = "application/json"
            request_headers["Content-Length"] = str(len(body))
        request_headers.update(headers or {})
        connection.request(method, path, body=body, headers=request_headers)
        response = connection.getresponse()
        result = response.read()
        headers = dict(response.getheaders())
        status = response.status
        connection.close()
        return status, headers, result

    def test_paired_assistant_directory_forwards_only_exact_read_shape(self):
        request = {"op": "assistant_directory"}
        headers = {"X-Mairon-Client": "desktop"}
        self.assertEqual(self.request("POST", "/v1/chat", json.dumps(request), headers=headers)[0], 200)
        self.assertEqual([r[2] for r in FakeChat.requests], [request])
        self.assertEqual(self.request("POST", "/v1/chat", json.dumps({**request, "lane": "other"}), headers=headers)[0], 400)
        self.assertEqual(len(FakeChat.requests), 1)

    def test_fresh_health_challenge_is_bound_to_the_server_and_port(self):
        for nonce in [
            "4FDBE4C3-E2AE-43D6-9749-EBE37E56CB1D",
            "01234567-1234-4123-8123-0123456789ab",
        ]:
            code, _, body = self.request(
                "GET", "/health", headers={"X-Mairon-Challenge": nonce}
            )
            self.assertEqual(code, 200)
            expected = hmac.digest(
                CHAT_BEARER.encode(),
                f"mairon-web:{self.port}:{nonce}".encode(),
                "sha256",
            )
            self.assertEqual(json.loads(body)["proof"], expected.hex())
            self.assertNotIn(CHAT_BEARER.encode(), body)
        self.assertEqual(
            self.request("GET", "/health", headers={"X-Mairon-Challenge": "garbage"})[
                0
            ],
            400,
        )

    def test_loopback_static_health_and_no_directory_listing(self):
        status, headers, body = self.request("GET", "/health", origin=False)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"service": "mairon-web", "port": self.port})
        status, headers, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("Mairon", body.decode())
        self.assertNotIn("Access-Control-Allow-Origin", headers)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        self.assertEqual(self.request("GET", "/assets/")[0], 404)
        self.assertEqual(self.request("GET", "/%2e%2e/server.py")[0], 404)

    def test_host_origin_cookie_and_fetch_site_block_cross_site_requests(self):
        body = json.dumps({"op": "ping"}).encode()
        for host, origin, extra in (
            ("attacker.test", f"http://localhost:{self.port}", {}),
            (f"localhost:{self.port}", "http://attacker.test", {}),
            (f"localhost:{self.port}", False, {}),
            (
                f"localhost:{self.port}",
                f"http://localhost:{self.port}",
                {"Cookie": "x=y"},
            ),
            (
                f"localhost:{self.port}",
                f"http://localhost:{self.port}",
                {"Sec-Fetch-Site": "cross-site"},
            ),
        ):
            with self.subTest(host=host, origin=origin, extra=extra):
                status, _, _ = self.request(
                    "POST", "/v1/chat", body, host=host, origin=origin, headers=extra
                )
                self.assertEqual(status, 403)
        self.assertEqual(FakeChat.requests, [])

    def test_chat_and_work_proxy_allow_only_known_operations_and_fixed_paths(self):
        status, headers, raw = self.request(
            "POST", "/v1/chat", json.dumps({"op": "ping"}).encode()
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            FakeChat.requests[-1][:2], ("/v1/chat", f"Bearer {CHAT_BEARER}")
        )
        self.assertEqual(json.loads(raw), {"ok": True, "echo": "[redacted]"})
        self.assertNotIn("Set-Cookie", headers)


        self.assertNotIn("Cookie", headers)
        self.assertNotIn("Access-Control-Allow-Origin", headers)

        work_calls = []

        class Connection:
            def __init__(self, host, port, **kwargs):
                work_calls.append(("connect", host, port, kwargs))

            def request(self, method, path, body=None, headers=None):
                work_calls.append(("request", method, path, json.loads(body), headers))

            def getresponse(self):
                return FakeHTTPSResponse()

            def close(self):
                pass

        with patch("mairon.desktop.server.http.client.HTTPSConnection", Connection):
            status, headers, raw = self.request("POST", "/v1/work", b'{"op":"list"}')
        self.assertEqual(status, 200)
        self.assertEqual(work_calls[1][1:4], ("POST", "/v1/work", {"op": "list"}))
        self.assertEqual(work_calls[1][4]["Authorization"], f"Bearer {WORK_BEARER}")
        self.assertEqual(json.loads(raw)["echo"], "[redacted]")
        self.assertNotIn("Set-Cookie", headers)

        for endpoint, payload in (
            ("/v1/chat", {"op": "grant"}),
            ("/v1/chat", {"op": "ping", "url": "http://attacker.test"}),
            ("/v1/work", {"op": "claim"}),
            ("/v1/work", {"op": "list", "url": "http://attacker.test"}),
        ):
            before = len(FakeChat.requests)
            with self.subTest(endpoint=endpoint, payload=payload):
                status, _, _ = self.request(
                    "POST", endpoint, json.dumps(payload).encode()
                )
                self.assertEqual(status, 400)
            self.assertEqual(len(FakeChat.requests), before)

    def test_chat_proxy_outwaits_the_slowest_lane_operation(self):
        # The bridge gives a Dot send up to 120 s (scripts/mairon_chat.py DotLane);
        # a shorter proxy timeout turns a slow but healthy lane into a 502.
        real, timeouts = http.client.HTTPConnection, []

        def connection(host, port, timeout=None, **kwargs):
            if port == self.chat.server_port:
                timeouts.append(timeout)
            return real(host, port, timeout=timeout, **kwargs)

        with patch("mairon.desktop.server.http.client.HTTPConnection", connection):
            status, _, _ = self.request("POST", "/v1/chat", b'{"op":"ping"}')
        self.assertEqual(status, 200)
        self.assertEqual(len(timeouts), 1)
        self.assertGreater(timeouts[0], self.dot_ping_then_send_seconds())

    def dot_ping_then_send_seconds(self):
        # A Dot send runs a ping and then the send back to back inside one /v1/chat request.
        from scripts.mairon_chat import DotLane

        spent = []

        def run(command, timeout=None, **kwargs):
            spent.append(timeout)
            return subprocess.CompletedProcess(command, 0, stdout='{"ok": true}', stderr="")

        lane = DotLane(Path(tempfile.gettempdir()), {"id": "dot", "account": "fixture"})
        with patch("scripts.mairon_chat.subprocess.run", run):
            lane.request({"op": "ping", "lane": "dot"})
            lane.request({"op": "send", "lane": "dot", "id": "x", "text": "x"})
        return sum(spent)

    def test_thread_and_guid_media_operations_are_validated_before_proxying(self):
        cursor = "v3:41:0a1b"
        valid = (
            {"op": "thread", "lane": "instinct"},
            {"op": "thread", "lane": "instinct", "limit": 200, "wait_ms": 6000},
            {"op": "thread", "lane": "instinct", "after": cursor, "limit": 1},
            {"op": "thread", "lane": "instinct", "before": cursor},
            {"op": "media", "lane": "instinct", "guid": "G-1", "attachment": "att-1"},
        )
        for payload in valid:
            with self.subTest(payload=payload):
                before = len(FakeChat.requests)
                status, _, _ = self.request(
                    "POST", "/v1/chat", json.dumps(payload).encode()
                )
                self.assertEqual(status, 200)
                self.assertEqual(FakeChat.requests[-1][2], payload)
                self.assertEqual(len(FakeChat.requests), before + 1)
        identifier = "12345678-1234-4234-8234-123456789abc"
        invalid = (
            {"op": "thread", "lane": "mac"},
            {"op": "thread", "lane": "instinct", "after": cursor, "before": cursor},
            {"op": "thread", "lane": "instinct", "limit": 201},
            {"op": "thread", "lane": "instinct", "limit": 0},
            {"op": "thread", "lane": "instinct", "limit": True},
            {"op": "thread", "lane": "instinct", "wait_ms": 10001},
            {"op": "thread", "lane": "instinct", "after": ""},
            {"op": "thread", "lane": "instinct", "after": "x" * 257},
            {"op": "thread", "lane": "instinct", "after": "a\nb"},
            {"op": "thread", "lane": "instinct", "chat": "other"},
            {"op": "thread", "lane": "instinct", "id": identifier},
            {"op": "media", "lane": "instinct", "guid": "G-1"},
            {"op": "media", "lane": "instinct", "guid": "", "attachment": "att-1"},
            {"op": "media", "lane": "instinct", "guid": "a\nb", "attachment": "att-1"},
            {
                "op": "media",
                "lane": "instinct",
                "id": identifier,
                "guid": "G-1",
                "attachment": "att-1",
            },
        )
        for payload in invalid:
            before = len(FakeChat.requests)
            with self.subTest(payload=payload):
                status, _, raw = self.request(
                    "POST", "/v1/chat", json.dumps(payload).encode()
                )
                self.assertEqual(status, 400)
                self.assertNotEqual(json.loads(raw)["error"], "invalid operation")
            self.assertEqual(len(FakeChat.requests), before)

    def test_chat_media_is_binary_bounded_and_redirects_are_not_followed_or_relayed(
        self,
    ):
        identifier = "12345678-1234-4234-8234-123456789abc"
        request = {"op": "media", "id": identifier, "attachment": "asset-1"}
        status, headers, body = self.request(
            "POST", "/v1/chat", json.dumps(request).encode()
        )
        self.assertEqual(status, 200)
        self.assertEqual(body, b"fake-image-bytes")
        self.assertEqual(headers["Content-Type"], "image/png")
        self.assertNotIn("Set-Cookie", headers)

        FakeChat.redirect = True
        status, headers, body = self.request(
            "POST", "/v1/chat", json.dumps({"op": "ping"}).encode()
        )
        self.assertEqual(status, 502)
        self.assertEqual(json.loads(body), {"error": "upstream redirect refused"})
        self.assertNotIn("Location", headers)
        self.assertNotIn("Set-Cookie", headers)

    def test_chat_media_relays_every_attachment_the_send_path_accepts(self):
        request = {
            "op": "media",
            "id": "12345678-1234-4234-8234-123456789abc",
            "attachment": "asset-1",
        }
        FakeChat.media_content = b"\x00" * MAX_MEDIA_UPLOAD
        status, _, body = self.request("POST", "/v1/chat", json.dumps(request).encode())
        self.assertEqual(status, 200)
        self.assertEqual(len(body), MAX_MEDIA_UPLOAD)
        FakeChat.media_content = b"\x00" * (MAX_MEDIA_UPLOAD + 1)
        status, _, body = self.request("POST", "/v1/chat", json.dumps(request).encode())
        self.assertEqual(status, 413)
        self.assertEqual(json.loads(body), {"error": "media response too large"})

    def test_chat_media_relays_octet_stream_for_inert_file_previews(self):
        FakeChat.media_content = b"plain text <script>never execute</script>"
        FakeChat.media_type = "application/octet-stream"
        request = {
            "op": "media",
            "id": "12345678-1234-4234-8234-123456789abc",
            "attachment": "asset-file",
        }
        status, headers, body = self.request(
            "POST", "/v1/chat", json.dumps(request).encode()
        )
        self.assertEqual(status, 200)
        self.assertEqual(body, FakeChat.media_content)
        self.assertEqual(headers["Content-Type"], "application/octet-stream")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertNotIn("Set-Cookie", headers)
        self.assertIn("application/octet-stream", FakeChat.requests[-1][3])

        FakeChat.media_content = b"\x00\x01\x7f\x80\xff"
        status, headers, body = self.request(
            "POST", "/v1/chat", json.dumps(request).encode()
        )
        self.assertEqual(status, 200)
        self.assertEqual(body, FakeChat.media_content)
        self.assertEqual(headers["Content-Type"], "application/octet-stream")

        FakeChat.media_type = "text/html"
        status, headers, body = self.request(
            "POST", "/v1/chat", json.dumps(request).encode()
        )
        self.assertEqual(status, 502)
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(json.loads(body), {"error": "upstream media type refused"})

    def test_request_uploads_are_bounded_before_upstream_dispatch(self):
        status, _, _ = self.request(
            "POST",
            "/v1/chat",
            b"{}",
            headers={"Content-Length": str(MAX_CHAT_REQUEST + 1)},
        )
        self.assertEqual(status, 413)
        self.assertEqual(FakeChat.requests, [])

    def test_chat_send_accepts_bounded_attachment_and_empty_text(self):
        identifier = "12345678-1234-4234-8234-123456789abc"
        body = {
            "op": "send",
            "id": identifier,
            "attachment": {
                "name": "photo.png",
                "kind": "image",
                "data": "ZmFrZS1pbWFnZQ==",
            },
        }
        self.assertGreater(MAX_CHAT_REQUEST, 4 * ((MAX_MEDIA_UPLOAD + 2) // 3))
        status, _, raw = self.request("POST", "/v1/chat", json.dumps(body).encode())
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(raw)["ok"])
        self.assertEqual(FakeChat.requests[-1][2], dict(body, text=""))

        body["attachment"]["name"] = "../photo.png"
        self.assertEqual(
            self.request("POST", "/v1/chat", json.dumps(body).encode())[0], 400
        )

    def test_mixed_reply_preserves_target_order_and_aggregate_limit(self):
        target = {"lane": "studio", "kind": "reply_id", "id": "original-guid"}
        body = {
            "op": "send", "lane": "studio", "reply_to": target,
            "id": "12345678-1234-4234-8234-123456789abc",
            "attachments": [
                {"kind": "video", "name": "clip.mp4", "data": "YWJj"},
                {"kind": "image", "name": "photo.png", "data": "ZA=="},
            ],
        }
        def submit(**updates):
            return self.request("POST", "/v1/chat", json.dumps(dict(body, **updates)).encode())[0]

        with patch("mairon.desktop.server.MAX_MEDIA_UPLOAD", 4):
            self.assertEqual(submit(), 200)
            self.assertEqual(FakeChat.requests[-1][2], dict(body, text=""))
            self.assertEqual(submit(attachments=body["attachments"] * 2), 400)
        self.assertEqual(submit(reply_to=dict(target, lane="other")), 400)
        self.assertEqual(submit(reply_to=dict(target, id="")), 400)
        self.assertEqual(submit(attachment=body["attachments"][0]), 400)
        twenty = body["attachments"] * 10
        self.assertEqual(submit(attachments=twenty), 200)
        self.assertEqual(FakeChat.requests[-1][2], dict(body, text="", attachments=twenty))
        self.assertEqual(submit(attachments=twenty + twenty[:1]), 400)
        self.assertEqual(len(FakeChat.requests), 2)

    def test_attachment_size_ceiling_accepts_configured_boundary_and_rejects_overflow(
        self,
    ):
        from mairon.desktop.server import _validate_chat

        identifier = "12345678-1234-4234-8234-123456789abc"
        with patch("mairon.desktop.server.MAX_MEDIA_UPLOAD", 8):
            _validate_chat(
                {
                    "op": "send",
                    "id": identifier,
                    "text": "",
                    "attachment": {
                        "name": "document.bin",
                        "kind": "file",
                        "data": "MTIzNDU2Nzg=",
                    },
                }
            )
            with self.assertRaises(ValueError):
                _validate_chat(
                    {
                        "op": "send",
                        "id": identifier,
                        "text": "",
                        "attachment": {
                            "name": "document.bin",
                            "kind": "file",
                            "data": "MTIzNDU2Nzg5",
                        },
                    }
                )

    def test_chat_status_wait_and_not_sent_503_receipt_are_preserved(self):
        identifier = "12345678-1234-4234-8234-123456789abc"
        status_body = {"op": "status", "id": identifier, "wait_ms": 10_000}
        self.assertEqual(
            self.request("POST", "/v1/chat", json.dumps(status_body).encode())[0],
            200,
        )
        self.assertEqual(FakeChat.requests[-1][2], status_body)
        for invalid in (-1, 10_001, True, "10"):
            status_body["wait_ms"] = invalid
            self.assertEqual(
                self.request("POST", "/v1/chat", json.dumps(status_body).encode())[0],
                400,
            )

        send = {"op": "send", "id": identifier, "text": "offline"}
        status, _, raw = self.request("POST", "/v1/chat", json.dumps(send).encode())
        self.assertEqual(status, 503)
        self.assertEqual(
            json.loads(raw),
            {
                "error": "destination is offline",
                "not_sent": True,
                "id": identifier,
                "state": "pending",
                "lane": "instinct",
            },
        )

    def test_private_configuration_is_owner_only_and_rejects_non_origin_urls(self):
        root = Path(self.temporary.name)
        token = root / "token"
        token.write_text(CHAT_BEARER)
        token.chmod(0o600)
        self.assertEqual(read_private_value(token, kind="token"), CHAT_BEARER)
        token.chmod(0o644)
        with self.assertRaises(ServerConfigurationError):
            read_private_value(token, kind="token")
        origin = root / "origin"
        origin.write_text("https://work.example.test:8443/private/path")
        origin.chmod(0o600)
        with self.assertRaises(ServerConfigurationError):
            read_private_value(origin, kind="origin")


class MaironCmuxWorkspaceTests(unittest.TestCase):
    cmux_error = None

    def cmux_activity(self, ids):
        if self.cmux_error:
            raise CmuxReadError(self.cmux_error)
        return {
            item: {"branch": "feature/x", "latest_activity_at": 1700000000, "attention": "needs_attention"}
            for item in ids
        } | {OTHER_WORKSPACE: {"branch": "other", "latest_activity_at": 1, "attention": "clear"}}

    def setUp(self):
        self.cmux_error = None
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.dist = root / "dist"
        self.dist.mkdir()
        (self.dist / "index.html").write_text("Mairon")
        self.config = root / "private" / "workspaces.json"
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            create_handler(
                self.dist,
                CHAT_BEARER,
                WORK_ORIGIN,
                WORK_BEARER,
                cmux_config_path=self.config,
                cmux_reader=lambda ids: self.cmux_activity(ids),
            ),
        )
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    @property
    def port(self):
        return self.server.server_port

    def request(self, method, path, body=None, *, origin=True, fetch_site="same-origin", client_header=True):
        connection = http.client.HTTPConnection("localhost", self.port, timeout=4)
        headers = {"Host": f"localhost:{self.port}"}
        if origin:
            headers["Origin"] = f"http://localhost:{self.port}"
        if method == "GET" and path.startswith("/v1/cmux"):
            if fetch_site is not None:
                headers["Sec-Fetch-Site"] = fetch_site
            if client_header:
                headers["X-Mairon-Client"] = "desktop"
        if method == "POST":
            headers.update(
                {
                    "Content-Type": "application/json",
                    "Content-Length": str(len(body or b"{}")),
                    "X-Mairon-Client": "desktop",
                    "Sec-Fetch-Site": "same-origin",
                }
            )
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        value = response.read()
        headers = dict(response.getheaders())
        status = response.status
        connection.close()
        return status, headers, value

    def authorize(self, entries, expected_revision=0, *, origin=True):
        body = json.dumps(
            {
                "op": "authorize",
                "expected_revision": expected_revision,
                "workspaces": entries,
            }
        ).encode()
        return self.request("POST", "/v1/cmux", body, origin=origin)

    def read_status(self, *, force=True):
        suffix = "?refresh=1" if force else ""
        return self.request("GET", "/v1/cmux" + suffix)

    def test_unconfigured_and_valid_empty_are_distinct_and_no_cmux_call_occurs(self):
        status, headers, body = self.read_status()
        self.assertEqual(status, 200)
        result = json.loads(body)
        self.assertEqual(result["config_state"], "unconfigured")
        self.assertEqual(result["state"], "unconfigured")
        self.assertEqual(result["workspaces"], [])
        self.assertEqual(headers["Cache-Control"], "no-store")
        status, _, body = self.authorize([])
        self.assertEqual(status, 200)
        result = json.loads(body)
        self.assertEqual(result["config_revision"], 1)
        status, _, body = self.read_status()
        self.assertEqual(status, 200)
        result = json.loads(body)
        self.assertEqual(result["config_state"], "ready")
        self.assertEqual(result["state"], "empty")
        self.assertEqual(result["workspaces"], [])

    def test_config_authorization_and_status_are_scoped_and_no_store(self):
        authorized = {"id": "00000000-0000-4000-8000-000000000001", "label": "Build"}
        status, _, body = self.authorize([authorized])
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["config_revision"], 1)
        status, headers, body = self.read_status()
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        result = json.loads(body)
        self.assertEqual(result["state"], "ready")
        self.assertEqual(len(result["workspaces"]), 1)
        row = result["workspaces"][0]
        self.assertEqual((row["id"], row["label"]), (authorized["id"], "Build"))
        self.assertEqual(row["status_state"], "fresh")
        self.assertEqual((row["branch"], row["attention"]), ("feature/x", "needs_attention"))
        self.assertEqual(row["latest_activity_at"], 1700000000)
        self.assertIsNone(row["reason"])
        self.assertIsInstance(result["observed_at"], int)
        self.assertEqual(row["status_observed_at"], result["observed_at"])
        self.assertNotIn(OTHER_WORKSPACE, body.decode())
        self.assertNotIn(str(self.config), body.decode())
        self.assertNotIn("terminal", body.decode().lower())

    def test_cmux_read_failure_marks_rows_unavailable_without_losing_authorization(self):
        authorized = {"id": "00000000-0000-4000-8000-000000000001", "label": "Build"}
        self.authorize([authorized])
        self.cmux_error = "timeout"
        result = json.loads(self.read_status()[2])
        self.assertEqual(result["state"], "partial")
        row = result["workspaces"][0]
        self.assertEqual((row["label"], row["status_state"], row["reason"]), ("Build", "unavailable", "timeout"))
        self.assertIsNone(row["branch"])

    def test_cmux_feed_runs_only_allowlisted_read_commands_and_returns_only_activity_fields(self):
        wanted = "00000000-0000-4000-8000-000000000001"
        calls = []

        def spy(argv):
            calls.append(list(argv))
            if argv == cmux_read_argv("workspace-list"):
                return json.dumps({"workspaces": [
                    {"id": wanted.upper(), "title": "TITLE-LEAK", "latest_conversation_message": "TEXT-LEAK",
                     "latest_submitted_message": "TEXT-LEAK", "latest_submitted_at": "2026-12-14T18:32:03.756Z"},
                    {"id": OTHER_WORKSPACE, "title": "other", "latest_submitted_at": "2026-12-14T18:32:03Z"},
                ]})
            if argv == cmux_read_argv("list-notifications"):
                return json.dumps([
                    {"workspace_id": wanted.upper(), "is_read": True, "body": "BODY-LEAK"},
                    {"workspace_id": OTHER_WORKSPACE, "is_read": False, "body": "BODY-LEAK"},
                ])
            return "tab=x\ngit_branch=main\nstatus_count=1\n  claude_code=TEXT-LEAK\nlog_count=0\n"

        result = read_cmux_activity([wanted], spy)
        self.assertEqual(list(result), [wanted])
        self.assertEqual(result[wanted]["attention"], "clear")
        self.assertEqual(result[wanted]["branch"], "main")
        self.assertNotIn("LEAK", json.dumps(result))
        allowed = {
            ("--json", "workspace", "list"),
            ("--json", "list-notifications"),
            ("sidebar-state", "--workspace", wanted),
        }
        self.assertEqual({tuple(call) for call in calls}, allowed)
        mutating = {"set-status", "clear-status", "status", "notify", "rpc", "workspace.status.get", "send", "close"}
        self.assertFalse(mutating & {token for call in calls for token in call})

    def test_cmux_read_argv_refuses_anything_outside_the_allowlist(self):
        for command, identifier in (("set-status", ""), ("rpc", ""), ("sidebar-state", "not-a-uuid"), ("sidebar-state", "--x")):
            with self.assertRaises(CmuxReadError):
                cmux_read_argv(command, identifier)

    def test_cmux_feed_rejects_unexpected_shapes(self):
        with self.assertRaises(CmuxReadError):
            read_cmux_activity(["00000000-0000-4000-8000-000000000001"], lambda _argv: "[]")
        with self.assertRaises(CmuxReadError):
            read_cmux_activity(["00000000-0000-4000-8000-000000000001"], lambda _argv: "not json")

    def test_cmux_status_read_rejects_cross_site_or_unmarked_gets(self):
        self.assertEqual(
            self.request("GET", "/v1/cmux?refresh=1", origin=False,
                         fetch_site="cross-site", client_header=False)[0],
            403,
        )
        self.assertEqual(
            self.request("GET", "/v1/cmux?refresh=1", client_header=False)[0],
            403,
        )
        self.assertEqual(self.request("GET", "/v1/cmux?refresh=1", fetch_site="cross-site")[0], 403)
        # macOS 13's WKWebView may omit Fetch Metadata; loopback Origin and the
        # custom client header remain required in that compatibility case.
        self.assertEqual(
            self.request("GET", "/v1/cmux?refresh=1", fetch_site=None, client_header=True)[0],
            200,
        )

    def test_configuration_revision_is_serialized_across_store_instances(self):
        first = CmuxWorkspaceStore(self.config)
        second = CmuxWorkspaceStore(self.config)
        barrier = threading.Barrier(2)
        outcomes = []

        def replace(store, label):
            barrier.wait()
            try:
                store.replace(0, [{"id": "00000000-0000-4000-8000-000000000001", "label": label}])
                outcomes.append((label, "saved"))
            except Exception as error:
                outcomes.append((label, type(error).__name__))

        threads = [
            threading.Thread(target=replace, args=(first, "First")),
            threading.Thread(target=replace, args=(second, "Second")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=3)
            self.assertFalse(thread.is_alive())
        self.assertCountEqual([outcome for _, outcome in outcomes], ["saved", "CmuxRevisionConflict"])
        result = CmuxWorkspaceStore(self.config).snapshot()
        self.assertEqual(result["workspaces"][0]["label"], next(label for label, state in outcomes if state == "saved"))

    def test_second_store_observes_revocation_before_returning_rows(self):
        first = CmuxWorkspaceStore(self.config)
        second = CmuxWorkspaceStore(self.config)
        entry = {"id": "00000000-0000-4000-8000-000000000001", "label": "Build"}
        first.replace(0, [entry])
        self.assertEqual(second.snapshot()["workspaces"][0]["id"], entry["id"])
        first.replace(1, [])
        self.assertEqual(second.snapshot()["workspaces"], [])

    def test_config_revision_prevents_stale_settings_write_and_bad_origin(self):
        entry = {"id": "00000000-0000-4000-8000-000000000001", "label": "Build"}
        status, _, _ = self.authorize([entry])
        self.assertEqual(status, 200)
        status, _, _ = self.authorize([], expected_revision=0)
        self.assertEqual(status, 409)
        status, _, _ = self.authorize([], expected_revision=1, origin=False)
        self.assertEqual(status, 403)
        status, _, body = self.read_status()
        self.assertEqual(json.loads(body)["workspaces"][0]["id"], entry["id"])

    def test_configuration_error_cannot_be_replaced_from_partial_state(self):
        self.config.parent.mkdir(mode=0o700)
        self.config.write_text("not json")
        self.config.chmod(0o600)
        status, _, body = self.read_status()
        result = json.loads(body)
        self.assertEqual(result["config_state"], "error")
        self.assertEqual(result["state"], "config_error")
        status, _, _ = self.authorize([], expected_revision=0)
        self.assertEqual(status, 409)

    def test_symlink_allowlist_fails_closed(self):
        self.config.parent.mkdir(mode=0o700)
        target = self.config.parent / "target.json"
        target.write_text('{"revision":1,"workspaces":[]}')
        target.chmod(0o600)
        self.config.symlink_to(target)
        status, _, body = self.read_status()
        self.assertEqual(json.loads(body)["config_state"], "error")
        self.assertEqual(status, 200)


if __name__ == "__main__":
    unittest.main()
