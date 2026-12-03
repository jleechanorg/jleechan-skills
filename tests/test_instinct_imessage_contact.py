"""Tests for the iMessage-only /instinct skill and fail-closed peer config.

Verifies:
- Undeclared peers fail closed (exit 5) across bridge and instinct.mjs.
- Machine-local ~/.config/instinct/config.json fallback (via INSTINCT_CONFIG_FILE).
- INSTINCT_IMSG_CONTACT env var precedence over config.json.
- Single-peer guard (--contact-handle cannot retarget) and self-send guard (exit 8).
- --dry-run wire verification without message delivery.
- Complete removal of WhatsApp / Playwright / Chrome profile code and fast failure
  (exit 2) when INSTINCT_TRANSPORT=whatsapp is passed.
"""

from __future__ import annotations

import json
import os
import platform
import re
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTINCT = ROOT / ".claude" / "skills" / "instinct"
SCRIPT = INSTINCT / "scripts" / "instinct.mjs"
BRIDGE = INSTINCT / "scripts" / "imsg-bridge.sh"
SKILL = INSTINCT / "SKILL.md"

_IS_MACOS = platform.system() == "Darwin"
_PEER = "+15550100"
_OTHER = "+15555550199"  # NANP 555 block: never a real contact
_MACOS_ONLY = unittest.skipUnless(
    _IS_MACOS, "iMessage bridge is macOS-only; its platform guard exits 3 first"
)

_ENV_KEYS = (
    "INSTINCT_IMSG_CONTACT",
    "IMSG_CONTACT_HANDLE",
    "INSTINCT_IMSG_BRIDGE",
    "INSTINCT_TRANSPORT",
    "INSTINCT_CONTACT",
    "INSTINCT_READ_THEIRS",
    "INSTINCT_CONFIG_FILE",
    "INSTINCT_SELF",
    "IMSG_CHAT_DB",
)


def _clean_env(**overrides: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _ENV_KEYS}
    # Isolate tests from any real ~/.config/instinct/config.json on the host.
    env["INSTINCT_CONFIG_FILE"] = "/nonexistent/instinct-test-config.json"
    env.update(overrides)
    return env


def _bridge(*argv: str, **overrides: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["/bin/bash", str(BRIDGE), *argv],
        capture_output=True,
        text=True,
        env=_clean_env(**overrides),
        timeout=60,
        check=False,
    )


def _mjs(*argv: str, **overrides: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["node", str(SCRIPT), *argv],
        capture_output=True,
        text=True,
        env=_clean_env(**overrides),
        timeout=60,
        check=False,
    )


class tempfile_message:  # noqa: N801 - used as a context manager, not a class
    """Write a throwaway message file for send-path tests."""

    def __init__(self, text: str) -> None:
        self._text = text

    def __enter__(self) -> Path:
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".txt", delete=False, encoding="utf-8"
        )
        handle.write(self._text)
        handle.close()
        self._path = Path(handle.name)
        return self._path

    def __exit__(self, *_exc: object) -> None:
        self._path.unlink(missing_ok=True)


def _create_synthetic_chat_db(
    db_path: Path,
    peer_handle: str,
    *,
    self_caller_id: str = "+15550009999",
    messages: list[tuple[int, int, str]] | None = None,
) -> None:
    """Create a minimal Messages-compatible sqlite DB for read/dry-run tests."""
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(
            """
            CREATE TABLE chat (
                ROWID INTEGER PRIMARY KEY,
                chat_identifier TEXT NOT NULL
            );
            CREATE TABLE message (
                ROWID INTEGER PRIMARY KEY,
                text TEXT,
                is_from_me INTEGER NOT NULL,
                date INTEGER NOT NULL,
                destination_caller_id TEXT,
                is_delivered INTEGER DEFAULT 1
            );
            CREATE TABLE chat_message_join (
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL
            );
            """
        )
        conn.execute("INSERT INTO chat (ROWID, chat_identifier) VALUES (1, ?)", (peer_handle,))
        rows = messages if messages is not None else [
            (1, 1, "VERDICT: PASS|FAIL please reply"),
            (2, 0, "first peer reply"),
            (3, 1, "our follow-up"),
            (4, 0, "second peer reply VERDICT: PASS"),
        ]
        for idx, (rowid, is_from_me, text) in enumerate(rows, start=1):
            conn.execute(
                "INSERT INTO message (ROWID, text, is_from_me, date, destination_caller_id) "
                "VALUES (?, ?, ?, ?, ?)",
                (rowid, text, is_from_me, 700_000_000_000_000_000 + idx * 1_000_000_000, self_caller_id),
            )
            conn.execute(
                "INSERT INTO chat_message_join (chat_id, message_id) VALUES (1, ?)",
                (rowid,),
            )
        conn.commit()
    finally:
        conn.close()


class UndeclaredPeerTest(unittest.TestCase):
    """Both bridge and instinct.mjs fail closed when no peer is configured."""

    @_MACOS_ONLY
    def test_bridge_refuses_probe_without_a_declared_peer(self) -> None:
        result = _bridge("probe")
        self.assertEqual(result.returncode, 5, result.stderr)
        self.assertIn("INSTINCT_IMSG_CONTACT", result.stderr)
        self.assertNotIn('"signed_in":true', result.stdout)

    @_MACOS_ONLY
    def test_bridge_refuses_read_without_a_declared_peer(self) -> None:
        result = _bridge("read")
        self.assertEqual(result.returncode, 5, result.stderr)
        self.assertIn("INSTINCT_IMSG_CONTACT", result.stderr)

    @_MACOS_ONLY
    def test_bridge_refuses_send_without_a_declared_peer(self) -> None:
        with tempfile_message("probe") as path:
            result = _bridge("send", "--file", str(path))
        self.assertEqual(result.returncode, 5, result.stderr)
        self.assertIn("INSTINCT_IMSG_CONTACT", result.stderr)

    @_MACOS_ONLY
    def test_instinct_mjs_refuses_without_a_declared_peer(self) -> None:
        for verb_args in (["probe"], ["read"]):
            res = _mjs(*verb_args)
            self.assertEqual(res.returncode, 5, res.stderr)
            self.assertIn("INSTINCT_IMSG_CONTACT", res.stderr)
        with tempfile_message("probe") as path:
            res = _mjs("send", "--file", str(path), "--dry-run")
        self.assertEqual(res.returncode, 5, res.stderr)
        self.assertIn("INSTINCT_IMSG_CONTACT", res.stderr)

    def test_compat_alias_cannot_define_the_peer(self) -> None:
        bridge_text = BRIDGE.read_text(encoding="utf-8")
        self.assertIn("IMSG_CONTACT_HANDLE", bridge_text)
        self.assertIn('PEER_HANDLE="${INSTINCT_IMSG_CONTACT:-}"', bridge_text)
        self.assertNotRegex(
            bridge_text,
            r'PEER_HANDLE="[^"\n]*IMSG_CONTACT_HANDLE',
            "the peer must never be derived from IMSG_CONTACT_HANDLE",
        )


class NoHardcodedPeerTest(unittest.TestCase):
    """A default peer is indistinguishable from a declared one."""

    def test_bridge_has_no_default_handle(self) -> None:
        text = BRIDGE.read_text(encoding="utf-8")
        assignment = re.search(
            r'PEER_HANDLE="\$\{INSTINCT_IMSG_CONTACT:-(.*?)\}"\s*$',
            text,
            re.MULTILINE,
        )
        self.assertIsNotNone(assignment, "PEER_HANDLE assignment not found")
        inner = assignment.group(1)
        self.assertEqual(
            inner, "", f"PEER_HANDLE must have no fallback value, found {inner!r}"
        )

    def test_instinct_mjs_has_no_default_handle(self) -> None:
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("Instinct WhatsApp", text)
        self.assertNotRegex(text, r"\+1[0-9]{9,14}")

    def test_skill_documents_no_default_peer(self) -> None:
        text = SKILL.read_text(encoding="utf-8")
        self.assertNotRegex(
            text,
            r"INSTINCT_IMSG_CONTACT[^\n|]*\|[^\n|]*\+?1?[0-9]{7,}",
            "SKILL.md must not document a default handle for INSTINCT_IMSG_CONTACT",
        )


class PeerOnlySendTargetTest(unittest.TestCase):
    """A send reaches the configured peer or nobody."""

    def test_contact_handle_cannot_retarget_a_configured_peer(self) -> None:
        result = _bridge("probe", "--contact-handle", _OTHER, INSTINCT_IMSG_CONTACT=_PEER)
        self.assertEqual(result.returncode, 8, result.stderr)
        self.assertIn("not the configured peer", result.stderr)

        mjs_res = _mjs("whoami", "--contact-handle", _OTHER, INSTINCT_IMSG_CONTACT=_PEER)
        self.assertEqual(mjs_res.returncode, 8, mjs_res.stderr)
        self.assertIn("not the configured peer", mjs_res.stderr)

    def test_contact_handle_restating_the_peer_is_accepted(self) -> None:
        if _IS_MACOS:
            result = _bridge("whoami", "--contact-handle", _PEER, INSTINCT_IMSG_CONTACT=_PEER)
            self.assertEqual(result.returncode, 0, result.stderr)

        mjs_res = _mjs("whoami", "--contact-handle", _PEER, INSTINCT_IMSG_CONTACT=_PEER)
        self.assertEqual(mjs_res.returncode, 0, mjs_res.stderr)

    @_MACOS_ONLY
    def test_send_without_a_configured_peer_refuses_the_flag_target(self) -> None:
        with tempfile_message("probe") as path:
            result = _bridge("send", "--file", str(path), "--contact-handle", _OTHER, "--dry-run")
            mjs_res = _mjs("send", "--file", str(path), "--contact-handle", _OTHER, "--dry-run")
        self.assertEqual(result.returncode, 8, result.stderr)
        self.assertIn("sends only to its configured peer", result.stderr)
        self.assertEqual(mjs_res.returncode, 8, mjs_res.stderr)
        self.assertIn("sends only to its configured peer", mjs_res.stderr)

    @_MACOS_ONLY
    def test_send_cannot_switch_peer_mid_invocation(self) -> None:
        with tempfile_message("probe") as path:
            result = _bridge(
                "send", "--file", str(path), "--contact-handle", _OTHER, "--dry-run",
                INSTINCT_IMSG_CONTACT=_PEER,
            )
        self.assertEqual(result.returncode, 8, result.stderr)
        self.assertNotIn('"sent": true', result.stdout)

    def test_config_json_peer_cannot_be_retargeted_by_contact_handle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.json"
            cfg.write_text(json.dumps({"imsg_contact": _PEER}), encoding="utf-8")
            bridge_res = _bridge(
                "whoami", "--contact-handle", _OTHER, INSTINCT_CONFIG_FILE=str(cfg)
            )
            mjs_res = _mjs(
                "whoami", "--contact-handle", _OTHER, INSTINCT_CONFIG_FILE=str(cfg)
            )
        self.assertEqual(bridge_res.returncode, 8, bridge_res.stderr)
        self.assertEqual(mjs_res.returncode, 8, mjs_res.stderr)


class ConfigJsonSupportTest(unittest.TestCase):
    """Machine-local config.json fallback and env precedence."""

    def test_config_json_fallback_when_env_unset_or_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.json"
            cfg.write_text(json.dumps({"imsg_contact": _PEER}), encoding="utf-8")
            for extra in ({}, {"INSTINCT_IMSG_CONTACT": ""}, {"INSTINCT_IMSG_CONTACT": "   "}):
                with self.subTest(extra=extra):
                    mjs_res = _mjs("whoami", INSTINCT_CONFIG_FILE=str(cfg), **extra)
                    self.assertEqual(mjs_res.returncode, 0, mjs_res.stderr)
                    payload = json.loads(mjs_res.stdout)
                    self.assertEqual(payload["contact"], _PEER)
                    self.assertEqual(payload["contact_source"], "config")

                    if _IS_MACOS:
                        bridge_res = _bridge("whoami", INSTINCT_CONFIG_FILE=str(cfg), **extra)
                        self.assertEqual(bridge_res.returncode, 0, bridge_res.stderr)
                        self.assertIn(f"contact={_PEER}", bridge_res.stdout)

    def test_env_takes_precedence_over_config_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.json"
            cfg.write_text(json.dumps({"imsg_contact": _PEER}), encoding="utf-8")
            mjs_res = _mjs(
                "whoami", INSTINCT_IMSG_CONTACT=_OTHER, INSTINCT_CONFIG_FILE=str(cfg)
            )
            bridge_res = (
                _bridge("whoami", INSTINCT_IMSG_CONTACT=_OTHER, INSTINCT_CONFIG_FILE=str(cfg))
                if _IS_MACOS
                else None
            )
        self.assertEqual(mjs_res.returncode, 0, mjs_res.stderr)
        payload = json.loads(mjs_res.stdout)
        self.assertEqual(payload["contact"], _OTHER)
        self.assertEqual(payload["contact_source"], "env")
        if bridge_res is not None:
            self.assertEqual(bridge_res.returncode, 0, bridge_res.stderr)
            self.assertIn(f"contact={_OTHER}", bridge_res.stdout)

    def test_env_succeeds_even_if_config_json_is_malformed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.json"
            cfg.write_text("{not valid json", encoding="utf-8")
            mjs_res = _mjs(
                "whoami", INSTINCT_IMSG_CONTACT=_PEER, INSTINCT_CONFIG_FILE=str(cfg)
            )
            bridge_res = (
                _bridge("whoami", INSTINCT_IMSG_CONTACT=_PEER, INSTINCT_CONFIG_FILE=str(cfg))
                if _IS_MACOS
                else None
            )
        self.assertEqual(mjs_res.returncode, 0, mjs_res.stderr)
        self.assertEqual(json.loads(mjs_res.stdout)["contact"], _PEER)
        if bridge_res is not None:
            self.assertEqual(bridge_res.returncode, 0, bridge_res.stderr)
            self.assertIn(f"contact={_PEER}", bridge_res.stdout)

    def test_fail_closed_when_config_empty_or_malformed(self) -> None:
        cases = [
            "{}",
            json.dumps({"imsg_contact": ""}),
            json.dumps({"imsg_contact": "   "}),
            json.dumps({"imsg_contact": 12345}),
            "{malformed",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for idx, body in enumerate(cases):
                cfg = Path(tmp) / f"cfg_{idx}.json"
                cfg.write_text(body, encoding="utf-8")
                whoami = _mjs("whoami", INSTINCT_CONFIG_FILE=str(cfg))
                self.assertEqual(whoami.returncode, 0, whoami.stderr)
                payload = json.loads(whoami.stdout)
                self.assertIsNone(payload["contact"])
                self.assertEqual(payload["contact_source"], "unset")
                if _IS_MACOS:
                    probe_mjs = _mjs("probe", INSTINCT_CONFIG_FILE=str(cfg))
                    probe_bridge = _bridge("probe", INSTINCT_CONFIG_FILE=str(cfg))
                    self.assertEqual(probe_mjs.returncode, 5, probe_mjs.stderr)
                    self.assertEqual(probe_bridge.returncode, 5, probe_bridge.stderr)


class DryRunTest(unittest.TestCase):
    """Proving the wire must never require nominating a real recipient."""

    @_MACOS_ONLY
    def test_dry_run_against_synthetic_db_stops_before_delivery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "chat.db"
            cfg = Path(tmp) / "config.json"
            _create_synthetic_chat_db(db, _PEER)
            cfg.write_text(json.dumps({"imsg_contact": _PEER}), encoding="utf-8")
            with tempfile_message("dry run probe") as msg:
                res = _mjs(
                    "send", "--file", str(msg), "--dry-run", "--db", str(db),
                    INSTINCT_CONFIG_FILE=str(cfg),
                )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("dry-run: would send", res.stderr)
        self.assertIn("no message delivered", res.stderr)

    @_MACOS_ONLY
    def test_dry_run_refuses_self_send_against_synthetic_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "chat.db"
            _create_synthetic_chat_db(db, _PEER, self_caller_id=_PEER)
            with tempfile_message("dry run probe") as msg:
                res = _mjs(
                    "send", "--file", str(msg), "--dry-run", "--db", str(db),
                    INSTINCT_IMSG_CONTACT=_PEER,
                )
        self.assertEqual(res.returncode, 8, res.stderr)
        self.assertIn("OWN accounts", res.stderr)

    @_MACOS_ONLY
    def test_dry_run_stops_before_delivery_and_says_so(self) -> None:
        peer = os.environ.get("INSTINCT_TEST_PEER_HANDLE", "")
        if not peer:
            self.skipTest(
                "set INSTINCT_TEST_PEER_HANDLE to a handle with a real chat row"
            )
        with tempfile_message("dry run probe") as path:
            result = _bridge(
                "send", "--file", str(path), "--dry-run", INSTINCT_IMSG_CONTACT=peer
            )
        self.assertIn("dry-run: would send", result.stderr)
        self.assertIn("no message delivered", result.stderr)
        self.assertNotIn("requires --file", result.stderr)

    def test_dry_run_flag_is_parsed_by_the_bridge(self) -> None:
        text = BRIDGE.read_text(encoding="utf-8")
        self.assertRegex(text, r"--dry-run\).*DRY_RUN=1")
        self.assertRegex(text, r"(?m)^DRY_RUN=0$")

    @_MACOS_ONLY
    def test_dry_run_refuses_an_undeclared_peer(self) -> None:
        with tempfile_message("dry run probe") as path:
            result = _bridge("send", "--file", str(path), "--dry-run")
        self.assertEqual(result.returncode, 5, result.stderr)
        self.assertIn("INSTINCT_IMSG_CONTACT", result.stderr)

    def test_skill_documents_dry_run(self) -> None:
        text = SKILL.read_text(encoding="utf-8")
        self.assertIn("--dry-run", text)
        self.assertIn("Never test the transport by sending to somebody", text)


class SymlinkedInstallTest(unittest.TestCase):
    """An installed copy is a symlink; it must still run the CLI."""

    def test_symlinked_invocation_still_prints_whoami(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "instinct-link.mjs"
            link.symlink_to(SCRIPT)
            result = subprocess.run(
                ["node", str(link), "whoami"],
                capture_output=True,
                text=True,
                env=_clean_env(),
                timeout=120,
                check=False,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.strip())
        payload = json.loads(result.stdout)
        self.assertEqual(payload["transport"], "imessage")
        self.assertEqual(payload["contact_source"], "unset")
        self.assertIsNone(payload["contact"])


class WhatsAppRemovedTest(unittest.TestCase):
    """WhatsApp Web transport and Playwright code are completely removed."""

    def test_instinct_transport_whatsapp_fails_fast_with_exit_2(self) -> None:
        for val in ("whatsapp", "WhatsApp"):
            for argv in (["whoami"], ["probe"], ["read"], ["send", "--file", "/tmp/x"]):
                with self.subTest(val=val, argv=argv):
                    res = _mjs(*argv, INSTINCT_TRANSPORT=val)
                    self.assertEqual(res.returncode, 2, res.stderr)
                    self.assertIn("WhatsApp transport was removed", res.stderr)

    def test_instinct_transport_unknown_fails_fast_with_exit_2(self) -> None:
        res = _mjs("whoami", INSTINCT_TRANSPORT="signal")
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertIn("imessage", res.stderr.lower())

    def test_legacy_whatsapp_verbs_rejected_with_exit_2(self) -> None:
        for verb in ("login", "open"):
            res = _mjs(verb)
            self.assertEqual(res.returncode, 2, res.stderr)

    def test_instinct_mjs_has_no_playwright_or_chrome_code(self) -> None:
        source = SCRIPT.read_text(encoding="utf-8")
        for forbidden in (
            "playwright",
            "web.whatsapp.com",
            "SingletonLock",
            "INSTINCT_PROFILE_DIR",
            "INSTINCT_CONTACT",
            "INSTINCT_SELF",
            "caption-read-more-button",
            "reduceBubbles",
        ):
            self.assertNotIn(forbidden, source, f"stale WhatsApp artifact {forbidden!r} in instinct.mjs")

    def test_skill_md_is_concise_and_imessage_only(self) -> None:
        raw = SKILL.read_bytes()
        text = raw.decode("utf-8")
        lines = text.splitlines()
        self.assertLess(len(raw), 8192, f"SKILL.md is {len(raw)} bytes; must stay < 8 KB")
        self.assertLessEqual(len(lines), 150, f"SKILL.md is {len(lines)} lines; keep concise")
        for token in (
            "whoami",
            "probe",
            "read --theirs --limit 20",
            "send --file",
            "--dry-run",
            "INSTINCT_IMSG_CONTACT",
            "config.json",
            "ssh ",
            "Full Disk Access",
        ):
            self.assertIn(token, text, f"SKILL.md missing expected guidance: {token!r}")


class SyntheticReadTest(unittest.TestCase):
    """End-to-end read --theirs --limit via instinct.mjs against synthetic sqlite DB."""

    @_MACOS_ONLY
    def test_read_theirs_and_limit_filters_outgoing_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "chat.db"
            cfg = Path(tmp) / "config.json"
            _create_synthetic_chat_db(db, _PEER)
            cfg.write_text(json.dumps({"imsg_contact": _PEER}), encoding="utf-8")
            res = _mjs(
                "read", "--theirs", "--limit", "1", "--db", str(db),
                INSTINCT_CONFIG_FILE=str(cfg),
            )
        self.assertEqual(res.returncode, 0, res.stderr)
        lines = [ln for ln in res.stdout.strip().splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1, res.stdout)
        self.assertIn("them", lines[0])
        self.assertIn("second peer reply VERDICT: PASS", lines[0])
        self.assertNotIn("our follow-up", res.stdout)


if __name__ == "__main__":
    unittest.main()
