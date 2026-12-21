---
name: browser
description: Use only Aside when the user invokes /browser or $browser for an authorized browser task.
---

Read and apply the [Aside-only boundary](../browser-control/aside-only.md) first, then the isolation and safety rules in [browser-control](../browser-control/SKILL.md). If unavailable, stop and report the missing instructions. No alternative browser or handoff is allowed.

In the source repository, resolve both files under `../../../.claude/skills/browser-control/` relative to this alias. In an installed catalog, use the sibling paths above.

Use Aside MCP or the account-specific Aside CLI in background GUI mode. A selected tab in an unfocused window can be used without prompting when the background checks above pass. Verify focus and selection separately. Do not claim headless execution.
