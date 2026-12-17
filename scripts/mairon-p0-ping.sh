#!/usr/bin/env bash
# mairon-p0-ping.sh — 20-minute relay ping to Mairon (launchd).
# Sends one static instruction through the paired Mairon Chat relay; no retries,
# no browser, no secret output. Exact message is fixed in this script.
set -euo pipefail

CHAT="${MAIRON_CHAT_SCRIPT:-$HOME/.claude/skills/mairon/scripts/chat.py}"
RELAY_DIR="${MAIRON_RELAY_DIR:-$HOME/.local/share/mairon/chat}"
PYTHON="${MAIRON_PYTHON:-/opt/homebrew/bin/python3}"
LOCK_DIR="${TMPDIR:-/tmp}/mairon-p0-ping.lock"

MESSAGE='pi coord 20-min ping (static): continue the Mairon P0 queue from roadmap mairon-p0-experience-board-2026-12-17.md. Keep all seven seats working on it; clear routine cards already authorized by SOUL, escalate only owner-only gates; reply with current P0 status and any new blocker.'

if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  echo "$(date '+%Y-%m-%d %H:%M:%S') skip: previous ping still running"
  exit 0
fi
trap 'rmdir "$LOCK_DIR" 2>/dev/null || true' EXIT

if [ ! -f "$CHAT" ]; then
  echo "$(date '+%Y-%m-%d %H:%M:%S') error: chat.py missing at $CHAT"
  exit 1
fi

id="$("$PYTHON" -c 'import uuid; print(uuid.uuid4())')"
echo "$(date '+%Y-%m-%d %H:%M:%S') ping id=$id"
printf '%s' "$MESSAGE" | "$PYTHON" "$CHAT" send "$id" --relay-dir "$RELAY_DIR" 2>&1 | sed -E 's/"(bearer|peer|token)": *"[^"]*"/"\1":"REDACTED"/g'
"$PYTHON" "$CHAT" status "$id" --relay-dir "$RELAY_DIR" 2>&1 | sed -E 's/"(bearer|peer|token)": *"[^"]*"/"\1":"REDACTED"/g'
