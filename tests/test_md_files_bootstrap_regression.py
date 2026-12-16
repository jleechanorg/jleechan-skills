"""Regression tests for the md_files/ shared-policy bootstrap.

Locks in the five findings from the multi-round review history:

1. **Idempotent re-run + mtime preservation**: re-running the bootstrap on a
   machine whose policy already matches the template must not create backups
   and must not bump the destination mtime.

2. **Path-with-spaces correctness**: when ``CODEX_HOME`` (or any path) contains
   whitespace, the bash function ``backup_and_write`` must still back up the
   divergent existing file before overwriting. The earlier ``for pair in
   "src dst"; do set -- $pair; ...`` shape word-split on whitespace and
   silently skipped the AGENTS.md backup when ``CODEX_HOME`` had a space.

3. **Portability scan grep-error handling**: when ``grep`` exits with a code
   other than 0 or 1 (e.g. 2 -- the target is a directory instead of a regular
   file), the scan must print ``scan: ERROR`` and a non-zero exit code, never
   ``portable: clean``. The earlier ``if grep ...; then rc=$?`` shape always
   captured the if-test result (0) and silently swallowed the grep error.

4. **Bootstrap payload-generation failure handling** (Codex + Opus
   /wa /advice rounds 3-5): when ``install -m 0644 md_files/AGENTS.shared.md
   <tmp>`` (or the Python @import rewrite) silently fails, the staged temp
   file may be empty OR may contain a truncated write, and the downstream
   ``backup_and_write`` would back up a valid existing policy and overwrite
   it with the broken file. The bootstrap must fail loudly before any
   destination is touched.

5. **@import rewrite with portable escaping** (Opus /wa /advice round 3):
   the @import rewrite must handle ``CODEX_HOME`` paths containing ``&``,
   ``\\``, spaces, ``|``, and other punctuation without corrupting the
   rewritten line. Awk gsub's ``&`` always expands to the regex match, so
   a path containing ``&`` would inject the match text into the output.
   BSD sed has no portable escape for literal ``&``; POSIX awk gsub has
   the same limitation. The fix uses Python ``str.replace()`` -- byte-exact
   and unambiguous for any byte sequence in the target path.

6. **Source-vs-installed portability scan** (Opus /wa /advice round 3):
   the post-install ``portable:`` check scans the SOURCE files under
   ``md_files/`` (the portable artifacts that ship in version control),
   not the installed copies. A non-default ``CODEX_HOME`` legitimately
   rewrites the installed adapter to contain an absolute path; scanning
   the installed file would produce a false ERROR on every run, including
   idempotent re-runs.
"""  # noqa: W605

import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
README_PATH = REPO_ROOT / "md_files" / "README.md"
SRC_DIR = REPO_ROOT / "md_files"


def _extract_bash_blocks(md_text: str) -> list[str]:
    """Pull every ```bash ... ``` block from a markdown file in order."""
    return re.findall(r"```bash\n(.*?)\n```", md_text, re.DOTALL)


def _find_unique_bash_block(blocks: list[str], marker: str) -> str:
    """Return the one bash block containing ``marker``, failing closed.

    A positional fallback is not acceptable here: if the marker disappears or
    is duplicated, silently selecting a different block can re-point the
    regression suite at the wrong script and revive the bootstrap bug. Require
    exactly one match and raise a clear error otherwise.
    """
    matches = [b for b in blocks if marker in b]
    if len(matches) != 1:
        raise ValueError(
            f"expected exactly one bash block containing marker {marker!r}, "
            f"found {len(matches)}"
        )
    return matches[0]


def _run(script_text: str, env: dict, cwd: str | None = None) -> subprocess.CompletedProcess:
    """Write a one-shot bash wrapper and run it; return the completed process.

    Each invocation writes to a freshly-named tempfile (mkstemp) so that
    parallel test workers don't trample each other, and so that a
    pre-existing symlink at a fixed path can't be hijacked to point the
    wrapper at attacker-controlled content (CodeRabbit 2026-09-23
    finding). The temp file is cleaned up after the subprocess returns.
    """
    fd, path = tempfile.mkstemp(prefix="md_files_bootstrap_test_", suffix=".sh")
    try:
        with os.fdopen(fd, "w") as f:
            f.write("#!/usr/bin/env bash\nset +e\n" + script_text)
        os.chmod(path, 0o755)
        # Keep inherited runtime selectors outside the fixture out of the bootstrap.
        env = env.copy()
        for key in ("CLAUDE_CONFIG_DIR", "PI_CODING_AGENT_DIR", "OPENCODE_CONFIG",
                    "OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG_CONTENT", "HERMES_HOME", "XDG_CONFIG_HOME"):
            env.pop(key, None)
        if "HOME" in env:
            for key in ("CODEX_HOME", "CLAUDE_HOME"):
                if env.get(key) and not Path(env[key]).resolve().is_relative_to(Path(env["HOME"]).resolve()):
                    raise AssertionError(f"{key} escaped the test home")
        return subprocess.run(["bash", path], capture_output=True, text=True, env=env, cwd=cwd)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


@unittest.skipUnless(README_PATH.exists(), "md_files/README.md not present")
class MdFilesBootstrapRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.readme = README_PATH.read_text()
        blocks = _extract_bash_blocks(cls.readme)
        # Locate blocks by content, not position: README edits that add a
        # bash block earlier in the file must not silently re-point the
        # tests at the wrong script (2026-10-17: an autonomy-presence grep
        # snippet inserted ahead of the bootstrap shifted both indices and
        # produced 20 false failures). Match exactly one block and fail
        # closed on zero or duplicate matches.
        cls.bootstrap = _find_unique_bash_block(blocks, "backup_and_write").replace(
            "md_files/AGENTS.shared.md", str(SRC_DIR / "AGENTS.shared.md")
        ).replace(
            "md_files/CLAUDE.adapter.md", str(SRC_DIR / "CLAUDE.adapter.md")
        )
        cls.bootstrap = cls.bootstrap.replace("md_files/CODEX.adapter.md", str(SRC_DIR / "CODEX.adapter.md"))
        helper = ".claude/skills/up/scripts/sync_shared_policy.py"
        cls.bootstrap = cls.bootstrap.replace(helper, str(REPO_ROOT / helper))
        cls.scan = _find_unique_bash_block(blocks, "portable: clean")

    # ----- Bootstrap: idempotent re-run preserves mtime -----

    def test_idempotent_rerun_preserves_mtime(self):
        home = tempfile.mkdtemp(prefix="md_bootstrap_idem_")
        try:
            env = os.environ.copy()
            env["HOME"] = home
            env.pop("CODEX_HOME", None)
            env.pop("CLAUDE_HOME", None)

            # First install.
            r1 = _run(self.bootstrap, env)
            self.assertEqual(r1.returncode, 0, f"first install failed: {r1.stderr}")
            ag = f"{home}/.codex/AGENTS.md"
            self.assertTrue(os.path.exists(ag))
            m1 = os.stat(ag).st_mtime

            # Sleep so a real mtime bump would be detectable.
            time.sleep(1.2)

            # Second install (identical content).
            r2 = _run(self.bootstrap, env)
            self.assertEqual(r2.returncode, 0, f"second install failed: {r2.stderr}")
            m2 = os.stat(ag).st_mtime

            self.assertEqual(
                m1, m2,
                "idempotent re-run bumped mtime (would break mtime-based watchers)",
            )

            # No backup files created on identical re-run.
            backups = [f for f in os.listdir(f"{home}/.codex") if ".bak." in f]
            self.assertEqual(backups, [], f"unexpected backups from identical re-run: {backups}")
        finally:
            shutil.rmtree(home, ignore_errors=True)

    # ----- Bootstrap: divergent file is backed up before overwrite -----

    def test_divergent_file_is_backed_up(self):
        home = tempfile.mkdtemp(prefix="md_bootstrap_bak_")
        try:
            env = os.environ.copy()
            env["HOME"] = home
            env.pop("CODEX_HOME", None)
            env.pop("CLAUDE_HOME", None)
            os.makedirs(f"{home}/.codex", exist_ok=True)
            os.makedirs(f"{home}/.claude", exist_ok=True)
            with open(f"{home}/.codex/AGENTS.md", "w") as f:
                f.write("LOCAL CODEX POLICY\n")
            with open(f"{home}/.claude/CLAUDE.md", "w") as f:
                f.write("LOCAL CLAUDE POLICY\n")

            r = _run(self.bootstrap, env)
            self.assertEqual(r.returncode, 0, f"bootstrap failed: {r.stderr}")

            codex_baks = [f for f in os.listdir(f"{home}/.codex") if ".bak." in f]
            claude_baks = [f for f in os.listdir(f"{home}/.claude") if ".bak." in f]
            self.assertEqual(len(codex_baks), 1, f"AGENTS.md backup missing: {codex_baks}")
            self.assertEqual(len(claude_baks), 1, f"CLAUDE.md backup missing: {claude_baks}")
            with open(f"{home}/.codex/{codex_baks[0]}") as f:
                self.assertEqual(f.read(), "LOCAL CODEX POLICY\n")
            with open(f"{home}/.claude/{claude_baks[0]}") as f:
                self.assertEqual(f.read(), "LOCAL CLAUDE POLICY\n")
        finally:
            shutil.rmtree(home, ignore_errors=True)

    # ----- Bootstrap: CODEX_HOME with whitespace (Codex Bug #2 regression) -----

    def test_codex_home_with_whitespace(self):
        home = tempfile.mkdtemp(prefix="md_bootstrap_space_")
        try:
            codex_dir = f"{home}/my codex"  # SPACE!
            claude_dir = f"{home}/claude"
            os.makedirs(codex_dir)
            os.makedirs(claude_dir)
            with open(f"{codex_dir}/AGENTS.md", "w") as f:
                f.write("LOCAL CODEX POLICY\n")
            with open(f"{claude_dir}/CLAUDE.md", "w") as f:
                f.write("LOCAL CLAUDE POLICY\n")

            env = os.environ.copy()
            env["HOME"] = home
            env["CODEX_HOME"] = codex_dir
            env["CLAUDE_HOME"] = claude_dir

            r = _run(self.bootstrap, env)
            self.assertEqual(r.returncode, 0, f"bootstrap failed: {r.stderr}")

            codex_baks = [f for f in os.listdir(codex_dir) if ".bak." in f]
            self.assertEqual(
                len(codex_baks), 1,
                "AGENTS.md backup skipped when CODEX_HOME contained a space — "
                "this is the Codex 2026-09-13 regression (set -- $pair word-splits)",
            )
        finally:
            shutil.rmtree(home, ignore_errors=True)

    # ----- Bootstrap: non-default CODEX_HOME rewires adapter import -----

    def test_custom_claude_home_rewires_import(self):
        home = tempfile.mkdtemp(prefix="md_bootstrap_alt_")
        try:
            codex_dir = f"{home}/my_codex"
            claude_dir = f"{home}/claude"
            env = os.environ.copy()
            env["HOME"] = home
            env["CODEX_HOME"] = codex_dir
            env["CLAUDE_HOME"] = claude_dir

            r = _run(self.bootstrap, env)
            self.assertEqual(r.returncode, 0, f"bootstrap failed: {r.stderr}")

            ad = open(f"{claude_dir}/CLAUDE.md").read()
            self.assertIn(
                f"@{claude_dir}/SHARED.md", ad,
                "non-default CLAUDE_HOME was not rewired into Claude's @import",
            )
            self.assertNotIn(
                "@~/.codex/AGENTS.md", ad,
                "default @~/.codex/AGENTS.md import was not replaced after rewrite",
            )
        finally:
            shutil.rmtree(home, ignore_errors=True)

    # ----- Bootstrap: non-default CODEX_HOME re-run is idempotent -----

    def test_non_default_codex_home_rerun_is_idempotent(self):
        home = tempfile.mkdtemp(prefix="md_bootstrap_idem_alt_")
        try:
            codex_dir = f"{home}/my_codex"
            claude_dir = f"{home}/claude"
            env = os.environ.copy()
            env["HOME"] = home
            env["CODEX_HOME"] = codex_dir
            env["CLAUDE_HOME"] = claude_dir

            r1 = _run(self.bootstrap, env)
            self.assertEqual(r1.returncode, 0, f"first run failed: {r1.stderr}")
            mtime1 = os.stat(f"{claude_dir}/CLAUDE.md").st_mtime
            self.assertEqual(
                sorted(os.listdir(claude_dir)), ["CLAUDE.md", "SHARED.md"],
                f"unexpected files after first run: {os.listdir(claude_dir)}",
            )

            time.sleep(1.2)

            r2 = _run(self.bootstrap, env)
            self.assertEqual(r2.returncode, 0, f"second run failed: {r2.stderr}")
            mtime2 = os.stat(f"{claude_dir}/CLAUDE.md").st_mtime
            self.assertEqual(
                sorted(os.listdir(claude_dir)), ["CLAUDE.md", "SHARED.md"],
                f"second run created spurious files: {os.listdir(claude_dir)}",
            )
            self.assertEqual(
                mtime1, mtime2,
                "non-default CODEX_HOME re-run bumped CLAUDE.md mtime — should be "
                "idempotent (Codex 2026-09-13 review finding #1)",
            )
        finally:
            shutil.rmtree(home, ignore_errors=True)

    # ----- Bootstrap: CODEX_HOME with awk-special characters -----

    def test_codex_home_with_awk_special_chars(self):
        # The @import rewrite handles paths containing `&`, `\`, spaces,
        # `|`, `#`, etc. without corruption. The original awk gsub
        # approach was fragile here (Codex 2026-09-13 review finding #2
        # and Opus /wa /advice round 3 finding #2b); the current Python
        # str.replace() rewrite is unambiguous for any byte sequence.
        for spec in [
            "codex with space",
            "codex|pipe",
            "codex$dollar",
            "codex&amp",
            "codex#hash",
            "codex\\back",
            "codex&&here",
            "codex\\\\back",
        ]:
            with self.subTest(spec=spec):
                home = tempfile.mkdtemp(prefix=f"md_bootstrap_spec_{hash(spec) & 0xffff:04x}_")
                try:
                    codex_dir = f"{home}/{spec}"
                    claude_dir = f"{home}/claude-{spec}"
                    os.makedirs(codex_dir)
                    os.makedirs(claude_dir)
                    with open(f"{codex_dir}/AGENTS.md", "w") as f:
                        f.write("# shared\n")
                    with open(f"{claude_dir}/CLAUDE.md", "w") as f:
                        f.write("# adapter\n@~/.codex/AGENTS.md\n")
                    env = os.environ.copy()
                    env["HOME"] = home
                    env["CODEX_HOME"] = codex_dir
                    env["CLAUDE_HOME"] = claude_dir

                    r = _run(self.bootstrap, env)
                    self.assertEqual(
                        r.returncode, 0,
                        f"bootstrap failed for spec={spec!r}: {r.stderr}",
                    )

                    ad = open(f"{claude_dir}/CLAUDE.md").read()
                    target = f"@{claude_dir}/SHARED.md".replace(" ", r"\ ")
                    self.assertIn(
                        target, ad,
                        f"spec={spec!r}: rewired import {target!r} not found in adapter",
                    )
                    self.assertNotIn(
                        "@~/.codex/AGENTS.md", ad,
                        f"spec={spec!r}: default import was not replaced "
                        f"(the @import rewrite did not run for this path)",
                    )
                finally:
                    shutil.rmtree(home, ignore_errors=True)

    # ----- Scan: clean file -> portable: clean -----

    def test_scan_clean(self):
        tmp = tempfile.mkdtemp(prefix="md_scan_clean_")
        try:
            md = f"{tmp}/md_files"
            os.makedirs(md)
            open(f"{md}/AGENTS.shared.md", "w").write("# clean\n")
            open(f"{md}/CLAUDE.adapter.md", "w").write("# clean\n")
            open(f"{md}/CODEX.adapter.md", "w").write("# clean\n")
            r = _run(self.scan, env={}, cwd=tmp)
            self.assertEqual(r.returncode, 0, f"scan failed: {r.stderr}")
            self.assertIn("portable: clean", r.stdout)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # ----- Scan: HIT -> scan: HIT + non-zero exit -----

    def test_scan_hit(self):
        tmp = tempfile.mkdtemp(prefix="md_scan_hit_")
        try:
            md = f"{tmp}/md_files"
            os.makedirs(md)
            open(f"{md}/AGENTS.shared.md", "w").write("# /Users/john/foo\n")
            open(f"{md}/CLAUDE.adapter.md", "w").write("# clean\n")
            open(f"{md}/CODEX.adapter.md", "w").write("# clean\n")
            r = _run(self.scan, env={}, cwd=tmp)
            self.assertNotEqual(r.returncode, 0, "scan on HIT must exit non-zero")
            self.assertIn("HIT", r.stdout + r.stderr)
            self.assertNotIn("portable: clean", r.stdout)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # ----- Scan: missing file -> scan: ERROR + non-zero exit -----

    def test_scan_missing_file(self):
        tmp = tempfile.mkdtemp(prefix="md_scan_missing_")
        try:
            patched = self.scan.replace(
                "files=(md_files/AGENTS.shared.md md_files/CLAUDE.adapter.md md_files/CODEX.adapter.md)",
                "files=(/nonexistent/foo.md)",
            )
            r = _run(patched, env={}, cwd=tmp)
            self.assertNotEqual(r.returncode, 0, "scan on missing file must exit non-zero")
            self.assertIn("ERROR", r.stdout + r.stderr)
            self.assertNotIn("portable: clean", r.stdout)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # ----- Bootstrap: payload-generation failure aborts before touching dest -----
    # (CodeRabbit 2026-09-13 follow-up: if `install` silently fails the temp
    # file is empty, and the next backup_and_write would back up a valid
    # existing policy and overwrite it with the empty file. The bootstrap
    # must fail before that happens, with no modifications to either
    # destination.)
    def test_missing_source_aborts_before_dest_touched(self):
        home = tempfile.mkdtemp(prefix="md_bootstrap_missrc_")
        try:
            env = os.environ.copy()
            env["HOME"] = home
            env.pop("CODEX_HOME", None)
            env.pop("CLAUDE_HOME", None)
            # Pre-create a valid policy at the destination. The bootstrap
            # must NOT touch it (no backup, no overwrite).
            os.makedirs(f"{home}/.codex", exist_ok=True)
            os.makedirs(f"{home}/.claude", exist_ok=True)
            valid_ag = "VALID EXISTING CODEX POLICY\n"
            valid_ad = "VALID EXISTING CLAUDE POLICY\n"
            with open(f"{home}/.codex/AGENTS.md", "w") as f:
                f.write(valid_ag)
            with open(f"{home}/.claude/CLAUDE.md", "w") as f:
                f.write(valid_ad)

            # Patch the bootstrap to point at a non-existent source so the
            # payload-generation step cannot succeed. This simulates a
            # corrupt clone or wrong CWD.
            patched = self.bootstrap.replace(
                str(SRC_DIR / "AGENTS.shared.md"),
                "/nonexistent/AGENTS.shared.md",
            )
            self.assertNotIn(
                str(SRC_DIR / "AGENTS.shared.md"), patched,
                "test fixture failed: source path replacement did not apply",
            )

            r = _run(patched, env=env, cwd=str(REPO_ROOT))
            self.assertNotEqual(
                r.returncode, 0,
                "bootstrap must exit non-zero when the source template is missing",
            )
            self.assertIn("ERROR", r.stderr, "bootstrap must log an ERROR")

            # Destination files are untouched (no backup, no overwrite).
            codex_baks = [f for f in os.listdir(f"{home}/.codex") if ".bak." in f]
            claude_baks = [f for f in os.listdir(f"{home}/.claude") if ".bak." in f]
            self.assertEqual(
                codex_baks, [],
                f"missing-source bootstrap must not create backups: {codex_baks}",
            )
            self.assertEqual(
                claude_baks, [],
                f"missing-source bootstrap must not create backups: {claude_baks}",
            )
            self.assertEqual(
                open(f"{home}/.codex/AGENTS.md").read(), valid_ag,
                "missing-source bootstrap must not overwrite AGENTS.md",
            )
            self.assertEqual(
                open(f"{home}/.claude/CLAUDE.md").read(), valid_ad,
                "missing-source bootstrap must not overwrite CLAUDE.md",
            )
        finally:
            shutil.rmtree(home, ignore_errors=True)

    # ----- Bootstrap: install partial-write failure (Codex /wa /advice round 3) -----
    # When `install -m 0644 src tmp` writes a partial payload then returns
    # nonzero, `[ ! -s ]` would pass on the truncated file. The bootstrap
    # must capture install's exit status and abort if it failed.
    # The shim writes non-empty PARTIAL output and returns nonzero ONLY
    # for the AGENTS.shared.md source -- so a regression that removes the
    # `if ! install` guard for AGENTS.shared.md lets the partial payload
    # reach backup_and_write, which then overwrites a valid existing
    # AGENTS.md with PARTIAL. Without the guard, this test fails.
    def test_install_failure_aborts_before_dest_touched(self):
        shim_dir = tempfile.mkdtemp(prefix="md_bootstrap_shim_")
        home = tempfile.mkdtemp(prefix="md_bootstrap_install_fail_")
        try:
            # Shim: write non-empty PARTIAL bytes to the destination,
            # then return nonzero only when the source is AGENTS.shared.md.
            # Adapter installs succeed normally so the only abort path
            # exercised is the AGENTS `if ! install` guard.
            shim = os.path.join(shim_dir, "install")
            Path(shim).write_text(
                "#!/usr/bin/env bash\n"
                "# Test shim: simulate an install that writes a non-empty\n"
                "# partial payload then returns nonzero for AGENTS.shared.md.\n"
                "src=\"${@: -2:1}\"\n"
                "dest=\"${@: -1}\"\n"
                "if [ -n \"$dest\" ] && [ \"$dest\" != \"$1\" ]; then\n"
                "  printf 'PARTIAL_PAYLOAD_NOT_REAL_POLICY' > \"$dest\"\n"
                "fi\n"
                "case \"$src\" in\n"
                "  *AGENTS.shared.md) exit 1 ;;\n"
                "  *) exit 0 ;;\n"
                "esac\n"
            )
            os.chmod(shim, 0o755)

            env = os.environ.copy()
            env["HOME"] = home
            env["PATH"] = shim_dir + ":" + env.get("PATH", "")
            env.pop("CODEX_HOME", None)
            env.pop("CLAUDE_HOME", None)
            # Pre-create a valid destination policy.
            os.makedirs(f"{home}/.codex", exist_ok=True)
            os.makedirs(f"{home}/.claude", exist_ok=True)
            valid_ag = "VALID EXISTING CODEX POLICY\n"
            valid_ad = "VALID EXISTING CLAUDE POLICY\n"
            with open(f"{home}/.codex/AGENTS.md", "w") as f:
                f.write(valid_ag)
            with open(f"{home}/.claude/CLAUDE.md", "w") as f:
                f.write(valid_ad)

            r = _run(self.bootstrap, env=env, cwd=str(REPO_ROOT))
            self.assertNotEqual(
                r.returncode, 0,
                "bootstrap must exit non-zero when install fails (not silently "
                "pass [ ! -s ] on a partial write)",
            )
            self.assertIn(
                "ERROR", r.stderr + r.stdout,
                "bootstrap must log an ERROR on install failure",
            )
            # Destination unchanged -- the AGENTS guard must catch this
            # before backup_and_write touches the destination.
            self.assertEqual(
                open(f"{home}/.codex/AGENTS.md").read(), valid_ag,
                "bootstrap must not overwrite AGENTS.md when install fails "
                "(the AGENTS `if ! install` guard must catch the partial "
                "before backup_and_write)",
            )
            # No backup files should have been created
            codex_baks = [f for f in os.listdir(f"{home}/.codex") if ".bak." in f]
            self.assertEqual(
                codex_baks, [],
                f"install-failure bootstrap must not create backups: {codex_baks}",
            )
        finally:
            shutil.rmtree(home, ignore_errors=True)
            shutil.rmtree(shim_dir, ignore_errors=True)

    # ----- Bootstrap: backup cp failure (CodeRabbit 2026-09-23 finding) -----
    # If `cp -p` (the backup copy) fails, the bootstrap must NOT proceed to
    # `install` (which would overwrite the destination without a valid
    # backup). We simulate a backup failure by pre-creating a directory at
    # the backup path so `cp -p` cannot write a regular file on top of it.
    def test_backup_failure_aborts_before_dest_touched(self):
        home = tempfile.mkdtemp(prefix="md_bootstrap_bak_fail_")
        try:
            env = os.environ.copy()
            env["HOME"] = home
            env.pop("CODEX_HOME", None)
            env.pop("CLAUDE_HOME", None)
            # Pre-create a divergent destination policy (forces a backup
            # to be attempted) and a blocking directory at the backup path.
            os.makedirs(f"{home}/.codex", exist_ok=True)
            os.makedirs(f"{home}/.claude", exist_ok=True)
            divergent_ag = "DIVERGENT EXISTING CODEX POLICY\n"
            divergent_ad = "DIVERGENT EXISTING CLAUDE POLICY\n"
            with open(f"{home}/.codex/AGENTS.md", "w") as f:
                f.write(divergent_ag)
            with open(f"{home}/.claude/CLAUDE.md", "w") as f:
                f.write(divergent_ad)
            # Block `cp -p` from writing the backup by pre-creating a
            # DIRECTORY at the expected backup path (which contains a
            # timestamp the bootstrap generates; we use a wildcard glob
            # approach below since the timestamp is unknown).
            # Instead of glob-blocking, make the .codex parent dir
            # read-only so `cp -p` cannot write any file in it.
            os.chmod(f"{home}/.codex", 0o555)
            os.chmod(f"{home}/.claude", 0o555)

            r = _run(self.bootstrap, env=env, cwd=str(REPO_ROOT))
            # Restore perms so cleanup can proceed even if the test fails.
            os.chmod(f"{home}/.codex", 0o755)
            os.chmod(f"{home}/.claude", 0o755)
            self.assertNotEqual(
                r.returncode, 0,
                "bootstrap must exit non-zero when backup cp fails (not "
                "proceed to install the new policy over the divergent one)",
            )
            self.assertIn(
                "back up", r.stderr + r.stdout,
                "bootstrap must log a backup-failure ERROR",
            )
            # Destination unchanged: the divergent policy must still be on
            # disk (no install overwrote it because the backup failed).
            self.assertEqual(
                open(f"{home}/.codex/AGENTS.md").read(), divergent_ag,
                "bootstrap must not overwrite AGENTS.md when backup cp fails",
            )
        finally:
            # Restore perms before cleanup
            for sub in (".codex", ".claude"):
                p = f"{home}/{sub}"
                if os.path.isdir(p):
                    os.chmod(p, 0o755)
            shutil.rmtree(home, ignore_errors=True)

    # ----- Bootstrap: CODEX_HOME with literal \& (Opus /wa /advice round 3) -----
    # Python str.replace() emits the target verbatim, including literal
    # `&` and `\`. The previous awk gsub chain was corrupt: a path
    # containing `\&` produced output like `@/var/.../codex\@~/.codex/AGENTS.mddir/AGENTS.md`
    # because awk's `&` in the replacement expanded to the matched
    # text `@~/.codex/AGENTS.md` instead of the literal `&` in the path.
    def test_codex_home_with_literal_backslash_ampersand(self):
        home = tempfile.mkdtemp(prefix="md_bootstrap_bsamp_")
        try:
            spec = "codex\\&dir"  # literal backslash + ampersand in dir name
            codex_dir = f"{home}/{spec}"
            claude_dir = f"{home}/claude"
            os.makedirs(codex_dir)
            os.makedirs(claude_dir)
            Path(f"{codex_dir}/AGENTS.md").write_text("# shared\n")
            Path(f"{claude_dir}/CLAUDE.md").write_text("# adapter\n@~/.codex/AGENTS.md\n")

            env = os.environ.copy()
            env["HOME"] = home
            env["CODEX_HOME"] = codex_dir
            env["CLAUDE_HOME"] = claude_dir

            r = _run(self.bootstrap, env=env, cwd=str(REPO_ROOT))
            self.assertEqual(
                r.returncode, 0,
                f"bootstrap must succeed when CODEX_HOME contains \\&: "
                f"{r.stderr or r.stdout}",
            )

            target = f"@{claude_dir}/SHARED.md"
            ad = Path(f"{claude_dir}/CLAUDE.md").read_text()
            self.assertIn(
                target, ad,
                f"CODEX_HOME with \\& must produce literal target import; got: {ad!r}",
            )
            # The corruption signature: matched text leaked into the import
            self.assertNotIn(
                "@~/.codex/AGENTS.md", ad,
                "default @~/.codex/AGENTS.md import was not replaced after "
                "rewrite (matched-text expansion would have leaked into the import)",
            )
        finally:
            shutil.rmtree(home, ignore_errors=True)

    # ----- Bootstrap: portability check scans source files, not installed -----
    # (Opus /wa /advice round 3 finding 2a.) With a non-default CODEX_HOME
    # under $HOME (e.g. $HOME/codex-alt), the rewired import legitimately
    # contains an absolute path. The portability check must NOT flag the
    # installed file; it must scan the source files under md_files/.
    def test_non_default_codex_home_passes_portability_check(self):
        home = tempfile.mkdtemp(prefix="md_bootstrap_portcheck_")
        try:
            codex_dir = f"{home}/codex-alt"
            claude_dir = f"{home}/claude"
            os.makedirs(codex_dir)
            os.makedirs(claude_dir)
            Path(f"{codex_dir}/AGENTS.md").write_text("# shared\n")
            Path(f"{claude_dir}/CLAUDE.md").write_text("# adapter\n@~/.codex/AGENTS.md\n")

            env = os.environ.copy()
            env["HOME"] = home
            env["CODEX_HOME"] = codex_dir
            env["CLAUDE_HOME"] = claude_dir

            r = _run(self.bootstrap, env=env, cwd=str(REPO_ROOT))
            self.assertEqual(
                r.returncode, 0,
                f"bootstrap must exit 0 on non-default CODEX_HOME under $HOME "
                f"(portability check must scan source files, not installed); "
                f"got rc={r.returncode}, stderr={r.stderr!r}, stdout={r.stdout!r}",
            )
            # The portable check should explicitly say "source files"
            self.assertIn(
                "source files", r.stdout,
                "portability check message must indicate it scanned source files",
            )
        finally:
            shutil.rmtree(home, ignore_errors=True)

    # ----- Scan: directory as file -> scan: ERROR (Codex Bug #3 regression) -----

    def test_scan_directory_not_false_clean(self):
        tmp = tempfile.mkdtemp(prefix="md_scan_dir_")
        try:
            as_dir = f"{tmp}/fakefile.md"
            os.makedirs(as_dir)  # Path is a directory; grep exits 2 on it.
            patched = self.scan.replace(
                "files=(md_files/AGENTS.shared.md md_files/CLAUDE.adapter.md md_files/CODEX.adapter.md)",
                f"files=({as_dir})",
            )
            r = _run(patched, env={}, cwd=tmp)
            self.assertIn(
                "ERROR", r.stdout + r.stderr,
                "scan on a directory path must print ERROR, not silently print "
                "'portable: clean' (Codex 2026-09-13 grep exit-2 swallowing)",
            )
            self.assertNotIn(
                "portable: clean", r.stdout,
                "scan on a directory path printed 'portable: clean' — false-positive "
                "regression of Codex 2026-09-13 finding #3",
            )
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def _git(cwd: str, *args: str) -> str:
    """Run git in ``cwd`` and return stdout, failing loudly on error."""
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


def _count_production_delta(repo: str, rev_range: str) -> tuple[int, int]:
    """Count (added, added+deleted) production lines for an explicit git range.

    Production classification here is deliberately simple and deterministic:
    ``*.py`` files count as production; anything else is non-production.
    """
    added = deleted = 0
    for record in _git(repo, "diff", "--numstat", rev_range).splitlines():
        parts = record.split("\t")
        if len(parts) != 3:
            continue
        a, d, path = parts
        if path.endswith(".py"):
            added += int(a)
            deleted += int(d)
    return added, added + deleted


class DivergentBaseRangeTests(unittest.TestCase):
    """The 150-line counters must use merge-base(base, head)..head, not two-dot.

    A base-only commit that deletes lines makes two-dot re-count the surviving
    ancestor lines as additions. That can push a 150-added-line PR over the
    trigger even though the PR itself only added 150 lines. This synthetic
    repository reproduces that divergence and checks both boundary cases.
    """

    def _write_named_lines(self, repo: str, name: str, count: int) -> None:
        body = "".join(f"{name}_{i} = {i}\n" for i in range(count))
        (Path(repo) / name).write_text(body)

    def test_merge_base_counter_excludes_reversed_base_only_commits(self):
        for added_lines, expected_trigger in ((150, False), (151, True)):
            with self.subTest(added_lines=added_lines):
                repo = tempfile.mkdtemp(prefix=f"md_divergent_{added_lines}_")
                try:
                    _git(repo, "init", "-b", "main")
                    _git(repo, "config", "user.email", "test@example.invalid")
                    _git(repo, "config", "user.name", "Test")

                    # Common ancestor C0: 10 production lines.
                    self._write_named_lines(repo, "shared.py", 10)
                    _git(repo, "add", "-A")
                    _git(repo, "commit", "-m", "common ancestor")

                    # Head branches from C0 and adds exactly N production lines.
                    _git(repo, "checkout", "-b", "head")
                    self._write_named_lines(repo, "feature.py", added_lines)
                    _git(repo, "add", "-A")
                    _git(repo, "commit", "-m", f"head adds {added_lines}")

                    # Base-only commit after divergence: delete 5 shared lines.
                    # Two-dot base..head will re-count them as additions.
                    _git(repo, "checkout", "main")
                    self._write_named_lines(repo, "shared.py", 5)
                    _git(repo, "add", "-A")
                    _git(repo, "commit", "-m", "base-only deletes 5 lines")

                    _git(repo, "checkout", "head")
                    merge_base = _git(repo, "merge-base", "main", "head").strip()
                    self.assertNotEqual(
                        merge_base,
                        _git(repo, "rev-parse", "main").strip(),
                        "fixture must keep main ahead of the merge base",
                    )

                    three_added, three_churn = _count_production_delta(
                        repo, f"{merge_base}..head"
                    )
                    two_added, two_churn = _count_production_delta(repo, "main..head")

                    self.assertEqual(three_added, added_lines)
                    self.assertEqual(three_churn, added_lines)
                    self.assertEqual(two_added, added_lines + 5)
                    self.assertEqual(two_churn, added_lines + 5)

                    self.assertEqual(three_added > 150, expected_trigger)
                    if added_lines == 150:
                        # The defect being guarded: two-dot counts 155 and
                        # would wrongly trigger; merge-base stays at 150.
                        self.assertTrue(two_added > 150)
                finally:
                    shutil.rmtree(repo, ignore_errors=True)


class BashBlockSelectorFailClosedTests(unittest.TestCase):
    """Marker selection must fail closed, never fall back to a position."""

    def test_zero_matches_raises_clear_error(self):
        with self.assertRaisesRegex(ValueError, r"found 0"):
            _find_unique_bash_block(["echo bootstrap", "echo scan"], "backup_and_write")

    def test_duplicate_matches_raises_clear_error(self):
        with self.assertRaisesRegex(ValueError, r"found 2"):
            _find_unique_bash_block(
                ["backup_and_write a", "backup_and_write b"], "backup_and_write"
            )

    def test_single_match_is_returned(self):
        self.assertEqual(
            _find_unique_bash_block(["other", "backup_and_write target"], "backup_and_write"),
            "backup_and_write target",
        )


@unittest.skipUnless(
    (SRC_DIR / "AGENTS.shared.md").exists() and README_PATH.exists(),
    "md_files/ policy files not present",
)
class SharedPolicyThreadRepairTests(unittest.TestCase):
    """PRRT_kwDOPhZE-s6tkNcl: the README presence command must actually return
    the 9 headings its table promises."""

    @classmethod
    def setUpClass(cls):
        cls.readme = README_PATH.read_text()
        cls.policy = (SRC_DIR / "AGENTS.shared.md").read_text()

    # ----- (a) README presence command returns exactly 9 -----

    def test_readme_presence_command_returns_nine_headings(self):
        match = re.search(r"^\$ (grep -cE .*)$", self.readme, re.MULTILINE)
        self.assertIsNotNone(match, "README autonomy-presence grep command is missing")
        result = subprocess.run(
            ["bash", "-c", match.group(1)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.strip(), "9",
            f"README presence command returned {result.stdout.strip()!r}, expected '9'",
        )

    def test_readme_presence_headings_exist_verbatim(self):
        headings = [line[3:] for line in self.policy.splitlines() if line.startswith("## ")]
        for required in (
            "Proportionality, evidence, and autonomous execution",
            "Editing shared policy or runtime adapters",
        ):
            self.assertTrue(
                any(h.startswith(required) for h in headings),
                f"README promises heading {required!r} but no such '## ' heading exists",
            )


@unittest.skipUnless(README_PATH.exists(), "md_files/README.md not present")
class CurrentSharedPolicyBootstrapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        blocks = _extract_bash_blocks(README_PATH.read_text())
        cls.bootstrap = _find_unique_bash_block(blocks, "backup_and_write")
        for source in ("AGENTS.shared.md", "CLAUDE.adapter.md"):
            cls.bootstrap = cls.bootstrap.replace(f"md_files/{source}", str(SRC_DIR / source))
        cls.bootstrap = cls.bootstrap.replace("md_files/CODEX.adapter.md", str(SRC_DIR / "CODEX.adapter.md"))
        helper = ".claude/skills/up/scripts/sync_shared_policy.py"
        cls.bootstrap = cls.bootstrap.replace(helper, str(REPO_ROOT / helper))
        cls.scan = _find_unique_bash_block(blocks, "portable: clean")

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="md_policy_home_")
        self.addCleanup(temp.cleanup)
        self.home = temp.name
        self.codex = Path(self.home) / "codex home"
        self.claude = Path(self.home) / ".claude"
        self.gemini = Path(self.home) / ".gemini"
        self.pi = Path(self.home) / ".pi/agent"
        self.env = os.environ.copy()
        for key in ("CLAUDE_CONFIG_DIR", "PI_CODING_AGENT_DIR", "OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR",
                    "OPENCODE_CONFIG_CONTENT", "HERMES_HOME", "XDG_CONFIG_HOME"):
            self.env.pop(key, None)
        self.env.update(HOME=self.home, CODEX_HOME=str(self.codex), CLAUDE_HOME=str(self.claude))

    def install(self, script=None):
        return _run(script or self.bootstrap, self.env, str(REPO_ROOT))

    def test_bootstrap_rejects_file_as_runtime_directory_before_writes(self):
        script = 'export PI_CODING_AGENT_DIR="$HOME/.gemini/GEMINI.md"\n' + self.bootstrap
        result = self.install(script)
        self.assertNotEqual(result.returncode, 0)
        for path in (self.codex, self.claude, self.gemini):
            self.assertFalse(path.exists(), path)

    def test_prospective_case_aliases_obey_volume_semantics(self):
        root = Path(self.home)
        (root / "VolumeProbe").touch()
        insensitive = (root / "volumeprobe").exists()
        for name in (".codex/CODEXA", ".claude/RULES"):
            with self.subTest(name=name):
                home = root / name.split("/")[1]
                home.mkdir()
                env = dict(self.env, HOME=str(home), CODEX_HOME=str(home / name),
                           CLAUDE_HOME=str(home / ".claude"))
                result = _run(self.bootstrap, env, str(REPO_ROOT))
                if insensitive:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse((home / name).exists())
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertTrue((home / name / "AGENTS.md").is_file())

    def test_relative_pi_owner_survives_bootstrap(self):
        self.claude.mkdir()
        (self.claude / "SHARED.md").write_text("previous\n")
        self.pi.mkdir(parents=True)
        link = self.pi / "AGENTS.md"
        link.symlink_to("../../.claude/SHARED.md")
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(os.readlink(link), "../../.claude/SHARED.md")
        self.assertTrue(link.samefile(self.claude / "SHARED.md"))

    def test_invalid_late_destination_preserves_existing_guide(self):
        self.codex.mkdir()
        guide = self.codex / "AGENTS.md"
        guide.write_text("original")
        (self.gemini / "GEMINI.md").mkdir(parents=True)
        self.assertNotEqual(self.install().returncode, 0)
        self.assertEqual(guide.read_text(), "original")

    def test_fresh_bootstrap_generates_shared_runtime_files(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        shared = (self.claude / "SHARED.md").read_text()
        self.assertEqual(shared, (SRC_DIR / "AGENTS.shared.md").read_text())
        self.assertIn("@~/.claude/SHARED.md", (self.claude / "CLAUDE.md").read_text())
        for generated in ((self.codex / "AGENTS.md").read_text(), (self.gemini / "GEMINI.md").read_text()):
            self.assertIn("<!-- BEGIN SHARED: ~/.claude/SHARED.md -->", generated)
            self.assertIn(shared.strip(), generated)
            self.assertIn("<!-- END SHARED: ~/.claude/SHARED.md -->", generated)
        self.assertEqual(os.readlink(self.pi / "AGENTS.md"), str(self.claude / "SHARED.md"))
        self.assertIn("effective lines", result.stdout)

    def test_bootstrap_rejects_implicit_codexa_profile(self):
        result = self.install('export PI_CODING_AGENT_DIR="$HOME/.codex/codexa/child"\n' + self.bootstrap)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("codexa startup file missing", result.stderr)
        self.assertFalse((Path(self.home) / ".codex/codexa").exists())

    def test_bootstrap_preserves_deactivated_cursor_owner(self):
        self.claude.mkdir()
        adapter = self.claude / "CLAUDE.md"
        original = "---\nalwaysApply: true\n---\nSee ~/.claude/SHARED.md\n"
        adapter.write_text(original)
        rules = Path(self.home) / ".cursor/rules"
        rules.mkdir(parents=True)
        (rules / "env-preferences.mdc").symlink_to(adapter)
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Cursor", result.stderr)
        self.assertEqual(adapter.read_text(), original)
        self.assertFalse((self.codex / "AGENTS.md").exists())

    def test_crlf_bootstrap_passes_installed_audit(self):
        source = SRC_DIR / "AGENTS.shared.md"
        crlf = Path(self.home) / "shared-crlf.md"
        crlf.write_bytes(source.read_text().replace("\n", "\r\n").encode())
        result = self.install(self.bootstrap.replace(str(source), str(crlf)))
        self.assertEqual(result.returncode, 0, result.stderr)
        helper = REPO_ROOT / ".claude/skills/up/scripts/sync_shared_policy.py"
        check = subprocess.run(["python3", str(helper), "--check"], env=self.env,
                               capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    def test_bootstrap_checks_created_workspace(self):
        root = Path(self.home) / ".hermes"
        root.mkdir()
        (root / "SOUL.md").write_text("See ~/.claude/SHARED.md\n")
        result = self.install('export PI_CODING_AGENT_DIR="$HOME/.hermes/workspace"\n' + self.bootstrap)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("USER.md", result.stderr)
        self.assertFalse((self.codex / "AGENTS.md").exists())

    def test_bootstrap_cannot_activate_a_dangling_home_alias(self):
        for name in ("AGENTS.md", "AGENTS.override.md", "agents.md"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as home:
                root = Path(home)
                guide = root / ".codex/AGENTS.md"
                alias = root / name
                alias.symlink_to(guide)
                env = dict(self.env, HOME=home, CODEX_HOME=str(guide.parent),
                           CLAUDE_HOME=str(root / ".claude"))
                result = _run(self.bootstrap, env, str(REPO_ROOT))
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(alias.is_symlink())
                self.assertFalse(alias.exists())
                self.assertFalse(guide.exists())
                self.assertFalse((root / ".claude/SHARED.md").exists())
                self.assertFalse((root / ".gemini/GEMINI.md").exists())

    def test_new_guide_cannot_become_a_rule_through_a_linked_directory(self):
        rules = self.claude / "rules"
        rules.mkdir(parents=True)
        self.codex.mkdir()
        (rules / "alias").symlink_to(self.codex, target_is_directory=True)
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.codex / "AGENTS.md").exists())
        self.assertFalse((self.claude / "SHARED.md").exists())

    def test_new_codex_destination_cannot_become_a_claude_rule(self):
        rules = self.claude / "rules"
        self.env["CODEX_HOME"] = str(rules)
        result = self.install()
        self.assertFalse((rules / "AGENTS.md").exists())
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.claude / "SHARED.md").exists())
        self.assertFalse((self.gemini / "GEMINI.md").exists())

    def test_local_rules_can_exhaust_the_combined_budget_before_install(self):
        for directory in (self.claude / "rules", self.gemini / "config/rules"):
            with self.subTest(directory=directory):
                directory.mkdir(parents=True)
                rule = directory / "local.md"
                rule.write_text("---\ntrigger: always_on\n---\n" + "x\n" * 195)
                self.assertNotEqual(self.install().returncode, 0)
                self.assertFalse((self.codex / "AGENTS.md").exists())
                rule.write_text("")

    def test_refuses_to_overwrite_minimal_profile(self):
        isolated = Path(self.home) / ".codex/codexa"
        isolated.mkdir(parents=True)
        guide = isolated / "AGENTS.md"
        guide.write_text("minimal")
        self.env["CODEX_HOME"] = str(isolated)
        self.assertNotEqual(self.install().returncode, 0)
        self.assertEqual(guide.read_text(), "minimal")

    def test_custom_homes_preserve_override_and_idempotent_files(self):
        override = self.codex / "AGENTS.override.md"
        self.codex.mkdir(parents=True)
        override.write_text("local Codex override ~/.claude/SHARED.md\n")
        first = self.install()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(override.read_text(), "local Codex override ~/.claude/SHARED.md\n")
        targets = (self.codex / "AGENTS.md", self.claude / "SHARED.md", self.claude / "CLAUDE.md")
        mtimes = [path.stat().st_mtime_ns for path in targets]
        second = self.install()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(mtimes, [path.stat().st_mtime_ns for path in targets])
        self.assertIn(str(override), second.stdout)

    def test_linked_rule_prevents_oversize_install(self):
        guide = self.codex / "AGENTS.md"
        guide.parent.mkdir()
        guide.write_text("local\n")
        rules = self.claude / "rules"
        rules.mkdir(parents=True)
        (rules / "linked.md").symlink_to(guide)
        self.assertNotEqual(self.install().returncode, 0)
        self.assertEqual(guide.read_text(), "local\n")
        self.assertFalse((self.claude / "SHARED.md").exists())

    def test_private_guide_modes_survive_initial_and_repeat_install(self):
        guides = [self.codex / "AGENTS.md", self.gemini / "GEMINI.md"]
        for guide in guides:
            guide.parent.mkdir(parents=True, exist_ok=True)
            guide.write_text("private\n")
            guide.chmod(0o600)
        for _ in range(2):
            result = self.install()
            self.assertEqual(result.returncode, 0, result.stderr)
            for guide in guides:
                self.assertEqual(guide.stat().st_mode & 0o777, 0o600)

    def test_divergent_files_are_backed_up_before_replacement(self):
        originals = ((self.claude / "SHARED.md", "shared local\n"), (self.claude / "CLAUDE.md", "Claude local\n"), (self.codex / "AGENTS.md", "Codex local\n"), (self.gemini / "GEMINI.md", "Gemini local\n"))
        for path, content in originals:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        for directory, expected in ((self.claude, {"shared local\n", "Claude local\n"}), (self.codex, {"Codex local\n"}), (self.gemini, {"Gemini local\n"})):
            backups = list(directory.glob("*.bak.*"))
            self.assertEqual({backup.read_text() for backup in backups}, expected)

    def test_missing_source_aborts_before_changing_destinations(self):
        self.claude.mkdir(parents=True)
        destination = self.claude / "SHARED.md"
        destination.write_text("preserve\n")
        broken = self.bootstrap.replace(str(SRC_DIR / "AGENTS.shared.md"), "/missing/AGENTS.shared.md")
        result = self.install(broken)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(destination.read_text(), "preserve\n")
        self.assertEqual(list(self.claude.glob("*.bak.*")), [])

    def test_portability_scan_checks_source_templates(self):
        result = _run(self.scan, {}, str(REPO_ROOT))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("portable: clean", result.stdout)


if __name__ == "__main__":
    unittest.main()
