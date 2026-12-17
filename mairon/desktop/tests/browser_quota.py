"""Synthetic coverage for Dot quota rendering: fresh, stale, and missing values."""
import argparse
import asyncio
import sys

from playwright.async_api import async_playwright

parser = argparse.ArgumentParser()
parser.add_argument("--port", type=int, default=18124)
ARGS = parser.parse_args()
BASE = f"http://127.0.0.1:{ARGS.port}/"

LANES = [
    {"id": "dot-fresh", "name": "Fresh Dot", "kind": "dot", "online": True,
     "quota": 42, "quota_as_of": 1734000000, "last_read_at": 1734000000,
     "self_reported_status": None, "blocked_reason": None, "stale": False},
    {"id": "dot-stale", "name": "Stale Dot", "kind": "dot", "online": True,
     "quota": 17, "quota_as_of": 1733900000, "last_read_at": 1734000000,
     "self_reported_status": None, "blocked_reason": "probe failed", "stale": True},
    {"id": "dot-none", "name": "No Page Dot", "kind": "dot", "online": True,
     "quota": None, "quota_as_of": None, "last_read_at": 1734000000,
     "self_reported_status": "ok until Friday", "blocked_reason": "no readable quota page",
     "stale": False},
    {"id": "dot-never", "name": "Never Dot", "kind": "dot", "online": True,
     "quota": None, "quota_as_of": None, "last_read_at": None,
     "self_reported_status": None, "blocked_reason": None, "stale": None},
]


async def run():
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel="chrome", headless=True, args=["--disable-gpu"])
        page = await browser.new_page(service_workers="block", viewport={"width": 1280, "height": 900})
        page.set_default_timeout(12000)

        quota_calls = []
        async def route(request):
            body = request.request.post_data_json or {}
            if body.get("op") == "lanes":
                await request.fulfill(json={"lanes": [dict(lane, revision="fixture-" + lane["id"]) for lane in LANES]})
            elif body.get("op") == "quota_refresh":
                quota_calls.append(body)
                await request.fulfill(json={"quota": 41 - len(quota_calls), "quota_as_of": 1700000000, "stale": False})
            else:
                await request.fulfill(json={})

        await page.route("**/v1/chat", route)
        await page.goto(BASE, wait_until="load")
        await page.get_by_role("button", name="Chat", exact=True).click()

        fresh = await page.get_by_test_id("quota-dot-fresh").inner_text()
        stale = await page.get_by_test_id("quota-dot-stale").inner_text()
        none_ = await page.get_by_test_id("quota-dot-none").inner_text()
        never = await page.get_by_test_id("quota-dot-never").inner_text()
        assert not quota_calls, "listing lanes must not invoke quota probe"
        await page.get_by_test_id("quota-dot-fresh").click()
        await page.get_by_text("40% left", exact=False).wait_for()
        await page.get_by_role("button", name="Refresh quota", exact=True).click()
        await page.get_by_text("39% left", exact=False).wait_for()
        assert len(quota_calls) == 2, quota_calls
        assert all(call == {"op": "quota_refresh", "lane": "dot-fresh", "revision": "fixture-dot-fresh"}
                   for call in quota_calls), quota_calls
        await browser.close()

        failures = []
        if "42% left" not in fresh or "stale" in fresh:
            failures.append(f"fresh: {fresh!r}")
        if "17% left" not in stale or "stale" not in stale:
            failures.append(f"stale: {stale!r}")
        if "No quota page" not in none_ or "ok until Friday" not in none_:
            failures.append(f"none: {none_!r}")
        if "Quota unknown" not in never:
            failures.append(f"never: {never!r}")
        if failures:
            print("FAIL: " + "; ".join(failures))
            sys.exit(1)
        print(f"fresh={fresh!r} stale={stale!r} none={none_!r} never={never!r}")
        print("PASS")


asyncio.run(run())
