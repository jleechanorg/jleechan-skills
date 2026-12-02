---
description: Control real websites and authenticated browser sessions, inspect pages, complete approved UI flows, or troubleshoot browser automation. Uses Aside in background on an agent-owned profile, permits continuing its visible session when explicitly authorized, and uses isolated headless Chromium otherwise. Routes deterministic app testing to playwright-ui-testing.
type: skill
execution_mode: immediate
---

# /browser [task]

Read `${CLAUDE_HOME:-$HOME/.claude}/skills/browser-control/SKILL.md` (or discover `browser-control/SKILL.md`) and execute the workflow for `$ARGUMENTS`. Use the cookie-transfer recipe only when the user has explicitly authorized access to the requested authenticated content.

Keep browser automation headless by default; follow browser-control for explicitly authorized visible automation and agent-owned Aside session continuity.

Use the installed `playwright-ui-testing` skill only when the task is deterministic UI testing, CI, isolated profiles, traces, video, or multi-browser coverage.
