"""Minimal tests for .claude/skills/decision/scripts/build.py."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402


class TestDecisionBuild(unittest.TestCase):
    def _spec(self, **overrides):
        spec = {
            "title": "Decisions (2 Items)",
            "slug": "decisions",
            "summary": [{"label": "Merged", "text": "pr#1"}],
            "questions": [
                {
                    "qid": "q1",
                    "title": "1. Merge pr#2?",
                    "badges": [{"text": "Prod +10/-2", "tone": "ok"}],
                    "tldr": "Small fix.",
                    "diff": {"before": "old", "after": "new"},
                    "options": [
                        {"value": "Approve", "label": "Approve (rec)", "detail": "merge now"},
                        {"value": "Hold", "label": "Hold"},
                    ],
                    "details_html": "<p>summary</p>",
                },
                {
                    "qid": "q2",
                    "title": "2. Pick frame",
                    "media": [
                        {"id": "a", "src": "a.png", "caption": "Option A"},
                        {"id": "b", "src": "b.mp4", "caption": "Option B"},
                    ],
                    "options": ["Option A", "Option B"],
                },
            ],
        }
        spec.update(overrides)
        return spec

    def test_renders_required_ids_and_per_media_textareas(self):
        doc = build.render_sheet(self._spec(), "decisions-test")
        build.verify_sheet(doc)
        self.assertIn('data-custom="q1-note"', doc)
        self.assertIn('data-custom="q2-a"', doc)
        self.assertIn('data-custom="q2-b"', doc)
        self.assertIn("<video controls", doc)
        self.assertNotIn('class="pr-summary" open', doc)

    def test_rejects_duplicate_qid(self):
        spec = self._spec()
        spec["questions"].append({"qid": "q1", "title": "dup", "options": ["x"]})
        with self.assertRaises(ValueError):
            build.render_sheet(spec, "dup")

    def test_verify_catches_missing_save_bar(self):
        doc = build.render_sheet(self._spec(), "missing-bar")
        broken = doc.replace('id="saveBack"', 'id="gone"')
        with self.assertRaises(ValueError):
            build.verify_sheet(broken)

    def test_renders_zero_context_block(self):
        spec = self._spec()
        spec["questions"][0]["context"] = [
            "What happened: turn failed.",
            "Who is affected: <all players>.",
        ]
        doc = build.render_sheet(spec, "ctx-test")
        build.verify_sheet(doc)
        self.assertIn('class="context"', doc)
        self.assertIn("What happened: turn failed.", doc)
        self.assertIn("&lt;all players&gt;", doc)

    def test_cli_never_overwrites(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            spec_path = t / "spec.json"
            spec_path.write_text(json.dumps(self._spec()), encoding="utf-8")
            out = t / "out.html"
            self.assertEqual(build.main([str(spec_path), "--out", str(out)]), 0)
            self.assertEqual(build.main([str(spec_path), "--out", str(out)]), 0)
            self.assertTrue(out.exists())
            self.assertTrue((t / "out-v2.html").exists())


if __name__ == "__main__":
    unittest.main()
