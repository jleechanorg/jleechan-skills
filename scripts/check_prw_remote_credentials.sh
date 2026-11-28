#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 2 ]]; then
  echo "ERROR: usage: check_prw_remote_credentials.sh OPTION URL" >&2
  exit 64
fi

OPTION="$1"
URL="$2"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

status=0
result="$(python3 -B - "$SCRIPT_DIR" "$URL" 2>/dev/null <<'PY'
import sys

sys.path.insert(0, sys.argv[1])
try:
    from prw_metrics import embeds_credentials
except Exception:
    sys.exit(70)

print("credential" if embeds_credentials(sys.argv[2]) else "clear")
PY
)" || status=$?

if [[ "$status" != 0 ]]; then
  echo "ERROR: cannot validate $OPTION (credential check exited $status)" >&2
  exit "$status"
fi

case "$result" in
  credential)
    echo "ERROR: $OPTION must not embed credentials" >&2
    exit 2
    ;;
  clear) exit 0 ;;
  *)
    echo "ERROR: credential check returned an invalid result for $OPTION" >&2
    exit 70
    ;;
esac
