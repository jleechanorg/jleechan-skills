## 2. Select independent reviewers

**Required quorum.** Use two independent full-scope source votes by default.
Use one only when pr-lifecycle positively selects a one-source-review route and
the reviewer confirms its eligibility; preserve that route rather than starting
extra advice seats. An explicitly requested advice invocation follows the same
qualified count. Archive-integrity review is not source approval.
Stricter user, repository, security and domain requirements remain binding.
By default, in every repository, the two votes need not come from distinct reviewer classes. Dots and
Instinct are two distinct reviewer classes. A repository that requires distinct reviewer classes in specific cases states
that in its own instructions or an opt-in product plugin; see the [reviewer quorum policy](SKILL.md#2-select-independent-reviewers). The
mandatory supplementary-review substitution still needs two eligible advice
votes and applicable evidence review. Record the route/count before dispatch;
neither one-vote readiness nor advice approval changes merge authority.

### Capability profile and tier selection

Use only capabilities actually available and authorized. Keep one machine-local profile of seat label, host, actual
account/identity key, model, transport and command or profile reference, permitted scope/isolation row, disclosure
authorization, availability and attempt receipt. Use existing ADVICE configuration and owning transport skills; this
is an orchestration record, not a new runner, configuration parser or prompt framework. Do not put personal accounts,
destinations, credentials or host paths in this repository. Prefer a different CLI/model when one is available;
sharing an account or model with another reviewer does not disqualify a seat (see Identity).

| Tier | Available reviewers | Admission and counting |
|---|---|---|
| 1 — preferred | Authorized CLI seats including configured extras, Dot accounts, Gemini Agents and Instinct | Check the live roster. A pool of three Dots, three Gemini assistant agents (Gemini Agent at `https://gemini.google.com/agent`, NOT plain Gemini chat; e.g., slots `G1`/`u0`, `G2`/`u2`, `G3`/`u4`) and Instinct provides seven possible routes. Apply [Identity](#identity) to actual reviews. At most one Dot and one Instinct vote may count. They may pair when independently eligible. |
| 2 — fallback | Native static subagents; Hermes or Hermes-PC | Static subagents collectively count as at most one vote; Hermes instances collectively count as at most one distinct vote. Each counted vote must independently cover the entire scope. |
| 3 — last fallback | Existing authorized authenticated web chats through /web-advice | Use only after earlier-tier candidates cannot fill the remaining quorum. Preserve packet, upload, account-attestation and receipt rules. |

Start independent eligible reviews concurrently for the missing votes where transport, resource and runtime dispatch
limits permit. Retain valid votes and in-flight attempts with their existing deadlines. When a selected candidate
is unavailable, failed or timed out, use another eligible account or CLI; advance tiers when the current tier cannot
fill the remaining quorum. One unavailable provider does not exhaust the roster. Avoid duplicate requests and stop
new dispatch once quorum is met unless another authorized obligation requires it. Retain competent findings from
valid in-flight attempts. Every replacement is a new assignment under any per-PR dispatch budget.
The author, orchestrator and /research do not vote. One competent blocking objection can block.

Record availability separately from verdicts: AVAILABLE; UNAVAILABLE with missing capability, unsupported scope
or authorization reason; BUSY with an existing handle when known; QUOTA with a printed reset time when available;
or DUPLICATE when the same seat was already asked for this scope. Busy, missing, quota-blocked and duplicate seats do not reserve votes
or justify indefinite waits. Do not duplicate an active request. Keep the existing deadline and explicit-wait
rules for in-flight attempts. Delivery, acknowledgement and assignment are not approval.

### Candidate checks, fan-out and fallback

Before dispatch, enumerate the configured accounts and hosts in the capability profile, including alternate
CLIs and outside routes. Carry that roster, authorization sources, existing attempts and remaining dispatch
budget into orchestration delegates' task briefs, never cold reviewer prompts, which retain §1's exact templates.
Any exclusion needs its controlling instruction or observed constraint; a preferred CLI pair must not become
the delegate's only permitted reviewers. Preserve the active runtime's dispatch limits.

Check candidates with existing configuration, executable/auth status, verified account bindings and applicable
quota-cache receipts first. Independent read-only checks may run concurrently within host/profile limits.
Use a supported non-message health probe when it resolves an unknown needed for selection; record its scope
and time. A successful probe proves only what it checked, not review capacity or a vote. Do not send chat pings
or model prompts to every candidate as a health check, or make all probes finish before useful work starts.

**Up-front access smoke test (required).** Before dispatching to a seat for the first time in a task, smoke that seat, local CLI and cloud assistant driver alike. Candidates not selected or not used need no smoke, and probes never hold up useful work or another seat's dispatch. Record each result, probe type and time in the candidate report's health column. Use the cheapest supported non-message access probe on the seat's own transport: executable presence, verified binding and quota-cache state for a local CLI; supported runtime capability or known access for a native static seat, without launching a review as a probe; the transport checks in § Cloud assistant drivers for a remote assistant. Never send chat pings or model prompts as smoke; never create an account, login, profile or configuration to make a seat reachable; never borrow another session's cookies or profile. A passed smoke proves access at its time only — not review capacity, not quota, not a vote — and reserves nothing. A conclusive access failure such as missing authorization, configuration or required session marks the seat `UNAVAILABLE` with its reason and moves to the next eligible candidate without waiting. A verified quota window, recorded profile/resource contention, missing capability or scoped authorization restriction remains an eligible skip under the existing ordered-attempt rules. The smoke result itself is health evidence, never an attempt receipt or a new skip category. An uncorroborated timeout or busy result from a liveness-only probe leaves availability `UNKNOWN` when the other access prerequisites are verified. If that seat is next eligible, its ordinary first authorized review dispatch serves as the reachability check under the existing deadline and pickup rules; do not send another probe, retry or widen the route. Record any dispatch result as an ordinary attempt and apply existing fallback rules. A passed smoke never establishes review capacity, a vote or route exhaustion.

**Account for every candidate in the existing receipt and user-facing report.** Separate health checks from actual
review launches/sends. Use disclosure-safe aliases; keep verified identities and private evidence machine-local.

| Candidate / host alias | Health evidence and time | Review attempted? | Outcome or reason not attempted | Receipt / next action |
|---|---|---|---|---|
| Claude / host A | executable and binding verified | Yes | approved | complete review receipt |
| Codex / host A | explicit quota refusal, reset recorded | Yes | quota | refusal receipt; use eligible fallback |
| Cursor / host A | not checked | No | quorum filled by other eligible votes | counted vote receipts |
| AGY / host B | confirmed unexpired account quota cache | No | quota cache applies | original refusal and reset |

These rows illustrate the format, not actual attempts. Include configured extra and outside candidates. Valid skip
reasons include quorum met, an existing request, duplicate seat/request, a verified quota window, missing capability,
profile/resource contention, exhausted dispatch budget or a scoped authorization restriction. Cite the evidence or
instruction; unknown availability stays UNKNOWN. A probe is not a review attempt; missing receipts make a claimed
attempt UNVERIFIED. Never report all routes exhausted while an eligible unattempted candidate can fill a missing
vote within the remaining authority and budget. Show the unresolved gate and next eligible action when none can.

### Order of attempts for a missing vote

When a required vote is missing, work this list, within the remaining authority, attempt deadlines and dispatch
budget, before giving the final verdict. The order sets priority and tier admission still binds: launch candidates concurrently
within a tier, advance to the next tier only when the earlier tiers cannot fill the missing votes, and stop new
dispatch at quorum. Each line ends with a receipt or an
evidenced skip reason in the candidate report; an exhausted budget is such a reason. An outside route is authorized
when `ADVICE_OUTSIDE_ROUTES` lists it or the current task explicitly authorizes it
(§ Outside-route authorization and transports).

1. **CLI seats on this host:** every seat in § CLI capabilities, the alternate Claude seat and each
   `ADVICE_EXTRA_CLIS` entry.
2. **The same seats on every other configured host.** A shared account's quota makes the seat unavailable there
   too; a different account does not.
3. **Dot**, when authorized: rotate through configured accounts until one eligible verdict or the Dot route deadline, whichever comes first. Preserve other owners’ active work.
4. **Gemini Agents**, when authorized: check each configured account independently. Record busy, unavailable or excluded candidates and rotate without disturbing active work. Stop when the quorum is filled or the applicable deadline expires. Count only qualified cold reviews under [Identity](#identity).
5. **Instinct**, when its own skill authorizes it and attests its account identity. Its vote may pair with one Dot vote when both are independently eligible (see the reviewer quorum policy in SKILL.md).
6. **One native static reviewer**, and **Hermes**, when authorized, at `ADVICE_HERMES_CHANNEL` or the conversation
   /hermes resolves.
7. **Web chats** through /web-advice, when authorized: one provider at a time, each on a signed-in profile with
   an empty composer.

For a multi-seat PR source route governed by
[the audited cold substitution](../pr-lifecycle/final-approval.md#source-votes-when-external-lanes-are-blocked),
hold the native static seat in item 6 until all applicable external lanes,
including web in item 7, are exhausted as that rule defines. Keep the other
seats in their ordinary order. The held static seat is not a viable earlier
tier for purposes of admitting web. It never authorizes disclosure: record
an unapproved web route as unavailable with its authorization boundary, and
do not upload the packet to exhaust it. This narrow exception does not reorder
standalone advice, existing direct static routes, or stronger outside-only gates.

Check which outside routes are authorized at the start, not after the CLI seats fail. A seat that withholds because
it could not read a very large changed file in full has been attempted: move to the next seat. This list changes no
counting rule. An approval counts only with full-scope `COVERAGE:` under
[§5](reconciliation.md#5-reconcile-and-report); when its coverage statement is in doubt it does not count, and the
next seat is tried. A reviewer's later clarification can withdraw its approval; it never creates or repairs one.
When the external list finishes and votes are still missing, first evaluate the
[audited PR-only substitution](../pr-lifecycle/final-approval.md#source-votes-when-external-lanes-are-blocked).
If eligible and within budget, dispatch the held native static seat and await its
applicable verdict or deadline. Recount the existing quorum. Only if quorum
still falls short, `/advice` reports `WITHHELD` and a PR lifecycle continues under
[pr-lifecycle's self-review fallback](../pr-lifecycle/review-recovery.md#self-review-fallback-when-independent-votes-cannot-be-obtained).

### CLI capabilities

| Seat | Machine-local command override or default |
|---|---|
| Codex | `ADVICE_CODEX_CMD`, else `codex exec --yolo -m gpt-6.3-astra --config model_reasoning_effort=high` |
| Claude | `ADVICE_CLAUDE_CMD`, else `claude -p --model opus --dangerously-skip-permissions` |
| Claude alternate | `ADVICE_CLAUDE_ALT_CMD`, else the Claude argv with `--model <actual-model>` |
| Cursor | `cursor agent -p --force` |
| AGY | `agy --print="<review request>" --model gemini-helium-high --dangerously-skip-permissions --new-project` |
| Existing extra seats | `ADVICE_EXTRA_CLIS`, in configured order (unset by default); registration does not authorize a new reviewer |

These are capabilities, not required installed seats or a mandatory starting pair. Resolve eligible independent
identities from the machine-local profile before selecting them.

- **Configuration.** An `ADVICE_*` variable that is set but empty, unparseable, or names a missing or
  non-executable program makes that seat `UNAVAILABLE`. It never falls back to the default, because the default
  would run as another seat's identity. Machine-specific values (credential-store or profile directories, per-host
  wrapper paths, model aliases, account identifiers) live only in that machine's `~/.bashrc` as exported `ADVICE_*`
  values, never in this repository; this file may name a wrapper's shape (a `claudewa`-style wrapper that selects
  another credential store) but never a concrete path, digest or profile.
- **`ADVICE_EXTRA_CLIS`** registers more seats as `label=executable args`, separated by `|`, for example
  `ADVICE_EXTRA_CLIS='gemini-cli=gemini --approval-mode yolo -p|local-qwen=qwen -p'`. Parse it with shell-style
  quoting: `|` and the first `=` separate only outside quotes, then `shlex` the right-hand side into literal
  arguments, with no shell evaluation, globbing, command substitution or `~` expansion. Each `{prompt}`, as a whole
  token or inside one (`--print={prompt}`), is replaced by the request; with none, the request is appended as the
  last argument. An empty label or command, a duplicate label, an unparseable entry or a missing program makes that
  seat `UNAVAILABLE`.
- **No review-dispatch runner.** The orchestrator still launches each seat under §3 and owns its deadline and receipt.
  `quota_cache.py` only reads/writes the bounded quota hint; it never invokes a provider or starts/retries a review.
  A capability the orchestrator cannot bound end to end or cannot receipt is `UNAVAILABLE`; do not add a runner,
  wrapper, watchdog or timer.
- **Review readback discipline.** Bind each read to the existing attempt and
  inspect its complete attributable result once. An identical unchanged read is
  not a new verdict or progress: use the existing attempt deadline and
  completion signal, do independent work, and do not loop on the same capture.
  A completed, timed-out, or unavailable attempt is not polled again; route a
  missing vote through an eligible independent seat without duplicating work.

- **Quota walls fail fast.** A usage limit, quota exhaustion, exhausted 429 retry, rate limit, expired plan or similar
  account refusal makes the seat `UNAVAILABLE` with reason `quota` and the printed reset time. Do not wait, retry the
  same account or switch models around it; a separate account remains eligible.
- **Remember only confirmed quota windows.** Before launching each CLI seat, check the short-lived quota record:
  ```bash
  python3 "$HOME/.claude/skills/advice/scripts/quota_cache.py" check --provider <verified-provider> --identity-sha256 <verified-account-identity-sha256>
  ```
  `ELIGIBLE` permits the normal launch. `QUOTA_BLOCKED` means skip that exact account until its printed UTC reset
  time and continue the fallback route. Derive the identity digest from the account identity in an existing,
  verified machine-local seat binding; checking the cache must not trigger a new provider request. Do not use a
  guessed seat label, email, token, credential path or model name as identity. Pass only this SHA-256 digest, never
  the raw account identity. If no verified account binding is available, fail open and use the normal seat admission
  path; do not use the cache to skip a reviewer. The cache key combines the verified provider and account-identity
  digest. Cache only an explicit provider quota response and reset time:
  ```bash
  python3 "$HOME/.claude/skills/advice/scripts/quota_cache.py" record --provider <verified-provider> --identity-sha256 <verified-account-identity-sha256> --model <actual-model> --observed-at <quota-response-observation-time> --reset-at <provider-reported-ISO-8601-reset>
  ```
  The record includes its observation time and is stored with private permissions under `/tmp`; it contains only a
  keyed hash of the provider/account digest plus provider, model and UTC times, never credentials, raw identity or raw error text. No printed reset
  means no cache entry. Record the timestamp from when the provider response was observed, not when the record
  command happens to run. The cache orders quota and success events by that timestamp, so a delayed quota write
  cannot re-block a seat after a later successful probe. A fresh successful probe performed by the normal review
  path clears an earlier record before counting that seat as available:
  ```bash
  python3 "$HOME/.claude/skills/advice/scripts/quota_cache.py" clear --provider <verified-provider> --identity-sha256 <verified-account-identity-sha256> --observed-at <successful-probe-observation-time>
  ```
  Expired records clear themselves. Cache lock contention, invalid paths, and unavailable storage fail open and must
  not stall or deny an authorized attempt. The cache is a scheduling hint, not a second quota detector: record only a quota error actually observed
  from that exact seat; transport timeouts, unrelated tool errors and missing authentication are not quota signals.

### Outside-route authorization and transports

**Authorization is machine-local.** These routes send PR content off the machine, so this portable skill grants
nothing by itself. A route is authorized only when `ADVICE_OUTSIDE_ROUTES` lists it (comma-separated `dot,gemini-agent,hermes,web`)
in that machine's `~/.bashrc`, or the current task explicitly authorizes it. That opt-in is the standing authorization
required for standalone `/web-advice` and `/hermes`'s disclosure rule (`/wa` is removed from `/pr` workflow routing). Unlisted routes without task authorization are `UNAVAILABLE —
disclosure not authorized`, as are routes restricted by the user, task or repository, or content holding secrets. (The
repository owner opted in on 2026-11-04: "when all cli reviewers out of quota ... it should try to use /wa and ask
hermes hermes pc and the dots in dot coordination for a review".)

For Instinct, resolve authorization through [instinct](../instinct/SKILL.md); tier membership alone grants none.
Record each outside candidate's authorization source and scope in the orchestration receipt and delegation context,
never the cold reviewer prompt.

Each Dot account gets its own §3 attempt, capped at the Dot route's absolute deadline: one budget B after its
first send. No account is asked after that deadline; record a running one TIMED_OUT at it unless the user
explicitly required waiting under §3. Rotate on unavailable or failed attempts while a Dot vote is still needed.
After one eligible Dot vote, do not request another Dot to fill a second vote.

| Route | Transport and scope |
|---|---|
| Gemini Agent (tier 1) | Use only the host-installed `gemini-agent` skill with an explicitly authorized `gemini-agent` route, a machine-local account binding and the agent's dedicated authenticated browser profile. Require `isolation: remote`, revision review only. A regular Gemini web chat remains tier 3 under `web` and cannot substitute for an Agent. |
| Dot (tier 1) | Use the host-installed [dot](../dot/SKILL.md#account-rotation-on-limits-mandatory) interactive transport and configured rotation. The advice caller selects each `--account <name>` with `DOT_ROTATE_ON_LIMIT=0` and owns attempts/readback; `isolation: remote`, revision review only. The scheduled dot-coordinator sends reminders, not review requests. |
| Hermes or Hermes-PC (tier 2) | Use the host-installed /hermes Slack-only transport, coordinator ask and `isolation: remote`, revision review only. Resolve the configured eligible instance; another instance may replace a failed/unavailable one, not add a second Hermes vote. Use an available authorized machine-local `ADVICE_HERMES_CHANNEL` destination, otherwise the conversation /hermes resolves. |
| Web (tier 3) | Use host-installed [web-advice](../web-advice/SKILL.md); `isolation: packet` for revisions, `none` for documents. Record the authenticated provider/account from the session as `attested.account`. |

For Gemini Agent, verify identity, an empty composer, a fresh cold context and access to both revisions. If the skill, binding, isolation or access is missing, record `UNAVAILABLE` and rotate. Never transfer credentials or create a new login for review. Use the same §3 route deadline across accounts, starting with the first send. Record each attempt, read back the exact submission and reviewer response in that session, then apply the §4 and §5 coverage, verdict and receipt rules. Stop at quorum or deadline. An Activity card alone does not prove review.

Missing transports are UNAVAILABLE with the exact blocker; never substitute a forbidden transport. A reply
counts only with full-scope COVERAGE and the exact SHA-bound VERDICT read back at its source, not an
acknowledgement, reaction or promise. Route availability does not override disclosure restrictions.

### Cloud assistant drivers

A cloud assistant reviewer seat runs on a remote assistant service reached through its owning transport, such as Dot, Instinct or Hermes. Apply smoke checks only to seats already present in the configured candidate profile and admitted by the existing tier, identity and authorization rules; this section does not add a reviewer route or vote.

- **Local probes do not apply.** A missing local CLI executable, CLI account binding or SSH alias does not establish that a separate cloud seat is unavailable. Check the cloud seat's own configured transport, authorization and any profile or session required by that transport. Missing owning-transport prerequisites make that seat unavailable for this host. Do not create an account, login, profile or configuration to make it reachable. Where a route's only access is its message transport and no supported non-message liveness check exists, the smoke covers its configuration, authorization and session state, and the first dispatch then serves as the live access check under the existing dispatch-pickup verification, so the no-message-ping rule never makes a route impossible to smoke. Route names documented in this repository are not availability; an unauthorized route stays `UNAVAILABLE — disclosure not authorized` however healthy it looks.
- **The pinned packet must be retrievable by the receiver.** The dispatch carries the complete pinned pointer in a form the receiver can actually fetch: for a revision-bound review, the repository, full 40-hex base and head revisions and the PR number; for a document-bundle review on a route whose existing scope allows it, the retrievable bundle and its hashes. A non-message smoke does not prove retrievability; confirm it at dispatch from the receiver's pickup and readback. When the receiver cannot retrieve the pinned source through an authorized route, record the seat `UNAVAILABLE` for this scope with that reason; never substitute an unpinned or partial copy.
- **Counting follows the reviewer-class caps in § Identity.** Additional dispatches or another brand label do not add votes.

### Native static fallback

Static reviewers follow [static-review](../static-review/SKILL.md) for cold input, full coverage, identity, deadlines
and receipts. Spawn each native seat (for example Codex `spawn_agent`) with packet-only context, its preamble and
template, never a parent-history fork such as `fork_turns: "all"`. Admit them in tier 2 with an eligible Hermes
instance when needed, except for the audited PR source substitution order above; §2's aggregate caps still apply (static reviewers collectively at most one vote, Hermes
instances collectively at most one), and each counted verdict covers the whole scope. Eligible CLI pairs, CLI plus
static (including a static reviewer on the host's own account), or eligible outside combinations may supply the quorum.
There is no generic remote minimum or remote-only prohibition; preserve any separately explicit outside-review
obligation. Review votes never replace missing substantive evidence.

### Identity

- A vote belongs to a separate cold review, not to an account or model. Two seats on the same account or model
  each count only when each ran as its own fresh cold context with full coverage, without author/orchestrator
  history or another reviewer's findings. A retry, alias or wrapper of one seat for the same scope counts once.
  For Gemini Agents the same cold-context rule applies with no additional class cap. Separate logins alone prove nothing.
  The class caps remain: static reviewers collectively at most one vote, Hermes collectively at most one,
  Dot at most one and Instinct at most one. Dots and Instinct are two distinct reviewer classes, so a
  Dot vote and an Instinct vote may combine into a two-reviewer quorum.
  Record each seat's account so shared accounts stay visible; shared quota still makes every affected seat unavailable.
- A CLI seat needs its actual model from reliable CLI/runtime metadata, or it is `UNAVAILABLE`. Outside routes record
  exposed model/account fields as `attested.` values; never invent a hidden runtime SKU. A verified Dot account is its
  own CLI/model identity under the one-Dot cap. Missing public fields do not invalidate a privately verified session;
  an actually unverified account is unavailable. Keep its frozen expected binding, positive identity probe and source-
  author independence proof. Codex models may be only `gpt-6-astra`, `gpt-6-luna`, `gpt-6-sol`, `gpt-6.1-terra`, `gpt-6.1-sol` or `gpt-6.3-astra`.
- Neither the author nor the orchestrator awards itself a vote, and no verdict counts twice: a Dot account whose verdict fills the
  pr-lifecycle `/dot` leg at this head is not also an `/advice` vote.
- Run every seat with full permissions and record its actual command, model, account and transport.

Use the [candidate report](#candidate-checks-fan-out-and-fallback) for unavailable and unattempted seats;
a skipped candidate is not necessarily unavailable. A failure on one host says nothing about another host:
account for each configured host separately. When eligible candidates cannot supply the required votes under
the counting caps, authority and dispatch budget, report `WITHHELD` with the remaining gap and earliest known reset.
