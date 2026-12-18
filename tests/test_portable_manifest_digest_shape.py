import hashlib
import json

import pytest

from scripts.verify_portable_skills import verify


def _package(root, files):
    skill = root / "skills" / "fixture" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("fixture", encoding="utf-8")
    manifest = {"format": "jleechan-portable-skills-v1", "skills": ["fixture"], "files": files}
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return manifest


@pytest.mark.parametrize("files", [
    ["skills/fixture/SKILL.md"], 1, {"skills/fixture/SKILL.md": None},
])
def test_portable_verifier_reports_invalid_digest_inventory_as_validation_error(tmp_path, files):
    _package(tmp_path, files)
    with pytest.raises(ValueError, match="Invalid file digest inventory"):
        verify(tmp_path)


def test_portable_verifier_accepts_valid_digest_inventory(tmp_path):
    digest = hashlib.sha256(b"fixture").hexdigest()
    expected = _package(tmp_path, {"skills/fixture/SKILL.md": digest})
    assert verify(tmp_path) == expected
