"""Batch1 conversion contract: these 8 skills must be <name>/SKILL.md directories.

Integration test against the live skill roots, not a fixture — the point is to
track the real conversion state of these specific skills across the default
export and the opt-in plugins that now own some of them.
"""

import importlib
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

BATCH1 = (
    "bq-evidence-reading",
    "bypass-claims",
    "crash",
    "deletion-milestone",
    "distributed-caching",
    "domain-lock-standards",
)


class SkillPortabilityBatch1Test(unittest.TestCase):
    def test_agent_orchestrator_report_is_not_an_active_skill(self):
        self.assertFalse((Path(__file__).resolve().parents[1] / ".claude/skills/agento-report/SKILL.md").exists())

    def test_batch1_skills_are_proper(self):
        result = importlib.import_module("scripts.skill_portability_scan").scan_owners(REPO_ROOT)
        unconverted = sorted(name for name in BATCH1 if name not in result["proper"])
        self.assertEqual(unconverted, [], f"batch1 skills not yet converted to <name>/SKILL.md: {unconverted}")


if __name__ == "__main__":
    unittest.main()
