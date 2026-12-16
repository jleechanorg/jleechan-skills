"""Synthetic destination outage and recovery coverage for the desktop chat."""

import argparse
import asyncio
import importlib.util
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
from urllib.parse import urlsplit

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("mairon_outage_server", ROOT / "mairon/desktop/server.py")
local_server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local_server)

TOKEN = "synthetic-chat-token-12345678901234567890"
DESTINATIONS = {
    "lanes": [
        {"id": "instinct", "name": "Instinct", "kind": "imessage", "online": True,
         "attachments": True, "multiple_attachments": False, "attachment_kinds": ["image", "video", "file"],
         "threaded_replies": False},
    ]
}
UNAVAILABLE = "Destinations are unavailable. Drafts stay on this computer."


def server(stack, handler):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    stack.callback(httpd.server_close)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    stack.callback(httpd.shutdown)
    return httpd.server_port


async def exercise(dist: Path):
    with ExitStack() as stack:
        temp = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="mairon-destination-outage-")))
        app = local_server.create_handler(dist, TOKEN, "https://example.invalid", "unused",
                                          cmux_config_path=temp / "cmux.json", cmux_reader=lambda: [])
        port = server(stack, app)
        state = {"lane_mode": "healthy", "sends": [], "held_started": None,
                 "held_release": None, "held_done": None}

        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(channel="chrome", headless=True, args=["--disable-gpu"])
            page = await browser.new_page(service_workers="block", viewport={"width": 1100, "height": 850})
            page.set_default_timeout(12000)
            base = f"http://127.0.0.1:{port}/"

            async def route(request):
                url = urlsplit(request.request.url)
                if url.scheme != "http" or url.netloc != f"127.0.0.1:{port}":
                    await request.abort()
                    return
                if url.path == "/v1/cmux":
                    await request.fulfill(json={"config_state": "unconfigured", "state": "unconfigured",
                        "config_revision": 0, "observed_at": 100, "workspaces": []})
                    return
                body = request.request.post_data_json or {}
                op = body.get("op")
                if url.path == "/v1/work" and op == "list":
                    await request.fulfill(json={"jobs": []})
                elif url.path == "/v1/chat" and op == "lanes":
                    mode = state["lane_mode"]
                    if mode == "fail":
                        state["lane_mode"] = "healthy"
                        await request.fulfill(status=503, json={"error": "synthetic relay outage"})
                    elif mode == "hold-failure":
                        state["lane_mode"] = "healthy"
                        state["held_started"].set()
                        await state["held_release"].wait()
                        await request.fulfill(status=503, json={"error": "late synthetic relay outage"})
                        state["held_done"].set()
                    else:
                        await request.fulfill(json=DESTINATIONS)
                elif url.path == "/v1/chat" and op == "reviews":
                    await request.fulfill(json={"cards": [], "history": [], "errors": []})
                elif url.path == "/v1/chat" and op == "thread":
                    await request.fulfill(status=400, json={"error": "invalid operation"})
                elif url.path == "/v1/chat" and op == "send":
                    state["sends"].append(body)
                    await request.fulfill(json={"id": body["id"], "lane": body.get("lane", "instinct"),
                        "text": body.get("text", ""), "reply": "Synthetic reply", "state": "replied",
                        "media": [], "message_id": "synthetic-message", "reply_id": "synthetic-reply"})
                else:
                    await request.fulfill(status=400, json={"error": "unexpected synthetic request", "op": op})

            await page.route("**/v1/**", route)
            await page.goto(base)
            await page.get_by_role("button", name="Chat", exact=True).click()
            await page.get_by_role("tab", name="Instinct", exact=False).wait_for()
            await page.get_by_role("tab", name="Instinct", exact=False).click()
            box = page.locator("textarea.chat-composer__input")
            send = page.get_by_role("button", name="Send message")
            await box.fill("Existing thread message")
            await send.click()
            await page.get_by_text("Existing thread message", exact=True).wait_for()
            assert len(state["sends"]) == 1

            draft = "Preserve this unsent draft"
            await box.fill(draft)
            state["lane_mode"] = "fail"
            await page.get_by_role("button", name="Refresh destinations").click()
            banner = page.get_by_text(UNAVAILABLE, exact=True)
            await banner.wait_for()
            assert await page.get_by_text("Existing thread message", exact=True).count() == 1
            assert await box.input_value() == draft
            assert len(state["sends"]) == 1

            await page.get_by_role("button", name="Retry", exact=True).click()
            await banner.wait_for(state="detached")
            assert await box.input_value() == draft
            assert not await send.is_disabled()
            assert len(state["sends"]) == 1

            state["lane_mode"] = "hold-failure"
            state["held_started"] = asyncio.Event()
            state["held_release"] = asyncio.Event()
            state["held_done"] = asyncio.Event()
            await page.get_by_role("button", name="Refresh destinations").click()
            await state["held_started"].wait()
            async with page.expect_response(lambda response: response.url.endswith("/v1/chat") and
                    (response.request.post_data_json or {}).get("op") == "lanes" and response.status == 200):
                await page.get_by_role("button", name="Refresh destinations").click()
            state["held_release"].set()
            await state["held_done"].wait()
            await asyncio.sleep(0.1)
            assert await page.get_by_text(UNAVAILABLE, exact=True).count() == 0
            assert await box.input_value() == draft
            assert len(state["sends"]) == 1

            state["lane_mode"] = "fail"
            sends_before_cold_start = len(state["sends"])
            cold_context = await browser.new_context(service_workers="block")
            cold = await cold_context.new_page()
            cold.set_default_timeout(12000)
            await cold.route("**/v1/**", route)
            await cold.goto(base)
            await cold.get_by_role("button", name="Chat", exact=True).click()
            await cold.get_by_text(UNAVAILABLE, exact=True).wait_for()
            await cold.get_by_text("No destinations yet", exact=True).wait_for()
            assert await cold.get_by_role("tab", name="Instinct", exact=False).count() == 0
            await cold.get_by_role("button", name="Retry", exact=True).click()
            await cold.get_by_text(UNAVAILABLE, exact=True).wait_for(state="detached")
            await cold.get_by_role("tab", name="Instinct", exact=False).wait_for()
            assert len(state["sends"]) == sends_before_cold_start
            await cold_context.close()
            await browser.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(exercise(args.dist.resolve(strict=True)))
    print("PASS synthetic outage, draft retention, recovery and stale-response fence")


if __name__ == "__main__":
    main()
