#!/usr/bin/env bash
# Install a first Mairon worker without replacing a running installation.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
app="$HOME/.local/share/mairon"
state="$HOME/.local/state/mairon"
unit=org.mairon.worker
case "$(uname)" in
  Darwin)
    peer=${1:?supply the SSH alias of the Linux queue}
    [[ "$peer" =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*$ ]]
    plist="$HOME/Library/LaunchAgents/$unit.plist"
    [[ ! -e "$plist" ]]
    ;;
  Linux)
    [[ ! -e "$HOME/.config/systemd/user/mairon.service" ]]
    ;;
  *) exit 2 ;;
esac
[[ ! -e "$app" ]]
cargo build --release --locked --manifest-path runtime/Cargo.toml
mkdir -p "$app/bin" "$app/runtime" "$state"
cp -R runtime/{Cargo.toml,Cargo.lock,src,tests} "$app/runtime/"
install -m 700 runtime/target/release/mairon "$app/bin/mairon"
if [[ "$(uname)" == Linux ]]; then
    mkdir -p "$HOME/.config/systemd/user"
    install -m 600 deploy/mairon.service "$HOME/.config/systemd/user/"
    systemctl --user daemon-reload
    systemctl --user enable --now mairon.service
else
    mkdir -p "$HOME/Library/LaunchAgents"
    plutil -create xml1 "$plist"
    plutil -insert Label -string "$unit" "$plist"
    plutil -insert KeepAlive -bool YES "$plist"
    plutil -insert EnvironmentVariables -dictionary "$plist"
    plutil -insert EnvironmentVariables.PATH -string "$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin" "$plist"
    plutil -insert ProgramArguments -array "$plist"
    for arg in "$app/bin/mairon" worker "$state" mac "$app/runtime" "$peer"; do
        plutil -insert ProgramArguments -string "$arg" -append "$plist"
    done
    plutil -insert StandardErrorPath -string "$state/worker.log" "$plist"
    plutil -lint "$plist"
    launchctl bootstrap "gui/$(id -u)" "$plist"
fi
