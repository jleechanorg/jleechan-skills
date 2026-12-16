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

Only mapped paths go through `sync-live-config apply`. Shared-policy exports
such as `md_files/AGENTS.shared.md` use their declared canonical projection
owner; apply the scoped policy change there without replacing unrelated rules.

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

## Cross-runtime surfaces (only when `--global` or `--both`)

| Runtime | Effective instruction source |
|---|---|
| Claude | `~/.claude/CLAUDE.md` imports `@~/.claude/SHARED.md` once. |
| Regular Codex | Check the active Codex home. A nonempty `AGENTS.override.md` takes precedence over the generated `AGENTS.md`. Review the compact guide separately, including the pointer to the full policy. Keep normal project and skill discovery. |
| Minimal Codex (codexa), if installed | Preserve the isolated `~/.codex/codexa/AGENTS.md`. Compare its disk and on-demand rules to [the reviewed minimal guide](references/codexa.md). Review local differences manually. Never overwrite the guide during sync. Preserve the documented blank benchmark variant only with its regular config link. Do not copy the full policy, enable the picker or preload project guides. |
| Gemini and Antigravity | `~/.gemini/GEMINI.md` contains a generated block. Include always-on rules in `~/.gemini/config/rules/` in the Antigravity total. |
| Pi | `~/.pi/agent/AGENTS.md` links directly to the shared owner. |
| Cursor | Check all always-applied `~/.cursor/rules/*.mdc` files together. Keep the policy pointer in `env-preferences.mdc`. |
| Hermes | Check `~/.hermes/SOUL.md` and its real target. Include the workspace guide and required user guide for workspace launches. Preserve trigger headings and follow the harness repository’s change workflow. Only edit resolver metadata for routing changes. |
| OpenCode | `~/.config/opencode/AGENTS.md` points to the shared owner. Check configured extra instructions and fallback behavior. |

### Projection and combined budget

The checker uses Python 3.10+, markdown-it-py and PyYAML for rule frontmatter. Extra imports and unsupported OpenCode configuration require manual resolution before claiming verified coverage. Run it outside the isolated profile.

1. Inspect actual launcher paths, home overrides, imports and symlinks. Never
   create `~/AGENTS.md`. If a stale home-root file interferes, back it up,
   verify its contents and ownership, and retire it only with authority.
2. Run `python3 ~/.claude/skills/up/scripts/sync_shared_policy.py --check`
   before edits. For shared changes review the marked Codex and Gemini targets
   and Pi link before running the same command without `--check` to regenerate.
   The final audit can report independent profile failures after successful writes.
   Do not replace unrelated adapter content or assume the active override changed.
3. Keep each CLI's combined shared startup Markdown **under 200 lines** (the
   stricter local rule). Count imports where expanded and all always-on layers
   together. Read each pointer in context and add mandatory follow-up reads
   manually. The checker measures automatic files and cannot infer prose obligations. Distinguish unloaded on-demand
   references, project guidance and private memory. Keep each Gemini policy
   file below 24,000 bytes. Move detailed procedures to named on-demand
   references while retaining autonomy, safety, and escalation in the startup text.
4. Run the checker with `--check --json` on each authorized host. Preserve each
   exit status. Save one report privately on Scratch and run the checker on
   the other host with `--check --compare <peer-report.json>`. Check host-local
   differences independently. Never copy an entire profile to fix one rule.
5. A file check alone cannot establish runtime activation. Compare fresh
   `codex debug prompt-input` and `codexa debug prompt-input` from home and a
   repository with distinctive guidance. Confirm the right active policy,
   project visibility and skill catalog in each. Check the interactive picker
   when discovery changes. For other CLIs use their resolved configuration,
   loader diagnostics or no-tool startup probes. Report unverified coverage.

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
