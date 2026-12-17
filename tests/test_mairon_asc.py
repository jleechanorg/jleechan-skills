"""Offline checks for the release controls. No Apple credentials or uploads."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mairon.release import asc


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        env = patch.dict(os.environ, WORK=tmp.name, RECEIPTS=tmp.name,
                         SOURCE_SHA="a" * 40, APP_VERSION="1.0", BUILD_NUMBER="43",
                         BUNDLE="test.fixture", ASC_APP_ID="123", ASC_KEY_ID="fixture",
                         ASC_ISSUER_ID="fixture", ASC_KEY_PATH="nonexistent")
        env.start()
        self.addCleanup(env.stop)
        self.ipa = self.work / "Mairon.ipa"
        self.ipa.write_bytes(b"synthetic")
        self.proof = dict(source_sha="a" * 40, build_number="43", version="1.0",
                          bundle_id="test.fixture", get_task_allow=False,
                          ipa_sha256=hashlib.sha256(self.ipa.read_bytes()).hexdigest())
        (self.work / "verified.json").write_text(json.dumps(self.proof))
        self.manifest = self.work / "manifest.json"

    def reserve(self):
        asc.record(upload_attempted=False, app_id="123")
        with patch.object(asc, "builds", return_value=[]):
            asc.main("reserve")

    def test_uses_highest_build_across_versions(self):
        rows = [{"attributes": {"version": v}} for v in ["4", "42.1", "28"]]
        self.assertEqual(asc.next_number(rows, "5"), "43")

    def test_duplicate_asc_build_refused(self):
        with patch.object(asc, "builds", return_value=[{}]), self.assertRaises(ValueError):
            asc.main("reserve")

    def test_changed_ipa_blocks_upload(self):
        self.reserve()
        self.ipa.write_bytes(b"different")
        with patch.object(asc.subprocess, "run") as run, self.assertRaises(ValueError):
            asc.main("upload")
        run.assert_not_called()

    def test_uncertain_response_never_retries(self):
        self.reserve()
        with patch.object(asc.subprocess, "run", side_effect=TimeoutError()) as run:
            with self.assertRaises(TimeoutError):
                asc.main("upload")
            self.assertTrue(json.loads(self.manifest.read_text())["upload_attempted"])
            with self.assertRaises(ValueError):
                asc.main("upload")
            run.assert_called_once()

    def test_reconcile_requires_exact_internal_valid_build(self):
        item = dict(id="100", attributes=dict(version="43", buildAudienceType="INTERNAL_ONLY",
                                              processingState="VALID"))
        with patch.object(asc, "builds", return_value=[item]):
            asc.reconcile(1)
            self.assertEqual(json.loads(self.manifest.read_text())["asc_build_id"], "100")
            for key, value in (("version", "42"), ("buildAudienceType", "APP_STORE_ELIGIBLE"),
                               ("processingState", "INVALID"), ("processingState", "PROCESSING")):
                with self.subTest(key=key, value=value), patch.dict(item["attributes"], {key: value}):
                    with self.assertRaises(ValueError):
                        asc.reconcile(1)

    def test_preflight_requires_current_app_store_team_profile(self):
        from datetime import datetime, timedelta
        import plistlib
        profile = {"TeamIdentifier": ["TEAM"], "ExpirationDate": datetime.now() + timedelta(days=3),
                   "Entitlements": {"application-identifier": "TEAM.test.fixture", "get-task-allow": False}}
        def fixture(path, query):
            return {"apps/123": [{"id": "123", "attributes": {"bundleId": "test.fixture"}}],
                    "bundleIds": [{"id": "record", "attributes": {"identifier": "test.fixture"}}],
                    "bundleIds/record/profiles": [{"attributes": {"profileType": "IOS_APP_STORE",
                        "profileState": "ACTIVE", "profileContent": "eA=="}}]}[path]
        with patch.object(asc, "pages", fixture), patch.object(asc.subprocess, "run") as decode:
            decode.return_value.stdout = plistlib.dumps(profile)
            with patch.dict(os.environ, APPLE_TEAM_ID="TEAM"):
                asc.check_app()
            with patch.dict(os.environ, APPLE_TEAM_ID="OTHER"), self.assertRaises(ValueError):
                asc.check_app()

    def test_pagination_rejects_external_next_url(self):
        with patch.object(asc, "token", return_value="fixture"), patch.object(asc, "build_opener") as opener:
            opener.return_value.open.return_value.__enter__.return_value.read.return_value = (
                b'{"data":[],"links":{"next":"https://example.invalid/"}}')
            with self.assertRaisesRegex(ValueError, "pagination"):
                list(asc.pages("builds", {}))
            opener.return_value.open.assert_called_once()
