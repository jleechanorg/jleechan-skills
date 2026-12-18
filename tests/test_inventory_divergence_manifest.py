"""Exercise the inventory CLI without editing the real disposition ledger."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/report_skill_inventory_divergence.py"


class ManifestTest(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp)
        (self.root / "scripts").mkdir()
        self.script = self.root / "scripts" / SCRIPT.name
        shutil.copyfile(SCRIPT, self.script)
        self.manifest = self.root / "portable/manifest.json"
        self.manifest.parent.mkdir()
        self.ledger = self.root / "docs/superpowers/skill-inventory-dispositions.json"

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(self.script), *args], capture_output=True, text=True,
            check=False, timeout=10,
        )

    def test_invalid_manifest_cannot_replace_existing_ledger(self):
        self.ledger.parent.mkdir(parents=True)
        prior = '{"entries": [{"name": "advice", "disposition": "merge"}]}\n'
        self.ledger.write_text(prior)
        for raw in ['{', '[]', '{}', '{"skills":{"advice": true}}',
                    '{"skills":"advice"}', '{"skills":[3]}', '{"skills":[""]}',
                    '{"skills":["advice", "advice"]}']:
            with self.subTest(manifest=raw):
                self.manifest.write_text(raw)
                result = self.run_cli("--write-ledger")
                self.assertEqual(self.ledger.read_text(), prior)
                self.assertEqual(result.returncode, 2)
                self.assertIn("portable/manifest.json", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(result.stdout, "")

    def test_valid_manifest_preserves_disposition_and_reports_count(self):
        self.manifest.write_text('{"skills":["advice"]}')
        self.ledger.parent.mkdir(parents=True)
        self.ledger.write_text('{"entries":[{"name":"advice","disposition":"merge"}]}')
        result = self.run_cli("--write-ledger")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(self.ledger.read_text())["entries"][0]["disposition"], "merge")
        report = self.run_cli("--json")
        self.assertEqual(report.returncode, 0, report.stderr)
        self.assertEqual(json.loads(report.stdout)["portable_skills"], 1)

    def test_absent_manifest_remains_nonfatal(self):
        result = self.run_cli("--json")
        self.assertEqual((result.returncode, json.loads(result.stdout)["status"]), (0, "no-portable-manifest"))
        self.assertFalse(self.ledger.exists())


if __name__ == "__main__":
    unittest.main()
