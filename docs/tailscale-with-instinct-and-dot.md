# Giving AI agents access to your machines with Tailscale

How to let different kinds of AI agents work on your own computers over a
private network, what each can do, and how to add another agent. Refresh the
status table whenever the setup changes.

The examples use a small tailnet with three kinds of peer: a Linux GPU box, a
laptop, and an agent's worker node. Substitute your own names.

For tailnet operations (health checks, adding a peer, recovery steps), keep a
separate runbook next to this doc. This page is the agent-level view: which
pattern each agent uses and what it can do.

## The two access patterns

- **Pattern A: join the tailnet.** An agent that controls its own Linux box
  installs Tailscale there and connects over SSH from that node.
- **Pattern B: Funnel door.** A hosted cloud agent (a chat assistant or a
  vendor-hosted bot) cannot install Tailscale or join your tailnet. It reaches
  your machines through a small service on each host: a Tailscale Funnel that
  serves a token-protected HTTPS endpoint (called a "door" here).

Pick A when the agent runs on a machine you can enroll. Pick B when the agent
lives in someone else's cloud.

## Pattern A: agent as a tailnet peer

Setup:

1. Install Tailscale on the agent's worker node and sign in to your tailnet.
   Disable key expiry on that node so it does not drop off.
2. Create a dedicated SSH keypair for the agent and add the public key to
   `authorized_keys` on each host it should reach. Store the private key in a
   password manager or vault, not in a repo.
3. Prefer plain SSH with the dedicated key over Tailscale SSH if Tailscale SSH
   would prompt for browser approval on every connection.
4. Keep a GUI fallback (a remote desktop tool) for hosts where you sometimes
   need to see the screen.

What the agent can do: run shell commands on the hosts, manage tmux sessions,
pull CI logs, move files, restart services, and drive GPU work.

Known wrinkle: the direct path between two peers can flap. Check
`tailscale status` before declaring a route dead, and hop through another peer
if needed.

## Pattern B: Funnel door for hosted agents

Each host runs a service that exposes `https://<host>.<tailnet>.ts.net/exec`
through Tailscale Funnel.

- A request with no token or a wrong token is rejected (404 or 401; choose one and
  keep it consistent). A valid bearer token runs the command and
  returns its exit code, stdout and stderr.
- Request shape: JSON body with the command and an optional timeout, plus an
  `Authorization: Bearer <token>` header.
- The service runs under the host's service manager so it survives reboot.
- It has two modes:
  - **Allowlist**: read-only commands (hostname, uptime, df, tmux ls).
  - **Full shell**: any command as the host user. Enable it by creating a flag
    file in the door's config directory, and disable it by deleting that file.
- Every call is logged on the host.
- Tokens are per agent and per machine, so you can revoke one agent without
  affecting the others. To revoke, delete that agent's token file on the host.

What a hosted agent can do: run shell commands from its own cloud computer,
the same class of work as Pattern A (coding, pull requests, checks), without
joining the tailnet.

## Onboarding a new hosted agent

1. Mint a dedicated token for the agent on each host and store each one in your
   vault under a clear name, such as `door token (<agent>, <host>)`.
2. Hand the tokens over on an owner-only channel: paste them into the agent
   yourself, or share a restricted file with the account the agent signs in
   with. Never send tokens over chat or Slack.
3. Have the agent prove both doors from its side: no token is rejected, and
   with its token a harmless command (`hostname`) returns success and the
   correct hostname on each door.
4. Put the door URLs, token custody and rules in the agent's own instructions:
   doors are for assigned work, every call is audit-logged, and a leaked token
   means revoke and re-mint on that host only.
5. To remove access later, delete the agent's token on each host.

## Quick proof from the checking worker

Run these on the machine that is making the claim; a reply from a different
machine proves nothing about this path. Replace `<peer>` with each verified peer.

```bash
tailscale status && tailscale ping --c 1 --timeout 5s <peer>   # tailnet path
tailscale ssh <peer> hostname                                   # SSH over the tailnet
curl -sS -m 10 -o /dev/null -w '%{http_code}\n' https://<peer>.<tailnet>.ts.net/   # HTTPS door reachable
```

Record the local time, origin, each pong latency or exact error, and each HTTP
code. If any step fails, get Tailscale working (daemon, socket, sign-in) and
follow the handbook's reconnect steps, then repeat. Keep the HTTPS check
running even when SSH fails. An offline peer (`tailscale status` shows
`offline`) is reported as unreachable with that error, not retried
indefinitely. A scheduled hourly checker should run the same proof and log the
result of each step; edit the existing job in place and trigger it once to
confirm the execution record.

## Security rules (all agents)

- Tokens and keys are secrets. Keep them in a vault or an owner-only file, never
  in chat, Slack, committed files or docs.
- Hostnames and tailnet IPs are inventory, not secrets, but keep them out of
  committed files and resolve peers live with `tailscale status`.
- One token per agent per machine. Revoke per agent, not globally.
- Full-shell mode sits behind the token and the audit log. If that feels too
  loose, fall back to allowlist mode on that host.
- A Funnel URL is public internet surface. The bearer token is the whole
  boundary, so treat it that way. Use long random tokens, review the audit log,
  and rotate on any doubt.

## Status table template

Keep one row per agent and record when you last verified it.

| Agent | Route | State | Last verified |
|---|---|---|---|
| Agent 1 | Tailnet peer + SSH key | Working / flapping / down | date |
| Agent 2 | Funnel door, each host | Working / pending | date |
