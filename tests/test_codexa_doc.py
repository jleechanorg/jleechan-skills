import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]
DOC_PATH = ROOT / "docs" / "codexa.md"


def extract_bash_blocks(markdown_text: str) -> list[str]:
    return re.findall(r"```bash\n(.*?)```", markdown_text, flags=re.DOTALL)


class CodexaDocTests(unittest.TestCase):
    def _load_snippets(self) -> tuple[str, str]:
        self.assertTrue(DOC_PATH.is_file(), f"Missing {DOC_PATH}")
        blocks = extract_bash_blocks(DOC_PATH.read_text(encoding="utf-8"))
        setup_block = next(
            (b for b in blocks if ".codex/codexa/AGENTS.md" in b),
            None,
        )
        func_block = next(
            (b for b in blocks if "codexa()" in b),
            None,
        )
        self.assertIsNotNone(setup_block, "Expected setup bash block in docs/codexa.md")
        self.assertIsNotNone(func_block, "Expected codexa() bash block in docs/codexa.md")
        return setup_block, func_block

    def test_setup_and_codexa_wrapper_behavior(self):
        setup_block, func_block = self._load_snippets()

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp).resolve()
            fake_home = tmp_path / "home"
            (fake_home / ".codex").mkdir(parents=True)
            (fake_home / ".codex" / "auth.json").write_text('{"ok": true}\n', encoding="utf-8")
            (fake_home / ".codex" / "config.toml").write_text("model = 'test'\n", encoding="utf-8")
            original_agents = fake_home / ".codex" / "AGENTS.md"
            original_agents.write_text("# user instructions\n", encoding="utf-8")

            # Create skills in project (-C target), symlinked dir, and user ~/.agents/skills (incl. DEL + non-BMP UTF-8)
            project = tmp_path / "repo" / "subdir"
            proj_skill_a = tmp_path / "repo" / ".agents" / "skills" / "alpha"
            proj_skill_b = project / ".codex" / "skills" / "beta"
            linked_target = tmp_path / "external_skill_target"
            linked_skill_link = project / ".agents" / "skills" / "linked"
            user_skill = fake_home / ".agents" / "skills" / "gamma-\x7f-\U0001f680"
            for d in (proj_skill_a, proj_skill_b, linked_target, user_skill):
                d.mkdir(parents=True)
                (d / "SKILL.md").write_text("---\nname: test\n---\n", encoding="utf-8")
            linked_skill_link.parent.mkdir(parents=True, exist_ok=True)
            linked_skill_link.symlink_to(linked_target)

            # Stub codex executable that prints env + argv as JSON and exits 7
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            stub_codex = bin_dir / "codex"
            stub_codex.write_text(
                "#!/usr/bin/env python3\n"
                "import json, os, sys\n"
                "print(json.dumps({\n"
                "  'argv': sys.argv[1:],\n"
                "  'CODEX_HOME': os.environ.get('CODEX_HOME'),\n"
                "  'CODEX_SQLITE_HOME': os.environ.get('CODEX_SQLITE_HOME'),\n"
                "}))\n"
                "sys.exit(7)\n",
                encoding="utf-8",
            )
            stub_codex.chmod(0o755)

            rc_file = tmp_path / "codexa_rc.sh"
            rc_file.write_text(func_block + "\n", encoding="utf-8")

            # Build one sanitized environment before any subprocess runs
            env = dict(
                os.environ,
                HOME=str(fake_home),
                PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                TEST_PROJECT=str(project),
                TEST_RC_FILE=str(rc_file),
            )
            for key in ("BASH_ENV", "ENV", "CODEX_HOME", "CODEX_SQLITE_HOME"):
                env.pop(key, None)

            codexa_home = fake_home / ".codex" / "codexa"

            # 0a. Pre-existing symlink at ~/.codex/codexa pointing to ~/.codex must be rejected (even under ||) without touching ~/.codex
            codexa_home.symlink_to(fake_home / ".codex")
            bad_setup = subprocess.run(
                ["bash", "--noprofile", "--norc", "-c", setup_block],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(bad_setup.returncode, 0)
            bad_setup_cond = subprocess.run(
                ["bash", "--noprofile", "--norc", "-c", f"{setup_block.strip()} || echo stopped"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(bad_setup_cond.stdout.strip(), "stopped")
            self.assertEqual(original_agents.read_text(encoding="utf-8"), "# user instructions\n")
            self.assertFalse((fake_home / ".codex" / "auth.json").is_symlink())
            codexa_home.unlink()

            # 0b. Pre-existing real directory at ~/.codex/codexa/sessions or AGENTS.override.md must be rejected before mutating files
            codexa_home.mkdir(parents=True)
            real_sessions = codexa_home / "sessions"
            real_sessions.mkdir()
            bad_dir_setup = subprocess.run(
                ["bash", "--noprofile", "--norc", "-c", setup_block],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(bad_dir_setup.returncode, 0)
            self.assertFalse((real_sessions / "sessions").is_symlink())
            real_sessions.rmdir()

            sentinel_agents = codexa_home / "AGENTS.md"
            sentinel_agents.write_text("# keep me\n", encoding="utf-8")
            real_override_dir = codexa_home / "AGENTS.override.md"
            real_override_dir.mkdir()
            bad_override_setup = subprocess.run(
                ["bash", "--noprofile", "--norc", "-c", setup_block],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(bad_override_setup.returncode, 0)
            self.assertEqual(sentinel_agents.read_text(encoding="utf-8"), "# keep me\n")
            real_override_dir.rmdir()
            sentinel_agents.unlink()

            # 0c. Intermediate ln failure inside the loop must propagate non-zero exit
            failing_ln_script = (
                'ln() { [ "$2" != "../auth.json" ] && command ln "$@"; }\n'
                f"{setup_block}\n"
            )
            bad_ln_setup = subprocess.run(
                ["bash", "--noprofile", "--norc", "-c", failing_ln_script],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(bad_ln_setup.returncode, 0)

            # 1. Run setup block in bash (and zsh if available) with pre-existing AGENTS.md symlink
            shells = [["bash", "--noprofile", "--norc", "-c"]]
            if shutil.which("zsh"):
                shells.append(["zsh", "--no-rcs", "-c"])

            for shell_cmd in shells:
                agents_md = codexa_home / "AGENTS.md"
                override_md = codexa_home / "AGENTS.override.md"
                for p in (agents_md, override_md):
                    if p.exists() or p.is_symlink():
                        p.unlink()
                    p.symlink_to(original_agents)

                setup_run = subprocess.run(
                    shell_cmd + [setup_block],
                    env=env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(setup_run.returncode, 0, f"{shell_cmd[0]} setup stderr: {setup_run.stderr}")
                self.assertTrue(agents_md.is_file())
                self.assertFalse(agents_md.is_symlink())
                self.assertFalse(override_md.exists() or override_md.is_symlink())
                self.assertEqual(agents_md.read_text(encoding="utf-8"), "")
                self.assertEqual(original_agents.read_text(encoding="utf-8"), "# user instructions\n")
                self.assertTrue((codexa_home / "auth.json").is_symlink())
                self.assertEqual((codexa_home / "auth.json").resolve(), (fake_home / ".codex" / "auth.json").resolve())
                self.assertTrue((codexa_home / "config.toml").is_symlink())
                self.assertTrue((codexa_home / "sessions").is_symlink())
                self.assertTrue((codexa_home / "sessions").is_dir())
                self.assertTrue((codexa_home / "archived_sessions").is_symlink())
                self.assertTrue((codexa_home / "archived_sessions").is_dir())

            expected_skills = {
                str((proj_skill_a / "SKILL.md").resolve()),
                str((proj_skill_b / "SKILL.md").resolve()),
                str((linked_target / "SKILL.md").resolve()),
                str((user_skill / "SKILL.md").resolve()),
            }

            # 2. Run codexa() in bash (and zsh if available) across -C / -C<dir> / -C=<dir> / --cd / --cd= variants
            for shell_cmd in shells:
                for invoke_line, expected_tail in (
                    ('codexa -C "$TEST_PROJECT" -m override-model "two words"', ["-C", str(project), "-m", "override-model", "two words"]),
                    ('codexa "-C$TEST_PROJECT" -c model=override-model "two words"', [f"-C{project}", "-c", "model=override-model", "two words"]),
                    ('codexa "-C=$TEST_PROJECT" -m override-model "two words"', [f"-C={project}", "-m", "override-model", "two words"]),
                    ('codexa --cd "$TEST_PROJECT" -m override-model "two words"', ["--cd", str(project), "-m", "override-model", "two words"]),
                    ('codexa "--cd=$TEST_PROJECT" -c model=override-model "two words"', [f"--cd={project}", "-c", "model=override-model", "two words"]),
                    ('codexa -C / exec -C "$TEST_PROJECT" -m override-model "two words"', ["-C", "/", "exec", "-C", str(project), "-m", "override-model", "two words"]),
                ):
                    script = (
                        'source "$TEST_RC_FILE"\n'
                        "codex() { return 99; }\n"
                        f"{invoke_line}\n"
                    )
                    run = subprocess.run(
                        shell_cmd + [script],
                        cwd=str(tmp_path),
                        env=env,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(run.returncode, 7, f"{shell_cmd[0]} stderr: {run.stderr}")
                    payload = json.loads(run.stdout)
                    self.assertEqual(payload["CODEX_HOME"], str(codexa_home))
                    self.assertEqual(payload["CODEX_SQLITE_HOME"], str(fake_home / ".codex"))

                    argv = payload["argv"]
                    self.assertEqual(argv[:4], ["--no-daemon", "--yolo", "-c", "model=gpt-6.3-astra"])
                    self.assertIn("project_doc_max_bytes=0", argv)
                    self.assertIn("skills.bundled.enabled=false", argv)
                    self.assertIn("skip_host_skill_discovery", argv)
                    self.assertEqual(argv[-len(expected_tail):], expected_tail)

                    skills_cfg = next(a for a in argv if a.startswith("skills.config="))
                    parsed = tomllib.loads(f"items = {skills_cfg.split('=', 1)[1]}\n")["items"]
                    by_path = {entry["path"]: entry["enabled"] for entry in parsed}
                    for expected_skill in expected_skills:
                        self.assertIn(expected_skill, by_path)
                        self.assertIs(by_path[expected_skill], False)

            # 2b. Verify -- ends option parsing (a -C after -- is not scanned for skills)
            after_dd_project = tmp_path / "after_dd_repo"
            after_dd_skill = after_dd_project / ".agents" / "skills" / "ignored_after_dd"
            after_dd_skill.mkdir(parents=True)
            (after_dd_skill / "SKILL.md").write_text("---\nname: ignored\n---\n", encoding="utf-8")
            dd_env = dict(env, TEST_OTHER_PROJECT=str(after_dd_project))
            dd_run = subprocess.run(
                ["bash", "--noprofile", "--norc", "-c", 'source "$TEST_RC_FILE"\ncodexa -C "$TEST_PROJECT" -- -C "$TEST_OTHER_PROJECT"\n'],
                cwd=str(tmp_path),
                env=dd_env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(dd_run.returncode, 7, dd_run.stderr)
            dd_argv = json.loads(dd_run.stdout)["argv"]
            dd_skills_cfg = next(a for a in dd_argv if a.startswith("skills.config="))
            dd_paths = {e["path"] for e in tomllib.loads(f"items = {dd_skills_cfg.split('=', 1)[1]}\n")["items"]}
            self.assertNotIn(str((after_dd_skill / "SKILL.md").resolve()), dd_paths)
            for expected_skill in expected_skills:
                self.assertIn(expected_skill, dd_paths)

            # 3. Verify codexr, codex_raw, and codexac aliases in bash (and zsh if available)
            for shell_cmd in shells:
                enable_aliases = "shopt -s expand_aliases\n" if shell_cmd[0] == "bash" else ""
                for alias_name, expected_tail in (
                    ("codexr", ["hello world"]),
                    ("codex_raw", ["hello world"]),
                    ("codexac", ["resume", "--last", "hello world"]),
                ):
                    alias_script = (
                        f"{enable_aliases}"
                        'source "$TEST_RC_FILE"\n'
                        f'eval \'{alias_name} "hello world"\'\n'
                    )
                    alias_run = subprocess.run(
                        shell_cmd + [alias_script],
                        cwd=str(tmp_path),
                        env=env,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(alias_run.returncode, 7, f"{shell_cmd[0]} {alias_name}: {alias_run.stderr}")
                    alias_payload = json.loads(alias_run.stdout)
                    self.assertEqual(alias_payload["CODEX_HOME"], str(codexa_home))
                    self.assertEqual(alias_payload["argv"][:4], ["--no-daemon", "--yolo", "-c", "model=gpt-6.3-astra"])
                    self.assertEqual(alias_payload["argv"][-len(expected_tail):], expected_tail)


if __name__ == "__main__":
    unittest.main()
