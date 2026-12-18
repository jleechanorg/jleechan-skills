"""Test retry-now's persistent target lookup without starting a scheduler."""

import ast
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest


def load_retry(root):
    source = Path(__file__).resolve().parents[1] / "scripts" / "pr_nudger_round.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "retry_now")
    scope = {"Path": Path, "sqlite3": sqlite3, "sys": sys,
             "time": SimpleNamespace(time=lambda: 123.0),
             "load": lambda _path: {"state_dir": str(root)}}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"), scope)
    return scope["retry_now"]


class RetryTarget(unittest.TestCase):
    def test_existing_target_updates_only_its_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "receipts.sqlite3"
            with sqlite3.connect(state) as db:
                db.execute("CREATE TABLE target(repo TEXT, number INTEGER, next_due REAL)")
                db.executemany("INSERT INTO target VALUES (?, ?, ?)", [
                    ("example/repo", 3, 999), ("example/repo", 4, 999)])
            load_retry(root)(SimpleNamespace(config=root / "fixture", repo="example/repo",
                                             pr=3, kick=False))
            with sqlite3.connect(state) as db:
                self.assertEqual(db.execute("SELECT next_due FROM target ORDER BY number")
                                 .fetchall(), [(123.0,), (999.0,)])

    def test_missing_target_is_not_reported_due(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with sqlite3.connect(root / "receipts.sqlite3") as db:
                db.execute("CREATE TABLE target(repo TEXT, number INTEGER, next_due REAL)")
            with self.assertRaisesRegex(SystemExit, "no stored retry target"):
                load_retry(root)(SimpleNamespace(config=root / "fixture", repo="example/repo",
                                                 pr=3, kick=False))

    def test_absent_state_keeps_existing_diagnostic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaisesRegex(SystemExit, "receipts.sqlite3"):
                load_retry(root)(SimpleNamespace(config=root / "fixture", repo="example/repo",
                                                 pr=3, kick=False))


if __name__ == "__main__":
    unittest.main()
