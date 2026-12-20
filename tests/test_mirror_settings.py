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


def test_linux_run_lease():
    """Lease each Linux mirror run through supervisor exit on a private Scratch fixture."""
    import json, os, shutil, sys, tempfile, time
    case = unittest.TestCase()
    if sys.platform != "linux":
        raise unittest.SkipTest("linux-mirror run lease fixture requires Linux with diskm, tmux and fuse2fs")
    import fcntl
    root = Path(__file__).resolve().parents[1]
    source = (root / ".claude/skills/linux-mirror/SKILL.md").read_text()
    step4 = source[source.index("### 4. Remote checkout"):]
    block = step4[step4.index("REL_PATH_B64="):]
    block = block[:block.index("\n```") + 1]
    diskm, tmux = shutil.which("diskm"), shutil.which("tmux")
    case.assertTrue(diskm and tmux, "real diskm and tmux are required")
    docs = [json.loads(p.read_text()) for p in (Path.home() / ".config/disk-magician/config.json", Path.home() / ".config/disk-magician/linux-scratch.json") if p.exists()]
    sc = [d.get("volumes", {}).get("classes", {}).get("scratch", {}) for d in docs]
    pick = lambda key, fallback: next((s[key] for s in sc if s.get(key)), fallback)
    bundled = Path.home() / ".local/libexec/diskm-fuse2fs"
    fuse2fs = pick("fuse2fs_bin", shutil.which("fuse2fs") or str(bundled / "usr/bin/fuse2fs"))
    if not os.path.exists(fuse2fs) and (bundled / "usr/bin/fuse2fs").exists():
        fuse2fs = str(bundled / "usr/bin/fuse2fs")
    mkfs, blkid = "/usr/sbin/mkfs.ext4", "/usr/sbin/blkid"
    fusermount = shutil.which("fusermount3") or shutil.which("fusermount") or "/usr/bin/fusermount3"
    tmp = Path(tempfile.mkdtemp(prefix="lm-lease-")).resolve()
    mnt, image, seed = tmp / "scratch", tmp / "scratch.ext4", tmp / "seed"
    for d in (mnt, seed):
        d.mkdir()
    envs, mounted = [], False
    wait = lambda fn, what, timeout=20: next((v for _ in range(int(timeout / 0.05)) if (time.sleep(0.05) or True) and (v := fn())), None) or case.fail(f"timed out waiting for {what}")
    try:
        with open(image, "wb") as h:
            h.truncate(1 << 30)
        subprocess.run([mkfs, "-F", "-q", "-L", "diskm-scratch", "-E", f"root_owner={os.getuid()}:{os.getgid()}", "-d", str(seed), str(image)], check=True, capture_output=True)
        uuid = subprocess.check_output([blkid, "-s", "UUID", "-o", "value", str(image)], text=True).strip().lower()
        state, cfg = tmp / "state", tmp / "config.json"
        (state / "volumes").mkdir(parents=True)
        os.chmod(state, 0o700)
        cfg.write_text(json.dumps({"volumes": {"swap_headroom_gb": 40, "alarm_floor_gb": 20, "encryption": "none", "classes": {"scratch": {"name": "diskm-scratch", "quota_gb": 1, "image_path": str(image), "mountpoint": str(mnt), "backend": "fuse"}}}}))
        (state / "volumes/registry.json").write_text(json.dumps({"schema_version": 1, "volumes": {"scratch": {"class": "scratch", "state": "active", "image_path": str(image), "mountpoint": str(mnt), "quota_bytes": 1 << 30, "filesystem_uuid": uuid, "name": "diskm-scratch"}}}))
        lib_path = pick("fuse2fs_library_path", "")
        if not lib_path:
            libs = sorted(bundled.glob("lib/*-linux-gnu/libfuse*")) or sorted(bundled.glob("lib/**/libfuse*"))
            lib_path = str(libs[0].parent) if libs else ""
        log = open(tmp / "fuse.log", "w")
        subprocess.Popen([fuse2fs, "-o", "noatime", str(image), str(mnt)], env={**os.environ, **({"LD_LIBRARY_PATH": lib_path} if lib_path else {})}, stdout=log, stderr=subprocess.STDOUT)
        mounted = bool(wait(lambda: any(str(mnt) in l and str(image) in l and " - fuse.ext4 " in l for l in Path("/proc/self/mountinfo").read_text().splitlines()), "test Scratch mount"))
        origin = tmp / "origin"
        subprocess.run(["git", "init", "-q", "-b", "branch-a", str(origin)], check=True)
        (origin / "seed.txt").write_text("seed\n")
        subprocess.run(["git", "-C", str(origin), "add", "seed.txt"], check=True)
        subprocess.run(["git", "-C", str(origin), "-c", "user.name=fixture", "-c", "user.email=f@example.test", "commit", "-q", "-m", "seed"], check=True)
        subprocess.run(["git", "-C", str(origin), "branch", "branch-b"], check=True)
        sha = subprocess.check_output(["git", "-C", str(origin), "rev-parse", "HEAD"], text=True).strip()
        home, bin_dir, tmpdir = tmp / "home", tmp / "bin", tmp / "tmpdir"
        for d in (home, bin_dir, tmpdir):
            d.mkdir()
        pi = bin_dir / "pi"
        pi.write_text(
            '#!/bin/bash\nif [ "$INSTANT_FAILURE" = yes ]; then exit 42; fi\n'
            'touch "$HOME/child_started"\n'
            'bash -c \'printf "%s\\n" "$OUTPUT_ROOT" "$CLAUDE_CODE_TMPDIR" "$PYTEST_DEBUG_TEMPROOT" "$TMPDIR"\' > "$OUTPUT_ROOT/nested.txt"\n'
            'if [ "$(git -C "$PWD" branch --show-current)" = branch-a ]; then read -r x; exit 42; fi\n'
            'while [ ! -e "$OUTPUT_ROOT/release" ]; do sleep 0.05; done\nexit 0\n')
        pi.chmod(0o755)
        host_env = tmp / "host-bash-env.sh"
        host_env.write_text(f'export OUTPUT_ROOT="{tmp}/host-output"\nexport CLAUDE_CODE_TMPDIR="{tmp}/host-output"\nexport PYTEST_DEBUG_TEMPROOT="{tmp}/host-output"\n')
        tmain = tmp / "tmux-main"
        tmain.mkdir(mode=0o700)
        base = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
        base.update(HOME=str(home), PATH=f"{bin_dir}:{os.environ['PATH']}", DISK_MAGICIAN_CONFIG=str(cfg), DISK_MAGICIAN_STATE_DIR=str(state), DISK_MAGICIAN_DELETION_LOG=str(tmp / "deletions.log"), DISKM_SCRATCH=str(mnt), BASH_ENV=str(host_env), TMPDIR=str(tmpdir), TMUX_TMPDIR=str(tmain))
        envs.append(base)

        def boot(env, branch):
            script = ("set -e\nssh() { shift; \"$@\"; }\nSSH_ARGS=() SSH_TARGET=fixture\n"
                      f"REL_PATH=repo BRANCH={branch} REMOTE_URL='{origin}' CONTEXT='handoff'\n"
                      f"AGENT_CLI=pi INTENDED_SHA={sha} target_model=vendor/selected target_effort=high\n" + block)
            return subprocess.run(["bash", "-c", script], env=env, text=True, capture_output=True)

        def tmx(env, *args):
            return subprocess.run([tmux, *args], env=env, text=True, capture_output=True).stdout.strip()

        def ready(res):
            case.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            lines = [l for l in res.stdout.splitlines() if l.startswith(("READY:", "RESUMED:"))]
            case.assertEqual(len(lines), 1, res.stdout + res.stderr)
            return lines[0].split(":")

        def opt(env, sess):
            return tmx(env, "show-option", "-qv", "-t", sess, "@mirror-output-root")

        def lease(path):
            out = subprocess.run([diskm, "scratch-lease", path], env=base, text=True, capture_output=True)
            case.assertEqual(out.returncode, 0, out.stderr)
            return json.loads(out.stdout)

        def pane(env, sess, fmt):
            value = tmx(env, "display-message", "-p", "-t", f"={sess}:", fmt)
            if fmt == "#{pane_dead_status}" and not value:
                # Query both exit and signal fields on the same pane.
                report = tmx(env, "display-message", "-p", "-t", f"={sess}:", "#{pane_dead_status}|#{pane_dead_signal}")
                if report and report.split("|")[-1]:
                    case.fail("pane died by signal: " + report)
                return report.partition("|")[0]
            return value

        a, b = ready(boot(base, "branch-a")), ready(boot(base, "branch-b"))
        a_sess, b_sess = a[1], b[1]
        a_root, b_root = opt(base, a_sess), opt(base, b_sess)
        runs = os.path.realpath(str(mnt / "runs"))
        case.assertEqual(a[3], a_root, "LM_SHARED_OUTPUT")
        case.assertEqual((a_root != b_root, a_root.startswith(runs + os.sep), b_root.startswith(runs + os.sep)), (True, True, True), "LM_SHARED_OUTPUT")
        for sess, run in ((a_sess, a_root), (b_sess, b_root)):
            data = lease(run)
            case.assertEqual((data["lease"]["kind"], data["lease"]["filepath"], data["finish"], data["owner_process_state"], data["lease"]["owner"]["pid"]), ("build", run, None, "live", int(pane(base, sess, "#{pane_pid}"))))
            case.assertTrue(os.path.exists(f"/proc/{data['lease']['owner']['pid']}"))
            case.assertEqual(pane(base, sess, "#{pane_dead}"), "0")
            case.assertEqual(wait(lambda: (Path(run) / "nested.txt").read_text().splitlines() if (Path(run) / "nested.txt").exists() else None, f"nested Bash output under {run}"), [run, run, run, str(tmpdir)])
        # An unfinished lease belonging to another live pane cannot authorize resume.
        tmx(base, "set-option", "-t", a_sess, "@mirror-output-root", b_root)
        tmx(base, "set-option", "-t", a_sess, "@mirror-running-root", b_root)
        tmx(base, "set-option", "-t", a_sess, "@mirror-accepted-root", b_root)
        mismatch = boot(base, "branch-a")
        case.assertNotEqual(mismatch.returncode, 0)
        case.assertNotIn("RESUMED:", mismatch.stdout)
        tmx(base, "set-option", "-t", a_sess, "@mirror-output-root", a_root)
        tmx(base, "set-option", "-t", a_sess, "@mirror-running-root", a_root)
        tmx(base, "set-option", "-u", "-t", a_sess, "@mirror-accepted-root")
        pending = boot(base, "branch-a")
        case.assertNotEqual(pending.returncode, 0)
        case.assertNotIn("RESUMED:", pending.stdout)
        tmx(base, "set-option", "-t", a_sess, "@mirror-accepted-root", a_root)
        resumed = boot(base, "branch-a")
        case.assertEqual(ready(resumed)[0], "RESUMED")
        case.assertEqual(ready(resumed)[3], a_root)
        case.assertIsNone(lease(a_root)["finish"])
        tmx(base, "send-keys", "-t", f"={a_sess}:", "Enter")
        wait(lambda: pane(base, a_sess, "#{pane_dead}") == "1", "A exit")
        case.assertEqual(wait(lambda: pane(base, a_sess, "#{pane_dead_status}"), "pane exit status"), "42")
        case.assertEqual(wait(lambda: lease(a_root)["finish"], "A finish")["outcome"], "abandoned")
        dead = boot(base, "branch-a")
        case.assertNotEqual(dead.returncode, 0)
        case.assertNotIn("RESUMED:", dead.stdout)
        case.assertIsNone(lease(b_root)["finish"])
        case.assertEqual(pane(base, b_sess, "#{pane_dead}"), "0")
        (Path(b_root) / "release").touch()
        wait(lambda: pane(base, b_sess, "#{pane_dead}") == "1", "B exit")
        case.assertEqual(wait(lambda: pane(base, b_sess, "#{pane_dead_status}"), "pane exit status"), "0")
        case.assertEqual(wait(lambda: lease(b_root)["finish"], "B finish")["outcome"], "completed")
        for sess in (a_sess, b_sess):
            subprocess.run([tmux, "kill-session", "-t", f"={sess}"], env=base, capture_output=True)
        old = time.time() - 13 * 3600
        for dirpath, dirnames, filenames in list(os.walk(b_root))[::-1]:
            for name in [dirpath] + [os.path.join(dirpath, n) for n in dirnames + filenames]:
                os.utime(name, (old, old), follow_symlinks=False)
        s = ready(boot(base, "branch-a"))
        a2_sess, a2_target, a2_root = s[1], s[2], s[3]
        case.assertEqual(opt(base, a2_sess), a2_root)
        case.assertNotEqual(a2_root, a_root)
        case.assertTrue(a2_root.startswith(runs + os.sep))
        case.assertEqual((lease(a2_root)["owner_process_state"], lease(a2_root)["finish"]), ("live", None))
        dirty = Path(a2_target) / "dirty.txt"
        dirty.write_text("uncommitted mirror work\n")
        allowed = {"lost+found", "mirrors", "mirror-output", "runs"}
        case.assertEqual(sorted(p.name for p in mnt.iterdir() if p.name not in allowed), [], "refuse live test Scratch volume")
        live = pick("mountpoint", "")
        if live:
            case.assertNotEqual(os.path.realpath(str(mnt)), os.path.realpath(live), "refuse live test Scratch volume")
        sweep = subprocess.run([diskm, "scratch-sweep", "--expired", "--root", "scratch", "--min-hours", "12", "--path", b_root, "--clean"], env=base, text=True, capture_output=True)
        case.assertEqual(sweep.returncode, 0, sweep.stdout + sweep.stderr)
        case.assertEqual((Path(b_root).exists(), Path(a2_root).is_dir(), lease(a2_root)["owner_process_state"], lease(a2_root)["finish"], bool(list(Path(a2_root).glob(".mirror-bash-env.*"))), dirty.exists()), (False, True, "live", None, True, True))
        ck = lambda v: subprocess.check_output(["sh", "-c", 'printf %s "$1" | cksum | cut -d" " -f1', "sh", v], text=True).strip()
        fd = os.open(mnt / "mirror-output" / ck("repo") / ck("branch-a"), os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)
        marker = home / "child_started"
        marker.unlink(missing_ok=True)
        wrong = mnt / "runs" / "wrong-mount"
        wrong.symlink_to(home, target_is_directory=True)
        wrong_bin, twrong = tmp / "wrong-bin", tmp / "tmux-wrong"
        wrong_bin.mkdir()
        twrong.mkdir(mode=0o700)
        os.symlink(bin_dir / "pi", wrong_bin / "pi")
        shim = wrong_bin / "diskm"
        shim.write_text(f"#!/bin/sh\nif [ \"$1\" = scratch-new ]; then printf '%s\\n' '{wrong}'; exit 0; fi\nexec '{diskm}' \"$@\"\n")
        shim.chmod(0o755)
        wrong_env = {**base, "PATH": f"{wrong_bin}:{base['PATH']}", "TMUX_TMPDIR": str(twrong)}
        envs.append(wrong_env)
        original_shim = shim.read_text()
        shim.write_text(original_shim.replace(str(wrong), a2_root))
        foreign = boot(wrong_env, "branch-b")
        case.assertIn("supervisor did not publish", foreign.stderr)
        case.assertEqual(foreign.returncode, 75)
        case.assertFalse(marker.exists())
        case.assertIsNone(lease(a2_root)["finish"], "foreign lease was abandoned")
        case.assertEqual(ready(boot(base, "branch-a"))[3], a2_root)
        tmx(base, "send-keys", "-t", f"={a2_sess}:", "Enter")
        case.assertEqual(wait(lambda: lease(a2_root)["finish"], "own finish")["outcome"], "abandoned")
        subprocess.run([tmux, "kill-server"], env=wrong_env, check=True)
        shim.write_text(original_shim)
        rejected = boot(wrong_env, "branch-b")
        case.assertNotEqual(rejected.returncode, 0, rejected.stdout + rejected.stderr)
        case.assertIn("supervisor did not publish", rejected.stderr)
        case.assertFalse(marker.exists(), "child launched despite wrong mount rejection")

        # The pane shell is still alive during finish, but its CLI is gone.
        subprocess.run([tmux, "kill-server"], env=wrong_env, check=True)
        failing_env = {**wrong_env, "INSTANT_FAILURE": "yes"}
        finishing, finish_gate = tmp / "finishing", tmp / "allow-finish"
        shim.write_text(f"""#!/bin/sh
if [ "$1" = scratch-finish ]; then
  touch "{finishing}"
  while [ ! -e "{finish_gate}" ]; do sleep 0.05; done
fi
exec "{diskm}" "$@"
""")
        tmux_shim = wrong_bin / "tmux"
        tmux_shim.write_text(f"""#!/bin/bash
if [[ "$1" = set-option && "$*" = *"@mirror-running-root finished" ]]; then
  touch "{tmp}/failed-finish-write"
  exit 1
fi
exec "{tmux}" "$@"
""")
        tmux_shim.chmod(0o755)
        failed = boot(failing_env, "branch-b")
        wait(finishing.exists, "slow lease finish")
        case.assertTrue((tmp / "failed-finish-write").exists())
        during_finish = boot(failing_env, "branch-b")
        finish_gate.touch()
        case.assertNotEqual(failed.returncode, 0, failed.stdout)
        case.assertNotEqual(during_finish.returncode, 0, during_finish.stdout)
        case.assertNotIn("READY:", failed.stdout)
        case.assertNotIn("RESUMED:", during_finish.stdout)
        case.assertEqual(wait(lambda: lease(opt(wrong_env, b_sess))["finish"], "failed finish")["outcome"], "abandoned")

        # Freeze the pane after acceptance, immediately before its dispatch
        # claim. A terminal bootstrap failure must win against the late pane.
        subprocess.run([tmux, "kill-server"], env=wrong_env, check=True)
        stall, unblock = tmp / "claim-stalled", tmp / "allow-claim"
        tmux_shim = wrong_bin / "tmux"
        tmux_shim.write_text(f"""#!/bin/bash
if [[ "$1" = set-option && "$*" = *"@mirror-running-root cancelled" ]]; then
  touch "{tmp}/failed-cancel-write"
  exit 1
fi
if [[ -n "$TMUX_PANE" && "$1" = set-option && "$*" = *"@mirror-running-root /"* ]]; then
  touch "{stall}"
  while [ ! -e "{unblock}" ]; do sleep 0.05; done
fi
exec "{tmux}" "$@"
""")
        tmux_shim.chmod(0o755)
        stalled = boot(wrong_env, "branch-b")
        wait(stall.exists, "paused supervisor")
        case.assertTrue((tmp / "failed-cancel-write").exists())
        case.assertNotEqual(stalled.returncode, 0)
        stalled_root = opt(wrong_env, b_sess)
        unblock.touch()
        wait(lambda: marker.exists() or lease(stalled_root)["finish"], "settled dispatch")
        case.assertFalse(marker.exists(), "handoff launched after terminal failure")
        case.assertEqual(lease(stalled_root)["finish"]["outcome"], "abandoned")

        # Hold allocation until the bootstrap has returned failure. The pane
        # must abandon its late lease without executing the queued prompt.
        subprocess.run([tmux, "kill-server"], env=wrong_env, check=True)
        gate = tmp / "resume-allocation"
        shim.write_text(f"""#!/bin/sh
if [ "$1" = scratch-new ]; then
  while [ ! -e "{gate}" ]; do sleep 0.05; done
fi
exec "{diskm}" "$@"
""")
        late = boot(wrong_env, "branch-b")
        case.assertEqual(late.returncode, 75, late.stdout + late.stderr)
        case.assertIn("supervisor did not publish", late.stderr)
        gate.touch()
        late_root = wait(lambda: opt(wrong_env, b_sess), "delayed output")
        case.assertEqual(wait(lambda: lease(late_root)["finish"], "late finish")["outcome"], "abandoned")
        case.assertFalse(marker.exists(), "child launched after failed bootstrap")

        # Pause after the successful set-if-absent, let bootstrap exit, then
        # prove its READY receipt remains valid and dispatch proceeds once.
        subprocess.run([tmux, "kill-server"], env=wrong_env, check=True)
        claimed, go = tmp / "claimed", tmp / "run-claimed"
        tmux_shim.write_text(f"""#!/bin/bash
if [[ -n "$TMUX_PANE" && "$1" = set-option && "$*" = *"@mirror-running-root /"* ]]; then
  "{tmux}" "$@" || exit 1
  touch "{claimed}"
  while [ ! -e "{go}" ]; do sleep 0.05; done
  exit 0
fi
exec "{tmux}" "$@"
""")
        accepted = ready(boot(wrong_env, "branch-b"))
        case.assertEqual(accepted[0], "READY")
        wait(claimed.exists, "confirmed launch claim")
        case.assertFalse(marker.exists())
        go.touch()
        wait(lambda: marker.exists() or lease(accepted[3])["finish"], "post-claim dispatch")
        case.assertTrue(marker.exists(), "accepted launch was abandoned after READY")
        case.assertEqual(ready(boot(wrong_env, "branch-b"))[0], "RESUMED")
        (Path(accepted[3]) / "release").touch()
        case.assertEqual(wait(lambda: lease(accepted[3])["finish"], "successful finish")["outcome"], "completed")
    finally:
        for env in envs:
            subprocess.run([tmux, "kill-server"], env=env, capture_output=True)
        if mounted or os.path.ismount(mnt):
            for _ in range(50):
                if subprocess.run([fusermount, "-u", str(mnt)], capture_output=True).returncode == 0:
                    break
                time.sleep(0.1)
            case.assertFalse(os.path.ismount(mnt), "fixture still mounted")
        shutil.rmtree(tmp, ignore_errors=True)
