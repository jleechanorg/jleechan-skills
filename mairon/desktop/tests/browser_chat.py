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
                            {"id": "mac", "name": "Mac", "kind": "https", "online": True, "attachments": True, "multiple_attachments": True, "attachment_kinds": ["image", "video", "file"], "threaded_replies": True},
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
        await page.wait_for_function("""() => {
            const images = [...document.querySelectorAll('.chat-media__image')];
            return images.length === 1 && images[0].complete && images[0].naturalWidth === 64;
        }""")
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
        assert len(sent) == 4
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
        assert len(sent) == 5
        await browser.close()


LANES = [
    {"id": "instinct", "name": "Instinct", "kind": "imessage", "online": True, "attachments": True, "multiple_attachments": False, "attachment_kinds": ["image", "video", "file"], "threaded_replies": False, "revision": "synthetic-instinct-revision"},
    {"id": "mac", "name": "Mac", "kind": "https", "online": True, "attachments": True, "multiple_attachments": True, "attachment_kinds": ["image", "video", "file"], "threaded_replies": True},
]
GOLDEN = json.loads((ROOT / "fixtures/thread_page.json").read_text())
EPOCH = GOLDEN["epoch"]


def thread_item(guid, ts, text, *, from_me=False, **extra):
    return {
        "guid": guid, "ts": ts, "from_me": from_me, "text": text, "reply_to": None,
        "reactions": [], "attachments": [], "edited": False, "retracted": False,
        "origin": "external", "turn": None, **extra,
    }


def thread_page(items, after, *, more=False, before=None, earlier=False, stale=False, reset=False, epoch=EPOCH):
    return {
        "items": items, "next_after": after, "prev_before": before, "has_earlier": earlier,
        "has_more": more, "stale": stale, "reset": reset, "epoch": epoch, "server_time": 1765739000000,
    }


async def run_thread():
    """A fixture relay serves the merged Instinct thread; no real message is read or sent."""
    base_ts = GOLDEN["items"][0]["ts"]
    pushed = asyncio.Queue()
    thread_requests = []
    drain_cursors = set()
    media_requests = []
    sends = []
    violations = []
    sent_turn = {}
    closed = asyncio.Event()
    fail_latest_next = False
    retry_head_failed = asyncio.Event()
    hold_latest_next = False
    hold_before_next = False
    stale_next_after = False
    unsupported_after_cursor = None
    cold_unsupported_next = False
    unsupported_seen = asyncio.Event()
    fail_lanes_next = False
    hold_lanes_next = False
    held_retry_lanes = asyncio.Event()
    release_retry_lanes = asyncio.Event()
    released_retry_lanes = asyncio.Event()
    overlapped_lane_read = asyncio.Event()
    reset_next_after = False
    nonadvancing_next_after = False
    clean_after_reset = False
    clean_failure_next = False
    repeated_reset_next = False
    stale_clean_next = False
    clean_reads = []
    clean_reads_changed = asyncio.Event()
    epoch_clean_next = False
    epoch_clean_reads = []
    latest_started = asyncio.Event()
    latest_release = asyncio.Event()
    recovery_poll_started = asyncio.Event()
    before_started = asyncio.Event()
    before_release = asyncio.Event()
    before_completed = asyncio.Event()
    active_poll_cancels = []
    active_poll_changed = asyncio.Event()
    aborted_after_cursors = set()
    older = [
        thread_item(
            f"g-old-{index + 1}",
            base_ts - 86_400_000 + index,
            "Yesterday's note from the phone" if index == 1 else f"Yesterday's older note {index + 1}",
            from_me=True,
        )
        for index in range(100)
    ]
    current = copy.deepcopy(GOLDEN["items"])
    current_after = "v3:41:0a1b"
    current_revision = LANES[0]["revision"]
    current_epoch = EPOCH

    def record_clean_read(body):
        clean_reads.append(body)
        clean_reads_changed.set()

    async def wait_clean_reads(count):
        while len(clean_reads) < count:
            clean_reads_changed.clear()
            if len(clean_reads) >= count:
                return
            await clean_reads_changed.wait()

    def key(item):
        turn = item["turn"]
        return ("t", turn["id"]) if turn and not turn["answers"] else ("g", item["guid"])

    async def push(page):
        nonlocal current_after, current_epoch
        for item in page["items"]:
            current[:] = [other for other in current if key(other) != key(item) and other["guid"] != item["guid"]]
            current.append(item)
        current_after = page["next_after"]
        current_epoch = page["epoch"]
        await pushed.put(page)

    def newest():
        return thread_page(sorted(current, key=lambda item: (item["ts"], item["guid"])), current_after,
                           before="v3:5:0", earlier=True, epoch=current_epoch)

    async def wait_for_active_after_cursor(cursor):
        while True:
            active = [(active_cursor, cancelled) for active_cursor, cancelled in active_poll_cancels
                      if not cancelled.is_set()]
            if any(active_cursor == cursor for active_cursor, _ in active) and all(
                active_cursor == cursor for active_cursor, _ in active
            ):
                return
            active_poll_changed.clear()
            active = [(active_cursor, cancelled) for active_cursor, cancelled in active_poll_cancels
                      if not cancelled.is_set()]
            if any(active_cursor == cursor for active_cursor, _ in active) and all(
                active_cursor == cursor for active_cursor, _ in active
            ):
                return
            await active_poll_changed.wait()

    async def route(request, *, receive_deltas=True):
        nonlocal fail_latest_next, hold_latest_next, hold_before_next, stale_next_after, reset_next_after
        nonlocal nonadvancing_next_after, clean_after_reset, clean_failure_next, repeated_reset_next
        nonlocal stale_clean_next, epoch_clean_next, current_after, current_epoch
        nonlocal unsupported_after_cursor, cold_unsupported_next
        nonlocal fail_lanes_next, hold_lanes_next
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
            lanes = [{**lane, "revision": current_revision} if lane["id"] == "instinct" else lane for lane in LANES]
            if fail_lanes_next:
                fail_lanes_next = False
                await request.fulfill(status=503, json={"error": "synthetic destinations outage"})
            elif hold_lanes_next:
                hold_lanes_next = False
                held_retry_lanes.set()
                await release_retry_lanes.wait()
                await request.fulfill(json={"lanes": lanes})
                released_retry_lanes.set()
            else:
                if held_retry_lanes.is_set():
                    overlapped_lane_read.set()
                await request.fulfill(json={"lanes": lanes})
        elif op == "reviews":
            await request.fulfill(json={"cards": [], "history": [], "errors": []})
        elif op == "thread":
            thread_requests.append(body)
            if body.get("before"):
                try:
                    if hold_before_next:
                        hold_before_next = False
                        before_started.set()
                        await before_release.wait()
                    if body["before"] == "v3:1:0":
                        await request.fulfill(json=thread_page(older[:1], None, before=None, earlier=False,
                                                                epoch=current_epoch))
                    else:
                        await request.fulfill(json=thread_page(older[1:], None, before="v3:1:0", earlier=True,
                                                                epoch=current_epoch))
                except Exception:
                    pass
                finally:
                    before_completed.set()
            elif "after" not in body:
                if cold_unsupported_next:
                    cold_unsupported_next = False
                    await request.fulfill(status=400, json={"error": "invalid operation"})
                    unsupported_seen.set()
                elif fail_latest_next:
                    fail_latest_next = False
                    await request.fulfill(status=503, json={"error": "synthetic latest failure"})
                    retry_head_failed.set()
                elif hold_latest_next:
                    hold_latest_next = False
                    latest_started.set()
                    await latest_release.wait()
                    try:
                        delayed = newest()
                        delayed["items"].append(thread_item("g-jump-only", base_ts + 999_999, "Cancelled latest response"))
                        await request.fulfill(json=delayed)
                    except Exception:
                        pass
                elif clean_failure_next:
                    clean_failure_next = False
                    record_clean_read(body)
                    await request.fulfill(status=503, json={"error": "synthetic recovery head failure"})
                elif clean_after_reset:
                    clean_after_reset = False
                    record_clean_read(body)
                    if repeated_reset_next:
                        repeated_reset_next = False
                        clean_after_reset = True
                        await request.fulfill(json=thread_page(
                            [thread_item("g-repeated-reset-payload", base_ts + 860_000, "Repeated reset payload")],
                            "repeated-reset-cursor",
                            before="repeated-reset-before",
                            earlier=True,
                            reset=True,
                            epoch=current_epoch,
                        ))
                        return
                    if stale_clean_next:
                        stale_clean_next = False
                        clean_after_reset = True
                        await request.fulfill(json=thread_page(
                            [thread_item("g-stale-clean-payload", base_ts + 870_000, "Stale clean head payload")],
                            "stale-clean-cursor",
                            before="stale-clean-before",
                            earlier=True,
                            stale=True,
                            epoch=current_epoch,
                        ))
                        return
                    clean_head = thread_item("g-clean-head", base_ts + 850_000, "Clean conversation head")
                    current[:] = [*current, clean_head]
                    current_after = "clean-cursor"
                    await request.fulfill(json=thread_page(
                        sorted(current, key=lambda item: (item["ts"], item["guid"])),
                        "clean-cursor",
                        before="clean-before",
                        earlier=True,
                        epoch=current_epoch,
                    ))
                elif epoch_clean_next:
                    epoch_clean_next = False
                    epoch_clean_reads.append(body)
                    record_clean_read(body)
                    epoch_head = thread_item("g-epoch-clean-head", base_ts + 880_000, "Fresh head after epoch change")
                    current[:] = [epoch_head]
                    current_after = "epoch-clean-cursor"
                    await request.fulfill(json=thread_page(
                        [epoch_head], "epoch-clean-cursor", before=None, earlier=False, epoch=current_epoch
                    ))
                else:
                    await request.fulfill(json=newest())
            else:
                if stale_next_after and body.get("after") == current_after:
                    stale_next_after = False
                    await request.fulfill(json=thread_page([], body["after"], stale=True))
                    return
                if nonadvancing_next_after and body.get("after") == "drain-3":
                    nonadvancing_next_after = False
                    await request.fulfill(json=thread_page([], body["after"], more=True))
                    return
                if reset_next_after and body.get("after") == "drain-3":
                    reset_next_after = False
                    reset_item = thread_item("g-reset-payload", base_ts + 800_000, "Unvalidated reset payload")
                    retained = [other for other in current if other["guid"] == "g-concurrent-append"]
                    current[:] = [*copy.deepcopy(GOLDEN["items"]), *retained]
                    clean_after_reset = True
                    clean_failure_next = True
                    repeated_reset_next = True
                    stale_clean_next = True
                    await request.fulfill(json=thread_page(
                        [reset_item],
                        "reset-cursor",
                        before="reset-before",
                        earlier=True,
                        reset=True,
                        epoch=current_epoch,
                    ))
                    return
                if body.get("wait_ms") != 6000 and not (body.get("wait_ms") is None and body.get("after") in drain_cursors):
                    violations.append("incremental thread poll did not long-poll")
                if not receive_deltas:
                    await asyncio.sleep(0.25)
                    try:
                        await request.fulfill(json=thread_page([], body["after"]))
                    except Exception:
                        pass
                    return
                waiter = asyncio.ensure_future(pushed.get())
                if body.get("after") == "epoch-clean-cursor":
                    recovery_poll_started.set()
                closer = asyncio.ensure_future(closed.wait())
                cancelled = asyncio.Event()
                active_poll_cancels.append((body["after"], cancelled))
                active_poll_changed.set()
                cancel_waiter = asyncio.ensure_future(cancelled.wait())
                done, pending = await asyncio.wait({waiter, closer, cancel_waiter}, timeout=6, return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
                try:
                    if cancel_waiter in done:
                        try:
                            await request.fulfill(json=thread_page([], body["after"]))
                        except Exception:
                            pass
                    elif waiter in done:
                        response = waiter.result()
                        if unsupported_after_cursor == body.get("after"):
                            unsupported_after_cursor = None
                            unsupported_seen.set()
                            await request.fulfill(status=400, json={"error": "invalid operation"})
                            return
                        if response.get("has_more") and response.get("next_after"):
                            drain_cursors.add(response["next_after"])
                        await request.fulfill(json=response)
                    else:
                        await request.fulfill(json=thread_page([], body["after"]))
                except Exception:
                    pass
                finally:
                    if (body["after"], cancelled) in active_poll_cancels:
                        active_poll_cancels.remove((body["after"], cancelled))
                    active_poll_changed.set()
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
        context = await browser.new_context(service_workers="block", viewport={"width": 1280, "height": 900})
        page = await context.new_page()
        page.set_default_timeout(12000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        def on_request_failed(request):
            try:
                body = request.post_data_json or {}
                if body.get("op") == "thread" and body.get("after"):
                    aborted_after_cursors.add(body["after"])
            except Exception:
                pass
        page.on("requestfailed", on_request_failed)
        async def route_primary(request):
            await route(request, receive_deltas=True)

        await page.route("**/v1/**", route_primary)
        await page.goto(BASE)
        await page.get_by_role("button", name="Chat").click()
        items = page.get_by_test_id("thread-item")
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

        scroll = page.locator(".chat-thread__scroll")
        await quote.click()
        jump = page.get_by_test_id("thread-jump-latest")
        async def click_jump():
            active = list(active_poll_cancels)
            await jump.click()
            if not active:
                return
            for _ in range(200):
                cancelled = [(cursor, event) for cursor, event in active if cursor in aborted_after_cursors]
                if cancelled:
                    for _, event in cancelled:
                        event.set()
                    return
                await asyncio.sleep(0.01)
            raise AssertionError("Jump did not cancel its outstanding forward request")

        await jump.wait_for()
        anchor_guid = await items.nth(1).get_attribute("data-guid")
        anchor = page.locator(f'[data-guid="{anchor_guid}"]')
        anchor_top = await anchor.evaluate("node => node.getBoundingClientRect().top")
        sends_before_jump = len(sends)
        fail_latest_next = True
        await click_jump()
        retry_latest = page.get_by_role("button", name="Retry latest")
        await retry_latest.wait_for()
        assert abs((await anchor.evaluate("node => node.getBoundingClientRect().top")) - anchor_top) < 2
        assert len(sends) == sends_before_jump
        await retry_latest.click()
        await page.get_by_test_id("thread-jump-latest").wait_for(state="detached")
        await page.wait_for_function("""() => {
            const node = document.querySelector('.chat-thread__scroll');
            return node && node.scrollHeight - node.scrollTop - node.clientHeight <= 24;
        }""")

        await quote.click()
        await scroll.evaluate("node => { node.scrollTop = 0; }")
        anchor_guid = await items.first.get_attribute("data-guid")
        anchor = page.locator(f'[data-guid="{anchor_guid}"]')
        anchor_top = await anchor.evaluate("node => node.getBoundingClientRect().top")
        await page.get_by_test_id("thread-load-earlier").click()
        await page.get_by_text("Yesterday's note from the phone", exact=True).wait_for()
        assert await items.count() == len(GOLDEN["items"]) + 99
        assert await items.first.get_attribute("data-guid") == "g-old-2"
        anchor_after = await anchor.evaluate("node => node.getBoundingClientRect().top")
        assert abs(anchor_after - anchor_top) <= 2, {
            "guid": await anchor.get_attribute("data-guid"),
            "before": anchor_top,
            "after": anchor_after,
            "scroll": await scroll.evaluate("node => [node.scrollTop,node.scrollHeight,node.clientHeight]"),
            "first": await items.first.get_attribute("data-guid"),
        }
        assert await page.get_by_test_id("thread-load-earlier").count() == 1

        await quote.click()
        await scroll.evaluate("node => { node.scrollTop = 0; }")
        jump = page.get_by_test_id("thread-jump-latest")
        await jump.wait_for()
        anchor_guid = await items.first.get_attribute("data-guid")
        anchor = page.locator(f'[data-guid="{anchor_guid}"]')
        anchor_top = await anchor.evaluate("node => node.getBoundingClientRect().top")
        hold_latest_next = True
        await click_jump()
        await latest_started.wait()
        hold_before_next = True
        await page.get_by_test_id("thread-load-earlier").click()
        await before_started.wait()
        before_release.set()
        await page.get_by_test_id("thread-load-earlier").wait_for(state="detached")
        assert await items.count() == len(GOLDEN["items"]) + 100
        assert await items.first.get_attribute("data-guid") == "g-old-1"
        assert [guid for guid in await items.evaluate_all("nodes => nodes.map(node => node.dataset.guid)") if guid.startswith("g-old-")] == [f"g-old-{index}" for index in range(1, 101)]
        assert abs((await anchor.evaluate("node => node.getBoundingClientRect().top")) - anchor_top) <= 2
        latest_release.set()
        await asyncio.sleep(0.1)
        await jump.wait_for()
        assert await page.get_by_text("Cancelled latest response", exact=True).count() == 0

        hold_latest_next = True
        latest_started.clear()
        latest_release.clear()
        await click_jump()
        await latest_started.wait()
        await scroll.hover()
        await scroll.evaluate("node => { node.scrollTop = Math.max(0, node.scrollHeight - node.clientHeight - 60); node.dataset.testScrollTop = String(node.scrollTop); node.dataset.testWheel = 'waiting'; node.addEventListener('wheel', () => { node.dataset.testWheel = 'seen'; }, { once: true }); }")
        await page.mouse.wheel(0, -120)
        await page.wait_for_function("""() => {
            const node = document.querySelector('.chat-thread__scroll');
            return node?.dataset.testWheel === 'seen' && Number(node.dataset.testScrollTop) > node.scrollTop;
        }""")
        await jump.wait_for()
        latest_release.set()
        await asyncio.sleep(0.1)
        await jump.wait_for()
        assert await page.get_by_text("Cancelled latest response", exact=True).count() == 0
        await click_jump()
        try:
            await page.get_by_test_id("thread-jump-latest").wait_for(state="detached", timeout=3000)
        except Exception:
            print("Jump diagnostic:", await jump.inner_text(), await jump.is_disabled(), thread_requests[-8:], await page.evaluate("JSON.parse(localStorage.getItem('mairon.desktop.thread.v1'))"), flush=True)
            raise
        assert await items.count() == len(GOLDEN["items"]), "Jump to latest must discard the older window"
        assert [request.get("before") for request in thread_requests if "before" in request][-2:] == ["v3:5:0", "v3:1:0"]

        await quote.click()
        await page.get_by_test_id("thread-jump-latest").wait_for()
        hold_before_next = True
        before_started.clear()
        before_release.clear()
        await page.get_by_test_id("thread-load-earlier").click()
        await before_started.wait()
        await push(thread_page(
            [thread_item("g-concurrent-append", base_ts + 700_000, "Concurrent forward append")],
            "cross-cursor",
        ))
        await page.get_by_text("Concurrent forward append", exact=True).wait_for()
        before_release.set()
        await page.locator('[data-guid="g-old-2"]').wait_for()
        await page.wait_for_function("""() => {
            const cache = JSON.parse(localStorage.getItem('mairon.desktop.thread.v1'));
            return cache?.after === 'cross-cursor' && cache?.before === 'v3:1:0';
        }""")
        cross_order = await items.evaluate_all("nodes => nodes.map(node => node.dataset.guid)")
        assert "g-concurrent-append" in cross_order
        assert [guid for guid in cross_order if guid.startswith("g-old-")] == [f"g-old-{index}" for index in range(2, 101)]

        hold_before_next = True
        before_started.clear()
        before_release.clear()
        await page.get_by_test_id("thread-load-earlier").click()
        await before_started.wait()
        await page.get_by_test_id("thread-jump-latest").click()
        await page.get_by_test_id("thread-jump-latest").wait_for(state="detached")
        assert await items.count() == len(GOLDEN["items"]) + 1
        assert await items.locator('[data-guid^="g-old-"]').count() == 0
        before_release.set()
        await asyncio.sleep(0.1)
        assert await items.locator('[data-guid^="g-old-"]').count() == 0, "late older response must be discarded after replacement"

        await quote.click()
        await page.get_by_test_id("thread-jump-latest").wait_for()
        stale_next_after = True
        await click_jump()
        await page.get_by_test_id("thread-jump-latest").wait_for(state="detached")
        await page.get_by_text("The conversation could not be fully synchronized", exact=False).wait_for()
        nonadvancing_next_after = True
        reset_next_after = True
        await pushed.put(thread_page(
            [thread_item("g-post-jump", base_ts + 500_000, "Post-jump update")],
            "drain-1",
            more=True,
        ))
        await page.get_by_text("Post-jump update", exact=True).wait_for()
        await pushed.put(thread_page([], "drain-2", more=True))
        await pushed.put(thread_page(
            [thread_item("g-drain-final", base_ts + 600_000, "Final drained update")],
            "drain-3",
        ))
        await page.get_by_text("Final drained update", exact=True).wait_for()
        await page.wait_for_function("""() => JSON.parse(localStorage.getItem('mairon.desktop.thread.v1'))?.after === 'drain-3'""")
        drain_requests = {request.get("after"): request for request in thread_requests if request.get("after") in {"drain-1", "drain-2"}}
        assert set(drain_requests) == {"drain-1", "drain-2"}, drain_requests
        assert "wait_ms" not in drain_requests["drain-1"]
        assert "wait_ms" not in drain_requests["drain-2"]
        await page.get_by_text("The conversation could not be fully synchronized", exact=False).wait_for()
        await page.wait_for_function("""() => JSON.parse(localStorage.getItem('mairon.desktop.thread.v1'))?.after === 'drain-3'""")
        assert await page.locator('[data-guid="g-drain-final"]').count() == 1
        await page.get_by_text("The conversation could not be loaded.", exact=True).wait_for()
        assert len(clean_reads) == 1, clean_reads
        await asyncio.sleep(0.5)
        assert len(clean_reads) == 1, "failed reset recovery must wait for an explicit retry"
        await page.get_by_role("button", name="Retry latest").click()
        await wait_clean_reads(2)
        await asyncio.sleep(0.5)
        assert len(clean_reads) == 2, "a repeated reset during recovery must stop until another explicit retry"
        assert await page.locator('[data-guid="g-repeated-reset-payload"]').count() == 0
        await page.get_by_role("button", name="Retry latest").click()
        await wait_clean_reads(3)
        await asyncio.sleep(0.5)
        assert len(clean_reads) == 3, "a stale clean head must stop until another explicit retry"
        assert await page.locator('[data-guid="g-stale-clean-payload"]').count() == 0
        await page.get_by_role("button", name="Retry latest").click()
        await wait_clean_reads(4)
        await page.get_by_text("Clean conversation head", exact=True).wait_for()
        assert len(clean_reads) == 4 and all("after" not in request and "before" not in request for request in clean_reads), clean_reads
        assert await page.get_by_text("Unvalidated reset payload", exact=True).count() == 0
        reset_rows = await items.evaluate_all("nodes => nodes.map(node => node.dataset.guid)")
        assert "g-clean-head" in reset_rows
        assert not any(guid.startswith("g-old-") or guid.startswith("g-drain-") or guid in {
            "g-reset-payload", "g-repeated-reset-payload", "g-stale-clean-payload"
        } for guid in reset_rows), reset_rows

        # A message typed elsewhere appears without a reload, with an image through the guid media op.
        await push(thread_page(
            [thread_item("g-ext-2", base_ts + 400_000, "Typed on my laptop", attachments=[{"id": "att-2", "kind": "image", "name": "photo.png", "mime": "image/png", "size": len(IMAGE)}])],
            "v3:42:0a1b", more=True))
        await page.get_by_text("Typed on my laptop", exact=True).wait_for()
        await page.locator('[data-guid="g-ext-2"] img').wait_for()
        assert media_requests and media_requests[-1]["guid"] == "g-ext-2" and media_requests[-1]["attachment"] == "att-2"

        # has_more makes the client ask again at once from the advanced cursor; the second page
        # carries the real row for the placeholder turn (same turn id), so nothing duplicates.
        real = copy.deepcopy(GOLDEN["items"][-1])
        real["guid"] = "g-real-2"
        await push(thread_page([real], "v3:43:0a1b"))
        await page.locator('[data-guid="g-real-2"]').wait_for()
        assert await page.get_by_text("Follow up on the relay failures", exact=True).count() == 1
        afters = [request["after"] for request in thread_requests if "after" in request]
        assert "cross-cursor" in afters
        assert afters[-2:] == ["v3:42:0a1b", "v3:43:0a1b"], afters
        drained_requests = [request for request in thread_requests if request.get("after") in drain_cursors]
        assert drained_requests, (drain_cursors, afters)
        assert all("wait_ms" not in request for request in drained_requests), drained_requests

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
        assert second_order == [guid for guid in first_order if not guid.startswith("g-old-")], (second_order, first_order)
        assert not any(guid.startswith("g-old-") for guid in first_order), first_order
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

        # Reload preserves an existing pairing's draft. A later verified revision
        # change clears its composer and keeps the old uncertain ID on its old scope.
        old_pair_draft = "Keep this only for the current pairing"
        await page.locator("textarea.chat-composer__input").fill(old_pair_draft)
        await page.evaluate("""() => {
            const key = 'mairon.desktop.chat.v1';
            const turns = JSON.parse(localStorage.getItem(key) || '{}');
            turns.instinct = [...(turns.instinct || []), {
                id: 'uncertain-old-pair', lane: 'instinct', text: 'Uncertain old pairing send',
                state: 'uncertain', createdAt: 1765739000000, revision: 'synthetic-instinct-revision'
            }];
            localStorage.setItem(key, JSON.stringify(turns));
        }""")
        await page.reload()
        await page.get_by_role("button", name="Chat").click()
        await page.get_by_text("Clean conversation head", exact=True).wait_for()
        assert await page.locator("textarea.chat-composer__input").input_value() == old_pair_draft
        await page.get_by_text("Uncertain old pairing send", exact=True).wait_for()
        sends_before_pairing_change = len(sends)
        current_revision = "synthetic-instinct-revision-next"
        current[:] = [thread_item("g-new-pair-head", base_ts + 900_000, "New pairing conversation")]
        current_after = "new-pair-cursor"
        await page.get_by_label("Refresh destinations").click()
        await page.get_by_text("New pairing conversation", exact=True).wait_for()
        await page.wait_for_function("""() => {
            const composer = JSON.parse(localStorage.getItem('mairon.desktop.composer.v1') || '{}');
            return !composer.drafts?.instinct && !composer.quotes?.instinct;
        }""")
        assert await page.locator("textarea.chat-composer__input").input_value() == ""
        assert await page.get_by_text(old_pair_draft, exact=True).count() == 0
        assert await page.get_by_text("Uncertain old pairing send", exact=True).count() == 0
        persisted_turns = await page.evaluate("JSON.parse(localStorage.getItem('mairon.desktop.chat.v1'))")
        retained = next(turn for turn in persisted_turns["instinct"] if turn["id"] == "uncertain-old-pair")
        assert retained["state"] == "uncertain" and retained["revision"] == "synthetic-instinct-revision"
        assert await page.get_by_label("Send message").is_disabled()
        assert len(sends) == sends_before_pairing_change, "a draft from the retired pairing was sent to the new destination"

        # An epoch transition invalidates an older in-flight page and every cached quote excerpt.
        await page.wait_for_function("""() => JSON.parse(localStorage.getItem('mairon.desktop.thread.v1') || '{}')?.after === 'new-pair-cursor'""")
        await wait_for_active_after_cursor("new-pair-cursor")
        assert pushed.empty(), "the epoch setup must not be consumed by a stale queued poll"
        old_parent = thread_item("g-epoch-parent", base_ts + 910_000, "Old epoch parent")
        old_child = thread_item("g-epoch-child", base_ts + 920_000, "Old epoch reply",
                                reply_to={"guid": old_parent["guid"], "excerpt": "Old cached quote excerpt"})
        await push(thread_page([old_parent, old_child], "epoch-setup-cursor", epoch=current_epoch))
        old_child_row = page.locator('[data-guid="g-epoch-child"]')
        await old_child_row.wait_for()
        old_quote = old_child_row.locator(".chat-message__quoted-text")
        await old_quote.wait_for()
        assert await old_quote.inner_text() == "Old cached quote excerpt"
        await page.wait_for_function("""() => {
            const cache = JSON.parse(localStorage.getItem('mairon.desktop.thread.v1') || '{}');
            return JSON.stringify(cache).includes('Old cached quote excerpt');
        }""")
        await wait_for_active_after_cursor("epoch-setup-cursor")
        assert pushed.empty(), "the epoch transition must target the current cursor poll"

        hold_before_next = True
        before_started.clear()
        before_release.clear()
        before_completed.clear()
        await page.get_by_test_id("thread-load-earlier").click()
        await before_started.wait()
        epoch_clean_next = True
        next_epoch = "epoch-change-synthetic"
        await push(thread_page(
            [thread_item("g-epoch-payload", base_ts + 930_000, "Unvalidated epoch delta")],
            "epoch-transition-cursor",
            epoch=next_epoch,
        ))
        await page.get_by_text("Fresh head after epoch change", exact=True).wait_for()
        assert await page.locator('[data-guid="g-epoch-payload"]').count() == 0
        assert await page.get_by_text("Old cached quote excerpt", exact=True).count() == 0
        before_release.set()
        await before_completed.wait()
        await page.wait_for_function("""() => {
            const cache = JSON.parse(localStorage.getItem('mairon.desktop.thread.v1') || '{}');
            return cache?.scope === 'synthetic-instinct-revision-next'
                && cache?.epoch === 'epoch-change-synthetic'
                && cache?.after === 'epoch-clean-cursor';
        }""")
        epoch_cache = await page.evaluate("JSON.parse(localStorage.getItem('mairon.desktop.thread.v1'))")
        assert set(epoch_cache["items"].keys()) == {"g:g-epoch-clean-head"}, epoch_cache["items"].keys()
        assert "Old cached quote excerpt" not in json.dumps(epoch_cache)
        assert all("after" not in request and "before" not in request for request in epoch_clean_reads), epoch_clean_reads
        assert len(epoch_clean_reads) == 1, epoch_clean_reads

        # A transient unsupported response must leave the verified matching-scope
        # transcript visible and allow the existing forward poll to recover.
        composer = page.locator("textarea.chat-composer__input")
        draft = "Keep this draft through a transient poll error"
        unsupported_seen.clear()
        recovery_poll_started.clear()
        await composer.fill(draft)
        assert await composer.input_value() == draft
        await asyncio.wait_for(wait_for_active_after_cursor("epoch-clean-cursor"), timeout=8)
        unsupported_after_cursor = "epoch-clean-cursor"
        await push(thread_page(
            [thread_item("g-epoch-clean-head", base_ts + 880_000, "Unseen update rejected by transient poll error")],
            "rejected-update-cursor",
            epoch=current_epoch,
        ))
        await asyncio.wait_for(unsupported_seen.wait(), timeout=8)
        await page.get_by_text("The conversation could not be fully synchronized", exact=False).wait_for()
        assert await items.count() == 1, "a transient 400 hid the last verified transcript"
        assert await composer.input_value() == draft
        await asyncio.wait_for(recovery_poll_started.wait(), timeout=8)
        await push(thread_page(
            [thread_item("g-epoch-clean-head", base_ts + 880_000, "Recovered after transient poll error")],
            "reconnected-cursor",
            epoch=current_epoch,
        ))
        await page.get_by_text("Recovered after transient poll error", exact=True).wait_for()
        await page.get_by_text("The conversation could not be fully synchronized", exact=False).wait_for(state="detached")
        assert await composer.input_value() == draft

        # A cold unsupported relay still uses legacy mode until the owner retries
        # destination discovery; that explicit action retries thread support once.
        await page.evaluate("localStorage.removeItem('mairon.desktop.thread.v1')")
        cold_head_reads_before = sum(
            1 for request in thread_requests if "after" not in request and "before" not in request
        )
        cold_unsupported_next = True
        unsupported_seen.clear()
        await page.reload()
        await page.get_by_role("button", name="Chat").click()
        await asyncio.wait_for(unsupported_seen.wait(), timeout=8)
        assert await page.get_by_test_id("thread-item").count() == 0
        await composer.fill(draft)
        assert await composer.input_value() == draft

        # A temporary cold head failure followed by an unsupported Retry latest
        # must return the user to the available legacy transcript.
        retry_head_failed.clear()
        fail_latest_next = True
        await page.get_by_label("Refresh destinations").click()
        await asyncio.wait_for(retry_head_failed.wait(), timeout=8)
        await page.get_by_text("The conversation could not be loaded.", exact=True).wait_for()
        cold_unsupported_next = True
        unsupported_seen.clear()
        await page.get_by_role("button", name="Retry latest").click()
        await asyncio.wait_for(unsupported_seen.wait(), timeout=8)
        assert await page.get_by_test_id("thread-item").count() == 0
        await page.get_by_text("Please summarize the thread", exact=True).wait_for()
        assert await composer.input_value() == draft

        # A destination outage followed by the visible Retry keeps that intent
        # alive while a periodic destination read supersedes the held request.
        fail_lanes_next = True
        await page.get_by_label("Refresh destinations").click()
        await page.get_by_text("Destinations are unavailable. Drafts stay on this computer.", exact=True).wait_for()
        hold_lanes_next = True
        held_retry_lanes.clear()
        release_retry_lanes.clear()
        overlapped_lane_read.clear()
        await page.get_by_role("button", name="Retry", exact=True).click()
        await asyncio.wait_for(held_retry_lanes.wait(), timeout=5)
        await asyncio.wait_for(overlapped_lane_read.wait(), timeout=20)
        await page.get_by_text("Recovered after transient poll error", exact=True).wait_for()
        assert await composer.input_value() == draft
        release_retry_lanes.set()
        await asyncio.wait_for(released_retry_lanes.wait(), timeout=5)
        cold_head_reads_after = sum(
            1 for request in thread_requests if "after" not in request and "before" not in request
        )
        assert cold_head_reads_after - cold_head_reads_before == 4, thread_requests[-6:]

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


asyncio.run(run())
asyncio.run(run_thread())
