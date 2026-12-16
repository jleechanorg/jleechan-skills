# Shared agent policy templates

Portable templates for installing and regenerating cross-runtime policy files. These files are **machine-portable** — they contain no user-specific paths. The canonical shared policy is `~/.claude/SHARED.md`; this directory contains its portable source template. Local runtime files may include adapters and concise runtime-specific instructions.

If you fork or refresh these files, run the path-scan in the "Refreshing" section before committing.

## Files in this directory

| File | Install destination | What it is |
|------|---------------------|------------|
| `AGENTS.shared.md` | copied to `~/.claude/SHARED.md` by bootstrap | Portable source template for shared policy. The live `~/.claude/SHARED.md` is canonical. |
| `CLAUDE.adapter.md` | `~/.claude/CLAUDE.md` | Claude adapter that imports shared policy with `@~/.claude/SHARED.md`. |
| `CODEX.adapter.md` | After the generated block in the Codex file | Codex-only defaults for fresh installations. Keep existing local adapters. |
| Generated Codex policy | `${CODEX_HOME:-$HOME/.codex}/AGENTS.md` | Shared text between sync markers plus a Codex-only adapter. The optional `AGENTS.override.md` takes precedence when present and must keep the effective startup policy under 200 lines. |
| [`../.codex/agents/`](../.codex/agents/) | `${CODEX_HOME:-$HOME/.codex}/agents/` | Native Codex role configurations, including their effective model pins. |

Native agent TOMLs use the Codex configuration owner rather than the skill-sync
mapper. Compare each destination first, copy only the reviewed role files, and
verify the parsed model and remaining configuration. Do not replace a host's
entire `config.toml` to update a model default.

### Model-default migration contract

- Outcome: new agent launches select current supported models within their existing role and tier.
- Non-goals: credential, permission, endpoint, transport, pricing or application-model changes.
- Acceptance: native roles parse, provider IDs are supported, and scoped live copies match the reviewed selections.
- User story: model upgrades reach named reviewers and workers as well as top-level defaults.
- Proof: parsed configuration, provider inventories, fresh native-role canaries and per-file host comparison.
- Mock: no application UI or paid-generation proof is claimed by this configuration migration.
- Risk: retain provider compatibility aliases, explicit overrides and historical evidence as such.

## How the "shared file setup" wires together

Shared source with runtime-specific projections:

```text
~/.claude/SHARED.md       ← canonical live shared policy
    ├── ~/.claude/CLAUDE.md imports it with @~/.claude/SHARED.md
    ├── ~/.codex/AGENTS.md receives a marked shared copy + Codex adapter
    └── ~/.gemini/GEMINI.md receives a marked shared copy + Gemini adapter
```

Claude's `@` import is literal and resolves from the importing file. Keep it pointed at the canonical `~/.claude/SHARED.md`. Codex's synced file is generated from the shared source and preserves its Codex-only adapter. Codex loads `AGENTS.override.md` in place of `AGENTS.md` when present; check the effective override too. Keep effective startup Markdown below 200 lines for every CLI, counting imports and files the CLI requires at startup. A task-time pointer does not count as a startup import when the target is read only on demand.

### Why the indirection exists

- **Shared source.** Universal rules live in `~/.claude/SHARED.md`. The sync
  script updates marked copies in Codex and Gemini while preserving their
  runtime adapters. Pi links directly to the shared file.
- **Runtime adapters.** Runtime-specific rules stay in the owning runtime file.
  Codex may have a shorter `AGENTS.override.md`; it replaces its generated
  global file at startup. Audit the effective startup context, not only its
  generated source.

## Where the autonomy guidance lives

`AGENTS.shared.md` is the portable shared-policy source template; the live
`~/.claude/SHARED.md` is its canonical owner. It is the autonomy owner. The "stop and ask dumb questions"
failure mode is addressed by these sections (all present in the committed
template — verify with the grep below after any refresh):

| Section in `AGENTS.shared.md` | What it forbids |
|---|---|
| `## Authorization, scope, and instruction authority` | Re-asking for authorization the user already gave; treating retrieved plans as live stop conditions. |
| `## Do not offload work to the user` | Handing verification back instead of exhausting automated paths. |
| `## Act, don't ask, on read-only and reversible work` | "Want me to check X?" for reads, greps, queries, test runs, diff inspection. |
| `## A required artifact is pre-authorized — produce it, don't ask` | Halting on an artifact a gate/pipeline already mandates. |
| `## Visible progress — never look frozen` | Ending the turn because a job needs more time. |
| `## Autonomy time-box` | Silently running past the 8-hour default; demanding a magic extension phrase. |
| `## Proportionality, evidence, and autonomous execution` | Maximal gate stacks on small diffs; treating cycle counts as an exit. |
| `## Autonomous follow-through` | Routine reversible decisions escalated to the user; misreading a status question as a stop signal. |
| `## Editing shared policy or runtime adapters` | Shipping a shorten/restructure that drops enforcement behavior. |

The Claude adapter (`CLAUDE.adapter.md`) does **not** duplicate these — it
imports them via `@~/.claude/SHARED.md` and adds only Claude-specific rules
(subagent routing, resource admission, voice calibration).

Autonomy-presence check (run after any refresh):

```console
$ grep -cE '^## (Authorization, scope|Do not offload|Act, don.t ask|A required artifact|Visible progress|Autonomy time-box|Proportionality, evidence, and autonomous execution|Editing shared policy or runtime adapters|Autonomous follow-through)' md_files/AGENTS.shared.md
9
```

## Reproducing this layout on a fresh machine

Run this bootstrap from the repository root on a fresh machine only. For configured homes use the checker and preserve local adapters. It installs the
shared source, Claude adapter, and generated Codex and Gemini copies. It backs
up divergent regular files before replacing them. It leaves an existing Codex
`AGENTS.override.md` alone and checks the effective Codex startup budget.

```bash
# 0. Run from the root of this repository.

# 1. Resolve the runtime homes.
CODEX_HOME="${CODEX_HOME:-$HOME/.codex}"
CLAUDE_HOME="${CLAUDE_CONFIG_DIR:-${CLAUDE_HOME:-$HOME/.claude}}"
GEMINI_HOME="$HOME/.gemini"
PI_HOME="${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}"
# Do not use the general bootstrap to provision an isolated profile.
python3 - "$CODEX_HOME" "$PI_HOME" "$CLAUDE_HOME" <<'PYHOME' || exit 1
from pathlib import Path
import sys
if not all(Path(home).is_absolute() for home in sys.argv[1:]):
    raise SystemExit("bootstrap requires absolute runtime homes")
if Path(sys.argv[1]).resolve() == Path(sys.argv[2]).resolve():
    raise SystemExit("Pi and Codex cannot share an AGENTS.md destination")
if any(Path(home).resolve() in {Path.home().resolve(), (Path.home()/".codex/codexa").resolve()} for home in sys.argv[1:]):
    raise SystemExit("bootstrap: ERROR -- isolated profile selected")
PYHOME

# 2. Stage portable source files and generated runtime projections.
ts="$(date -u +%Y%m%dT%H%M%SZ).$$"
for src in "md_files/AGENTS.shared.md" "md_files/CLAUDE.adapter.md" "md_files/CODEX.adapter.md"; do
  if [ ! -f "$src" ] || [ ! -r "$src" ]; then
    echo "bootstrap: ERROR -- $src is missing or unreadable; aborting before any install" >&2
    exit 1
  fi
done
tmp_root="$(mktemp -d)" || exit 1
[ -n "$tmp_root" ] && [ -d "$tmp_root" ] && [ "$tmp_root" != / ] || exit 1
trap 'rm -f "$shared_tmp" "$claude_tmp" "$codex_tmp" "$gemini_tmp"; rmdir "$tmp_root/codex" "$tmp_root/gemini" "$tmp_root"' EXIT
mkdir -p "$tmp_root/codex" "$tmp_root/gemini" || exit 1
shared_tmp="$tmp_root/SHARED.md"
claude_tmp="$tmp_root/CLAUDE.md"
codex_tmp="$tmp_root/codex/AGENTS.md"
gemini_tmp="$tmp_root/gemini/GEMINI.md"
if ! install -m 0644 md_files/AGENTS.shared.md "$shared_tmp"; then
  echo "bootstrap: ERROR -- cannot stage shared policy" >&2
  exit 1
fi
if ! install -m 0644 md_files/CLAUDE.adapter.md "$claude_tmp"; then
  echo "bootstrap: ERROR -- cannot stage Claude adapter" >&2
  exit 1
fi
# Validate all payloads before writing any live file.
if ! python3 - "$shared_tmp" "$claude_tmp" "$codex_tmp" "$gemini_tmp" "$CLAUDE_HOME" "$CODEX_HOME" "$GEMINI_HOME" "md_files/CODEX.adapter.md" <<'PYTHON'
from pathlib import Path
import sys
src, adapter, codex, gemini, claude_home, codex_home, gemini_home, codex_adapter = map(Path, sys.argv[1:])
shared = src.read_text().rstrip()
text = adapter.read_text()
include = "@~/.claude/SHARED.md"
if not shared or text.splitlines().count(include) != 1:
    raise SystemExit("empty policy or invalid Claude adapter")
if claude_home != Path.home() / ".claude":
    text = text.replace(include, "@" + str(claude_home / "SHARED.md").replace(" ", r"\ "))
    text = text.replace("~/.claude/SHARED.md", str(claude_home / "SHARED.md"))
    adapter.write_text(text)
    shared = shared.replace("~/.claude/SHARED.md", str(claude_home / "SHARED.md"))
    src.write_text(shared + "\n")
begin = "<!-- BEGIN SHARED: ~/.claude/SHARED.md -->"
end = "<!-- END SHARED: ~/.claude/SHARED.md -->"
for tmp, live in [(codex, codex_home / "AGENTS.md"), (gemini, gemini_home / "GEMINI.md")]:
    if live.is_symlink():
        raise SystemExit("reconcile a linked destination before installing")
    old = live.read_text() if live.is_file() else ""
    block = f"{begin}\n{shared}\n{end}"
    if begin in old or end in old:
        if old.count(begin) != 1 or old.count(end) != 1 or old.index(begin) > old.index(end):
            raise SystemExit("invalid policy markers")
        block = old.split(begin)[0] + block + old.split(end)[1]
    elif old.strip() and old.strip() != shared:
        block += "\n\n" + old
    elif tmp == codex:
        block += "\n\n" + codex_adapter.read_text()
    tmp.write_text(block.rstrip() + "\n")
override = codex_home / "AGENTS.override.md"
# The standalone bootstrap conservatively counts every local rule.
import os
def rule_files(directory, suffixes):
    # Path.rglob can silently ignore directory access errors.
    try:
        directory.lstat()
    except FileNotFoundError:
        return

    def fail(error):
        raise error

    seen = set()
    for root, children, files in os.walk(directory, onerror=fail, followlinks=True):
        target = Path(root).resolve(strict=True)
        if target in seen:
            raise ValueError(f"duplicate rule directory or cycle: {root}")
        seen.add(target)
        children.sort()
        for name in sorted(files):
            path = Path(root) / name
            if path.suffix in suffixes:
                if not path.is_file():
                    raise ValueError(f"invalid rule file: {path}")
                yield path


claude_rules = rule_files(claude_home / "rules", {".md"})
gemini_rules = list(rule_files(gemini_home / "config/rules", {".md", ".mdc"}))
if any(p.stat().st_size >= 24000 for p in gemini_rules):
    raise SystemExit("Gemini rule exceeds the byte budget")
lines = [len(src.read_text().splitlines()) + len(text.splitlines()) - 1
         + sum(len(p.read_text().splitlines()) for p in claude_rules),
         len(codex.read_text().splitlines()), len(gemini.read_text().splitlines())
         + sum(len(p.read_text().splitlines()) for p in gemini_rules)]
if override.is_file():
    import re
    policy = override.read_text()
    owner = str(claude_home / "SHARED.md")
    display = "~/" + owner[len(str(Path.home()))+1:] if owner.startswith(str(Path.home()) + "/") else owner
    visible = re.sub(r"<!--.*?(?:-->|\Z)", "", policy, flags=re.S)
    visible = "\n".join(line for line in visible.splitlines() if not line.startswith(("    ", "\t")))
    if policy.strip() and not any(re.search(r"(?<![\w/])" + re.escape(path) + r"(?=$|[\s`),;:]|\.(?:\s|$))", visible) for path in (owner, display)):
        raise SystemExit("review the active override and add the shared owner pointer")
    if policy.strip():
        lines.append(len(policy.splitlines()))
if max(lines) >= 200 or gemini.stat().st_size >= 24000:
    raise SystemExit("startup policy exceeds the line or byte budget")
PYTHON
then
  echo "bootstrap: ERROR -- cannot stage runtime policies" >&2
  exit 1
fi

backup_and_write() {
  # Back up `$2` if it differs from the supplied `intended` file, then copy
  # `intended` over `$2` (idempotent — preserves mtime when no change).
  local intended="$1" dst="$2" ts="$3"
  if [ -L "$dst" ] || { [ -e "$dst" ] && [ ! -f "$dst" ]; }; then echo "bootstrap: ERROR -- invalid destination $dst" >&2; exit 1; fi
  if [ -f "$dst" ] && ! cmp -s "$intended" "$dst"; then
    # Abort if the backup copy fails. A failed backup would leave the
    # following `install` to overwrite the destination without a valid
    # backup, so we fail loudly instead.
    if ! cp -p "$dst" "$dst.bak.$ts"; then
      echo "bootstrap: ERROR -- failed to back up $dst -> $dst.bak.$ts; aborting" >&2
      exit 1
    fi
    echo "backed up $dst -> $dst.bak.$ts"
  fi
  if [ ! -f "$dst" ] || ! cmp -s "$intended" "$dst"; then
    local mode=0600
    if [ -f "$dst" ]; then
      mode=$(python3 -c 'import os,sys; print(format(os.stat(sys.argv[1]).st_mode & 0o777, "04o"))' "$dst") || exit 1
    fi
    if ! install -m "$mode" "$intended" "$dst"; then
      echo "bootstrap: ERROR -- install of $intended to $dst failed; aborting" >&2
      exit 1
    fi
  fi
}

for dst in "$CODEX_HOME/AGENTS.md" "$CLAUDE_HOME/SHARED.md" "$CLAUDE_HOME/CLAUDE.md" "$GEMINI_HOME/GEMINI.md"; do
  if [ -L "$dst" ] || { [ -e "$dst" ] && [ ! -f "$dst" ]; }; then
    echo "bootstrap: ERROR -- invalid destination $dst" >&2
    exit 1
  fi
done
mkdir -p "$CODEX_HOME" "$CLAUDE_HOME" "$GEMINI_HOME" "$PI_HOME" || exit 1
pi_link="$PI_HOME/AGENTS.md"
if [ -e "$pi_link" ] || [ -L "$pi_link" ]; then
  if [ ! -L "$pi_link" ] || [ "$(readlink "$pi_link")" != "$CLAUDE_HOME/SHARED.md" ]; then
    echo "bootstrap: ERROR -- reconcile existing Pi policy before installing" >&2
    exit 1
  fi
fi
backup_and_write "$codex_tmp" "$CODEX_HOME/AGENTS.md" "$ts"
backup_and_write "$shared_tmp" "$CLAUDE_HOME/SHARED.md" "$ts"
backup_and_write "$claude_tmp" "$CLAUDE_HOME/CLAUDE.md" "$ts"
backup_and_write "$gemini_tmp" "$GEMINI_HOME/GEMINI.md" "$ts"
[ -L "$pi_link" ] || ln -s "$CLAUDE_HOME/SHARED.md" "$pi_link" || exit 1
active="$CODEX_HOME/AGENTS.md"
if [ -s "$CODEX_HOME/AGENTS.override.md" ] && grep -q "[^[:space:]]" "$CODEX_HOME/AGENTS.override.md"; then active="$CODEX_HOME/AGENTS.override.md"; fi
echo "Codex policy: OK ($active; $(awk 'END {print NR}' "$active") effective lines)"

# 5. Sanity check: the SOURCE files under md_files/ must not contain
#    absolute user paths. Runtime destinations are selected from environment
#    variables, so scan the portable source files shipped in version control.
#    Fail loudly if any input is missing, unreadable, or non-regular
#    (directories, fifos, symlinks to nowhere, etc.) — no false-positive OK.
ok=1
for f in "md_files/AGENTS.shared.md" "md_files/CLAUDE.adapter.md" "md_files/CODEX.adapter.md"; do
  if [ ! -f "$f" ] || [ ! -r "$f" ]; then
    echo "portable: ERROR -- $f is missing, unreadable, or not a regular file" >&2
    ok=0
    continue
  fi
  # Capture grep's exit status BEFORE the if-test (otherwise rc is always 0 here).
  grep -nE '/Users/[A-Za-z]+|/home/[A-Za-z]+' "$f" >/dev/null 2>&1
  rc=$?
  case "$rc" in
    0) echo "portable: ERROR -- $f contains user-specific paths" >&2; ok=0 ;;
    1) : ;;                                                    # clean no-match
    *) echo "portable: ERROR -- grep failed on $f (exit $rc)" >&2; ok=0 ;;
  esac
done
[ "$ok" = "1" ] && echo "portable: OK (no /Users/<name> or /home/<name> paths in source files)"
```

### Migrating an existing installation

Back up each guide and verify its owner. For a legacy Codex-owned policy, move only shared rules into Claude’s SHARED.md. Replace the corresponding text in Codex and Gemini with the marked block shown in the bootstrap, retaining each local adapter. Set the single Claude import and verify the Pi link. Review the selected Codex override separately. For installed Cursor and OpenCode profiles, add a short on-demand reference to `~/.claude/SHARED.md` in an always-applied rule and global AGENTS.md respectively. Use the Hermes repository workflow for its SOUL.md reference. Run the /up checker before and after regeneration. Resolve remaining independent profile errors separately.

Notes on the install path:

- `backup_and_write` uses bash functions that take a path-to-intended-content
  as the first argument, so paths with embedded spaces (e.g.
  `CODEX_HOME="$HOME/codex with space"`) are handled correctly. Do not replace
  this with `set -- $pair` — that word-splits on whitespace and silently
  skips backups.
- A custom `CLAUDE_HOME` selects the shared file imported by Claude. Changing
  `CODEX_HOME` moves the generated Codex file and leaves Claude independent.
  The sync helper audits active homes. Review any custom destinations
  separately. For existing installations use the sync workflow instead of
  rerunning this fresh-machine bootstrap.
- `install`'s exit status is captured explicitly (`if ! install ...`). A
  partial write that returns nonzero would otherwise pass `[ ! -s ]` and be
  installed as the real policy via `backup_and_write`.
- `case "$rc" in 0|1|*)` correctly maps grep's three exit codes (0 = match,
  1 = no match, ≥2 = error) to the right verdict. The earlier `if grep...; then
  rc=$?` shape always captured the if-test result (0 or 1), never grep's actual
  exit ≥2.

## Editing guidance (per `AGENTS.shared.md`)

> Edit shared policy or runtime adapters — semantic signoff + behavioral gate (mandatory)
> Structural checks are necessary but not sufficient. For edits that shorten, move,
> or restructure a rule, ask whether an agent reading only the new text would still
> take the enforcement action; if unsure, do not ship. Keep high-salience autonomy
> and safety headings standalone. Before and after edits, run canaries: with an
> obviously implied next step and no blocker, does the agent proceed without
> asking, and does it cite the source before asserting a status claim?

Treat that gate as live for any edit to any file in this directory.

## Refreshing

If you copy a fresh policy file from your `~` into this directory, run the path-scan before committing — it fails the change if any user-specific path leaked in:

```bash
# Reject any missing/unreadable/non-regular input; map grep exit codes
# (0=match, 1=no-match, >=2=error) to the right verdict.
files=(md_files/AGENTS.shared.md md_files/CLAUDE.adapter.md md_files/CODEX.adapter.md)
ok=1
for f in "${files[@]}"; do
  if [ ! -f "$f" ] || [ ! -r "$f" ]; then
    echo "scan: ERROR — $f is missing, unreadable, or not a regular file" >&2
    ok=0
    continue
  fi
  grep -nE '/Users/[A-Za-z]+|/home/[A-Za-z]+|@[A-Za-z0-9.-]+\.example\.(com|org|net)' \
       "$f" >/dev/null 2>&1
  rc=$?
  case "$rc" in
    0) echo "scan: HIT — $f contains user-specific paths:" >&2
       grep -nE '/Users/[A-Za-z]+|/home/[A-Za-z]+|@[A-Za-z0-9.-]+\.example\.(com|org|net)' "$f" >&2
       ok=0 ;;
    1) : ;;  # clean
    *) echo "scan: ERROR — grep failed on $f (exit $rc)" >&2; ok=0 ;;
  esac
done
[ "$ok" = "1" ] && echo "portable: clean"
```

Sanitize any hit before commit. Common substitutions:

- `/Users/<name>/.nvm/...` → `~/.nvm/...` (or `$NVM_DIR/...`)
- `/Users/<name>/.claude/...` → `~/.claude/...`
- `/Users/<name>/.local/bin/...` → `~/.local/bin/...`
- `/Users/<name>/.config/...` → `$HOME/.config/...` or `~/.config/...`

## Maintenance

- **These are portable templates, not verbatim snapshots.** `AGENTS.shared.md`
  and `CLAUDE.adapter.md` are sanitized for cross-user use.
- **To refresh from your home directory:** copy the file, run the path-scan,
  fix any hits, then commit. Do not `cp` a home file directly into this
  directory without the scan — it will reintroduce user-specific paths.
- **Last refreshed:** 2026-10-17 from `~/.codex/AGENTS.md` (297 lines) and
  `~/.claude/CLAUDE.md` (66 lines). That refresh picked up the autonomy
  sections `A required artifact is pre-authorized`, `Standing authorization:
  documents /web-advice`, and the cmux full-buffer reading rule, none of which
  existed in the 2026-09-09 snapshot.
- **Absolute user paths (e.g. `/Users/<name>/...` or `/home/<name>/...`) in PR diffs is a regression.** Treat the path-scan
  as a pre-commit gate.
