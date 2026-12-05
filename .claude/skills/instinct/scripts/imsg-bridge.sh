#!/usr/bin/env bash
# imsg-bridge.sh — mechanical iMessage I/O for the /instinct transport.
#
# Verbs: probe | read | send | whoami
# Exit codes match instinct.mjs so callers keep one contract:
#   0 ok, 2 bad usage, 3 missing dependency, 4 not signed in / unreadable DB,
#   5 contact not found, 6 delivery NOT confirmed, 8 recipient refused,
#   9 possibly sent but unverified.
#
# WHY THIS EXISTS: iMessage uses Messages.app and imagent, which are already
# running and signed in as the user; a send does not steal focus, and it works
# from a scheduler or over SSH.
#
# WHAT IT DOES NOT DO: it never claims delivery it did not observe. `send` writes
# the row, then reads the message store back and compares the stored text to
# exactly what was sent; only that is exit 0.
#
# Every machine-specific value comes from the environment (see
# docs/portability-env-vars.md). Nothing personal is hardcoded here.

set -uo pipefail

# The contact is resolved by HANDLE, never by display name: display names can be
# duplicated in a contact store (two different "Assistant" entries on different
# services is a common shape), and a name lookup can silently pick the stale one.
# One documented name (INSTINCT_IMSG_CONTACT, registered in the env-var
# registry). IMSG_CONTACT_HANDLE is accepted as a compatibility alias for direct
# bridge invocations. Neither silently wins over an explicit --contact-handle.
# THE PEER comes from INSTINCT_IMSG_CONTACT and nothing else. The legacy
# IMSG_CONTACT_HANDLE alias below must NEVER be able to define the peer: on
# 2026-11-09/10 it did, so "the configured peer" and "the send target" were the same
# variable, and every guard compared the recipient against itself. A send reaches
# exactly one configured peer; to message anyone else you change the peer.
PEER_HANDLE="${INSTINCT_IMSG_CONTACT:-}"
if [ -z "${PEER_HANDLE//[[:space:]]/}" ]; then
  PEER_HANDLE=""
fi
CONFIG_FILE="${INSTINCT_CONFIG_FILE:-$HOME/.config/instinct/config.json}"
case "$CONFIG_FILE" in
  "~/"*) CONFIG_FILE="$HOME/${CONFIG_FILE#\~/}" ;;
esac
read_config_contact() {
  local cfg="$1"
  [ -f "$cfg" ] || return 0
  if command -v python3 >/dev/null 2>&1; then
    python3 - "$cfg" <<'PY' && return 0
import json, sys
try:
    with open(sys.argv[1], encoding="utf-8") as f:
        data = json.load(f)
    val = data.get("imsg_contact") if isinstance(data, dict) else None
    if isinstance(val, str) and val.strip():
        sys.stdout.write(val.strip())
except Exception as exc:
    sys.stderr.write(f"imsg-bridge: warning: failed to read {sys.argv[1]}: {exc}\n")
PY
  fi
  if command -v node >/dev/null 2>&1; then
    node -e '
const fs = require("node:fs");
try {
  const data = JSON.parse(fs.readFileSync(process.argv[1], "utf8"));
  const v = data && typeof data === "object" ? data.imsg_contact : null;
  if (typeof v === "string" && v.trim()) process.stdout.write(v.trim());
} catch (e) {
  process.stderr.write(`imsg-bridge: warning: failed to read ${process.argv[1]}: ${e.message}\n`);
}
' "$cfg"
  fi
}
if [ -z "$PEER_HANDLE" ]; then
  PEER_HANDLE="$(read_config_contact "$CONFIG_FILE")"
fi
CONTACT_HANDLE="$PEER_HANDLE"
DB="${IMSG_CHAT_DB:-$HOME/Library/Messages/chat.db}"

VERB="${1:-whoami}"; shift || true
LIMIT=10
FILE=""
THEIRS_ONLY=0
SINCE_ROWID=0
DB_OVERRIDE=""
# PEER_HANDLE was captured above, directly from INSTINCT_IMSG_CONTACT, and is never
# re-derived from CONTACT_HANDLE. Re-deriving it here was the bug: it made the guard
# compare the send target against itself and it delivered a real message.
# Initialised here, not only in the --dry-run arm: the dry-run branch and the
# recipient guard read it on EVERY send, and `set -u` aborts a real send when the
# caller never exported it.
DRY_RUN=0
# Every option that takes a value must actually receive one: `shift 2` on a
# trailing option would otherwise leave $1 unchanged and spin forever (errexit is
# intentionally off so failures can be reported with a specific exit code).
need_value() {
  [ $# -ge 2 ] || { echo "imsg-bridge: option $1 requires a value" >&2; exit 2; }
}
is_uint() { case "${1:-}" in ''|*[!0-9]*) return 1 ;; *) return 0 ;; esac; }

while [ $# -gt 0 ]; do
  case "$1" in
    --limit)
      need_value "$@"; LIMIT="$2"; shift 2
      is_uint "$LIMIT" || { echo "imsg-bridge: --limit must be a non-negative integer, got '$LIMIT'" >&2; exit 2; }
      ;;
    --file) need_value "$@"; FILE="$2"; shift 2 ;;
    --db) need_value "$@"; DB_OVERRIDE="$2"; shift 2 ;;
    # CONFIRM, never RETARGET. The peer comes from INSTINCT_IMSG_CONTACT; this flag lets
    # a caller restate the peer it intends and be told when that differs. An override
    # that actually changed the target would let any caller reach anyone, which is
    # precisely the shape of the 2026-11-09/10 incident. Guarded whenever a peer is
    # configured, and re-pinned in do_send so an unconfigured call still fails closed.
    --contact-handle)
      need_value "$@"
      if [ -n "$PEER_HANDLE" ] && [ "$2" != "$PEER_HANDLE" ]; then
        echo "imsg-bridge: --contact-handle '$2' is not the configured peer '$PEER_HANDLE'; this bridge sends only to its configured peer. Change INSTINCT_IMSG_CONTACT to send elsewhere." >&2
        exit 8
      fi
      CONTACT_HANDLE="$2"; shift 2
      ;;
    # --theirs restricts read to messages the CONTACT sent. Required for any
    # caller that greps for a reply: matching our own outgoing text is a false
    # positive waiting to happen (a prompt that says "reply VERDICT: PASS|FAIL"
    # matches itself the moment it is read back).
    --theirs) THEIRS_ONLY=1; shift ;;
    # --since ROWID: only rows newer than this, so a stale message cannot satisfy
    # a check for a fresh reply.
    --since)
      need_value "$@"; SINCE_ROWID="$2"; shift 2
      is_uint "$SINCE_ROWID" || { echo "imsg-bridge: --since must be a non-negative integer, got '$SINCE_ROWID'" >&2; exit 2; }
      ;;
    # Prove the wire WITHOUT delivering: every validation, guard and resolution a real
    # send performs, then stop before handing anything to Messages. This is the
    # sanctioned way to test the transport; never test by sending to a handle.
    --dry-run) DRY_RUN=1; shift ;;
    *) echo "imsg-bridge: unknown arg '$1'" >&2; exit 2 ;;
  esac
done
[ -n "$DB_OVERRIDE" ] && DB="$DB_OVERRIDE"

# The contact handle is interpolated into SQL. Validate it against the shapes a
# real handle can take (E.164 phone, or an Apple ID email) so a quote or comment
# sequence can never reach the query. Read-only access is also enforced via
# sqlite3 -readonly everywhere below, so even a bypassed quote cannot write.

die() { echo "imsg-bridge: $1" >&2; exit "${2:-2}"; }
have() { command -v "$1" >/dev/null 2>&1; }
now() { date -u '+%Y-%m-%dT%H:%M:%SZ'; }

[ "$(uname -s)" = "Darwin" ] || die "iMessage is macOS-only (got $(uname -s))" 3
have /usr/bin/sqlite3 || die "sqlite3 not found" 3
have /usr/bin/osascript || die "osascript not found" 3

# Always read the message store read-only: this process never needs to write it, and
# a read-only handle makes an injected or malformed statement incapable of mutation.
#
# A caller-supplied --db is usually a plain copy of a WAL-mode database with no
# -shm/-wal beside it; macOS sqlite refuses to open that read-only. `immutable=1`
# tells sqlite the file cannot change, which both opens it and is the correct
# semantic for a snapshot.
# Resolve the canonical stored chat_identifier for the configured handle, tolerating
# a non-canonical spelling ("+1 555 123 4567"). Prints it and returns 0, or returns 1
# when no such chat exists. Used by send, read AND probe so they agree on the chat:
# if only `send` canonicalised, a non-canonical handle would send over iMessage and
# then FAIL to read the same conversation.
stored_chat_id() {
  local out
  out=$(q "$DB" "select chat_identifier from chat where chat_identifier = '$CONTACT_HANDLE'
       union all
       select chat_identifier from chat
        where replace(replace(replace(replace(chat_identifier,' ',''),'-',''),'(',''),')','')
            = replace(replace(replace(replace('$CONTACT_HANDLE',' ',''),'-',''),'(',''),')','')
       limit 1;" 2>/dev/null) || return 1
  # An empty SELECT still exits 0 in sqlite, so the emptiness must be turned into a
  # genuine failure here; otherwise every `|| die ... 5` at the call sites is dead.
  [ -n "$out" ] || return 1
  printf '%s\n' "$out"
}

# Usage: q <db-path> [sqlite flags] <sql...>
LIVE_DB="$HOME/Library/Messages/chat.db"

# Is this path the LIVE message store? Resolve the FILE, not just its directory:
# `pwd -P` on the parent leaves a symlinked database unresolved. A snapshot supplied
# through --db OR through IMSG_CHAT_DB must both be recognised as NOT live.
is_live_store() {
  local p="$1" r rl
  [ "$p" = "$LIVE_DB" ] && return 0
  r=$(realpath "$p" 2>/dev/null || printf '%s' "$p")
  rl=$(realpath "$LIVE_DB" 2>/dev/null || printf '%s' "$LIVE_DB")
  [ "$r" = "$rl" ]
}

q() {
  local dbpath="$1"; shift
  # immutable=1 is only valid for a SNAPSHOT. Applying it to the live store would
  # tell sqlite the file cannot change and hide committed rows (including the one a
  # send just wrote), so the live path — and anything resolving to it — is opened
  # with a plain read-only handle instead.
  if is_live_store "$dbpath"; then
    /usr/bin/sqlite3 -readonly "$dbpath" "$@"
  elif [ -n "$DB_OVERRIDE" ]; then
    /usr/bin/sqlite3 -readonly "file:${dbpath}?immutable=1" "$@"
  else
    /usr/bin/sqlite3 -readonly "$dbpath" "$@"
  fi
}

db_readable() { q "$DB" 'select 1 from message limit 1;' >/dev/null 2>&1; }

# A real handle is an E.164-ish phone (optional +, 7-15 digits, optional spaces,
# dashes, dots, parens) or an Apple ID email. This is the only defence that
# matters for SQL text built from the handle, because sqlite3 has no parameter
# binding on the command line; -readonly is the second layer.
valid_handle() {
  case "$1" in
    '' ) return 1 ;;
    # Reject only what can break the SQL string literal or comment it out. A blanket
    # ban on "--" wrongly rejected legitimate Apple IDs such as peer--bot@example.org.
    *\'*|*\"*|*\;*|*/*) return 1 ;;
  esac
  printf '%s' "$1" | grep -Eq '^\+?[0-9][0-9 ().-]{5,24}$|^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$'
}

require_contact() {
  [ -n "$CONTACT_HANDLE" ] || die "no contact configured; export INSTINCT_IMSG_CONTACT (E.164 phone or Apple ID email), or set imsg_contact in ~/.config/instinct/config.json" 5
  valid_handle "$CONTACT_HANDLE" || die "contact handle '$CONTACT_HANDLE' is not a valid phone number or Apple ID email" 5
}

# --- send ---------------------------------------------------------------------
do_send() {
  require_contact
  # Re-pin the destination to the configured peer. The parse-time check is skipped when
  # no peer was configured, so without this a `--contact-handle` call with an empty
  # environment would reach whoever it named. A send reaches the peer or nobody.
  [ "$CONTACT_HANDLE" = "$PEER_HANDLE" ] || die "refusing to send to '$CONTACT_HANDLE': this bridge sends only to its configured peer '$PEER_HANDLE'. Set INSTINCT_IMSG_CONTACT to change the peer." 8
  [ -n "$FILE" ] || die "send requires --file PATH" 2
  [ -f "$FILE" ] || die "message file not found: $FILE" 2
  local text; text="$(cat "$FILE")"
  [ -n "${text//[[:space:]]/}" ] || die "message file is empty" 2
  [ "${#text}" -le 4000 ] || die "message is ${#text} chars; keep under 4000" 2

  # Snapshot the high-water mark BEFORE sending so the read-back cannot pick up an
  # older identical message. If the store is unreadable (a scheduler process
  # usually has no Full Disk Access) we still send, but must report unconfirmed
  # rather than claim success.
  #
  # The mark is taken over the WHOLE store on purpose (a concurrent row anywhere
  # raises it), but the confirmation below is filtered to THIS chat — otherwise an
  # unrelated outgoing message can masquerade as this send's receipt.
  local can_read=0 before=0
  # Defaulted so `set -u` cannot abort the unreadable-store path; replaced with the
  # canonical stored identifier as soon as the store is readable. The SEND uses this
  # value too, so the address we send to and the chat we confirm against are the same.
  DB_HANDLE="$CONTACT_HANDLE"
  if db_readable; then
    can_read=1
    before=$(q "$DB" 'select coalesce(max(ROWID),0) from message;' 2>/dev/null)
    # A handle written in a non-canonical form ("+1 555 123 4567" vs the stored
    # "+15551234567") sends fine but never matches `chat_identifier = ...`, which
    # would silently blind every later absence check. Resolve the ACTUAL stored
    # identifier now and use that from here on; if the chat does not exist at all,
    # fail before sending (exit 5) rather than send and later claim "not sent".
    local stored_id asked_handle
    asked_handle="$CONTACT_HANDLE"
    stored_id=$(stored_chat_id) || die "contact $asked_handle has no chat in the message store; refusing to send" 5
    DB_HANDLE="$stored_id"
  fi

  # --- recipient guard: a send needs a DECLARED target, and self is not one ------
  # This bridge verifies DELIVERY (is_delivered=1 bound to the exact text), which is
  # a different property from RECIPIENT CORRECTNESS. On 2026-11-09/10 a hardcoded
  # default handle turned 46 self-tests plus 7 production PING nudges into real
  # messages to a contact. Every one satisfied the delivery check, and delivery
  # being TRUE is precisely why nothing objected.
  #
  # The failure was not a missing comparison against a known-good handle: it was
  # that a DEFAULT existed at all. An undeclared default is indistinguishable from a
  # declaration, so it can point at anyone. require_contact() already fails closed
  # when nothing is declared; that is the real guard. --dry-run exists so proving the
  # wire never requires nominating a plausible-looking recipient.
  #
  # What IS refused here: sending to the account's own handle. A self-send is not a
  # peer send, and "send to myself" is the exact intent that produced this incident
  # once a wrong value stood in for "myself".
  if [ "$can_read" -eq 1 ]; then
    local mine
    while IFS= read -r mine; do
      [ -n "$mine" ] || continue
      [ "$mine" = "$DB_HANDLE" ] || continue
      # Exit 8 is deliberately NOT in the transport chain's safe-to-fall-back set
      # ({2,3,4,5,6}). A refusal must TERMINATE the send: falling back would deliver the
      # exact message this guard just refused, turning the guard into a redirect. Caught
      # by exercising the real path: rc=2 fell through and posted to WhatsApp instead.
      die "refusing to send to $DB_HANDLE: it is one of my OWN accounts. A self-send is not a peer send, and a 'myself' target that resolves to a contact's number delivers to a real person. Use --dry-run to prove the wire." 8
    done <<EOF
$(q "$DB" "select distinct replace(destination_caller_id,'tel:','') from message where is_from_me=1 and destination_caller_id is not null and destination_caller_id <> '';" 2>/dev/null)
EOF
  fi

  # --- dry run: everything above has already run, nothing is handed to Messages ---
  # Deliberately AFTER the recipient guard and contact resolution, so a dry run
  # proves the same checks a real send would, and deliberately BEFORE the osascript
  # call, which is the only step that can deliver.
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "dry-run: would send ${#text} bytes to $DB_HANDLE; no message delivered" >&2
    exit 0
  fi

  # argv-passed text: no shell interpolation, so quotes/$/backticks/newlines are
  # inert. NEVER interpolate "$text" into the AppleScript source.
  # stderr is captured so the AppleScript error NUMBER can be classified: only an
  # error that shows the event was rejected before dispatch may count as "not sent".
  local OSPEC="" ERRLOG rc
  ERRLOG="$(mktemp "${TMPDIR:-/tmp}/imsg-osas.XXXXXX")" || die "cannot create temp file" 3
  /usr/bin/osascript - "$DB_HANDLE" "$text" 2>"$ERRLOG" <<'APPLESCRIPT'
on run argv
  set theHandle to item 1 of argv
  set theText to item 2 of argv
  tell application "Messages"
    send theText to buddy theHandle of service 1
  end tell
end run
APPLESCRIPT
  rc=$?
  # Extract the AppleScript error number, e.g. "(-1728)" from stderr.
  OSPEC=$(sed -n 's/.*(\(-*[0-9]\{1,\}\)).*/\1/p' "$ERRLOG" 2>/dev/null | tail -1)
  rm -f "$ERRLOG"
  # osascript returned non-zero. That is NOT proof the message was not submitted:
  # an AppleEvent timeout (-1712) can arrive after Messages already queued it.
  #
  # "Proven not sent" (exit 6, the only code a caller may safely fall back on) needs
  # ALL of:
  #   1. the LIVE store was read through a plain read-only handle. A snapshot can
  #      never contain the row this send created, and immutable=1 hides rows still
  #      in the WAL, so neither can prove absence;
  #   2. the race query itself succeeded (exit 0). A failed query is not "no rows";
  #   3. the query genuinely returned empty;
  #   4. and a short wait-and-recheck agrees, in case the row was still landing.
  # Anything else is exit 9.
  if [ "$rc" -ne 0 ]; then
    # Absence can only be proven against the LIVE store: a snapshot (however it was
    # supplied) is frozen and can never contain the row this send created.
    if [ "$can_read" -ne 1 ] || ! is_live_store "$DB"; then
      die "osascript rc=$rc and the store in use cannot prove absence (unreadable or a snapshot). NOT falling back" 9
    fi
    # An AppleEvent timeout does NOT cancel the event: Messages can process it later,
    # so a short absence window proves nothing. Only errors that show the event was
    # rejected before dispatch may be treated as "not sent".
    # rc > 128 means osascript died from a signal (jetsam/watchdog/crash): the
    # AppleEvent may already be in Messages' queue, so that is never "not sent".
    if [ "$rc" -gt 128 ]; then
      die "osascript was killed by a signal (rc=$rc) after the event may have been dispatched. NOT falling back" 9
    fi
    # Only a parseable, known pre-dispatch failure may yield 6. An EMPTY code, an
    # unrecognised one, or a 2-digit code like -50 falls through to exit 9.
    case "$OSPEC" in
      "-1728"|"-600"|"-10810"|"-10814") ;;   # can't get buddy / app not running / no such service
      *)
        die "osascript failed with AppleScript error ${OSPEC}, which does not prove the message was not dispatched (a timeout can still deliver). NOT falling back" 9
        ;;
    esac
    local attempt raced qrc
    for attempt in 1 2 3; do
      raced=$(q "$DB" "select m.ROWID from message m
          join chat_message_join cmj on cmj.message_id = m.ROWID
          join chat c on c.ROWID = cmj.chat_id
         where m.ROWID > $before and m.is_from_me = 1
           and c.chat_identifier = '$DB_HANDLE'
         order by m.ROWID desc limit 1;" 2>/tmp/imsg_raced.err)
      qrc=$?
      if [ "$qrc" -ne 0 ]; then
        die "osascript rc=$rc and the absence check itself failed (sqlite rc=$qrc). NOT falling back" 9
      fi
      [ -n "$raced" ] && die "osascript rc=$rc but row $raced exists for this chat: sent=unverified. NOT falling back" 9
      [ "$attempt" -lt 3 ] && sleep 1
    done
    die "osascript send failed rc=$rc; no row appeared in the live store across 3 checks, so this is safe to fall back on" 6
  fi

  [ "$can_read" -eq 1 ] || {
    # The message MAY have been submitted; a fallback transport would send it a
    # second time. Report a distinct "possibly sent, unverified" state.
    echo "sent=unverified: the message may have been delivered, but the store is unreadable here so it cannot be confirmed. NOT falling back (that would duplicate it)." >&2
    exit 9
  }

  # Confirm by ROWID high-water mark FILTERED TO THIS CHAT, then bind to the
  # stored text. is_delivered lags the INSERT, so poll rather than reporting a
  # transient 0 as final.
  local i newrow="" attempt
  for i in 1 2 3 4 5 6 7 8 9 10; do
    sleep 1
    newrow=$(q "$DB" "select m.ROWID from message m
        join chat_message_join cmj on cmj.message_id = m.ROWID
        join chat c on c.ROWID = cmj.chat_id
       where m.ROWID > $before and m.is_from_me = 1
         and c.chat_identifier = '$DB_HANDLE'
       order by m.ROWID desc limit 1;" 2>/dev/null)
    [ -n "$newrow" ] && break
  done
  [ -n "$newrow" ] || die "sent=unverified: no outgoing row for this chat appeared within 10s; the message may still have been delivered. NOT falling back" 9

  local stored
  stored=$(q "$DB" "select coalesce(text,'') from message where ROWID = $newrow;" 2>/dev/null)
  if [ "$stored" != "$text" ]; then
    die "sent=unverified: row $newrow does not carry the sent text (got ${#stored} bytes); not claiming delivery. NOT falling back" 9
  fi

  # A row that exists but never reaches is_delivered=1 is a real failure, not a
  # success: report it instead of printing delivered=0 and exiting 0.
  # is_delivered can lag well past 10s (observed on a self-thread: the flag flipped
  # after the row had been visible for ~40s). Poll up to INSTINCT_SEND_CONFIRM_SECS,
  # default 60. A row that exists but is still unconfirmed is exit 9 — never 6.
  local delivered=0 j maxwait
  maxwait=${INSTINCT_SEND_CONFIRM_SECS:-60}
  case "$maxwait" in ''|*[!0-9]*) maxwait=60 ;; esac
  j=0
  while [ "$j" -lt "$maxwait" ]; do
    delivered=$(q "$DB" "select coalesce(is_delivered,0) from message where ROWID = $newrow;" 2>/dev/null)
    [ "$delivered" = "1" ] && break
    sleep 1
    j=$((j+1))
  done
  if [ "$delivered" != "1" ]; then
    die "row $newrow exists but is_delivered=$delivered after ${maxwait}s; delivery NOT confirmed. NOT falling back (the peer may have it)" 9
  fi
  echo "sent rowid=$newrow delivered=1"
  exit 0
}

# --- read ---------------------------------------------------------------------
do_read() {
  require_contact
  # A scheduler-spawned caller has no Full Disk Access, so it must pass --db with a
  # snapshot taken by an interactive session.
  db_readable || die "message store unreadable; pass --db SNAPSHOT (taken by an interactive session)" 4

  # A missing conversation must be exit 5, not "0 rows, success": otherwise the
  # chain treats a wrong/unconfigured handle as a working transport with no
  # replies and never falls back.
  local stored_id asked_handle
  asked_handle="$CONTACT_HANDLE"
  stored_id=$(stored_chat_id) || die "contact $asked_handle not found in the message store" 5
  CONTACT_HANDLE="$stored_id"

  local filt=""
  [ "$THEIRS_ONLY" -eq 1 ] && filt="$filt and m.is_from_me = 0"
  [ "${SINCE_ROWID:-0}" -gt 0 ] && filt="$filt and m.ROWID > $SINCE_ROWID"
  q "$DB" -separator ' | ' "
    select m.ROWID,
           case m.is_from_me when 1 then 'me' else 'them' end,
           datetime(m.date/1000000000+978307200,'unixepoch','localtime'),
           coalesce(nullif(m.text,''),'[no text: attachment/tapback]')
      from message m
      join chat_message_join cmj on cmj.message_id = m.ROWID
      join chat c on c.ROWID = cmj.chat_id
     where c.chat_identifier = '$CONTACT_HANDLE'$filt
     order by m.date desc limit $LIMIT;" 2>&1
}

# --- probe --------------------------------------------------------------------
do_probe() {
  require_contact
  # Signed in == the Messages daemon is running and the contact chat exists. No
  # browser, so no profile lock, no UA gate, no hydration race.
  pgrep -x imagent >/dev/null 2>&1 || die "imagent not running; Messages not signed in" 4
  if db_readable; then
    local stored_id n asked_handle
    asked_handle="$CONTACT_HANDLE"
    stored_id=$(stored_chat_id) || die "contact $asked_handle not found in the message store" 5
    CONTACT_HANDLE="$stored_id"
    n=$(q "$DB" "select count(*) from chat where chat_identifier='$CONTACT_HANDLE';" 2>/dev/null)
    [ "${n:-0}" -gt 0 ] || die "contact $CONTACT_HANDLE not found in the message store" 5
    echo "{\"signed_in\":true,\"verified\":\"contact_chat_exists\",\"transport\":\"imessage\",\"contact\":\"$CONTACT_HANDLE\",\"chat_rows\":$n}"
  else
    # Scheduler context: the store is unreadable, so the contact CANNOT be
    # verified. Say so instead of reporting a bare signed_in:true that implies a
    # check we did not perform.
    echo "{\"signed_in\":true,\"verified\":\"imagent_only\",\"db_readable\":false,\"transport\":\"imessage\",\"contact\":\"$CONTACT_HANDLE\"}"
  fi
  exit 0
}

case "$VERB" in
  send)   do_send ;;
  read)   do_read ;;
  probe)  do_probe ;;
  whoami)
    printf 'transport=imessage contact=%s db=%s\n' "${CONTACT_HANDLE:-<unset: set INSTINCT_IMSG_CONTACT or ~/.config/instinct/config.json>}" "$DB"
    ;;
  *) die "unknown verb '$VERB'; use probe | read | send | whoami" 2 ;;
esac
