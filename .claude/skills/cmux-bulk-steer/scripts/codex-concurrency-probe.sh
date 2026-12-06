#!/usr/bin/env bash
# codex-concurrency-probe.sh — prove `agents.max_concurrent_threads_per_session` is enforced.
#
# WHY: raising the cap only proves the config parses. The real question is whether Codex
# actually admits >6 concurrent spawned agents, or still emits AgentLimitReached at 6.
#
# WHAT IT DOES: asks one Codex turn to spawn N (default 16) trivial subagents at once, then
# reports whether AgentLimitReached appeared and how many spawned successfully.
#
# COST: N subagent turns. Deliberately trivial prompts (one-word answers, no tools) so the
# fan-out is cheap; still real API calls. Run only when quota is available.
#
# USAGE:
#   ./codex-concurrency-probe.sh                 # 16 agents, current config
#   ./codex-concurrency-probe.sh 8               # custom count
#   ./codex-concurrency-probe.sh 16 --yolo       # bypass approvals (full-permission shells)
#   ./codex-concurrency-probe.sh 16 --dry-run    # print the plan, make no API call
#
# EXIT: 0 = no limit hit; 2 = AgentLimitReached seen; 3 = quota wall; 4 = config problem
set -uo pipefail

N="${1:-16}"
shift || true
YOLO=""
DRY=0
for a in "$@"; do
  case "$a" in
    --yolo) YOLO="--yolo" ;;
    --dry-run) DRY=1 ;;
    *) echo "unknown arg: $a" >&2; exit 1 ;;
  esac
done

CODEX_BIN="$(command -v codex || echo "$HOME/.nvm/versions/node/v22.22.0/bin/codex")"
CBASE="$HOME/.nvm/versions/node/v22.22.0/lib/node_modules/@openai/codex/bin/codex.js"
run_codex() { if [ -x "$CODEX_BIN" ]; then "$CODEX_BIN" "$@"; else node "$CBASE" "$@"; fi; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/codex-conc-probe.XXXXXX")"
OUT="$WORK/probe.out"
LOG="$WORK/probe.log"

PROMPT="Spawn exactly ${N} subagents concurrently using spawn_agent, all in a single batch (do not serialize them). Give each the identical trivial task: 'Reply with the single word OK and stop, no tool calls.' Then report in one final line: SPAWNED=<how many you actually started> and LIMIT_HIT=<yes|no>. Start them all before waiting on any."

echo "== codex concurrency probe =="
echo "host      : $(hostname)"
echo "codex     : $(run_codex --version 2>&1 | tail -1)"
echo "requested : $N concurrent subagents"
echo "workdir   : $WORK"

CFG=$(grep -hs "max_concurrent_threads_per_session" "$HOME/.codex/config.toml" 2>/dev/null | tail -1)
if [ -n "$CFG" ]; then echo "config    : $(echo "$CFG" | tr -d ' ')"; else echo "config    : KEY NOT SET (build default applies)"; fi

# Config must parse before any spend.
if ! run_codex doctor 2>&1 | grep -qE "config.toml parse +ok"; then
  echo "FAIL: config.toml does not parse — fix that before probing" >&2
  run_codex doctor 2>&1 | grep -iE "error|invalid|duplicate" | head -5 >&2
  exit 4
fi
echo "config    : parse ok"

if [ "$DRY" = 1 ]; then
  echo
  echo "DRY RUN — would execute:"
  echo "  run_codex exec ${YOLO} --skip-git-repo-check -C \"$WORK\" \"<fan-out prompt: $N agents>\""
  echo "Then grep the transcript for AgentLimitReached / SPAWNED= / LIMIT_HIT=."
  exit 0
fi

echo
echo "running one turn that fans out $N agents (this costs $N trivial subagent turns)..."
if [ -n "$YOLO" ]; then
  run_codex exec $YOLO --skip-git-repo-check -C "$WORK" "$PROMPT" >"$LOG" 2>&1
else
  run_codex exec --skip-git-repo-check -C "$WORK" "$PROMPT" >"$LOG" 2>&1
fi
RC=$?
cp "$LOG" "$OUT"

echo "--- exit=$RC, transcript: $OUT ($(wc -l <"$OUT" | tr -d ' ') lines)"

if grep -qiE "you've hit your usage limit|usage_limit_reached|try again at" "$OUT"; then
  echo "RESULT: QUOTA WALL — the probe could not run. Retry after the reset named above."
  grep -oiE "try again at [^ ]+ [^ ]+ [^ ]+ [^ ]+" "$OUT" | head -1
  exit 3
fi

LIMIT=no
grep -qi "AgentLimitReached" "$OUT" && LIMIT=yes
SPAWNED=$(grep -oiE "SPAWNED=[0-9]+" "$OUT" | tail -1 | cut -d= -f2)
grep -qiE "LIMIT_HIT=yes" "$OUT" && LIMIT=yes
SPAWNED="${SPAWNED:-unknown}"

echo
echo "================ RESULT ================"
echo "requested        : $N"
echo "spawned reported : $SPAWNED"
echo "AgentLimitReached: $LIMIT"
if [ "$LIMIT" = "yes" ]; then
  echo "VERDICT: cap ENFORCED below $N — config did not admit the requested fan-out."
  exit 2
fi
if [ "$SPAWNED" != "unknown" ] && [ "$SPAWNED" -gt 6 ] 2>/dev/null; then
  echo "VERDICT: PASS — more than 6 concurrent agents admitted; the raised cap is live."
  exit 0
fi
echo "VERDICT: INCONCLUSIVE — no limit error, but the agent did not report >6 spawns."
echo "         Read $OUT and confirm actual concurrency before trusting it."
exit 2
