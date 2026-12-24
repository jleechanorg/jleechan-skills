---
name: superpowers-verification-before-completion
description: Use when about to claim work is complete, fixed, or passing, before committing or creating PRs - requires running verification commands and confirming output before making any success claims; evidence before assertions always
---

# Verification Before Completion

## Overview

Claiming work is complete without verification is dishonesty, not efficiency.

**Core principle:** Evidence before claims, always.

**Violating the letter of this rule is violating the spirit of this rule.**

## The Iron Law

```
NO COMPLETION CLAIMS WITHOUT FRESH VERIFICATION EVIDENCE
```

Fresh means the command ran after the last change that could affect the claim. Cite that run; do not re-run a passing check while its inputs are unchanged. Remote state such as CI, mergeability or a deployed preview is an input too.

## The Gate Function

```
BEFORE claiming a status:

1. IDENTIFY: What command proves this claim?
2. RUN: Execute it, unless a run since the last relevant change already proves it
3. READ: Full output, check exit code, count failures
4. State the claim WITH the evidence, or state the actual status with evidence
```

Routine changes: one targeted run for what changed, then one full run at the end where the repository calls for it. Hard-to-reproduce bugs and risky changes (such as migrations) get as much checking as they need. Required independent reviews, evidence and merge gates are unchanged.

## Common Failures

| Claim | Requires | Not Sufficient |
|-------|----------|----------------|
| Tests pass | Test command output: 0 failures, from a run since the last relevant change | Run from before a relevant change, "should pass" |
| Linter clean | Linter output: 0 errors | Partial check, extrapolation |
| Build succeeds | Build command: exit 0 | Linter passing, logs look good |
| Bug fixed | Test original symptom: passes | Code changed, assumed fixed |
| Regression test works | Red-green cycle verified | Test passes once |
| Agent completed | VCS diff shows changes | Agent reports "success" |
| Requirements met | Line-by-line checklist | Tests passing |

## Red Flags - STOP

- "Should", "probably", "seems to" in place of a run
- About to commit, push or open a PR with no run covering the current change
- Trusting an agent's success report
- Relying on partial verification

## Key Patterns

**Tests:**
```
✅ [Run test command] [See: 34/34 pass] "All tests pass"
❌ "Should pass now" / "Looks correct"
```

**Regression tests (TDD Red-Green):**
```
✅ Write → Run (MUST FAIL without the fix) → Fix → Run (pass)
✅ Test added after the fix: Run (pass) → Revert fix → Run (MUST FAIL) → Restore → Run (pass)
❌ "I've written a regression test" (without red-green verification)
```

**Build:**
```
✅ [Run build] [See: exit 0] "Build passes"
❌ "Linter passed" (linter doesn't check compilation)
```

**Requirements:**
```
✅ Re-read plan → Create checklist → Verify each → Report gaps or completion
❌ "Tests pass, phase complete"
```

**Agent delegation:**
```
✅ Agent reports success → Check VCS diff → Verify changes → Report actual state
❌ Trust agent report
```
