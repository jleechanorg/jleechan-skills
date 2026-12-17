#!/usr/bin/env bash
# Synthetic tests for dot.sh quota probe (no real browser, no real config).
# Contract: fresh value prints DOT_QUOTA and exits 0; probe failure exits 2;
# account with no readable quota page exits 3 before any browser launch.
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOT_SH="$SCRIPT_DIR/../scripts/dot.sh"
DOT_MJS="$SCRIPT_DIR/../scripts/dot_chrome.mjs"
PASS=0; FAIL=0; declare -a FAILURES=()
ok()  { PASS=$((PASS+1)); echo "  ok - $1"; }
bad() { FAIL=$((FAIL+1)); FAILURES+=("$1"); echo "  FAIL - $1"; }
SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/dot-quota-fixture.XXXXXX")"
trap 'rm -rf "$SCRATCH"' EXIT

printf '%s\n' '{"accounts":{"testacct":{"url":"https://chatgpt.com/dots/00000000-0000-4000-8000-000000000000","quota_url":"https://example.test/usage"}}}' > "$SCRATCH/config.json"

# Fake node: resolver stub, then per-mode behavior from FAKE_MODE.
cat > "$SCRATCH/node" <<'SH'
#!/usr/bin/env bash
case "${2:-}" in
  resolve-profile|resolve-profile-existing)
    echo '{"profileDir":"","profileDirectory":"","url":"https://chatgpt.com/"}'; exit 0 ;;
  quota)
    case "${FAKE_MODE:-ok}" in
      ok)   echo 'DOT_QUOTA {"quota": 42, "as_of": 1700000000}'; exit 0 ;;
      miss) echo 'no value'; exit 4 ;;
    esac ;;
esac
exit 0
SH
chmod +x "$SCRATCH/node"

# 1. fresh value
out=$(DOT_ACCOUNT=testacct DOT_NODE="$SCRATCH/node" DOT_CONFIG_FILE="$SCRATCH/config.json" FAKE_MODE=ok bash "$DOT_SH" quota 2>/dev/null); rc=$?
[[ $rc -eq 0 && "$out" == DOT_QUOTA\ *'"quota": 42'* ]] && ok "fresh quota prints DOT_QUOTA" || bad "fresh quota rc=$rc out=$out"

# 2. parse miss -> exit 2, never a retry storm
out=$(DOT_ACCOUNT=testacct DOT_NODE="$SCRATCH/node" DOT_CONFIG_FILE="$SCRATCH/config.json" FAKE_MODE=miss bash "$DOT_SH" quota 2>&1 >/dev/null); rc=$?
[[ $rc -eq 2 && "$out" == *"quota probe unavailable"* ]] && ok "probe failure exits 2" || bad "probe failure rc=$rc out=$out"

# 3. no quota page configured -> exit 3 before any browser (real node, real mjs, fake config)
printf '%s\n' '{"accounts":{"testacct":{"url":"https://chatgpt.com/dots/00000000-0000-4000-8000-000000000000"}}}' > "$SCRATCH/nopage.json"
DOT_ACCOUNT=testacct DOT_CONFIG_FILE="$SCRATCH/nopage.json" node "$DOT_MJS" quota >/dev/null 2>&1; rc=$?
[[ $rc -eq 3 ]] && ok "no quota page exits 3" || bad "no quota page rc=$rc"

# 4. non-https quota_url is refused the same way
printf '%s\n' '{"accounts":{"testacct":{"url":"https://chatgpt.com/dots/00000000-0000-4000-8000-000000000000","quota_url":"http://example.test/usage"}}}' > "$SCRATCH/http.json"
DOT_ACCOUNT=testacct DOT_CONFIG_FILE="$SCRATCH/http.json" node "$DOT_MJS" quota >/dev/null 2>&1; rc=$?
[[ $rc -eq 3 ]] && ok "http quota_url refused with exit 3" || bad "http quota_url rc=$rc"

echo "quota: $PASS passed, $FAIL failed"
[[ $FAIL -eq 0 ]]
