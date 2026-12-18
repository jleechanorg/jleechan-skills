---
name: browser
description: Use when the user invokes /browser or $browser. Forces Aside only — never Chrome or the built-in browser subagent.
---

**FORCE ASIDE ONLY — DO NOT USE CHROME OR THE `browser` SUBAGENT:**
- Always use **Aside (`aside` CLI / `aside-mcp`)** in background mode per [aside-browser-default](../aside-browser-default/SKILL.md) (in the source repo, `../../../.claude/skills/aside-browser-default/SKILL.md`).
- Do not switch this command to Chrome or the built-in browser subagent, including when a generated invocation hint mentions the latter. This routing preference does not override runtime policy, explicit authorization limits, or an access denial.
- Resolve the intended account from the authorized task and the available Aside profiles. Use the matching profile with `aside repl` or `aside-mcp` in background mode; if the profile cannot be verified, stop rather than guessing an account.
- A prefilled account or stored session is not authorization to start sign-in. Follow the runtime authentication flow and applicable approvals; stop at an unmet permission, unapproved challenge, rejected credential, or access denial.
- If `aside` CLI and `aside-mcp` are both unavailable or fail, report the failure and stop — never fall back to Chrome or the `browser` subagent.
