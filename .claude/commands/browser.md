---
description: Control websites and authenticated browser sessions using Aside (`aside` CLI / `aside-mcp`) in background mode. Do NOT use Chrome or the built-in `browser` subagent.
type: skill
execution_mode: immediate
---

# /browser [task]

**FORCE ASIDE ONLY — DO NOT USE CHROME OR THE `browser` SUBAGENT:**
- **ALWAYS use Aside (`aside` CLI / `aside-mcp`)** in background mode (`${CLAUDE_HOME:-$HOME/.claude}/skills/aside-browser-default/SKILL.md`) to execute `$ARGUMENTS`.
- Do not switch this command to Chrome or the built-in browser subagent, including when a generated invocation hint mentions the latter. This routing preference does not override runtime policy, explicit authorization limits, or an access denial.
- Resolve the intended account from the authorized task and the available Aside profiles. Use the matching profile with `aside repl` or `aside-mcp` in background mode; if the profile cannot be verified, stop rather than guessing an account.
- A prefilled account or stored session is not authorization to start sign-in. Follow the runtime authentication flow and applicable approvals.
- If Aside is unavailable or its transport fails, report the Aside failure and stop.
