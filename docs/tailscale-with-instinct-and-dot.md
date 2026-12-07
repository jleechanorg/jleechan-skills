# Using Tailscale with Instinct and the Dot

How Jeffrey's agents reach his machines over the tailnet, what each agent can do
through it, and how to onboard another cloud agent (Grokbot). Written 2026-12-06
from the working setup; refresh the status table when something changes.

Tailnet: `tail5eb762.ts.net`. Peers: `jeff-ubuntu` (Linux GPU box, 32 cores /
RTX 4090), `jeffreys-macbook-pro` (Mac), and Instinct's worker node.

Operational details for the tailnet itself (health checks, onboarding a peer,
recovery ladder) live in the [/tailscale skill](../.claude/skills/tailscale/SKILL.md)
and the transport ladder in
[cross-machine-ssh-tier](../.claude/skills/cross-machine-ssh-tier/SKILL.md). This
doc is the agent-level view: who uses which pattern and what they can do.

## The two access patterns

- **Pattern A: join the tailnet.** An agent that controls its own Linux box
  installs Tailscale on it and SSHes from there. Used by Instinct.
- **Pattern B: Funnel door.** A hosted cloud agent (ChatGPT, xAI) cannot install
  Tailscale or join the tailnet. It reaches the machines through **dot-door**: a
  Tailscale Funnel on each host that serves a token-protected HTTPS endpoint.
  Used by the Dot, TestDot, and (below) Grokbot.

## Instinct (Pattern A: tailnet peer)

Setup, proven 2026-12-05/06:

- Instinct's worker node joined the tailnet with Jeffrey's Google login; key
  expiry is disabled on the node.
- A dedicated SSH keypair (`instinct-worker-1-1`) is authorized on both hosts.
  The key's seed is in Jeffrey's vault; a rebuild is just the Google login
  again. Tailscale SSH is off on purpose (it would ask for browser approval
  each time); plain SSH with the dedicated key is used instead.
- RustDesk (Google SSO sign-in) stays as a GUI fallback for the Mac.

What Instinct can do through it:

- Run shell commands on both machines: tmux workers, CI/log pulls, file moves,
  service restarts, driving the Ubuntu GPU box for build/video work.
- Headless Mac access (cmux surfaces work; no GUI input needed).
- Known wrinkle: the direct worker-to-jeff-ubuntu mesh path flaps; when it
  does, Instinct hops through the Mac. Check `tailscale status` before
  declaring a route dead.

## The Dot (Pattern B: Funnel door)

The Dot is a ChatGPT cloud agent with its own cloud computer, driven through
the `/dot` skill. It cannot join the tailnet, so it uses **dot-door**:

- Each host runs a Tailscale Funnel exposing a token-protected HTTPS endpoint:
  - `https://jeff-ubuntu.tail5eb762.ts.net/exec`
  - `https://jeffreys-macbook-pro.tail5eb762.ts.net/exec`
- No token returns 401. A valid bearer token runs the command and returns the
  result (200). Proven from the public internet on both hosts 2026-12-06, and
  the Dot proved both doors from its own host the same day.
- The door runs as a service and survives reboot. It has two modes:
  - **Allowlist**: read-only commands (hostname, uptime, df, tmux ls).
  - **Full shell**: any command as the host user. On since 2026-12-06 1:38 PM;
    turn it off by deleting `~/.config/dot-door/full-shell` on that host.
- Every call is logged on the host.
- Tokens are per agent and per machine (the Dot and TestDot have separate
  tokens), so access is revocable per agent without disturbing the others.
- Tokens are handed over through the owner-only Drive file "Dot door access
  (owner-only).txt" or pasted by Jeffrey directly. Never in chat, never in
  committed files. Vault copies are named `dot-door token (<agent>, <host>
  Funnel)`.

What the Dot can do through it: run shell commands on both machines from its
own cloud computer - the same class of work as Instinct's SSH route (coding
lanes, PR driving, checks), without any tailnet membership.

## Grokbot (onboard via Pattern B)

Grokbot is an xAI Grok Bot (grok.com/product/bot): a hosted agent with its own
cloud computer that works in Slack/Teams and signs in with Jeffrey's Google
SSO. Like the Dot, it cannot join the tailnet, so it gets its own Funnel-door
tokens. Steps:

1. Mint a dedicated dot-door token for Grokbot on each host (same procedure
   used for TestDot's tokens) and store them in the vault as
   `dot-door token (Grokbot, jeff-ubuntu Funnel)` and
   `dot-door token (Grokbot, Mac Funnel)`.
2. Hand the keys over on an owner-only channel: share the "Dot door access
   (owner-only).txt" Drive file to the Google account Grokbot's sign-in uses,
   or paste the keys into Grokbot directly. Do not send tokens over Slack or
   chat.
3. Have Grokbot prove both doors from its side: no token returns 401; with its
   token, a harmless command (hostname) returns 200 and the right hostname on
   each door.
4. Record the door URLs, token custody, and the rules in Grokbot's own
   instructions: doors are for tasked work, every call is audit-logged, and a
   leaked token means revoke-and-remint on that host only.
5. To revoke: remove Grokbot's token from the door config on the host. Other
   agents' tokens keep working.

## Security rules (all agents)

- Tokens and keys are secrets: vault or the owner-only Drive file only. Never
  in chat, Slack, committed files, or docs.
- Tailscale hostnames and 100.x IPs are inventory, not secrets, but keep them
  out of committed files (see [portability-env-vars](portability-env-vars.md)); resolve peers
  live with `tailscale status` instead of hardcoding.
- One token per agent per machine; revoke per agent, not globally.
- Full-shell mode is the deliberate current posture behind the token + audit
  log. If that ever feels too loose, fall back to allowlist mode per host.
- A Funnel URL is public internet surface: the bearer token is the whole
  boundary, so treat it accordingly.

## Status (verified)

| Agent | Route | State | Last verified |
|---|---|---|---|
| Instinct | Tailnet peer + SSH key to both hosts | Working; direct Ubuntu path flaps, hops via Mac | 2026-12-06 5:53 PM |
| The Dot | Funnel doors, both hosts | Working (ran commands on both from its own host) | 2026-12-06 6:00 PM |
| TestDot | Funnel doors, own per-machine tokens | Token handoff in progress | 2026-12-06 6:42 PM |
| Grokbot | Funnel doors, own per-machine tokens | Working (token verified on both doors; key handoff to Grokbot pending) | 2026-12-06 8:27 PM |
