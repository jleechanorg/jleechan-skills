"""Offline contract for top-level versus recursive command validation."""

from scripts.validate_thin_commands import validate_commands


def test_default_scope_does_not_require_nested_dispatchers(tmp_path):
    commands = tmp_path / "commands"
    nested = commands / "nested"
    nested.mkdir(parents=True)
    skill = tmp_path / "skills" / "fixture" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("fixture", encoding="utf-8")
    valid = "---\ndescription: fixture\n---\nRead ~/.claude/skills/fixture/SKILL.md $ARGUMENTS\n"
    (commands / "top.md").write_text(valid, encoding="utf-8")
    (nested / "bad.md").write_text(valid.replace("/fixture/", "/missing/"), encoding="utf-8")
    top = validate_commands(commands, skill.parent.parent)
    assert (top.command_count, top.dispatcher_count, top.errors) == (1, 1, [])
    recursive = validate_commands(commands, skill.parent.parent, top_level_only=False)
    assert recursive.command_count == 2
    assert recursive.dispatcher_count == 1
    assert recursive.errors == ["nested/bad.md: unresolved target missing/SKILL.md"]


def test_recursive_scope_counts_known_documentation_without_treating_it_as_a_dispatcher(tmp_path):
    commands = tmp_path / "commands"
    shared = commands / "_shared"
    shared.mkdir(parents=True)
    (shared / "header.md").write_text("This is shared documentation.", encoding="utf-8")
    recursive = validate_commands(commands, tmp_path / "skills", top_level_only=False)
    assert recursive.command_count == 1
    assert recursive.routable_count == 0
    assert recursive.dispatcher_count == 0
    assert recursive.ignored_paths == ("_shared/header.md",)
    assert recursive.errors == []
