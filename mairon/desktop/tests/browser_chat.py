"""Synthetic Playwright coverage for desktop chat. Every /v1 request is intercepted."""

import asyncio
import base64
import os
import re
from pathlib import Path

from playwright.async_api import async_playwright


ROOT = Path(__file__).parent
BASE = os.environ.get("MAIRON_TEST_BASE", "http://127.0.0.1:18799/")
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
            channel="chrome", headless=True, args=["--disable-gpu"]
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
                            {"id": "instinct", "name": "Instinct", "kind": "imessage", "online": True, "attachments": True},
                            {"id": "mac", "name": "Mac", "kind": "https", "online": True, "attachments": True},
                            {"id": "linux", "name": "Linux", "kind": "https", "online": False, "attachments": False},
                        ]
                    }
                )
                return

            if op == "reviews":
                await request.fulfill(json={"cards": [], "history": [], "errors": []})
                return

            if op == "send":
                identifier = body["id"]
                send_requests.append(body)
                send_counts[identifier] = send_counts.get(identifier, 0) + 1
                if send_counts[identifier] != 1:
                    violations.append("duplicate send: " + identifier)
                if lane not in ("instinct", "mac", "linux"):
                    violations.append("unknown recipient lane")
                if lane == "linux":
                    violations.append("offline lane received a send")

                attachment = body.get("attachment")
                if attachment:
                    decoded = base64.b64decode(attachment["data"], validate=True)
                    expected = {
                        "portrait.png": (IMAGE, "image"),
                        "clip.webm": (VIDEO, "video"),
                        "notes.txt": (b"synthetic file", "file"),
                    }.get(attachment["name"])
                    if not expected or decoded != expected[0] or attachment["kind"] != expected[1]:
                        violations.append("outbound attachment bytes or kind mismatched")
                    if attachment["name"] == "notes.txt":
                        file_upload_sent.set()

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

        # An offline recipient keeps a local queued draft that can be canceled.
        await page.get_by_role("tab", name=re.compile("^Linux")).click()
        await box.fill("offline queue cancellation")
        await page.locator(".chat-composer__send").click()
        await page.get_by_text("offline queue cancellation", exact=True).wait_for()
        await page.get_by_role("button", name="Cancel").click()
        assert not await page.get_by_text("offline queue cancellation", exact=True).count()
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

        # Switch lane and send a video. Replies and media must stay on that lane.
        await page.get_by_role("tab", name=re.compile("^Mac")).click()
        await box.fill("Video note")
        await page.locator("input[type=file]").set_input_files(
            {"name": "clip.webm", "mimeType": "video/webm", "buffer": VIDEO}
        )
        await page.locator(".chat-composer__send").click()
        await page.get_by_text("Video note", exact=True).wait_for()
        await page.get_by_text("Reply to mac: Video note", exact=True).wait_for()
        # Send a file-only note with an empty body.
        await page.get_by_role("tab", name=re.compile("^Instinct")).click()
        await page.locator("input[type=file]").set_input_files(
            {"name": "notes.txt", "mimeType": "text/plain", "buffer": b"synthetic file"}
        )
        await page.locator(".chat-composer__send").click()
        await asyncio.wait_for(file_upload_sent.wait(), timeout=3)
        await page.get_by_text("Reply to instinct: notes.txt", exact=True).wait_for()
        assert len(sent) == 3, list(sent.values())
        assert {item["lane"] for item in sent.values()} == {"instinct", "mac"}
        assert sorted(item["attachment"]["kind"] for item in sent.values()) == ["file", "image", "video"]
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
        assert len(sent) == 4
        await browser.close()


asyncio.run(run())
