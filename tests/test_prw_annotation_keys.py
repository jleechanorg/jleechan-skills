"""Validate PR label annotations from temporary files, without publishing."""
import ast
import json
import os
from pathlib import Path
import re
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "scripts/prw_metrics.py"
NODES = [
    n for n in ast.parse(SOURCE.read_text()).body
    if (isinstance(n, ast.FunctionDef) and n.name == "load_annotations")
    or (isinstance(n, ast.Assign) and any(
        isinstance(target, ast.Name) and target.id == "_LABELS" for target in n.targets
    ))
]
API = dict(json=json, os=os, Path=Path, re=re)
exec(compile(ast.Module(body=NODES, type_ignores=[]), str(SOURCE), "exec"), API)
LOAD = API["load_annotations"]
ITEM = {"label": "mixed", "evidence": "https://fixture.example/evidence"}


class AnnotationKeyTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "annotations.json"

    def load(self, data):
        self.path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return LOAD(self.path)

    def test_number_only_or_bad_scope_invalidates_whole_file(self):
        for malformed in ("42", "#42", "owner#42", "owner/repo#0", "owner/repo#٢"):
            with self.subTest(malformed=malformed):
                self.assertEqual(self.load({"owner/repo#42": ITEM, malformed: ITEM}),
                                 {"status": "INVALID", "labels": {}})

    def test_valid_pr_keys_and_labels_are_retained(self):
        data = {"team-name/example.repo#42": ITEM}
        self.assertEqual(self.load(data), {"status": "OK", "labels": data})

    def test_absent_and_malformed_files_remain_distinct(self):
        self.assertEqual(LOAD(self.path)["status"], "ABSENT")
        self.path.write_text("{", encoding="utf-8")
        self.assertEqual(LOAD(self.path)["status"], "INVALID")


if __name__ == "__main__":
    unittest.main()
