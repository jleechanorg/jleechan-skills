"""Regression tests for the Linux worker transcript summarizer."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from scripts.linux_worker_status import last_sentence, summarize


class LastSentenceTests(unittest.TestCase):
    def test_preserves_final_sentence_punctuation(self) -> None:
        self.assertEqual(last_sentence("First sentence. Last sentence?!"), "Last sentence?!")

    def test_does_not_split_decimal_numbers(self) -> None:
        self.assertEqual(
            last_sentence("Version 1.2.3 is stable. The next value is 2.75."),
            "The next value is 2.75.",
        )

    def test_uses_last_sentence_across_lines(self) -> None:
        self.assertEqual(
            last_sentence("First line is complete.\nSecond line ends here!  "),
            "Second line ends here!",
        )

    def test_returns_final_fragment_without_punctuation(self) -> None:
        self.assertEqual(last_sentence("A complete sentence. Final fragment"), "Final fragment")

    def test_empty_or_whitespace_text_returns_empty_string(self) -> None:
        self.assertEqual(last_sentence(""), "")
        self.assertEqual(last_sentence(" \n\t "), "")


class SummarizeTests(unittest.TestCase):
    def test_extracts_latest_assistant_result_and_ignores_user_and_tool_text(self) -> None:
        records = [
            {
                "type": "turn_context",
                "timestamp": "2026-12-12T10:00:00Z",
                "payload": {"model": "old-model", "effort": "high"},
            },
            {
                "type": "response_item",
                "timestamp": "2026-12-12T10:01:00Z",
                "payload": {
                    "type": "message",
                    "role": "assistant",
                    "content": [
                        {"type": "output_text", "text": "An earlier assistant note."},
                        {"type": "output_text", "text": "Final fragment without punctuation"},
                    ],
                },
            },
            {
                "type": "response_item",
                "timestamp": "2026-12-12T10:02:00Z",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "Ignore this user sentence!"}],
                },
            },
            {
                "type": "response_item",
                "timestamp": "2026-12-12T10:03:00Z",
                "payload": {"type": "function_call_output", "output": "Ignore this tool output."},
            },
            {
                "type": "response_item",
                "timestamp": "2026-12-12T10:04:00Z",
                "payload": {"type": "custom_tool_call_output", "output": "Later tool output."},
            },
            {
                "type": "event_msg",
                "timestamp": "2026-12-12T10:05:00Z",
                "payload": {"type": "task_started"},
            },
            {
                "type": "event_msg",
                "timestamp": "2026-12-12T10:06:00Z",
                "payload": {"type": "task_complete"},
            },
            {
                "type": "turn_context",
                "timestamp": "2026-12-12T10:07:00Z",
                "payload": {"model": "gpt-6.3-astra", "effort": "medium"},
            },
        ]

        with tempfile.TemporaryDirectory() as directory:
            transcript = Path(directory) / "codex.jsonl"
            transcript.write_text(
                "\n".join(json.dumps(record) for record in records)
                + "\n{corrupt trailing record\n",
                encoding="utf-8",
            )

            result = summarize(transcript)

        self.assertEqual(result["sentence"], "Final fragment without punctuation")
        self.assertEqual(result["timestamp"], "2026-12-12T10:01:00Z")
        self.assertEqual(result["last_tool"], "2026-12-12T10:04:00Z")
        self.assertEqual(result["event"], "task_complete")
        self.assertEqual(result["model"], "gpt-6.3-astra")
        self.assertEqual(result["effort"], "medium")

    def test_empty_transcript_has_no_optional_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            transcript = Path(directory) / "empty.jsonl"
            transcript.write_text("", encoding="utf-8")

            result = summarize(transcript)

        self.assertEqual(result["sentence"], "")
        self.assertIsNone(result["timestamp"])
        self.assertIsNone(result["last_tool"])
        self.assertIsNone(result["event"])
        self.assertIsNone(result["model"])
        self.assertIsNone(result["effort"])


if __name__ == "__main__":
    unittest.main()
