"""Synthetic Playwright coverage for Queue and supervisor tasks.

All chat and work API calls are intercepted. No task reaches a real host.
"""
import argparse
import asyncio
import json
import os
import re
import time

from playwright.async_api import async_playwright

parser = argparse.ArgumentParser()
parser.add_argument("--port", type=int, default=18799)
BASE = os.environ.get("MAIRON_TEST_BASE", f"http://127.0.0.1:{parser.parse_args().port}/")

HEAD = "a" * 40


def card(title, *, needs=False, decisions=True, decision=None, draft=False):
    return {
        "repository": "synthetic/repo",
        "title": title,
        "head": HEAD,
        "url": "https://github.com/synthetic/repo/pull/1",
        "number": 1,
        "decisions": decisions,
        "needsDecision": needs,
        "decision": decision,
        "workflow": "Synthetic review",
        "evidence": [],
        "draft": draft,
    }


async def new_page(browser):
    context = await browser.new_context(service_workers="block")
    page = await context.new_page()
    page.set_default_timeout(5000)
    return context, page


async def install_routes(page, *, jobs=None, cards=None, list_mode="ok", submit=None, cmux=None):
    state = {"list_calls": 0, "submissions": [], "cmux_saves": [], "cmux_get_calls": 0}
    jobs = jobs or []
    cards = cards or []
    cmux = cmux or {"config_state": "unconfigured", "config_revision": 0, "workspaces": []}

    async def route(request):
        path = request.request.url.split("?", 1)[0]
        if path.endswith("/v1/cmux") and request.request.method == "GET":
            state["cmux_get_calls"] += 1
            call = state["cmux_get_calls"]
            if call in cmux.get("fail_get_calls", []):
                await request.fulfill(status=503, json={"error": "synthetic cmux unavailable"})
                return
            if call in cmux.get("conflict_get_calls", []):
                await request.fulfill(json={
                    "config_state": "ready", "state": "authorization_changed",
                    "config_revision": cmux["config_revision"] + 1,
                    "observed_at": int(time.time()), "workspaces": [],
                })
                return
            if cmux.get("refresh_status_on_second_get") and call > 1:
                for row in cmux["workspaces"]:
                    if row.get("status") is not None:
                        row["status_state"] = "fresh"
                        row["status_observed_at"] = int(time.time())
            await request.fulfill(
                json={
                    "config_state": cmux["config_state"],
                    "state": "unconfigured" if cmux["config_state"] == "unconfigured" else ("partial" if cmux["workspaces"] else "empty"),
                    "config_revision": cmux["config_revision"],
                    "observed_at": int(time.time()),
                    "workspaces": cmux["workspaces"],
                }
            )
            return
        body = request.request.post_data_json or {}
        if path.endswith("/v1/cmux") and body.get("op") == "authorize":
            state["cmux_saves"].append(dict(body))
            if body.get("expected_revision") != cmux["config_revision"]:
                await request.fulfill(status=409, json={"error": "configuration_changed"})
                return
            cmux["config_revision"] += 1
            cmux["config_state"] = "ready"
            cmux["workspaces"] = [
                {**item, "status": "No unread alerts", "attention": "clear", "branch": None,
                 "latest_activity_at": None, "status_state": "fresh",
                 "status_observed_at": int(time.time()), "reason": None}
                for item in body["workspaces"]
            ]
            await request.fulfill(
                json={
                    "config_state": "ready",
                    "config_revision": cmux["config_revision"],
                    "workspaces": body["workspaces"],
                }
            )
            return
        op = body.get("op")
        if path.endswith("/v1/work"):
            if op == "list":
                state["list_calls"] += 1
                mode = list_mode(state["list_calls"]) if callable(list_mode) else list_mode
                if mode == "hold":
                    await request.abort()
                elif mode == "offline":
                    await request.fulfill(status=503, json={"error": "synthetic offline"})
                else:
                    await request.fulfill(json={"jobs": jobs})
            elif op == "submit":
                state["submissions"].append(dict(body))
                if submit:
                    result = submit(len(state["submissions"]), body)
                    if result == "uncertain":
                        await request.fulfill(status=502, json={"error": "synthetic acceptance unknown"})
                        return
                    job = result
                else:
                    job = {"id": body["id"], "host": body["host"], "kind": body["kind"],
                           "payload": body["payload"], "status": "queued", "updated_at": 1,
                           "evidence": []}
                state["accepted_job"] = job
                await request.fulfill(json={"job": job})
            else:
                await request.fulfill(status=400, json={"error": "unexpected work operation"})
            return
        if op == "reviews":
            await request.fulfill(json={"cards": cards, "history": [], "errors": []})
        elif op == "lanes":
            await request.fulfill(json={"lanes": [
                {"id": "instinct", "name": "Instinct", "kind": "imessage", "online": True, "attachments": True},
                {"id": "mac", "name": "Mac", "kind": "https", "online": True, "attachments": True},
            ]})
        else:
            await request.fulfill(status=400, json={"error": "unexpected chat operation"})

    await page.route("**/v1/**", route)
    return state


async def main():
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel="chrome", headless=True, args=["--disable-gpu"])
        errors = []

        # A verified empty response distinguishes zero from loading or failure.
        context, page = await new_page(browser)
        page.on("pageerror", lambda error: errors.append(str(error)))
        await install_routes(page, jobs=[], cards=[])
        await page.goto(BASE)
        await page.get_by_role("button", name="Queue", exact=True).click()
        await page.get_by_text("Supervisor confirms no tracked jobs are running.").wait_for()
        assert await page.get_by_text("No explicit human decisions are waiting on the current pull request revisions.").count() == 1
        await context.close()

        # Queue list selection is read-only and resolves the same ID against current data.
        context, page = await new_page(browser)
        running = {"id": "current-job-1", "host": "linux", "kind": "check", "status": "running",
                   "payload": "Run controlled queue checks", "updated_at": int(time.time()),
                   "instinct_note": "Reported that checks are underway"}
        state = await install_routes(page, jobs=[running], list_mode=lambda n: "ok" if n == 1 else "offline")
        await page.goto(BASE)
        await page.get_by_role("button", name="Queue", exact=True).click()
        row = page.get_by_text("Run controlled queue checks", exact=True)
        group = page.locator("summary").filter(has_text="Running now")
        await row.wait_for()
        await group.click()
        assert not await row.is_visible()
        await group.click()
        await row.click()
        detail = page.get_by_role("region", name="Tracked task detail")
        await detail.get_by_text("current-job-1", exact=True).wait_for()
        assert "linux" in await detail.inner_text()
        assert "Reported that checks are underway" in await detail.inner_text()
        assert not state["submissions"]
        await page.get_by_role("button", name="Refresh").click()
        await detail.get_by_text("Stale supervisor snapshot", exact=True).wait_for()
        await page.set_viewport_size({"width": 390, "height": 844})
        assert await detail.is_visible()
        await detail.get_by_role("button", name="Back to task list").click()
        assert not await detail.is_visible()
        await row.wait_for()
        await context.close()

        # Every terminal job in a snapshot remains reachable, newest first.
        context, page = await new_page(browser)
        outcomes = [
            {"id": f"outcome-{n}", "host": "linux", "kind": "agent",
             "status": ["complete", "failed", "stopped"][n % 3],
             "payload": f"Outcome {n}", "updated_at": n}
            for n in (2, 7, 1, 6, 3, 5, 4)
        ]
        state = await install_routes(page, jobs=outcomes)
        await page.goto(BASE)
        await page.get_by_role("button", name="Queue", exact=True).click()
        results = page.locator("details").filter(has=page.locator("summary").filter(has_text="Recent outcomes"))
        await results.get_by_text("Outcome 7", exact=True).wait_for()
        assert await results.locator("button strong").all_text_contents() == [
            f"Outcome {n}" for n in range(7, 0, -1)
        ]
        await results.get_by_text("Outcome 1", exact=True).click()
        await page.get_by_role("region", name="Tracked task detail").get_by_text("outcome-1", exact=True).wait_for()
        assert not state["submissions"]
        await context.close()

        # The Queue shows only an unresolved owner request on the current head.
        current = card("Human decision on current head", needs=True)
        routine = card("Routine review", needs=False)
        repo_disabled = card("Repository decisions disabled", needs=True, decisions=False)
        already_done = card("Already resolved", needs=True, decision="approved")
        context, page = await new_page(browser)
        state = await install_routes(page, jobs=[], cards=[current, routine, repo_disabled, already_done])
        await page.goto(BASE)
        await page.get_by_role("button", name="Queue", exact=True).click()
        await page.get_by_role("button", name=re.compile("Human decision on current head")).wait_for()
        assert await page.get_by_role("button", name=re.compile("Routine review")).count() == 0
        assert await page.get_by_role("button", name=re.compile("Repository decisions disabled")).count() == 0
        assert await page.get_by_role("button", name=re.compile("Already resolved")).count() == 0
        assert await page.locator(".stat").filter(has_text="Decisions").count() == 1
        assert "Supervisor-tracked jobs only" in await page.locator(".content").inner_text()
        assert "Chat conversations and work outside this supervisor are not counted here." in await page.locator(".content").inner_text()
        await context.close()

        # Explicit cmux authorization stays separate; rows are a read-only
        # activity feed (branch, latest activity, attention) with no terminal text.
        context, page = await new_page(browser)
        authorized_workspace = {
            "id": "00000000-0000-4000-8000-000000000001",
            "label": "Build machine",
            "status": "Needs attention",
            "attention": "needs_attention",
            "branch": "feature/synthetic",
            "latest_activity_at": int(time.time()) - 120,
            "status_state": "fresh",
            "status_observed_at": int(time.time()),
            "reason": None,
        }
        await install_routes(
            page,
            jobs=[],
            cards=[current],
            cmux={"config_state": "ready", "config_revision": 4, "workspaces": [authorized_workspace]},
        )
        await page.goto(BASE)
        await page.get_by_role("button", name="Queue", exact=True).click()
        await page.get_by_text("Build machine", exact=True).wait_for()
        assert await page.get_by_text("CMUX status · Needs attention", exact=True).count() == 1
        assert await page.get_by_text("Branch feature/synthetic", exact=False).count() == 1
        assert await page.locator(".stat").filter(has_text="Decisions").count() == 1
        assert "no terminal text or commands" in (await page.locator(".content").inner_text()).lower()
        status_name = re.compile(r"CMUX workspace Build machine.*CMUX status · Needs attention")
        await page.get_by_role("status", name=status_name).wait_for()
        await context.close()

        # Explicit local authorization writes only the chosen UUID, removes it
        # with a revision check, and never treats status failure as a new count.
        context, page = await new_page(browser)
        state = await install_routes(page, jobs=[], cards=[])
        await page.goto(BASE)
        await page.get_by_role("button", name="Queue", exact=True).click()
        await page.get_by_role("button", name="Manage cmux workspace access").click()
        await page.get_by_label("cmux workspace ID").fill("00000000-0000-4000-8000-000000000002")
        await page.get_by_label("Workspace label").fill("Linux tools")
        await page.get_by_role("button", name="Authorize workspace").click()
        await page.get_by_text("Linux tools", exact=True).wait_for()
        assert await page.get_by_text("CMUX status · No unread alerts", exact=True).count() == 1
        assert len(state["cmux_saves"]) == 1
        assert state["cmux_saves"][0]["expected_revision"] == 0
        assert state["cmux_saves"][0]["workspaces"] == [
            {"id": "00000000-0000-4000-8000-000000000002", "label": "Linux tools"}
        ]
        await page.get_by_role("button", name="Remove Linux tools").click()
        await page.get_by_text("No cmux workspaces are authorized.", exact=True).wait_for()
        assert len(state["cmux_saves"]) == 2
        assert state["cmux_saves"][1]["expected_revision"] == 1
        assert state["cmux_saves"][1]["workspaces"] == []
        await context.close()

        # A saved full list survives a failed status read and remains safe to edit.
        context, page = await new_page(browser)
        state = await install_routes(
            page, jobs=[], cards=[],
            cmux={"config_state": "unconfigured", "config_revision": 0, "workspaces": [],
                  "fail_get_calls": [2]},
        )
        await page.goto(BASE)
        await page.get_by_role("button", name="Queue", exact=True).click()
        await page.get_by_role("button", name="Manage cmux workspace access").click()
        first = {"id": "00000000-0000-4000-8000-000000000002", "label": "First"}
        second = {"id": "00000000-0000-4000-8000-000000000003", "label": "Second"}
        await page.get_by_label("cmux workspace ID").fill(first["id"])
        await page.get_by_label("Workspace label").fill(first["label"])
        await page.get_by_role("button", name="Authorize workspace").click()
        await page.get_by_text("cmux status could not be refreshed", exact=False).wait_for()
        await page.get_by_text("First", exact=True).wait_for()
        await page.get_by_label("cmux workspace ID").fill(second["id"])
        await page.get_by_label("Workspace label").fill(second["label"])
        await page.get_by_role("button", name="Authorize workspace").click()
        await page.get_by_text("Second", exact=True).wait_for()
        assert len(state["cmux_saves"]) == 2
        assert state["cmux_saves"][1]["expected_revision"] == 1
        assert state["cmux_saves"][1]["workspaces"] == [first, second]
        await context.close()

        # A concurrent revision response disables full-list replacement until refreshed.
        context, page = await new_page(browser)
        state = await install_routes(
            page, jobs=[], cards=[],
            cmux={"config_state": "ready", "config_revision": 3, "workspaces": [authorized_workspace],
                  "conflict_get_calls": [2]},
        )
        await page.goto(BASE)
        await page.get_by_role("button", name="Queue", exact=True).click()
        await page.get_by_text("Build machine", exact=True).wait_for()
        await page.get_by_role("button", name="Refresh").click()
        await page.get_by_text("Workspace authorization changed during refresh", exact=False).wait_for()
        manage = page.get_by_role("button", name="Manage cmux workspace access")
        assert not await manage.is_enabled()
        assert await page.get_by_label("cmux workspace ID").count() == 0
        assert state["cmux_saves"] == []
        await context.close()

        # Initial supervisor read remains visibly loading until the response arrives.
        context, page = await new_page(browser)
        gate = asyncio.Event()
        state = await install_routes(page, jobs=[], cards=[], list_mode=lambda _call: "hold")
        async def hold_list(route):
            body = route.request.post_data_json
            if route.request.url.endswith("/v1/work") and body.get("op") == "list":
                await gate.wait()
                await route.fulfill(json={"jobs": []})
            else:
                await route.fallback()
        # Install a higher-priority route for this request only.
        await page.route("**/v1/work", hold_list)
        await page.goto(BASE)
        await page.get_by_role("button", name="Queue", exact=True).click()
        await page.get_by_text("Loading supervisor-tracked jobs…").wait_for()
        gate.set()
        await page.get_by_text("Supervisor confirms no tracked jobs are running.").wait_for()
        await context.close()

        # First read succeeds with a running job. The next read fails and preserves
        # the last snapshot with an explicit stale marker.
        context, page = await new_page(browser)
        job = {"id": "synthetic-job-1", "host": "Mac", "kind": "check", "payload": "test",
               "status": "running", "updated_at": 1, "evidence": []}
        state = await install_routes(page, jobs=[job], cards=[], list_mode=lambda call: "ok" if call == 1 else "offline")
        await page.goto(BASE)
        await page.get_by_role("button", name="Queue", exact=True).click()
        await page.get_by_role("button", name=re.compile("Run checks")).wait_for()
        await page.get_by_role("button", name="Refresh").click()
        await page.get_by_text("Showing the last verified supervisor snapshot. It may be out of date.").wait_for()
        assert await page.get_by_text("No running jobs in the last verified snapshot.").count() == 0
        await context.close()

        # An initial failure cannot be mistaken for verified-empty.
        context, page = await new_page(browser)
        await install_routes(page, jobs=[], cards=[], list_mode="offline")
        await page.goto(BASE)
        await page.get_by_role("button", name="Queue", exact=True).click()
        await page.get_by_text("Supervisor status is unavailable. No empty state can be verified yet.").wait_for()
        assert await page.get_by_text("Running jobs could not be checked.").count() == 1
        await context.close()

        # Chat has no task shortcut. Starting a tracked task from Queue opens
        # the existing worker/action form and accepts the same saved request ID on retry.
        context, page = await new_page(browser)
        failures = []
        def submit_once(count, body):
            if count == 1:
                return "uncertain"
            return {"id": body["id"], "host": body["host"], "kind": body["kind"],
                    "payload": body["payload"], "status": "queued", "updated_at": 2,
                    "evidence": []}
        state = await install_routes(page, jobs=[], cards=[], submit=submit_once)
        await page.goto(BASE)
        nav = page.locator("nav button")
        assert [await item.get_attribute("aria-label") for item in await nav.all()] == ["Chat", "Queue", "Cards", "History"]
        chat = page.get_by_role("button", name="Chat", exact=True)
        assert await chat.get_attribute("aria-current") == "page"
        assert await page.locator(".chatMount").is_visible()
        await page.get_by_role("button", name="Queue", exact=True).click()
        assert not await page.locator(".chatMount").is_visible()
        await page.reload()
        assert await chat.get_attribute("aria-current") == "page"
        assert await page.get_by_role("button", name="Start tracked task").count() == 0
        await page.get_by_role("button", name="Queue", exact=True).click()
        await page.get_by_role("button", name="New task").click()
        await page.get_by_role("heading", name="Start a tracked task").wait_for()
        await page.get_by_label("Worker").select_option("mac")
        await page.get_by_label("Action").select_option("recovery")
        await page.get_by_label("Work description").fill("synthetic tracked task")
        await page.get_by_role("button", name="Start task").click()
        await page.get_by_text("Acceptance unconfirmed. Retry uses the same saved request ID.").wait_for()
        await page.get_by_role("button", name="Retry saved task").click()
        await page.get_by_text("queued", exact=True).wait_for()
        assert len(state["submissions"]) == 2
        first, second = state["submissions"]
        assert first["id"] == second["id"]
        assert first["payload"] == second["payload"] == "synthetic tracked task"
        assert first["host"] == second["host"] == "mac"
        assert first["kind"] == second["kind"] == "recovery"
        assert not state["accepted_job"]["id"] == ""
        await page.keyboard.press("Escape")
        await page.get_by_role("button", name="Chat", exact=True).click()
        assert await page.get_by_role("button", name="Start tracked task").count() == 0
        assert await page.locator("textarea.chat-composer__input").count() == 1
        await context.close()

        assert not errors, errors
        print("Synthetic browser Queue passed: Chat-first launch/reload, loading, verified-empty, explicit-only decisions, stale/offline supervisor states, and stable-ID task acceptance/retry.")
        await browser.close()


asyncio.run(main())
