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
REVISION = "rev-instinct-1"
ROOT_TEXT = "Synthetic original: should the demo move to Friday?"
MAIN_DRAFT = "Main composer draft stays put"
MOCK_NOT_SENT = "Fixture mock: not sent"
NO_TARGET = "Replies to this thread can't be sent from here. Nothing will be sent."
PARTIAL = "The start of this thread isn't loaded here. Load earlier messages in the chat to see it."
TARGET = {"lane": "instinct", "kind": "message_id", "id": "m-root"}
SAFE_READS = {"recent", "history", "backlog", "app_history"}


def lanes(revision):
    return [
        {"id": "instinct", "name": "Instinct", "kind": "imessage", "online": True, "attachments": True,
         "multiple_attachments": False, "attachment_kinds": ["image", "video", "file"],
         "threaded_replies": True, "revision": revision},
        {"id": "mac", "name": "Mac", "kind": "https", "online": True, "attachments": True,
         "multiple_attachments": False, "attachment_kinds": ["image", "video", "file"],
         "threaded_replies": False, "revision": "rev-mac-1"},
    ]


def item(guid, minute, text, *, parent=None, from_me=False, turn=None):
    return {"guid": guid, "ts": NOW - 3_600_000 + minute * 60_000, "from_me": from_me, "text": text,
            "reply_to": {"guid": parent, "excerpt": "Synthetic quote of " + parent} if parent else None,
            "reactions": [], "attachments": [], "edited": False, "retracted": False,
            "origin": "mairon" if turn else "external", "turn": turn}


ITEMS = (
    [item("g-fill-%d" % i, i, "Synthetic filler message %d" % (i + 1)) for i in range(24)]
    + [
        item("g-root", 25, ROOT_TEXT, from_me=True, turn={"id": "t-root", "state": "replied", "answers": None}),
        item("g-other", 26, "Synthetic unrelated message in the main chat"),
        item("g-r1", 27, "Synthetic reply one: Friday works", parent="g-root"),
        item("g-ext", 28, "Synthetic external-only original"),
        item("g-r2", 29, "Synthetic reply two: the room is free", parent="g-root", from_me=True),
        item("g-r3", 30, "Synthetic nested reply to reply one", parent="g-r1"),
        item("g-e1", 31, "Synthetic reply to the external-only original", parent="g-ext"),
        item("g-stale", 32, "Synthetic original sent at an older revision", from_me=True,
             turn={"id": "t-stale", "state": "replied", "answers": None}),
        item("g-s1", 33, "Synthetic reply to the older-revision original", parent="g-stale"),
        item("g-orph", 34, "Synthetic reply whose original is not loaded", parent="g-gone"),
        item("g-o1", 35, "Synthetic reply to that reply", parent="g-orph"),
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
    state = {"revision": REVISION, "mock": "refuse", "incoming": []}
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
                return await route.fulfill(json={"lanes": lanes(state["revision"])})
            if url.path == "/v1/chat" and op == "reviews":
                return await route.fulfill(json={"cards": [], "history": [], "errors": []})
            if url.path == "/v1/chat" and op == "thread":
                if body.get("after"):
                    if await hold():
                        return await route.abort()
                    rows = state["incoming"].copy()
                    state["incoming"].clear()
                    return await route.fulfill(json={"items": rows, "next_after": rows[-1]["guid"] if rows else body["after"], "prev_before": None,
                                                     "has_earlier": False, "has_more": False, "epoch": EPOCH,
                                                     "server_time": NOW})
                return await route.fulfill(json={"items": ITEMS, "next_after": "v3:1:0a", "prev_before": None,
                                                 "has_earlier": False, "has_more": False, "epoch": EPOCH,
                                                 "server_time": NOW})
            if url.path == "/v1/chat" and op == "status":
                sent = next((w for w in writes if w["id"] == body.get("id")), None)
                if await hold():
                    return await route.abort()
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
            await page.evaluate("([key, value]) => localStorage.setItem(key, value)", [HISTORY_KEY, json.dumps(SEEDED_TURNS)])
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

            # 1. Entry from the existing quote, by keyboard; nothing is requested.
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
            record("main composer untouched", {"draft": MAIN_DRAFT, "quote": 0}, await main_state())

            # 3. Back closes it the same way.
            await quote("g-r1").click()
            await dialog.wait_for()
            await dialog.get_by_role("button", name="Back").click()
            await dialog.wait_for(state="detached")
            record("Back returns focus to the tapped quote", "g-r1", (await page.evaluate(FOCUS))["quoteOf"])

            # 4. An explicit reply, refused by the mock: one intercepted request, bound to the original.
            await quote("g-r1").click()
            await dialog.wait_for()
            box = dialog.get_by_label("Reply in thread")
            status = dialog.locator(".thread-view__status")
            await box.fill("Synthetic thread reply")
            await page.screenshot(path=str(shots / "03-chat-thread-composer.png"))
            await dialog.get_by_role("button", name="Send reply").click()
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
            record("main composer still untouched", {"draft": MAIN_DRAFT, "quote": 0}, await main_state())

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
                    await page.screenshot(path=str(shots / "04-chat-thread-partial.png"))
                await page.keyboard.press("Escape")
                await dialog.wait_for(state="detached")
            record("no request from targetless threads", 2, len(writes))

            # 7. An append is passive. Mid-history is fixed, an ordinary visible tail follows,
            # and the open thread vetoes even a near-tail follow in the background.
            scroller = page.locator(".chat-thread__scroll")
            geometry = "el => [el.scrollTop, el.scrollHeight - el.clientHeight]"

            async def append(guid, number):
                state["incoming"].append(item(guid, number, "Synthetic passive append %s" % guid))
                await chat_row(guid).wait_for(state="attached")
                await page.wait_for_timeout(250)
                return await scroller.evaluate(geometry)

            await scroller.evaluate("el => { el.scrollTop = 130; }")
            await page.wait_for_timeout(100)
            mid_before, _ = await scroller.evaluate(geometry)
            mid_after, mid_tail = await append("g-passive-reading", 60)
            record("incoming row does not move a reader away from tail", True,
                   abs(mid_before - mid_after) < 2 and mid_tail - mid_after > 100)

            await scroller.evaluate("el => { el.scrollTop = el.scrollHeight; }")
            await page.wait_for_timeout(100)
            tail_before, _ = await scroller.evaluate(geometry)
            tail_after, tail_limit = await append("g-passive-follow", 61)
            record("incoming row follows the visible tail without a dialog", True,
                   abs(tail_after - tail_limit) < 2 and tail_after > tail_before + 15)

            await quote("g-r1").click()
            await dialog.wait_for()
            # Force the background to the tail in this fixture so the independent dialog guard is exercised.
            await scroller.evaluate("el => { el.scrollTop = el.scrollHeight; }")
            await page.wait_for_timeout(100)
            dial_before, _ = await scroller.evaluate(geometry)
            dial_after, dial_tail = await append("g-passive-dialog", 62)
            record("open thread vetoes tail follow underneath it", True,
                   abs(dial_before - dial_after) < 2 and dial_tail - dial_after > 15)
            await page.keyboard.press("Escape")
            await dialog.wait_for(state="detached")

            # 8. The destination revision changes while the thread is open: no target.
            await quote("g-r1").scroll_into_view_if_needed()
            await quote("g-r1").click()
            await dialog.wait_for()
            await dialog.get_by_label("Reply in thread").fill("Typed before the destination changed")
            state["revision"] = "rev-instinct-2"
            # The app re-reads destinations every 15 seconds.
            await page.wait_for_function(
                "() => document.querySelector('[data-testid=thread-view] textarea')?.disabled === true", timeout=20000)
            record("revision change: thread composer closed, nothing sent",
                   {"send": True, "status": NO_TARGET, "writes": 2},
                   {"send": await dialog.get_by_role("button", name="Send reply").is_disabled(),
                    "status": await dialog.locator(".thread-view__status").inner_text(), "writes": len(writes)})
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
