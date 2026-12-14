"""Synthetic chat regression. All API requests are intercepted locally."""

import asyncio
import time

from playwright.async_api import async_playwright


async def run():
    async with async_playwright() as p:
        b = await p.chromium.launch(
            channel="chrome", headless=True, args=["--disable-gpu"]
        )
        page = await b.new_page(
            service_workers="block", viewport={"width": 1210, "height": 810}
        )
        page.set_default_timeout(12000)
        errors = []
        sent = {}
        starts = {}
        poll = {}
        timing = {}
        page.on("pageerror", lambda e: errors.append(str(e)[:90]))

        async def route(r):
            q = r.request.post_data_json
            op = q["op"]
            lane = q.get("lane")
            if op == "list":
                result = {"jobs": []}
            elif op == "reviews":
                result = {"cards": [], "history": [], "errors": []}
            elif op == "lanes":
                result = {
                    "lanes": [
                        {
                            "name": k,
                            "kind": "imessage" if k == "Instinct" else "https",
                            "id": k.lower(),
                            "online": k != "Linux",
                            "attachments": k == "Instinct",
                        }
                        for k in ["Instinct", "Mac", "Linux"]
                    ]
                }
            elif op == "send":
                assert lane == "instinct"
                assert q["id"] not in sent
                sent[q["id"]] = q
                starts[q["id"]] = time.monotonic()
                result = {**q, "state": "pending", "reply": None}
            elif op == "status":
                key = q["id"]
                original = sent[key]
                assert original["lane"] == lane
                poll[key] = poll.get(key, 0) + 1
                if original["text"] == "first" and poll[key] == 1:
                    await asyncio.sleep(0.7)
                    await r.fulfill(status=503, json={"error": "temporary"})
                    return
                await asyncio.sleep(0.08)
                result = {
                    "text": original["text"],
                    "lane": lane,
                    "id": key,
                    "reply": "Reply to " + (original["text"] or "fixture file"),
                    "state": "replied",
                }
                timing[original["text"]] = round(
                    1000 * (time.monotonic() - starts[key])
                )
            else:
                raise AssertionError(op)
            await r.fulfill(json=result)

        await page.route("**/v1/**", route)
        await page.goto("http://127.0.0.1:18799/")
        await page.get_by_text("Chat", exact=True).first.click()
        box = page.locator("textarea.chat-composer__input")
        await page.get_by_role("tab", name="Instinct").wait_for()
        for message in ["first", "second"]:
            await box.fill(message)
            await page.locator(".chat-composer__send").click()
        await page.get_by_text("Reply to second", exact=True).wait_for()
        assert not await page.get_by_text("Reply to first", exact=True).count()
        await page.get_by_text("Reply to first", exact=True).wait_for()
        await box.fill("draft-one")
        await page.get_by_role("tab", name="Mac").click()
        assert await box.input_value() == ""
        await box.fill("Mac draft")
        await page.get_by_role("tab", name="Linux").click()
        await box.fill("offline test")
        await page.locator(".chat-composer__send").click()
        await page.get_by_text("Cancel", exact=True).click()
        assert not await page.get_by_text("offline test", exact=True).count()
        await page.get_by_role("tab", name="Instinct").click()
        assert await box.input_value() == "draft-one"
        await box.fill("")
        await page.locator("input[type=file]").set_input_files(
            {"name": "proof.txt", "mimeType": "text/plain", "buffer": b"synthetic"}
        )
        await page.locator(".chat-upload__remove").click()
        await page.locator("input[type=file]").set_input_files(
            {"name": "proof.txt", "mimeType": "text/plain", "buffer": b"synthetic"}
        )
        await page.locator(".chat-composer__send").click()
        await page.get_by_text("Reply to fixture file", exact=True).wait_for()
        assert (
            len(sent) == 3
            and list(sent.values())[-1]["text"] == ""
            and list(sent.values())[-1]["attachment"]["kind"] == "file"
        )

        print(
            "Synthetic browser timing ms",
            timing,
            "send count",
            len(sent),
            "page errors",
            errors,
        )
        assert not errors
        await b.close()


asyncio.run(run())
