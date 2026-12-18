"""Loopback-only regression: typing must not format the mounted transcript again."""

import asyncio
import os
from urllib.parse import urlsplit

from playwright.async_api import async_playwright, expect


async def main():
    base = os.environ["MAIRON_TEST_BASE"]
    origin = urlsplit(base)
    assert origin.hostname in {"localhost", "127.0.0.1", "::1"}
    async with async_playwright() as tool:
        browser = await tool.chromium.launch(channel="chrome", args=["--disable-gpu"])
        page = await browser.new_page(service_workers="block")
        page.set_default_timeout(5000)
        blocked_effects = []

        async def fixture(route):
            u = urlsplit(route.request.url)
            if (u.scheme, u.netloc) != (origin.scheme, origin.netloc):
                await route.abort()
            elif not u.path.startswith("/v1/"):
                await route.continue_()
            else:
                op = (route.request.post_data_json or {}).get("op")
                if op == "lanes":
                    await route.fulfill(json={"lanes": [{"id": "instinct", "name": "Fixture",
                                                         "kind": "imessage", "online": True}]})
                elif op == "thread":
                    await route.fulfill(status=400, json={"error": "invalid operation"})
                else:
                    if op in {"send", "app_send"}:
                        blocked_effects.append(op)
                    await route.fulfill(json={"jobs": []})

        await page.route("**/*", fixture)
        await page.add_init_script("""(() => {
            const initial = Array.from({length: 300}, (_, i) => ({
                lane: 'instinct', id: 'fixture-' + i, text: 'Synthetic prompt ' + i,
                reply: 'Synthetic reply ' + i, state: 'replied', createdAt: 1710000000000 + i * 1000
            }));
            localStorage.setItem('mairon.desktop.chat.v1', JSON.stringify({instinct: initial}));
            window.transcriptTimes = 0;
            Intl.DateTimeFormat = new Proxy(Intl.DateTimeFormat, {
                construct(original, args, target) {
                    if (args[1]?.hour === 'numeric' && args[1]?.minute === '2-digit') window.transcriptTimes++;
                    return Reflect.construct(original, args, target);
                }
            });
        })()""")
        try:
            await page.goto(base)
            await expect(page.locator(".chat-exchange")).to_have_count(300)
            assert await page.evaluate("window.transcriptTimes >= 300"), "render counter did not observe the history"
            box = page.locator("textarea.chat-composer__input")
            await expect(box).to_have_attribute("placeholder", "Message Fixture…")
            await box.click()
            await box.evaluate("el => { window.typingBox = el; window.transcriptTimes = 0; }")
            await page.keyboard.type("abcdefgh")
            await box.evaluate("el => el.setSelectionRange(4, 4)")
            await page.keyboard.press("Z")
            await expect(box).to_have_value("abcdZefgh")
            assert await box.evaluate("el => el === window.typingBox && el === document.activeElement && el.selectionStart === 5")
            await page.wait_for_function("""JSON.parse(localStorage.getItem('mairon.desktop.composer.v1')).drafts.instinct.text === 'abcdZefgh'""")
            renders = await page.evaluate("window.transcriptTimes")
            assert renders == 0, f"typing reformatted {renders} transcript timestamps"
            assert not blocked_effects
            print("PASS: 300 rendered turns, text/caret/focus and persistence verified, no transcript reformat or send")
        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
