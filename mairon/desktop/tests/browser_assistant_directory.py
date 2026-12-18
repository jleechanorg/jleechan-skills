"""Run a loopback desktop + paired relay + exact-room DB fixture in headless Chromium.

Build desktop first (`npm run build`); install Playwright and Chrome separately.
No external room, provider, real account, or native Messages database is used.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from mairon.desktop.server import create_handler as desktop_handler
from scripts.mairon_chat import create_handler as relay_handler
from scripts.mairon_room import Binding, Incoming, Outgoing
from scripts.mairon_room_registration import RoomRegistration


class ExactFixtureRoom:
    def __init__(self, binding):
        self.binding = binding

    def probe(self, binding):
        assert binding == self.binding
        return self.binding

    def send(self, binding, work, _text):
        if work == "unconfirmed":
            raise TimeoutError()
        return Outgoing(binding, work, "message-" + work)

    def read_replies(self, binding, parent):
        return (Incoming(binding, "assistant", parent, "reply-fixture", "synthetic acknowledgement"),)


def fixture_server(handler, stack):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    stack.callback(thread.join, 2)
    stack.callback(server.server_close)
    stack.callback(server.shutdown)
    return server.server_port


def main(shots):
    desktop = ROOT / "mairon/desktop/dist"
    assert (desktop / "index.html").is_file(), "build the desktop first"
    with ExitStack() as stack:
        state = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        bearer = "fixture-paired-bearer-" + "1" * 48
        private = ("account-do-not-show", "room-do-not-show", "generation-do-not-show")
        records = {f"seat-{n}": {"name": "Twin assistant" if n < 2 else f"Assistant {n + 1}",
                   "kind": "dot", "account": f"profile-{n}"} for n in range(8)}
        (state / "destinations.json").write_text(json.dumps(records))
        db = RoomRegistration(state)
        for lane, provider in (("seat-0", "muse"), ("seat-1", "gemini")):
            (state / ("room-" + lane)).mkdir(mode=0o700)
            binding = Binding(provider, *private)
            db.register(lane, binding, lambda _path, bound: ExactFixtureRoom(bound))

        room = db.resolve("seat-0", lambda _path, bound: ExactFixtureRoom(bound))
        for work in ("unconfirmed", "awaiting", "acknowledged"):
            room.handle({"op": "send", "id": work, "text": "synthetic handoff"})
        room.handle({"op": "status", "id": "acknowledged"})

        def no_messages(*_args, **_kwargs):
            raise AssertionError("directory must not invoke Messages or a worker")

        relay_port = fixture_server(relay_handler(state, bearer, "+15551234567", no_messages), stack)
        port = fixture_server(desktop_handler(desktop, bearer, "https://fixture.invalid", "unused-local-fixture", chat_port=relay_port), stack)
        base = f"http://127.0.0.1:{port}"
        calls = []
        with sync_playwright() as pw:
            chrome = os.getenv("MAIRON_TEST_CHROMIUM")
            browser = pw.chromium.launch(**({"executable_path": chrome} if chrome else {"channel": "chrome"}))
            page = browser.new_page(viewport={"width": 1120, "height": 900}, service_workers="block")
            external = []
            def route(request):
                url = urlsplit(request.request.url)
                if url.netloc != f"127.0.0.1:{port}":
                    external.append(url.netloc)
                    return request.abort()
                if not url.path.startswith("/v1/"):
                    return request.continue_()
                body = request.request.post_data_json or {}
                if body == {"op": "assistant_directory"}:
                    calls.append(body)
                    return request.continue_()  # Real desktop boundary and real authenticated relay.
                if url.path == "/v1/work":
                    return request.fulfill(json={"jobs": []})
                if url.path == "/v1/cmux":
                    return request.fulfill(json={"config_state": "unconfigured", "state": "unconfigured", "workspaces": []})
                if body.get("op") == "lanes":
                    return request.fulfill(json={"lanes": []})
                if body.get("op") == "reviews":
                    return request.fulfill(json={"cards": [], "errors": [], "history": []})
                return request.fulfill(status=503, json={"error": "unrelated synthetic route disabled"})

            page.route("**/*", route)
            page.goto(base)
            page.get_by_role("button", name="Assistants", exact=True).click()
            rows = page.locator(".assistant-directory__row")
            rows.last.wait_for()
            assert rows.count() == 8
            assert rows.nth(0).get_by_text("Twin assistant").count() == 1
            assert rows.nth(1).get_by_text("Twin assistant").count() == 1
            assert sum("Not registered" in line for line in rows.all_inner_texts()) == 6
            assert page.get_by_role("button", name="Open room", exact=False).count() == 0
            assert page.get_by_text("Unknown", exact=True).count() == 16
            assert not any(identifier in page.locator("body").inner_text() for identifier in private)
            assert len(calls) == 1 and not external
            page.get_by_role("button", name="Refresh assistants").click()
            rows.last.wait_for()
            assert len(calls) == 2
            assert not external
            page.get_by_role("button", name="Workload", exact=True).click()
            counts = page.get_by_role("list", name="Recorded handoffs by assistant")
            counts.wait_for()
            assert counts.locator("li").first.locator("dd").all_inner_texts() == ["1", "1", "1"]
            assert counts.get_by_text("No verified handoff data.", exact=True).count() == 7
            assert counts.get_by_text("synthetic handoff", exact=False).count() == 0
            assert len(calls) == 2
            if shots:
                shots.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=shots / "paired-assistant-workload.png", full_page=True)
            # Simulate an owner reset of only the fixture registration store; keep the old ledger.
            (state / "room-registration.sqlite3").rename(state / "previous-registration.sqlite3")
            new_store = RoomRegistration(state)
            same = Binding("muse", *private)
            new_store.register("seat-0", same, lambda _path, bound: ExactFixtureRoom(bound))
            page.get_by_role("button", name="Refresh assistants").click()
            counts.get_by_text("No verified handoff data.", exact=True).first.wait_for()
            assert counts.get_by_text("No verified handoff data.", exact=True).count() == 8
            assert len(calls) == 3
            new_store.resolve("seat-0", lambda _path, bound: ExactFixtureRoom(bound))
            page.get_by_role("button", name="Refresh assistants").click()
            counts.locator("li").first.locator("dd").last.wait_for()
            assert counts.locator("li").first.locator("dd").all_inner_texts() == ["0", "0", "0"]
            assert not external and len(calls) == 4
            browser.close()
    print("PASS: paired desktop → relay → room DB, eight rows, two registered, one read per explicit refresh, no room fields, workload hides pre-reset counts and recognizes fresh verified zero, no external requests")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shots", type=Path)
    main(parser.parse_args().shots)
