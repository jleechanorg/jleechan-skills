"""Local paired browser journey using the actual desktop proxy and relay.

All receivers and state are disposable. No system Messages process is invoked.
"""
import argparse
import asyncio
import importlib.util
import json
import os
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

spec = importlib.util.spec_from_file_location("mairon_browser_server", ROOT / "mairon/desktop/server.py")
local_server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local_server)


def server(stack, handler):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    stack.callback(httpd.server_close)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    stack.callback(httpd.shutdown)
    return httpd.server_port


async def exercise(url, state, runner, evidence):
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="chrome", headless=True, args=["--disable-gpu"])
        contexts = [await browser.new_context(service_workers="block", viewport={"width": 860, "height": 850}),
                    await browser.new_context(service_workers="block", viewport={"width": 380, "height": 850})]
        first, second = [await context.new_page() for context in contexts]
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
        await parent.get_by_role("button", name="Reply to your message: Synthetic parent to remove", exact=True).click()
        await send(first, "Synthetic child remains")
        await open_history(second)
        nested = second.get_by_test_id("app-history-turn").filter(has_text="Synthetic child remains")
        await nested.wait_for()
        assert await nested.get_attribute("data-depth") == "1"
        assert await nested.get_by_text("Reply to your message", exact=True).count() == 1
        assert len(runner.sent) == 2
        if evidence: await second.screenshot(path=str(evidence / "saved-before.png"))

        # No history body or editor contents may enter the pre-existing Messages caches.
        await second.get_by_role("button", name="Reply to your message: Synthetic parent to remove", exact=True).click()
        await second.get_by_role("textbox", name="Write in Mairon").fill("Independent draft to keep")
        await first.get_by_role("button", name="Remove message: Synthetic parent to remove", exact=True).click()
        dialog = first.get_by_role("alertdialog", name="Remove from Mairon?")
        await dialog.get_by_role("button", name="Cancel", exact=True).click()
        assert await first.get_by_text("Message removed", exact=True).count() == 0
        await first.get_by_role("button", name="Remove message: Synthetic parent to remove", exact=True).click()
        await dialog.get_by_role("button", name="Remove from Mairon", exact=True).click()
        await first.get_by_text("Message removed", exact=True).wait_for()
        await refresh(second)
        await second.get_by_text("Message removed", exact=True).wait_for()
        assert await second.get_by_role("textbox", name="Write in Mairon").input_value() == "Independent draft to keep"
        assert await second.get_by_role("button", name="Send in Mairon").is_disabled()
        assert await second.get_by_text("Synthetic parent to remove", exact=False).count() == 0
        assert await nested.get_attribute("data-depth") == "1"
        if evidence: await second.screenshot(path=str(evidence / "saved-after.png"))
        for page in (first, second):
            state_json = await page.evaluate("JSON.stringify(localStorage)")
            assert "Synthetic parent to remove" not in state_json and "Independent draft to keep" not in state_json
            await page.reload()
            await page.get_by_role("button", name="Chat", exact=True).click()
            await open_history(page)
            await page.get_by_text("Message removed", exact=True).wait_for()
            assert await page.get_by_test_id("app-history-turn").filter(has_text="Synthetic child remains").get_attribute("data-depth") == "1"
        stored = Store(state).snapshot()["instinct:" + parent_id]
        assert stored["state"] == "removed" and "text" not in stored and "reply" not in stored
        assert len(runner.sent) == 2
        print("Paired fixture: two independent browser stores; readable child; cancel, removal, draft fence, reload; two dispatches.", flush=True)
        await browser.close()


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--evidence", type=Path)
    args = cli.parse_args()
    if args.evidence: args.evidence.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="mairon-app-history-")))
        runner = FakeMessages()
        relay = server(stack, create_handler(root, TOKEN, PEER, runner))
        proxy = server(stack, local_server.create_handler(ROOT / "mairon/desktop/dist", TOKEN,
                       "https://example.invalid", "unused", chat_port=relay))
        asyncio.run(exercise(f"http://127.0.0.1:{proxy}/", root, runner, args.evidence))


if __name__ == "__main__":
    main()
