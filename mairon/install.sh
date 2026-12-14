#!/usr/bin/env bash
set -euo pipefail
umask 077

root=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)
config="${XDG_CONFIG_HOME:-$HOME/.config}/mairon/registration.json"
for tool in cargo git; do
    command -v "$tool" >/dev/null || { echo "Mairon setup requires $tool" >&2; exit 1; }
done
if [[ ${1:-} == --check ]]; then
    shift
    set -- registered "$config" "$@"
else
    [[ $# -le 1 ]] || { echo "Usage: $0 [CATALOG_CHECKOUT] | --check [SCENARIO_JSON]" >&2; exit 1; }
    repo=${1:-}
    if [[ -z $repo ]]; then
        printf 'Local path to your Git catalog checkout? '
        IFS= read -r repo
    fi
    set -- setup "$repo" "$config"
fi
exec cargo run --quiet --locked --manifest-path "$root/runtime/Cargo.toml" -- "$@"
