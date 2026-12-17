"""Read-only Apple API checks for the existing Mairon TestFlight workflow."""
import base64
import datetime as dt
import hashlib
import json
import os
import plistlib
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

API = "https://api.appstoreconnect.apple.com/v1/"
ENV = os.environ


def require(condition, why):
    if not condition:
        raise ValueError(why)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def token():
    # Xcode's bundled signer keeps private key material and JWTs out of argv/logs.
    result = subprocess.run(
        ["xcrun", "altool", "--generate-jwt", "--api-key", ENV["ASC_KEY_ID"],
         "--api-issuer", ENV["ASC_ISSUER_ID"], "--p8-file-path", ENV["ASC_KEY_PATH"]],
        capture_output=True, timeout=40, check=True)
    matches = re.findall(rb"eyJ[\w-]+\.[\w-]+\.[\w-]+", result.stdout + result.stderr)
    require(len(matches) == 1, "Apple token generation failed")
    return matches[0].decode("ascii")


def pages(path, params):
    url = API + path + "?" + urlencode(params)
    auth = "Bearer " + token()
    while url:
        # Only send the ASC credential to the verified Apple API origin.
        parts = urlsplit(url)
        require(parts.scheme == "https" and parts.netloc == "api.appstoreconnect.apple.com"
                and parts.path.startswith("/v1/"), "Unexpected pagination URL")
        req = Request(url, headers={"Authorization": auth})
        with build_opener(NoRedirect()).open(req, timeout=30) as response:
            page = json.load(response)
        rows = page["data"]
        yield from rows if isinstance(rows, list) else [rows]
        url = page["links"].get("next")


def check_app():
    app, = pages("apps/" + ENV["ASC_APP_ID"], {"fields[apps]": "bundleId"})
    require(app["id"] == ENV["ASC_APP_ID"] and
            app["attributes"]["bundleId"] == ENV["BUNDLE"], "Wrong ASC application")
    bundle, = pages("bundleIds", {"filter[identifier]": ENV["BUNDLE"]})
    require(bundle["attributes"]["identifier"] == ENV["BUNDLE"], "Wrong bundle record")
    profiles = pages("bundleIds/" + bundle["id"] + "/profiles", {
        "fields[profiles]": "profileType,profileState,profileContent,expirationDate"})
    for row in profiles:
        a = row["attributes"]
        if a["profileType"] != "IOS_APP_STORE" or a["profileState"] != "ACTIVE":
            continue
        if not a.get("profileContent"):
            profile, = pages("profiles/" + row["id"], {"fields[profiles]": "profileContent"})
            a = profile["attributes"]
        decoded = subprocess.run(["/usr/bin/security", "cms", "-D"],
                                 input=base64.b64decode(a["profileContent"]),
                                 capture_output=True, timeout=20, check=True)
        p = plistlib.loads(decoded.stdout)
        e = p["Entitlements"]
        if (p["TeamIdentifier"] == [ENV["APPLE_TEAM_ID"]]
                and p["ExpirationDate"] > dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
                and e["application-identifier"] == ENV["APPLE_TEAM_ID"] + "." + ENV["BUNDLE"]
                and not e.get("get-task-allow") and not p.get("ProvisionedDevices")
                and not p.get("ProvisionsAllDevices")):
            return
    raise ValueError("No active App Store profile for the exact app and team")


def builds(number=None):
    query = {"filter[app]": ENV["ASC_APP_ID"], "filter[preReleaseVersion.platform]": "IOS",
             "fields[builds]": "version,processingState,buildAudienceType", "limit": 200}
    if number is not None:
        query.update({"filter[version]": number,
                      "filter[preReleaseVersion.version]": ENV["APP_VERSION"]})
    return list(pages("builds", query))


def next_number(rows, main_ordinal):
    # One stable number per main commit, even before ASC lists an earlier submission.
    majors = [int(row["attributes"]["version"].split(".")[0]) for row in rows]
    require(int(main_ordinal) > max(majors, default=0),
            "Source build number is not fresh. Inspect the existing Apple build.")
    return main_ordinal


def record(**updates):
    manifest = Path(ENV["RECEIPTS"]) / "manifest.json"
    data = json.loads(manifest.read_text()) if manifest.exists() else {}
    data.update(updates)
    tmp = manifest.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(manifest)


def upload():
    # Owner requires one submission, even on timeout or an ambiguous response.
    manifest = json.loads((Path(ENV["RECEIPTS"]) / "manifest.json").read_text())
    require(manifest["processing"] == "UPLOAD_RESERVED"
            and manifest["upload_attempted"] is False
            and manifest["source_sha"] == ENV["SOURCE_SHA"]
            and manifest["app_id"] == ENV["ASC_APP_ID"]
            and manifest["bundle_id"] == ENV["BUNDLE"]
            and manifest["version"] == ENV["APP_VERSION"]
            and manifest["build_number"] == ENV["BUILD_NUMBER"], "No fresh reservation")
    ipa = Path(ENV["WORK"]) / "Mairon.ipa"
    h = hashlib.sha256()
    with ipa.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    digest = h.hexdigest()
    require(digest == manifest["ipa_sha256"], "IPA changed after verification")
    record(upload_attempted=True, processing="SUBMISSION_UNCONFIRMED")
    result = subprocess.run(
        ["xcrun", "altool", "--upload-package", str(ipa), "--type", "ios",
         "--apple-id", manifest["app_id"], "--bundle-id", manifest["bundle_id"],
         "--bundle-version", manifest["build_number"],
         "--bundle-short-version-string", manifest["version"],
         "--api-key", ENV["ASC_KEY_ID"],
         "--api-issuer", ENV["ASC_ISSUER_ID"], "--p8-file-path", ENV["ASC_KEY_PATH"],
         "--output-format", "normal"], capture_output=True, timeout=900)
    response = result.stdout + b"\n" + result.stderr
    record(upload_exit=result.returncode, upload_response_sha256=hashlib.sha256(response).hexdigest())
    require(result.returncode == 0, "Upload unconfirmed. Reconcile this build. Do not retry.")
    ids = {str(UUID(value)) for value in re.findall(
        r"(?im)^\s*Delivery (?:UUID|ID):\s*([a-f0-9-]{36})\s*$",
        response.decode("utf-8", errors="replace"))}
    require(len(ids) == 1, "Missing or ambiguous Apple delivery UUID. Do not retry.")
    record(delivery_id=ids.pop(), processing="SUBMITTED")


def linked_build(receipt):
    # The source, package, delivery and ASC build must describe one internal submission.
    delivery = str(UUID(receipt.get("delivery_id", "")))
    query = {"filter[platform]": "IOS", "filter[cfBundleVersion]": receipt["build_number"],
             "filter[cfBundleShortVersionString]": receipt["version"], "include": "build"}
    matches = [r for r in pages("apps/" + receipt["app_id"] + "/buildUploads", query)
               if r["type"] == "buildUploads" and r["id"].lower() == delivery]
    if not matches:
        return None
    row, = matches
    attrs = row["attributes"]
    require(attrs["platform"] == "IOS" and attrs["cfBundleVersion"] == receipt["build_number"]
            and attrs["cfBundleShortVersionString"] == receipt["version"], "Wrong Apple upload")
    state = attrs["state"]["state"]
    if state == "FAILED":
        record(processing="UPLOAD_FAILED")
        raise ValueError("Apple upload failed")
    if state in ("PROCESSING", "AWAITING_UPLOAD"):
        record(processing="UPLOAD_" + state)
        return None
    require(state == "COMPLETE", "Unexpected Apple upload state")
    link = row.get("relationships", {}).get("build", {}).get("data")
    if link is None:
        return None
    require(link["type"] == "builds" and link["id"], "Wrong Apple build relationship")
    return link["id"]


def reconcile(attempts=60):
    path = Path(ENV["RECEIPTS"]) / "manifest.json"
    require(path.is_file(), "Original submission manifest required")
    receipt = json.loads(path.read_text())
    require(receipt.get("run_id") == (ENV.get("ORIGINAL_RUN") or ENV["GITHUB_RUN_ID"])
            and receipt.get("source_sha") == ENV["SOURCE_SHA"]
            and receipt.get("build_number") == ENV["BUILD_NUMBER"]
            and receipt.get("app_id") == ENV["ASC_APP_ID"]
            and receipt.get("bundle_id") == ENV["BUNDLE"]
            and receipt.get("version") == ENV["APP_VERSION"]
            and receipt.get("get_task_allow") is False
            and re.fullmatch("[0-9a-f]{64}", receipt.get("ipa_sha256", "")),
            "Release manifest does not match this source, run, or Apple build")
    acknowledged = (receipt.get("upload_attempted") is True and receipt.get("upload_exit") == 0
                    and re.fullmatch("[0-9a-f]{64}", receipt.get("upload_response_sha256", "")))
    require(acknowledged, "Upload not acknowledged. Inspect Apple before any further action.")
    record(processing="RECONCILING")
    for i in range(attempts):
        expected_id = linked_build(receipt)
        rows = builds(ENV["BUILD_NUMBER"]) if expected_id else []
        require(len(rows) <= 1, "Ambiguous Apple build identity")
        if rows:
            row, = rows
            attrs = row["attributes"]
            state = attrs["processingState"]
            require(attrs["version"] == ENV["BUILD_NUMBER"], "Unexpected Apple build")
            require(row["id"] == expected_id == receipt.get("asc_build_id", expected_id),
                    "Build does not belong to the acknowledged Apple delivery")
            if state not in ("VALID", "PROCESSING"):
                record(asc_build_id=row["id"], processing=state)
            require(state in ("VALID", "PROCESSING"), "Apple rejected this build")
            require(attrs.get("buildAudienceType") == "INTERNAL_ONLY",
                    "Apple did not confirm internal-only distribution")
            record(asc_build_id=row["id"], processing=state, audience="INTERNAL_ONLY")
            if state == "VALID":
                print("ASC confirmed VALID and INTERNAL_ONLY")
                return
        if i + 1 < attempts:
            time.sleep(30)
    raise ValueError("Processing unconfirmed. Reconcile this build without uploading again.")


def main(action):
    if action == "preflight":
        record(source_sha=ENV["SOURCE_SHA"], app_id=ENV["ASC_APP_ID"], bundle_id=ENV["BUNDLE"],
               run_id=ENV["GITHUB_RUN_ID"], upload_attempted=False, processing="NOT_SUBMITTED")
        check_app()
        number = next_number(builds(), ENV["BUILD_NUMBER"])
        record(app_and_profile_verified=True, build_number=number)
        print("App, team profile and build inventory verified. Cloud signing remains a separate prerequisite.")
    elif action == "reserve":
        next_number(builds(), ENV["BUILD_NUMBER"])
        proof = json.loads((Path(ENV["RECEIPTS"]) / "verified.json").read_text())
        require(proof["source_sha"] == ENV["SOURCE_SHA"] and
                proof["build_number"] == ENV["BUILD_NUMBER"] and
                proof["version"] == ENV["APP_VERSION"] and
                proof["bundle_id"] == ENV["BUNDLE"] and proof["get_task_allow"] is False,
                "IPA receipt mismatch")
        record(**proof, processing="UPLOAD_RESERVED")
    elif action == "upload":
        upload()
    elif action == "reconcile":
        reconcile()
    else:
        raise ValueError("Unknown operation")


if __name__ == "__main__":
    main(sys.argv[1])
