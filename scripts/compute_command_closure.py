import argparse
import json
import re
import sys
from collections.abc import Iterable
from pathlib import Path

SLASH_TOKEN_RE = re.compile(
    r"(?<![\w/])/((?:extended-library:)?[A-Za-z][A-Za-z0-9_-]*)(?![\w/])"
)
FILE_EXT_RE = re.compile(
    r"\.(sh|md|py|json|jsonl|ya?ml|dot|txt|log|toml|ts|js|html|png|mp4)\b"
)
SKILL_REF_RE = re.compile(r"skills/([A-Za-z0-9_-]+)/SKILL\.md")

NON_COMMAND_TOKENS: dict[str, str] = {
    "tmp": "filesystem path prefix (/tmp/<project-slug>/...), not a command",
    "rate-limit-options": "Claude Code built-in TUI modal, not a repo command",
    "STATE": "mid-path segment from `/tmp/.../STATE.md`, not a command",
    "workflows": "Claude Code built-in Workflow-tool run viewer UI surface, not a repo command file",
    "code": "path fragment from `.../code-quality/`, not a command",
    "config": "path fragment from `~/.claude/teams/session-*/config.json`, not a command",
    "no": "prose false-positive from 'main/no branch', not a command",
    "install": "path fragment of `./install.sh`, not a delegation",
    "reviewer": "slash used as or-separator in `reviewer/subagent` or path segment, not a delegation",
    "pipeline": "Workflow-tool API notation `agent()/parallel()/pipeline()`, not a command",
}


def _get_containing_word(text: str, start: int, end: int) -> str:
    w_start = start
    while w_start > 0 and not text[w_start - 1].isspace():
        w_start -= 1
    w_end = end
    while w_end < len(text) and not text[w_end].isspace():
        w_end += 1
    return text[w_start:w_end]


def extract_references_from_text(text: str) -> set[str]:
    candidates: set[str] = set()

    for match in SLASH_TOKEN_RE.finditer(text):
        word = _get_containing_word(text, match.start(), match.end())

        # R1: word contains a file extension
        # -> e.g. `./install.sh` in a prerequisite line yields phantom /install
        if FILE_EXT_RE.search(word):
            continue

        # R2: word contains 2 or more "/" characters (path or URL, not a command)
        # -> e.g. `evidence/<run-id>/reviewer/` yields phantom /reviewer
        if word.count("/") >= 2:
            continue

        # R3: word contains "~/" (home-directory path)
        # -> real case: .claude/commands/zfclevel.md:14 `~/roadmap` yields phantom /roadmap
        if "~/" in word:
            continue

        # R4: word contains "./" or "../" (relative path)
        # -> catches extensionless relative paths (same family as R1)
        if "./" in word or "../" in word:
            continue

        candidates.add(match.group(1))

    # Anchored non-slash reference form: skills/<name>/SKILL.md
    for match in SKILL_REF_RE.finditer(text):
        candidates.add(match.group(1))

    return candidates


def compute_closure(repo_root: Path, seeds: Iterable[str]) -> dict:
    seed_list = list(seeds)
    commands_dir = Path(repo_root) / ".claude" / "commands"
    # Build a case-exact index of real command names from directory listing.
    # macOS filesystem is case-insensitive, so path.is_file() returns True for
    # uppercase phantom tokens like EXECUTE.md when execute.md exists. A set-membership
    # check against actual directory entries prevents case-insensitive macOS vs
    # case-sensitive Linux CI divergences.
    available_commands: set[str] = (
        {p.stem for p in commands_dir.glob("*.md")} if commands_dir.is_dir() else set()
    )
    extended_dir = commands_dir / "extended-library"
    if extended_dir.is_dir():
        available_commands.update(
            f"extended-library:{path.stem}" for path in extended_dir.glob("*.md")
        )

    def command_file(name: str) -> Path:
        if name.startswith("extended-library:"):
            return extended_dir / f"{name.split(':', 1)[1]}.md"
        return commands_dir / f"{name}.md"

    closure: set[str] = set()
    frontier: set[str] = set()
    rejected: dict[str, str] = {}
    edges: dict[str, list[str]] = {}

    for s in seed_list:
        if s in available_commands:
            closure.add(s)
            frontier.add(s)
        else:
            rejected[s] = f"no .claude/commands/{s}.md in this repo"

    iterations = 0
    while frontier:
        iterations += 1
        next_frontier: set[str] = set()

        for cmd in sorted(frontier):
            cmd_file = command_file(cmd)
            if not cmd_file.is_file():
                continue

            text = cmd_file.read_text(encoding="utf-8")
            raw_candidates = extract_references_from_text(text)

            kept: set[str] = set()
            for cand in sorted(raw_candidates):
                if cand in NON_COMMAND_TOKENS:
                    rejected[cand] = NON_COMMAND_TOKENS[cand]
                elif cand in available_commands:
                    kept.add(cand)
                else:
                    rejected[cand] = f"no .claude/commands/{cand}.md in this repo"

            edges[cmd] = sorted(kept)
            for ref in kept:
                if ref not in closure:
                    closure.add(ref)
                    next_frontier.add(ref)

        frontier = next_frontier

    return {
        "seeds": sorted(set(seed_list)),
        "closure": sorted(closure),
        "closure_size": len(closure),
        "edges": {k: edges.get(k, []) for k in sorted(closure)},
        "rejected": {k: rejected[k] for k in sorted(rejected)},
        "iterations": iterations,
    }


def closure_to_json(result: dict) -> str:
    return json.dumps(result, indent=2, sort_keys=True)


def _load_seed_snapshot(path: Path) -> list[str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Cannot read seed snapshot {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("Seed snapshot must be a JSON object")
    fields = ("union",) if "union" in data else ("top20_human", "top20_agent")
    seeds: list[str] = []
    for field in fields:
        values = data.get(field, [])
        if not isinstance(values, list) or not all(
            isinstance(value, str) and value.strip() for value in values
        ):
            raise ValueError(f"Seed snapshot {field} must be a list of nonblank command names")
        seeds.extend(values)
    return list(dict.fromkeys(seeds))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compute fixed-point command dependency closure."
    )
    parser.add_argument(
        "--seed",
        nargs="+",
        metavar="NAME",
        help="Explicit seed command names.",
    )
    parser.add_argument(
        "--seed-from",
        type=str,
        metavar="PATH",
        help="Path to snapshot JSON produced by rank_commands_repo_scoped.py",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Output full closure as deterministic JSON.",
    )
    args = parser.parse_args()

    if not args.seed and not args.seed_from:
        parser.error("Must provide either --seed or --seed-from.")

    seeds: list[str] = []
    if args.seed:
        seeds.extend(args.seed)
    if args.seed_from:
        try:
            seeds.extend(_load_seed_snapshot(Path(args.seed_from)))
        except ValueError as exc:
            parser.error(str(exc))

    repo_root = Path(__file__).resolve().parent.parent
    result = compute_closure(repo_root, seeds)

    if args.json_output:
        print(closure_to_json(result))
    else:
        print(f"Seeds: {len(result['seeds'])}")
        print(f"Closure size: {result['closure_size']}")
        print(f"Iterations: {result['iterations']}")
        print("Closure:")
        for name in result["closure"]:
            print(f"  /{name}")


if __name__ == "__main__":
    main()
