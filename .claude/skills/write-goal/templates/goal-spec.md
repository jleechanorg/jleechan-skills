# Goal: <TOPIC>

## Outcome (verifiable, single end-state)
<ONE of: green-pr-merged | pr-open-green | local-state-verified | dry-run-on-machine>

### Proof artifact
<exact artifact the agent must produce at completion — e.g. "PR #N on $GITHUB_REPOSITORY merged after current-head /green, applicable final /er and /advice, and separate merge authorization; matching evidence for the claimed behavior">

## Scope
- Repo(s): <owner/repo>
- Files / surfaces: <paths or feature areas>
- Out of scope: <what the agent must NOT touch — protects against scope creep>

## Hard constraints (non-negotiable)
- <each constraint the user named or that's encoded in memory — e.g. "no parallel PRs; push onto existing PR's head branch if one exists", "centralize new strings in frontend_constants.ts", "no ANTHROPIC_API_KEY in ai_universe backend", "use nvm Node 22, never Homebrew node">

## Evidence required
- Layer: choose the **lowest sufficient layer** for the actual claims and boundaries using `evidence-standards`, `/4layer`, and `testing-layers`; retain commands, results, and tested SHA. Bounded deterministic unit proof cannot establish model compliance, auth, persistence races, or browser behavior; size alone never selects or waives a layer.
- Artifacts:
  - <e.g. "real callstack log showing the fix path is hit, mock only at external API boundaries">
  - <e.g. "browser screenshot of the user-facing surface after deploy">
  - <e.g. "/er verdict URL from evidence review">
- Forbidden:
  - Bullet list of command names only (proof-before-claim rule)
  - "Key output observed: dependency install completed" (fabrication pattern)
  - Green claim without verifying current-head CI green and no merge conflicts (env-preferences rule)
  - `<60s` completion claim on a multi-step I/O task (proof-before-claim)

## Green-CI definition (specific to this repo)
- Required workflows (names from `gh run list --workflow`; if unknown, "first run — to be enumerated"):
  - <workflow 1> — PASS
- Canonical /green 2-gate definition (current-head SHA):
  - Gate 1: CI green — every CI check at HEAD passes (`statusCheckRollup` 0 non-success checks, excluding advisory `Green Gate` and `Cursor Bugbot` only)
  - Gate 2: No merge conflicts — `mergeable == MERGEABLE`
- Green Gate workflow logs are advisory only and are not aggregate `/green` proof.
- CodeRabbit/Bugbot and review feedback remain optional advisory checks and do not block `/green`.
- Failure on CI or merge conflicts = iterate the fix, push to PR head branch (pr-ci-fix-autopush rule: push without being asked), re-check. Do NOT report "fixed" until the new head SHA shows both gates PASS.

## Quality bar (adversarial gates this repo uses)
Run the applicable gates at completion (from /harness). Applicability and timing follow `pr-lifecycle` § Coding lifecycle; user-required, high-risk/security, and real-proof gates always apply:
- **/es** — Evidence Standards (both ~/.claude/skills/evidence-standards/SKILL.md AND .claude/skills/evidence-standards/SKILL.md if the repo has one)
- **/er** — Evidence Review (adversarial, independent reviewer): an applicable draft-phase gate and explicit final closing review per `pr-lifecycle`, separate from `/green`; apply the owner's required final `/advice` sequence as well.
- **/code_standards** — four canonical lanes, applied with the repository's documented applicability:
  - Ponytail — reuse established pipelines and remove dead paths before adding code
  - ZFC (zero-framework cognition) — no keyword routing, no regex intent detection, no hand-tuned scoring
  - Repository-local ZFC specialization — follow the companion declared by the active repository when it applies; otherwise mark not applicable
  - root-cause-first — prompt/schema fixes tried before backend protection; document why if backend enforcement is added
  - Record each lane's verdict and concrete file/line evidence; do not collapse these into a generic quality-pass statement.
- **Independent Agent Review** — full-diff code review by an isolated subagent
- All applicable gates PASS = DONE. Any FAIL = fix & loop with a changed approach. No cycle- or repeated-score count stops work; stop only at the autonomy deadline or a genuine human dependency (exact blocker + resumption trigger).

## Dispatch routing
- Inline if: single tool call OR tight sequence with no fork, <10 lines changed
- For multi-step code, record the existing authorized owner and its scoped worktree; this goal does not launch workers.
- `/harness` if: user wants the full 4-gate adversarial loop to wave the goal in
- `/a` (finish-the-job) if: user wants hands-off single-task drive to the end-state
- Stay within the assigned authoring/execution boundary; report a handoff blocker rather than selecting a new runner.

## Definition of Done
At the end, the agent's final reply MUST contain (finish-the-job Phase 4):
1. End-state declaration: "✅ Done: <green PR #N merged> | <PR #N open + green, awaiting your review> | <local state X verified> | <dry-run output captured>"
2. Proof artifact: PR URL as markdown hyperlink `[#<N>](https://github.com/<owner>/<repo>/pull/<N>)` — never bare `#N` (pr-hyperlink rule)
3. Mid-stream judgment calls: every decision the agent made instead of asking, with one-line rationale
4. NO follow-up question — "want me to X?" is a violation

## Pitfalls (mined from history — Phase 2)
- <pitfall 1 — e.g. "PR mergeability flipped to CONFLICTING after main branch updated — re-verify mergeable status at current HEAD">
- <pitfall 2 — e.g. "merge conflicts on <large_module>.py recur because it is a very large file — always pull --rebase before push">
- <pitfall 3 — e.g. "Quick `looks green` false positive — must verify current-head statusCheckRollup, not `gh pr checks` conclusion">
- <pitfall 4 — e.g. "Unit tests pass but the claimed service boundary fails — bounded unit proof cannot establish an unexercised integration">

## Prior context (Phase 2 output summary)
- History searches: <count> sessions matched "<topic>" in last 30 days
- Memory searches: <count> matching entries (beads + hermes)
- Key findings:
  - <finding 1 — e.g. "PR #7832 hit the same file in May 23 session; same fix shape applies">
  - <finding 2>
- If no prior context: state explicitly "No prior CLI sessions or memory matched; first run on this topic."
- If Phase 2 was skipped per the applicability rule: state "Phase 2 skipped — small low-risk change" instead of counts.

## Hand-off
- Goal file written to: `.converge/goal.md` (this file)
- To execute: use the assigned authorized owner and existing scoped verification route.
- This goal spec is consumable by finish-the-job and harness — both read `.converge/goal.md`
