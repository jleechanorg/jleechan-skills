---
name: preflight
description: "Use before writing code on any PR or task that will later need review, a runtime, and proof. Verifies two independent AI reviewers, runtime/server/test-data/evidence permissions, a decoded proof-capture smoke test, and git write access, then fixes or reroutes each failure instead of stalling. Points to the per-repo preflight checklist when one exists."
---

# /preflight — Step 0 pre-coding preflight

Run this **before writing code** on any change that will later need review, a running system, or proof. The goal is that no PR reaches green and then sits unreviewed or unprovable because a reviewer, server, account, capture host, or push path was never checked. Step 0 in [pr-lifecycle](../pr-lifecycle/SKILL.md) is the lifecycle hook; this skill is the procedure behind it. For general host-capability probing on a large or unfamiliar task, see [preflight-capability-smoke](../preflight-capability-smoke/SKILL.md).

Keep other lanes moving while the preflight runs. A preflight checks one lane's review, runtime, and proof path; it never parks the rest of the fleet.

## Checks

Record each row as **PASS**, **REROUTED** (works through a named alternate route), **HELD-BY-OPERATOR** (an action the operator reserved for themselves), **N/A** (with the reason), or **FAIL** (with the exact error).

1. **Identity and pins.** Record the repo, branch, exact head and base, and which writer owns the lane. A stale checkout or a second writer is a finding.

2. **Two independent AI reviewers** (one where the [non-production one-reviewer rule](../pr-lifecycle/review-routing.md#review-obligations-by-changed-claim-and-risk) applies). Name the reviewer seats or models that did **not** author the change, and show each one live with an actual review result or a successful live probe at the current head. Record seat, model, and receipt for each.
   - Independent internal reviewer seats on different models count when each reviews work it did not write.
   - Hosted review bots (for example a PR review app) are a bonus channel, not a requirement. They may skip drafts, rate-limit, or hide remaining quota; that does not fail the row when two independent seats are live.
   - Two probes that share one review channel or one model are one reviewer, not two.
   - A quota-exhausted reviewer (including one paused until a known reset) is excluded; name the fallback.

3. **Runtime and server access.** Boot or reach the local, dev, or preview server the change needs and record the response. Read the served revision (health or build-info endpoint) and re-pin when the environment drifted since the last proof. An offline runtime (a local engine or emulator) counts when its version and a real run are recorded.

4. **Test data and accounts.** Confirm the non-production test account, database, emulator, or fixture the proof needs. Create and manage disposable development or staging test accounts yourself where the environment allows it, and mark them as test users when the product supports that. Prefer emulators and synthetic data for persistence checks.

5. **Evidence host and capture.** Confirm the capture host or runner the proof needs: browser/Playwright, game engine, mobile simulator, or CLI receipt. Run a small smoke capture and **decode** it (frames decoded, image readable, receipt exit code) before counting it as PASS.
   - When the coding runner lacks a display, a device, or the credential for an authorized remote execution host, that is a runner limitation, not proof the host is down. Reroute: post an exact-revision proof script on the PR for the authorized host (or capture locally with an available browser), mark the row REROUTED, and keep coding. Do not stall waiting for credentials to be provisioned into the runner.
   - Call the exact execution path of a remote host; a bare root path or a health ping does not prove command execution.

6. **Git and artifact write.** Prove the push path the task needs with a real write and a readback. A write through an authenticated repository connector counts. A missing shell credential helper on one path is not a failure when another authorized path wrote and read back.

## Failure and reroute playbook

| Symptom | Meaning | Reroute |
|---|---|---|
| Remote-host credential missing in the coding runner | Runner limitation | Post the exact-revision proof script for the authorized host; mark REROUTED |
| Remote host returns a busy or 503 response | Executor contention | Retry immediately, then record the result |
| No display on the coding runner | Capture limitation | Local headless browser where the claim allows it; otherwise post the rendered-proof script for a graphical host |
| Bundled recorder or browser binary missing, or its download is refused | Tool gap | Use an installed browser plus the system media encoder; decode the result |
| Review bot skips drafts or is rate-limited | Channel limitation | Route to the required number of independent non-author seats (two, or one under the non-production rule) and record their receipts |
| Headless engine repro already shows the defect | Proof gap, not a coding blocker | Fix now; collect rendered proof afterward with the posted script |
| Shell git cannot read credentials | Path limitation | Use the authenticated connector and read back |
| Environment revision changed mid-day | Drift | Re-read health or build info and re-pin before the next run |
| Test-account setup needs admin access the runner lacks | Fixture gap | Use the documented provisioner, emulator, or synthetic fixture; report the exact missing binding if none works |
| Deploy or publication reserved by the operator | Operator hold | Mark HELD-BY-OPERATOR and continue offline or local lanes |

A reroute must keep proving the same claim, or explicitly narrow the claim. Never print, paste, or commit credentials while checking access.

## Receipt

Write one matrix per repo in the execution record or on the PR:

`Repo | Reviewers (seat, model, receipt for each required seat) | Runtime/server | Test data | Capture (decoded) | Git write/readback | Status per row`

Then list what broke, how it was fixed or rerouted, and anything that truly needs the operator.

## Per-repo checklists

If the active repository, or an installed opt-in plugin, provides a repo-specific preflight checklist, run it after this general procedure. It holds that repo's boot commands, expected revision endpoints, fixture rules, capture routes, and reviewer constraints. If none exists, use this procedure alone and note the missing checklist.
