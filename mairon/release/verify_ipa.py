#!/usr/bin/env python3
"""Verify the exported Mairon IPA against its requested release identity."""

from __future__ import annotations

import hashlib
import json
import os
import plistlib
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path


SHA_RE = re.compile(r"^[0-9a-f]{40}$")
BUILD_RE = re.compile(r"^[1-9][0-9]*$")
VERSION_RE = re.compile(r"^[0-9]+(?:\.[0-9]+){0,2}$")
BUNDLE_RE = re.compile(r"^[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")


class VerificationError(Exception):
    pass


def _run(args: list[str]) -> bytes:
    try:
        result = subprocess.run(args, check=True, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        raise VerificationError(f"verification tool failed: {Path(args[0]).name}") from exc
    return result.stdout


def _plist(data: bytes, label: str) -> dict:
    try:
        value = plistlib.loads(data)
    except (ValueError, plistlib.InvalidFileException) as exc:
        raise VerificationError(f"invalid {label} plist") from exc
    if not isinstance(value, dict):
        raise VerificationError(f"invalid {label} plist")
    return value


def _signed_entitlements(app: Path) -> dict:
    try:
        result = subprocess.run(
            ["/usr/bin/codesign", "-d", "--entitlements", ":-", str(app)],
            check=True,
            capture_output=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise VerificationError("could not inspect signed entitlements") from exc
    raw = result.stdout or result.stderr
    return _plist(raw, "signed entitlement")


def _extract_leaf(app: Path, directory: Path) -> bytes:
    prefix = directory / "signed-leaf-certificate-"
    _run(["/usr/bin/codesign", "-d", f"--extract-certificates={prefix}", str(app)])
    try:
        return Path(f"{prefix}0").read_bytes()
    except OSError as exc:
        raise VerificationError("signed leaf certificate could not be extracted") from exc


def verify(ipa: Path, expected: dict[str, str], temporary_root: Path) -> dict:
    if not ipa.is_file() or ipa.is_symlink():
        raise VerificationError("IPA path must be a regular file")
    digest = hashlib.sha256()
    with ipa.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)

    with tempfile.TemporaryDirectory(prefix="mairon-ipa-verify-", dir=temporary_root) as td:
        extracted = Path(td) / "ipa"
        extracted.mkdir(mode=0o700)
        _run(["/usr/bin/ditto", "-x", "-k", str(ipa), str(extracted)])
        payload = extracted / "Payload"
        apps = [p for p in payload.glob("*.app") if p.is_dir() and not p.is_symlink()] if payload.is_dir() else []
        if len(apps) != 1:
            raise VerificationError("IPA must contain exactly one Payload app")
        app = apps[0]

        try:
            # Internal distribution requires an Apple distribution signature, not a development build.
            _run(["/usr/bin/codesign", "--verify", "--deep", "--strict",
                  "-R=anchor apple generic and certificate leaf[field.1.2.840.113635.100.6.1.4] exists",
                  str(app)])
            info = _plist((app / "Info.plist").read_bytes(), "app Info")
        except OSError as exc:
            raise VerificationError("app identity could not be read") from exc

        expected_fields = {
            "CFBundleIdentifier": expected["bundle"],
            "CFBundleVersion": expected["build_number"],
            "CFBundleShortVersionString": expected["version"],
            "MaironSourceSHA": expected["source_sha"],
        }
        for field, value in expected_fields.items():
            if info.get(field) != value:
                raise VerificationError(f"app {field} does not match release request")

        orientations = info.get("UISupportedInterfaceOrientations~ipad")
        required_orientations = {
            "UIInterfaceOrientationPortrait",
            "UIInterfaceOrientationPortraitUpsideDown",
            "UIInterfaceOrientationLandscapeLeft",
            "UIInterfaceOrientationLandscapeRight",
        }
        if not isinstance(orientations, list) or set(orientations) != required_orientations:
            raise VerificationError("iPad orientations are incomplete")
        device_family = info.get("UIDeviceFamily")
        if not isinstance(device_family, list) or not {1, 2}.issubset(device_family):
            raise VerificationError("iPhone and iPad device families are required")

        entitlements = _signed_entitlements(app)
        team = expected["team_id"]
        application_id = entitlements.get("application-identifier")
        if entitlements.get("com.apple.developer.team-identifier") != team:
            raise VerificationError("signed team does not match release team")
        if application_id != f"{team}.{expected['bundle']}":
            raise VerificationError("signed application identifier does not match bundle")
        if entitlements.get("get-task-allow", False) is not False:
            raise VerificationError("distribution app permits debugging")

        profile_path = app / "embedded.mobileprovision"
        if not profile_path.is_file() or profile_path.is_symlink():
            raise VerificationError("distribution provisioning profile is missing")
        profile = _plist(
            _run(["/usr/bin/security", "cms", "-D", "-i", str(profile_path)]),
            "provisioning profile",
        )
        profile_entitlements = profile.get("Entitlements")
        if not isinstance(profile_entitlements, dict):
            raise VerificationError("provisioning entitlements are missing")
        if profile_entitlements.get("application-identifier") != application_id:
            raise VerificationError("provisioning application identifier mismatch")
        if profile_entitlements.get("get-task-allow") is not False:
            raise VerificationError("provisioning profile permits debugging")
        if profile.get("ProvisionedDevices") or profile.get("ProvisionsAllDevices") is True:
            raise VerificationError("provisioning profile is not App Store distribution")
        if team not in profile.get("TeamIdentifier", []):
            raise VerificationError("provisioning team does not match release team")
        certificates = profile.get("DeveloperCertificates")
        if not isinstance(certificates, list) or not certificates or any(
            not isinstance(certificate, bytes) for certificate in certificates
        ):
            raise VerificationError("distribution certificate list is missing")
        leaf_certificate = _extract_leaf(app, Path(td))
        if leaf_certificate not in certificates:
            raise VerificationError("signed certificate is not in the distribution profile")
        expiration = profile.get("ExpirationDate")
        if not isinstance(expiration, datetime):
            raise VerificationError("provisioning expiration is missing")
        if expiration.tzinfo is None:
            expiration = expiration.replace(tzinfo=timezone.utc)
        if expiration <= datetime.now(timezone.utc):
            raise VerificationError("provisioning profile has expired")

    return {
        "ipa_sha256": digest.hexdigest(),
        "source_sha": expected["source_sha"],
        "build_number": expected["build_number"],
        "bundle_id": expected["bundle"],
        "version": expected["version"],
        "get_task_allow": False,
        "team_verified": True,
    }


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        print("usage: verify_ipa.py IPA RECEIPT.json", file=sys.stderr)
        return 2
    names = ("SOURCE_SHA", "BUILD_NUMBER", "BUNDLE", "APPLE_TEAM_ID", "APP_VERSION")
    values = {name: os.environ.get(name, "") for name in names}
    try:
        if not SHA_RE.fullmatch(values["SOURCE_SHA"]):
            raise VerificationError("SOURCE_SHA must be a full lowercase Git SHA")
        if not BUILD_RE.fullmatch(values["BUILD_NUMBER"]):
            raise VerificationError("BUILD_NUMBER must be a positive integer")
        if not BUNDLE_RE.fullmatch(values["BUNDLE"]):
            raise VerificationError("BUNDLE is invalid")
        if not re.fullmatch(r"[A-Z0-9]{10}", values["APPLE_TEAM_ID"]):
            raise VerificationError("APPLE_TEAM_ID is invalid")
        if not VERSION_RE.fullmatch(values["APP_VERSION"]):
            raise VerificationError("APP_VERSION is invalid")
        temp_root = Path(os.environ.get("RUNNER_TEMP", tempfile.gettempdir()))
        if not temp_root.is_dir():
            raise VerificationError("RUNNER_TEMP must exist")
        receipt = verify(Path(argv[0]), {
            "source_sha": values["SOURCE_SHA"],
            "build_number": values["BUILD_NUMBER"],
            "bundle": values["BUNDLE"],
            "team_id": values["APPLE_TEAM_ID"],
            "version": values["APP_VERSION"],
        }, temp_root)
        destination = Path(argv[1])
        if destination.exists() or destination.is_symlink():
            raise VerificationError("receipt path already exists")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("x", encoding="utf-8") as stream:
            json.dump(receipt, stream, sort_keys=True)
            stream.write("\n")
    except (VerificationError, OSError) as exc:
        print(f"IPA verification failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(receipt, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
