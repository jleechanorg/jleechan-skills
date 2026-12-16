#!/usr/bin/env python3
"""Sync and validate ~/.claude/SHARED.md across Claude, Codex, Gemini, and Pi."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import unicodedata
from pathlib import Path
from markdown_it import MarkdownIt

def runtime_home(key: str, default: Path) -> Path:
    value = os.environ.get(key)
    path = Path(value).expanduser() if value else default
    if not path.is_absolute():
        raise ValueError(f"{key} must be absolute")
    return path


HOME = Path.home()
CLAUDE_HOME = runtime_home("CLAUDE_CONFIG_DIR" if os.getenv("CLAUDE_CONFIG_DIR") else "CLAUDE_HOME", HOME / ".claude")
CODEX_HOME = runtime_home("CODEX_HOME", HOME / ".codex")
ISOLATED = HOME / ".codex" / "codexa"

SHARED_PATH = CLAUDE_HOME / "SHARED.md"
CLAUDE_PATH = CLAUDE_HOME / "CLAUDE.md"
CODEX_PATH = CODEX_HOME / "AGENTS.md"
GEMINI_PATH = HOME / ".gemini" / "GEMINI.md"
PI_PATH = runtime_home("PI_CODING_AGENT_DIR", HOME / ".pi" / "agent") / "AGENTS.md"
CODEX_OVERRIDE_PATH = CODEX_HOME / "AGENTS.override.md"
CODEXA_PATH = ISOLATED / "AGENTS.md"
GEMINI_RULES_DIR = HOME / ".gemini" / "config" / "rules"
CURSOR_RULES_DIR = HOME / ".cursor" / "rules"
HERMES_DIR = runtime_home("HERMES_HOME", HOME / ".hermes") / "workspace"
OPENCODE_DIR = runtime_home("XDG_CONFIG_HOME", HOME / ".config") / "opencode"

MANAGED_OPENCODE = Path("/etc/opencode")

BEGIN_MARKER = "<!-- BEGIN SHARED: ~/.claude/SHARED.md -->"
END_MARKER = "<!-- END SHARED: ~/.claude/SHARED.md -->"
CLAUDE_INCLUDE = ("@~/.claude/SHARED.md" if CLAUDE_HOME == HOME / ".claude"
                  else "@" + str(SHARED_PATH).replace(" ", r"\ "))
MAX_LINES = 200  # Strictly < 200 lines


def count_lines(text: str) -> int:
    return len(text.splitlines())


def path_key(path: Path) -> Path:
    """Compare existing and future directory entries without conflating hard links."""
    resolved = path.resolve()
    if sys.platform == "darwin":
        # Darwin sys/unistd.h defines _PC_CASE_SENSITIVE as 11. Python omits its name.
        directory = resolved
        while not directory.is_dir() and directory != directory.parent:
            directory = directory.parent
        if os.pathconf(directory, 11) == 0:
            return Path(unicodedata.normalize("NFD", str(resolved)).casefold())
    return resolved


def project(content: str, shared: str) -> str:
    if content.count(BEGIN_MARKER) != 1 or content.count(END_MARKER) != 1:
        raise ValueError("expected exactly one pair of shared-policy markers")
    # Preserve local instructions even when they illustrate the markers (up/SKILL.md:126).
    markers = [token.content.rstrip("\n") for token in MarkdownIt("commonmark").parse(content)
               if token.type == "html_block" and token.level == 0
               and token.content.rstrip("\n") in (BEGIN_MARKER, END_MARKER)]
    if markers != [BEGIN_MARKER, END_MARKER]:
        raise ValueError("expected standalone shared-policy markers in order")
    before, rest = content.split(BEGIN_MARKER)
    return before + BEGIN_MARKER + "\n" + shared.rstrip() + "\n" + END_MARKER + rest.split(END_MARKER)[1]


def replace_guide(path: Path, expected: str, updated: str) -> None:
    # A failed or short write must never truncate a live guide.
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".up-") as directory:
        candidate = Path(directory) / "policy"
        data = updated.encode()
        if candidate.write_bytes(data) != len(data):
            raise OSError("short write while staging policy")
        candidate.chmod(path.stat().st_mode & 0o777)
        if path.is_symlink() or path.read_bytes() != expected.encode():
            raise ValueError(f"guide changed during sync: {path}")
        candidate.replace(path)


def sync() -> None:
    # Stage both projections before writing. Preserve local adapters and existing Pi files.
    if path_key(CODEX_PATH) in {path_key(CODEXA_PATH), path_key(HOME / "AGENTS.md")}:
        raise ValueError("cannot sync full policy into the isolated profile or home root")
    if not SHARED_PATH.is_file():
        raise ValueError(f"expected regular file: {SHARED_PATH}")
    shared = SHARED_PATH.read_bytes().decode("utf-8")
    staged = {}
    originals = {}
    for path in (CODEX_PATH, GEMINI_PATH):
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"expected regular file: {path}")
        original = path.read_bytes().decode("utf-8")
        updated = project(original, shared)
        if updated != original:
            staged[path] = updated
            originals[path] = original
    # Validate aggregate startup totals with proposed bytes before touching either runtime.
    report = collect_report(staged)
    if report["errors"]:
        raise ValueError("preflight: " + " | ".join(report["errors"]))
    written = []
    try:
        for path, updated in staged.items():
            replace_guide(path, originals[path], updated)
            written.append(path)
        if not PI_PATH.is_symlink():
            PI_PATH.parent.mkdir(parents=True, exist_ok=True)
            PI_PATH.symlink_to(SHARED_PATH)
    except (OSError, ValueError):
        for path in written:
            if path.read_bytes() == staged[path].encode():
                replace_guide(path, staged[path], originals[path])
        raise


def _display_path(path: Path) -> str:
    try:
        return "~/" + path.relative_to(HOME).as_posix()
    except ValueError:
        return path.name


def _file_entry(path: Path, text: str) -> dict:
    return {"path": _display_path(path), "lines": count_lines(text),
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}


def _surface(name: str, files: list[tuple[Path, str]], configured: bool = True) -> dict:
    entries = [_file_entry(path, text) for path, text in files]
    total = sum(entry["lines"] for entry in entries)
    return {"name": name, "configured": configured, "files": entries,
            "effective_lines": total, "max_lines_exclusive": MAX_LINES,
            "within_budget": total < MAX_LINES}


def rule_files(directory, suffixes, projections=()):
    # Path.rglob can silently ignore directory access errors.
    try:
        directory.lstat()
    except FileNotFoundError:
        return

    def fail(error):
        raise error

    seen = set()
    for root, children, files in os.walk(directory, onerror=fail, followlinks=True):
        target = path_key(Path(root))
        # A linked subtree can expose new guides that are absent from files.
        if any(path.is_relative_to(target) for path in projections):
            raise ValueError(f"proposed guide overlaps a rule directory: {root}")
        if target in seen:
            raise ValueError(f"duplicate rule directory or cycle: {root}")
        seen.add(target)
        children.sort()
        for name in sorted(files):
            path = Path(root) / name
            if path.is_symlink() and not path.exists():
                raise ValueError(f"unresolved rule link: {path}")
            if path.suffix in suffixes:
                if not path.is_file():
                    raise ValueError(f"invalid rule file: {path}")
                yield path


def _always_on_markdown(paths, key: str, value: str, proposed) -> list[tuple[Path, str]]:
    result = []
    for path in paths:
        text = proposed(path)
        if key == "trigger" and len(text.encode()) >= 24000 and not text.startswith("---"):
            raise ValueError(f"Gemini rule reaches byte cap: {_display_path(path)}")
        if not text.startswith("---"):
            continue
        parts = re.split(r"(?m)^---[ \t]*\r?$", text, maxsplit=2)
        if len(parts) != 3:
            raise ValueError(f"incomplete frontmatter: {_display_path(path)}")
        try:
            import yaml
            fields = yaml.safe_load(parts[1]) or {}
        except ImportError as exc:
            raise ValueError("install PyYAML to audit rule frontmatter") from exc
        except yaml.YAMLError as exc:
            raise ValueError(f"invalid rule metadata: {_display_path(path)}") from exc
        if str(fields.get(key)).lower() == value:
            result.append((path, text))
        elif key == "trigger" and len(text.encode()) >= 24000:
            raise ValueError(f"Gemini rule reaches byte cap: {_display_path(path)}")
    return result


def inline_tokens(text: str, parser=None):
    # Keep source indices for the single line replaced during Claude expansion.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # A pair of Markdown horizontal rules is not necessarily frontmatter.
    front = re.match(r"---[ \t]*\n(.*?)^---[ \t]*(?=\n|$)", text, re.M | re.S)
    if front:
        import yaml
        try:
            metadata = yaml.safe_load(front[1])
        except yaml.YAMLError:
            metadata = None
        if isinstance(metadata, dict):
            text = "\n" * front[0].count("\n") + text[front.end():]
    for token in (parser or MarkdownIt("commonmark")).parse(text):
        if token.type != "inline" or not token.map:
            continue
        yield token


def active_imports(text: str) -> dict[int, str]:
    # Record source positions while parsing. Inline code can consume several
    # physical lines without emitting any break tokens.
    def mark_import(state, silent):
        pos = state.pos
        if (silent or state.src[pos] != "@" or pos + 1 >= state.posMax
                or state.src[pos + 1].isspace() or (pos and not state.src[pos - 1].isspace())):
            return False
        marker = state.push("policy_import", "", 0)
        marker.meta["line"] = state.src.count("\n", 0, pos)
        state.pos += 1
        return True

    parser = MarkdownIt("commonmark")
    parser.inline.ruler.before("text", "policy_import", mark_import)
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    imports = {}
    for token in inline_tokens(text, parser):
        for child in token.children:
            if child.type == "policy_import":
                index = token.map[0] + child.meta["line"]
                imports[index] = lines[index].strip()
    return imports


def has_pointer(text: str) -> bool:
    from urllib.parse import unquote

    paths = {str(SHARED_PATH)}
    if SHARED_PATH.is_relative_to(HOME):
        paths.add("~/" + SHARED_PATH.relative_to(HOME).as_posix())
    # Punctuation may terminate prose, but is literal in a link or code span.
    names = "|".join(map(re.escape, paths))
    pointer = re.compile(r"(?:^|[\s(])(?:" + names + r")\)?[.,;:]?(?=\s|$)")
    for token in inline_tokens(text):
        # Match the visible run once. Formatting and comments cannot end a filename.
        visible = []
        label = False
        for child in token.children:
            if child.type == "link_open":
                if unquote(child.attrGet("href") or "") in paths:
                    return True
                visible.append("X")  # Non-owner link, including its label.
                label = True
            elif child.type == "link_close":
                label = False
            elif not label and child.type == "code_inline":
                visible.append(child.content if child.content in paths else "X")
            elif not label and child.type == "text":
                visible.append(child.content)
            elif child.type in ("softbreak", "hardbreak"):
                visible.append(" ")
        if pointer.search("".join(visible)):
            return True
    return False


def check_limits(surfaces: list, errors: list) -> None:
    for surface in surfaces:
        if not surface["within_budget"]:
            errors.append(f"{surface['name']} startup Markdown is {surface['effective_lines']} lines; max is {MAX_LINES - 1}")


def collect_report(staged: dict[Path, str] | None = None) -> dict:
    errors: list[str] = []
    surfaces: list[dict] = []

    projections = {path_key(p): text for p, text in (staged or {}).items()}

    def projected(path):
        return projections.get(path_key(path)) if projections else None

    def available(path):
        return path.is_file() or projected(path) is not None

    def proposed(path):
        text = projected(path)
        return text if text is not None else path.read_bytes().decode("utf-8")

    def required(path: Path, runtime: str) -> str | None:
        try:
            text = proposed(path) if available(path) else None
        except (OSError, UnicodeError):
            text = None
        if text is None:
            errors.append(f"{runtime} startup file missing or unreadable: {_display_path(path)}")
        return text

    shared = required(SHARED_PATH, "shared")
    new_pi = staged is not None and not PI_PATH.exists() and not PI_PATH.is_symlink()
    if new_pi and shared:
        projections[path_key(PI_PATH)] = shared
    created = {parent for path in projections for parent in path.parents if not parent.is_dir()}

    # Validate targets before overwriting guides (global AGENTS.md:46, md_files/README.md:136).
    for path in created.intersection(projections):
        errors.append(f"{_display_path(path)} is both a policy file and a runtime directory")

    def directory_exists(path):
        return path.is_dir() or path_key(path) in created

    def exists(path):
        return path.exists() or path_key(path) in created or path_key(path) in projections

    # A new guide inside a rule tree would be discovered only after installation.
    # Keep every proposed output separate from automatic rule discovery.
    for directory in (CLAUDE_PATH.parent / "rules", GEMINI_RULES_DIR, CURSOR_RULES_DIR):
        root = path_key(directory)
        for destination in projections:
            if destination.is_relative_to(root):
                errors.append(f"{_display_path(destination)} overlaps a runtime rules directory")

    if not shared or not shared.strip() or BEGIN_MARKER in shared or END_MARKER in shared:
        errors.append("expected a readable, nonempty, unmarked shared source")

    claude = required(CLAUDE_PATH, "Claude")
    if claude is not None and shared is not None:
        imports = active_imports(claude)
        includes = [i for i, line in imports.items() if line == CLAUDE_INCLUDE]
        if len(includes) != 1:
            errors.append("Claude adapter must import ~/.claude/SHARED.md exactly once")
        if "@~/.codex/AGENTS.md" in claude:
            errors.append("Claude adapter references the former Codex policy owner")
        adapter = "".join(line for i, line in enumerate(claude.splitlines(keepends=True)) if i not in includes)
        layers = [(SHARED_PATH, shared), (CLAUDE_PATH, adapter)]
        # Count all user rules conservatively, including path-scoped rules.
        for path in rule_files(CLAUDE_PATH.parent / "rules", {".md"}, projections):
            layers.append((path, proposed(path)))
        for path, text in layers:
            # Removing the include can turn later separators into YAML frontmatter.
            extra = imports.keys() - set(includes) if path == CLAUDE_PATH else active_imports(text)
            if extra:
                errors.append(f"additional Claude import unverified in {_display_path(path)}")
        surfaces.append(_surface("Claude", layers))

    def projection(path: Path, name: str) -> str | None:
        text = required(path, name)
        if text is not None and shared is not None:
            try:
                if project(text, shared) != text:
                    errors.append(f"{name} shared block differs from SHARED.md")
            except ValueError as exc:
                errors.append(f"{name}: {exc}")
            if count_lines(text) >= MAX_LINES:
                errors.append(f"{name} generated file exceeds the line budget")
        return text

    generated = projection(CODEX_PATH, "Codex")
    override_present = exists(CODEX_OVERRIDE_PATH) or CODEX_OVERRIDE_PATH.is_symlink()
    override = required(CODEX_OVERRIDE_PATH, "Main Codex") if override_present else None
    active = bool(override and override.strip())
    codex = override if active else generated
    if codex is not None:
        surfaces.append(_surface("Main Codex", [(CODEX_OVERRIDE_PATH if active else CODEX_PATH, codex)]))
        if active and not has_pointer(codex):
            errors.append("Main Codex override lacks the shared policy pointer")

    codexa = required(CODEXA_PATH, "codexa") if directory_exists(CODEXA_PATH.parent) or available(CODEXA_PATH) else None
    if codexa is not None:
        codexa = codexa.replace("\r\n", "\n").replace("\r", "\n")
        surfaces.append(_surface("codexa", [(CODEXA_PATH, codexa)]))
        # The documented clean benchmark setup installs an intentionally empty
        # guide alongside a link to the regular config. Never write to either.
        config_link = CODEXA_PATH.with_name("config.toml")
        clean = (codexa == "" and config_link.is_symlink() and config_link.is_file()
                 and path_key(config_link) == path_key(HOME / ".codex/config.toml"))
        # Compare to a separate reviewed source, never to a changing full policy.
        template = Path(__file__).resolve().parents[1] / "references/codexa.md"
        minimal = bool(codexa.strip()) and codexa == template.read_text(encoding="utf-8")
        override_path = CODEXA_PATH.with_name("AGENTS.override.md")
        if (CODEXA_PATH.is_symlink() or exists(override_path) or override_path.is_symlink()
                or path_key(CODEXA_PATH) == path_key(CODEX_PATH) or codexa == codex
                or not (minimal or clean)):
            errors.append("isolated codexa profile differs from the reviewed minimal guide or blank benchmark")

    gemini = projection(GEMINI_PATH, "Gemini")
    gemini_files = [(GEMINI_PATH, gemini)] if gemini is not None else []
    gemini_rules = rule_files(GEMINI_RULES_DIR, {".md", ".mdc"}, projections)
    gemini_files.extend(_always_on_markdown(gemini_rules, "trigger", "always_on", proposed))
    for path, text in gemini_files:
        if active_imports(text):
            errors.append(f"additional Gemini import unverified in {_display_path(path)}")
        if len(text.encode()) >= 24_000:
            errors.append(f"{_display_path(path)} reaches the Gemini byte cap")
    if gemini_files:
        surfaces.append(_surface("Gemini and AGY", gemini_files))

    if new_pi and path_key(PI_PATH) in {path_key(HOME / "AGENTS.md"), path_key(CODEXA_PATH)}:
        errors.append("Pi guide would replace the home or isolated policy")
    if new_pi or (PI_PATH.is_symlink() and PI_PATH.is_file()
                  and path_key(PI_PATH) == path_key(SHARED_PATH)):
        if shared is not None:
            surfaces.append(_surface("Pi", [(SHARED_PATH, shared)]))
    else:
        pi = required(PI_PATH, "Pi")
        if pi is not None:
            surfaces.append(_surface("Pi", [(PI_PATH, pi)]))
        errors.append("Pi AGENTS.md must point directly to canonical SHARED.md")

    for name in ("AGENTS.md", "AGENTS.override.md", "agents.md"):
        if available(HOME / name):
            errors.append(f"home-level {name} is an ambient startup policy; reconcile it with the runtime owner")

    # Validate all consumers of proposed bytes, including symlink aliases.
    # Unrelated optional installations are still audited by the final check.
    def affected(paths, directories):
        return (staged is None or any(path_key(p) in created for p in directories)
                or any(projected(p) is not None for p in paths))

    cursor_rules = list(rule_files(CURSOR_RULES_DIR, {".mdc"}, projections))
    cursor_files = _always_on_markdown(cursor_rules, "alwaysApply", "true", proposed)
    cursor_dirs = (CURSOR_RULES_DIR, CURSOR_RULES_DIR.parent)
    if any(map(directory_exists, cursor_dirs)) and affected(cursor_rules, cursor_dirs):
        surfaces.append(_surface("Cursor", cursor_files))
        if not any(path == CURSOR_RULES_DIR / "env-preferences.mdc" and has_pointer(text) for path, text in cursor_files):
            errors.append("Cursor always-apply rules lack an on-demand SHARED.md pointer")

    # Hermes startup reads AGENTS, SOUL, and USER; detailed common rules stay on demand.
    soul = HERMES_DIR.parent / "SOUL.md"
    hermes_dirs = (HERMES_DIR.parent, HERMES_DIR)
    guide_names = ("AGENTS.override.md", "AGENTS.md", "agents.md")
    hermes_inputs = [soul, HERMES_DIR / "SOUL.md", HERMES_DIR / "USER.md"]
    hermes_inputs.extend(directory / name for directory in hermes_dirs for name in guide_names)
    if directory_exists(HERMES_DIR.parent) and affected(hermes_inputs, hermes_dirs):
        paths = [soul]
        # Discovery uses the first nonempty guide per directory, even for linked copies.
        for directory in hermes_dirs:
            for name in guide_names:
                guide = directory / name
                if available(guide) and (required(guide, "Hermes") or "").strip():
                    paths.append(guide)
                    break
            else:
                if directory == HERMES_DIR and directory_exists(directory):
                    errors.append("Hermes workspace guide missing or empty")
        if directory_exists(HERMES_DIR):
            paths.append(HERMES_DIR / "USER.md")
            workspace_soul = HERMES_DIR / "SOUL.md"
            if path_key(workspace_soul) != path_key(soul):
                paths.append(workspace_soul)
        hermes_files = [(p, text) for p in paths if (text := required(p, "Hermes")) is not None]
        surfaces.append(_surface("Hermes", hermes_files))
        if not any(p == soul and has_pointer(text) for p, text in hermes_files):
            errors.append("Hermes identity lacks an on-demand SHARED.md pointer")

    opencode_paths = []
    # Unresolved instructions can reference any projection, even during preflight.
    roots = (OPENCODE_DIR, HOME / ".opencode", MANAGED_OPENCODE)
    configs = [root / name for root in roots for name in ("opencode.json", "opencode.jsonc", "config.json")]
    if any(os.getenv(key) for key in ("OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG_CONTENT")):
        errors.append("OpenCode custom configuration requires manual verification")
    for opencode_config in configs:
        if not available(opencode_config):
            if exists(opencode_config) or opencode_config.is_symlink():
                errors.append("OpenCode configuration must be a readable file")
            continue
        try:
            config = json.loads(proposed(opencode_config))
        except (OSError, UnicodeError, json.JSONDecodeError):
            errors.append("OpenCode config is unreadable JSON")
            continue
        if not isinstance(config, dict):
            errors.append("OpenCode config must be an object")
            continue
        configured = config.get("instructions", [])
        if isinstance(configured, str):
            configured = [configured]
        if not isinstance(configured, list):
            errors.append("invalid OpenCode instruction list")
            continue
        for item in configured:
            if not isinstance(item, str):
                errors.append("OpenCode instruction entry has an unsupported type")
                continue
            candidate = HOME / item[2:] if item.startswith("~/") else Path(item)
            # Apply the same link policy to the Pi symlink sync is about to create.
            link = candidate.is_symlink() or (new_pi and path_key(candidate) == path_key(PI_PATH))
            if not candidate.is_absolute() or candidate.name != "AGENTS.md" or link:
                errors.append("OpenCode instruction source is unverified; only absolute AGENTS.md files are audited")
                continue
            try:
                candidate.resolve().relative_to(HOME.resolve())
            except (OSError, ValueError):
                errors.append("OpenCode instruction source outside HOME is unverified and was not read")
                continue
            if not available(candidate):
                errors.append("configured OpenCode instruction file missing")
            else:
                opencode_paths.append(candidate)
    local_agent = OPENCODE_DIR / "AGENTS.md"
    if available(local_agent):
        opencode_paths.append(local_agent)
    opencode_paths = list(dict.fromkeys(opencode_paths))
    inputs = configs + opencode_paths
    if not available(local_agent):
        inputs.append(CLAUDE_PATH)
    installed = any(map(exists, configs)) or available(local_agent) or any(map(directory_exists, roots[:2]))
    if installed and affected(inputs, roots[:2]):
        if not available(local_agent):
            errors.append("OpenCode global AGENTS.md missing; Claude fallback requires review")
            if available(CLAUDE_PATH):
                opencode_paths.append(CLAUDE_PATH)
        opencode_files = [(p, text) for p in opencode_paths if (text := required(p, "OpenCode")) is not None]
        surfaces.append(_surface("OpenCode", opencode_files, configured=bool(opencode_files)))
        if not opencode_files:
            errors.append("OpenCode is installed but no global startup instructions are configured")
        elif not any(path == local_agent and has_pointer(text) for path, text in opencode_files):
            errors.append("OpenCode startup instructions lack an on-demand SHARED.md pointer")

    check_limits(surfaces, errors)
    if staged is not None:
        return {"errors": errors}

    common_codex = shared
    if active:
        # Only a top-level section separates shared policy from the host adapter.
        common_codex = override.replace("\r\n", "\n").replace("\r", "\n")
        lines = common_codex.split("\n")
        for token in MarkdownIt("commonmark").parse(common_codex):
            if token.type == "heading_open" and token.level == 0 and token.tag == "h2":
                index = token.map[0]
                if lines[index] == "## Codex-only runtime configuration and delegation":
                    common_codex = "".join(line + "\n" for line in lines[:index])
                    break
    return {
        "schema": 1,
        "shared_policy": {"lines": count_lines(shared) if shared is not None else None,
                          "sha256": hashlib.sha256(shared.encode()).hexdigest() if shared is not None else None},
        "codexa_policy": {"sha256": hashlib.sha256(codexa.encode()).hexdigest() if codexa is not None else None},
        "main_codex": {
            "override_active": active,
            "common_prefix_sha256": hashlib.sha256(common_codex.encode()).hexdigest() if common_codex is not None else None,
        },
        "surfaces": surfaces, "errors": sorted(set(errors)), "ok": not errors,
    }


def compare_reports(local: dict, peer: dict) -> list[str]:
    errors = []
    if not isinstance(peer, dict) or peer.get("schema") != 1 or not isinstance(peer.get("surfaces"), list):
        return ["peer report has unsupported schema"]
    if peer.get("ok") is not True or not isinstance(peer.get("errors"), list):
        errors.append("peer audit did not report success")
    for key in ("shared_policy", "codexa_policy"):
        if local.get(key, {}).get("sha256") != peer.get(key, {}).get("sha256"):
            errors.append(f"host drift: {key} differs")
    if local.get("main_codex", {}).get("override_active") != peer.get("main_codex", {}).get("override_active"):
        errors.append("host drift: Main Codex override presence differs")
    if local.get("main_codex", {}).get("common_prefix_sha256") != peer.get("main_codex", {}).get("common_prefix_sha256"):
        errors.append("host drift: Main Codex common policy prefix differs")
    left = {item["name"]: item for item in local.get("surfaces", [])}
    right = {item["name"]: item for item in peer.get("surfaces", [])}
    for name in sorted(set(left) | set(right)):
        if name not in left or name not in right:
            errors.append(f"host drift: {name} configured on one host only")
        elif left[name].get("configured") != right[name].get("configured"):
            errors.append(f"host drift: {name} configured state differs")
        elif left[name].get("within_budget") != right[name].get("within_budget"):
            errors.append(f"host drift: {name} budget state differs")
    errors.extend(f"local: {error}" for error in local.get("errors", []))
    errors.extend(f"peer: {error}" for error in peer.get("errors", []))
    return sorted(set(errors))


def run_check(json_output: bool = False, compare: Path | None = None) -> int:
    report = collect_report()
    if compare is not None:
        try:
            peer = json.loads(compare.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            print(f"FAIL: cannot read peer report: {error}", file=sys.stderr)
            return 1
        errors = compare_reports(report, peer)
        report["comparison"] = {"ok": not errors, "errors": errors}
        if errors:
            report["errors"] = sorted(set(report["errors"] + errors))
            report["ok"] = False
    if json_output:
        print(json.dumps(report, sort_keys=True, indent=2))
    else:
        for surface in report["surfaces"]:
            state = "OK" if surface["within_budget"] else "OVER"
            print(f"{state:4} {surface['name']}: {surface['effective_lines']} / <{MAX_LINES} lines")
            for item in surface["files"]:
                print(f"      {item['lines']:3} {item['path']}")
        for error in report["errors"]:
            print(f"FAIL: {error}", file=sys.stderr)
        if report["ok"]:
            print(f"OK: all detected startup surfaces are below {MAX_LINES} lines")
    return 0 if report["ok"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify sync and <200-line budget without modifying files.",
    )
    parser.add_argument("--json", action="store_true", help="Emit the deterministic audit report.")
    parser.add_argument("--compare", type=Path, help="Compare with another host's --check --json report.")
    args = parser.parse_args()

    if not args.check and (args.json or args.compare):
        parser.error("--json and --compare require --check")
    try:
        if not args.check:
            sync()
        return run_check(args.json, args.compare)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
