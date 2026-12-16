#!/usr/bin/env python3
"""Prepare one app-private receipt from a recorded direct-install session.

Offline only: never invokes CoreDevice, contacts a device, or writes its container.
See install-receipt.md for the caller's capture and validation contract.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path, PurePosixPath
import plistlib
import sys
from urllib.parse import unquote, urlsplit
from uuid import UUID


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def iso(s):
    value = datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    require(value.strftime("%Y-%m-%dT%H:%M:%SZ") == s, "noncanonical session time")
    return value


def generation(url):
    p = urlsplit(url)
    require(p.scheme == "file" and p.netloc in ("", "localhost") and not p.query and not p.fragment,
            "expected installed file URL")
    path = PurePosixPath(unquote(p.path))
    require(path.is_absolute() and path.suffix == ".app" and ".." not in path.parts, "expected app bundle path")
    return hashlib.sha256(str(UUID(path.parent.name)).encode()).hexdigest()


def prepare(session, plist, before_raw, install_raw, after_raw):
    start, confirm, inventory = (iso(session[k]) for k in ("started_at", "confirmed_at", "inventory_at"))
    require(start <= confirm <= inventory and (confirm - start).total_seconds() <= 600
            and (inventory - confirm).total_seconds() <= 180, "session times are not a bounded install and readback")
    device = str(UUID(session["device_identifier"]))
    # The caller proves session custody; this rejects mixing receipts or replacing a member of that session.
    receipts = []
    for name, data, command in (("before", before_raw, "devicectl.device.info.apps"),
                                ("install", install_raw, "devicectl.device.install.app"),
                                ("after", after_raw, "devicectl.device.info.apps")):
        require(hashlib.sha256(data).hexdigest() == session["receipts"][name], "receipt digest mismatch")
        record = json.loads(data)
        info, result = record["info"], record["result"]
        require(info["commandType"] == command and info["outcome"] == "success", "unsuccessful or wrong command receipt")
        require(str(UUID(result["deviceIdentifier"])) == device, "different device in install receipts")
        receipts.append(result)
    before, installed, after = receipts
    bundle, version, build = (plist[k] for k in ("CFBundleIdentifier", "CFBundleShortVersionString", "CFBundleVersion"))
    require(all(isinstance(x, str) and 0 < len(x) <= 150 for x in (bundle, version, build)), "invalid artifact identity")
    require(bundle == session["bundle_identifier"], "different expected bundle")
    old = [a for a in before["apps"] if a["bundleIdentifier"] == bundle]
    got = [a for a in installed["installedApplications"] if a["bundleID"] == bundle]
    current = [a for a in after["apps"] if a["bundleIdentifier"] == bundle]
    require(len(old) <= 1 and len(got) == len(current) == 1, "ambiguous or missing exact app")
    require(type(got[0]["databaseSequenceNumber"]) is int and got[0]["databaseSequenceNumber"] > 0,
            "missing successful install sequence")
    require(current[0]["version"] == version and current[0]["bundleVersion"] == build, "installed version/build differ from artifact")
    final = generation(current[0]["url"])
    require(final == generation(got[0]["installationURL"]), "installer/inventory generation mismatch")
    require(not old or generation(old[0]["url"]) != final, "replacement generation did not change")
    return {"schema": 1, "bundle": bundle, "version": version, "build": build,
            "generation": final, "confirmedAt": session["confirmed_at"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("session", "info-plist", "before", "install", "after"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    try:
        session = json.loads(args.session.read_bytes())
        plist_bytes = args.info_plist.read_bytes()
        require(hashlib.sha256(plist_bytes).hexdigest() == session["info_plist_sha256"], "artifact plist digest mismatch")
        result = prepare(session, plistlib.loads(plist_bytes), *(getattr(args, k).read_bytes() for k in ("before", "install", "after")))
    except (KeyError, OSError, TypeError, ValueError, plistlib.InvalidFileException) as error:
        print(f"No install confirmation: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
