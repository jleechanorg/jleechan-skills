---
description: Babysit — orchestration loop to monitor PRs, CI, and test evidence generation
type: orchestration
execution_mode: immediate
---

# /babysit

Alias to invoke the babysit orchestration and monitoring loop.

**Usage**: `/babysit [target PR, branch, or test suite]`

## Action

Execute these steps in order:

Use the repository’s PR lifecycle for draft criteria and `/green` for readiness checks.

**Testing Gap Integration**: If at any point the target tests fail to produce compliant `/es` evidence bundles, immediately load and execute `.claude/commands/extended-library/testing-gap-close.md` to identify and resolve the failure.

### Step 2: Discover All Open PRs

```bash
gh pr list --state open --json number,title,headRefName,headRefOid,mergeable \
  --jq '.[] | "\(.number)|\(.title)|\(.headRefName)|\(.headRefOid[:12])|\(.mergeable)"'
```

### Step 3: Audit `/green` + Draft-Phase Status for Each PR

For each PR, check `/green` (CI green + no merge conflicts) plus the draft-phase
quality checks (comments and evidence under the project’s PR lifecycle). CodeRabbit
and Bugbot feedback is optional advisory — surface it for information, never gate
or wait on it. Categorize:
- **RED** (2+ blocking checks failing): needs code fixes → record the blocking checks for the designated writer
- **YELLOW** (1 blocking check failing): needs comment resolution or evidence → fix inline
- **GREEN** (`/green` passes + draft-phase quality checks all pass): merge-ready

### Step 4: Dispatch Subagents to Fix RED PRs

Send the evidence to the designated PR writer. Dispatch an authorized generic implementation agent only if there is no incumbent and the operator assigned that implementation scope.
Run in parallel using `run_in_background: true`.

Each agent must:
1. Read the Green Gate log to find the exact failing gate
2. Fix the root cause (code, design doc, evidence, rebase)
3. Push the fix
4. Optionally comment `@coderabbitai all good?` to refresh CR feedback — informational only, not required

### Step 5: Fix YELLOW PRs Inline

- Gate 5: Resolve review threads via GitHub API
- Gate 6: Add evidence or N/A justification to PR body
- Gates 3-4 (CR/Bugbot): read feedback if useful, fix any real code issues it surfaces — never required to unblock

### Step 6: Check smoke coverage on green PRs

Use the project’s documented smoke test when applicable and authorized. Record missing coverage.

```bash
# Green Gate re-run (if no recent run)
gh workflow run green-gate.yml --ref <branch> -f pr_number=<NUM>
```

### Step 7: Report Final Status

Print a table for ALL open PRs:

```
PR #<N> — <title> — status: <RED|YELLOW|GREEN>
  Gates: 1=✓ 2=✓ 3=✗ 4=✓ 5=✓ 6=✓
  Action: <what was done or what's pending>
```

### Step 8: Hold Loop — Stay Alive Until All PRs Merge or Are Reported Ready

After Step 7, if unfinished PRs remain, do not exit.

In `/loop` mode, schedule the three-minute wakeup:

```python
ScheduleWakeup(
    delaySeconds=180,
    prompt="<<autonomous-loop-dynamic>>",
    reason="babysit hold: re-checking gate status"
)
```

On each wakeup, run the lightweight status sweep for unfinished PRs.
Repeat the full `/green` and draft-quality checks only when the PR head has
changed since the last audit and CI has settled (no failed or pending checks).
Report PRs that are ready under the shared merge-authorization rule. Never
merge from this loop or keep polling a PR already reported ready.

Exit when no PRs remain open or every remaining PR has been fully reported as
ready.

For plain `/babysit` outside `/loop`, check `CronList` first. If unfinished
PRs remain and no sweep already covers them, use `CronCreate` to
schedule the status sweep every five minutes. Record the job ID and tell the
user it is running. At the exit condition, use `CronDelete` only for the job
this invocation created.

## KEY RULES

- **PR Green Loop Protocol**: Batch fixes, push once.
- **CodeRabbit/Bugbot: optional advisory reviewers** — read their feedback, take what's useful; never a gate, never a wait. Dismissing their CHANGES_REQUESTED reviews is allowed.
- **Never merge** — no automated path merges; only explicit human "MERGE APPROVED" authorizes `gh pr merge`
- **`/green` verification**: `/green` = CI green + no merge conflicts only (see `.claude/skills/pr-green-definition/SKILL.md`); CodeRabbit/Bugbot/comments/evidence are draft-phase quality gates, not part of `/green`. Must read the Green Gate gate-by-gate log for Gate 1, not just `gh pr checks`
- **Evidence required** for non-docs PRs touching `$PROJECT_ROOT/**`
