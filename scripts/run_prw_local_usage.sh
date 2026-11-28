#!/usr/bin/env bash
# Runner for the local usage collector: PATH, single-instance lock, run prw_local_usage.py with the given arguments, log start/exit.
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/prw-local-usage"
mkdir -p "$STATE_DIR"

# Kernel-held advisory lock: released automatically when this process exits.
exec 9>>"$STATE_DIR/run.lock"
lock_status=0
python3 -c 'import fcntl, sys
try:
    fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit(75)' 2>/dev/null || lock_status=$?
case "$lock_status" in
  0) ;;
  75)
    echo "$(date -u +%FT%TZ) another prw-local-usage run holds the lock; exiting"
    exit 0
    ;;
  *)
    echo "$(date -u +%FT%TZ) cannot check prw-local-usage lock (python3 exited $lock_status)" >&2
    exit "$lock_status"
    ;;
esac

echo "$(date -u +%FT%TZ) prw-local-usage start"
status=0
python3 "$SCRIPT_DIR/prw_local_usage.py" "$@" || status=$?
echo "$(date -u +%FT%TZ) prw-local-usage exit $status"
exit "$status"
