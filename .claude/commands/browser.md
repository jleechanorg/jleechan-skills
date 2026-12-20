---
description: Use only Aside for authorized browser tasks. Preserve focus and stop if the required browser or profile is unavailable.
type: skill
execution_mode: immediate
---

# /browser [task]

For `$ARGUMENTS`, read and apply the Aside-only boundary in `${CLAUDE_HOME:-$HOME/.claude}/skills/browser-control/aside-only.md` first, then the isolation and safety rules in `${CLAUDE_HOME:-$HOME/.claude}/skills/browser-control/SKILL.md`. If unavailable, stop and report the missing instructions. No alternative browser or handoff is allowed.
