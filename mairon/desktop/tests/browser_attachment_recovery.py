"""Desktop Chat: recovering a queued message whose attachment bytes are gone after reopening.

A message queued for an offline destination is saved with its text, file names, lane and
destination revision, but its file bytes live only in page memory. After the page is
reopened the bytes are gone. The app must then offer explicit recovery on that message:
Reattach (verify the original bytes), Review and send (only once every file is back, the
destination is online and its revision is unchanged) and Remove. Nothing is sent
automatically, and the text, lane and revision stay exactly as queued.

Preflight (fixture setup, exit 1 on failure): the profile is checked fresh on a blank
same-origin page before the app loads (the app writes default storage on load), and the
reopened message must show its text and file placeholder with no request made.

On the unchanged base this is expected to finish with exit 2 at the first recovery
observation, because the message offers no recovery controls. With the product fix every
observation should match: two safe no-send paths (an empty replacement file is refused,
Remove drops a stranded message), Restore to composer refusing to overwrite a newer draft
and then restoring the text with focus, a reattach that sends nothing while offline, Retry
disabled until the destination is back, a confirmation whose safe choice has focus and
sends nothing, then exactly one intercepted mock send from a doubled confirm press,
carrying the verified original bytes to the original lane and revision.

Every request stays on a loopback base. Reads are stubbed; every other /v1 call is
recorded as a write before it could leave and answered with a mock not-sent receipt, so
nothing is ever delivered. The only write this test expects is the one explicit retry.

Exit 0: every expectation matched. Exit 2: run completed, mismatches recorded (expected
and actual printed per step, expectations not changed). Exit 1 (exception): preflight,
safety or fixture failure.

    python3 mairon/desktop/tests/browser_attachment_recovery.py --base http://127.0.0.1:18799/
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

EPOCH = "d6" * 32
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


def lanes(online):
    return [
        {"id": "instinct", "name": "Instinct", "kind": "imessage", "online": True, "attachments": True,
         "multiple_attachments": False, "attachment_kinds": ["image", "video", "file"], "threaded_replies": False},
        {"id": "mac", "name": "Mac", "kind": "https", "online": online, "attachments": True,
         "multiple_attachments": False, "attachment_kinds": ["image", "video", "file"], "threaded_replies": False,
         "revision": REVISION},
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
    online = {"mac": False}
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
                return await route.fulfill(json={"lanes": lanes(online["mac"])})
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
            attachment = body.get("attachment") or {}
            writes.append({"path": url.path, "op": op, "lane": body.get("lane"), "id": body.get("id"),
                           "revision": body.get("revision"), "text": body.get("text"),
                           "attachment_name": attachment.get("name"), "attachment_data": attachment.get("data"),
                           "attachments": len(body.get("attachments") or [])})
            if op == "send":
                return await route.fulfill(status=409, json={"error": MOCK_NOT_SENT, "not_sent": True,
                                                             "id": body.get("id"), "lane": body.get("lane")})
            return await route.fulfill(status=400, json={"error": "unexpected fixture operation"})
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

    async def open_mac(context, fresh=False):
        page = await context.new_page()
        page.set_default_timeout(10000)
        page.on("pageerror", lambda error: errors.append(str(error)))
        if fresh:
            # Checked before the app loads: the app writes its own defaults on load.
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

    def finish(code_if_clean):
        mismatches = [item["step"] for item in observations if not item["match"]]
        print("RESULT %s: %d observations, %d mismatches %s; writes attempted %d (explicit retry only, mocked)" % (
            "PASS" if not mismatches else "RECORDED-MISMATCH", len(observations), len(mismatches), mismatches,
            len(writes)), flush=True)
        print("OBSERVATIONS " + json.dumps(observations), flush=True)
        return code_if_clean if not mismatches else 2

    async with async_playwright() as pw:
        executable = os.environ.get("MAIRON_TEST_CHROMIUM")
        browser = await pw.chromium.launch(
            **({"executable_path": executable} if executable else {"channel": "chrome"}), args=["--disable-gpu"])
        context = await browser.new_context(service_workers="block", viewport={"width": 1280, "height": 900})
        try:
            await context.route("**/*", intercept)

            # Preflight 1. Fresh profile, Mac offline: two messages with synthetic files are queued.
            page = await open_mac(context, fresh=True)
            await queue(page, RETRY_NAME, RETRY_TEXT)
            await queue(page, REMOVE_NAME, REMOVE_TEXT)
            await queue(page, RESTORE_NAME, RESTORE_TEXT)
            if writes:
                raise Preflight("a request was made while queueing offline: %s" % writes)

            # Preflight 2. Reopen in the same saved browser state: the bytes lived only in the old page.
            await page.close()
            page = await open_mac(context)
            for text, name in ((RETRY_TEXT, RETRY_NAME), (REMOVE_TEXT, REMOVE_NAME), (RESTORE_TEXT, RESTORE_NAME)):
                await page.locator(".chat-exchange").get_by_text(text, exact=True).wait_for()
                seen = await probe(page, text)
                if not seen.get("present") or seen.get("placeholders") != [name] or seen.get("writes"):
                    raise Preflight("reopened message was not restored as queued: %s" % json.dumps(seen))
            print("OK       preflight: fresh profile, all three messages reopened with text and placeholder, 0 writes",
                  flush=True)

            # 1. The product seam: the stranded message offers explicit recovery.
            if not await observe(page, "stranded message offers recovery", RETRY_TEXT,
                                 placeholders=[RETRY_NAME], state="Queued", recovery=True,
                                 buttons=["Reattach", "Review and send (disabled)", "Restore to composer", "Remove"], writes=0):
                return finish(0)
            retry = page.locator(".chat-exchange").filter(has_text=RETRY_TEXT)
            remove = page.locator(".chat-exchange").filter(has_text=REMOVE_TEXT)

            # 2. Safe no-send path: an empty replacement file is refused and nothing changes.
            await retry.get_by_label(RECOVERY_INPUT).set_input_files(
                {"name": "synthetic-empty.txt", "mimeType": "text/plain", "buffer": b""})
            await observe(page, "empty replacement refused, nothing sent", RETRY_TEXT,
                          placeholders=[RETRY_NAME], state="Queued", recovery=True,
                          notice="synthetic-empty.txt is empty. Choose the original file again. Nothing was attached.",
                          buttons=["Reattach", "Review and send (disabled)", "Restore to composer", "Remove"], writes=0)

            # 3. Safe no-send path: Remove drops the other stranded message.
            await remove.get_by_role("button", name="Remove").click()
            await observe(page, "remove drops the stranded message, nothing sent", REMOVE_TEXT,
                          present=False, writes=0)

            # 4. Restore to composer never overwrites a newer draft in that composer.
            restore = page.locator(".chat-exchange").filter(has_text=RESTORE_TEXT)
            composer = page.locator("textarea.chat-composer__input")
            await composer.fill(NEWER_DRAFT)
            await restore.get_by_role("button", name="Restore to composer").click()
            await observe(page, "restore refused over a newer draft, nothing sent", RESTORE_TEXT,
                          placeholders=[RESTORE_NAME], state="Queued", recovery=True,
                          notice="The composer already has a newer draft. Send or clear it first.", writes=0)
            kept = await composer.input_value()
            observations.append({"step": "newer draft left untouched", "expected": NEWER_DRAFT, "actual": kept,
                                 "match": kept == NEWER_DRAFT})
            print(("OK       " if kept == NEWER_DRAFT else "MISMATCH ") + "newer draft left untouched", flush=True)

            # 5. With an empty composer, the text goes back to the same lane's composer, focused, unsent.
            await composer.fill("")
            await restore.get_by_role("button", name="Restore to composer").click()
            await observe(page, "restored message leaves the queue, nothing sent", RESTORE_TEXT,
                          present=False, writes=0)
            await settle(page)
            restored = {
                "text": await composer.input_value(),
                "focused": await composer.evaluate("(node) => node === document.activeElement"),
                "selected": await page.get_by_role("tab", name=re.compile("^Mac")).get_attribute("aria-selected"),
            }
            expected = {"text": RESTORE_TEXT, "focused": True, "selected": "true"}
            observations.append({"step": "text restored to the Mac composer with focus", "expected": expected,
                                 "actual": restored, "match": restored == expected})
            print(("OK       " if restored == expected else "MISMATCH ") + "text restored to the Mac composer with focus "
                  + json.dumps(restored), flush=True)
            await composer.fill("")

            # Same name, type, size, but different bytes must never become retryable.
            wrong = bytes([REPLACEMENT_BYTES[0] ^ 1]) + REPLACEMENT_BYTES[1:]
            await retry.get_by_label(RECOVERY_INPUT).set_input_files(
                {"name": REPLACEMENT_NAME, "mimeType": "text/plain", "buffer": wrong})
            await retry.get_by_text("The files do not match the originals. Nothing was attached or sent.").wait_for(timeout=3000)
            if screenshot := os.environ.get("MAIRON_ATTACHMENT_RECOVERY_SCREENSHOT"):
                await page.screenshot(path=screenshot)
            await observe(page, "same-shaped wrong file rejected, nothing sent", RETRY_TEXT,
                          placeholders=[RETRY_NAME], state="Queued", recovery=True,
                          buttons=["Reattach", "Review and send (disabled)", "Restore to composer", "Remove"], writes=0)

            # 6. Reattach the original bytes while offline: kept locally, still nothing sent.
            await retry.get_by_label(RECOVERY_INPUT).set_input_files(
                {"name": REPLACEMENT_NAME, "mimeType": "text/plain", "buffer": REPLACEMENT_BYTES})
            await observe(page, "reattached while offline, retry waits", RETRY_TEXT,
                          placeholders=[REPLACEMENT_NAME], state="Queued", recovery=True,
                          status="Files reattached. Mac is offline. Retry when it is available.",
                          buttons=["Reattach", "Review and send (disabled)", "Restore to composer", "Remove"], writes=0)

            # 7. Destination back with the same revision: still nothing sent until Retry is pressed.
            online["mac"] = True
            await page.get_by_role("button", name="Refresh destinations").click()
            await retry.get_by_role("button", name="Review and send", exact=True).and_(
                page.locator("button:not([disabled])")).wait_for()
            await page.wait_for_timeout(500)
            await observe(page, "online again: retry offered, no automatic send", RETRY_TEXT,
                          placeholders=[REPLACEMENT_NAME], state="Queued", recovery=True,
                          status="Files reattached. Nothing is sent until you retry.",
                          buttons=["Reattach", "Review and send", "Restore to composer", "Remove"], writes=0)

            # 8. Retry asks first, bound to Mac: keeping it here sends nothing.
            await retry.get_by_role("button", name="Review and send", exact=True).click()
            await observe(page, "retry asks for confirmation, focus on the safe choice", RETRY_TEXT,
                          state="Queued", recovery=True,
                          status="Send this message and its file to Mac now?",
                          buttons=["Send to Mac", "Keep it here"], focused="Keep it here", writes=0)
            await page.keyboard.press("Enter")
            await observe(page, "keeping it here sends nothing", RETRY_TEXT, state="Queued", recovery=True,
                          buttons=["Reattach", "Review and send", "Restore to composer", "Remove"], writes=0)

            # 9. Explicit confirmed retry, clicked twice: exactly one intercepted mock send.
            await retry.get_by_role("button", name="Review and send", exact=True).click()
            # Two clicks in the same task, before any re-render, as a fast double press would.
            await retry.get_by_role("button", name="Send to Mac").evaluate("(node) => { node.click(); node.click(); }")
            await page.get_by_text(MOCK_NOT_SENT).wait_for()
            await observe(page, "explicit retry reached the intercepted send once", RETRY_TEXT,
                          placeholders=[REPLACEMENT_NAME], state="Not sent", recovery=False, writes=1)
            sent = writes[0] if writes else {}
            matched = (sent.get("op") == "send" and sent.get("lane") == "mac" and sent.get("text") == RETRY_TEXT
                       and sent.get("revision") == REVISION and sent.get("attachment_name") == REPLACEMENT_NAME
                       and sent.get("attachment_data") == base64.b64encode(REPLACEMENT_BYTES).decode())
            observations.append({"step": "retry carried the verified original bytes to the original lane and revision",
                                 "expected": True, "actual": matched, "match": matched})
            print(("OK       " if matched else "MISMATCH ") +
                  "retry carried the verified original bytes to the original lane and revision", flush=True)

            assert len(writes) <= 1 and all(item["text"] == RETRY_TEXT for item in writes), \
                "an unexpected write was attempted: %s" % writes
            assert not external and not errors, (external, errors)
            return finish(0)
        finally:
            ending.set()
            await browser.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--base", default="http://127.0.0.1:18799/")
    sys.exit(asyncio.run(exercise(cli.parse_args().base)))
