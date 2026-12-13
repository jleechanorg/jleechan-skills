#!/usr/bin/env bash
# Exercise restart recovery on a user systemd manager after the caller disconnects.
set -euo pipefail

root=$(cd -- "$(dirname -- "$0")/.." && pwd -P)
binary="$root/runtime/target/release/mairon"
[[ -x "$binary" ]] || { echo "Build mairon/runtime with cargo build --release first" >&2; exit 1; }
state=$(mktemp -d -- "${1:?supply an existing private output directory}/mairon.XXXXXXXX")
state=$(cd -- "$state" && pwd -P)
unit="mairon-acceptance-${state##*.}"
printf 'unit=%s.service\nstate=%s\n' "$unit" "$state"

# A verified first stage deliberately requests one restart. Other failures
# remain visible for inspection, including uncertain subprocess outcomes.
exec systemd-run --user --unit="$unit" --working-directory="$root" \
    -p Type=exec -p RestartForceExitStatus=75 -p RestartSec=3s \
    -p StartLimitBurst=2 -p StartLimitIntervalSec=5min \
    -p RuntimeMaxSec=2min -p KillMode=control-group \
    -p NoNewPrivileges=yes -p UMask=0077 \
    -p 'SystemCallFilter=~@network-io' -p SystemCallErrorNumber=EPERM \
    "$binary" acceptance "$state"
