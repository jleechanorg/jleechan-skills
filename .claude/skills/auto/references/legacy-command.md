---
description: /auto Command
type: llm-orchestration
execution_mode: immediate
---
## ⚡ EXECUTION INSTRUCTIONS FOR CLAUDE
**When this command is invoked, YOU (Claude) must execute these steps immediately:**
**This is NOT documentation - these are COMMANDS to execute right now.**
**Use TodoWrite to track progress through multi-phase workflows.**

## 🚨 EXECUTION WORKFLOW

### Phase 1: Execute Documented Workflow

**Action Steps:**
1. Review the reference documentation below and execute the detailed steps sequentially.

## 📋 REFERENCE DOCUMENTATION

# /auto Command

Run the following workflow in order, making sure to complete each command fully without skipping any steps:

1. `/advice` – Obtain the applicable independent review of the exact target. Follow the current advice skill for reviewer selection, coverage, receipts, and its target-bound verdict. Do not treat source approval as test or evidence verification.
2. Review the scoped changes, push the branch and create or update its PR within the authorized scope.
3. Review the complete diff for regressions, missing tests and unresolved feedback. Report findings with file and line references.
4. Fetch feedback with `/commentfetch`; triage it and use the standalone comment tools only within the approved scope.
5. Guidelines update: record any mistakes or learnings from this run in `docs/pr-guidelines/base-guidelines.md` (or the PR's `docs/pr-guidelines/{PR_NUMBER}/guidelines.md`)
