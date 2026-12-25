"""Desktop Chat: a message restored to the composer without its file cannot be sent or queued.

Same lane, same destination revision throughout. A message queued offline loses its file
bytes on reopen, then is restored to the composer while Mac is offline. Until the file is
chosen again (or the person explicitly drops the files) the composer must not create a
request or a new queued message: not from Enter, not from the Send button, not while
offline, not after a reload, and not after Mac comes back online at the same revision.
Then: the requirement returns when the chosen file is removed; "Drop the files" clears it
without sending; finally a chosen replacement file is sent once to the intercepted mock,
carrying its exact bytes to the original lane and revision.

Preflight (exit 1): fresh profile checked on a blank same-origin page before the app
loads; the reopened message shows its text and placeholder with no request.
On the unchanged base this exits 2 at the first recovery observation.
Writes: 0 expected until the final step, then exactly 1 (mocked 409, nothing delivered).

    python3 mairon/desktop/tests/browser_attachment_restore_required.py --base http://127.0.0.1:18799/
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

EPOCH = "d8" * 32
NOW = int(time.time() * 1000)
SEED_PATH = "/__fixture_blank__"
RETRY_TEXT = "Queued draft to reattach and retry"
RETRY_NAME = "synthetic-retry.txt"
REMOVE_TEXT = "Queued draft to remove"
REMOVE_NAME = "synthetic-remove.txt"
RESTORE_TEXT = "Queued draft to restore to the composer"
RESTORE_NAME = "synthetic-restore.txt"
NEWER_DRAFT = "A newer draft typed after reopening"
REPLACEMENT_NAME = RESTORE_NAME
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
            attachment = body.get("attachment") or {}
            writes.append({"path": url.path, "op": op, "lane": body.get("lane"), "id": body.get("id"),
                           "revision": body.get("revision"), "text": body.get("text"),
                           "attachment_name": attachment.get("name"), "attachment_data": attachment.get("data"),
                           "attachments": len(body.get("attachments") or [])})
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
        print("RESULT %s: %d observations, %d mismatches %s; writes attempted %d (final explicit send only, mocked)" % (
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

            # Preflight: fresh profile, Mac offline at rev-mac-1, one message queued, then reopened.
            page = await open_mac(context, fresh=True)
            # First check an ordinary compose-and-reload, before Send or Restore.
            initial_text = "Unsent draft with a locally selected attachment"
            initial = page.locator("textarea.chat-composer__input")
            await initial.fill(initial_text)
            await page.get_by_label(COMPOSER_INPUT, exact=True).set_input_files(
                {"name": RESTORE_NAME, "mimeType": "text/plain", "buffer": REPLACEMENT_BYTES})
            await page.locator(".chat-upload").wait_for()
            await settle(page)
            await page.close()
            page = await open_mac(context)
            initial = page.locator("textarea.chat-composer__input")
            assert await initial.input_value() == initial_text
            ordinary_requirement = page.get_by_test_id("chat-required-files")
            assert await ordinary_requirement.count() == 1, "ordinary draft lost its attachment requirement on reload"
            mac["online"] = True
            await refresh(page)
            await initial.focus()
            await page.keyboard.press("Enter")
            await settle(page)
            assert await page.get_by_role("button", name="Send message").is_disabled() and not writes
            await ordinary_requirement.get_by_role("button", name="Drop the files").click()
            await initial.fill("")
            mac["online"] = False
            await refresh(page)
            print("OK       ordinary composer reload: missing bytes cannot send text only", flush=True)
            await queue(page, RESTORE_NAME, RESTORE_TEXT)
            await page.close()
            page = await open_mac(context)
            await page.get_by_text(RESTORE_TEXT, exact=True).wait_for()
            seen = await probe(page, RESTORE_TEXT)
            if not seen.get("present") or seen.get("placeholders") != [RESTORE_NAME] or writes:
                raise Preflight("reopened message was not restored as queued: %s" % json.dumps(seen))
            print("OK       preflight: fresh profile, message reopened with text and placeholder, 0 writes", flush=True)

            if not await observe(page, "stranded message offers recovery", RESTORE_TEXT, state="Queued",
                                 recovery=True, writes=0):
                return finish()
            composer = page.locator("textarea.chat-composer__input")
            send = page.get_by_role("button", name="Send message")
            required = page.get_by_test_id("chat-required-files")
            NEEDS = ("This message needs its file again: %s. Choose it, or drop the files to send text only."
                     % RESTORE_NAME)

            async def composer_state():
                await settle(page)
                return {
                    "text": await composer.input_value(),
                    "required": (await required.locator("span").text_content()) if await required.count() else None,
                    "send_disabled": await send.is_disabled(),
                    "queued_copies": await page.locator(".chat-exchange").filter(has_text=RESTORE_TEXT).count(),
                    "writes": len(writes),
                }

            async def try_to_send(step, expected):
                # Enter in the composer and a forced click on the button, as a person might try.
                await composer.focus()
                await page.keyboard.press("Enter")
                await send.evaluate("(node) => node.click()")
                await page.wait_for_timeout(300)
                record(step, expected, await composer_state())

            blocked = {"text": RESTORE_TEXT, "required": NEEDS, "send_disabled": True, "queued_copies": 0,
                       "writes": 0}

            # 1. Restore while offline, with no bytes: text comes back with the file requirement shown.
            await page.get_by_role("button", name="Restore to composer").click()
            record("restored without bytes: requirement shown, send disabled", blocked, await composer_state())

            # 2. Offline: Enter and Send must not queue a new message or make a request.
            await try_to_send("offline: enter and send create nothing", blocked)

            # 3. Reload: the requirement is stored with the restored draft.
            await page.close()
            page = await open_mac(context)
            composer = page.locator("textarea.chat-composer__input")
            send = page.get_by_role("button", name="Send message")
            required = page.get_by_test_id("chat-required-files")
            record("after reload: requirement kept", blocked, await composer_state())

            # 4. Same lane, same revision, back online: still nothing is sent.
            mac["online"] = True
            await refresh(page)
            await try_to_send("online at the same revision: enter and send create nothing", blocked)

            # 5. Choosing a file satisfies the requirement; removing it brings the requirement back.
            files = page.get_by_label(COMPOSER_INPUT, exact=True)
            await files.set_input_files({"name": REPLACEMENT_NAME, "mimeType": "text/plain", "buffer": REPLACEMENT_BYTES})
            await page.locator(".chat-upload").wait_for()
            record("original chosen: send enabled, verification still required",
                   {"text": RESTORE_TEXT, "required": "The selected files will be checked against the originals before sending.",
                    "send_disabled": False, "queued_copies": 0, "writes": 0}, await composer_state())
            await page.get_by_role("button", name="Remove attachment " + REPLACEMENT_NAME).click()
            record("file removed: requirement back", blocked, await composer_state())

            # The restore route must not bypass verification when the picked shape matches.
            wrong = bytes([REPLACEMENT_BYTES[0] ^ 1]) + REPLACEMENT_BYTES[1:]
            await files.set_input_files({"name": REPLACEMENT_NAME, "mimeType": "text/plain", "buffer": wrong})
            await send.click()
            await page.get_by_text("The files do not match the originals. Nothing was attached or sent.").wait_for(timeout=3000)
            assert not writes, "wrong restored file reached the relay"

            # 6. Dropping the files is a separate, explicit action and sends nothing.
            await required.get_by_role("button", name="Drop the files").click()
            record("files dropped: send enabled, nothing sent",
                   {"text": RESTORE_TEXT, "required": None, "send_disabled": False, "queued_copies": 0, "writes": 0},
                   await composer_state())

            # 7. Explicit send with a chosen replacement file: exactly one intercepted mock send.
            await files.set_input_files({"name": REPLACEMENT_NAME, "mimeType": "text/plain", "buffer": REPLACEMENT_BYTES})
            await page.locator(".chat-upload").wait_for()
            await send.click()
            await page.get_by_text(MOCK_NOT_SENT).wait_for()
            sent = writes[0] if writes else {}
            matched = (len(writes) == 1 and sent.get("op") == "send" and sent.get("lane") == "mac"
                       and sent.get("text") == RESTORE_TEXT and sent.get("revision") == REVISION
                       and sent.get("attachment_name") == REPLACEMENT_NAME
                       and sent.get("attachment_data") == base64.b64encode(REPLACEMENT_BYTES).decode())
            record("explicit send carried the chosen bytes to the original lane and revision", True, matched)

            assert len(writes) <= 1 and all(item["text"] == RESTORE_TEXT for item in writes), \
                "an unexpected write was attempted: %s" % writes
            assert not external and not errors, (external, errors)
            return finish()
        finally:
            ending.set()
            await browser.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--base", default="http://127.0.0.1:18799/")
    sys.exit(asyncio.run(exercise(cli.parse_args().base)))
