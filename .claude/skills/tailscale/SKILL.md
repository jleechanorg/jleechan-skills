---
name: tailscale
description: "Manage and troubleshoot the Tailscale tailnet and the machines on it. Use when asked to check tailnet status, bring a machine onto the tailnet, reach or wake a peer, enable SSH/Remote Login over Tailscale, distribute SSH keys to a peer, or recover access when a peer is unreachable."
---

# Tailscale — tailnet operations

Owns the tailnet itself: daemon health, peer inventory, onboarding a machine,
key distribution, and recovery when the tailnet is the problem.

- For the SSH transport ladder that *uses* the tailnet (Tier 1 LAN → Tier 2
  Tailscale → Tier 3 messaging gateway), follow
  [cross-machine-ssh-tier](../cross-machine-ssh-tier/SKILL.md). This skill does
  not duplicate it.
- For per-host steering once a peer is reachable, use
  [mac-remote](../mac-remote/SKILL.md) or
  [linux-remote](../linux-remote/SKILL.md).

## Ground rules

- Never hardcode a Tailscale IP in committed code or notes. IPs are stable
  per device but go stale on key rotation or mesh reconfiguration; look them
  up live from `tailscale status` every time (pattern in
  cross-machine-ssh-tier: match the hostname column `$2` only, first match
  wins).
- Tailscale hostnames and 100.x IPs are inventory, not secrets, but treat
  them as personal values: keep them out of committed files (see
  `docs/portability-env-vars.md`). Optional tailnet SSH aliases ride in
  `MAC_REMOTE_HOST_TS` / `LINUX_REMOTE_HOST_TS`.
- Respect per-host input rules. Some hosts are headless-only: no
  focus-stealing, no browser-based remote desktop. Prefer SSH/terminal paths;
  when a GUI is unavoidable use the host's approved native remote-desktop
  tooling.

## Health check

```bash
tailscale status          # peers, 100.x IPs, online/offline, last seen
tailscale ip -4           # this machine's own tailnet IP
tailscale ping <peer>     # mesh reachability to one peer (hostname or IP)
tailscale netcheck        # local NAT / DERP connectivity report
```

On macOS, if `tailscale` is not on `PATH`, the CLI lives inside the app
bundle: `/Applications/Tailscale.app/Contents/MacOS/Tailscale status`.
On Linux, the daemon is `tailscaled` (systemd: `systemctl status tailscaled`);
on macOS the app owns the daemon.

A peer listed `offline` in `tailscale status` is not routable; note its
last-seen and move to recovery below instead of retrying SSH against it.

## Reaching a peer

Resolve the peer's current IP, then hand off to the Tier 2 ladder:

```bash
TS_IP=$(tailscale status | awk -v pat="$PEER_TS_PATTERN" '$2 ~ pat {print $1; exit}')
ssh -i "$PEER_KEY" "${PEER_USER}@${TS_IP}" 'true' && echo SSH_OK
```

Use the key named for the peer you are connecting *to* (see the key-selection
rule in cross-machine-ssh-tier). Re-verify with `tailscale status` whenever a
previously working route seems dead; do not troubleshoot SSH before confirming
the peer is online on the tailnet.

## Onboarding a machine onto the tailnet

1. Install: macOS `brew install --cask tailscale` (or the App Store build);
   Linux via the distro package or the official install script.
2. Bring it up: `sudo tailscale up` prints a login URL; complete it with the
   tailnet's account, or pass an auth key (`--auth-key`) for unattended
   setup. Confirm with `tailscale ip -4` and visibility from another peer's
   `tailscale status`.
3. Enable shell access:
   - macOS: turn on Remote Login (System Settings → General → Sharing), or
     headlessly with `sudo systemsetup -setremotelogin on`.
   - Linux: install/enable `openssh-server`.
   - Alternative: `sudo tailscale up --ssh` (Tailscale SSH) when tailnet
     ACLs permit it; this replaces key management with tailnet identity.
4. Authorize the operator key: append the pubkey to the peer's
   `~/.ssh/authorized_keys` with `chmod 600`. If you cannot reach the machine
   yet, the operator reads you the pubkey and you run one line locally:

   ```bash
   mkdir -p ~/.ssh && echo '<pubkey>' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys
   ```

5. Record the machine as an SSH alias (`~/.ssh/config`, plus the optional
   `*_TS` tailnet alias) per mac-remote / linux-remote setup.

## Recovery when a peer is unreachable

Work this list in order; stop at the first tier that lands.

1. **Tailnet down locally?** `tailscale status` errors → start the daemon /
   open the app, then retry.
2. **Peer offline?** Check last-seen in `tailscale status`. Tailnet keys
   expire by default on many tailnets; an expired peer needs someone at the
   machine (or an existing remote channel) to run `tailscale up` again.
3. **SSH broken but tailnet up?** Verify `sshd`/Remote Login on the peer,
   key modes (`600` on `authorized_keys`), and that you are using the
   peer-named key.
4. **GUI fallback.** When the fix needs a logged-in desktop session (e.g.
   re-authenticating an app), use the host's approved native remote-desktop
   client over the tailnet, headlessly where possible. Gotcha learned the
   hard way with RustDesk's headless client: a saved OAuth/login token must
   be written into the client's `[options]` config section, not at the top
   level of the config file — top level is silently ignored and the client
   stays signed out. Delete any copied password from the operator side once
   the session is established.
5. **Everything down.** Fall through to Tier 3 of cross-machine-ssh-tier
   (messaging gateway on the peer).

## Quick proof for a peer

Before claiming a peer works, run from the checking machine
`tailscale status && tailscale ping --c 1 --timeout 5s <peer>`, then
`tailscale ssh <peer> hostname` and an HTTPS request to the peer's door.
Report each result or exact error; an `offline` peer is reported as
unreachable. See `docs/tailscale-with-instinct-and-dot.md`.

## Evidence contract

When reporting tailnet work, include: the peer and its live-resolved IP, the
tier/path that succeeded, the exact verification receipt (`ssh ... true` →
SSH_OK, `whoami` output, or equivalent), and anything changed on the peer
(keys added, services toggled). State explicitly when nothing but the
requested change was touched.
