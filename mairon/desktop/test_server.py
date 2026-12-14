import hmac
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

from mairon.desktop.server import (
    MAX_CHAT_REQUEST,
    MAX_MEDIA_UPLOAD,
    ServerConfigurationError,
    create_handler,
    read_private_value,
)

CHAT_BEARER = "c" * 40
WORK_BEARER = "w" * 40
WORK_ORIGIN = "https://work.example.test:8443"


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


if __name__ == "__main__":
    unittest.main()

class MaironCmuxWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.dist = root / "dist"
        self.dist.mkdir()
        (self.dist / "index.html").write_text("Mairon")
        self.config = root / "private" / "workspaces.json"
        self.mode = root / "mode"
        self.mode.write_text("ok")
        self.calls = root / "calls.jsonl"
        self.started = root / "started"
        self.release = root / "release"
        self.executable = root / "cmux"
        self.executable.write_text(
            "#!" + sys.executable + "\n"
            "import json, pathlib, sys, time\n"
            f"mode_path = pathlib.Path({str(self.mode)!r})\n"
            f"calls_path = pathlib.Path({str(self.calls)!r})\n"
            f"started_path = pathlib.Path({str(self.started)!r})\n"
            f"release_path = pathlib.Path({str(self.release)!r})\n"
            "assert sys.argv[1:3] == ['rpc', 'workspace.status.get']\n"
            "request = json.loads(sys.argv[3])\n"
            "workspace_id = request['workspace_id']\n"
            "with calls_path.open('a') as f: f.write(workspace_id + '\\n')\n"
            "mode = mode_path.read_text()\n"
            "if mode == 'block' and workspace_id.endswith('0001'):\n"
            " started_path.write_text('started')\n"
            " while not release_path.exists(): time.sleep(0.01)\n"
            "if mode == 'offline': sys.exit(2)\n"
            "if mode == 'invalid': print(json.dumps({'status':'private terminal text'})); sys.exit(0)\n"
            "if mode == 'oversized': sys.stdout.write('x' * 8192); sys.stdout.flush(); time.sleep(2); sys.exit(0)\n"
            "if mode == 'limit':\n"
            " payload = json.dumps({'status':'todo'})\n"
            " sys.stdout.write(payload + ' ' * (4096 - len(payload))); sys.exit(0)\n"
            "print(json.dumps({'status':'todo'}))\n"
        )
        self.executable.chmod(0o700)
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            create_handler(
                self.dist,
                CHAT_BEARER,
                WORK_ORIGIN,
                WORK_BEARER,
                cmux_config_path=self.config,
                cmux_executable=str(self.executable),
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

    def request(self, method, path, body=None, *, origin=True):
        connection = http.client.HTTPConnection("localhost", self.port, timeout=4)
        headers = {"Host": f"localhost:{self.port}"}
        if origin:
            headers["Origin"] = f"http://localhost:{self.port}"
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
        self.assertFalse(self.calls.exists())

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
        self.assertEqual((row["id"], row["label"], row["status"]), (authorized["id"], "Build", "todo"))
        self.assertEqual(row["status_state"], "fresh")
        self.assertIsInstance(result["observed_at"], int)
        self.assertIsInstance(row["status_observed_at"], int)
        self.assertEqual(self.calls.read_text().splitlines(), [authorized["id"]])
        self.assertNotIn(str(self.config), body.decode())
        self.assertNotIn("terminal", body.decode().lower())

    def test_stale_status_is_preserved_with_original_timestamp_on_refresh_error(self):
        authorized = {"id": "00000000-0000-4000-8000-000000000001", "label": "Build"}
        self.authorize([authorized])
        status, _, body = self.read_status()
        initial = json.loads(body)["workspaces"][0]
        self.mode.write_text("offline")
        status, _, body = self.read_status()
        result = json.loads(body)
        self.assertEqual(status, 200)
        row = result["workspaces"][0]
        self.assertEqual(row["status"], "todo")
        self.assertEqual(row["status_state"], "stale")
        self.assertEqual(row["status_observed_at"], initial["status_observed_at"])
        self.assertEqual(row["reason"], "cmux_unavailable")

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

    def test_oversized_cmux_output_is_bounded_and_workspace_is_unavailable(self):
        entry = {"id": "00000000-0000-4000-8000-000000000001", "label": "Build"}
        self.authorize([entry])
        self.mode.write_text("oversized")
        started = time.monotonic()
        status, _, body = self.read_status()
        self.assertEqual(status, 200)
        result = json.loads(body)
        self.assertEqual(result["workspaces"][0]["status_state"], "unavailable")
        self.assertEqual(result["workspaces"][0]["reason"], "unsupported_response")
        self.assertLess(time.monotonic() - started, 2)

    def test_exact_output_limit_is_accepted(self):
        entry = {"id": "00000000-0000-4000-8000-000000000001", "label": "Build"}
        self.authorize([entry])
        self.mode.write_text("limit")
        status, _, body = self.read_status()
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["workspaces"][0]["status"], "todo")

    def test_unknown_cmux_status_text_is_never_returned(self):
        entry = {"id": "00000000-0000-4000-8000-000000000001", "label": "Build"}
        self.authorize([entry])
        self.mode.write_text("invalid")
        status, _, body = self.read_status()
        result = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual(result["workspaces"][0]["status_state"], "unavailable")
        self.assertEqual(result["workspaces"][0]["reason"], "unsupported_response")
        self.assertIsNone(result["workspaces"][0]["status"])
        self.assertNotIn("private terminal text", body.decode())

    def test_invalid_config_clears_cached_status_and_authorization(self):
        entry = {"id": "00000000-0000-4000-8000-000000000001", "label": "Build"}
        self.authorize([entry])
        status, _, body = self.read_status()
        self.assertEqual(json.loads(body)["workspaces"][0]["status"], "todo")
        self.config.write_text("invalid")
        self.config.chmod(0o600)
        status, _, body = self.read_status()
        result = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual(result["config_state"], "error")
        self.assertEqual(result["workspaces"], [])
        calls = self.calls.read_text().splitlines()
        status, _, body = self.read_status()
        self.assertEqual(json.loads(body)["workspaces"], [])
        self.assertEqual(self.calls.read_text().splitlines(), calls)
        self.assertEqual(self.authorize([], expected_revision=1)[0], 409)

    def test_removal_during_refresh_cancels_and_never_dispatches_later_rpc(self):
        first = {"id": "00000000-0000-4000-8000-000000000001", "label": "First"}
        second = {"id": "00000000-0000-4000-8000-000000000002", "label": "Second"}
        self.authorize([first, second])
        self.mode.write_text("block")
        result_box = {}
        get_thread = threading.Thread(target=lambda: result_box.setdefault("result", self.read_status()))
        get_thread.start()
        deadline = time.monotonic() + 2
        while not self.started.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.started.exists(), "first targeted RPC did not start")
        status, _, _ = self.authorize([first], expected_revision=1)
        self.assertEqual(status, 200)
        get_thread.join(timeout=3)
        self.assertFalse(get_thread.is_alive())
        self.assertEqual(self.calls.read_text().splitlines(), [first["id"]])
        status, _, body = result_box["result"]
        self.assertEqual(status, 409)
        self.assertEqual(json.loads(body)["state"], "authorization_changed")
        status, _, body = self.read_status(force=False)
        result = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual([row["id"] for row in result["workspaces"]], [first["id"]])
        self.assertNotIn(second["id"], self.calls.read_text())

    def test_removing_inflight_workspace_cancels_process_and_hides_cached_status(self):
        first = {"id": "00000000-0000-4000-8000-000000000001", "label": "First"}
        self.authorize([first])
        self.mode.write_text("block")
        result_box = {}
        get_thread = threading.Thread(target=lambda: result_box.setdefault("result", self.read_status()))
        get_thread.start()
        deadline = time.monotonic() + 2
        while not self.started.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.started.exists())
        status, _, _ = self.authorize([], expected_revision=1)
        self.assertEqual(status, 200)
        get_thread.join(timeout=3)
        self.assertFalse(get_thread.is_alive())
        status, _, body = result_box["result"]
        self.assertEqual(status, 409)
        self.assertEqual(json.loads(body)["state"], "authorization_changed")
        status, _, body = self.read_status(force=False)
        self.assertEqual(status, 200)
        result = json.loads(body)
        self.assertEqual(result["state"], "empty")
        self.assertEqual(result["workspaces"], [])
        self.assertEqual(self.calls.read_text().splitlines(), [first["id"]])
