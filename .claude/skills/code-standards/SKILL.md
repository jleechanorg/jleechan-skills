---
name: code-standards
description: User-scope code/diff/PR review against the five user-wide standards — Ponytail, ZFC, repo-local ZFC, root-cause-first, and /kiran. Dispatched by /code-standards and /cs.
revision_marker: CODE_STANDARDS_V2
---

# Code Standards Dispatch

Reviews code, diffs, PRs, or proposed implementations against five independent user-wide standards. This skill is the source of truth; `${CLAUDE_HOME:-$HOME/.claude}/commands/code-standards.md` and `commands/cs.md` are thin entry points.

## Lanes & Source Skills

1. **Ponytail** — `${CLAUDE_HOME:-$HOME/.claude}/skills/ponytail/SKILL.md` (mirror of [ponytail/.github/copilot-instructions.md](https://github.com/DietrichGebert/ponytail/blob/main/.github/copilot-instructions.md); Codex uses `${AGENTS_HOME:-$HOME/.agents}/skills/ponytail`): apply the seven-rung lazy-senior-dev ladder — reuse in-tree code, prefer stdlib/installed deps, avoid unrequested abstractions, delete superseded paths, reject unverified single-case allowlists (`{"model-x"}`) gating a shared transport/protocol fix, and mark intentional simplifications with `ponytail:`.
2. **ZFC** — `${CLAUDE_HOME:-$HOME/.claude}/skills/zero-framework-cognition/SKILL.md`: no keyword/regex/heuristic routing in application code; delegate semantic decisions to a model.
3. **Repository-local ZFC specialization** — active repo's declared ZFC companion, if any: apply within scope; report `N-A` with a 1-line reason if none applies, or report a gap if a required companion cannot be read.
4. **Root-cause-first** — `${CLAUDE_HOME:-$HOME/.claude}/skills/root-cause-first/SKILL.md` (review-only; do not launch experiments or edits): verify the upstream prompt/schema/agent was considered first; accept backend enforcement only as a narrow, logged invariant with proof, a 1-line named authority (explicit user ask, user-approved spec, or governing policy `file:line`; not another agent’s design or a review finding), an authorized resume/override path for host-local locks, and end-to-end proof; flag unrequested waits, gates, retries, timers, expiries, fallbacks, or defaults.
5. **Kiran (`/kiran`)** — `${CLAUDE_HOME:-$HOME/.claude}/skills/kiran/SKILL.md` + `tenets.md`: first-principles scope minimalism, blast radius, verification/methodology parity, enterprise vs. consumer semantics, and PR splitting; apply its restraint gate (no concrete findings = lane PASS only after full source review; actionable finding = FAIL). A missing review, partial read, or empty response is not PASS.

## Workflow

1. Load **Ponytail** first (the *do* discipline), then the remaining shared skills and any applicable repo-local companion.
2. Scope the review from `$ARGUMENTS` (or current diff / active PR).
3. Run all five lanes independently — never skip a lane outside `smoke-test` (`N-A` only where allowed, with a 1-line reason). Return `PASS` with `file:line` evidence or `FAIL` with exact location and required fix.
4. Reconcile into the report table below.

## Report Format

| Lane | Verdict | Evidence (`file:line`) | Required fix |
|---|---|---|---|
| Ponytail | PASS/FAIL | | |
| ZFC | PASS/FAIL | | |
| Repository-local ZFC specialization | PASS/FAIL/N-A | | |
| Root-cause-first | PASS/FAIL | | |
| Kiran (`/kiran`) | PASS/FAIL | | |

## Smoke-Test Mode

If `$ARGUMENTS` is `smoke-test` (exact match), skip review lanes and edits, and report: loaded status, `${CLAUDE_HOME:-$HOME/.claude}/commands/code-standards.md`, `${CLAUDE_HOME:-$HOME/.claude}/skills/code-standards/SKILL.md`, `${CLAUDE_HOME:-$HOME/.claude}/skills/ponytail/SKILL.md`, `${CLAUDE_HOME:-$HOME/.claude}/skills/kiran/SKILL.md`, and `CODE_STANDARDS_V2`.

## Bidirectional Pointer Contract

User-scope `commands/code-standards.md` is project-agnostic; any repo-local `.claude/commands/code-standards.md` co-exists with it (delete neither) and must:
1. Load both files, citing user-scope `code-standards` as source of truth for the five-lane workflow (`ponytail`, `ZFC`, repo-local `ZFC`, `root-cause-first`, `/kiran`).
2. Reference `${CLAUDE_HOME:-$HOME/.claude}/skills/ponytail/SKILL.md` and `${CLAUDE_HOME:-$HOME/.claude}/skills/kiran/SKILL.md` without forking the five user-scope lanes.
3. Document repo-specific additions (e.g., `/thermo`, `/es`) and honor exact `smoke-test` mode.
4. Include a reciprocal pointer back to `${CLAUDE_HOME:-$HOME/.claude}/commands/code-standards.md`.

## Codex entry point

Use the repo-local Codex command if it exists, otherwise the installed user-scope command. Both point to these same lanes and honor exact `smoke-test`; neither grants extra tools or resources.
