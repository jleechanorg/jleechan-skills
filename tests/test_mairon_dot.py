import json
import os
import subprocess
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

from scripts import mairon_dot as adapter


class DotAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.state = self.root / "state"
        self.dot = self.root / "dot.sh"
        self.dot.write_text("#!/bin/sh\nexit 99\n")
        self.dot.chmod(0o700)
        self.config = self.root / "dot-config.json"
        self.config.write_text(
            json.dumps(
                {
                    "default_account": "work",
                    "accounts": {"work": {"url": "https://chatgpt.com/dots/example"}},
                    "aliases": {"work-alias": "work", "work@example.invalid": "work"},
                }
            )
        )
        self.env = patch.dict(os.environ, {"DOT_CONFIG_FILE": str(self.config)})
        self.env.start()
        self.addCleanup(self.env.stop)
        account, digest = adapter._load_dot_identity("work-alias")
        self.args = Namespace(
            account=account,
            expected_digest=digest,
            dot=self.dot,
            state=self.state,
            lane="lane-a",
        )

    def tearDown(self):
        self.temp.cleanup()

    def request(self, op="send", **kwargs):
        return {
            "op": op,
            "id": "work-42",
            "lane": "lane-a",
            "text": "Inspect this task",
            **kwargs,
        }

    def send_result(self, *_, **__):
        return subprocess.CompletedProcess([], 0, "DOT_SENT_VERIFIED", "")

    def test_ping_requires_authenticated_matching_identity_and_composer(self):
        for status in (
            {
                "status": "authenticated",
                "identity_match": True,
                "composer_available": True,
            },
            {
                "status": "authenticated",
                "identity_match": False,
                "composer_available": True,
            },
            {
                "status": "authenticated",
                "identity_match": True,
                "composer_available": False,
            },
            {
                "status": "logged_out",
                "identity_match": True,
                "composer_available": True,
            },
        ):
            with self.subTest(status=status):
                result = subprocess.CompletedProcess(
                    [], 0, "DOT_SESSION_PROBE " + json.dumps(status), ""
                )
                with (
                    patch.object(
                        adapter, "_structured_reader_available", return_value=True
                    ),
                    patch.object(adapter, "_run_dot", return_value=result),
                ):
                    self.assertEqual(
                        adapter._health(self.dot, "work", self.args.expected_digest),
                        status["status"] == "authenticated"
                        and status["identity_match"]
                        and status["composer_available"],
                    )

    def busy_probe(self, *_, **__):
        probe = {"status": "busy", "identity_match": None, "composer_available": None}
        return subprocess.CompletedProcess([], 0, "DOT_SESSION_PROBE " + json.dumps(probe), "")

    def test_ping_reports_a_profile_held_by_another_session_as_busy_not_offline(self):
        with (
            patch.object(adapter, "_structured_reader_available", return_value=True),
            patch.object(adapter, "_run_dot", side_effect=self.busy_probe),
        ):
            self.assertEqual(adapter.handle(self.args, {"op": "ping"}), ({"ok": True, "busy": True}, 0))
            self.assertFalse(adapter._health(self.dot, "work", self.args.expected_digest))

    def test_busy_profile_never_dispatches_a_send(self):
        with (
            patch.object(adapter, "_structured_reader_available", return_value=True),
            patch.object(adapter, "_run_dot", side_effect=self.busy_probe) as run_dot,
        ):
            output, status = adapter._send(self.args, self.request())
        self.assertEqual(status, 2)
        self.assertEqual([call.args[2] for call in run_dot.call_args_list], ["probe"])
        saved = adapter._read_record(adapter._state_path(self.state, "work-42"))
        self.assertEqual(saved["phase"], "preflight_failed")

    def test_installed_dot_script_advertises_structured_reader(self):
        real = Path(__file__).resolve().parents[1] / ".claude/skills/dot/scripts/dot.sh"
        self.assertTrue(adapter._structured_reader_available(real, "work"))

    def test_ping_is_offline_without_advertised_structured_reader(self):
        with (
            patch.object(adapter, "_structured_reader_available", return_value=False),
            patch.object(adapter, "_run_dot") as run_dot,
        ):
            self.assertFalse(
                adapter._health(self.dot, "work", self.args.expected_digest)
            )
        run_dot.assert_not_called()

    def test_dot_invocations_disable_automatic_account_rotation(self):
        def run(*_args, **kwargs):
            self.assertEqual(kwargs["env"]["DOT_ROTATE_ON_LIMIT"], "0")
            return subprocess.CompletedProcess([], 0, "", "")

        with patch.object(adapter.subprocess, "run", side_effect=run):
            adapter._run_dot(self.dot, "work", "read-structured", "nonce")

    def test_offline_send_returns_nonzero_before_send(self):
        with (
            patch.object(adapter, "_health", return_value=False),
            patch.object(adapter, "_run_dot") as run_dot,
        ):
            output, status = adapter._send(self.args, self.request())
        self.assertEqual(status, 2)
        self.assertEqual(output["state"], "uncertain")
        self.assertEqual(run_dot.call_count, 0)
        saved = adapter._read_record(adapter._state_path(self.state, "work-42"))
        self.assertEqual(saved["phase"], "preflight_failed")

    def test_send_uses_dot_send_once_and_flattened_read_is_uncertain(self):
        def run_dot(dot, account, operation, *args, **kwargs):
            if operation == "send-once":
                self.assertEqual(
                    Path(args[0]).read_text(encoding="utf-8"),
                    "MAIRON-DIRECT lane=lane-a id=work-42\n"
                    "Inspect this task\n\n"
                    "Mairon SOUL: "
                    "https://github.com/jleechanorg/jleechan-skills/blob/main/mairon/SOUL.md\n\n"
                    "If you reply, begin with the exact line MAIRON-REPLY work-42. "
                    "Keep the reply scoped to this work item.",
                )
                return self.send_result()
            self.assertEqual(operation, "read-structured")
            self.assertEqual(len(args), 1)
            return subprocess.CompletedProcess([], 0, "flattened page content", "")

        with (
            patch.object(adapter, "_health", return_value=True),
            patch.object(adapter, "_run_dot", side_effect=run_dot) as run,
        ):
            output, status = adapter._send(self.args, self.request())
        self.assertEqual((status, output["state"]), (0, "pending"))
        self.assertIsNone(output["reply"])
        self.assertEqual([call.args[2] for call in run.call_args_list], ["send-once"])

    def test_repeated_send_never_dispatches_twice(self):
        def run_dot(dot, account, operation, *args, **kwargs):
            if operation == "send-once":
                return self.send_result()
            return subprocess.CompletedProcess([], 0, "flattened page content", "")

        with (
            patch.object(adapter, "_health", return_value=True),
            patch.object(adapter, "_run_dot", side_effect=run_dot) as run,
        ):
            first, first_status = adapter._send(self.args, self.request())
            second, second_status = adapter._send(self.args, self.request())
        operations = [call.args[2] for call in run.call_args_list]
        self.assertEqual(operations.count("send-once"), 1)
        self.assertEqual(operations.count("read-structured"), 1)
        self.assertEqual((first["state"], second["state"]), ("pending", "uncertain"))
        self.assertEqual((first_status, second_status), (0, 2))

    def test_flattened_dot_read_fails_closed_as_uncertain(self):
        record = {
            "id": "work-42",
            "lane": "lane-a",
            "text": "Inspect this task",
            "state": "pending",
            "phase": "sent",
            "sent_at": 100,
            "message_id": "sent-1",
            "reply": None,
        }
        with (
            patch.object(adapter, "_health", return_value=True),
            patch.object(
                adapter,
                "_run_dot",
                return_value=subprocess.CompletedProcess(
                    [], 0, "flattened page content", ""
                ),
            ),
        ):
            output, ok = adapter._status(
                self.dot, "work", self.args.expected_digest, record
            )
        self.assertFalse(ok)
        self.assertEqual(output["state"], "uncertain")

    def test_interrupted_dispatch_is_uncertain_and_never_retried(self):
        adapter._ensure_state_dir(self.state)
        record = {
            "id": "work-42",
            "lane": "lane-a",
            "text": "Inspect this task",
            "state": "uncertain",
            "phase": "dispatching",
            "sent_at": 100,
            "message_id": None,
            "reply": None,
        }
        adapter._write_record(adapter._state_path(self.state, "work-42"), record)
        with patch.object(adapter, "_run_dot") as run_dot:
            output, status = adapter._send(self.args, self.request())
        self.assertEqual((output["state"], status), ("uncertain", 2))
        run_dot.assert_not_called()

    def test_structured_reply_must_follow_sent_message_without_timestamps(self):
        def msg(mid, role, text):
            return {
                "message_id": mid,
                "sender": role,
                "role": role,
                "timestamp": None,
                "text": text,
            }

        sent = msg(
            "sent-1",
            "user",
            "MAIRON-DIRECT lane=lane-a id=work-42\nInspect this task",
        )
        before = msg("early", "assistant", "MAIRON-REPLY work-42\nStale")
        other = msg("other", "assistant", "MAIRON-REPLY some-other-id\nWrong task")
        reply = msg("reply-1", "assistant", "MAIRON-REPLY work-42\nThe bounded result")
        record = {"id": "work-42", "lane": "lane-a", "text": "Inspect this task"}
        self.assertIsNone(adapter._matching_reply([before, sent], record))
        self.assertIsNone(adapter._matching_reply([reply], record))
        messages = [before, sent, other, reply]
        self.assertEqual(
            adapter._matching_reply(messages, record), "The bounded result"
        )
        duplicate = msg("reply-2", "assistant", "MAIRON-REPLY work-42\nDuplicate")
        self.assertIsNone(adapter._matching_reply(messages + [duplicate], record))

    def test_status_accepts_only_structured_new_assistant_reply(self):
        def run_dot(dot, account, operation, *args, **kwargs):
            payload = {
                "messages": [
                    {
                        "message_id": "sent-1",
                        "sender": "user",
                        "role": "user",
                        "timestamp": None,
                        "text": "MAIRON-DIRECT lane=lane-a id=work-42\nInspect this task",
                    },
                    {
                        "message_id": "reply-1",
                        "sender": "assistant",
                        "role": "assistant",
                        "timestamp": None,
                        "text": "MAIRON-REPLY work-42\nVerified result",
                    },
                ]
            }
            nonce = args[0]
            return subprocess.CompletedProcess(
                [], 0, "DOT_READ_MESSAGES " + nonce + " " + json.dumps(payload), ""
            )

        record = {
            "id": "work-42",
            "lane": "lane-a",
            "text": "Inspect this task",
            "state": "pending",
            "phase": "sent",
            "sent_at": 100,
            "message_id": "sent-1",
            "reply": None,
        }
        with (
            patch.object(adapter, "_health", return_value=True),
            patch.object(adapter, "_run_dot", side_effect=run_dot),
        ):
            output, ok = adapter._status(
                self.dot, "work", self.args.expected_digest, record
            )
        self.assertTrue(ok)
        self.assertEqual(output["state"], "replied")
        self.assertEqual(output["reply"], "Verified result")

    def test_ambiguous_config_identity_fails_closed(self):
        d = json.loads(self.config.read_text())
        d["aliases"]["duplicate@example.invalid"] = "work"
        self.config.write_text(json.dumps(d))
        with self.assertRaises(adapter.AdapterError):
            adapter._load_dot_identity("work")


if __name__ == "__main__":
    unittest.main()
