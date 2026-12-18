"""Desktop Chat: the thread view wired into the real Instinct conversation.

Synthetic loopback rows only. A reply's "Replying to" quote opens an isolated
thread (the original and its loaded replies). Back and Escape close it and
return focus to that quote without moving the chat. The thread's own composer
replies only through an existing flat-transport target (a local turn's
message_id on this lane at the current revision) and only on an explicit
press; every request is intercepted here and nothing reaches a relay.

Covers: entry by keyboard; isolated contents and order; Back and Escape; zero
requests from opening, closing or typing; one refused and one accepted
explicit reply (both intercepted mocks) bound to instinct / message_id m-root /
rev-instinct-1; the main composer draft and its (absent) quote untouched;
and fail-closed threads (external original, original sent at an older
revision, original not loaded, destination revision changed while open).

Preflight (exit 1): fresh profile on a blank same-origin page before the app
loads, and the synthetic thread renders. Exit 2 on a recorded mismatch.
On the unchanged base this exits 2 at the first observation (no thread view).

    python3 mairon/desktop/tests/browser_chat_thread_view.py --base http://127.0.0.1:18799/ --shots /tmp/thread-shots
    MAIRON_TEST_CHROMIUM=/path/to/chromium overrides the installed Chrome channel.
"""

import argparse
import asyncio
import json
import os
import pathlib
import re
import sys
import tempfile
import time
from urllib.parse import urlsplit

from playwright.async_api import async_playwright

EPOCH = "e7" * 32
NOW = int(time.time() * 1000)
SEED_PATH = "/__fixture_blank__"
HISTORY_KEY = "mairon.desktop.chat.v1"
COMPOSER_KEY = "mairon.desktop.composer.v1"
REVISION = "rev-instinct-1"
ROOT_TEXT = "Synthetic original: should the demo move to Friday?"
MAIN_DRAFT = "Main composer draft stays put"
MAIN_QUOTE = {"lane": "instinct", "kind": "reply_id", "id": "r-root",
              "text": "Synthetic answer", "revision": REVISION}
CLIPPED_URL = "https://fixture.invalid/cut"
COMPLETE_URL = "https://fixture.invalid/full"
MOCK_NOT_SENT = "Fixture mock: not sent"
NO_TARGET = "Replies to this thread can't be sent from here. Nothing will be sent."
PARTIAL = "The start of this thread isn't loaded here. Load earlier messages in the chat to see it."
TARGET = {"lane": "instinct", "kind": "message_id", "id": "m-root"}
SAFE_READS = {"recent", "history", "backlog", "app_history"}


def lanes(revision, online=True):
    return [
        {"id": "instinct", "name": "Instinct", "kind": "imessage", "online": online, "attachments": True,
         "multiple_attachments": False, "attachment_kinds": ["image", "video", "file"],
         "threaded_replies": True, "revision": revision},
        {"id": "mac", "name": "Mac", "kind": "https", "online": True, "attachments": True,
         "multiple_attachments": False, "attachment_kinds": ["image", "video", "file"],
         "threaded_replies": False, "revision": "rev-mac-1"},
    ]


def item(guid, minute, text, *, parent=None, from_me=False, turn=None, truncated=False):
    return {"guid": guid, "ts": NOW - 3_600_000 + minute * 60_000, "from_me": from_me, "text": text,
            "reply_to": {"guid": parent, "excerpt": "Synthetic quote of " + parent} if parent else None,
            "reactions": [], "attachments": [], "edited": False, "retracted": False, "truncated": truncated,
            "origin": "mairon" if turn else "external", "turn": turn}


ITEMS = (
    [item("g-fill-%d" % i, i, "Synthetic filler message %d" % (i + 1)) for i in range(24)]
    + [
        item("g-root", 25, ROOT_TEXT, from_me=True, turn={"id": "t-root", "state": "replied", "answers": None}),
        item("g-other", 26, "Synthetic unrelated message in the main chat"),
        item("g-r1", 27, "Synthetic reply one: Friday works", parent="g-root"),
        item("g-ext", 28, "Synthetic external-only original"),
        item("g-r2", 29, "Synthetic clipped reply " + CLIPPED_URL, parent="g-root", from_me=True, truncated=True),
        item("g-r3", 30, "Synthetic nested reply to reply one " + COMPLETE_URL, parent="g-r1"),
        item("g-e1", 31, "Synthetic reply to the external-only original", parent="g-ext"),
        item("g-stale", 32, "Synthetic original sent at an older revision", from_me=True,
             turn={"id": "t-stale", "state": "replied", "answers": None}),
        item("g-s1", 33, "Synthetic reply to the older-revision original", parent="g-stale"),
        item("g-orph", 34, "Synthetic reply whose original is not loaded", parent="g-gone"),
        item("g-o1", 35, "Synthetic reply to that reply", parent="g-orph"),
        item("g-o2", 36, "Synthetic sibling whose original is not loaded", parent="g-gone"),
    ]
    + [item("g-tail-%d" % i, 40 + i, "Synthetic later message %d" % (i + 1)) for i in range(12)]
)
SEEDED_TURNS = {"instinct": [
    {"id": "t-root", "lane": "instinct", "text": ROOT_TEXT, "state": "replied", "reply": "Synthetic answer",
     "createdAt": ITEMS[24]["ts"], "messageId": "m-root", "replyId": "r-root", "revision": REVISION},
    {"id": "t-stale", "lane": "instinct", "text": "Synthetic original sent at an older revision", "state": "replied",
     "reply": "Synthetic answer", "createdAt": ITEMS[31]["ts"], "messageId": "m-stale", "replyId": "r-stale",
     "revision": "rev-instinct-0"},
]}

SCROLLER = """() => {
  let node = document.querySelector('[data-testid=thread-item]');
  while (node && node !== document.body) {
    const style = getComputedStyle(node);
    if (/(auto|scroll)/.test(style.overflowY) && node.scrollHeight > node.clientHeight) return node.scrollTop;
    node = node.parentElement;
  }
  return null;
}"""
FOCUS = """() => {
  const el = document.activeElement;
  return {inDialog: !!el?.closest('[data-testid=thread-view]'),
          label: el?.getAttribute('aria-label') || el?.textContent?.trim().slice(0, 40) || '',
          quoteOf: el?.matches('[data-testid=thread-quote]') ? el.closest('[data-testid=thread-item]')?.dataset.guid || '' : ''};
}"""
ROWS = """() => [...document.querySelectorAll('[data-testid=thread-view] [data-guid]')]
  .map((el) => [el.dataset.testid, el.dataset.guid])"""


class Preflight(Exception):
    pass


async def exercise(base, shots):
    location = urlsplit(base)
    if location.scheme != "http" or location.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("This test accepts only a loopback desktop URL")
    writes, external, errors, observations = [], [], [], []
    state = {"revision": REVISION, "mock": "refuse"}
    capability_loss_probe = os.environ.get("MAIRON_TEST_THREAD_CAPABILITY_LOSS") == "1"
    offline_guard_probe = os.environ.get("MAIRON_TEST_THREAD_OFFLINE_GUARD") == "1"
    stale_queued_probe = os.environ.get("MAIRON_TEST_THREAD_STALE_QUEUE") == "1"
    ambiguous_probe = os.environ.get("MAIRON_TEST_THREAD_AMBIGUOUS_ORIGINAL", "")
    partial_thread_probe = os.environ.get("MAIRON_TEST_THREAD_PARTIAL_SIBLINGS") == "1"
    storage_failure_probe = os.environ.get("MAIRON_TEST_THREAD_RESERVATION_FAILURE") == "1"
    release_refusal = asyncio.Event()
    hold_refusal = False
    pending_text = "Synthetic pending flat turn"
    flat_reply = "Synthetic flat reply after capability loss"
    state.update(thread_unsupported=False, release_flat_reply=False)
    seeded_turns = SEEDED_TURNS
    if capability_loss_probe:
        seeded_turns = {"instinct": SEEDED_TURNS["instinct"] + [
            {"id": f"flat-{n}", "lane": "instinct", "text": f"Synthetic flat history {n}",
             "state": "replied", "reply": f"Synthetic flat reply {n}", "createdAt": NOW - 1500 + n,
             "revision": REVISION} for n in range(22)
        ] + [{"id": "flat-pending", "lane": "instinct", "text": pending_text, "state": "pending",
              "createdAt": NOW - 900, "revision": REVISION}]}
    if ambiguous_probe:
        seed = SEEDED_TURNS["instinct"]
        duplicate = {**seed[0], "messageId": "m-conflicting-original", "replyId": "r-conflicting-original"}
        seeded_turns = {"instinct": [duplicate, *seed] if ambiguous_probe == "before" else [*seed, duplicate]}
    if stale_queued_probe:
        seeded_turns = {"instinct": SEEDED_TURNS["instinct"] + [{"id": "stale-queued-thread", "lane": "instinct",
            "text": "Synthetic queued reply to retracted original", "state": "queued", "createdAt": NOW,
            "revision": REVISION, "replyRevision": REVISION, "replyTo": TARGET, "threadRootGuid": "g-root"}]}
    ending = asyncio.Event()

    async def hold():
        try:
            await asyncio.wait_for(ending.wait(), timeout=1)
            return True
        except asyncio.TimeoutError:
            return False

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
                return await route.fulfill(json={"lanes": lanes(state["revision"], not offline_guard_probe)})
            if url.path == "/v1/chat" and op == "reviews":
                return await route.fulfill(json={"cards": [], "history": [], "errors": []})
            if url.path == "/v1/chat" and op == "thread":
                if body.get("after"):
                    if await hold():
                        return await route.abort()
                    if state["thread_unsupported"]:
                        return await route.fulfill(status=400, json={"error": "invalid operation"})
                    return await route.fulfill(json={"items": [], "next_after": body["after"], "prev_before": None,
                                                     "has_earlier": False, "has_more": False, "epoch": EPOCH,
                                                     "server_time": NOW})
                thread_rows = [{**row, "retracted": True} if stale_queued_probe and row["guid"] == "g-root" else row for row in ITEMS]
                return await route.fulfill(json={"items": thread_rows, "next_after": "v3:1:0a", "prev_before": None,
                                                 "has_earlier": False, "has_more": False, "epoch": EPOCH,
                                                 "server_time": NOW})
            if url.path == "/v1/chat" and op == "status":
                sent = next((w for w in writes if w["id"] == body.get("id")), None)
                if await hold():
                    return await route.abort()
                if body.get("id") == "flat-pending":
                    return await route.fulfill(json={"id": "flat-pending", "lane": "instinct", "text": pending_text,
                        "reply": flat_reply if state["release_flat_reply"] else None,
                        "state": "replied" if state["release_flat_reply"] else "pending", "media": []})
                return await route.fulfill(json={"id": body.get("id"), "lane": body.get("lane"),
                                                 "text": sent["text"] if sent else "", "reply": None,
                                                 "state": "pending", "media": []})
            if url.path == "/v1/chat" and op in SAFE_READS:
                return await route.fulfill(json={"turns": [], "items": [], "status": "unknown"})
            # Every other call is a write: recorded, then answered by a mock. Nothing is delivered.
            writes.append({"path": url.path, "op": op, "lane": body.get("lane"), "id": body.get("id"),
                           "revision": body.get("revision"), "text": body.get("text"),
                           "reply_to": body.get("reply_to"), "mock": state["mock"]})
            if op == "send" and state["mock"] == "accept":
                return await route.fulfill(json={"id": body.get("id"), "lane": body.get("lane"), "text": body.get("text"),
                                                 "reply": None, "state": "pending", "media": [],
                                                 "message_id": "m-mock-reply"})
            if hold_refusal:
                await asyncio.wait_for(release_refusal.wait(), timeout=8)
            return await route.fulfill(status=409, json={"error": MOCK_NOT_SENT, "not_sent": True,
                                                         "id": body.get("id"), "lane": body.get("lane")})
        except Exception as error:
            if not ending.is_set() and "closed" not in str(error).lower():
                errors.append("fixture route: %s" % error)

    def record(step, expected, actual):
        match = expected == actual
        observations.append({"step": step, "expected": expected, "actual": actual, "match": match})
        print(("OK       " if match else "MISMATCH ") + step + " " + json.dumps(actual), flush=True)
        return match

    def finish():
        mismatches = [entry["step"] for entry in observations if not entry["match"]]
        print("RESULT %s: %d observations, %d mismatches %s; writes attempted %d (explicit thread replies only, mocked)" % (
            "PASS" if not mismatches else "RECORDED-MISMATCH", len(observations), len(mismatches), mismatches,
            len(writes)), flush=True)
        print("SCREENSHOTS " + str(shots), flush=True)
        return 0 if not mismatches else 2

    async with async_playwright() as pw:
        executable = os.environ.get("MAIRON_TEST_CHROMIUM")
        browser = await pw.chromium.launch(
            **({"executable_path": executable} if executable else {"channel": "chrome"}), args=["--disable-gpu"])
        context = await browser.new_context(service_workers="block", viewport={"width": 1280, "height": 900})
        try:
            await context.route("**/*", intercept)
            page = await context.new_page()
            page.set_default_timeout(10000)
            page.on("pageerror", lambda error: errors.append(str(error)))

            # Preflight: fresh profile, then synthetic local turns, then the app.
            await page.goto(base.rstrip("/") + SEED_PATH)
            stored = await page.evaluate("() => localStorage.length")
            if stored != 0:
                raise Preflight("profile was not fresh: %d local storage keys before the app loaded" % stored)
            await page.evaluate("([key, value]) => localStorage.setItem(key, value)", [HISTORY_KEY, json.dumps(seeded_turns)])
            full_probe = not any((ambiguous_probe, partial_thread_probe,
                                  capability_loss_probe, offline_guard_probe, stale_queued_probe, storage_failure_probe))
            if full_probe:
                await page.evaluate("([key, value]) => localStorage.setItem(key, value)",
                                    [COMPOSER_KEY, json.dumps({"quotes": {"instinct": MAIN_QUOTE}})])
            await page.goto(base)
            await page.get_by_role("button", name="Chat", exact=True).click()
            chat_row = lambda guid: page.locator('[data-testid="thread-item"][data-guid="%s"]' % guid)
            try:
                await chat_row("g-r1").wait_for()
            except Exception as error:
                raise Preflight("synthetic thread did not render: %s" % error)
            main = page.locator("textarea.chat-composer__input")
            await main.fill(MAIN_DRAFT)
            dialog = page.get_by_test_id("thread-view")
            quote = lambda guid: chat_row(guid).get_by_test_id("thread-quote")

            async def main_state():
                return {"draft": await main.input_value(),
                        "quote": await page.locator(".chat-composer .chat-quote").count()}

            async def selected_main_quote():
                label = page.locator(".chat-composer .chat-quote__text")
                saved = await page.evaluate(
                    "key => JSON.parse(localStorage.getItem(key) || '{}').quotes?.instinct ?? null",
                    COMPOSER_KEY,
                )
                return {"visible": await label.inner_text() if await label.count() else None,
                        "saved": saved}

            expected_main_quote = {"visible": MAIN_QUOTE["text"], "saved": MAIN_QUOTE}

            if storage_failure_probe:
                probe_text = "Synthetic thread reply at the durable reservation boundary"
                await quote("g-r1").click()
                await dialog.wait_for()
                box = dialog.get_by_label("Reply in thread")
                await box.fill(probe_text)
                # Refuse precisely the first sending-state write. The broken
                # implementation has already durably saved a sendable queued row.
                await page.evaluate("""([key, text]) => {
                    const set = Storage.prototype.setItem;
                    window.reservationFailures = 0;
                    Storage.prototype.setItem = function(name, value) {
                        if (name === key && window.reservationFailures === 0) {
                            const lanes = JSON.parse(value);
                            if (Object.values(lanes).flat().some(row => row.text === text && row.state === 'sending')) {
                                window.reservationFailures++;
                                throw new DOMException('Fixture reservation could not be saved', 'QuotaExceededError');
                            }
                        }
                        return set.call(this, name, value);
                    };
                }""", [HISTORY_KEY, probe_text])
                await dialog.get_by_role("button", name="Send reply").click()
                await dialog.get_by_role("status").filter(has_text=re.compile("was not confirmed|Nothing was sent", re.I)).wait_for()
                record("exactly the durable reservation failed before any relay send", {"failed": 1, "requests": 0},
                       {"failed": await page.evaluate("window.reservationFailures"), "requests": len(writes)})
                record("the thread editor retains the only retry draft", probe_text, await box.input_value())
                await dialog.get_by_role("button", name="Back").click()
                await dialog.wait_for(state="detached")
                send_now = page.get_by_role("button", name="Send now", exact=True)
                record("dismissal exposes no ordinary Send now", 0, await send_now.count())
                await quote("g-r1").click()
                await dialog.wait_for()
                record("same mounted editor is the only retry owner", probe_text, await box.input_value())
                await dialog.get_by_role("button", name="Back").click()
                await dialog.wait_for(state="detached")
                await page.reload()
                await page.get_by_role("button", name="Chat", exact=True).click()
                await chat_row("g-r1").wait_for()
                record("reload does not restore a failed reservation as a sendable queue row", 0, await send_now.count())
                record("storage does not contain the failed draft as a turn", [], await page.evaluate("""([key, text]) =>
                    Object.values(JSON.parse(localStorage.getItem(key) || '{}')).flat().filter(row => row.text === text)
                """, [HISTORY_KEY, probe_text]))
                await quote("g-r1").click()
                await dialog.wait_for()
                # This view's drafts are in-memory. Reload must not resurrect
                # a receiptless send. Explicit re-entry is a new user action.
                record("reload has no persisted thread editor draft", "", await box.input_value())
                await box.fill(probe_text)
                state["mock"] = "accept"
                await dialog.get_by_role("button", name="Send reply").click()
                await dialog.get_by_role("status").filter(has_text="Reply sent to the thread.").wait_for()
                record("explicit thread retry sends exactly once to the original target",
                       {"count": 1, "reply_to": TARGET},
                       {"count": len(writes), "reply_to": writes[0].get("reply_to") if writes else None})
                await dialog.get_by_role("button", name="Back").click()
                await dialog.wait_for(state="detached")
                record("successful retry leaves no other sendable route", 0, await send_now.count())
                record("fixture made no off-loopback request and no page error", [[], []], [external, errors])
                return finish()
            if ambiguous_probe:
                await quote("g-r1").scroll_into_view_if_needed()
                await quote("g-r1").click()
                await dialog.wait_for()
                reply_input = dialog.get_by_label("Reply in thread")
                record("ambiguous restored targets keep the thread visible but reply input disabled", True,
                       await reply_input.is_disabled())
                if not await reply_input.is_disabled():
                    await reply_input.fill("Synthetic unsent reply")
                record("ambiguous restored targets cannot enable Send", True,
                       await dialog.get_by_role("button", name="Send reply").is_disabled())
                record("ambiguous restored targets made no outgoing request", [], writes)
                record("the main draft remains untouched", {"draft": MAIN_DRAFT, "quote": 0}, await main_state())
                await page.screenshot(path=str(shots / ("ambiguous-" + ambiguous_probe + ".png")))
                return finish()
            if partial_thread_probe:
                await quote("g-o1").click()
                await dialog.wait_for()
                record("partial thread includes siblings sharing the unloaded original",
                       [["thread-view-root", "g-orph"], ["thread-view-reply", "g-o1"],
                        ["thread-view-reply", "g-o2"]], await page.evaluate(ROWS))
                record("partial count includes the first loaded reply shown as the anchor", "3 loaded replies",
                    await dialog.locator(".thread-view__count").inner_text())
                record("partial thread cannot send", True,
                    await dialog.get_by_role("button", name="Send reply").is_disabled())
                record("partial thread made no outgoing request", 0, len(writes))
                await page.screenshot(path=str(shots / "partial-siblings.png"))
                return finish()
            if stale_queued_probe:
                await page.get_by_text("Message unsent", exact=True).wait_for()
                await page.get_by_role("button", name="Send now", exact=True).click()
                await page.wait_for_function("""() => !Array.from(document.querySelectorAll("button")).some(b => b.textContent.trim() === "Send now")""")
                record("queued thread target is revalidated after its root is retracted", 0, len(writes))
                record("retracted root test made no external request", [], external)
                return finish()
            if offline_guard_probe:
                await quote("g-r1").click()
                await dialog.wait_for()
                probe_text = "Synthetic offline thread draft stays local"
                await dialog.get_by_label("Reply in thread").fill(probe_text)
                await dialog.get_by_role("button", name="Send reply").click()
                await dialog.get_by_role("status").filter(has_text=re.compile("offline|queued", re.IGNORECASE)).wait_for()
                record("offline reply draft remains editable", probe_text,
                    await dialog.get_by_label("Reply in thread").input_value())
                record("offline thread draft did not create a queued row", 0,
                    await page.get_by_role("button", name="Cancel", exact=True).count())
                record("offline thread made no outgoing request", 0, len(writes))
                return finish()
            if capability_loss_probe:
                await quote("g-r1").click()
                await dialog.wait_for()
                state["thread_unsupported"] = True
                await dialog.wait_for(state="detached", timeout=8000)
                await page.get_by_text("Synthetic flat history 0", exact=True).wait_for()
                measure = """() => {
                  const scroller = document.querySelector('.chat-thread__scroll');
                  return {top: scroller.scrollTop, gap: scroller.scrollHeight - scroller.clientHeight - scroller.scrollTop};
                }"""
                await page.locator(".chat-thread__scroll").evaluate("el => { el.scrollTop = 130; }")
                parked = await page.evaluate(measure)
                if parked["gap"] < 250 or parked["top"] < 100:
                    raise Preflight(f"flat chat did not overflow or couldn't park: {parked}")
                state["release_flat_reply"] = True
                await page.get_by_text(flat_reply, exact=True).wait_for(timeout=10000)
                await page.wait_for_timeout(350)
                after = await page.evaluate(measure)
                record("flat chat resumes tail following after losing thread support", True, after["gap"] <= 2)
                print(f"Flat scroll metrics: parked={parked}, after={after}", flush=True)
                record("fallback and passive reply sent nothing", 0, len(writes))
                record("fallback made no external request", [], external)
                return finish()

            # 1. The already-selected main quote must exist before opening the thread.
            if not record("main composer starts with its own selected quote", expected_main_quote,
                          await selected_main_quote()):
                return finish()
            # Enter from the existing transcript quote by keyboard; nothing is requested.
            await quote("g-r1").scroll_into_view_if_needed()
            scroll_before = await page.evaluate(SCROLLER)
            await quote("g-r1").focus()
            await page.screenshot(path=str(shots / "01-chat-quote-focused.png"))
            await page.keyboard.press("Enter")
            opened = True
            try:
                await dialog.wait_for(timeout=3000)
            except Exception:
                opened = False
            if not record("quote opens the thread view", True, opened):
                return finish()
            record("focus moves to Back", {"inDialog": True, "label": "Back", "quoteOf": ""}, await page.evaluate(FOCUS))
            record("thread shows the original then its replies in time order",
                   [["thread-view-root", "g-root"], ["thread-view-reply", "g-r1"],
                    ["thread-view-reply", "g-r2"], ["thread-view-reply", "g-r3"]], await page.evaluate(ROWS))
            clipped = dialog.locator('[data-guid="g-r2"] .thread-view__text')
            complete = dialog.locator('[data-guid="g-r3"] .thread-view__text')
            record("relay-clipped reply shows an ellipsis and does not parse a link",
                   {"text": "Synthetic clipped reply " + CLIPPED_URL + "…", "links": 0},
                   {"text": await clipped.inner_text(), "links": await clipped.locator("a").count()})
            record("an unclipped reply still parses its whole link", COMPLETE_URL,
                   await complete.locator("a").get_attribute("href"))
            text = await dialog.inner_text()
            record("unrelated rows stay out of the thread", False,
                   any(word in text for word in ("unrelated", "external-only", "filler", "later message")))
            record("thread composer is available for a valid target",
                   {"box": False, "count": "3 replies"},
                   {"box": await dialog.get_by_label("Reply in thread").is_disabled(),
                    "count": await dialog.locator(".thread-view__count").inner_text()})
            await page.screenshot(path=str(shots / "02-chat-thread-open.png"))

            # 2. Escape closes it and returns focus; typing then closing sends nothing.
            await dialog.get_by_label("Reply in thread").fill("Typed but never sent")
            await page.keyboard.press("Escape")
            await dialog.wait_for(state="detached")
            record("Escape returns focus to the tapped quote", "g-r1", (await page.evaluate(FOCUS))["quoteOf"])
            record("chat scroll is kept after Escape", scroll_before, await page.evaluate(SCROLLER))
            record("opening, typing and closing made no request", 0, len(writes))
            record("Escape preserves the selected main quote", expected_main_quote,
                   await selected_main_quote())
            record("Escape preserves the main draft", MAIN_DRAFT, await main.input_value())

            # 3. Back closes it the same way.
            # A dispatched click need not give the quote ambient focus.
            await main.focus()
            scroll_before_back = await page.evaluate(SCROLLER)
            await quote("g-r1").dispatch_event("click")
            await dialog.wait_for()
            await dialog.get_by_role("button", name="Back").click()
            await dialog.wait_for(state="detached")
            record("Back returns focus to the tapped quote", "g-r1", (await page.evaluate(FOCUS))["quoteOf"])
            record("Back preserves the selected main quote", expected_main_quote,
                   await selected_main_quote())
            record("Back preserves the main draft", MAIN_DRAFT, await main.input_value())
            record("Back preserves the underlying reading position", scroll_before_back,
                   await page.evaluate(SCROLLER))

            # 4. An explicit reply, refused by the mock: one intercepted request, bound to the original.
            await quote("g-r1").click()
            await dialog.wait_for()
            box = dialog.get_by_label("Reply in thread")
            status = dialog.locator(".thread-view__status")
            await box.fill("Synthetic thread reply")
            await page.screenshot(path=str(shots / "03-chat-thread-composer.png"))
            hold_refusal = True
            button = dialog.get_by_role("button", name="Send reply")
            if await button.is_disabled():
                raise Preflight("Submit was disabled before the duplicate fixture")
            # Two native form submits, same draft and turn target, in one JS task.
            # The real route handler holds the first network reply until released below.
            attempts = await button.evaluate("""button => {
                const form = button.form;
                if (!form) throw new Error('missing real thread form');
                let events = 0;
                form.addEventListener('submit', () => events++);
                form.requestSubmit(button);
                form.requestSubmit(button);
                return events;
            }""")
            record("two same-draft submit events reach the same form", 2, attempts)
            await status.filter(has_text="Sending reply").wait_for()
            await page.wait_for_timeout(250)
            exact_draft = "Synthetic thread reply"
            same_draft = [req for req in writes if req.get("text") == exact_draft]
            record("two rapid submits of the same draft reach the relay exactly once", 1, len(same_draft))
            await page.keyboard.press("Escape")
            still_open = await dialog.count()
            record("Escape cannot discard a pending thread reply", 1, still_open)
            if not still_open:
                release_refusal.set()
                return finish()
            await dialog.get_by_role("button", name="Back").dispatch_event("click")
            record("Back cannot discard a pending thread reply", 1, await dialog.count())
            hold_refusal = False
            release_refusal.set()
            await status.filter(has_text=MOCK_NOT_SENT).wait_for()
            first = writes[0] if writes else {}
            record("refused reply: one request with the original's target and revision",
                   {"count": 1, "op": "send", "lane": "instinct", "revision": REVISION,
                    "text": "Synthetic thread reply", "reply_to": TARGET},
                   {"count": len(writes), "op": first.get("op"), "lane": first.get("lane"),
                    "revision": first.get("revision"), "text": first.get("text"), "reply_to": first.get("reply_to")})
            record("refused reply keeps its text and focus stays in the thread",
                   {"text": "Synthetic thread reply", "inDialog": True},
                   {"text": await box.input_value(), "inDialog": (await page.evaluate(FOCUS))["inDialog"]})

            # 5. An explicit reply accepted by the mock (still intercepted, nothing delivered).
            state["mock"] = "accept"
            await box.fill("Synthetic thread reply two")
            await dialog.get_by_role("button", name="Send reply").click()
            await status.filter(has_text="Reply sent to the thread.").wait_for()
            second = writes[1] if len(writes) > 1 else {}
            record("accepted reply: second request, same target and revision",
                   {"count": 2, "lane": "instinct", "revision": REVISION, "text": "Synthetic thread reply two",
                    "reply_to": TARGET},
                   {"count": len(writes), "lane": second.get("lane"), "revision": second.get("revision"),
                    "text": second.get("text"), "reply_to": second.get("reply_to")})
            record("after the reply focus is in the thread composer and the draft is cleared",
                   {"inDialog": True, "label": "Reply in thread", "text": ""},
                   {**{k: v for k, v in (await page.evaluate(FOCUS)).items() if k != "quoteOf"},
                    "text": await box.input_value()})
            await page.keyboard.press("Escape")
            await dialog.wait_for(state="detached")
            record("Escape after replying returns focus to the quote", "g-r1", (await page.evaluate(FOCUS))["quoteOf"])
            record("chat scroll is kept after replying", scroll_before, await page.evaluate(SCROLLER))
            record("main composer still untouched", {"draft": MAIN_DRAFT, "quote": 1}, await main_state())
            record("thread sends keep the same main quote", expected_main_quote, await selected_main_quote())

            # 6. Threads without a valid existing target fail closed.
            for guid, step, notice in (
                ("g-e1", "external original", None),
                ("g-s1", "original sent at an older revision", None),
                ("g-o1", "original not loaded", PARTIAL),
            ):
                await quote(guid).scroll_into_view_if_needed()
                await quote(guid).click()
                await dialog.wait_for()
                record("no target: " + step,
                       {"box": True, "send": True, "status": NO_TARGET, "notice": notice},
                       {"box": await dialog.get_by_label("Reply in thread").is_disabled(),
                        "send": await dialog.get_by_role("button", name="Send reply").is_disabled(),
                        "status": await dialog.locator(".thread-view__status").inner_text(),
                        "notice": (await dialog.locator(".thread-view__notice").inner_text())
                        if await dialog.locator(".thread-view__notice").count() else None})
                if guid == "g-o1":
                    record("partial thread includes siblings sharing the unloaded original",
                           [["thread-view-root", "g-orph"], ["thread-view-reply", "g-o1"],
                            ["thread-view-reply", "g-o2"]], await page.evaluate(ROWS))
                    await page.screenshot(path=str(shots / "04-chat-thread-partial.png"))
                await page.keyboard.press("Escape")
                await dialog.wait_for(state="detached")
            record("no request from targetless threads", 2, len(writes))

            # 7. The destination revision changes while the thread is open: no target.
            await quote("g-r1").scroll_into_view_if_needed()
            await quote("g-r1").click()
            await dialog.wait_for()
            await dialog.get_by_label("Reply in thread").fill("Typed before the destination changed")
            state["revision"] = "rev-instinct-2"
            # The app re-reads destinations every 15 seconds.
            await page.wait_for_function(
                "() => document.querySelector('[data-testid=thread-view] button[type=submit]')?.disabled === true", timeout=20000)
            await page.wait_for_timeout(100)
            record("revision change: old draft stays visible, copyable, and non-sendable",
                   {"draft": "Typed before the destination changed", "read_only": True,
                    "selectable": True, "send": True, "writes": 2},
                   {"draft": await dialog.get_by_label("Reply in thread").input_value(),
                    "read_only": await dialog.get_by_label("Reply in thread").evaluate("node => node.readOnly"),
                    "selectable": await dialog.get_by_label("Reply in thread").is_enabled(),
                    "send": await dialog.get_by_role("button", name="Send reply").is_disabled(), "writes": len(writes)})
            await page.keyboard.press("Escape")
            await dialog.wait_for(state="detached")

            record("total requests: the two explicit thread replies", 2, len(writes))
            record("no request left the loopback app", [], external)
            record("no page errors", [], errors)
            return finish()
        except Preflight as error:
            print("PREFLIGHT " + str(error), flush=True)
            return 1
        finally:
            ending.set()
            await browser.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--base", default="http://127.0.0.1:18799/")
    cli.add_argument("--shots", default="")
    args = cli.parse_args()
    folder = pathlib.Path(args.shots or tempfile.mkdtemp(prefix="chat-thread-shots-"))
    folder.mkdir(parents=True, exist_ok=True)
    sys.exit(asyncio.run(exercise(args.base, folder)))
