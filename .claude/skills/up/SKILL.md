---
name: up
description: "Use when the user invokes /up or asks to persist a coding-agent rule or preference. Default: repo-level Markdown under the active repo. Use /up --repo for any repo, /up --global for the cross-runtime surfaces."
---

# Update Coding-Agent Instructions

## Core contract

The active repository owns its guidance by default. Keep one editable source
per rule. For a universal rule, edit `~/.claude/SHARED.md` once. Treat marked
runtime copies as generated output. A request to inspect or recommend changes
does not authorize edits.

## Flags

- `/up` — **default**, edit the active repo's Markdown files only.
- `/up --repo <path>` — explicit repo override (when called from outside a repo).
- `/up --global` — update the narrow shared owner or runtime adapter required by
  the request; it is not a blanket rewrite of every runtime surface.
- Every repo should keep `AGENTS.md` as the canonical real instruction file and `CLAUDE.md` as a symlink to `AGENTS.md`; reconcile existing repo ownership before changing either.
- `/up --both` — repo **plus** the narrowest needed shared or runtime
  pointer (the common "this rule is repo-canonical but also useful globally"
  case). The repo file gets the full text; the `~` file gets a
  one-line pointer that names the repo owner.

## Workflow

1. Read the proposed instruction; inspect both the home owner and active repo's Markdown
   (`<repo>/CLAUDE.md`, `<repo>/AGENTS.md`, `<repo>/README.md`, plus any
   existing sub-doc) for the distinctive concepts. Resolve declared ownership
   before editing; repo-specific rules remain in their repository.
2. Choose the narrowest owner in this order (first match wins):
   - Repo behavior (one repo, scope = this worktree): `<repo>/CLAUDE.md`,
     `<repo>/AGENTS.md`, or `<repo>/README.md` — pick whichever the repo
     declares as owner, resolving any symlink/import and checking current content.
     A newer mtime alone does not establish authority.
   - Multi-step workflow with thresholds / examples / reusable judgment:
     a directory-form `skills/<name>/SKILL.md` *inside the repo* under
     `.claude/skills/...` or the repo's own skills dir; check what the
     repo already does.
   - Cross-runtime invariant needed in every session across machines:
     edit `~/.claude/SHARED.md` and follow the projection steps below.
     Keep runtime-only rules outside generated blocks.
     This is the *fallback*, not the default.
   - Runtime-only behavior: only that runtime's surface.
3. Back up the target file before editing. Update the canonical copy once.
   If `--both`, add a one-line pointer in the `~` file at the right rule
   spot — never duplicate the body.
4. Keep slash commands as thin dispatchers to skills. Update Hermes
   resolver metadata only when command routing changes.
5. Preserve each host’s local rules. Compare authorized peers before and after
   shared changes. Apply only the agreed portable edits on each host and
   regenerate there. Report unreachable or out-of-scope hosts separately.

## Reusable skill source and scoped host sync

For every skill change in the shared catalog, make the change in
the owning skills repository and publish it through an
independent PR. Include skill files, their helpers, and dispatchers governed by
the skill. Do not treat a live `~/.claude/skills/` edit as the final source.
When a task explicitly requires host propagation, use the canonical
`sync-live-config` workflow on the currently authorized peer, resolved through
the existing sync owner; do not encode a personal hostname or assume a
particular host. The PR does not need to be merged before this explicitly
requested host sync.

On a Mac, continue source, review, and local checks there. If the authorized
Linux peer is off-limits or unavailable, stop at that host boundary and report
the exact handoff for the authorized host operator; this applicability note
does not authorize initiating remote Linux work from the Mac.

Run `sync-live-config`'s read-only report first and inspect repo-wide working
tree state plus per-file repo/live diffs for every destination. Use
`report --full --remote <resolved-authorized-peer>` when changed files fall
outside the default highlighted-skill scope, or gather equivalent scoped
evidence with the owner's report functions. Apply only the
reviewed paths with the workflow's per-path `apply` command. Preserve unrelated
dirty files and live-only changes. Reconcile substantive changes from both sides
through `sync-live-config` before applying; leave only genuinely unresolved
conflicts untouched and report the exact missing decision. Verify the resulting
bytes on the target host. If the host or a scoped path is unavailable, report
the exact failed route and leave the PR intact.

Use `sync-live-config apply` only for mapped paths. Never bootstrap over configured homes.

## Repo-Markdown catalog (default surfaces)

| Repo surface | When |
|---|---|
| `<repo>/CLAUDE.md` | Repo-scoped rules, machine-local safety, methodology. AGENTS.md symlinks here in many Claude Code setups — write through the symlink target. |
| `<repo>/AGENTS.md` | The newer/orchestrator-agnostic sibling; standalone (not a symlink) on Codex-driven repos. |
| `<repo>/README.md` | User-facing summary; only editable if the rule is genuinely user-visible (rare — behavior rules belong in CLAUDE.md/AGENTS.md). |
| `<repo>/docs/<topic>.md` | Long-form docs (architecture, runbooks, design), referenced from CLAUDE.md. |

If the repo has both `CLAUDE.md` and `AGENTS.md`, resolve their declared scope,
symlink/import relationship and current owner. Reconcile a real contradiction
at that owner; prior apparent success does not establish instruction authority.

## Shared startup files (only for `--global` or `--both`)

1. Inspect the actual home files and back up the source. Edit universal rules once in
   `~/.claude/SHARED.md`. Claude imports it once and Pi links to it. Never create `~/AGENTS.md`.
2. Run `python3 ~/.claude/skills/up/scripts/sync_shared_policy.py --check --json` on each host
   before and after changes (Python 3.10+, PyYAML). Compare source hashes and on-disk totals. Keep combined startup Markdown below 200 lines per CLI and Gemini files below 24,000 bytes.
3. Run the same command without flags to refresh the managed Codex and Gemini blocks.
   On configured homes it also adds or refreshes a full block in the OpenCode
   global guide, an always-on Cursor rule in `.cursor/rules/shared-policy.mdc` and a
   one-line pointer in each distinct Hermes AGENTS guide. The two pointers tell agents to read the source
   and include its SHA-256 so a later edit makes both stale. Preserve the Hermes
   workspace link and count a linked guide once. Inspect new paths before applying.
   It backs up changed files in `~/.local/state/up-backups/`. Preserve host adapters and overrides.
   Keep [codexa](references/codexa.md) separate, with no preloaded catalog or repo guides.
4. The standard count includes Claude rules, the selected Codex guide, Gemini/AGY and Cursor
   always-on rules, Hermes root/workspace guides and OpenCode’s global guide. For extra imports,
   nonstandard homes, linked rules or extra config, audit the actual inputs separately before
   writing or claiming coverage. Review adapters with fences before the managed block manually.
5. Verify activation separately using fresh `codex debug prompt-input` and `codexa debug prompt-input`
   probes in a repo. Report which runtimes were checked only on disk. A matching pointer proves
   the target is current on disk. Runtime compliance needs separate observation.

## Brief-report contract (operational table goes in Markdown, not chat)

When `/up` writes or updates instructions, **produce a brief Markdown
report** under `~/roadmap/up-changelog-<YYYYMMDD-HHMM>.md` for every scope.
Durable agent-authored reports belong in `~/roadmap/`, never a code repo's
roadmap directory. The table
must stay short:

| Surface | Status | One-line reason |

Three columns, one row per touched surface. No prose, no captured-chat —
the file IS the receipt. **Do not dump the full table into the chat
reply.** A two-line pointer in chat is enough.

## Instruction consistency contract

- **Outcome:** Active instructions lead agents through authorized work to its verified result without conflicting owners or premature handoffs.
- **Non-goals:** No new runtime code, credentials, paid capacity, unrelated task authority, or weakening of explicit approval and repository-specific gates.
- **Acceptance:** Each confirmed active conflict is reconciled at its owner; references resolve; unrelated changes survive; installed copies are compared before synchronization.
- **User story:** An operator asks for work and the agent performs available reversible next steps, including reviews, instead of returning those steps as work for the operator.
- **Proof plan:** Inspect the complete before/after diff, run applicable structure checks and policy scenarios, and obtain the lifecycle's independent full-scope review before claiming approval.
- **Mock exemption:** Markdown instruction changes need no application UI mock; claimed application or agent runtime behavior still needs its own evidence.
- **Risk:** Shortening a rule can remove enforcement. Preserve standalone autonomy/safety headings and verify both continuation and genuine authority-boundary scenarios.

## Verification

- Grep the *canonical* surface (and pointers, if any) for the distinctive
  phrase. Keep one editable source and check its generated copies.
- Confirm every pointer exists in the targeted runtime files.
- After changing a skill, verify YAML frontmatter begins with `---`.
- Smoke `codex debug prompt-input` when available.
- Run applicable existing managed-file checks. The brief report records the
  completed instruction changes; it does not replace them or their validation.

For user-referenced Slack screenshots, use the installed `/slack`
attachment-reading workflow when available; check its canonical owner before
reporting the connector unavailable.

## Common failure

Editing all surfaces "for consistency" creates semantic copies that drift.
Consistency = shared ownership + scoped overrides, not repeated prose.
Worse: editing `~/.claude/CLAUDE.md` for a repo-specific rule means the
rule lives in your home directory but applies only to one repo — anyone
cloning the repo gets no instructions, anyone forking your home gets
instructions about the wrong repo. Repo scope is the safe default.
