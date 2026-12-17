"""Offline checks for the release controls. No Apple credentials or uploads."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mairon.release import asc

DELIVERY = "96ef638e-9aa0-4220-ac79-504088561ca0"


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        env = patch.dict(os.environ, WORK=tmp.name, RECEIPTS=tmp.name,
                         SOURCE_SHA="a" * 40, APP_VERSION="1.0", BUILD_NUMBER="43",
                         BUNDLE="test.fixture", ASC_APP_ID="123", ASC_KEY_ID="fixture",
                         ASC_ISSUER_ID="fixture", ASC_KEY_PATH="nonexistent", GITHUB_RUN_ID="1000")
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
        asc.record(upload_attempted=False, app_id="123", run_id="1000")
        with patch.object(asc, "builds", return_value=[]):
            asc.main("reserve")

    def test_distinct_main_commits_even_when_apple_visibility_lags(self):
        rows = [{"attributes": {"version": v}} for v in ["4", "42.1", "28"]]
        self.assertEqual(asc.next_number(rows, "43"), "43")
        self.assertEqual(asc.next_number(rows, "44"), "44")
        with self.assertRaises(ValueError):
            asc.next_number(rows, "42")

    def test_duplicate_asc_build_refused(self):
        with patch.object(asc, "builds", return_value=[{"attributes":{"version": "44"}}]), self.assertRaises(ValueError):
            asc.main("reserve")

    def test_changed_ipa_blocks_upload(self):
        self.reserve()
        self.ipa.write_bytes(b"different")
        with patch.object(asc.subprocess, "run") as run, self.assertRaises(ValueError):
            asc.main("upload")
        run.assert_not_called()

    def test_upload_package_uses_verified_app_and_version(self):
        self.reserve()
        with patch.object(asc.subprocess, "run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = f"Delivery UUID: {DELIVERY}\n".encode()
            run.return_value.stderr = b""
            asc.main("upload")
        run.assert_called_once()
        args = run.call_args.args[0]
        self.assertEqual(args[:4], ["xcrun", "altool", "--upload-package", str(self.ipa)])
        self.assertCountEqual(zip(args[4::2], args[5::2], strict=True), [
            ("--type", "ios"), ("--apple-id", "123"), ("--bundle-id", "test.fixture"),
            ("--bundle-version", "43"), ("--bundle-short-version-string", "1.0"),
            ("--api-key", "fixture"), ("--api-issuer", "fixture"),
            ("--p8-file-path", "nonexistent"), ("--output-format", "normal")])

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
        self.reserve()
        asc.record(upload_attempted=True, upload_exit=0, delivery_id=DELIVERY, upload_response_sha256="b" * 64)
        item = dict(id="100", attributes=dict(version="43", buildAudienceType="INTERNAL_ONLY",
                                              processingState="VALID"))
        with patch.object(asc, "builds", return_value=[item]), patch.object(asc, "pages", return_value=self.uploads()):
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

    def test_bad_or_missing_receipts_never_certify_an_apple_record(self):
        with patch.object(asc, "builds", return_value=[dict(id="100", attributes=dict(
                version="43", buildAudienceType="INTERNAL_ONLY", processingState="VALID"))]):
            with self.assertRaises(ValueError):
                asc.main("reconcile")
            for change in ({"upload_exit": 1}, {"upload_attempted": False}, {"delivery_id": ""},
                           {"source_sha": "b" * 40}, {"run_id": "1001"},
                           {"version": "2.0"}, {"build_number": "44"}):
                data = dict(self.proof, run_id="1000", app_id="123", upload_exit=0,
                            upload_attempted=True, delivery_id=DELIVERY, upload_response_sha256="b" * 64)
                data.update(change)
                self.manifest.write_text(json.dumps(data))
                with self.subTest(change=change), self.assertRaises(ValueError):
                    asc.main("reconcile")
                self.assertNotEqual(json.loads(self.manifest.read_text()).get("processing"), "VALID")

    @staticmethod
    def uploads():
        return [{"id": DELIVERY, "type": "buildUploads",
                 "attributes": {"platform": "IOS", "state": {"state": "COMPLETE"}, "cfBundleVersion": "43",
                                "cfBundleShortVersionString": "1.0"},
                 "relationships": {"build": {"data": {"type": "builds", "id": "100"}}}}]

    def test_empty_acknowledgment_cannot_certify_an_unrelated_build(self):
        self.reserve()
        with patch.object(asc.subprocess, "run") as runner:
            runner.return_value.returncode = 0
            runner.return_value.stdout = runner.return_value.stderr = b""
            with self.assertRaises(ValueError):
                asc.main("upload")
            self.assertFalse(json.loads(self.manifest.read_text()).get("delivery_id"))

    def test_delivery_identity_and_rejection_are_recorded(self):
        self.reserve()
        with patch.object(asc.subprocess, "run") as runner:
            runner.return_value.returncode = 0
            runner.return_value.stdout = f"Delivery UUID: {DELIVERY}\n".encode()
            runner.return_value.stderr = b""
            asc.main("upload")
            runner.assert_called_once()
        self.assertEqual(json.loads(self.manifest.read_text())["delivery_id"], DELIVERY)
        item = dict(id="other", attributes=dict(version="43", buildAudienceType="INTERNAL_ONLY",
                                                processingState="VALID"))
        with patch.object(asc, "pages", return_value=self.uploads()), patch.object(asc, "builds", return_value=[item]):
            with self.assertRaises(ValueError):
                asc.reconcile(1)
            self.assertNotEqual(json.loads(self.manifest.read_text()).get("processing"), "VALID")
            item["id"] = "100"
            asc.reconcile(1)
            item["attributes"]["processingState"] = "INVALID"
            with self.assertRaises(ValueError):
                asc.reconcile(1)
            self.assertEqual(json.loads(self.manifest.read_text())["processing"], "INVALID")

    def test_failed_delivery_cannot_certify_even_a_valid_build(self):
        self.reserve()
        asc.record(upload_attempted=True, upload_exit=0, delivery_id=DELIVERY, upload_response_sha256="b" * 64)
        rows = self.uploads()
        rows[0]["attributes"]["state"]["state"] = "FAILED"
        with patch.object(asc, "pages", return_value=rows), patch.object(asc, "builds") as query:
            with self.assertRaisesRegex(ValueError, "Apple upload failed"):
                asc.reconcile(1)
            query.assert_not_called()
        self.assertEqual(json.loads(self.manifest.read_text())["processing"], "UPLOAD_FAILED")
