---
name: advice-assistant
description: Use when collecting independent full-scope second opinions preferentially from configured cloud assistants (3 Dots, 3 Gemini assistant agents on gemini.google.com/agent, and Instinct) instead of local CLIs, excluding /wa (web-advice).
---

# /advice-assistant — cloud-assistant-first independent second opinion

Cloud-assistant-first variant of [`/advice`](../advice/SKILL.md). Dispatches independent cold-prompt, full-scope reviews to configured **cloud assistants** preferentially instead of local CLIs, and **excludes `/wa` (`web-advice`)**.

This skill owns only the assistant-first routing order, surface constraints, round cap / `/harness` trigger, and transport delivery verification. Reuse the canonical contracts without duplicating them:
- Cold prompt, channel preamble, and full-scope coverage: [`../static-review/SKILL.md`](../static-review/SKILL.md)
- Scope pinning, exact 40-hex SHA or `DOCUMENTS sha256:<bundle hash>` binding, `1800s` attempt deadline, and access modes: [`../advice/review-process.md`](../advice/review-process.md)
- Identity deduplication, smoke test, candidate roster, and class caps: [`../advice/reviewer-selection.md`](../advice/reviewer-selection.md)
- P0/P1/P2 findings, quorum counting, receipts, and terminal verdict format: [`../advice/reconciliation.md`](../advice/reconciliation.md)

## 1. Pin scope and authorize outside routes

Follow [`../advice/SKILL.md`](../advice/SKILL.md#1-pin-the-question-and-complete-scope) and [`../advice/review-process.md`](../advice/review-process.md#1-pin-the-question-and-complete-scope).
- Cloud assistants need retrievable pinned sources (repository, PR number, full 40-hex base and head SHAs).
- Outside-route disclosure authorization still binds: require `ADVICE_OUTSIDE_ROUTES` (`dot,gemini-agent`) or explicit task authorization; Instinct resolves authorization through [`../instinct/SKILL.md`](../instinct/SKILL.md).
- Keep the user's question with the orchestrator. Send each reviewer only `static-review`'s channel preamble and filled template.
- Source approval never replaces separate [`/er` evidence review](../evidence-review/SKILL.md).

## 2. Cloud-assistant-first roster and exclusions

Default quorum follows [`../advice/SKILL.md`](../advice/SKILL.md#2-select-independent-reviewers) (two independent full-scope votes by default unless a repository rule or explicit request requires more). Resolve actual account bindings from machine-local config — never hardcode personal account names or emails.

| Priority | Class / Count | Surface & Local Binding | Counting Rule |
|---|---|---|---|
| 1 | **3 Dots** | Configured Dot accounts resolved via `~/.config/dot/config.json` (`default_account`, `DOT_SECONDARY_ACCOUNT`, `rotation`) using `--account <name>` with `DOT_ROTATE_ON_LIMIT=0`. See [`../dot/SKILL.md`](../dot/SKILL.md). | All Dots collectively supply **at most 1 counted vote**. |
| 1 | **3 Gemini assistant agents** | **`https://gemini.google.com/agent`** (**Gemini Agent**, NOT plain Gemini chat). Three independent Aside profiles (`G1`/`u0`, `G2`/`u2`, `G3`/`u4`) bound in `~/.local/state/gemini-agent/config.json` via the host-installed `gemini-agent` skill. | Each separate fresh cold context counts independently under [`Identity`](../advice/reviewer-selection.md#identity). |
| 1 | **Instinct** | Configured peer assistant via [`../instinct/SKILL.md`](../instinct/SKILL.md) and `~/.config/instinct/config.json`. | **At most 1 counted vote**; distinct reviewer class from Dots (may pair with 1 Dot vote). |
| 2 (fallback) | Local CLIs / native static / Hermes | Only if the cloud-assistant roster cannot fill remaining quorum within authority and deadline; follow [`../advice/reviewer-selection.md#order-of-attempts-for-a-missing-vote`](../advice/reviewer-selection.md#order-of-attempts-for-a-missing-vote). | Existing `advice` tier caps apply. |

**Hard exclusions and safety rules:**
- **Exclude `/wa` / `web-advice`.** Never dispatch `/wa` or `web-advice`, and never substitute plain Gemini web chat for `https://gemini.google.com/agent`.
- **Leave Claude Duet untouched.** Never send review requests to, steer, or disturb Claude Duet.
- **Preserve sessions and drafts.** Never overwrite or clear active user drafts, sign out of Google, transfer cookies/sessions across profiles, click Stop on active agent tasks, or attach to personal/default browser profiles.
- **No secret leakage.** Never print raw secrets, tokens, credentials, private emails, or gateway/door URLs in prompts, PR comments, or receipts.

## 3. Round budget and `/harness` escalation

- **Default cap: 6 review rounds** per PR or target (matching [`pr-lifecycle`'s six-round default](../pr-lifecycle/review-routing.md#codex-review-dispatch)).
- **Renewal:** After 6 rounds, do not auto-start round 7. Further rounds may be authorized explicitly in **blocks of 6** (rounds 7–12, etc.).
- **Mandatory `/harness` check at 12 total rounds:** Before requesting or dispatching round 13, stop and run `/harness` (see [`../harness-engineering/SKILL.md`](../harness-engineering/SKILL.md)) to diagnose why review is taking so long and whether recurring mistake patterns are not being fixed or generalized into instructions, tests, or automation.
- Record each round number, reviewed SHA, seats dispatched, dispositions, and remaining budget in the orchestration ledger.

## 4. Delivery verification

Treat no send as delivered until confirmed at the destination; delivery, acknowledgement, or an Activity card alone never counts as approval.

- **Dots (`dot.sh` on local Mac / Aside profile on cloud agent):**
  - Always pass an explicit `--account <name>` and `DOT_ROTATE_ON_LIMIT=0`.
  - On exit `4` from `send-once` (send unverified in page text), do **not** blind-retry or immediately rotate: run `dot.sh --account <name> read` (or inspect the intended conversation) first to verify whether the message actually landed.
  - On exit `3` (`DOT_DRAFT_PRESENT`), follow [`../dot/transport.md#peer-draft-policy-decision-lives-here-not-in-code`](../dot/transport.md#peer-draft-policy-decision-lives-here-not-in-code).
  - Read back the full SHA-bound reply in the same conversation before counting the vote.
- **Gemini assistant agents (`https://gemini.google.com/agent`):**
  - Drive through **Aside background REPL** (see [`../aside-browser-default/SKILL.md`](../aside-browser-default/SKILL.md)) on each seat's dedicated agent-owned profile (`u0`, `u2`, `u4`). Never operate a focused user tab.
  - Before sending, verify the page URL is `https://gemini.google.com/agent` (not plain Gemini chat), the signed-in account matches the binding, and the composer is empty.
  - After sending, verify the unique submission marker persists after reload and read back the complete response in that same session.
- **Instinct:**
  - Send and read back through [`../instinct/SKILL.md`](../instinct/SKILL.md) (`send --file <msg>` and `read --theirs`), verifying delivery before counting the attempt.

## 5. Reconcile and report

Enforce the `1800s` end-to-end attempt deadline from [`../advice/review-process.md`](../advice/review-process.md#3-enforce-the-attempt-deadline) and reconcile per [`../advice/reconciliation.md`](../advice/reconciliation.md#5-reconcile-and-report).
- Report every candidate in the roster (disclosure-safe alias, health/smoke evidence and time, attempted yes/no, outcome or evidenced skip reason, receipt/next action).
- Classify findings using `advice`'s P0/P1/P2 format (`P0` blocks; `P1`/`P2` alone are nonblocking and batched with fixes/dispositions).
- Record per-attempt receipts (attested remote metadata, send/observation clocks on the orchestrator host, exact prompt hash, coverage, verdict).
- End with **exactly one** canonical `advice` verdict line (no alternate labels):
  - `VERDICT: APPROVED at <SHA>`
  - `VERDICT: NOT APPROVED at <SHA>`
  - `VERDICT: WITHHELD at <SHA> — <reason>`
  (Use `DOCUMENTS sha256:<bundle hash>` only for unbound saved-document bundles where the route permits it.)
