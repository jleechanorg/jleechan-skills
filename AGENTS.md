# Repository Guide

Keep `AGENTS.md` <= 200 lines and < 24,000 bytes (extract overflow detail into repo-local `.claude/skills/<name>/SKILL.md`), and keep `CLAUDE.md` and `GEMINI.md` directly symlinked to `AGENTS.md`. Edit `AGENTS.md` only; never replace either symlink with a copy.

This repository exports portable agent skills. Keep the root limited to package
metadata, public documentation, and the installer.

- Canonical skills live in `.claude/skills/`; slash commands are thin pointers. Read the relevant `.claude/skills/<name>/SKILL.md` before using a workflow, and prefer skills over command documentation; commands are shortcuts.
- Put reusable scripts in `scripts/` and tests in `tests/`, not the repository root.
- **Portability & Zero-PII Invariant**: Enforce strict exclusion of non-portable, user-specific data including personal email addresses, personal names, account identifiers, credentials, and non-portable user/home paths (`/home/<user>/...`, `/Users/<user>/...`).
- Never hardcode personal accounts, emails, or personal workspace locations into exported skills, commands, scripts, or documentation. Exported skills and tools must rely on generic placeholders, interfaces, environment variables (`$HOME`, `$USER`, etc.), or machine-local configuration files (`~/.config/<tool>/config.json`) rather than hardcoded personal configuration.
- `docs/portability-env-vars.md` is the single registry of those variable names: reuse a name from it before inventing one, and add the new name there in the same change that first reads it.
- **Fresh-machine, any-developer invariant**: Every exported skill, command, script, and doc must work for a different developer on a brand-new machine working in any repository. Do not assume:
  - a specific host, operating-system installation, network address, SSH alias, or companion device;
  - a specific checkout location or the presence of another local checkout;
  - a specific target repository, product, account, file layout, test command, deployment target, telemetry schema, or communications destination;
  - a particular tool installation, absolute tool path, personal wrapper, alias, or interactive shell setup beyond documented prerequisites.
- Resolve such values at run time instead: from the current working repository (`git rev-parse --show-toplevel`), a documented environment variable with a safe default or a clear "not configured" failure, or a machine-local config file. When a required value or tool is absent, report the missing prerequisite and stop or degrade gracefully; never guess a path, host, or repository.
- Content that only makes sense for one product or repository belongs in that repository's own `.claude/skills/`, or in an opt-in plugin folder under `plugins/<name>/`, never in the generic `.claude/skills/` export. Generic skills should look for relevant repository-local companion skills (including ZFC skills) in the active repository’s instructions and skill catalog. Use a documented convention if one exists; do not hardcode an external repository or checkout path. If the companion is absent, keep the generic guidance and state any missing prerequisite.
- Preserve unrelated worktree changes and never commit credentials or sensitive data.
- Verify installer and relevant tests after changing exported content.
- Track planned work with Beads.

## Mairon development builds

The owner gives standing approval to build Mairon for iPhone and Mac on request,
including requests relayed by an authorized agent such as Instinct. Act on the
owner's request without asking for confirmation again. A build request alone
authorizes a build. An install request also authorizes signing and installing
the latest development preview on the designated device, even when release
verification is incomplete. Report open limitations and honor any explicit
conditions in the request.

For a physical iPhone, use noninteractive inventory to verify installation and
report the version, build number and source revision, including local changes.
Do not launch, control, test, record or capture the phone. This standing approval
does not extend to live messages, service rollouts, merges or store submissions.

## Testing policy

- Do not write tests that pin prose in Markdown or instruction files (`SKILL.md`, `.claude/commands/*.md`, `AGENTS.md`, `CLAUDE.md`, README, `docs/`, `md_files/`): no `assertIn`/`assertNotIn` of phrases or sentences, no phrase-order checks, no "old wording must not reappear" bans. Skill and instruction wording is reviewed by humans and independent LLM review, not frozen by tests.
- Tests are allowed only for:
  - (a) executable behavior: scripts, installers, CLIs, generated output that a program consumes, and runnable snippets that a test extracts from Markdown and executes.
  - (b) mechanical structural invariants: files exist or are executable; frontmatter parses and its name matches the directory; internal links and heading anchors resolve; JSON/YAML parse; the zero-PII and portability scans that enforce the portability invariants in this file; counts that must match the filesystem; literal tokens a program parses out of Markdown (frontmatter keys, stage label names, PR-body markers such as `**Evidence**:`).
- Keep the suite minimal: add a test only when it catches a real, mechanical failure. Prefer deleting a brittle test over updating it to match new wording. A policy or skill edit does not need a new test.
- For PRs with more than 50 changed lines across the full diff (additions plus deletions, across all file classes), require both `/ponytail` and `/cs` before readiness unless the canonical PR lifecycle positively selects its Markdown instruction-only route. That route uses its size- and risk-based full-scope AI review and scenario receipt instead of automatic `/cs`/Ponytail review by file size alone. Exactly 50 changed lines does not trigger this rule.
- The `/cs` review may satisfy `/ponytail` when it includes an explicit Ponytail-lane verdict; do not run that lane twice. Review tests for executable behavior or mechanical structural invariants, never for Markdown wording.
- When editing a skill breaks an existing wording-pin test, delete that assertion; do not restore the old wording. Deleting pins still goes through the normal PR workflow and review; it never qualifies a change for the one-liner fast path.

## PR workflow discovery

Use [.claude/skills/pr-workflow-manager/SKILL.md](.claude/skills/pr-workflow-manager/SKILL.md) as the entry point and [.claude/skills/pr-lifecycle/SKILL.md](.claude/skills/pr-lifecycle/SKILL.md) as the shared default lifecycle contract. This repository explicitly opts into its visible six-stage title/label/body workflow. Keep these references and the entry point synchronized with the contract; do not duplicate the stage rules here or in a design document. These maintenance paths and the six-stage opt-in apply to this package only; exported skills must resolve the consuming repository’s instructions without assuming it adopts this workflow.

## Standing merge and rebuild authority

This rule is specific to this repository; never copy it into exported skills.

The repository owner grants a standing approval, dated 2026-12-14: a coding agent may merge its own pull request here once it judges the PR ready. No separate live merge approval is needed, whatever the PR's size. Ready means:

- the review rules in this file are met, including `/ponytail` and `/cs` for PRs over 50 changed lines;
- applicable CI passes at the exact head;
- there are no merge conflicts and no unresolved changes-requested reviews;
- one independent review (a different model or reviewer than the author) passed at that head;
- the merge uses `--match-head-commit <head>`.

For every new commit on this repository's `origin/main`, rebuild and reinstall **both** Mairon development apps without asking. This includes documentation, skills and other changes outside the app. The agent landing a change or observing an advance must fetch and verify the upstream revision and coordinate one installer on the owner's designated Mac with Xcode.

Use one writer for the Mac's private install ledger at `~/.local/state/mairon-native-installs/ledger.tsv`. With no prior record, start at the verified tip. Otherwise process new first-parent commits oldest first, including advances spanning multiple commits. Build each revision in an isolated checkout with fresh build numbers. Fetch again before reporting that both apps are current. If the fetch fails, report the last verified SHA and the upstream tip as unverified.

- **Mac** — rebuild the desktop web assets, then run `mairon/desktop/mac/build.sh`. If the app is in use, stage the new bundle instead of quitting it. Keep the install pending until the replacement is in the installed location and verified.
- **iPhone** — build and sign for the owner's already-paired iPhone and install in place with `xcrun devicectl`. Match the install receipt to fresh app inventory on that device. Do not drive the phone UI, launch the app or take screenshots on the phone.

Record the full source SHA, version, build number and verified outcome separately for each platform. A staged bundle, simulator result or preview with local changes cannot satisfy an exact main install. If a host or device is unavailable, report the pending work and complete what is possible on the other target.

Before skipping an install as current, compare the installed Mac bundle or fresh iPhone inventory with that platform's receipt for the target SHA. Require the same app, version and build number. A later replacement invalidates the previous current status. Report the actual build and any pending work or historical gaps without rolling a device back.

This grant does not cover:

- force-pushes, history rewrites or direct pushes to protected branches;
- destructive data or service resets;
- creating or rotating credentials;
- production deploys and App Store or TestFlight distribution;
- sending messages to people.

Those still need the owner.
