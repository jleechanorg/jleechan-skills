"""Loopback Chromium fixture for the standalone thread view.

It builds tests/fixtures/threadView.html (synthetic rows only) with the
project's own Vite into a temporary folder, serves it on 127.0.0.1 and drives
it with Playwright. The harness has no network code: a thread reply is only
recorded in window.__threadSends. Any request that is not to the loopback
fixture server is aborted and counted as a failure.

Exit 0 = every observation matched, 2 = a recorded mismatch, 1 = preflight or
exception. Screenshots go to --shots (default: a new temporary folder).
The 390x844 step checks a narrow browser viewport only; it is not an iPhone
or native test.
"""
import argparse
import asyncio
import functools
import http.server
import os
import pathlib
import subprocess
import sys
import tempfile
import threading

from playwright.async_api import async_playwright

HERE = pathlib.Path(__file__).resolve().parent
DESKTOP = HERE.parent
parser = argparse.ArgumentParser()
parser.add_argument("--port", type=int, default=18811)
parser.add_argument("--shots", default="")
ARGS = parser.parse_args()

TARGET = {"lane": "mac", "kind": "message_id", "id": "m-root", "revision": "rev-mac-1"}
NO_TARGET = "Replies to this thread can't be sent from here. Nothing will be sent."
PARTIAL = "The start of this thread isn't loaded here. Load earlier messages in the chat to see it."
MAIN_DRAFT = "Main composer draft stays put"

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + (" :: " + str(detail) if detail and not ok else ""))


def build(out):
    script = (
        "import('vite').then(({build}) => build({"
        f"root: {str(DESKTOP)!r}, configFile: false, logLevel: 'error',"
        "resolve: {alias: {'react-native': 'react-native-web'}},"
        "define: {__DEV__: false}, base: './',"
        f"build: {{outDir: {str(out)!r}, emptyOutDir: true,"
        "rollupOptions: {input: 'tests/fixtures/threadView.html'}}"
        "})).catch((error) => { console.error(error); process.exit(1); })"
    )
    subprocess.run(["node", "--input-type=module", "-e", script], cwd=DESKTOP, check=True)
    page = pathlib.Path(out) / "tests" / "fixtures" / "threadView.html"
    if not page.exists():
        raise RuntimeError("fixture page was not built")


def serve(root):
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
    handler.log_message = lambda *args: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", ARGS.port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


async def quote_for(page, guid):
    return page.locator(f'li[data-guid="{guid}"] [data-testid="thread-quote"]')


async def rows(page):
    return await page.evaluate(
        "() => [...document.querySelectorAll('[data-testid=thread-view] [data-testid^=thread-view-]')]"
        ".filter((el) => el.dataset.guid).map((el) => [el.dataset.testid, el.dataset.guid])"
    )


async def focus_info(page):
    return await page.evaluate(
        "() => { const el = document.activeElement; return {"
        "inDialog: !!el?.closest('[data-testid=thread-view]'),"
        "label: el?.getAttribute('aria-label') || el?.textContent?.trim() || '',"
        "guid: el?.closest('li[data-guid]')?.dataset.guid || '' }; }"
    )


async def run(base, shots):
    origin = base.rstrip("/")
    requests, blocked = [], []
    chromium = os.environ.get("MAIRON_TEST_CHROMIUM") or None
    async with async_playwright() as play:
        browser = await play.chromium.launch(executable_path=chromium)
        context = await browser.new_context(service_workers="block", viewport={"width": 1280, "height": 800})

        async def route(request):
            url = request.request.url
            requests.append(url)
            if not url.startswith(origin + "/") or "/v1/" in url:
                blocked.append(url)
                await request.abort()
                return
            await request.continue_()

        await context.route("**/*", route)
        page = await context.new_page()
        page.set_default_timeout(5000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        await page.goto(base + "tests/fixtures/threadView.html")
        await page.wait_for_selector('[data-testid="main-list"]')
        main = page.get_by_label("Write a message")

        # Preflight: synthetic page, nothing open, nothing recorded.
        if await page.locator('[data-testid="thread-view"]').count() or await page.evaluate("window.__threadSends.length"):
            print("preflight: fixture page did not start clean")
            return 1
        check("main composer starts with its draft", await main.input_value() == MAIN_DRAFT)

        # 1. Entry from an existing reply quote, by keyboard.
        quote = await quote_for(page, "g-r1")
        await quote.scroll_into_view_if_needed()
        scroll_before = await page.evaluate("window.scrollY")
        await quote.focus()
        await page.screenshot(path=str(shots / "01-entry-quote-focused.png"))
        await page.keyboard.press("Enter")
        dialog = page.locator('[data-testid="thread-view"]')
        await dialog.wait_for()
        check("dialog is modal and labelled", await dialog.get_attribute("role") == "dialog"
              and await dialog.get_attribute("aria-modal") == "true"
              and await page.locator("#thread-view-title").inner_text() == "Thread")
        info = await focus_info(page)
        check("focus moves to Back", info["inDialog"] and info["label"] == "Back", info)

        # 2. Isolated contents: the original first, then its replies by time, nested included.
        got = await rows(page)
        want = [["thread-view-root", "g-root"], ["thread-view-reply", "g-r1"],
                ["thread-view-reply", "g-r2"], ["thread-view-reply", "g-r3"]]
        check("thread shows original then replies in time order", got == want, got)
        text = await dialog.inner_text()
        check("unrelated chat rows are not in the thread",
              "Synthetic unrelated message" not in text and "native-only" not in text and "filler" not in text)
        check("reply count", await dialog.locator(".thread-view__count").inner_text() == "3 replies")
        check("no partial notice on a complete thread", await dialog.locator(".thread-view__notice").count() == 0)
        await page.screenshot(path=str(shots / "02-isolated-thread.png"))

        # 3. Tab stays inside the dialog, both ways.
        inside = True
        for _ in range(8):
            await page.keyboard.press("Tab")
            inside = inside and (await focus_info(page))["inDialog"]
        await page.get_by_role("button", name="Back").focus()
        await page.keyboard.press("Shift+Tab")
        inside = inside and (await focus_info(page))["inDialog"]
        check("Tab and Shift+Tab stay inside the thread", inside)

        # 4. Scoped composer. Focus must stay inside the dialog while a reply is
        # in flight and after it settles, and the chat underneath must not move.
        box = dialog.get_by_label("Reply in thread")
        send = dialog.get_by_role("button", name="Send reply")
        status = dialog.locator(".thread-view__status")

        # 4a. A refused reply (real click on Send): text kept, focus kept, nothing recorded.
        await box.fill("Synthetic reply that should fail")
        await send.click()
        await status.filter(has_text="Sending reply").wait_for()
        info = await focus_info(page)
        check("focus stays in the thread while a reply is in flight", info["inDialog"], info)
        await status.filter(has_text="Synthetic refusal").wait_for()
        info = await focus_info(page)
        check("after a refused reply focus is in the thread composer",
              info["inDialog"] and info["label"] == "Reply in thread", info)
        check("refused reply keeps its text", await box.input_value() == "Synthetic reply that should fail")
        check("refused reply is not recorded", await page.evaluate("window.__threadSends.length") == 0)

        # 4b. A double press hands over exactly one reply.
        await box.fill("Synthetic thread reply")
        await page.screenshot(path=str(shots / "03-scoped-composer.png"))
        await send.evaluate("(button) => { button.click(); button.click(); }")
        await status.filter(has_text="Sending reply").wait_for()
        info = await focus_info(page)
        check("focus stays in the thread composer while sending",
              info["inDialog"] and info["label"] == "Reply in thread", info)
        await status.filter(has_text="Reply sent to the thread.").wait_for()
        sends = await page.evaluate("window.__threadSends")
        check("one reply handed over despite a double press", len(sends) == 1, sends)
        sent = sends[0] if sends else {}
        bound = {key: sent.get("target", {}).get(key) for key in TARGET}
        check("reply goes to the original on the same lane and revision",
              sent.get("text") == "Synthetic thread reply" and bound == TARGET, sent)
        check("thread draft clears after the hand-over", await box.input_value() == "")
        info = await focus_info(page)
        check("after a sent reply focus is in the thread composer",
              info["inDialog"] and info["label"] == "Reply in thread", info)

        # 4c. A real click on Send: focus was on the button, which is disabled
        # once the draft clears, so focus must still end up inside the thread.
        await box.fill("Synthetic second reply")
        await send.click()
        await status.filter(has_text="Reply sent to the thread.").wait_for()
        await page.wait_for_function("window.__threadSends.length === 2")
        second = (await page.evaluate("window.__threadSends"))[1]
        check("second reply is bound to the same original",
              second.get("text") == "Synthetic second reply"
              and {key: second.get("target", {}).get(key) for key in TARGET} == TARGET, second)
        info = await focus_info(page)
        check("after a clicked send focus is in the thread composer",
              info["inDialog"] and info["label"] == "Reply in thread", info)
        check("main composer draft is unchanged", await main.input_value() == MAIN_DRAFT)
        check("chat did not scroll during the replies",
              abs(await page.evaluate("window.scrollY") - scroll_before) <= 1)

        # 5. Escape, pressed with focus as the replies left it, closes the view and
        # returns focus to the tapped quote without moving the chat.
        await page.keyboard.press("Escape")
        await dialog.wait_for(state="detached")
        info = await focus_info(page)
        check("Escape after a reply returns focus to the tapped quote", info["guid"] == "g-r1", info)
        scroll_after = await page.evaluate("window.scrollY")
        check("chat scroll position is kept", abs(scroll_after - scroll_before) <= 1, (scroll_before, scroll_after))
        await page.screenshot(path=str(shots / "04-returned.png"))

        # 6. A thread with no verified reply target: readable, nothing sendable.
        quote = await quote_for(page, "g-n1")
        await quote.scroll_into_view_if_needed()
        await quote.click()
        await dialog.wait_for()
        check("native-only thread contents", await rows(page) == [["thread-view-root", "g-native"], ["thread-view-reply", "g-n1"]])
        check("no-target composer is disabled", await dialog.get_by_label("Reply in thread").is_disabled()
              and await dialog.get_by_role("button", name="Send reply").is_disabled())
        check("no-target notice", await dialog.locator(".thread-view__status").inner_text() == NO_TARGET)
        await dialog.get_by_role("button", name="Back").click()
        await dialog.wait_for(state="detached")
        check("Back returns focus to that quote", (await focus_info(page))["guid"] == "g-n1")

        # 7. The original is not loaded: show what is, say so, send nothing.
        quote = await quote_for(page, "g-o1")
        await quote.scroll_into_view_if_needed()
        await quote.click()
        await dialog.wait_for()
        check("partial thread starts at the earliest loaded row",
              await rows(page) == [["thread-view-root", "g-orphan"], ["thread-view-reply", "g-o1"]])
        check("partial notice", await dialog.locator(".thread-view__notice").inner_text() == PARTIAL)
        check("partial thread composer is disabled", await dialog.get_by_label("Reply in thread").is_disabled())
        await page.screenshot(path=str(shots / "05-partial-thread.png"))
        # Focus that leaves the dialog comes back to it.
        await page.evaluate("document.activeElement.blur()")
        await page.wait_for_timeout(50)
        info = await focus_info(page)
        check("focus that leaves the thread returns to Back", info["inDialog"] and info["label"] == "Back", info)
        # Escape still closes the view when the key event starts at the body.
        await page.evaluate(
            "document.body.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true, cancelable: true}))"
        )
        await dialog.wait_for(state="detached")
        check("Escape from the body closes and returns focus to the quote", (await focus_info(page))["guid"] == "g-o1")

        # 8. Show in chat closes the view and brings the original into the chat view.
        quote = await quote_for(page, "g-r2")
        await quote.scroll_into_view_if_needed()
        await quote.click()
        await dialog.wait_for()
        await dialog.get_by_role("button", name="Show in chat").click()
        await dialog.wait_for(state="detached")
        await page.wait_for_timeout(100)
        visible = await page.evaluate(
            "() => { const r = document.querySelector('li[data-guid=\"g-root\"]').getBoundingClientRect();"
            " return r.top >= 0 && r.bottom <= window.innerHeight; }"
        )
        check("Show in chat brings the original into view", visible)

        # 9. Narrow browser viewport: the thread takes the full width.
        await page.set_viewport_size({"width": 390, "height": 844})
        quote = await quote_for(page, "g-r3")
        await quote.scroll_into_view_if_needed()
        await quote.click()
        await dialog.wait_for()
        width = (await dialog.bounding_box())["width"]
        check("thread is full width at 390px", abs(width - 390) <= 1, width)
        await page.screenshot(path=str(shots / "06-narrow-390.png"))
        await page.keyboard.press("Escape")
        await dialog.wait_for(state="detached")

        check("no thread reply beyond the two hand-overs", len(await page.evaluate("window.__threadSends")) == 2)
        check("no page errors", not errors, errors)
        await browser.close()
    check("every request stayed on the loopback fixture", not blocked, blocked)
    check("no /v1 request was made", not any("/v1/" in url for url in requests))
    failed = [name for name, ok, _ in results if not ok]
    print(f"{len(results) - len(failed)}/{len(results)} observations matched; screenshots in {shots}")
    return 2 if failed else 0


def main():
    shots = pathlib.Path(ARGS.shots or tempfile.mkdtemp(prefix="thread-view-shots-"))
    shots.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="thread-view-build-") as out:
        try:
            build(out)
            server = serve(out)
        except Exception as error:  # preflight
            print("preflight:", error)
            return 1
        try:
            return asyncio.run(run(f"http://127.0.0.1:{ARGS.port}/", shots))
        except Exception as error:
            print("error:", repr(error))
            return 1
        finally:
            server.shutdown()


if __name__ == "__main__":
    sys.exit(main())
