# Harbor native command completion

## Outcome

Harbor releases a Codex 0.172.0 scoring trace when it can verify native
command output that uses the runtime's truncation format or records a
terminal poll before its paired completed item.

## Scope

This repair covers native command response binding in the existing Harbor
adapter. Fixture formats, release sanitization, credential handling, network
policy, and model selection are outside this change.

## User story

An experiment coordinator can score a completed trial when the native
runtime truncates a large tool response or records the terminal poll first.
The released trace preserves the bytes the subject saw and the order in
which the runtime recorded them.

## Acceptance

- Validate the native warning's token and line counts against the completed
  command and verify the exact UTF-8 excerpt. Preserve the warning and
  omission marker in the model-visible trace.
- Accept a terminal poll on either side of its matched command completion
  only when session identity, exit code, and the full stream agree.
- Keep existing truncation support and withhold mismatched artifacts.

## Proof plan

Use real pinned Codex in network-disabled Docker with a scripted loopback
provider to capture both native forms. Compare the current and candidate
verifiers on the same captures. Run regression checks for mismatched counts,
excerpts, exits and session identities, then run the Harbor test suite.

## Mock and risks

There is no rendered interface. A malformed response could otherwise be
released as evidence of output the subject never saw. The complete native
item, process status, UTF-8 bounds and existing release scans constrain what
can enter the scoring trace.
