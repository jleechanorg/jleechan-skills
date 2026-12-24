import pytest

from scripts.validate_thin_commands import validate_commands


@pytest.mark.parametrize("top_level_only", [True, False])
@pytest.mark.parametrize("bad_kind", ["decode", "directory"])
def test_bad_command_is_reported_without_losing_later_dispatcher(tmp_path, top_level_only, bad_kind):
    root = tmp_path / "commands"
    skill = tmp_path / "skills" / "sample" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("sample", encoding="utf-8")
    folder = root if top_level_only else root / "nested"
    folder.mkdir(parents=True)
    bad = folder / "a_bad.md"
    if bad_kind == "decode":
        bad.write_bytes(b"---\n\xff")
    else:
        bad.mkdir()
    (folder / "z_ok.md").write_text(
        "---\nname: sample\n---\nRead ~/.claude/skills/sample/SKILL.md with $ARGUMENTS.\n",
        encoding="utf-8",
    )
    result = validate_commands(root, skill.parent.parent, top_level_only=top_level_only)
    assert result.command_count == 2
    assert result.dispatcher_count == 1
    assert result.errors == [f"{bad.relative_to(root).as_posix()}: cannot read UTF-8 command"]
