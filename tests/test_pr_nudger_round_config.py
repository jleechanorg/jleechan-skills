"""Validate the exact round config loader without operations or worker access."""
import ast
from pathlib import Path
import json
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "scripts/pr_nudger_round.py"
NODE = next(n for n in ast.parse(SOURCE.read_text()).body
            if isinstance(n, ast.FunctionDef) and n.name == "load")
API = {"json": json}
exec(compile(ast.Module(body=[NODE], type_ignores=[]), str(SOURCE), "exec"), API)
LOAD = API[NODE.name]


class RoundConfigTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "round.json"

    def test_empty_and_non_utf8_files_have_one_safe_diagnostic(self):
        for blob in (b"", bytes([255])):
            with self.subTest(blob=blob):
                self.path.write_bytes(blob)
                with self.assertRaisesRegex(ValueError, "configuration must be readable UTF-8 JSON"):
                    LOAD(self.path)
                self.assertEqual(self.path.read_bytes(), blob)

    def test_wrong_root_or_missing_target_fields_are_invalid(self):
        for data in ([], {"targets": {}}, {"targets": [{}]},
                     {"targets": [{"repo": "fixture/repo", "number": True}]}):
            with self.subTest(data=data):
                self.path.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "invalid round configuration"):
                    LOAD(self.path)

    def test_absent_file_has_disabled_defaults_without_writing(self):
        self.assertEqual(LOAD(self.path), {"enabled": False, "targets": []})
        self.assertFalse(self.path.exists())

    def test_valid_existing_configuration_is_returned_unchanged(self):
        data = {"enabled": True, "targets": [{"repo": "fixture/repo", "number": 2, "notes": "留"}]}
        self.path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(LOAD(self.path), data)


if __name__ == "__main__":
    unittest.main()
