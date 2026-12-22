---
name: write-goal
version: 1.1.0
description: "Write an outcome-driven goal spec (.converge/goal.md for /harness or /a) with verifiable evidence, green-CI PRs and quality criteria, grounded in the last 30 days of /history and /ms rather than invented criteria. Use for /write-goal <topic>, 'write a goal spec for X' or 'design a goal with evidence'."
when_to_use: "Use when the user types /write-goal <topic>, asks to 'write a goal spec for X', 'draft a goal for X', 'design a goal with evidence', or wants a goal doc that will actually drive agents to a green-PR outcome instead of stalling halfway."
tags: [goal, spec, evidence, green-pr, code-quality, outcome-driven, history, memory]
triggers:
  - /write-goal
  - write a goal
  - write a goal spec
  - draft a goal
  - design a goal
  - goal with evidence
  - goal spec for
  - write me a goal
category: workflow
related_skills:
  - finish-the-job
  - drive-pr-to-green
  - always-pr-never-local-edit
  - evidence-standards
  - pr-green-definition
  - history-search
  - memory-search
  - code-standards
  - ponytail
  - zero-framework-cognition
  - root-cause-first
  - harness
---

# write-goal

## Retained review integrations

The shared catalog preserves host-installed `/advice` and `/web-advice` integrations instead of installing them. Before invoking either, resolve its `../advice/SKILL.md` or `../web-advice/SKILL.md` relative to this package and read the existing skill. For a remote invocation, check the corresponding skill on the target host. If absent, report that integration as `UNAVAILABLE` and identify the missing package; do not invent a replacement runner, claim an approval, or treat a required gate as passed. Continue independent authorized work, but leave any dependent readiness or plan-approval gate unmet. Existing review quorum, external-disclosure authorization, and optional-review rules still apply.


**Write a goal spec that drives agents to verifiable outcomes — solid evidence, green CI PRs, high code quality — grounded in your actual coding history, not invented acceptance criteria.**

## Why this skill exists

Goals fail when no verifiable end-state is named, no evidence contract says what counts, or the repo's own quality bar is missing. Mine history and memory for the real failure and success shapes, then write a contract the agent can drive itself against (`/harness`, `/a`, `/finish`).

## When to load this skill

- User types `/write-goal <topic>`, or natural-language equivalent ("write a goal spec for X", "draft a goal that …")
- User asks for a goal to be designed with explicit evidence + green-CI + quality requirements
- User wants to take an ambiguous ask ("ship the new onboarding wizard step") and turn it into a contract the next agent (or `/harness` loop) can execute against

## Pipeline (execute the phases that apply, in order)

Applicability and review timing follow `pr-lifecycle` § Coding lifecycle. A small low-risk change, including a small code fix, may skip history mining (Phase 2) and the heavier phases; user-required gates, high-risk/security gates, and real-proof requirements are never skipped.

### Phase 1 — Intake (≤1 turn)

Collect the goal topic and any constraints. If the user gave the topic as `$ARGUMENTS`, use that verbatim. Otherwise ask ONE consolidate question:

> What's the one outcome you want — the verifiable end-state (merged PR URL, verified local behavior, deployed service), not an activity?

**Capture as inputs (write to a scratchpad, not the goal file yet):**
- `topic` — the noun at the center (a feature, a bug class, an infra change)
- `scope` — repo(s) / file(s) / surface(s) in scope
- `outcome_shape` — one of: `green-pr-merged`, `pr-open-green`, `local-state-verified`, `dry-run-on-machine` (these are the four provable end-states from `finish-the-job` — never invent a fifth)
- `hard_constraints` — anything the user named (no API keys in code, ≤N tokens, must keep feature flag X off, etc.)

**If the user typed `/write-goal <topic>` with no constraints at all → make the call yourself per the user's standing rule (finish-the-job § Anti-patterns: "correct but misinterpret is fine"), do not block on Phase 1 questions.**

### Phase 2 — Mine the last 30 days of coding-CLI history (mandatory unless skipped per the applicability rule above)

Pull the user's actual coding history so the goal is grounded. Run two parallel searches:

**A. History search (cross-CLI)** — invoke `/history <topic> --recent 30 --limit 20`. Sources it covers (per `~/.claude/skills/history-search/SKILL.md`):
- Claude Code: `~/.claude/projects/*/*.jsonl`
- Codex: `~/.codex/state_5.sqlite` threads
- Hermes: `~/.hermes/state.db` messages (FTS5)

**What to extract from the history results:**
- **Prior attempts on this topic** — what was tried, what failed, what shape the failure took (test red, CI timeout, reviewer CHANGES_REQUESTED, agent stopped halfway, etc.)
- **The real success shape on this codebase** — was "done" last time a merged PR + CI log, a screenshot + `/er` verdict, or a local run output? Capture the exact artifact type.
- **Pitfalls this repo has hit before** — merge conflicts on the same files, flaky tests, quick "looks green" false positives, deny-list patterns from `adoptive-external-agent-convention` if the user has needed it.
- **The specific checks this repo runs** — note any CI workflow names, /es /er /code_standards invocation patterns that appear in past sessions.

**B. Memory search** — invoke `/ms <topic> --recent 30 --source beads --limit 5` (and a second `/ms <topic> --source hermes --limit 5` if beads is sparse). Pull:
- User preferences (e.g. `(h)` no parallel PRs, `(i)` centralize repeated frontend strings as constants, `(j)` thread-roadmap cadence)
- Environment facts (Node 22, gog CLI, Hermes deploy pipeline, launchd plist rules, gh dual-bucket fallback)
- Tool quirks (`gh pr checks` can report stale passes—use `statusCheckRollup` + `mergeable` check for 2-gate `/green`, `.beads/issues.jsonl` is huge—use `br`, etc.)
- Past failures with the same shape — these become the "Pitfalls" section in the goal.

**If both history and memory return nothing** → say so explicitly in the goal doc's "Prior Context" section: "No prior CLI sessions or memory entries matched `<topic>` in the last 30 days. Goal spec written from the user's input only; first run — pitfalls to be discovered during execution."

### Phase 2.5 — Bug-shaped goals: run /repro first (if applicable)

When the goal is bug-shaped ("X isn't working", "Y is broken", "Z is failing"), add a `/repro` step before Phase 3:

- Load the `repro` skill (or the product plugin's repro skill, if one is installed for this repository)
- Reproduce the bug FIRST — get the actual error/failure output — Before writing the goal doc
- Put the repro output into the "Prior context" section of the goal

**Skip this for:** design goals, green-PR goals on existing branches, feature implementation goals, infra goals. Only bug-shaped goals need repro first.

### Phase 3 — Select the outcome contract (one decision)

Pick the ONE end-state the agent must provably reach, drawing on Phase 2's history:

**Additional goal shapes** (map to the existing 4 states):
- *"Did X merge?"* / *"Is X finished?"* → `local-state-verified` (verify with `gh pr view` / `git log`, not a new PR)
- *"Design/evaluate a plan for X"* → `dry-run-on-machine` (the design doc IS the artifact; the user will execute if they approve)
- *"Fix the harness/skill behavior"* → `green-pr-merged` if a code fix is needed, `local-state-verified` if only a config/skill file changed
- *"Why aren't these PRs green?"* → `pr-open-green` (drive the existing PR to green, not a new PR)

| Outcome shape | When to pick | Required proof artifact |
|---|---|---|
| **green-pr-merged** | Default for code changes that touch production paths | `gh pr view <N> --json state` = `MERGED`, after canonical `/green`, applicable final reviews, and separate merge authorization; evidence matches the actual claims and boundaries per `evidence-standards` |
| **pr-open-green** | When the user must do the merge (e.g. protected branch, auth gate) | `gh pr view <N> --json statusCheckRollup,mergeable` shows `mergeable == MERGEABLE` + success-only, null-safe current-head `statusCheckRollup[]` (0 non-success checks excluding exact advisory `Green Gate` and `Cursor Bugbot`; reviewDecision, mergeStateStatus advisory only) + one-line blocker the user must clear |
| **local-state-verified** | For non-PR changes (config, ops, infra) | `git diff --stat` + `git log --oneline -3` + actual command output captured in the final reply (described = fail; shown = pass) |
| **dry-run-on-machine** | For risky migrations / destructive changes the user will execute | Exact pasteable commands run against a fresh worktree, output captured, user can paste and get the same result |

**Never invent a fifth outcome shape.** finish-the-job's contract has four; this skill stays inside that.

### Phase 4 — Write the goal spec (the deliverable)

Write the goal to `.converge/goal.md` in the session's cwd (the path `/harness` reads). Use the template at `templates/goal-spec.md` — copy it and fill in every field. **All fields are mandatory; `<TBD>` is a fail.**

The template defines the sections: Outcome and proof artifact, Scope, Hard constraints, Evidence required, Green-CI definition, Quality bar, Dispatch routing, Definition of Done, Pitfalls, Prior context and Hand-off. In the Quality bar, name every gate that `pr-lifecycle` requires for the change, including the Ponytail lane of `code-standards` and a full-diff independent review where they apply.

### Phase 5 — Quality scaffold the spec (mandatory self-check)

Before declaring the goal written, check your draft once against these gates:

1. **Outcome verifiability** — is the "Outcome" line ONE of the four named end-states, with a concrete artifact? If it says "improve" / "address" / "investigate" / "explore" — rewrite it. Those are activities, not outcomes.
2. **Evidence specificity** — does "Evidence required" name the actual artifact (file:line, PR URL, screenshot path, log excerpt), not a category ("tests", "logs")?
3. **Green-CI grounded** — does "Green-CI definition" list this repo's actual workflow names from Phase 2? If Phase 2 found none, write "first run — gates to be enumerated from `gh run list --workflow` on first execution" instead of inventing gate names.
4. **Pitfalls sourced** — when Phase 2 finds matched history or memory, does every "Pitfalls" entry cite a real Phase 2 finding (date, session id, or memory key)? When no prior context exists, accept the explicit "No prior CLI sessions or memory matched; first run on this topic" statement. Invented pitfalls are fabrication — strike them.
5. **Definition of Done includes the no-follow-up rule** — verbatim: "NO follow-up question" appears in the DoD section.
6. **Ownership and handoff** — does it identify the authorized writer, verification route, and stop conditions?

**If any gate fails → rewrite the goal section in question. Do not post a half-spec.**

### Phase 6 — Hand off (final reply)

Post a single reply containing:

1. **Goal spec path** — `~/.converge/goal.md` (or repo-local `.converge/goal.md`) as an absolute path with `file://` scheme (env-preferences rule)
2. **One-line outcome summary** — what the agent drives toward
3. **Provenance** — how many history + memory entries fed the spec, dated
4. **Hand-off command** — one of:
   - `/harness` — to run the full adversarial 4-gate loop
   - `/a <topic>` — hands-off single-task drive (`finish-the-job`)
   - Prepare a handoff for the already-authorized writer; no worker is launched.
   - `gh issue create --title "<topic>" --body-file .converge/goal.md` — issue-track the goal for babysitting
5. **What was decided mid-stream** — any judgment call you made (which outcome shape, which gates to include, which pitfalls to surface)
6. **NO follow-up question** — finish-the-job's final-reply contract applies here too

## Pitfalls (do NOT do these)

- ❌ **Inventing acceptance criteria** — gates, workflow names, pitfall shape that don't appear in Phase 2 history are fabrication. If Phase 2 returned nothing for a field, write "first run — to be discovered during execution" rather than guessing.
- ❌ **Activity-shaped outcomes** — "improve cold start", "investigate the BQ gap", "address reviewer feedback" are activities. Rewrite as "PR #N merged with cold-start p50 < Xs measured by <probe>, canonical /green, applicable final reviews, and separate merge authorization".
- ❌ **Unit-only evidence for a live-boundary claim** — choose proof from actual claims and boundaries, not a production-path or line-count shortcut. Bounded deterministic unit proof is valid only for its self-contained claim; model, auth, persistence-race, and browser claims need matching boundary proof.
- ❌ **`gh pr checks` as green proof** — env-preferences: `gh pr checks` can report stale passes; must verify current-head `statusCheckRollup` (CI green) and `mergeable == MERGEABLE` (no conflicts).
- ❌ **Goal with no owner or handoff boundary** — identify the incumbent, proof route, and owner-only decisions.
- ❌ **Goal with no "no follow-up question" in DoD** — finish-the-job's contract requires the agent drive to conclusion. A goal that allows "want me to X?" mid-stream reproduces the silent-stop pattern.
- ❌ **Skipping Phase 2 mining on a goal it applies to** — without history+memory grounding the goal is generic; the third failure mode (vague goal → vague outcome) recurs. Do not substitute `session_search` (it searches message summaries) for `/history`: it does NOT query `state.db` or `state_5.sqlite` — it has different scope and returns different results. Phase 2 MUST use `history-search` to query the actual session stores with the SQL patterns documented in that skill.
- ❌ **Writing project-specific workflow names into the skill itself** — the SKILL.md stays general; the workflow names live in the generated `.converge/goal.md`. The skill is reusable across repos.
- ❌ **Bare `#N` PR references** — pr-hyperlink rule: every PR number in the goal doc itself and in the final reply must be a markdown hyperlink.
