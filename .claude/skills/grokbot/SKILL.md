---
name: grokbot
description: Find, read or steer an existing Grok bot by name or URL through /browser in background Aside. Aliases are /grok and /grokb.
---

# /grokbot

## Find the requested bot

Default to read-only. A request to steer a named bot authorizes only the
specified message. Finding a bot never authorizes a test send or a new bot.

1. Follow `/browser` with [browser-control](../browser-control/SKILL.md) and
   [aside-browser-default](../aside-browser-default/SKILL.md). Use only
   `aside-mcp` or `aside repl --account <id>` in the background on a verified
   agent-owned Aside profile. Record the frontmost app before and immediately
   after the first interaction. Stop on missing checks, focus drift, unavailable
   Aside or unverified isolation. Never show or activate a window, use the
   legacy Chrome helper, transfer sessions, call private APIs or fall back
   to another browser. The stricter boundary applies even on older installs.
2. Use the supplied `https://grok.com/bot/<bot-id>` or a matching private
   `~/.config/grokbot/config.json` route when available. Otherwise, after
   verifying the account below, find the requested name in Grok’s rendered
   bot list or search. Inspect only relevant bot links. Match the full
   displayed name and an exact HTTPS grok.com bot path. Never infer an ID
   from a title, select a regular chat or assume a default bot.
3. With the CLI, use `await listBrowserTabs()` to locate a background
   candidate and `attachBrowserTab(tab.targetId)` to inspect it. If no such
   tab exists, use a task-owned background tab under the same safeguards.
   Recheck the final URL, visible bot name and message destination before
   composing. Hold on conflicting identifiers, ambiguous matches, no match
   or an unexpected redirect. Request the exact bot link if needed.
4. Keep names, IDs and account details private. Do not switch accounts to
   bypass limits. A dry run is read-only. Inspect the current UI controls
   each time and close only tabs created for this task.

## Identity, destination and one writer

1. Establish the expected signed-in identity from the user's current request
   or trusted private configuration. Verify it against the rendered account UI
   before reading conversation content or composing. Login presence alone is
   not an identity match. Return identity-match booleans, not email/account data.
   If identity cannot be verified, stop without sending; do not enter credentials,
   attempt an auth repair or grant new access.
2. Verify the bot URL plus visible conversation title and relevant context.
   A redirect is neither success nor failure by itself. Ambiguity means HOLD.
   Read only the context needed for the requested task and duplicate check.
3. Keep one writer for this conversation/composer through the existing owner
   checkpoint. Preserve active peer drafts and edits; do not clear, submit or
   overwrite a peer's text. If ownership is uncertain, inspect read-only and
   return the conflicting scope. Sending requires positive evidence that the existing
   ownership mechanism establishes the sole current conversation writer, across
   request IDs and senders; an empty composer or request-scoped receipt alone
   cannot establish exclusion. If that mechanism or checkpoint is unavailable
   or unproved, HOLD without typing. Do not install another lock service or sender.
4. Do not copy cookies, browser profiles, local storage, tokens or credentials.
   Never launch a second browser against an occupied profile, delete locks or
   resync sessions. If the existing authorized browser is unavailable, name the
   transport/identity blocker without treating a new profile as logged in.

## Read or send

For a read-only request, inspect the requested existing conversation and report
the source/head and original artifact timestamps actually available. Never
type, clear a draft or send a test message merely to prove the skill works.

For an authorized send:

1. Preserve the exact requested payload and scope in the existing task checkpoint.
   For a work request include its existing ID, retained owner/scope, exact head,
   next authorized action, acceptance, checkpoint and resumption trigger. This
   skill does not grant work authority, ownership or extra execution capacity.
2. Reuse one stable logical-request marker across retries, routes and runs.
   Before typing, inspect prior delivery receipts and the rendered conversation.
   An already-delivered marker returns its prior receipt, never a second send.
   An unresolved prior attempt is UNCERTAIN: inspect read-only and do not resend.
   Preserve that state in the existing owner checkpoint across interruptions;
   a fresh invocation or new marker is not permission to duplicate the action.
3. Persist the stable marker, exact payload hash, target, writer and pending-attempt
   state in the existing durable owner checkpoint before typing. Verify that
   state can be recovered across interruption; unavailable persistence means HOLD.
   Immediately before submit persist UNCERTAIN and verify that write succeeded.
   Only positive delivery readback may transition it to DELIVERED; a crash leaves
   the uncertainty hold intact. This uses the existing checkpoint, not a new ledger.
   Revalidate identity, target, one writer and send authority. Before typing,
   require an empty composer. Preserve every existing draft, even your own or
   a matching draft on resume. Stop without editing, clearing or submitting it.
   Fill only through the supported UI. Immediately before sending, recheck
   background focus and the complete composer against the exact payload.
   If either check fails, stop without submitting or changing the draft.
4. Submit once using the observed enabled send control. Verify the exact outgoing
   message rendered in the intended conversation and a cleared composer. A click,
   URL, process exit or changed Working badge is not verified delivery.
5. After timeout, disconnect, mismatched readback or incomplete verification,
   report UNCERTAIN with the target/request marker and do read-only reconciliation.
   Do not automatically retry, send a correction, rotate accounts or clear drafts.
   There is no destination idempotency or exactly-once guarantee.

## Receipts and follow-through

Keep these claims separate, bound to the same request marker and target:
- DELIVERED: exact outgoing content and cleared composer were observed.
- PICKED_UP: the named incumbent explicitly accepted that bounded request.
- EXECUTING: an attributable original command/test/artifact proves actual action
  at the stated head; acceptance, generic Working and queued CI are insufficient.
- CHECKPOINT: owner/head, acceptance state, original evidence time, current action,
  next action, hold and trigger are recorded through the existing checkpoint.
- COMPLETED: acceptance was independently verified against the actual artifacts.

Use bounded observations under the current task's existing deadline; do not
create a scheduler or daemon. Polling and status refresh never change the last
execution timestamp. A claimed result must be checked at its source. Report
unverified delivery/pickup/execution honestly and keep remaining owner work
retained. Preserve the caller's shared capacity limit, one source/native operator,
privacy rules, human approvals and explicit denials. No source assignment is
created by a route label, bot reply or this skill's installation.
