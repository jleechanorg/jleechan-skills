# Portability environment variables

Exported skills, commands, and scripts read machine-, account-, and repository-specific
values from the variables below instead of hardcoding them. This registry is the single
naming authority: reuse a name here before inventing one, and add new names here in the
same change that first reads them.

## Resolution rules

1. **Explicit variable**, if set and non-empty.
2. **Derived value** from the current repository or tool (column "Derived from").
3. **Documented default**, only where one is listed. A default must be valid on a fresh
   machine for any developer; personal hosts, checkout paths, and accounts are never defaults.
   A conventional tool location (`$HOME/.hermes`, `$HOME/roadmap`) may be a default only when
   the skill checks that it exists and skips only the dependent steps when it does not; a
   missing optional tool never blocks an unrelated task.
4. Otherwise stop with: `<VAR> not configured: <meaning>. Example: export <VAR>=<example>`.
   Never guess a host, path, repository, or account.

Tools resolve through `command -v <tool>`; a `*_BIN` override exists only where listed.
Users set values in their shell profile or in the optional, user-owned file
`${XDG_CONFIG_HOME:-$HOME/.config}/jleechan-skills/env`, which a skill may source if present
but never writes.

```bash
[ -f "${XDG_CONFIG_HOME:-$HOME/.config}/jleechan-skills/env" ] &&
  . "${XDG_CONFIG_HOME:-$HOME/.config}/jleechan-skills/env"
```

An operator who wants to scan for their own leaks keeps a never-committed list of personal
host aliases, names and paths at `${XDG_CONFIG_HOME:-$HOME/.config}/jleechan-skills/personal-tokens.txt`
(one fixed string per line) and runs `grep -rn -F -f <that file> <paths>`.

## Repository and workspace

| Variable | Meaning | Derived from | Default |
|---|---|---|---|
| `PROJECT_ROOT` / `REPO_ROOT` | Root of the repository the task targets. `REPO_ROOT` is an accepted alias; `PROJECT_ROOT` wins when both are set | `git rev-parse --show-toplevel` | — |
| `GITHUB_REPOSITORY` | `owner/repo` the task targets | `gh repo view --json nameWithOwner -q .nameWithOwner` | — |
| `GITHUB_ORG` | GitHub org/owner for org-wide queries | `${GITHUB_REPOSITORY%%/*}` | — |
| `CLAUDE_HOME` | Claude Code home | — | `$HOME/.claude` |
| `CODEX_HOME` | Codex home | — | `$HOME/.codex` |
| `ANTIGRAVITY_APP_DATA_DIR` | Antigravity CLI state directory (`brain/`, `conversation_summaries.db`) | — | `$HOME/.gemini/antigravity-cli` |
| `ROADMAP_DIR` | Durable planning/report repository | — | `$HOME/roadmap` if it exists and is a git repository; otherwise skip roadmap steps |
| `ROADMAP_GITHUB_REPO` | GitHub `owner/repo` of `ROADMAP_DIR` | `gh repo view` inside `ROADMAP_DIR` | — |
| `WIKI_ROOT` | Personal knowledge wiki checkout | — | unset: skip wiki steps |
| `PROJECTS_DIR` | Parent directory scanned for multiple checkouts (history search only) | — | unset: scan only `PROJECT_ROOT` |
| `ANTIGRAVITY_EXPORT_DIR` | Folder of exported Antigravity conversations (history search only) | — | unset: skip that source |
| `USER_SCOPE_ROOT` | User dotfiles / user-scope checkout | — | required where used |
| `DISKM_SCRATCH` | Host scratch volume root for disposable outputs and staging | `diskm volume path scratch` | `/tmp` where permitted |

## Hosts and remote machines

| Variable | Meaning | Default |
|---|---|---|
| `MAC_REMOTE_HOST` | SSH alias of a companion macOS host | required where used (examples use `mymac`) |
| `LINUX_REMOTE_HOST` | SSH alias of a companion Linux host | required where used (examples use `mylinux`) |
| `MAC_REMOTE_HOST_TS` / `LINUX_REMOTE_HOST_TS` | Optional tailnet aliases | unset: use the plain alias |

## Agent tooling

| Variable | Meaning | Derived from | Default |
|---|---|---|---|
| `CLAUDE_CODE_GOAL_CHECKIN_MINUTES` | Claude Code goal check-in base interval in minutes; `0` disables check-ins and automatic retries | runtime configuration | `30` (later intervals back off) |
| `HERMES_HOME` | Hermes agent home | — | `$HOME/.hermes` if it exists; otherwise skip Hermes steps |
| `AO_CONFIG_PATH` | Agent Orchestrator config file | — | `${HERMES_HOME:-$HOME/.hermes}/agent-orchestrator.yaml` when it exists, else required |
| `AO_REPO_ROOT` | Local Agent Orchestrator checkout | — | required where used |
| `AO_GITHUB_REPO` | GitHub `owner/repo` of Agent Orchestrator | — | required where used |
| `AO_PROJECT` | AO project name for `ao spawn --project` | — | required where used |
| `AO_NPM_PACKAGE` | AO CLI npm package | — | the tool's published package name |
| `AO_AGENT_GH_LOGIN` | GitHub login used by AO workers/bots | — | required where used |
| `OPERATOR_GH_LOGIN` | GitHub login of the human operator | `gh api user -q .login` | — |
| `MEM0_HOOKS_DIR` / `MEM0_PYTHON` | mem0 hook directory / interpreter | — | unset: skip mem0 steps / `python3` |
| `COMFYUI_HOME` | ComfyUI install | — | required where used |
| `HARBOR_VENV` | Path to the dedicated Harbor `0.25.0` virtualenv for `harbor-experiment` / `harbor_codex_egress` | — | required where used |
| `PR_NUDGER_EXIT_FILE` | Internal child-exit receipt file set by `scripts/pr_nudger_routes.py` for detached nudger spawns | internal runtime | unset |
| `PR_NUDGER_MODEL` | Model `/pr --nudge` inherits for its enrolled PR owner; highest-priority override of the caller-model lookup | calling agent's runtime environment | unset (falls through to the caller-model list below) |
| `PI_MODEL` / `CLAUDEWA_MODEL` / `CLAUDE_MODEL` / `CODEX_MODEL` / `AGY_MODEL` / `GEMINI_MODEL` | Calling agent's own model, in lookup order; `/pr --nudge enroll` derives both its `--cli` and `--model` from whichever is set first (`gemini-*` → `agy`, non-Claude else → `codex`; Claude-family models such as `CLAUDE_MODEL` have no enrolled nudger CLI and fall back to `agy` + `gemini-4-hydrogen-high` when inherited), so the PR owner runs as the agent that dispatched it unless no enrolled CLI supports it | the calling agent's own runtime | unset or Claude-family (`agy` + `gemini-4-hydrogen-high` when inherited without `--cli`) |

The retired dark-factory and auto-factory tooling is gone from the catalog
(`docs/specs/2026-11-06-factory-tool-retirement.md`); its variables are not part of this
registry.

## Harbor experiment execution

| Variable | Meaning | Default |
|---|---|---|
| `DOCKER_HOST` | Explicit Docker daemon endpoint forwarded in API-key mode only; access-only mode ignores ambient Docker settings and uses the qualified local Unix socket | unset: Docker's normal endpoint discovery within the isolated process |
| `OPENAI_API_KEY` / `CODEX_API_KEY` | Explicit provider credentials forwarded only to an authorized Harbor trial, never to its version probe; values are not written to the launch receipt | unset: no live user credential/profile fallback supplied by the adapter |
| `CODEX_AUTH_JSON_PATH` | Harbor 0.25.0 input for Codex auth-file delivery; in access-only execution the adapter sets it to the isolated, short-lived derivative, never to the host profile | unset except for an explicitly authorized access-only invocation; never inherited from the caller |
| `PATH` | Discovers Harbor from the caller; API-key children inherit it, while access-only children use the system default executable path | access-only Docker and its Compose plugin must resolve from the qualified system paths |
| `LANG` / `LC_ALL` / `LC_CTYPE` / `TZ` | Locale and timezone settings forwarded to Harbor | inherited when set |
| `HARBOR_EXPERIMENT_CASE_SHA256` / `HARBOR_EXPERIMENT_ARM` / `HARBOR_EXPERIMENT_RUN_SHA256` | Internal case, arm and invocation identity supplied by the adapter through Harbor's verifier-only environment overrides; read by the reviewed task verifier | generated from the frozen manifest and new run location; never inherited from the caller |

The adapter creates a task-owned child home and working directory. It does not
inherit `CODEX_HOME`, `CODEX_SQLITE_HOME` or other user profile/configuration
overrides. Forwarding provider credentials does not itself prove container
credential isolation; the case's qualification evidence must establish that
boundary before execution.

## Messaging and accounts

| Variable | Meaning | Default |
|---|---|---|
| `SLACK_OPERATOR_DM_CHANNEL` | Slack DM channel ID for operator notifications (explicit; no legacy personal-named variable and no fallback is read) | required where used |
| `SLACK_TEST_CHANNEL` | Slack channel for test posts | required where used |
| `SLACK_AUDIT_CHANNELS` | Comma-separated channel IDs `slack-audit` reads | required |
| `SLACK_WORKSPACE_DOMAIN` | Workspace domain for permalinks (prefer `chat.getPermalink`) | unset |
| `CLAW_CHANNEL` / `CLAW_BOT_ID` | Channel and bot user for `/claw` dispatch | required |
| `GMAIL_ACCOUNT` | Gmail address for the `gmail` skill | required |
| `DOT_SECONDARY_ACCOUNT` | Account the `/dot --secondary` flag targets | unset: fall back to `secondary_account` in the machine-local dot config, else fail closed with exit 2 |
| (path) PR operator overlays | Machine-local `/pr` overlays per repository, read by pr-workflow-manager | `${XDG_CONFIG_HOME:-$HOME/.config}/jleechan-skills/pr-overlays/<owner>/<repo>.md` |
| `CREDENTIAL_BLOCKLIST_FILE` | Machine-local list of identifiers that must never be pasted | `${XDG_CONFIG_HOME:-$HOME/.config}/jleechan-skills/credential-blocklist.txt` |

## Cloud projects (plugin skills only)

| Variable | Meaning | Derived from | Default |
|---|---|---|---|
| `GCP_PROJECT_ID` | Google Cloud project. Required for a skill that reads or writes production data; other skills may derive it | `gcloud config get-value project` (non-production skills only) | — |
| `FIREBASE_PROJECT_ID` | Firebase project the task's data lives in. Required, never derived or inferred from `GCP_PROJECT_ID`, a GCP project number, or the current `gcloud` project: a production write must not pick up whatever project gcloud has active | — | required where used |
| `LLM_FORENSICS_DATASET` | BigQuery dataset for LLM request logs | — | required |
| `AI_UNIVERSE_MCP_URL` | AI Universe MCP server URL | — | required |

## Self-hosted runners (plugin `self-hosted-runners`)

| Variable | Meaning | Default |
|---|---|---|
| `RUNNER_HOST` | SSH alias of the runner host | required |
| `RUNNER_INSTALL_DIR` | Runner install root | `${XDG_DATA_HOME:-$HOME/.local/share}/self-hosted-runners` |
| `RUNNER_COMPOSE_DIR` | docker-compose directory for containerized runners | required where used |
| `RUNNER_EXPECTED_LINUX` / `RUNNER_EXPECTED_MAC` | Expected online runner counts | required for health thresholds |
| `RUNNER_LAUNCHD_LABEL` / `RUNNER_SYSTEMD_UNIT` | Service names supervising runners | required where used |
| `RUNNER_HOST_TIMEOUT` / `RUNNER_HOST_DOCKER_SOCK` | SSH connect timeout (seconds) and the remote Docker socket | `5` / `unix:///var/run/docker.sock` |
| `RUNNER_HEALTH_EXTRA_REPOS` | Extra `owner/repo` values `runner-health` includes besides `GITHUB_REPOSITORY` | unset: only `GITHUB_REPOSITORY` |
| `RUNNER_CROSSCHECK_SLACK_CHANNEL_ID` / `RUNNER_CROSSCHECK_SLACK_USER_ID` | Optional Slack cross-check | unset: cross-check disabled |

## PRW metrics and dashboard

| Variable | Meaning | Derived from | Default |
|---|---|---|---|
| `PRW_CODEX_AI_REVIEW_COUNT` | Optional maximum automatic independent AI reviewer assignments per PR for a Codex driver; see [review routing](../.claude/skills/pr-lifecycle/review-routing.md#codex-review-dispatch) | — | unset or empty: no assignment ceiling (six review rounds by default); `0`: disable automatic AI review without waiving required independent gates; invalid: stop automatic dispatch |
| `PRW_METRICS_REPOS` | Comma-separated list of `owner/repo` repositories to monitor | — | required (`--repos`) |
| `PRW_METRICS_ROADMAP_REMOTE` | Git remote (URL or path, no embedded credentials) the dashboard is pushed to | — | required where publishing is enabled |
| `PRW_METRICS_STATE_DIR` | Directory for the annotations file and the last-dashboard fallback | — | `$HOME/.local/share/prw-metrics-slim` |
| `PRW_METRICS_PUBLISH` | Publish the dashboard (`1` only) | — | `0` |
| `INSTINCT_IMSG_CONTACT` | The peer assistant's iMessage handle (E.164 phone or Apple ID email) for the `/instinct` iMessage transport. `IMSG_CONTACT_HANDLE` is accepted as a compatibility alias for direct bridge use | — | unset (required for iMessage; the skill stops with a clear message) |
| `INSTINCT_CONTACT` | The peer's WhatsApp chat title, used by the `/instinct` fallback transport | — | unset (required for WhatsApp) |
| `INSTINCT_IMSG_BRIDGE` | Path to the `/instinct` iMessage bridge (`imsg-bridge.sh`) | sibling `scripts/imsg-bridge.sh` of the skill package | `$HOME/.local/bin/imsg-bridge.sh` |
| `INSTINCT_TRANSPORT` | Force one `/instinct` transport (`imessage` or `whatsapp`), disabling fallback | — | unset (chain: iMessage then WhatsApp) |
| `INSTINCT_READ_THEIRS` | `1` = `/instinct read` returns only the peer's messages, excluding outgoing rows | — | unset |
| `INSTINCT_SELF` | This account's own display name in the peer's WhatsApp chat. Required for `read --theirs` on the WhatsApp transport, which needs it to tell your bubbles from the peer's | — | unset (the WhatsApp `--theirs` read fails closed without it) |
| `IMSG_CHAT_DB` | Path to the macOS Messages store read by `imsg-bridge.sh` | — | `$HOME/Library/Messages/chat.db` |
| `INSTINCT_SEND_CONFIRM_SECS` | How long `imsg-bridge.sh send` polls for `is_delivered=1` before reporting exit 9 | — | `60` |

## Mairon native lane

| Variable | Meaning | Default |
|---|---|---|
| `MAIRON_NATIVE_LOCK` | Lock file that `scripts/mairon_native_lane.py` holds so only one native Mairon build, simulator test or device install runs at a time on the Mac | `$HOME/.cache/mairon-native/lane.lock` |
| `MAIRON_NATIVE_LOG` | Log file where `scripts/mairon_native_lane.py` records each job's start, end, exit code and simulator shutdown | `$HOME/.cache/mairon-native/lane.log` |

## Values that are deleted, not parameterized

Personal names, Firebase UIDs, campaign/document IDs, GCP project numbers, private
Slack message timestamps, session UUIDs, and private repository links are removed or
replaced by placeholders such as `<campaign-id>`. Neither a variable nor a plugin folder
makes them acceptable to ship.
