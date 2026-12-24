# Goal: <TOPIC>

## Outcome (verifiable, single end-state)
<ONE of: green-pr-merged | pr-open-green | local-state-verified | dry-run-on-machine>

### Proof artifact
<exact artifact the agent must produce at completion — e.g. "PR #N on $GITHUB_REPOSITORY after canonical /green, applicable final /er and /advice, and separate merge authorization; matching evidence for the claimed behavior">

## Scope
- Repo(s): <owner/repo>
- Files / surfaces: <paths or feature areas>
- Out of scope: <what the agent must NOT touch — protects against scope creep>

## Hard constraints (non-negotiable)
- <constraint 1 — e.g. "no parallel PRs; push onto existing PR's head branch if one exists">
- <constraint 2 — e.g. "centralize new strings in frontend_constants.ts">
- <constraint 3 — e.g. "no ANTHROPIC_API_KEY in ai_universe backend">
- <constraint 4 — e.g. "use nvm Node 22, never Homebrew node">

## Evidence required
- Layer: <choose the lowest sufficient layer for the actual claims and boundaries using evidence-standards, /4layer, testing-layers, and repository requirements; retain commands, results, and tested SHA; unit proof does not establish model, auth, persistence-race, or browser behavior>
- Artifacts:
  - <e.g. "real callstack log showing the fix path is hit, mock only at external API boundaries">
  - <e.g. "browser screenshot of the user-facing surface after deploy">
  - <e.g. "/er verdict URL">
- Forbidden:
  - Bullet list of command names only (proof-before-claim rule)
  - "Key output observed: dependency install completed" (fabrication pattern)
  - Green Gate exit-0 claim without independent current-head CI and mergeability proof
  - `<60s` completion claim on a multi-step I/O task (proof-before-claim)

## Green-CI definition (specific to this repo)
- Required workflows (gate names from `gh run list --workflow`):
  - <workflow 1> — PASS
  - <workflow 2> — PASS
  - ...
- Green Gate exit-0 is NOT sufficient — verify current-head CI conclusions and mergeability using the canonical `/green` skill
- Draft acceptance and ready/final review closure follow the canonical `pr-lifecycle` skill; undrafting starts ready work, not completed readiness
- Failure on a gate = iterate the fix, push to PR head branch (pr-ci-fix-autopush rule: push without being asked), re-check. Do NOT report "fixed" until the new head SHA shows the gate green.

## Quality bar (adversarial gates this repo uses)
Select the applicable checks from the repository instructions and user request; user-required, high-risk/security and real-proof gates always apply:
- **/es** — Evidence Standards (both ~/.claude/skills/evidence-standards/SKILL.md AND .claude/skills/evidence-standards/SKILL.md if the repo has one)
- **/er** — Evidence Review (adversarial, independent reviewer)
- **code-standards**, when required by this repository:
  - ZFC (zero-framework cognition) — no keyword routing, no regex intent detection, no hand-tuned scoring
  - Repository-local ZFC specialization — follow the companion declared by the active repository when it applies; otherwise mark not applicable
  - root-cause-first — prompt/schema fixes tried before backend protection; document why if backend enforcement is added
- **Independent review**, when required or warranted, using an authorized reviewer.
- Record each applicable gate and result; unresolved failures remain incomplete.

## Dispatch routing
- Inline if: single tool call OR tight sequence with no fork, <10 lines changed
- For multi-step code, retain the already-authorized owner and existing scoped worktree. This template does not launch a worker or select a replacement runner.
- Use the installed `harness` skill when the user requests its adversarial loop.
- `/a` (finish-the-job) if: user wants hands-off single-task drive to the end-state
- Follow the current runtime and user instructions for execution and delegation; this template does not authorize a new worker or external action.

## Definition of Done
At the end, the agent's final reply MUST contain (finish-the-job Phase 4):
1. End-state declaration: "✅ Done: <green PR #N merged> | <PR #N open + green, awaiting your review> | <local state X verified> | <dry-run output captured>"
2. Proof artifact: PR URL as markdown hyperlink `[#<N>](https://github.com/<owner>/<repo>/pull/<N>)` — never bare `#N` (pr-hyperlink rule)
3. Mid-stream judgment calls: every decision the agent made instead of asking, with one-line rationale
4. **NO follow-up question** — "want me to X?" is a violation

## Pitfalls (mined from history — Phase 2)
- <pitfall 1 — cite real session/date/memory key>
- <pitfall 2>
- <pitfall 3>
- <pitfall 4 — e.g. "Unit tests pass but the claimed service boundary fails — bounded unit proof cannot establish an unexercised integration">

## Prior context (Phase 2 output summary)
- History searches: <count> sessions matched "<topic>" in last 30 days
- Memory searches: <count> matching entries (beads + hermes)
- Key findings:
  - <finding 1>
  - <finding 2>
- If no prior context: state explicitly "No prior CLI sessions or memory matched; first run on this topic."
- If Phase 2 was skipped per the applicability rule: state "Phase 2 skipped — small low-risk change" instead of counts.

## Hand-off
- Goal file written to: `.converge/goal.md` (this file)
- To execute: use the authorized local workflow, or the installed `harness` / `finish-the-job` skill when requested.
- Consumers should read `.converge/goal.md` and preserve its scope and authorization limits.
