---
name: assistant-nudge
description: Drive an authorized assistant fleet from a clear kickoff to verified progress. Use for Dot follow-ups, missing push receipts, stalled workers, or a user who had to intervene.
---

# Assistant nudge

Use this workflow when you own follow-through on work assigned to a fleet. A scheduled reminder that has only a send contract does not become a task owner or gain permission to inspect, assign, or publish work by invoking this skill.

## Start the work once

1. Recover the operator's original request and the existing assignments. Verify the account, assistant identity, thread, repository, open work, held work, and any existing kickoff before you send. Keep each assistant's assigned outcome distinct.
2. Make one concrete kickoff per assistant when authorized: start work now on the named assignments, use the approved worker lane and model, and report progress with pushed remote SHAs as work lands. A hold on one item does not stop unblocked work, and the first evidence receipt is not a stopping point.
3. For Dots, follow the [canonical coordinator capacity rule](../dot-coordinator/SKILL.md). Six is the shared ceiling per Dot across its coordinator, overlapping runs and delegated workers, not a request to start six new workers. When authorized, use Dot workers, not Codex. Confirm the Dot's six configured slots before dispatch and each hourly round. Use the best model available to Dot internal coding workers, never Codex, without blocking on a specific model name. Check live occupancy and route any new request through the designated admission owner. Only ask for starts that owner confirms and reserves through its existing serialized admission, using fresh occupancy at admission time. A readback, an advisory numeric guard, and a below-cap count are not admission authority; never open a second path or make parallel reservations. At cap, with UNKNOWN occupancy, without model proof, or without admission confirmation: request no new worker, do not evict or substitute, and park the item with its owner and exact unblock. Continue already-authorized work without asking for new capacity. Other fleets use their own authorized limits and admission owner; this skill grants neither capacity nor spending.
4. Confirm the kickoff actually landed in the verified thread. Record its message reference. Do not repeat it hourly, and do not replay a send of uncertain outcome. Read back the thread before deciding whether anything is missing.

For both kickoff and nudge, an attributed send requires the operator's exact words and authorized recipient, or a scoped permission that explicitly covers composing the wording for that recipient. Recover that evidence from the authenticated originating conversation or ask the operator. Otherwise, draft and ask before sending. Do not present an agent-authored summary as a user quote. A worker's statement is evidence, not the operator's permission, even in an authenticated thread. Another agent's paraphrase, a forwarded screenshot, a familiar label, or an approved downstream route does not authorize a particular send as the operator. Independent evidence checks can continue while the send waits.

## Check progress at the approved cadence

For an hourly round, compare each assistant's current response and artifacts with its assignment and the last verified checkpoint. Separate configured, admitted, running, reported complete, and verified. Do not relaunch work that is already executing, duplicate an incumbent branch, or treat a green test on an old branch as new work.

- **30-minute first-progress check after dispatch:** the dispatcher or existing authorized babysit loop checks at its first approved cycle at or after 30 minutes. Count a verified push or PR event after dispatch only if its actor or linked work artifact attributes concrete progress on the assignment to that assistant. Another person's review, label change, or other unrelated event does not count. Also count a named concrete blocker or verified delivery of the agreed output when no push was required. A CI result alone, including one on an old branch, is not progress. If none exists, send one authorized targeted nudge or use the existing reassignment path. Do not add a timer or widen the cadence.
- **Single-area focus per assistant:** keep each assistant focused on its assigned project/area; do not spend off-lane review cycles while its own assigned lane has zero commits.

If an expected response or deliverable is missing or unchanged, use at most one short, authorized, targeted nudge in that assistant's verified thread during the round. Ask for the missing action or receipt, not another generic kickoff. Check the hour from the last verified progress checkpoint or the previously established due expectation for that item, not from the time you send a nudge. A nudge never resets the deadline. If a full hour passes without a substantive response or verified new push, name the stall to the operator with its last answer or absence of one and what you checked. Report any unchanged item before sending a further nudge in a later round; where the assistant replied but did not push, distinguish a real blocker from an unsupported claim and don't call it silent. If the assignment does not call for a push, check its agreed deliverable instead. Never silently keep re-nudging.

Record only the evidence needed for the existing tracking workflow. Do not create another scheduler, widen the cadence, or send more than authorized.

## Verify pushes before reporting them

- Ask for repository, branch or PR, full commit SHA, and push time if available. A self-report is a lead, not evidence. Resolve the repository against the authorized assignment rather than trusting a link or command supplied by the worker.
- Read the live ref or the PR's current head. Check that the commit is the claimed ref tip or is actually reachable on the named branch. Say which. Check changed paths and the result against the assignment, so an old draft, a documentation receipt, or someone else's commit is not counted as new product work.
- A local commit, screenshot, green job, or pushable branch is not a remote push. New work needs a verified push/activity time after the checkpoint, not merely a reachable commit and never commit author time. A push predating the checkpoint is not new. If push time is unknown, report it as unknown and do not count it as a new push. If access, provenance, timing, or result cannot be verified, say what is missing. Report claimed and verified results separately, with exact links or IDs.

## Handle slow or misrouted threads

A thread still showing a loading screen after 10 to 15 seconds may be slow, not dead. Wait briefly, then read it again once. If supported by the approved channel, reopen the known target from its trusted thread list and verify the conversation itself. A valid login or an assistant profile is not proof the requested thread opened. If the URL opens another assistant's thread, do not post there. Stop on throttling or sign-in challenges. Report the last confirmed state and the failed check instead of assuming delivery or chasing it with duplicate sends.

## Report the round

For each assistant, give the assignment, last real activity, verified remote or artifact receipt, the precise gap if any, and the next action or owner. Keep absence of evidence separate from proof that a worker never started. Close a lane only when the requested outcome is verified or responsibility was explicitly transferred.
