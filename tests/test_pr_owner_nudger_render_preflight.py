"""Rendering a pair should validate both templates before writing either file."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


class RenderPreflight(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.output = root / "output"
        self.templates = root / "systemd"
        self.templates.mkdir()
        self.script = root / "scripts" / "render_pr_owner_nudger.py"
        self.script.parent.mkdir()
        source = Path(__file__).resolve().parents[1] / "scripts" / self.script.name
        shutil.copyfile(source, self.script)
        self.config = root / "fixture config.json"
        self.config.write_text("{}", encoding="utf-8")
        (self.templates / "pr-owner-nudger.service.template").write_text(
            "ExecStart={wrapper} --config {config}{apply}\n", encoding="utf-8"
        )

    def render(self):
        return subprocess.run(
            [sys.executable, str(self.script), "systemd", "--config", str(self.config),
             "--output", str(self.output), "--name", "fixture"],
            capture_output=True, text=True, timeout=5, check=False,
        )

    def test_missing_timer_does_not_replace_existing_service(self):
        self.output.mkdir()
        service = self.output / "fixture.service"
        service.write_text("previous service", encoding="utf-8")
        result = self.render()
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("timer.template", result.stderr)
        self.assertEqual(service.read_text(encoding="utf-8"), "previous service")
        self.assertFalse((self.output / "fixture.timer").exists())

    def test_broken_second_template_does_not_create_output(self):
        (self.templates / "pr-owner-nudger.timer.template").write_text(
            "Unit={missing_field}\n", encoding="utf-8"
        )
        result = self.render()
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("timer.template", result.stderr)
        self.assertFalse(self.output.exists())

    def test_valid_pair_is_rendered_without_installation(self):
        (self.templates / "pr-owner-nudger.timer.template").write_text(
            "Unit=pr-owner-nudger.service\n", encoding="utf-8"
        )
        result = self.render()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--config "' + str(self.config) + '"',
                      (self.output / "fixture.service").read_text(encoding="utf-8"))
        self.assertEqual((self.output / "fixture.timer").read_text(encoding="utf-8"),
                         "Unit=fixture.service\n")


if __name__ == "__main__":
    unittest.main()
