"""Rendered receipt-loss, pairing, chunk and keyboard checks. Loopback fixture only."""
import argparse
import asyncio
import json
import socket
import tempfile
import uuid

from playwright.async_api import Error, async_playwright


def make_id(n):
    return str(uuid.UUID(int=n))


def row(n, text, parent=None):
    return {"id": make_id(n), "accepted_at": n, "parent_id": make_id(parent) if parent else None,
            "parent_kind": "reply_id" if parent else None, "state": "accepted", "text": text,
            "answer": "Exact visible answer" if n == 1 else None}


async def enter(page, url=None):
    if url:
        await page.goto(url)
    await page.get_by_role("button", name="Chat", exact=True).click()
    await page.get_by_role("button", name="Mairon", exact=True).click()


async def pairing_case(browser, url, evidence=None):
    """Simulate a changed relay revision at the same URL, holding the old response."""
    page = await browser.new_page(service_workers="block", viewport={"width": 390, "height": 850})
    page.set_default_timeout(18000)
    current = "paired-A"
    hold = False
    old_started, release_old, old_finished = asyncio.Event(), asyncio.Event(), asyncio.Event()
    native_calls = []

    async def api(route):
        request = route.request
        path = request.url.split("?", 1)[0]
        if path.endswith("/v1/work"):
            await route.fulfill(json={"jobs": []})
            return
        if path.endswith("/v1/cmux"):
            await route.fulfill(json={"config_state": "unconfigured", "state": "unconfigured",
                                      "config_revision": 0, "observed_at": 0, "workspaces": []})
            return
        body = request.post_data_json or {}
        op = body.get("op")
        if op == "lanes":
            await route.fulfill(json={"lanes": [{"id": "instinct", "name": "Instinct", "kind": "imessage",
                "revision": current, "online": True, "app_history": True}]})
        elif op == "app_history":
            bound = body["revision"]
            waiting = hold and bound == "paired-A"
            if waiting:
                old_started.set()
                await release_old.wait()
            rows = ([row(1, "Old pairing parent"), row(2, "Deep child 1", 1), row(3, "Deep child 2", 2),
                     row(4, "Deep child 3", 3), row(5, "Deep child 4 " + "w" * 320, 4)] if bound == "paired-A"
                    else [row(7, "New pairing only")])
            if waiting: rows = [row(11, "Delayed old body must stay hidden")]
            try:
                await route.fulfill(json={"revision": bound, "snapshot": bound, "entries": rows, "next": None})
            except Error:
                if not waiting: raise  # Superseded fetch may already be aborted.
            finally:
                if waiting: old_finished.set()
        elif op in ("reviews", None):
            await route.fulfill(json={"cards": [], "jobs": []})
        elif op == "thread":
            await route.fulfill(status=400, json={"error": "invalid operation"})
        else:
            native_calls.append(op)
            await route.fulfill(status=400, json={"error": "unexpected fixture operation"})

    await page.route("**/v1/**", api)
    await enter(page, url)
    parent = page.get_by_test_id("app-history-turn").filter(has_text="Old pairing parent")
    await parent.wait_for()
    deep = page.get_by_test_id("app-history-turn").filter(has_text="Deep child 4")
    assert await deep.get_attribute("data-depth") == "3"
    assert await page.evaluate("document.documentElement.scrollWidth === document.documentElement.clientWidth")
    if evidence:
        await deep.scroll_into_view_if_needed()
        await page.screenshot(path=evidence)
    reply = parent.get_by_role("button", name="Reply to answer: Exact visible answer", exact=True)
    await reply.focus()
    await page.keyboard.press("Enter")
    editor = page.get_by_role("textbox", name="Write in Mairon")
    assert await editor.evaluate("node => node === document.activeElement")
    await editor.fill("Pair A unsent draft")
    assert await page.locator(".app-history__target").get_by_text("Exact visible answer", exact=True).count() == 1

    hold = True
    await page.get_by_role("button", name="Refresh Mairon history", exact=True).click()
    await asyncio.wait_for(old_started.wait(), timeout=8)
    current = "paired-B"
    await page.get_by_label("Refresh destinations", exact=True).click()
    await page.get_by_text("New pairing only", exact=False).wait_for()
    assert await editor.input_value() == ""
    release_old.set()
    await asyncio.wait_for(old_finished.wait(), timeout=8)
    assert await page.get_by_text("Delayed old body must stay hidden", exact=False).count() == 0
    assert await parent.count() == 0
    assert await page.get_by_text("New pairing only", exact=False).count() == 1
    assert not native_calls, native_calls

    # Renew the original scope at the same URL. History returns, but the old draft does not.
    hold = False
    current = "paired-A"
    await page.get_by_label("Refresh destinations", exact=True).click()
    await parent.wait_for()
    assert await editor.input_value() == ""
    remove = parent.get_by_role("button", name="Remove message: Old pairing parent", exact=True)
    await remove.focus()
    await page.keyboard.press("Enter")
    dialog = page.get_by_role("alertdialog", name="Remove from Mairon?")
    await dialog.wait_for()
    cancel = dialog.get_by_role("button", name="Cancel", exact=True)
    assert await cancel.evaluate("node => node === document.activeElement")
    await page.keyboard.press("Enter")
    await dialog.wait_for(state="detached")
    assert await parent.count() == 1 and not native_calls
    await page.close()
    print("Same URL: late old revision fenced, revision renewed without old draft; answer label, keyboard focus/Cancel, deep wrap passed.", flush=True)


async def read_payload(page, resource):
    return await page.evaluate("""async request => {
      const response = await fetch('/v1/chat', { method: 'POST', headers: {
        'Content-Type':'application/json', 'X-Mairon-Client':'desktop'}, body:JSON.stringify(request)});
      return {status: response.status, body: await response.json()};
    }""", resource)


async def assembly_case(browser, url, retired_id):
    """Hold an actual second chunk, delete through the actual loopback proxy on another client."""
    page = await browser.new_page(service_workers="block", viewport={"width": 390, "height": 850})
    control = await browser.new_page(service_workers="block")
    page.set_default_timeout(24000)
    await control.goto(url)
    for attempt in range(2):
        try:
            scope = await read_payload(control, {"op":"lanes"})
            break
        except Error:
            if attempt: raise
            await asyncio.sleep(0.4)
    assert scope["status"] == 200
    lane = next(x for x in scope["body"]["lanes"] if x["id"] == "instinct")
    blocked_chunk, release, conflict = asyncio.Event(), asyncio.Event(), asyncio.Event()
    trace = []

    async def pace(route):
        request = route.request.post_data_json or {}
        if request.get("op") != "app_history":
            await route.continue_(); return
        trace.append(request.get("cursor"))
        if len(trace) == 2:
            assert request.get("cursor")
            blocked_chunk.set()
            await release.wait()
            response = await route.fetch()
            assert response.status == 409
            await route.fulfill(response=response)
            conflict.set()
        else:
            await route.continue_()

    await page.route("**/v1/chat", pace)
    await enter(page, url)
    try:
        await asyncio.wait_for(blocked_chunk.wait(), timeout=20)
        assert await page.get_by_test_id("app-history-turn").count() == 0
        operation = {"op":"app_remove", "lane":"instinct", "revision":lane["revision"], "id":retired_id}
        result = await read_payload(control, operation)
        assert result["status"] == 200 and result["body"]["state"] == "removed"
        assert await page.get_by_test_id("app-history-turn").count() == 0
    finally:
        release.set()
    await asyncio.wait_for(conflict.wait(), timeout=15)
    await page.get_by_text("Message removed", exact=True).wait_for()
    assert await page.get_by_text("Must not appear after cancellation", exact=False).count() == 0
    assert await page.get_by_test_id("app-history-turn").count() > 60
    assert sum(value is None for value in trace) == 2
    await page.close(); await control.close()
    print("Actual proxy: delete during partial assembly yielded 409; no partial rows; one full retry showed marker.", flush=True)


async def receipt_case(context, url):
    page = await context.new_page()
    page.set_default_timeout(22000)
    await enter(page, url)
    await page.get_by_text("No saved Mairon messages yet.", exact=True).wait_for()
    lost, calls = None, 0
    async def lose_receipt(route):
        nonlocal lost, calls
        body = route.request.post_data_json or {}
        if body.get("op") != "app_send": await route.continue_(); return
        calls += 1
        response = await route.fetch()
        assert response.status == 200 and (await response.json())["state"] == "pending"
        lost = body["id"]
        await route.abort("connectionreset")
    await page.route("**/v1/chat", lose_receipt)
    text = "Synthetic receipt removed in transit"
    await page.get_by_role("textbox", name="Write in Mairon").fill(text)
    await page.get_by_role("button", name="Send in Mairon", exact=True).click()
    await page.get_by_text("Receipt uncertain. Check status; this message will not be resent.").wait_for()
    storage = await page.evaluate("Object.entries(localStorage)")
    raw = dict(storage)["mairon.desktop.app-history.pending.v1"]
    assert set(json.loads(raw)) == {"id", "revision"} and json.loads(raw)["id"] == lost and text not in str(storage)
    await page.close()
    return text, calls


async def recover_receipt(context, url, text):
    page = await context.new_page()
    page.set_default_timeout(22000)
    sends = []
    async def audit(route):
        payload = route.request.post_data_json or {}
        if payload.get("op") in ("app_send", "send"): sends.append(payload.get("op"))
        await route.continue_()
    await page.route("**/v1/chat", audit)
    await enter(page, url)
    await page.get_by_text("The relay confirmed receipt.", exact=True).wait_for()
    assert await page.get_by_test_id("app-history-turn").filter(has_text=text).count() == 1
    assert await page.get_by_role("textbox", name="Write in Mairon").input_value() == ""
    assert not await page.evaluate("localStorage.getItem('mairon.desktop.app-history.pending.v1')")
    assert not sends, sends
    await context.close()
    print("Dropped post-acceptance receipt: a new Chromium process reconciled the scoped ID without resending.", flush=True)


async def exercise(url, mode, retired, evidence):
    async with async_playwright() as pw:
        if mode == "receipt":
            # Shut down the actual browser process and reopen the same disposable disk profile.
            with tempfile.TemporaryDirectory(prefix="mairon-receipt-ephemeral-") as profile:
                options = {"channel":"chrome", "headless":True, "args":["--disable-gpu"],
                           "service_workers":"block", "viewport":{"width":390,"height":850}}
                context = await pw.chromium.launch_persistent_context(profile, **options)
                text, count = await receipt_case(context, url)
                assert count == 1
                await context.close()
                context = await pw.chromium.launch_persistent_context(profile, **options)
                await recover_receipt(context, url, text)
        else:
            browser = await pw.chromium.launch(channel="chrome", headless=True, args=["--disable-gpu"])
            if mode == "pairing": await pairing_case(browser, url, evidence)
            else: await assembly_case(browser, url, retired)
            await browser.close()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("port", type=int)
    p.add_argument("mode", choices=("pairing", "assembly", "receipt"))
    p.add_argument("--retired")
    p.add_argument("--evidence")
    a = p.parse_args()
    if not 1024 < a.port < 65536 or (a.mode == "assembly" and not a.retired): p.error("Expected a local fixture port and target")
    print(f"Host {socket.gethostname()} running {a.mode} against loopback", flush=True)
    asyncio.run(exercise(f"http://127.0.0.1:{a.port}/", a.mode, a.retired, a.evidence))


if __name__ == "__main__":
    main()
