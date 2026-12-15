"""Fresh browser on the second host, connected only via its own loopback port."""
import asyncio
import base64
import json
import sys
from playwright.async_api import async_playwright


async def read(port, mode):
    async with async_playwright() as pw:
        b = await pw.chromium.launch(channel="chrome", headless=True, args=["--disable-gpu"])
        p = await b.new_page(service_workers="block", viewport={"width": 520, "height": 900})
        p.set_default_timeout(24000)
        await p.goto(f"http://127.0.0.1:{port}/")
        await p.get_by_role("button", name="Chat", exact=True).click()
        await p.get_by_role("button", name="Mairon", exact=True).click()
        child = p.get_by_test_id("app-history-turn").filter(has_text="Synthetic child remains")
        await child.wait_for()
        assert await child.get_attribute("data-depth") == "1"
        assert await child.get_by_text("Reply to your message", exact=True).count() == 1
        if mode == "before":
            assert await p.get_by_text("Synthetic parent to remove", exact=False).count() > 0
        else:
            assert await p.get_by_text("Synthetic parent to remove", exact=False).count() == 0
            await p.get_by_text("Message removed", exact=True).first.wait_for()
        shots = None
        if mode in ("before", "after"):
            shots = base64.b64encode(await p.screenshot()).decode()
        if mode == "large":
            end = p.get_by_test_id("app-history-turn").filter(has_text="Bulk final entry")
            await end.wait_for(state="attached")
            assert await p.get_by_test_id("app-history-turn").count() >= 102
        if mode == "large-after":
            assert await p.get_by_test_id("app-history-turn").filter(has_text="Bulk final entry").count() == 0
            assert await p.get_by_text("Message removed", exact=True).count() == 2
        store = await p.evaluate("JSON.stringify(localStorage)")
        assert "Synthetic parent to remove" not in store and "Synthetic child remains" not in store
        await b.close()
        print(json.dumps({"mode": mode, "image": shots}), flush=True)


if __name__ == "__main__":
    asyncio.run(read(int(sys.argv[1]), sys.argv[2]))
