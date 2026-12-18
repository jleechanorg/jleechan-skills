# Mairon Assistant Directory

## User story

From desktop Mairon, I can see who is configured, what each assistant is working on when that is known, when that status was last verified, and where I can open the verified private room. I can see missing or stale evidence without asking the app to send a message.

## Screen

Add an **Assistants** view to desktop navigation. Each row shows display name, registration status, current task, last verified time, and **Open room** when an exact route is verified. Show configured assistants independently, even if they share a provider or display name. A configured roster may include expected identities with no active registration; label them **Not registered**, do not hide them or present them as working. Roster length and sort order are data, not product constants. Use eight neutral synthetic records, including two with the same provider, for layout coverage.

```text
Assistants
Name          Registration     Current task         Last verified   Room
Assistant A   Registered       Checking a draft    2 min ago       Open room
Assistant B   Registered       Stale               22 min ago      —
Assistant C   Not registered   Unknown             —               —
```

A missing task receipt is **Unknown**, not Idle. Show Idle only when the latest verified receipt explicitly says so. Timestamp reflects the observation, not a cache refresh or the screen load. Show stale task evidence as stale rather than current. Do not infer work from a provider being online, busy, or reachable. Accessibility: rows and actions must work by keyboard; status must not rely on color or a tooltip alone.

## Read-only data contract

The directory consumes a sanitized, paired-client projection from existing destination and status producers. Stable registry ID is the join key; bind receipts and room routes to the exact destination revision/account on the producer side. Mismatched, unverified, expired or out-of-order receipts cannot override a newer exact one. The display projection is a snapshot with stable row identity and explicit absence for task, observed time, and room. A stale or unknown value stays distinguishable from unset configuration. Missing producers yield no invented status.

The local relay destination file is routing configuration, not task history. The current lanes response exposes identity, reachability, revision and capability flags; it has no task or verified browser-room field. The pinned placement catalog and capability receipts are separate placement inputs and must not be mistaken for running-task evidence. A room-transport contract by itself is not registration. Reuse existing accepted task/status observations; this screen does not poll providers, create registrations, grant access, or send work.

Expose an **Open room** action only when the trusted producer has supplied the exact room route for that same registered identity. Route resolution is paired-client only and validates origin and revision before opening. Missing or outdated binding gives no action. Do not expose endpoint or credential paths, account email, raw status payloads or unverified URLs. Do not bundle private room URLs or live roster data in examples, logs, screenshots, or client defaults.

## Build order and tests

1. Specify and test the read-only sanitized projection with deterministic synthetic registry rows and receipts. Cover provider duplicates, missing and expired receipts, conflicting/reordered receipts, a revision change, and unknown or unregistered state.
2. Build the desktop view against that contract, not against a copied list of room names. Use human-readable freshness and a stable sort; empty/state failures must not make the whole screen disappear.
3. In a paired local build, verify real keyboard/room-action behavior with intercepted fixture routes. Check that an unregistered row, an expired binding and a mismatched revision cannot open a room. Visually inspect wide/narrow layouts and screen reader labels. No real provider call or background polling in this test.
4. Separate author, source reviewer and applicable visual reviewer. This specification stages the work and makes no production change. Live producer wiring, onboarding, relay enrollment, native/iPhone rollout and permission changes are outside this draft.
