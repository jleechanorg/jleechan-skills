# Mairon conversations and repair decisions

## Outcome

Give the operator a clear choice between talking to Instinct and requesting
work on a machine. Distinguish a worker finishing generation from a reviewed
candidate passing its regression.

## How it works

```mermaid
flowchart LR
    Phone["Mairon on iPhone"] -->|Instinct draft| Messages["Messages on iPhone"]
    Messages -->|User sends| Instinct
    Instinct -->|Reply| Messages
    MacMessages["Mac iMessage bridge"] <-->|Separate channel to the same peer| Instinct
    Phone <-->|Private HTTPS over Tailscale| Gateway["Linux gateway"]
    Gateway <--> Queue["One Linux queue"]
    Queue <-->|Local| Linux["Linux worker"]
    Queue <-->|SSH| Mac["Mac worker"]
    Mac --> Proposal["Proposal for review"]
    Linux --> Proposal
    Proposal -->|Approved bytes| Verify["Coordinator checks pinned Git snapshots"]
    Verify -->|Local CLI decision| Queue
    MacMessages -.->|Coordinator checks sender and work ID| Queue
```

The queue keeps work history available when the Mac sleeps. A queued Mac
job still needs the Mac. The phone can reach Instinct without either worker.
A configured gateway and a credential in Keychain are required for work.
The Messages account and recipient determine delivery. Check the address
and iMessage availability before sending.

## Non-goals

No automatic chat ingestion, browser dispatch, Slack fallback, automatic
model selection, provider attestation, unattended execution of generated
code, push notifications or PR merging. The registry remains a preview.

## User stories

- I can draft a message, see where it goes and review it in Messages without
  starting a supervisor job. Both free-form and work-specific drafts identify
  the reply, preserve explicit user instructions and name the applicable repository rules.
- I can switch to Supervisor, pick a host and operation, and see my request,
  result, evidence and stop control. A pending request keeps its saved ID.
- As a coordinator I can reject a bad proposal or attach a verified decision
  to the same work ID without altering worker history.

## Interaction sketch

```text
Mairon                                           Settings
[ Instinct | Supervisor ]
Instinct                             Supervisor
What would you like me to work on?        User task
Review and send in Messages.          Mairon · host · kind
                                      Status and output
                                      Work ID and evidence
[ Message Instinct       ↑ ]          [ Describe the task  ↑ ]
```

## Acceptance and proof

Run the Swift tests and headless UI suite. Check draft encoding, one
recipient, separate composers, setup, Keychain persistence, and refresh.
Use a real local worker response. Require an initial assertion failure,
a clean focused rerun and a passing test file, each on its own snapshot.
Reject broken syntax, a working but incorrect implementation, and a test
that passes only through a baseline side effect. Check the final work ID
and decision on the client. Exercise mismatched digests, duplicate reports,
restart and unauthorized gateway writes with the Rust suite.

## Risks

The trusted CLI can attest a decision. The HTTP gateway cannot. Review
the candidate, tests and repository before execution in a disposable
environment. A Git snapshot alone cannot contain arbitrary code. A receipt
covers the selected tests only. Treat any provider statement in a Messages
reply as a peer report. The phone cannot independently verify inference.

## Paired installation

The development Mac can preconfigure a trusted phone through its app
container. [Paired setup](README.md#set-up-a-development-phone-from-the-mac)
checks the Linux host identity and authenticated gateway, stages a short-lived
transfer, and requires the phone's own authenticated list result. The operator
sees the contact and live job count without entering any connection details.
A failed setup can be retried from the Mac. A nonce correlates the receipt
to this attempt. It does not authenticate a user. Protect both the developer
pairing and the phone. Device unlock and private network access remain iOS
prerequisites. Confirm receipt correlation, secret removal, expiration,
malformed data, Keychain failure and persistence across relaunch.
