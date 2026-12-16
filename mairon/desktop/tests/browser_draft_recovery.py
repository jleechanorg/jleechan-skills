"""Desktop crash-window and storage-failure coverage using only a loopback fixture."""

import asyncio
import os
import re
from urllib.parse import urlsplit

from playwright.async_api import async_playwright, expect


async def main():
    base = os.environ.get("MAIRON_TEST_BASE", "http://127.0.0.1:18799/")
    origin = urlsplit(base).netloc
    assert urlsplit(base).hostname in {"localhost", "127.0.0.1", "::1"}
    draft = "Identical draft in two lanes"
    sends, unexpected, errors = [], [], []

    async def route(request):
        url = urlsplit(request.request.url)
        if url.scheme != urlsplit(base).scheme or url.netloc != origin:
            unexpected.append("external request")
            return await request.abort()
        if not url.path.startswith("/v1/"):
            return await request.continue_()
        if url.path == "/v1/cmux" and request.request.method == "GET":
            return await request.fulfill(json={
                "config_state": "unconfigured", "state": "unconfigured",
                "config_revision": 0, "observed_at": 100, "workspaces": [],
            })
        payload = request.request.post_data_json or {}
        op = payload.get("op")
        if url.path == "/v1/work" and op == "list":
            return await request.fulfill(json={"jobs": []})
        if url.path == "/v1/chat":
            if op == "reviews":
                return await request.fulfill(json={"cards": [], "history": [], "errors": []})
            if op == "thread" and payload.get("lane") == "instinct":
                return await request.fulfill(status=400, json={"error": "invalid operation"})
            if op == "lanes":
                return await request.fulfill(json={"lanes": [
                    {"id": "fixture-" + s.lower(), "name": "Fixture " + s,
                     "kind": "https", "online": True, "attachments": True,
                     "threaded_replies": True}
                    for s in ("A", "B")
                ]})
            if op == "send":
                sends.append(payload)
                return await request.fulfill(json={
                    "id": payload["id"], "lane": payload["lane"], "text": payload["text"],
                    "state": "replied", "reply": "Synthetic relay accepted A", "media": [],
                })
        unexpected.append((url.path, op))
        await request.fulfill(status=400, json={"error": "unexpected fixture operation"})

    async with async_playwright() as playwright:
        executable = os.environ.get("MAIRON_TEST_CHROMIUM")
        browser = await playwright.chromium.launch(
            **({"executable_path": executable} if executable else {"channel": "chrome"}),
            args=["--disable-gpu"],
        )
        try:
            page = await browser.new_page(service_workers="block")
            page.set_default_timeout(5000)
            page.on("pageerror", lambda error: errors.append(str(error)))
            await page.route("**/*", route)
            await page.add_init_script("""(() => {
                const save = Storage.prototype.setItem;
                window.composerClearFailures = 0;
                Storage.prototype.setItem = function(key, value) {
                    if (key === "mairon.desktop.chat.v1" && window.rejectTurnWrites) {
                        throw new DOMException("fixture turn write failure", "QuotaExceededError");
                    }
                    if (key === "mairon.desktop.composer.v1") {
                        if (window.rejectComposerWrites) throw new DOMException("fixture write failure", "QuotaExceededError");
                        const oldA = JSON.parse(this.getItem(key) || "{}").drafts?.["fixture-a"]?.text;
                        const nextA = JSON.parse(value).drafts?.["fixture-a"]?.text;
                        if (window.rejectComposerClear && oldA && !nextA) {
                            window.composerClearFailures++;
                            throw new DOMException("fixture clear failure", "QuotaExceededError");
                        }
                    }
                    return save.call(this, key, value);
                };
            })();""")
            await page.goto(base)
            chat = page.get_by_role("button", name="Chat", exact=True)
            await chat.click()
            a, b = [page.get_by_role("tab", name=re.compile("^Fixture " + s)) for s in ("A", "B")]
            box = page.locator("textarea.chat-composer__input")
            send = page.locator(".chat-composer__send")
            for tab in (b, a):
                await tab.click()
                await box.fill(draft)
            await page.wait_for_function("""text => {
                const drafts = JSON.parse(localStorage.getItem("mairon.desktop.composer.v1") || "{}").drafts || {};
                return drafts["fixture-a"]?.text === text && drafts["fixture-b"]?.text === text;
            }""", arg=draft)

            await page.evaluate("window.rejectComposerClear = true")
            await send.click()
            await expect(page.get_by_text("Synthetic relay accepted A", exact=True)).to_be_visible()
            await page.wait_for_function("window.composerClearFailures > 0")
            assert len(sends) == 1 and sends[0]["lane"] == "fixture-a", sends

            await page.reload()
            await chat.click()
            await a.click()
            await expect(box).to_have_value("", timeout=2000)
            await expect(page.get_by_text("Synthetic relay accepted A", exact=True)).to_be_visible()
            await b.click()
            await expect(box).to_have_value(draft)
            await expect(page.locator(".chat-quote, .chat-upload-list")).to_have_count(0)
            assert len(sends) == 1, sends

            await page.evaluate("window.rejectComposerWrites = true")
            unsaved = "Keep this visible despite storage failure"
            await box.fill(unsaved)
            await expect(page.get_by_text(re.compile("Draft could not be saved"))).to_be_visible()
            await expect(box).to_have_value(unsaved)
            await send.click()
            await expect(box).to_have_value(unsaved)
            await expect(page.get_by_text("Couldn’t save the draft. Nothing was sent.", exact=True)).to_be_visible()
            assert len(sends) == 1, sends

            # If the marker was written but there is no durable turn, the draft
            # was never transferred and must be recoverable after a reload.
            await page.evaluate("() => { window.rejectComposerWrites = false; window.rejectTurnWrites = true; }")
            stranded = "Draft without a durable turn"
            await box.fill(stranded)
            await expect(page.get_by_text(re.compile("Draft could not be saved"))).to_have_count(0)
            await send.click()
            await expect(page.get_by_text("Couldn’t save the draft. Nothing was sent.", exact=True)).to_be_visible()
            await page.wait_for_function("""() => Boolean(JSON.parse(
                localStorage.getItem("mairon.desktop.composer.v1")).drafts["fixture-b"].sendingTurnId)""")
            await page.reload()
            await chat.click()
            await b.click()
            await expect(box).to_have_value(stranded)
            await expect(page.locator(".chat-quote, .chat-upload-list")).to_have_count(0)
            assert len(sends) == 1 and not unexpected and not errors, (sends, unexpected, errors)
        finally:
            await browser.close()
    print("PASS: accepted A did not reappear, same-text B restored alone, and write failure kept text with no send.")


if __name__ == "__main__":
    asyncio.run(main())
