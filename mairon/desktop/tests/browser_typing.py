"""RED/GREEN per-keystroke typing cost for desktop chat at realistic history size.

Types 24 characters into the composer with a 1000-turn seeded history and
asserts the per-keystroke main-thread processing stays bounded (the message
list must not be re-rendered per keystroke). Every /v1 request is intercepted.
"""
import argparse
import asyncio
import json
import sys

from playwright.async_api import async_playwright

parser = argparse.ArgumentParser()
parser.add_argument("--port", type=int, default=18798)
ARGS = parser.parse_args()
BASE = f"http://127.0.0.1:{ARGS.port}/"

TURNS = 1000
CHARS = "abcdefghijklmnopqrstuvwx"
TOTAL_PROC_BUDGET_MS = 300
SINGLE_PROC_BUDGET_MS = 25


def seeded_history():
    base = 1734000000000
    return {
        "instinct": [
            {
                "id": f"t{i:04d}",
                "lane": "instinct",
                "text": f"user message {i} " + "lorem ipsum dolor sit amet " * 6,
                "reply": f"assistant reply {i} " + "consectetur adipiscing elit " * 8,
                "state": "replied",
                "createdAt": base + i * 60000,
            }
            for i in range(TURNS)
        ]
    }


async def run():
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            channel="chrome", headless=True, args=["--disable-gpu"]
        )
        page = await browser.new_page(
            service_workers="block", viewport={"width": 1280, "height": 900}
        )
        page.set_default_timeout(15000)

        async def route(request):
            body = request.request.post_data_json or {}
            if body.get("op") == "lanes":
                await request.fulfill(json={"lanes": [
                    {"id": "instinct", "name": "Instinct", "kind": "instinct", "online": True}
                ]})
            else:
                await request.fulfill(json={})

        await page.route("**/v1/chat", route)
        await page.goto(BASE, wait_until="load")
        await page.evaluate(
            "(h) => localStorage.setItem('mairon.desktop.chat.v1', JSON.stringify(h))",
            seeded_history(),
        )
        await page.reload(wait_until="load")
        await page.get_by_role("button", name="Chat", exact=True).click()
        composer = page.locator("textarea.chat-composer__input")
        await composer.wait_for(state="visible")
        rendered = await page.locator(".chat-exchange").count()
        assert rendered > TURNS // 2, f"expected seeded history to render, saw {rendered}"

        await page.evaluate(
            """() => {
              window.__events = [];
              new PerformanceObserver((list) => {
                for (const e of list.getEntries()) {
                  window.__events.push({name: e.name,
                    proc: Math.round((e.processingEnd - e.processingStart) * 100) / 100});
                }
              }).observe({type: 'event', durationThreshold: 1});
            }"""
        )
        await composer.click()
        await page.keyboard.type(CHARS, delay=0)
        await page.wait_for_function(
            "(n) => document.querySelector('textarea.chat-composer__input').value.length >= n",
            arg=len(CHARS),
        )
        await page.wait_for_timeout(400)
        events = await page.evaluate("window.__events")
        await browser.close()

        keypress = [e["proc"] for e in events if e["name"] == "keypress"]
        total = round(sum(keypress), 1)
        worst = max(keypress) if keypress else 0
        print(f"typed {len(keypress)} keypress events over {TURNS} seeded turns")
        print(f"total keypress processing: {total} ms (budget {TOTAL_PROC_BUDGET_MS})")
        print(f"worst single keystroke: {worst} ms (budget {SINGLE_PROC_BUDGET_MS})")
        print("per-event processing ms:", keypress)
        failures = []
        if len(keypress) < len(CHARS):
            failures.append(f"only {len(keypress)} of {len(CHARS)} keypress events observed")
        if total > TOTAL_PROC_BUDGET_MS:
            failures.append(f"total processing {total} ms exceeds {TOTAL_PROC_BUDGET_MS} ms")
        if worst > SINGLE_PROC_BUDGET_MS:
            failures.append(f"worst keystroke {worst} ms exceeds {SINGLE_PROC_BUDGET_MS} ms")
        if failures:
            print("FAIL: " + "; ".join(failures))
            sys.exit(1)
        print("PASS")


asyncio.run(run())
