"""Paired app-history requests on the real desktop proxy and a disposable relay."""
import importlib.util
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path

from test_mairon_chat import FakeMessages, PEER, TOKEN
from scripts.mairon_chat import create_handler

spec = importlib.util.spec_from_file_location(
    "desktop_test_server", Path(__file__).parents[1] / "mairon/desktop/server.py")
server_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server_module)


class AppProxyTests(unittest.TestCase):
    def test_app_proxy_serves_complete_history_and_idempotent_remove(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = Path(tmp)
            runner = FakeMessages()
            relay = ThreadingHTTPServer(("127.0.0.1", 0), create_handler(r, TOKEN, PEER, runner))
            threading.Thread(target=relay.serve_forever, daemon=True).start()
            self.addCleanup(relay.server_close)
            self.addCleanup(relay.shutdown)
            proxy = ThreadingHTTPServer(("127.0.0.1", 0), server_module.create_handler(
                r, TOKEN, "https://example.invalid", "unused", chat_port=relay.server_port))
            threading.Thread(target=proxy.serve_forever, daemon=True).start()
            self.addCleanup(proxy.server_close)
            self.addCleanup(proxy.shutdown)
            base = f"http://127.0.0.1:{proxy.server_port}"

            def post(data):
                req = urllib.request.Request(base + "/v1/chat", method="POST",
                    data=json.dumps(data).encode(), headers={"Origin": base,
                        "Content-Type": "application/json", "X-Mairon-Client": "desktop"})
                try:
                    with urllib.request.urlopen(req, timeout=20) as response:
                        self.assertEqual(response.headers.get("Cache-Control"), "no-store")
                        return response.status, json.load(response)
                except urllib.error.HTTPError as error:
                    with error:
                        return error.code, json.load(error)

            revision = next(l["revision"] for l in post({"op": "lanes"})[1]["lanes"] if l["id"] == "instinct")
            scope = {"lane": "instinct", "revision": revision}
            sample = ("🌱\\\"" * 3600)
            rows = {}
            for n in range(1, 90):
                ident = str(uuid.UUID(int=n))
                rows["instinct:" + ident] = {"id": ident, "lane": "instinct", "reply_revision": revision,
                    "app_history": True, "state": "pending", "timeline": {"accepted": n}, "text": sample}
            (r / "chat-ledger.json").write_text(json.dumps(rows))
            read = {**scope, "op": "app_history"}
            code, first = post(read)
            self.assertEqual(code, 200, first)
            assembled = first["entries"]
            cursor = first["next"]
            self.assertTrue(cursor)
            while cursor:
                code, page = post({**read, "cursor": cursor})
                self.assertEqual(code, 200, page)
                assembled.extend(page["entries"])
                cursor = page["next"]
            self.assertEqual(len(assembled), 89)
            self.assertGreater(len(json.dumps(assembled).encode()), 4 * 1024 * 1024)
            remove = {**scope, "op": "app_remove", "id": assembled[-1]["id"]}
            self.assertEqual(post(remove)[1]["state"], "removed")
            self.assertEqual(post(remove)[1]["state"], "removed")
            self.assertEqual(post({**read, "cursor": first["next"]})[0], 409)
            self.assertEqual(post({**scope, "op": "app_send", "text": "new", "id": str(uuid.UUID(int=99))})[0], 200)
            self.assertEqual(len(runner.sent), 1)
