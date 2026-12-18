"""Desktop Chat: stranded queued attachments when the destination changes, with no send at all.

Companion to browser_attachment_recovery.py, which covers the one explicit mock send. Here
every step must send nothing: the fixture records any write before it could leave and
expects none.

Covered: a retry confirmation withdrawn when the destination revision changes before it
is confirmed; Retry staying disabled, even when pressed repeatedly, on a changed binding;
Restore to composer refused on a changed binding; a draft restored before the change
refused at Send with a readable reason; the message kept with its text when another lane
is opened and closed; Remove surviving a reopen.

Preflight (exit 1): the profile is checked fresh on a blank same-origin page before the app
loads, and both reopened messages must show text and placeholder with no request.
On the unchanged base this exits 2 at the first recovery observation (no recovery offered).

    python3 mairon/desktop/tests/browser_attachment_recovery_edges.py --base http://127.0.0.1:18799/
    MAIRON_TEST_CHROMIUM=/path/to/chromium overrides the installed Chrome channel.
"""

import argparse
import asyncio
import base64
import json
import os
import re
import sys
import time
from urllib.parse import urlsplit

from playwright.async_api import async_playwright

EPOCH = "d7" * 32
NOW = int(time.time() * 1000)
SEED_PATH = "/__fixture_blank__"
RETRY_TEXT = "Queued draft to reattach and retry"
RETRY_NAME = "synthetic-retry.txt"
REMOVE_TEXT = "Queued draft to remove"
REMOVE_NAME = "synthetic-remove.txt"
RESTORE_TEXT = "Queued draft to restore to the composer"
RESTORE_NAME = "synthetic-restore.txt"
NEWER_DRAFT = "A newer draft typed after reopening"
REPLACEMENT_NAME = RETRY_NAME
REPLACEMENT_BYTES = b"synthetic bytes that will not survive reopening\n"
COMPOSER_INPUT = "Choose a photo, video or file"
RECOVERY_INPUT = "Choose replacement files for this message"
MOCK_NOT_SENT = "Fixture mock: not sent"
REVISION = "rev-mac-1"
SAFE_READS = {"recent", "history", "backlog", "app_history", "status"}


def lanes(online, revision):
    return [
        {"id": "instinct", "name": "Instinct", "kind": "imessage", "online": True, "attachments": True,
         "multiple_attachments": False, "attachment_kinds": ["image", "video", "file"], "threaded_replies": False},
        {"id": "mac", "name": "Mac", "kind": "https", "online": online, "attachments": True,
         "multiple_attachments": False, "attachment_kinds": ["image", "video", "file"], "threaded_replies": False,
         "revision": revision},
    ]


def empty_page(after):
    return {"items": [], "next_after": after, "prev_before": None, "has_earlier": False, "has_more": False,
            "stale": False, "reset": False, "epoch": EPOCH, "server_time": NOW}


PROBE = """([text]) => {
  const exchange = [...document.querySelectorAll('.chat-exchange')]
    .find((node) => node.querySelector('.chat-message__text')?.textContent === text);
  if (!exchange) return {present: false};
  const state = exchange.querySelector('.chat-state');
  const panel = exchange.querySelector('[data-testid=attachment-recovery]');
  const clean = (value) => value ? value.replace(/\\s+/g, ' ').trim() : null;
  return {
    present: true,
    placeholders: [...exchange.querySelectorAll('.chat-message__attachment')]
      .map((node) => clean(node.textContent)),
    state: state ? state.textContent : null,
    recovery: !!panel,
    status: clean(panel?.querySelector('.chat-recovery__status')?.textContent),
    notice: clean(panel?.querySelector('.chat-recovery__notice')?.textContent) || null,
    focused: document.activeElement && panel?.contains(document.activeElement)
      ? document.activeElement.textContent.trim() : null,
    buttons: panel ? [...panel.querySelectorAll('button')]
      .map((node) => node.textContent.trim() + (node.disabled ? ' (disabled)' : '')) : [],
  };
}"""


class Preflight(Exception):
    pass


async def exercise(base):
    location = urlsplit(base)
    if location.scheme != "http" or location.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("This test accepts only a loopback desktop URL")
    writes, external, errors, observations = [], [], [], []
    mac = {"online": False, "revision": REVISION}
    ending = asyncio.Event()

    async def intercept(route):
        url = urlsplit(route.request.url)
        if (url.scheme, url.netloc) != (location.scheme, location.netloc):
            external.append(route.request.url)
            return await route.abort()
        if url.path == SEED_PATH:
            return await route.fulfill(content_type="text/html", body="<!doctype html><title>blank</title>")
        if not url.path.startswith("/v1/"):
            return await route.continue_()
        body = route.request.post_data_json or {}
        op = body.get("op")
        try:
            if url.path == "/v1/cmux":
                return await route.fulfill(json={"config_state": "unconfigured", "state": "unconfigured", "workspaces": []})
            if url.path == "/v1/work" and op == "list":
                return await route.fulfill(json={"jobs": []})
            if url.path == "/v1/chat" and op == "lanes":
                return await route.fulfill(json={"lanes": lanes(mac["online"], mac["revision"])})
            if url.path == "/v1/chat" and op == "reviews":
                return await route.fulfill(json={"cards": [], "history": [], "errors": []})
            if url.path == "/v1/chat" and op == "thread":
                if body.get("wait_ms"):
                    try:
                        await asyncio.wait_for(ending.wait(), timeout=1)
                        return await route.abort()
                    except asyncio.TimeoutError:
                        pass
                return await route.fulfill(json=empty_page(body.get("after") or "v3:1:0a"))
            if url.path == "/v1/chat" and op in SAFE_READS:
                return await route.fulfill(json={"turns": [], "items": [], "status": "unknown"})
            # Recorded before any reply: nothing below reaches a network or a relay.
            writes.append({"path": url.path, "op": op, "lane": body.get("lane"), "id": body.get("id"),
                           "revision": body.get("revision"), "text": body.get("text")})
            return await route.fulfill(status=409, json={"error": MOCK_NOT_SENT, "not_sent": True,
                                                         "id": body.get("id"), "lane": body.get("lane")})
        except Exception as error:
            if not ending.is_set() and "closed" not in str(error).lower():
                errors.append("fixture route: %s" % error)

    async def settle(page):
        await page.evaluate("() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)))")

    async def probe(page, text):
        await settle(page)
        actual = await page.evaluate(PROBE, [text])
        actual["writes"] = len(writes)
        return actual

    async def observe(page, step, text, **expected):
        actual = await probe(page, text)
        mismatched = {key: {"expected": value, "actual": actual.get(key)}
                      for key, value in expected.items() if actual.get(key) != value}
        observations.append({"step": step, "expected": expected, "actual": actual, "match": not mismatched})
        print(("OK       " if not mismatched else "MISMATCH ") + step + " " + json.dumps(actual), flush=True)
        return not mismatched

    def record(step, expected, actual):
        observations.append({"step": step, "expected": expected, "actual": actual, "match": expected == actual})
        print(("OK       " if expected == actual else "MISMATCH ") + step + " " + json.dumps(actual), flush=True)

    async def open_mac(context, fresh=False):
        page = await context.new_page()
        page.set_default_timeout(10000)
        page.on("pageerror", lambda error: errors.append(str(error)))
        if fresh:
            await page.goto(base.rstrip("/") + SEED_PATH)
            stored = await page.evaluate("() => localStorage.length")
            if stored != 0:
                raise Preflight("profile was not fresh: %d local storage keys before the app loaded" % stored)
        await page.goto(base)
        await page.get_by_role("button", name="Chat", exact=True).click()
        await page.get_by_role("tab", name=re.compile("^Mac")).click()
        await page.locator("textarea.chat-composer__input").wait_for()
        return page

    async def queue(page, name, text):
        await page.get_by_label(COMPOSER_INPUT, exact=True).set_input_files(
            {"name": name, "mimeType": "text/plain", "buffer": b"synthetic bytes that will not survive reopening\n"})
        await page.locator(".chat-upload").wait_for()
        await page.locator("textarea.chat-composer__input").fill(text)
        await page.locator(".chat-composer__send").click()
        await page.locator(".chat-exchange").get_by_text(text, exact=True).wait_for()

    async def refresh(page):
        await page.get_by_role("button", name="Refresh destinations").click()
        await page.wait_for_timeout(500)

    def finish():
        mismatches = [item["step"] for item in observations if not item["match"]]
        print("RESULT %s: %d observations, %d mismatches %s; writes attempted %d (none expected)" % (
            "PASS" if not mismatches else "RECORDED-MISMATCH", len(observations), len(mismatches), mismatches,
            len(writes)), flush=True)
        print("OBSERVATIONS " + json.dumps(observations), flush=True)
        return 0 if not mismatches else 2

    async with async_playwright() as pw:
        executable = os.environ.get("MAIRON_TEST_CHROMIUM")
        browser = await pw.chromium.launch(
            **({"executable_path": executable} if executable else {"channel": "chrome"}), args=["--disable-gpu"])
        context = await browser.new_context(service_workers="block", viewport={"width": 1280, "height": 900})
        try:
            await context.route("**/*", intercept)

            # Preflight: fresh profile, Mac offline at rev-mac-1, two messages queued, then reopened.
            page = await open_mac(context, fresh=True)
            await queue(page, RETRY_NAME, RETRY_TEXT)
            await queue(page, RESTORE_NAME, RESTORE_TEXT)
            await page.close()
            page = await open_mac(context)
            for text, name in ((RETRY_TEXT, RETRY_NAME), (RESTORE_TEXT, RESTORE_NAME)):
                await page.locator(".chat-exchange").get_by_text(text, exact=True).wait_for()
                seen = await probe(page, text)
                if not seen.get("present") or seen.get("placeholders") != [name] or writes:
                    raise Preflight("reopened message was not restored as queued: %s" % json.dumps(seen))
            print("OK       preflight: fresh profile, both messages reopened with text and placeholder, 0 writes",
                  flush=True)

            if not await observe(page, "stranded message offers recovery", RETRY_TEXT, state="Queued",
                                 recovery=True, buttons=["Reattach", "Review and send (disabled)", "Restore to composer",
                                                         "Remove"], writes=0):
                return finish()
            retry = page.locator(".chat-exchange").filter(has_text=RETRY_TEXT)
            restore = page.locator(".chat-exchange").filter(has_text=RESTORE_TEXT)
            composer = page.locator("textarea.chat-composer__input")

            # 1. Restore one message while the binding is still rev-mac-1 (Mac offline).
            await restore.get_by_role("button", name="Restore to composer").click()
            await observe(page, "restored before the change", RESTORE_TEXT, present=False, writes=0)
            record("composer holds the restored text", RESTORE_TEXT, await composer.input_value())

            # 2. Reattach the other one, bring Mac online at the same revision and ask to retry.
            await retry.get_by_label(RECOVERY_INPUT).set_input_files(
                {"name": REPLACEMENT_NAME, "mimeType": "text/plain", "buffer": REPLACEMENT_BYTES})
            mac["online"] = True
            await refresh(page)
            await retry.get_by_role("button", name="Review and send", exact=True).click()
            await observe(page, "confirmation offered", RETRY_TEXT, state="Queued",
                          buttons=["Send to Mac", "Keep it here"], writes=0)

            # 3. The destination revision changes before the confirmation is pressed: it is withdrawn.
            mac["revision"] = "rev-mac-2"
            await refresh(page)
            await observe(page, "confirmation withdrawn after the destination changed", RETRY_TEXT,
                          placeholders=[REPLACEMENT_NAME], state="Queued", recovery=True,
                          status="The destination changed after this message was queued. Nothing will be sent to it.",
                          buttons=["Reattach", "Review and send (disabled)", "Restore to composer", "Remove"], writes=0)

            # 4. Repeated presses on the disabled Retry send nothing.
            await retry.get_by_role("button", name="Review and send", exact=True).evaluate(
                "(node) => { for (let i = 0; i < 3; i += 1) node.click(); }")
            await observe(page, "repeated presses on disabled retry", RETRY_TEXT, state="Queued", writes=0)

            # 5. Restore is refused on the changed binding, and the composer is untouched.
            await retry.get_by_role("button", name="Restore to composer").click()
            await observe(page, "restore refused on a changed destination", RETRY_TEXT, state="Queued",
                          recovery=True,
                          notice=("The destination changed after this message was queued, so it can't go back to "
                                  "the composer. Copy the text or remove the message."), writes=0)
            record("composer still holds the earlier restored draft", RESTORE_TEXT, await composer.input_value())

            # 6. The draft restored before the change is refused at Send, with a readable reason.
            # It was restored without its file, so Send stays disabled until the files are dropped.
            record("restored draft without its file cannot be sent", True,
                   await page.locator(".chat-composer__send").is_disabled())
            await page.get_by_test_id("chat-required-files").get_by_role("button", name="Drop the files").click()
            await page.locator(".chat-composer__send").click()
            reason = page.get_by_text("The destination changed after this draft was restored. Nothing was sent.",
                                      exact=False)
            await reason.wait_for()
            record("restored draft refused at send, text kept, nothing sent",
                   {"text": RESTORE_TEXT, "writes": 0, "queued": False},
                   {"text": await composer.input_value(), "writes": len(writes),
                    "queued": (await probe(page, RESTORE_TEXT)).get("present")})

            # 7. Another lane and back: the stranded message keeps its text, file and state.
            await page.get_by_role("tab", name=re.compile("^Instinct")).click()
            await page.get_by_role("tab", name=re.compile("^Mac")).click()
            await page.get_by_text(RETRY_TEXT, exact=True).wait_for()
            await observe(page, "kept after visiting another lane", RETRY_TEXT,
                          placeholders=[REPLACEMENT_NAME], state="Queued", recovery=True, writes=0)

            # 8. Remove, then reopen: it stays removed, and nothing was ever sent.
            await retry.get_by_role("button", name="Remove").click()
            await observe(page, "removed", RETRY_TEXT, present=False, writes=0)
            await page.close()
            page = await open_mac(context)
            await page.wait_for_timeout(500)
            await observe(page, "still removed after reopening", RETRY_TEXT, present=False, writes=0)

            assert not writes, "an unexpected write was attempted: %s" % writes
            assert not external and not errors, (external, errors)
            return finish()
        finally:
            ending.set()
            await browser.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--base", default="http://127.0.0.1:18799/")
    sys.exit(asyncio.run(exercise(cli.parse_args().base)))
