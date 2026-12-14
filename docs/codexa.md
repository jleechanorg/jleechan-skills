# `codexa` — Clean Codex CLI Launcher

`codexa` launches Codex CLI with project/user `AGENTS.md`, discovered/bundled skills, plugins, memories, hooks, and apps stripped out, while reusing your existing `~/.codex` account authentication, `config.toml`, and session history (any custom `developer_instructions` or model settings in `config.toml` remain inherited unless cleared).

It is the Codex counterpart to [`claudea`](../.claude/scripts/claudea.sh) and pairs with the [`/codexa-bench`](../.claude/skills/codexa-bench/SKILL.md) skill for comparing clean vs. customized runs.

## Prerequisites

- `codex` CLI installed and signed in (`codex login`, creating `~/.codex/auth.json` and `~/.codex/config.toml`).
- `python3` available on `PATH`.
- Bash or Zsh shell.

## 1. One-time `~/.codex/codexa` setup

Create a dedicated `CODEX_HOME` directory at `~/.codex/codexa` that symlinks your regular account/config/history files from `~/.codex` and places an empty `AGENTS.md` in its place (re-running replaces existing entries inside `~/.codex/codexa/`):

```bash
(
  [ ! -L "$HOME/.codex/codexa" ] || exit 1
  for item in AGENTS.md AGENTS.override.md accounts archived_sessions auth.json auth.json.lock auth.lock config.toml history.jsonl session_index.jsonl sessions; do
    dst="$HOME/.codex/codexa/$item"
    { [ -L "$dst" ] || [ ! -d "$dst" ]; } || exit 1
  done
  mkdir -p "$HOME/.codex/codexa" "$HOME/.codex/sessions" "$HOME/.codex/archived_sessions" || exit 1
  rm -f "$HOME/.codex/codexa/AGENTS.md" "$HOME/.codex/codexa/AGENTS.override.md" || exit 1
  : > "$HOME/.codex/codexa/AGENTS.md" || exit 1
  for item in accounts archived_sessions auth.json auth.json.lock auth.lock config.toml history.jsonl session_index.jsonl sessions; do
    ln -sfn "../$item" "$HOME/.codex/codexa/$item" || exit 1
  done
)
```

## 2. Add `codexa`, `codexr`, `codex_raw`, and `codexac` to your shell rc

Add the following to `~/.bashrc` or `~/.zshrc`, then reload your shell (`source ~/.bashrc` or `source ~/.zshrc`). `codexa`, `codexr`, and `codex_raw` all run the same clean launcher:

```bash
# The codexa home links the regular account and config but has an empty AGENTS.md.
unalias codexa 2>/dev/null || true
codexa() {
  local -x CODEX_HOME="$HOME/.codex/codexa"
  local -x CODEX_SQLITE_HOME="$HOME/.codex"
  local disabled_skills
  disabled_skills=$(python3 -I - "$@" <<'PY'
import json
import os
import sys
from pathlib import Path

cwd = Path.cwd()
args = sys.argv[1:]
i = 0
while i < len(args):
    arg = args[i]
    if arg == "--":
        break
    if arg in ("-C", "--cd") and i + 1 < len(args):
        cwd = Path(args[i + 1]).resolve()
        i += 2
        continue
    if arg.startswith("-C") and len(arg) > 2:
        cwd = Path(arg[3:] if arg.startswith("-C=") else arg[2:]).resolve()
    elif arg.startswith("--cd="):
        cwd = Path(arg.split("=", 1)[1]).resolve()
    i += 1
home = Path.home()
codex_home = Path(os.environ.get("CODEX_HOME") or home / ".codex").expanduser()
# Trusted projects can expose skills through both directory layouts.
roots = {parent / layout for parent in (cwd, *cwd.parents)
         for layout in (".agents/skills", ".codex/skills")}
roots.add(home / ".agents/skills")
roots.update((codex_home / "skills", Path("/etc/codex/skills")))
# Codex identifies linked skills by their resolved SKILL.md path.
paths = set()
seen = set()
for root in roots:
    for directory, children, files in os.walk(root, followlinks=True):
        directory = Path(directory).resolve()
        if directory in seen:
            children.clear()
            continue
        seen.add(directory)
        if "SKILL.md" in files:
            paths.add(str((directory / "SKILL.md").resolve()))
            children.clear()
print("[" + ",".join("{path=" + json.dumps(path, ensure_ascii=False).replace("\x7f", "\\u007f") + ",enabled=false}" for path in sorted(paths)) + "]")
PY
  ) || return 1
  command codex --no-daemon --yolo -c model=gpt-6.3-astra -c model_reasoning_effort=medium \
    -c project_doc_max_bytes=0 -c skills.bundled.enabled=false \
    -c skills.include_instructions=false -c 'skills.max_context_tokens=1' \
    -c "skills.config=$disabled_skills" \
    --enable skip_host_skill_discovery --disable skill_search \
    --disable plugins --disable remote_plugin --disable memories \
    --disable external_agent_memory_import --disable chronicle --disable hooks --disable apps "$@"
}
alias codexr='codexa'
alias codex_raw='codexa'
alias codexac='codexa resume --last'
```

## 3. Verify and test

Check that the wrapper resolves and runs cleanly:

```sh
codexa --version
codexa exec --ephemeral -C "$PWD" "Reply with OK."
```

You can override the default model or reasoning effort per invocation by passing trailing flags:

```sh
codexa -m gpt-6.2-sol -c model_reasoning_effort=high exec --ephemeral -C "$PWD" "Reply with OK."
```

To compare `codexa` against normal `codex` on real tasks, use the [`/codexa-bench`](../.claude/skills/codexa-bench/SKILL.md) skill.

## Notes and caveats

- **Permission and sandbox bypass:** `codexa` passes `--yolo`, which bypasses approval prompts and disables sandbox protection. Run it only within authorized workspaces and task scope.
- **Shared profile config and history:** `codexa` links your normal `~/.codex` auth, `config.toml`, and session history. Any custom `developer_instructions` or model settings in `config.toml` remain inherited unless overridden or cleared. `codexac` resumes your most recent session, which may be from a non-clean `codex` run — use fresh sessions or `codexa exec --ephemeral` when benchmarking isolation.
- **CLI version compatibility:** Flags such as `--no-daemon`, `skip_host_skill_discovery`, `skills.config`, and `--disable` features depend on your installed `codex` CLI version. Run `codex --help` if an older CLI rejects a flag.
- **Bypasses shell wrappers:** `command codex` calls the external `codex` executable directly rather than any custom `codex` shell function or alias.
- **Large skill trees:** `skills.config` is passed as a single `-c` argument; very large discovered skill trees can hit OS per-argument length limits (for example Linux `MAX_ARG_STRLEN`).
