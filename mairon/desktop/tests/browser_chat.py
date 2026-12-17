"""Synthetic Playwright coverage for desktop chat. Every /v1 request is intercepted."""

import argparse
import asyncio
import base64
import copy
import json
import os
import re
from pathlib import Path

from playwright.async_api import async_playwright

parser = argparse.ArgumentParser()
parser.add_argument("--port", type=int, default=18799)
parser.add_argument("--screenshot", help="write a screenshot of the merged thread here")
parser.add_argument("--shortcut-screenshot", help="write the browser shortcut panel here")
parser.add_argument("--browser-channel", default="chrome")
parser.add_argument("--track-caption-only", action="store_true")
ARGS = parser.parse_args()
BASE = os.environ.get("MAIRON_TEST_BASE", f"http://127.0.0.1:{ARGS.port}/")


ROOT = Path(__file__).parent
IMAGE = (ROOT / "fixtures/tiny.png").read_bytes()
VIDEO = (ROOT / "fixtures/tiny.webm").read_bytes()
TEXT_REPLY = "<script>window.__maironInjected = true</script>\nLiteral reply text"
OPAQUE_REPLY = b"\x00\x01synthetic"


def received_media(lane, turn_id):
    return [
        {"id": lane + "-image", "kind": "image", "label": "Synthetic photo"},
        {"id": lane + "-video", "kind": "video", "label": "Synthetic clip"},
        {
            "id": lane + "-text",
            "kind": "file",
            "name": "reply.txt",
            "mime": "text/plain",
            "size": len(TEXT_REPLY.encode()),
        },
        {
            "id": lane + "-binary",
            "kind": "file",
            "name": "opaque.bin",
            "mime": "application/octet-stream",
            "size": len(OPAQUE_REPLY),
        },
    ]


async def run():
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            channel=ARGS.browser_channel, headless=True, args=["--disable-gpu"]
        )
        page = await browser.new_page(
            service_workers="block", viewport={"width": 1280, "height": 900}
        )
        page.set_default_timeout(12000)
        page_errors = []
        violations = []
        sent = {}
        send_requests = []
        send_counts = {}
        status_counts = {}
        media_requests = []
        reply_targets = set()
        media_fetch_started = asyncio.Event()
        media_fetch_release = asyncio.Event()
        slow_media_turns = set()
        broken_video_sent = set()
        file_upload_sent = asyncio.Event()
        uncertain_dispatched = asyncio.Event()

        page.on("pageerror", lambda error: page_errors.append(str(error)))

        batch_names = [f"batch-{index:02}.png" for index in range(1, 21)]

        async def route(request):
            path = request.request.url.split("?", 1)[0]
            if path.endswith("/v1/cmux") and request.request.method == "GET":
                await request.fulfill(
                    json={
                        "config_state": "unconfigured",
                        "state": "unconfigured",
                        "config_revision": 0,
                        "observed_at": 100,
                        "workspaces": [],
                    }
                )
                return
            body = request.request.post_data_json or {}
            op = body.get("op")
            lane = body.get("lane", "instinct")

            if path.endswith("/v1/work"):
                if op == "list":
                    await request.fulfill(json={"jobs": []})
                else:
                    violations.append("unexpected work operation: " + str(op))
                    await request.fulfill(status=400, json={"error": "unexpected"})
                return

            if op == "lanes":
                await request.fulfill(
                    json={
                        "lanes": [
                            {"id": "instinct", "name": "Instinct", "kind": "imessage", "online": True, "attachments": True, "multiple_attachments": False, "attachment_kinds": ["image", "video", "file"], "threaded_replies": False},
                            {"id": "mac", "name": "Mac", "kind": "https", "online": True, "attachments": True, "multiple_attachments": True, "max_attachments": 20, "attachment_kinds": ["image", "video", "file"], "threaded_replies": True},
                            {"id": "single", "name": "Single image", "kind": "https", "online": True, "attachments": True, "multiple_attachments": False, "attachment_kinds": ["image"], "threaded_replies": False},
                            {"id": "linux", "name": "Linux", "kind": "https", "online": False, "attachments": False, "multiple_attachments": False, "attachment_kinds": [], "threaded_replies": False},
                        ]
                    }
                )
                return

            if op == "reviews":
                await request.fulfill(json={"cards": [], "history": [], "errors": []})
                return

            if op == "thread":
                # An older relay does not know the op; the chat falls back to per-turn behaviour.
                await request.fulfill(status=400, json={"error": "invalid operation"})
                return

            if op == "send":
                identifier = body["id"]
                send_requests.append(body)
                send_counts[identifier] = send_counts.get(identifier, 0) + 1
                if send_counts[identifier] != 1:
                    violations.append("duplicate send: " + identifier)
                if lane not in ("instinct", "mac", "single", "linux"):
                    violations.append("unknown recipient lane")
                if lane == "linux":
                    violations.append("offline lane received a send")

                if "attachment" in body and "attachments" in body:
                    violations.append("send used both legacy and plural attachment fields")
                attachments = body.get("attachments")
                if attachments is None:
                    attachments = [body["attachment"]] if body.get("attachment") else []
                if len(attachments) > 1 and lane != "mac":
                    violations.append("unsupported recipient received a multi-attachment send")
                for attachment in attachments:
                    decoded = base64.b64decode(attachment["data"], validate=True)
                    expected = {
                        "portrait.png": (IMAGE, "image"),
                        "clip.webm": (VIDEO, "video"),
                        "second.png": (IMAGE, "image"),
                        "notes.txt": (b"synthetic file", "file"),
                    }.get(attachment["name"])
                    if attachment["name"] in batch_names:
                        expected = (IMAGE, "image")
                    if not expected or decoded != expected[0] or attachment["kind"] != expected[1]:
                        violations.append("outbound attachment bytes or kind mismatched")
                    if attachment["name"] == "notes.txt":
                        file_upload_sent.set()
                reply_to = body.get("reply_to")
                if reply_to is not None:
                    expected_target = (
                        reply_to.get("lane"),
                        reply_to.get("kind"),
                        reply_to.get("id"),
                    )
                    if lane != "mac" or expected_target not in reply_targets:
                        violations.append("reply target was unsupported, unknown, or crossed lanes")
                if body.get("text") == "Mixed reply":
                    if lane != "mac" or len(attachments) != 2 or reply_to is None:
                        violations.append("mixed reply was split or lost its native target")
                    if [item["name"] for item in attachments] != ["portrait.png", "clip.webm"]:
                        violations.append("mixed attachment selection order was not preserved")

                if body.get("text") == "known not sent":
                    await request.fulfill(
                        status=503,
                        json={
                            "error": "offline",
                            "not_sent": True,
                            "id": identifier,
                            "lane": lane,
                            "state": "pending",
                        },
                    )
                    return
                sent[identifier] = body
                sent[identifier]["_message_id"] = "message-" + identifier
                sent[identifier]["_reply_id"] = "reply-" + identifier
                reply_targets.add((lane, "message_id", "message-" + identifier))
                reply_targets.add((lane, "reply_id", "reply-" + identifier))
                if body.get("text") == "Slow media switch":
                    slow_media_turns.add(identifier)
                if body.get("text") == "uncertain delivery":
                    uncertain_dispatched.set()
                    await request.fulfill(status=502, json={"error": "delivery unknown"})
                    return
                await request.fulfill(
                    json={
                        "id": identifier,
                        "lane": lane,
                        "text": body.get("text", ""),
                        "reply": None,
                        "state": "pending",
                        "media": [],
                        "message_id": "message-" + identifier,
                        "reply_id": "reply-" + identifier,
                        "reply_to": reply_to,
                    }
                )
                return

            if op == "status":
                identifier = body["id"]
                original = sent.get(identifier)
                if not original or original["lane"] != lane:
                    violations.append("status crossed recipient boundary")
                    await request.fulfill(status=404, json={"error": "not found"})
                    return
                status_counts[identifier] = status_counts.get(identifier, 0) + 1
                if lane == "instinct" and body.get("wait_ms") != 6000:
                    violations.append("Instinct status did not use the long poll")
                if status_counts[identifier] == 1:
                    await request.fulfill(
                        json={
                            "id": identifier,
                            "lane": lane,
                            "text": original.get("text", ""),
                            "reply": None,
                            "state": "pending",
                            "media": [],
                            "message_id": original["_message_id"],
                            "reply_id": original["_reply_id"],
                            "reply_to": original.get("reply_to"),
                        }
                    )
                else:
                    await request.fulfill(
                        json={
                            "id": identifier,
                            "lane": lane,
                            "text": original.get("text", ""),
                            "reply": "Reply to " + lane + ": " + (original.get("text") or original.get("attachment", {}).get("name", "file")),
                            "state": "replied",
                            "media": received_media(lane, identifier),
                            "message_id": original["_message_id"],
                            "reply_id": original["_reply_id"],
                            "reply_to": original.get("reply_to"),
                        }
                    )
                return

            if op == "media":
                identifier = body["id"]
                attachment_id = body["attachment"]
                original = sent.get(identifier)
                if not original or original["lane"] != lane:
                    violations.append("media crossed recipient boundary")
                    await request.fulfill(status=404, body=b"")
                    return
                media_requests.append((lane, identifier, attachment_id))
                if lane == "mac" and identifier in slow_media_turns:
                    if attachment_id.endswith("-image"):
                        media_fetch_started.set()
                        await media_fetch_release.wait()
                    if attachment_id.endswith("-video") and identifier not in broken_video_sent:
                        broken_video_sent.add(identifier)
                        await request.fulfill(body=b"not a video", content_type="video/webm")
                        return
                if attachment_id.endswith("-image"):
                    await request.fulfill(body=IMAGE, content_type="image/png")
                elif attachment_id.endswith("-video"):
                    await request.fulfill(body=VIDEO, content_type="video/webm")
                elif attachment_id.endswith("-text"):
                    await request.fulfill(body=TEXT_REPLY.encode(), content_type="application/octet-stream")
                elif attachment_id.endswith("-binary"):
                    await request.fulfill(body=OPAQUE_REPLY, content_type="application/octet-stream")
                else:
                    violations.append("unknown synthetic media id")
                    await request.fulfill(status=404, body=b"")
                return

            violations.append("unexpected chat operation: " + str(op))
            await request.fulfill(status=400, json={"error": "unexpected"})

        await page.route("**/v1/**", route)
        await page.goto(BASE)
        await page.get_by_role("button", name="Chat").click()
        await page.get_by_role("tab", name=re.compile("^Instinct")).wait_for()

        # Drafts remain with their recipient when switching lanes.
        box = page.locator("textarea.chat-composer__input")
        await page.get_by_role("tab", name=re.compile("^Mac")).click()
        await box.fill("Mac private draft")
        await page.get_by_role("tab", name=re.compile("^Instinct")).click()
        assert await box.input_value() == ""
        await page.get_by_role("tab", name=re.compile("^Mac")).click()
        assert await box.input_value() == "Mac private draft"
        await box.fill("")

        # Browser bookmarks never select a recipient or send the unsent draft.
        shortcut_url = "https://example.invalid/bot/fixture-42"
        shortcut_hits = []

        async def route_shortcut(route):
            shortcut_hits.append((route.request.url, route.request.headers.get("referer")))
            await route.fulfill(body="synthetic external destination")

        await page.context.route("https://example.invalid/**", route_shortcut)
        await box.fill("Unsaved private draft stays in Mairon")
        await page.get_by_text("Browser shortcuts", exact=True).click()
        await page.get_by_label("Name", exact=True).fill("Browser bot fixture")
        await page.get_by_label("HTTPS address").fill("https://example.invalid/?credential=fixture")
        add = page.get_by_role("button", name="Add shortcut")
        assert await add.is_disabled()
        await page.get_by_label("HTTPS address").fill(shortcut_url)
        await add.click()
        assert not shortcut_hits and not send_requests
        assert await box.input_value() == "Unsaved private draft stays in Mairon"
        await page.reload()
        await page.get_by_role("button", name="Chat").click()
        await page.get_by_role("tab", name=re.compile("^Mac")).click()
        assert await box.input_value() == "Unsaved private draft stays in Mairon"
        await page.get_by_text("Browser shortcuts", exact=True).click()
        link = page.get_by_role("link", name=re.compile("^Browser bot fixture"))
        assert await link.get_attribute("href") == shortcut_url
        assert not shortcut_hits
        if ARGS.shortcut_screenshot:
            await page.screenshot(path=ARGS.shortcut_screenshot)
        async with page.expect_popup() as popup_info:
            await link.click()
        popup = await popup_info.value
        await popup.wait_for_load_state()
        assert popup.url == shortcut_url
        assert shortcut_hits == [(shortcut_url, None)], shortcut_hits
        assert await popup.evaluate("window.opener === null")
        await popup.close()
        assert await box.input_value() == "Unsaved private draft stays in Mairon"
        assert await page.get_by_role("tab", name=re.compile("^Mac")).get_attribute("aria-selected") == "true"
        assert not send_requests
        await page.get_by_role("button", name="Remove Browser bot fixture").click()
        assert not await link.count()
        await page.get_by_text("Browser shortcuts", exact=True).click()
        await box.fill("")

        # An offline recipient keeps a local queued draft that can be canceled.
        await page.get_by_role("tab", name=re.compile("^Linux")).click()
        await box.fill("offline queue cancellation")
        await page.locator(".chat-composer__send").click()
        await page.get_by_text("offline queue cancellation", exact=True).wait_for()
        await page.get_by_role("button", name="Cancel").click()
        assert not await page.get_by_text("offline queue cancellation", exact=True).count()
        # A send in the same task as a cancel must not resurrect the canceled draft.
        await box.fill("same-task canceled")
        await page.locator(".chat-composer__send").click()
        await page.get_by_text("same-task canceled", exact=True).wait_for()
        await box.fill("same-task kept")
        await page.evaluate(
            """() => {
              [...document.querySelectorAll("button")].find((b) => b.textContent === "Cancel").click();
              document.querySelector(".chat-composer__send").click();
            }"""
        )
        await page.get_by_text("same-task kept", exact=True).wait_for()
        await asyncio.sleep(0.3)
        assert not await page.get_by_text("same-task canceled", exact=True).count(), "canceled draft resurrected"
        await page.get_by_role("button", name="Cancel").click()
        assert not await page.get_by_text("same-task kept", exact=True).count()
        assert not sent

        # Image upload preview is removable before creating a send.
        await page.get_by_role("tab", name=re.compile("^Instinct")).click()
        await page.locator("input[type=file]").set_input_files(
            {"name": "portrait.png", "mimeType": "image/png", "buffer": IMAGE}
        )
        await page.locator(".chat-upload__image").wait_for()
        await page.locator(".chat-upload__remove").click()
        assert not await page.locator(".chat-upload").count()
        assert not sent

        # Send a synthetic photo to Instinct; all API traffic remains intercepted.
        await page.locator("input[type=file]").set_input_files(
            {"name": "portrait.png", "mimeType": "image/png", "buffer": IMAGE}
        )
        await page.locator("textarea.chat-composer__input").fill("Photo note")
        await page.locator(".chat-composer__send").click()
        await page.get_by_text("Photo note", exact=True).wait_for()
        await page.get_by_text("Reply to instinct: Photo note", exact=True).wait_for()
        assert await page.get_by_role("button", name="Reply to received message").count() == 0

        # The received photo and video render and the muted synthetic clip plays.
        photo = page.locator(".chat-media__image")
        await photo.wait_for()
        assert await photo.evaluate("(image) => image.naturalWidth === 64")
        video = page.locator(".chat-media__video")
        await video.wait_for()
        await video.evaluate("""async (element) => {
          element.muted = true;
          await element.play();
          return new Promise((resolve, reject) => {
            if (element.readyState >= 2) return resolve(true);
            element.addEventListener('playing', () => resolve(true), { once: true });
            element.addEventListener('error', () => reject(new Error('synthetic video failed')), { once: true });
          });
        }""")
        assert await video.evaluate("(element) => !element.paused")

        # Text attachments are inert text; opaque files have metadata only.
        preview = page.get_by_test_id("chat-file-text-preview")
        await preview.wait_for()
        assert await preview.inner_text() == TEXT_REPLY
        assert await page.evaluate("window.__maironInjected === undefined")
        metadata = page.get_by_test_id("chat-file-metadata")
        await metadata.nth(0).get_by_text("reply.txt", exact=True).wait_for()
        await metadata.nth(1).get_by_text("opaque.bin", exact=True).wait_for()
        first_metadata = await metadata.nth(0).inner_text()
        second_metadata = await metadata.nth(1).inner_text()
        assert "text/plain" in first_metadata, first_metadata
        assert "application/octet-stream" in second_metadata, second_metadata
        assert await page.locator(".chat-media__file pre").count() == 1
        assert await page.locator(".chat-media__file iframe, .chat-media__file object, .chat-media__file embed").count() == 0

        # A slow media request survives destination switches and turn updates.
        await page.get_by_role("tab", name=re.compile("^Mac")).click()
        await box.fill("Slow media switch")
        await page.locator(".chat-composer__send").click()
        await page.get_by_text("Reply to mac: Slow media switch", exact=True).wait_for()
        await asyncio.wait_for(media_fetch_started.wait(), timeout=8)
        await page.get_by_role("tab", name=re.compile("^Instinct")).click()
        assert await page.locator(".chat-media__image").count() == 1
        await page.get_by_role("tab", name=re.compile("^Mac")).click()
        media_fetch_release.set()
        slow_image = page.locator(".chat-media__image")
        await slow_image.wait_for(timeout=3000)
        assert await slow_image.evaluate("(image) => image.naturalWidth === 64")

        # A successful HTTP response with undecodable video is reported and retryable.
        video_failure = page.locator(".chat-media__failure button")
        await video_failure.wait_for()
        await video_failure.click()
        video = page.locator(".chat-media__video")
        await video.wait_for()
        await video.evaluate("""async (element) => {
          element.muted = true;
          await element.play();
        }""")
        assert await video.evaluate("(element) => !element.paused")

        # Native reply targets stay attached to the exact original and recipient.
        slow_turn = next(item for item in sent.values() if item.get("text") == "Slow media switch")
        target_id = slow_turn["_reply_id"]
        await page.get_by_role("button", name="Reply to received message").last.click()
        await page.locator(".chat-quote__text").wait_for()
        assert await page.locator(".chat-quote__text").inner_text() == (
            "Reply to mac: Slow media switch"
        )
        await page.get_by_role("tab", name=re.compile("^Instinct")).click()
        assert await page.locator(".chat-quote").count() == 0
        await page.get_by_role("tab", name=re.compile("^Mac")).click()
        assert await page.locator(".chat-quote").count() == 1

        # Mixed photo and video are one logical request and one exact native reply target.
        photo_file = {"name": "portrait.png", "mimeType": "image/png", "buffer": IMAGE}
        video_file = {"name": "clip.webm", "mimeType": "video/webm", "buffer": VIDEO}
        await box.fill("Video note")
        assert await page.locator("input[type=file]").evaluate("(input) => input.multiple")
        await page.locator("input[type=file]").set_input_files([photo_file, video_file])
        assert await page.locator(".chat-upload").count() == 2
        await page.get_by_role("button", name="Remove attachment clip.webm").click()
        assert await page.locator(".chat-upload").count() == 1
        await page.locator("input[type=file]").set_input_files(video_file)
        assert await page.locator(".chat-upload").count() == 2
        await page.locator(".chat-composer__send").click()
        await page.get_by_text("Video note", exact=True).wait_for()
        await page.get_by_text("Reply to mac: Video note", exact=True).wait_for()
        mixed = next(item for item in sent.values() if item.get("text") == "Video note")
        assert mixed["reply_to"] == {
            "lane": "mac",
            "kind": "reply_id",
            "id": target_id,
        }, mixed
        assert [item["name"] for item in mixed["attachments"]] == [
            "portrait.png",
            "clip.webm",
        ]
        assert [item["kind"] for item in mixed["attachments"]] == ["image", "video"]

        # Dragging and picking enforce one cap; the accepted batch makes one send.
        transfer = await page.evaluate_handle("""({ names, png }) => {
            const files = new DataTransfer();
            const bytes = Uint8Array.from(atob(png), letter => letter.charCodeAt(0));
            for (const name of names) files.items.add(new File([bytes], name, {type:"image/png"}));
            return files;
        }""", {"names": batch_names, "png": base64.b64encode(IMAGE).decode()})
        composer = page.locator(".chat-composer")
        await composer.dispatch_event("dragenter", {"dataTransfer": transfer})
        await page.get_by_test_id("chat-drop-hint").wait_for()
        await composer.dispatch_event("drop", {"dataTransfer": transfer})
        assert await page.locator(".chat-upload").count() == 20
        await page.locator("input[type=file]").set_input_files(photo_file)
        await page.get_by_text("A message can contain at most 20 attachments.", exact=True).wait_for()
        assert await page.locator(".chat-upload").count() == 20
        await box.fill("Twenty-photo batch")
        await page.get_by_role("button", name="Send message", exact=True).click()
        await page.get_by_text("Reply to mac: Twenty-photo batch", exact=True).wait_for()
        batches = [request for request in send_requests if request.get("text") == "Twenty-photo batch"]
        assert len(batches) == 1
        assert batches[0]["lane"] == "mac" and "attachment" not in batches[0]
        assert [item["name"] for item in batches[0]["attachments"]] == batch_names
        assert all(item["kind"] == "image" for item in batches[0]["attachments"])
        outbound = page.get_by_role("button", name="Preview batch-20.png", exact=True)
        await outbound.scroll_into_view_if_needed()
        await outbound.click()
        dialog = page.get_by_role("dialog", name="Image preview")
        await dialog.get_by_role("img", name="batch-20.png").wait_for()
        await page.keyboard.press("Escape")
        assert not await dialog.is_visible()

        # Later sends must not evict previews from still-visible messages.
        for sequence in range(1, 4):
            text = f"Follow-up image {sequence}"
            await page.locator("input[type=file]").set_input_files(photo_file)
            await box.fill(text)
            await page.get_by_role("button", name="Send message", exact=True).click()
            await page.get_by_text(f"Reply to mac: {text}", exact=True).wait_for()
        await outbound.scroll_into_view_if_needed()
        await outbound.click()
        await dialog.get_by_role("img", name="batch-20.png").wait_for()
        await page.keyboard.press("Escape")
        assert not await dialog.is_visible()

        # A single-file lane advertises its restriction and never accepts a batch.
        await page.get_by_role("tab", name=re.compile("^Single image")).click()
        assert "One attachment per message" in await page.get_by_test_id("chat-attachment-capability").inner_text()
        assert not await page.locator("input[type=file]").evaluate("(input) => input.multiple")

        # Send a file-only note with an empty body.
        await page.get_by_role("tab", name=re.compile("^Instinct")).click()
        await page.locator("input[type=file]").set_input_files(
            {"name": "notes.txt", "mimeType": "text/plain", "buffer": b"synthetic file"}
        )
        await page.locator(".chat-composer__send").click()
        await asyncio.wait_for(file_upload_sent.wait(), timeout=3)
        await page.get_by_text("Reply to instinct: notes.txt", exact=True).wait_for()
        assert len(sent) == 8
        assert {item["lane"] for item in sent.values()} == {"instinct", "mac"}
        file_note = next(item for item in sent.values() if item.get("attachment", {}).get("name") == "notes.txt")
        assert file_note["text"] == ""
        for lane_id, identifier, _ in media_requests:
            assert sent[identifier]["lane"] == lane_id

        # A message known not to have been sent is safe to retry; an uncertain one is not.
        await page.get_by_role("tab", name=re.compile("^Instinct")).click()
        await box.fill("known not sent")
        await page.locator(".chat-composer__send").click()
        await page.get_by_text("Not sent", exact=True).wait_for()
        known = [body for body in sent.values() if body.get("text") == "known not sent"]
        assert not known
        await box.fill("uncertain delivery")
        await page.locator(".chat-composer__send").click()
        await page.get_by_text("Delivery is uncertain.", exact=False).wait_for()
        await asyncio.wait_for(uncertain_dispatched.wait(), timeout=3)
        uncertain = [body for body in sent.values() if body.get("text") == "uncertain delivery"]
        assert len(uncertain) == 1
        uncertain_id = uncertain[0]["id"]
        await page.get_by_text("Reply to instinct: uncertain delivery", exact=True).wait_for()
        assert send_counts[uncertain_id] == 1

        print(
            "Synthetic browser chat passed:",
            len(send_requests),
            "intercepted sends;",
            len(media_requests),
            "recipient-bound media reads;",
            len(page_errors),
            "page errors.",
        )
        assert not violations, violations
        assert not page_errors, page_errors
        assert len(sent) == 9
        await browser.close()


LANES = [
    {"id": "instinct", "name": "Instinct", "kind": "imessage", "online": True, "attachments": True, "multiple_attachments": False, "attachment_kinds": ["image", "video", "file"], "threaded_replies": False},
    {"id": "mac", "name": "Mac", "kind": "https", "online": True, "attachments": True, "multiple_attachments": True, "max_attachments": 20, "attachment_kinds": ["image", "video", "file"], "threaded_replies": True},
]
GOLDEN = json.loads((ROOT / "fixtures/thread_page.json").read_text())
EPOCH = GOLDEN["epoch"]


def thread_item(guid, ts, text, *, from_me=False, **extra):
    return {
        "guid": guid, "ts": ts, "from_me": from_me, "text": text, "reply_to": None,
        "reactions": [], "attachments": [], "edited": False, "retracted": False,
        "origin": "external", "turn": None, **extra,
    }


def thread_page(items, after, *, more=False, before=None, earlier=False):
    return {
        "items": items, "next_after": after, "prev_before": before, "has_earlier": earlier,
        "has_more": more, "epoch": EPOCH, "server_time": 1765739000000,
    }


async def run_thread():
    """A fixture relay serves the merged Instinct thread; no real message is read or sent."""
    base_ts = GOLDEN["items"][0]["ts"]
    pushed = asyncio.Queue()
    thread_requests = []
    media_requests = []
    sends = []
    violations = []
    sent_turn = {}
    closed = asyncio.Event()
    older = thread_item("g-old-1", base_ts - 86_400_000, "Yesterday's note from the phone", from_me=True)
    current = copy.deepcopy(GOLDEN["items"])

    track_fixture = "bd-" + "W" * 78
    if ARGS.track_caption_only:
        current[:] = [thread_item("g-track-long", base_ts, "Opened the draft.", track=track_fixture,
                                  turn={"id": None, "state": "replied", "answers": "track-parent"})]

    def key(item):
        turn = item["turn"]
        return ("t", turn["id"]) if turn and not turn["answers"] else ("g", item["guid"])

    async def push(page):
        for item in page["items"]:
            current[:] = [other for other in current if key(other) != key(item) and other["guid"] != item["guid"]]
            current.append(item)
        await pushed.put(page)

    def newest():
        return thread_page(sorted(current, key=lambda item: (item["ts"], item["guid"])), "v3:41:0a1b", before="v3:5:0", earlier=True)

    async def route(request, *, receive_deltas=True):
        if request.request.url.split("?", 1)[0].endswith("/v1/cmux"):
            await request.fulfill(
                json={"config_state": "unconfigured", "state": "unconfigured", "config_revision": 0, "observed_at": 100, "workspaces": []}
            )
            return
        body = request.request.post_data_json
        op = body.get("op")
        if request.request.url.endswith("/v1/work"):
            await request.fulfill(json={"jobs": []})
        elif op == "lanes":
            await request.fulfill(json={"lanes": LANES})
        elif op == "reviews":
            await request.fulfill(json={"cards": [], "history": [], "errors": []})
        elif op == "thread":
            thread_requests.append(body)
            if body.get("before"):
                await request.fulfill(json=thread_page([older], "v3:5:0", earlier=False))
            elif "after" not in body:
                await request.fulfill(json=newest())
            else:
                if body.get("wait_ms") != 6000:
                    violations.append("incremental thread poll did not long-poll")
                if not receive_deltas:
                    await asyncio.sleep(0.25)
                    try:
                        await request.fulfill(json=thread_page([], body["after"]))
                    except Exception:
                        pass
                    return
                waiter = asyncio.ensure_future(pushed.get())
                closer = asyncio.ensure_future(closed.wait())
                done, pending = await asyncio.wait({waiter, closer}, timeout=6, return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
                try:
                    if waiter in done:
                        await request.fulfill(json=waiter.result())
                    else:
                        await request.fulfill(json=thread_page([], body["after"]))
                except Exception:
                    pass
        elif op == "media":
            media_requests.append(body)
            if "id" in body or not body.get("guid"):
                violations.append("thread media used the per-turn form")
            await request.fulfill(body=IMAGE, content_type="image/png")
        elif op == "send":
            sends.append(body)
            sent_turn.update(body)
            await request.fulfill(json={"id": body["id"], "lane": "instinct", "text": body["text"], "reply": None, "state": "pending", "media": []})
        elif op == "status":
            await request.fulfill(json={"id": body["id"], "lane": "instinct", "text": sent_turn["text"], "reply": "ok", "state": "replied", "media": []})
        else:
            violations.append("unexpected chat operation: " + str(op))
            await request.fulfill(status=400, json={"error": "unexpected"})

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel="chrome", headless=True, args=["--disable-gpu"])
        context = await browser.new_context(service_workers="block", viewport={
            "width": 380 if ARGS.track_caption_only else 1280, "height": 790 if ARGS.track_caption_only else 900,
        })
        page = await context.new_page()
        page.set_default_timeout(12000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        async def route_primary(request):
            await route(request, receive_deltas=True)

        await page.route("**/v1/**", route_primary)
        await page.goto(BASE)
        await page.get_by_role("button", name="Chat").click()
        items = page.get_by_test_id("thread-item")
        if ARGS.track_caption_only:
            bubble = page.locator('[data-guid="g-track-long"]')
            caption = bubble.get_by_test_id("thread-track")
            await caption.wait_for()
            await bubble.scroll_into_view_if_needed()
            assert await caption.inner_text() == "Tracked " + track_fixture
            stamp = bubble.locator(".chat-message__meta > span").first
            assert (await stamp.inner_text()).strip(), "expected a visible timestamp"
            if ARGS.screenshot:
                await page.screenshot(path=ARGS.screenshot)
            bounds, caption_box, stamp_box = await bubble.bounding_box(), await caption.bounding_box(), await stamp.bounding_box()
            assert bounds and caption_box and stamp_box
            def contained(box):
                return (box["x"] >= bounds["x"] and box["x"] + box["width"] <= bounds["x"] + bounds["width"]
                        and box["y"] >= bounds["y"] and box["y"] + box["height"] <= bounds["y"] + bounds["height"])
            assert contained(stamp_box) and contained(caption_box), (bounds, stamp_box, caption_box)
            assert not await caption.evaluate("el => el.scrollWidth > el.clientWidth"), "caption text is clipped"
            print("Compact 380px: accepted long tracking caption and timestamp both remain inside the bubble", flush=True)
            closed.set()
            await browser.close()
            return
        await items.nth(len(GOLDEN["items"]) - 1).wait_for()

        # The whole thread renders: external text, a Mairon turn, another-device outgoing text,
        # an unsent tombstone, an edit mark, a quoted reply, a collapsed tapback and an attachment.
        assert await items.count() == len(GOLDEN["items"]), "a tapback or placeholder became an extra bubble"
        await page.get_by_text("Morning. Did the build finish?", exact=True).wait_for()
        phone = page.locator('[data-guid="g-phone-1"]')
        assert "chat-message--outgoing" in await phone.get_attribute("class")
        assert await phone.get_attribute("data-origin") == "external"
        assert "Edited" in await phone.inner_text()
        assert "2" in await phone.get_by_test_id("thread-reactions").inner_text()
        assert await page.locator('[data-guid="g-turn-1"]').get_by_test_id("thread-reactions").inner_text() == "\U0001F44D"
        await page.get_by_text("Message unsent", exact=True).wait_for()
        quote = page.locator('[data-guid="g-native-1"]').get_by_test_id("thread-quote")
        assert "Sent from my phone: please rerun them" in await quote.inner_text()
        await page.get_by_text("failures.txt", exact=True).wait_for()
        order = await items.evaluate_all("(nodes) => nodes.map((node) => node.dataset.guid)")
        assert order == [item["guid"] for item in GOLDEN["items"]], order

        # Load earlier pages by the stored cursor and prepends the older message.
        await page.get_by_test_id("thread-load-earlier").click()
        await page.get_by_text("Yesterday's note from the phone", exact=True).wait_for()
        assert await items.first.get_attribute("data-guid") == "g-old-1"
        assert await page.get_by_test_id("thread-load-earlier").count() == 0
        assert thread_requests[-1]["before"] == "v3:5:0"

        # A message typed elsewhere appears without a reload, with an image through the guid media op.
        await push(thread_page(
            [thread_item("g-ext-2", base_ts + 400_000, "Typed on my laptop", attachments=[{"id": "att-2", "kind": "image", "name": "photo.png", "mime": "image/png", "size": len(IMAGE)}])],
            "v3:42:0a1b", more=True))
        await page.get_by_text("Typed on my laptop", exact=True).wait_for()
        await page.get_by_role("button", name="Preview photo.png").wait_for()
        assert media_requests and media_requests[-1]["guid"] == "g-ext-2" and media_requests[-1]["attachment"] == "att-2"

        # has_more makes the client ask again at once from the advanced cursor; the second page
        # carries the real row for the placeholder turn (same turn id), so nothing duplicates.
        real = copy.deepcopy(GOLDEN["items"][-1])
        real["guid"] = "g-real-2"
        await push(thread_page([real], "v3:43:0a1b"))
        await page.locator('[data-guid="g-real-2"]').wait_for()
        assert await page.get_by_text("Follow up on the relay failures", exact=True).count() == 1
        afters = [request["after"] for request in thread_requests if "after" in request]
        assert afters[:3] == ["v3:41:0a1b", "v3:42:0a1b", "v3:43:0a1b"], afters

        # Send, then thread delivers the turn row and its answer: one bubble per message.
        await page.locator("textarea.chat-composer__input").fill("Please summarize the thread")
        await page.locator(".chat-composer__send").click()
        await page.get_by_text("Please summarize the thread", exact=True).wait_for()
        await asyncio.sleep(0.6)
        turn_id = sends[0]["id"]
        await push(thread_page([
            thread_item("g-sent-1", base_ts + 500_000, "Please summarize the thread", from_me=True, origin="mairon",
                        turn={"id": turn_id, "state": "pending", "answers": None}),
            thread_item("g-answer-1", base_ts + 510_000, "Summary: all quiet.",
                        turn={"id": None, "state": "replied", "answers": turn_id}),
        ], "v3:45:0a1b"))
        await page.get_by_text("Summary: all quiet.", exact=True).wait_for()
        await asyncio.sleep(0.8)
        assert await page.get_by_text("Please summarize the thread", exact=True).count() == 1
        assert len(sends) == 1

        # A second device with its own storage shows the same history in the same order.
        second = await (await browser.new_context(service_workers="block", viewport={"width": 1280, "height": 900})).new_page()
        async def route_second(request):
            await route(request, receive_deltas=False)

        await second.route("**/v1/**", route_second)
        await second.goto(BASE)
        await second.get_by_role("button", name="Chat").click()
        await second.locator('[data-guid="g-ext-1"]').wait_for()
        second_order = await second.get_by_test_id("thread-item").evaluate_all("(nodes) => nodes.map((node) => node.dataset.guid)")
        first_order = await items.evaluate_all("(nodes) => nodes.map((node) => node.dataset.guid)")
        assert second_order == [guid for guid in first_order if guid != "g-old-1"], (second_order, first_order)
        assert len(second_order) == len(set(second_order))
        await second.close()
        await page.bring_to_front()

        assert "Sent" == (await page.locator('[data-guid="g-sent-1"] .chat-state').inner_text()), "an answered turn still shows awaiting reply"
        if ARGS.screenshot:
            await page.set_viewport_size({"width": 1280, "height": 2100})
            await page.get_by_test_id("thread-item").first.scroll_into_view_if_needed()
            await page.screenshot(path=ARGS.screenshot)

        # A delta can retract a parent without re-sending the cached child quote.
        original_phone = next(item for item in current if item["guid"] == "g-phone-1")
        await push(thread_page([{**original_phone, "text": None, "retracted": True}], "v3:46:0a1b"))
        await phone.get_by_text("Message unsent", exact=True).wait_for()
        await quote.wait_for(state="detached")

        async def assert_cache_scrubbed():
            await page.wait_for_function("""() => {
                const cache = JSON.parse(localStorage.getItem('mairon.desktop.thread.v1'));
                const rows = Object.values(cache?.items || {});
                const parent = rows.find(row => row.guid === 'g-phone-1');
                const reply = rows.find(row => row.guid === 'g-native-1')?.reply_to;
                return parent?.retracted && parent.text === null && reply?.guid === parent.guid && reply.excerpt === null;
            }""")

        await assert_cache_scrubbed()
        await pushed.put(thread_page([original_phone, next(item for item in current if item["guid"] == "g-native-1")], "v3:47:0a1b"))
        await page.wait_for_function("""() => JSON.parse(localStorage.getItem('mairon.desktop.thread.v1'))?.after === 'v3:47:0a1b'""", polling=100)
        await assert_cache_scrubbed()
        await page.reload()
        await page.get_by_role("button", name="Chat").click()
        await phone.get_by_text("Message unsent", exact=True).wait_for()
        await quote.wait_for(state="detached")
        await assert_cache_scrubbed()
        if ARGS.screenshot:
            await phone.scroll_into_view_if_needed()
            await page.screenshot(path=str(Path(ARGS.screenshot).with_name("after-native-retraction.png")))
        print("Native retraction DOM and persisted cache clean on delta, late replay, and reload.")

        # Switching lanes aborts the poller: no further thread request starts.
        await page.get_by_role("tab", name=re.compile("^Mac")).click()
        await asyncio.sleep(0.5)
        seen = len(thread_requests)
        await asyncio.sleep(1.5)
        assert len(thread_requests) == seen, "thread poller kept running after leaving the lane"
        closed.set()
        assert not violations, violations
        assert not errors, errors
        print("Synthetic browser thread passed:", len(thread_requests), "thread requests;", len(media_requests), "media reads.")
        await browser.close()


if not ARGS.track_caption_only:
    asyncio.run(run())
asyncio.run(run_thread())
