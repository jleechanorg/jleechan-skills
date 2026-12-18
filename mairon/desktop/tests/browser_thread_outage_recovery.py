"""Desktop Messages thread-only loss and HTTP-200 stale-page fixtures.

Run against a local desktop build / Vite preview; every API call is intercepted.
Default case is the transport-outage (HTTP 503) control. --stale-envelope covers an
HTTP 200 page with stale:true: the client must keep the last verified time and
cursor, show the stale banner, retry the same cursor, and recover on the next fresh
page. That mode is RED on fa763ff2 and GREEN with the stale-page fix. --shots DIR
saves banner and recovery screenshots. Neither scenario tests a live relay.
"""

import argparse
import asyncio
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import async_playwright

FIRST = "v3:41:0a1b"
NEXT = "v3:42:0a1b"
RECOVERED_AT = 1765739020000  # server_time of the fresh page that ends the outage


def row(guid, ts, text):
    return {"guid": guid, "ts": ts, "from_me": False, "text": text, "reply_to": None,
            "reactions": [], "attachments": [], "edited": False, "retracted": False,
            "origin": "external", "turn": None}


def thread_page(items, cursor, *, stale=False, server_time=1765739000000):
    return {"items": items, "next_after": cursor, "prev_before": None, "has_earlier": False,
            "has_more": False, "epoch": "fixture-thread-outage", "server_time": server_time,
            "stale": stale, "reset": False}


async def exercise(base, stale_envelope=False, shots=None):
    location = urlsplit(base)
    if location.scheme != "http" or location.hostname not in ("127.0.0.1", "localhost"):
        raise ValueError("This test accepts only a loopback desktop URL")
    statuses = []
    calls = []
    writes = []
    errors = []
    cut = asyncio.Event()
    resume = asyncio.Event()
    ending = asyncio.Event()
    processing_finished = asyncio.Event()
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="chrome", args=["--disable-gpu"])
        page = await browser.new_page(service_workers="block")
        page.set_default_timeout(8000)
        page.on("pageerror", lambda error: errors.append(str(error)))

        async def intercept(route):
            url = urlsplit(route.request.url)
            if (url.scheme, url.netloc) != (location.scheme, location.netloc):
                await route.abort()
                return
            if not url.path.startswith("/v1/"):
                await route.continue_()
                return
            body = route.request.post_data_json or {}
            op = body.get("op")
            if url.path == "/v1/cmux":
                await route.fulfill(json={"config_state": "unconfigured", "state": "unconfigured", "workspaces": []})
            elif url.path == "/v1/work" and op == "list":
                await route.fulfill(json={"jobs": []})
            elif op == "lanes":
                await route.fulfill(json={"lanes": [{"id": "instinct", "name": "Instinct", "kind": "imessage", "online": True}]})
            elif op == "reviews":
                await route.fulfill(json={"cards": [], "history": [], "errors": []})
            elif op == "thread":
                calls.append(body)
                if len(calls) == 1:
                    statuses.append(200)
                    await route.fulfill(json=thread_page([row("old", 1765739000000, "Cached before outage")], FIRST))
                elif len(calls) == 2:
                    await cut.wait()
                    if stale_envelope:
                        statuses.append(200)
                        await route.fulfill(json=thread_page([], FIRST, stale=True, server_time=1765739010000))
                    else:
                        statuses.append(503)
                        await route.fulfill(status=503, json={"error": "synthetic thread outage"})
                elif len(calls) == 3:
                    processing_finished.set()
                    await resume.wait()
                    statuses.append(200)
                    await route.fulfill(json=thread_page([row("recovered", 1765739001000, "New after outage")], NEXT,
                                                          server_time=RECOVERED_AT))
                else:
                    await ending.wait()
                    await route.abort()
            elif op in {"status", "recent", "history", "backlog", "app_history"}:
                await route.fulfill(json={"turns": [], "items": [], "status": "unknown"})
            else:
                writes.append((url.path, op))
                await route.fulfill(status=400, json={"error": "unexpected fixture operation"})

        await page.route("**/*", intercept)
        try:
            await page.goto(base)
            await page.get_by_role("button", name="Chat", exact=True).click()
            cached = page.get_by_text("Cached before outage", exact=True)
            await cached.wait_for()
            draft = page.locator("textarea.chat-composer__input")
            await draft.fill("Unsent draft during outage")
            cut.set()
            stale = page.get_by_text("Showing the saved conversation as of", exact=False)
            if stale_envelope:
                await asyncio.wait_for(processing_finished.wait(), timeout=8)
                snapshot = await page.evaluate("JSON.parse(localStorage.getItem('mairon.desktop.thread.v1'))")
                assert snapshot["after"] == FIRST, snapshot
                assert await cached.count() == 1
                assert await stale.is_visible() and snapshot["syncedAt"] == 1765739000000, (
                    f"HTTP 200 stale:true was presented as fresh; stale banner visible={await stale.is_visible()}, "
                    f"last verified timestamp={snapshot['syncedAt']} (expected 1765739000000)"
                )
            else:
                await stale.wait_for()
            if shots:
                await page.screenshot(path=str(Path(shots) / ("stale-200-banner.png" if stale_envelope else "outage-503-banner.png")))
            assert await cached.count() == 1
            assert await draft.input_value() == "Unsent draft during outage"
            assert not writes, writes
            resume.set()
            await page.get_by_text("New after outage", exact=True).wait_for()
            await stale.wait_for(state="hidden")
            recovered = await page.evaluate("JSON.parse(localStorage.getItem('mairon.desktop.thread.v1'))")
            assert recovered["after"] == NEXT, recovered
            assert recovered["syncedAt"] == RECOVERED_AT, recovered
            if shots:
                await page.screenshot(path=str(Path(shots) / ("stale-200-recovered.png" if stale_envelope else "outage-503-recovered.png")))
            assert await cached.count() == 1
            assert await draft.input_value() == "Unsent draft during outage"
            assert [call.get("after") for call in calls[:3]] == [None, FIRST, FIRST], calls
            assert statuses == ([200, 200, 200] if stale_envelope else [200, 503, 200]), statuses
            assert not writes and not errors, (writes, errors)
            print(f"PASS desktop Messages thread statuses={statuses}; cursor reused {FIRST}; cached row once; draft kept; zero writes")
        finally:
            cut.set()
            resume.set()
            ending.set()
            await browser.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--base", default="http://127.0.0.1:18799/")
    cli.add_argument("--stale-envelope", action="store_true")
    cli.add_argument("--shots", help="directory for banner and recovery screenshots")
    args = cli.parse_args()
    if args.shots:
        Path(args.shots).mkdir(parents=True, exist_ok=True)
    asyncio.run(exercise(args.base, args.stale_envelope, args.shots))
