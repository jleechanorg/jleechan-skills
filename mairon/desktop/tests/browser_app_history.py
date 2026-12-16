"""Local paired browser journey using the actual desktop proxy and relay.

All receivers and state are disposable. No system Messages process is invoked.
"""
import argparse
import asyncio
import base64
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import uuid
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from test_mairon_chat import FakeMessages, PEER, TOKEN
from scripts.mairon_chat import Store, create_handler
from test_mairon_thread import ChatDB

spec = importlib.util.spec_from_file_location("mairon_browser_server", ROOT / "mairon/desktop/server.py")
local_server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local_server)


def server(stack, handler):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    stack.callback(httpd.server_close)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    stack.callback(httpd.shutdown)
    return httpd.server_port


async def observe_other_host(host, port, mode, evidence):
    script = Path(__file__).with_name("browser_app_observer.py").read_bytes()
    proc = await asyncio.create_subprocess_exec("ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o",
        "StrictHostKeyChecking=yes", host, "python3", "-u", "-", str(port), mode,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = await asyncio.wait_for(proc.communicate(script), timeout=100)
    if proc.returncode: raise AssertionError(f"Observer {mode} failed: {err.decode()[-1800:]}")
    result = json.loads(out)
    assert result["mode"] == mode
    if evidence and result["image"]:
        (evidence / f"linux-{mode}.png").write_bytes(base64.b64decode(result["image"], validate=True))
    print(f"Linux fresh Chromium passed mode={mode}", flush=True)


async def exercise(url, state, runner, evidence, db, host=None, port=None):
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="chrome", headless=True, args=["--disable-gpu"])
        contexts = [await browser.new_context(service_workers="block", viewport={"width": 860, "height": 850}),
                    await browser.new_context(service_workers="block", viewport={"width": 380, "height": 850})]
        first, second = [await context.new_page() for context in contexts]
        history_reads = []
        second.on("request", lambda request: history_reads.append(request.post_data_json.get("cursor"))
                  if request.url.endswith("/v1/chat") and request.method == "POST" and
                  (request.post_data_json or {}).get("op") == "app_history" else None)
        for page in (first, second):
            page.set_default_timeout(18000)
            await page.goto(url)
            await page.get_by_role("button", name="Chat", exact=True).click()
        async def open_history(page):
            await page.get_by_role("button", name="Mairon", exact=True).click()
            await page.get_by_role("textbox", name="Write in Mairon").wait_for()
        async def refresh(page):
            async with page.expect_response(lambda res: res.url.endswith("/v1/chat") and
                    res.request.post_data_json.get("op") == "app_history"):
                await page.get_by_role("button", name="Refresh Mairon history").click()
        async def send(page, text):
            await page.get_by_role("textbox", name="Write in Mairon").fill(text)
            await page.get_by_role("button", name="Send in Mairon").click()
            await page.get_by_text(text, exact=False).filter(has=page.get_by_text("You", exact=True)).first.wait_for()

        await open_history(first)
        await first.get_by_text("No saved Mairon messages yet.", exact=True).wait_for()
        await send(first, "Synthetic parent to remove")
        parent = first.get_by_test_id("app-history-turn").first
        parent_id = await parent.get_attribute("data-entry")
        await parent.get_by_text("Synthetic parent to remove", exact=False).click(button="right")
        menu = first.get_by_role("menu", name="Message actions")
        await menu.wait_for(timeout=2500)
        await first.keyboard.press("Escape")
        await menu.wait_for(state="detached", timeout=2500)
        assert await first.locator(".app-history__target").count() == 0
        await parent.get_by_text("Synthetic parent to remove", exact=False).click(button="right")
        await menu.wait_for()
        if evidence: await first.screenshot(path=str(evidence / "saved-reply-context-menu.png"))
        await menu.get_by_role("menuitem", name="Reply", exact=True).click()
        assert await first.locator(".app-history__target").get_by_text("Synthetic parent to remove", exact=True).count() == 1
        assert await first.get_by_role("textbox", name="Write in Mairon").evaluate("e => e === document.activeElement")
        await send(first, "Synthetic child remains")
        db.msg("MAIRON " + parent_id + "\nSynthetic pasted header", me=True, chat=db.fixture_chat,
               guid="unrelated-pasted-guid")
        ledger = Store(state).snapshot()
        revision = ledger["instinct:" + parent_id]["reply_revision"]
        for n in range(100):
            ident = str(uuid.UUID(int=n + 1))
            text = ("Bulk final entry: " if n == 99 else f"Bulk entry {n:03d}: ") + ("🦋" * 11000) + '\"'
            ledger["instinct:" + ident] = {"id": ident, "lane": "instinct", "reply_revision": revision,
                "app_history": True, "text": text, "state": "pending", "timeline": {"accepted": 2_000_000_000 + n}}
        Store(state).write(ledger)
        await open_history(second)
        nested = second.get_by_test_id("app-history-turn").filter(has_text="Synthetic child remains")
        await nested.wait_for()
        await second.get_by_test_id("app-history-turn").filter(has_text="Bulk final entry").wait_for()
        initial_pages = len(history_reads)
        assert initial_pages > 1, initial_pages
        assert await nested.get_attribute("data-depth") == "1"
        assert await nested.get_by_text("Reply to your message", exact=True).count() == 1
        assert len(runner.sent) == 2
        if evidence: await second.screenshot(path=str(evidence / "saved-before.png"))
        if host: await observe_other_host(host, port, "before", evidence)

        # No history body or editor contents may enter the pre-existing Messages caches.
        await second.get_by_role("button", name="Reply to your message: Synthetic parent to remove", exact=True).click()
        await second.get_by_role("textbox", name="Write in Mairon").fill("Independent draft to keep")
        assert await second.locator(".app-history__target").get_by_text("Synthetic parent to remove", exact=True).count() == 1
        reads_before_same = len(history_reads)
        await refresh(second)
        await asyncio.sleep(0.3)
        assert len(history_reads) - reads_before_same == 1, history_reads[reads_before_same:]
        async def unavailable_lanes(route):
            args = route.request.post_data_json or {}
            if args.get("op") == "lanes":
                await route.fulfill(status=503, json={"error": "upstream unavailable"})
            else:
                await route.continue_()
        await second.route("**/v1/chat", unavailable_lanes)
        reads_before_loss = len(history_reads)
        assert await second.evaluate("navigator.onLine")
        await second.get_by_text("Needs a connection to show saved Mairon history.", exact=True).wait_for(timeout=25000)
        assert await second.get_by_test_id("app-history-turn").count() == 0
        assert await second.get_by_role("button", name="Send in Mairon").is_disabled()
        assert await second.get_by_role("textbox", name="Write in Mairon").input_value() == "Independent draft to keep"
        await second.unroute("**/v1/chat", unavailable_lanes)
        await nested.wait_for(timeout=26000)
        assert await second.get_by_role("textbox", name="Write in Mairon").input_value() == "Independent draft to keep"
        assert len(history_reads) - reads_before_loss > 1, history_reads[reads_before_loss:]

        async def offline_lane(route):
            args = route.request.post_data_json or {}
            if args.get("op") == "lanes":
                response = await route.fetch()
                assert response.status == 200
                lanes = await response.json()
                for lane in lanes["lanes"]:
                    if lane["id"] == "instinct": lane["online"] = False
                await route.fulfill(response=response, json=lanes)
            else:
                await route.continue_()
        await second.route("**/v1/chat", offline_lane)
        reads_before_offline_lane = len(history_reads)
        await second.get_by_text("Needs a connection to show saved Mairon history.", exact=True).wait_for(timeout=25000)
        assert await second.get_by_test_id("app-history-turn").count() == 0
        assert await second.get_by_role("button", name="Send in Mairon").is_disabled()
        assert await second.get_by_role("textbox", name="Write in Mairon").input_value() == "Independent draft to keep"
        await second.unroute("**/v1/chat", offline_lane)
        await nested.wait_for(timeout=26000)
        assert await second.get_by_role("textbox", name="Write in Mairon").input_value() == "Independent draft to keep"
        assert len(history_reads) - reads_before_offline_lane > 1, history_reads[reads_before_offline_lane:]
        print("Automatic poll: 503 relay loss and 200/offline lane both clear history, preserve draft and recover.", flush=True)

        reads_before_change = len(history_reads)
        await first.get_by_role("button", name="Remove message: Synthetic parent to remove", exact=True).click()
        dialog = first.get_by_role("alertdialog", name="Remove from Mairon?")
        await dialog.get_by_role("button", name="Cancel", exact=True).click()
        assert await first.get_by_text("Message removed", exact=True).count() == 0
        await first.get_by_role("button", name="Remove message: Synthetic parent to remove", exact=True).click()
        await dialog.get_by_role("button", name="Remove from Mairon", exact=True).click()
        removed = first.get_by_text("Message removed", exact=True)
        await removed.wait_for()
        await removed.click(button="right")
        assert await menu.count() == 0
        await second.locator(".app-history__target").wait_for(state="detached", timeout=18000)
        await second.get_by_text("Message removed", exact=True).wait_for()
        assert await second.get_by_role("textbox", name="Write in Mairon").input_value() == "Independent draft to keep"
        assert await second.get_by_role("button", name="Send in Mairon").is_disabled()
        assert await second.get_by_text("Synthetic parent to remove", exact=False).count() == 0
        assert len(history_reads) - reads_before_change > 1, history_reads[reads_before_change:]
        assert await nested.get_attribute("data-depth") == "1"
        if evidence: await second.screenshot(path=str(evidence / "saved-after.png"))
        if host: await observe_other_host(host, port, "after", evidence)
        for page in (first, second):
            state_json = await page.evaluate("JSON.stringify(localStorage)")
            assert "Synthetic parent to remove" not in state_json and "Independent draft to keep" not in state_json
            await page.reload()
            await page.get_by_role("button", name="Chat", exact=True).click()
            await open_history(page)
            await page.get_by_text("Message removed", exact=True).wait_for()
            assert await page.get_by_test_id("app-history-turn").filter(has_text="Synthetic child remains").get_attribute("data-depth") == "1"
        await second.get_by_role("button", name="Messages", exact=True).click()
        pasted = second.locator('[data-guid="unrelated-pasted-guid"]')
        await pasted.wait_for()
        assert await pasted.get_attribute("data-origin") == "external"
        assert await pasted.get_by_test_id("thread-quote").count() == 0
        native = second.locator('[data-guid="native-control-child"]')
        await native.get_by_test_id("thread-quote").wait_for()
        await open_history(second)
        await second.get_by_text("Message removed", exact=True).wait_for()
        stored = Store(state).snapshot()["instinct:" + parent_id]
        assert stored["state"] == "removed" and "text" not in stored and "reply" not in stored
        assert len(runner.sent) == 2
        print("Paired fixture: two independent browser stores; readable child; cancel, removal, draft fence, reload; two dispatches.", flush=True)
        if host:
            ledger = Store(state).snapshot()
            revision = stored["reply_revision"]
            for n in range(100):
                ident = str(uuid.UUID(int=n+1))
                text = ("Bulk final entry: " if n == 99 else f"Bulk entry {n:03d}: ") + ("🦋" * 11000) + '\"'
                ledger["instinct:" + ident] = {"id": ident, "lane": "instinct", "reply_revision": revision,
                    "app_history": True, "text": text, "state": "pending", "timeline": {"accepted": 2_000_000_000 + n}}
            Store(state).write(ledger)
            assert len(json.dumps([x["text"] for x in ledger.values() if "text" in x], ensure_ascii=False).encode()) > 4 * 1024 * 1024
            await refresh(first)
            last = first.get_by_test_id("app-history-turn").filter(has_text="Bulk final entry")
            await last.wait_for(state="attached")
            assert await first.get_by_test_id("app-history-turn").count() == 102
            await observe_other_host(host, port, "large", None)
            await last.get_by_role("button", name="Remove message:", exact=False).click()
            await dialog.get_by_role("button", name="Remove from Mairon", exact=True).click()
            await first.get_by_text("Message removed", exact=True).last.wait_for(state="attached")
            assert await last.count() == 0
            await observe_other_host(host, port, "large-after", None)
            assert len(runner.sent) == 2
            print("Cross-host: >4 MiB UTF-8 on both browsers, final chunk removal, fresh Linux reload, two dispatches.", flush=True)
        await browser.close()


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--evidence", type=Path)
    cli.add_argument("--ssh-observer", help="Existing same-owner SSH host for loopback-only forwarding")
    args = cli.parse_args()
    if args.evidence: args.evidence.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="mairon-app-history-")))
        runner = FakeMessages()
        db = ChatDB(root / "fixture.sqlite")
        db.fixture_chat = db.chat(PEER)
        db.msg("Native control parent", chat=db.fixture_chat, guid="native-control-parent")
        db.msg("Native control child", chat=db.fixture_chat, guid="native-control-child", thread_originator_guid="native-control-parent")
        stack.callback(db.db.close)
        relay = server(stack, create_handler(root, TOKEN, PEER, runner, database=root / "fixture.sqlite"))
        proxy = server(stack, local_server.create_handler(Path(os.environ.get("MAIRON_APP_HISTORY_DIST", ROOT / "mairon/desktop/dist")), TOKEN,
                       "https://example.invalid", "unused", chat_port=relay))
        if args.ssh_observer:
            tunnel = subprocess.Popen(["ssh", "-N", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o",
                "StrictHostKeyChecking=yes", "-o", "ExitOnForwardFailure=yes", "-R",
                f"127.0.0.1:{proxy}:127.0.0.1:{proxy}", args.ssh_observer], stdin=subprocess.DEVNULL)
            def stop():
                if tunnel.poll() is None: tunnel.terminate()
                tunnel.wait(timeout=10)
            stack.callback(stop)
        asyncio.run(exercise(f"http://127.0.0.1:{proxy}/", root, runner, args.evidence, db, args.ssh_observer, proxy))


if __name__ == "__main__":
    main()
