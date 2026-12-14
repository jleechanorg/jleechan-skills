import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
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

            # Create skills in project (-C target) and user ~/.agents/skills
            project = tmp_path / "repo" / "subdir"
            proj_skill_a = tmp_path / "repo" / ".agents" / "skills" / "alpha"
            proj_skill_b = project / ".codex" / "skills" / "beta"
            user_skill = fake_home / ".agents" / "skills" / "gamma"
            for d in (proj_skill_a, proj_skill_b, user_skill):
                d.mkdir(parents=True)
                (d / "SKILL.md").write_text("---\nname: test\n---\n", encoding="utf-8")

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

            env = dict(
                os.environ,
                HOME=str(fake_home),
                PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            )
            env.pop("BASH_ENV", None)
            env.pop("CODEX_HOME", None)
            env.pop("CODEX_SQLITE_HOME", None)

            # 1. Run setup block
            setup_run = subprocess.run(
                ["bash", "--noprofile", "--norc", "-euo", "pipefail", "-c", setup_block],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(setup_run.returncode, 0, setup_run.stderr)

            codexa_home = fake_home / ".codex" / "codexa"
            agents_md = codexa_home / "AGENTS.md"
            self.assertTrue(agents_md.is_file())
            self.assertEqual(agents_md.read_text(encoding="utf-8"), "")
            self.assertTrue((codexa_home / "auth.json").is_symlink())
            self.assertEqual((codexa_home / "auth.json").resolve(), (fake_home / ".codex" / "auth.json").resolve())
            self.assertTrue((codexa_home / "config.toml").is_symlink())

            # 2. Run codexa() in bash (and zsh if available), with a shadow codex() shell function
            shells = [["bash", "--noprofile", "--norc", "-c"]]
            if shutil.which("zsh"):
                shells.append(["zsh", "--no-rcs", "-c"])

            for shell_cmd in shells:
                script = (
                    f"{func_block}\n"
                    "codex() { return 99; }\n"
                    f'codexa -C "{project}" -m override-model "two words"\n'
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
                self.assertEqual(argv[:4], ["--no-daemon", "--yolo", "-m", "gpt-6.3-astra"])
                self.assertEqual(argv[-5:], ["-C", str(project), "-m", "override-model", "two words"])

                skills_cfg = next(a for a in argv if a.startswith("skills.config="))
                for expected_skill in (
                    str((proj_skill_a / "SKILL.md").resolve()),
                    str((proj_skill_b / "SKILL.md").resolve()),
                    str((user_skill / "SKILL.md").resolve()),
                ):
                    self.assertIn(json.dumps(expected_skill), skills_cfg)

            # 3. Verify codexac alias forwards resume --last
            alias_script = (
                "shopt -s expand_aliases\n"
                f"{func_block}\n"
                'codexac "hello world"\n'
            )
            alias_run = subprocess.run(
                ["bash", "--noprofile", "--norc", "-c", alias_script],
                cwd=str(tmp_path),
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(alias_run.returncode, 7, alias_run.stderr)
            alias_payload = json.loads(alias_run.stdout)
            self.assertEqual(alias_payload["argv"][-3:], ["resume", "--last", "hello world"])


if __name__ == "__main__":
    unittest.main()
