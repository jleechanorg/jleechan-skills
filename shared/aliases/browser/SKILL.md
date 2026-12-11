---
name: browser
description: Use when the user invokes /browser or $browser for an authorized browser task.
---

Read [the canonical browser-control skill](../browser-control/SKILL.md) completely and apply it to the request using the current runtime’s supported tools and permission boundaries. A skill alias does not grant new tool access.

When reading this alias in the source repository rather than an installed
canonical package root, resolve `../../../.claude/skills/browser-control/SKILL.md`
instead. Use the path appropriate to the inspected package location.

Keep browser automation headless by default. Use cookie transfer only with explicit authorization for the requested authenticated content. For deterministic app testing, CI, isolated profiles, traces, video or multi-browser coverage, follow ../playwright-ui-testing/SKILL.md.

For authenticated web portals when `aside-mcp` (`browser_profiles` -> `repl`) or `aside` CLI is available, follow [aside-browser-default](../aside-browser-default/SKILL.md) in background mode instead of stopping on a Chrome-only `browser` subagent (`Could not find DevToolsActivePort`). If a portal lands on a login screen with a pre-filled email/account (for example Apple ID / App Store Connect), click `Continue`; if Aside autofills the password, submit `Sign In` once. Stop if `Continue` reveals an empty password field, Passkey, or CAPTCHA, or if submitting `Sign In` produces rejected credentials, CAPTCHA, Passkey, or a 2FA challenge.
