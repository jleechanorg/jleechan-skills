"""Manual PR labels must have a usable PR reference, not an orphan key."""

import json
from pathlib import Path
import runpy
import tempfile
import unittest


LOAD = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "prw_metrics.py"))["load_annotations"]


class AnnotationKeyTests(unittest.TestCase):
    def load(self, data):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "labels.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            return LOAD(path)

    def check_invalid(self, key):
        valid = {"label": "good", "evidence": "https://example.test/evidence"}
        self.assertEqual(self.load({"org/repo#42": valid, key: valid}),
                         {"labels": {}, "status": "INVALID"})

    def test_missing_repo(self):
        self.check_invalid("#12")
        self.check_invalid("12")

    def test_invalid_repo_text(self):
        self.check_invalid("org/repo #12")
        self.check_invalid("org/repo#other#12")

    def test_noncanonical_number(self):
        self.check_invalid("org/repo#0")
        self.check_invalid("org/repo#012")
        self.check_invalid("org/repo#²")

    def test_valid_ref_keeps_annotations(self):
        labels = {"org/repo#42": {"label": "mixed", "evidence": "https://example.test/evidence"}}
        self.assertEqual(self.load(labels), {"labels": labels, "status": "OK"})

    def test_empty_labels_are_valid(self):
        self.assertEqual(self.load({}), {"labels": {}, "status": "OK"})


if __name__ == "__main__":
    unittest.main()
