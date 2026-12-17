"""Executable behavior checks for the Mairon IPA identity verifier."""

import hashlib
import datetime
import plistlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from mairon.release import verify_ipa


EXPECTED = {
    "source_sha": "a" * 40,
    "build_number": "12345",
    "bundle": "local.mairon.prototype",
    "team_id": "ABCDE12345",
    "version": "0.1.0",
}
ORIENTATIONS = [
    "UIInterfaceOrientationPortrait",
    "UIInterfaceOrientationPortraitUpsideDown",
    "UIInterfaceOrientationLandscapeLeft",
    "UIInterfaceOrientationLandscapeRight",
]
LEAF_CERTIFICATE = b"synthetic certificate DER"


class VerifyIpaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.ipa = self.root / "app.ipa"
        with zipfile.ZipFile(self.ipa, "w") as archive:
            archive.writestr("Payload/Mairon.app/Info.plist", b"synthetic")

    def tearDown(self):
        self.tmp.cleanup()

    @unittest.skipUnless(sys.platform == "darwin", "requires Apple's codesign")
    def test_installed_codesign_extracts_actual_leaf(self):
        der = verify_ipa._extract_leaf(Path("/usr/bin/true"), self.root)
        self.assertGreater(len(der), 100)
        self.assertEqual(der[:1], b"0")

    def extracted_app(self, changed=None, *, profile=None, omit_profile=False):
        info = {
            "CFBundleIdentifier": EXPECTED["bundle"],
            "CFBundleVersion": EXPECTED["build_number"],
            "CFBundleShortVersionString": EXPECTED["version"],
            "MaironSourceSHA": EXPECTED["source_sha"],
            "UISupportedInterfaceOrientations~ipad": ORIENTATIONS,
            "UIDeviceFamily": [1, 2],
        }
        info.update(changed or {})
        profile = profile or {
            "ExpirationDate": datetime.datetime.now(datetime.timezone.utc)
            + datetime.timedelta(days=30),
            "TeamIdentifier": [EXPECTED["team_id"]],
            "DeveloperCertificates": [LEAF_CERTIFICATE],
            "Entitlements": {
                "application-identifier": f"{EXPECTED['team_id']}.{EXPECTED['bundle']}",
                "get-task-allow": False,
            },
        }

        def run(args):
            if Path(args[0]).name == "ditto":
                app = Path(args[-1]) / "Payload" / "Mairon.app"
                app.mkdir(parents=True)
                (app / "Info.plist").write_bytes(plistlib.dumps(info))
                if not omit_profile:
                    (app / "embedded.mobileprovision").write_bytes(b"synthetic")
                return b""
            if Path(args[0]).name == "codesign" and args[-2].startswith("--extract-certificates="):
                Path(args[-2].split("=", 1)[1] + "0").write_bytes(LEAF_CERTIFICATE)
                return b""
            if Path(args[0]).name == "security":
                return plistlib.dumps(profile)
            return b""

        return run

    @patch.object(verify_ipa, "_signed_entitlements")
    @patch.object(verify_ipa, "_run")
    def test_valid_distribution_ipa_produces_bound_hash_receipt(self, run, entitlements):
        run.side_effect = self.extracted_app()
        entitlements.return_value = {
            "application-identifier": f"{EXPECTED['team_id']}.{EXPECTED['bundle']}",
            "com.apple.developer.team-identifier": EXPECTED["team_id"],
            "get-task-allow": False,
        }
        receipt = verify_ipa.verify(self.ipa, EXPECTED, self.root)
        self.assertEqual(receipt["ipa_sha256"], hashlib.sha256(self.ipa.read_bytes()).hexdigest())
        self.assertEqual(receipt["source_sha"], EXPECTED["source_sha"])
        self.assertEqual(receipt["build_number"], EXPECTED["build_number"])
        self.assertEqual(receipt["bundle_id"], EXPECTED["bundle"])
        self.assertEqual(receipt["version"], EXPECTED["version"])
        self.assertIs(receipt["get_task_allow"], False)

    @patch.object(verify_ipa, "_signed_entitlements")
    @patch.object(verify_ipa, "_run")
    def test_wrong_source_sha_is_rejected(self, run, entitlements):
        run.side_effect = self.extracted_app({"MaironSourceSHA": "b" * 40})
        entitlements.return_value = {
            "application-identifier": f"{EXPECTED['team_id']}.{EXPECTED['bundle']}",
            "com.apple.developer.team-identifier": EXPECTED["team_id"],
            "get-task-allow": False,
        }
        with self.assertRaisesRegex(verify_ipa.VerificationError, "MaironSourceSHA"):
            verify_ipa.verify(self.ipa, EXPECTED, self.root)

    @patch.object(verify_ipa, "_signed_entitlements")
    @patch.object(verify_ipa, "_run")
    def test_debug_entitlement_is_rejected(self, run, entitlements):
        run.side_effect = self.extracted_app()
        entitlements.return_value = {
            "application-identifier": f"{EXPECTED['team_id']}.{EXPECTED['bundle']}",
            "com.apple.developer.team-identifier": EXPECTED["team_id"],
            "get-task-allow": True,
        }
        with self.assertRaisesRegex(verify_ipa.VerificationError, "permits debugging"):
            verify_ipa.verify(self.ipa, EXPECTED, self.root)

    @patch.object(verify_ipa, "_signed_entitlements")
    @patch.object(verify_ipa, "_run")
    def test_missing_distribution_profile_is_rejected(self, run, entitlements):
        run.side_effect = self.extracted_app(omit_profile=True)
        entitlements.return_value = {
            "application-identifier": f"{EXPECTED['team_id']}.{EXPECTED['bundle']}",
            "com.apple.developer.team-identifier": EXPECTED["team_id"],
            "get-task-allow": False,
        }
        with self.assertRaisesRegex(verify_ipa.VerificationError, "profile is missing"):
            verify_ipa.verify(self.ipa, EXPECTED, self.root)

    @patch.object(verify_ipa, "_signed_entitlements")
    @patch.object(verify_ipa, "_run")
    def test_expired_distribution_profile_is_rejected(self, run, entitlements):
        profile = {
            "ExpirationDate": datetime.datetime.now(datetime.timezone.utc)
            - datetime.timedelta(days=1),
            "TeamIdentifier": [EXPECTED["team_id"]],
            "DeveloperCertificates": [LEAF_CERTIFICATE],
            "Entitlements": {
                "application-identifier": f"{EXPECTED['team_id']}.{EXPECTED['bundle']}",
                "get-task-allow": False,
            },
        }
        run.side_effect = self.extracted_app(profile=profile)
        entitlements.return_value = {
            "application-identifier": f"{EXPECTED['team_id']}.{EXPECTED['bundle']}",
            "com.apple.developer.team-identifier": EXPECTED["team_id"],
            "get-task-allow": False,
        }
        with self.assertRaisesRegex(verify_ipa.VerificationError, "has expired"):
            verify_ipa.verify(self.ipa, EXPECTED, self.root)

    @patch.object(verify_ipa, "_signed_entitlements")
    @patch.object(verify_ipa, "_run")
    def test_certificate_not_in_profile_is_rejected(self, run, entitlements):
        profile = {
            "ExpirationDate": datetime.datetime.now(datetime.timezone.utc)
            + datetime.timedelta(days=30),
            "TeamIdentifier": [EXPECTED["team_id"]],
            "DeveloperCertificates": [b"different certificate DER"],
            "Entitlements": {
                "application-identifier": f"{EXPECTED['team_id']}.{EXPECTED['bundle']}",
                "get-task-allow": False,
            },
        }
        run.side_effect = self.extracted_app(profile=profile)
        entitlements.return_value = {
            "application-identifier": f"{EXPECTED['team_id']}.{EXPECTED['bundle']}",
            "com.apple.developer.team-identifier": EXPECTED["team_id"],
            "get-task-allow": False,
        }
        with self.assertRaisesRegex(verify_ipa.VerificationError, "not in the distribution profile"):
            verify_ipa.verify(self.ipa, EXPECTED, self.root)

    @patch.object(verify_ipa, "_signed_entitlements")
    @patch.object(verify_ipa, "_run")
    def test_device_family_missing_ipad_is_rejected(self, run, entitlements):
        run.side_effect = self.extracted_app({"UIDeviceFamily": [1]})
        with self.assertRaisesRegex(verify_ipa.VerificationError, "device families"):
            verify_ipa.verify(self.ipa, EXPECTED, self.root)


if __name__ == "__main__":
    unittest.main()
