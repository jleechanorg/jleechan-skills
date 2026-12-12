"""Exercise both skills' actual shell transport and launcher arrays offline."""

import subprocess
import unittest
from pathlib import Path


class MirrorSettings(unittest.TestCase):
    def test_selected_settings_reach_launch_argv(self):
        skills = Path(__file__).resolve().parents[1] / ".claude" / "skills"
        for host in ("linux", "mac"):
            source = (skills / f"{host}-mirror" / "SKILL.md").read_text()
            end = source.index("\n", source.index("EFFORT_ARG="))
            transport = source[source.index("REL_PATH_B64=") : end + 1]
            launch = (
                source[source.index("LAUNCH_ENV=(") :].split("\nesac", 1)[0]
                + "\nesac\n"
            )
            # Stand in for the SSH endpoint and execute only the decoding and argv setup.
            script = (
                """set -e
ssh() { shift; "$@"; }
SSH_TARGET=fixture
BRANCH=main REL_PATH='folder with spaces' REMOTE_URL=fixture CONTEXT='literal $arg'
CLAUDE_LAUNCHER=claude INTENDED_SHA=1234567890123456789012345678901234567890
target_model=vendor/selected target_effort=high
"""
                + transport
                + launch
                + """printf '%s\\n' "${LAUNCH[@]}"
EOF
"""
            )
            for cli in ("pi", "claude", "codex", "agy"):
                with self.subTest(host=host, cli=cli):
                    argv = subprocess.check_output(
                        ["bash", "-c", f"AGENT_CLI={cli}\n" + script], text=True
                    ).splitlines()
                    self.assertEqual(argv[argv.index("--model") + 1], "vendor/selected")
                    if cli == "codex":
                        self.assertIn("model_reasoning_effort=high", argv)
                    else:
                        flag = "--thinking" if cli == "pi" else "--effort"
                        self.assertEqual(argv[argv.index(flag) + 1], "high")
