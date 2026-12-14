# Mairon Instinct message routing

## Outcome

Make an Instinct draft read like a direct agent request. Preserve the operator's
request, give replies a correlation ID, and include concise routing guidance for
authorized host work.

## Non-goals

- Automatically send an iMessage or claim that end-to-end messaging has been
  proven.
- Change the selected recipient, inference provider, or Supervisor task flow.
- Start host diagnostics for ordinary conversation or silently reroute when a
  requested destination is unavailable.

## Acceptance

- Every outgoing header links to the [Dot handbook](https://github.com/jleechanorg/roadmap/blob/main/operations/dot-operator-manual.md) and the
  [Dot AGENTS.md in Git](https://github.com/jleechanorg/jleechan-skills/blob/main/dot/AGENTS.md).

- Every outgoing header gives a quick Tailscale proof command (`tailscale status && tailscale ping --c 1 --timeout 5s <peer>`) and tells the recipient to get Tailscale working and follow the handbook if it fails.
- The boilerplate tells the recipient to act on the requested outcome now and ask only for a decision or action only the user can take (the autonomy line).
- A free-form draft includes a generated correlation ID and the complete
  operator message.
- A job-status draft uses that job's stable ID in both the request and reply
  marker.
- The first line is `MAIRON <id>` and the reply marker is
  `MAIRON <id> | <your reply>`.
- The boilerplate asks for authenticated, host-specific Tailscale HTTPS and the
  applicable `AGENTS.md` only for host work, and gives explicit user requests
  precedence.
- IDs containing a line break, control character, or `|` are rejected.
- Existing recipient validation and URL encoding remain covered by the Swift
  tests.

## User story

Before, the draft required Instinct-only inference, added a fixed network
diagnostic checklist to every request, and failed to let the operator's
request govern the task. After, I can write a task in Mairon, review a
conversational draft in Messages, and get a reply correlated to my request.

## Tenets

Follow the operator's explicit request, repository instructions and the
destination's available authorized route. Keep the original request intact and
make the handoff's limits visible. This change is scoped to the message draft;
the Supervisor remains a separate interface.

## Proof plan

- Run `swift test --package-path mairon -j 1` and verify correlation, recipient,
  URL encoding, request preservation, and ID validation.
- Compare the real simulator landing screen before and after the copy change.
- Do not send a message; simulator screenshots and local unit tests do not prove
  delivery or a reply.

## Mock or exemption

The UI proof uses the isolated simulator with a synthetic draft. No Instinct
service or external recipient is contacted. No mock is used for the Swift
URL-building unit tests.

## Risk and known limits

The general-message UUID is generated when the URL is built and is not stored
as durable conversation state. Job handoffs use their saved work ID. The
message template is mirrored in a Python constant; this PR has no consumer or
parity test for that constant. The draft does not prove that Messages sends it,
that the peer is reachable, or that Instinct replies.
