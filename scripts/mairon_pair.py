#!/usr/bin/env python3
"""Provision an already paired development iPhone with existing Mairon access."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

BUNDLE_ID = "local.mairon.prototype"
PAIR_PATH = "Library/Caches/mairon-pair.json"
RESULT_PATH = "Library/Caches/mairon-pair-result.json"
PAIR_TTL_SECONDS = 300
REMOTE_PROBE = r"""
import http.client, json, pathlib, ssl, subprocess, sys
request = json.load(sys.stdin)
endpoint = request["endpoint"]
from urllib.parse import urlsplit
parts = urlsplit(endpoint)
status = json.loads(subprocess.check_output(["tailscale", "status", "--json"]))
dns_name = status.get("Self", {}).get("DNSName", "").rstrip(".").lower()
if not dns_name or parts.hostname.rstrip(".").lower() != dns_name:
    raise SystemExit(5)
serve = json.loads(subprocess.check_output(["tailscale", "serve", "status", "--json"]))
handlers = serve["Web"][parts.netloc]["Handlers"]
if set(handlers) != {"/"} or handlers["/"].get("Proxy") != "http://127.0.0.1:18794":
    raise SystemExit(6)
bearer = pathlib.Path.home().joinpath(".config/mairon/bearer").read_text().strip()
if len(bearer) < 32:
    raise SystemExit(2)
conn = http.client.HTTPSConnection(parts.hostname, parts.port, timeout=8, context=ssl.create_default_context())
try:
    conn.request("POST", "/v1/work", '{"op":"list"}', {"Authorization":"Bearer " + bearer, "Content-Type":"application/json"})
    response = conn.getresponse()
    if response.status != 200:
        raise SystemExit(3)
    jobs = json.load(response)["jobs"]
    if not isinstance(jobs, list):
        raise SystemExit(4)
    print(json.dumps({"bearer":bearer, "jobs":len(jobs)}))
finally:
    conn.close()
""".strip()


class PairingError(Exception):
    """A safe, user-facing setup failure with no credential values."""


class StalePairingReceipt(PairingError):
    """A receipt from an earlier pairing attempt, safe to poll past."""


class ConnectionUnconfirmed(PairingError):
    """A matching receipt proves consumption, even when the list was unavailable."""


def parse_instinct_contact(value: str) -> str:
    value = value.strip()
    if re.fullmatch(r"\+[1-9][0-9]{7,14}", value):
        return value
    if re.fullmatch(
        r"[A-Za-z0-9._+-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+",
        value,
    ):
        return value
    raise PairingError("the Instinct contact must be one phone number or email address")


def endpoint_from_serve_key(key: str) -> str:
    key = key.strip()
    endpoint = key if "://" in key else "https://" + key
    parts = urlsplit(endpoint)
    try:
        port = parts.port
    except ValueError as exc:
        raise PairingError("the Tailscale Serve address is invalid") from exc
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or port is None
    ):
        raise PairingError("the Tailscale Serve address is invalid")
    return f"https://{parts.hostname}:{port}"


def find_supervisor_endpoint(serve_status: dict, dns_name: str) -> str:
    # Authority: mairon/README.md:98-104 requires the authenticated queue host's own Serve origin.
    # Require a dedicated HTTPS origin. A narrower handler could intercept
    # the Authorization header even when the root proxy looks correct.
    if not isinstance(serve_status, dict) or not isinstance(
        serve_status.get("Web"), dict
    ):
        raise PairingError("Tailscale Serve status is unavailable or invalid")
    candidates = set()
    for key, route in serve_status["Web"].items():
        if not isinstance(route, dict):
            raise PairingError("Tailscale Serve route is invalid")
        handlers = route.get("Handlers", {})
        if not isinstance(handlers, dict):
            raise PairingError("Tailscale Serve handlers are invalid")
        root_handler = handlers.get("/", {})
        if not isinstance(root_handler, dict):
            raise PairingError("Tailscale Serve root handler is invalid")
        if root_handler.get("Proxy") == "http://127.0.0.1:18794":
            if set(handlers) != {"/"}:
                raise PairingError("the supervisor requires a dedicated Serve origin")
            candidates.add(endpoint_from_serve_key(key))
    expected_host = dns_name.rstrip(".").lower()
    if not expected_host or len(candidates) != 1:
        raise PairingError("Tailscale Serve must expose exactly one Mairon gateway")
    endpoint = candidates.pop()
    if urlsplit(endpoint).hostname.rstrip(".").lower() != expected_host:
        raise PairingError("the Mairon gateway does not match this Linux host")
    return endpoint


def make_pairing_payload(
    *, contact: str, endpoint: str, bearer: str, now=None, nonce=None
):
    # Authority: mairon/REPAIR-AND-CHAT.md:85-90 requires host identity, authenticated access and nonce correlation.
    contact = parse_instinct_contact(contact)
    canonical_endpoint = endpoint_from_serve_key(endpoint)
    if endpoint != canonical_endpoint:
        raise PairingError("the supervisor address must be an HTTPS origin")
    if (
        not isinstance(bearer, str)
        or len(bearer.strip()) < 32
        or not bearer.strip().isascii()
        or any(ord(char) < 33 or ord(char) > 126 for char in bearer.strip())
    ):
        raise PairingError("the supervisor credential is invalid")
    nonce = str(uuid.UUID(nonce)) if nonce is not None else str(uuid.uuid4())
    now = int(time.time()) if now is None else int(now)
    return {
        "contact": contact,
        "endpoint": endpoint,
        "bearer": bearer.strip(),
        "nonce": nonce,
        "expires": now + PAIR_TTL_SECONDS,
    }


def parse_phone_receipt(raw: str, expected_nonce: str) -> int:
    try:
        receipt = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise PairingError("the phone pairing receipt is invalid") from exc
    jobs = receipt.get("jobs") if isinstance(receipt, dict) else None
    status = receipt.get("status") if isinstance(receipt, dict) else None
    if (
        not isinstance(receipt, dict)
        or not isinstance(status, str)
        or status not in ("connected", "offline", "invalid")
        or isinstance(jobs, bool)
        or not isinstance(jobs, int)
        or jobs < 0
    ):
        raise PairingError(
            "the phone did not confirm a fresh authenticated gateway connection"
        )
    if receipt.get("nonce") != expected_nonce:
        raise StalePairingReceipt("the phone returned an earlier pairing receipt")
    if status != "connected":
        raise ConnectionUnconfirmed("the phone could not connect to the supervisor")
    return jobs


def device_is_ready(device_id: str, listing: dict) -> bool:
    devices = listing.get("result", {}).get("devices", [])
    for device in devices:
        properties = device.get("properties", {})
        hardware = properties.get("hardware", {})
        connection = properties.get("connection", {})
        if not hardware:
            hardware = device.get("hardwareProperties", {})
        if not connection:
            connection = device.get("connectionProperties", {})
        identifiers = {
            device.get("identifier"),
            hardware.get("udid"),
            device.get("hardwareProperties", {}).get("udid"),
        }
        if device_id not in identifiers:
            continue
        reality = hardware.get("reality")
        device_type = hardware.get("deviceType", "")
        pairing = connection.get("pairingState")
        return reality == "physical" and device_type == "iPhone" and pairing == "paired"
    return False


def device_is_unlocked(lock_state: dict) -> bool:
    state = lock_state.get("result", lock_state)
    return (
        state.get("passcodeRequired") is False
        and state.get("unlockedSinceBoot") is True
    )


def _run(argv, *, input_text=None, timeout=30):
    try:
        result = subprocess.run(
            argv,
            input=input_text,
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, UnicodeError, subprocess.TimeoutExpired) as exc:
        raise PairingError("a required device or host command failed") from exc
    if result.returncode:
        raise PairingError("a required device or host command failed")
    return result.stdout


def _load_contact(path: Path) -> str:
    try:
        value = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise PairingError(
            "the local Instinct configuration could not be read"
        ) from exc
    if not isinstance(value, dict) or not isinstance(value.get("imsg_contact"), str):
        raise PairingError("the local Instinct configuration has no single contact")
    return parse_instinct_contact(value["imsg_contact"])


def _ssh_remote(host: str, command: str, *, input_text=None) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,252}", host):
        raise PairingError("the SSH host alias is invalid")
    return _run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "--", host, command],
        input_text=input_text,
        timeout=20,
    )


def _get_remote_pair(host: str):
    try:
        serve = json.loads(_ssh_remote(host, "tailscale serve status --json"))
        status = json.loads(_ssh_remote(host, "tailscale status --json"))
    except (json.JSONDecodeError, PairingError) as exc:
        raise PairingError(
            "could not read the Linux Tailscale Serve configuration"
        ) from exc
    dns_name = (
        status.get("Self", {}).get("DNSName") if isinstance(status, dict) else None
    )
    if not isinstance(dns_name, str):
        raise PairingError("the Linux Tailscale identity is unavailable")
    endpoint = find_supervisor_endpoint(serve, dns_name)
    remote_command = "python3 -c " + shlex.quote(REMOTE_PROBE)
    try:
        result = json.loads(
            _ssh_remote(
                host, remote_command, input_text=json.dumps({"endpoint": endpoint})
            )
        )
    except (json.JSONDecodeError, PairingError) as exc:
        raise PairingError(
            "the Linux gateway did not pass its authenticated HTTPS check"
        ) from exc
    bearer = result.get("bearer") if isinstance(result, dict) else None
    jobs = result.get("jobs") if isinstance(result, dict) else None
    if (
        not isinstance(bearer, str)
        or isinstance(jobs, bool)
        or not isinstance(jobs, int)
        or jobs < 0
    ):
        raise PairingError("the Linux gateway returned an invalid setup result")
    return endpoint, bearer, jobs


def _copy_to(device: str, source: Path, runner=_run, *, target=PAIR_PATH):
    runner(
        [
            "xcrun",
            "devicectl",
            "device",
            "copy",
            "to",
            "--device",
            device,
            "--source",
            str(source),
            "--destination",
            target,
            "--domain-type",
            "appDataContainer",
            "--domain-identifier",
            BUNDLE_ID,
            "--timeout",
            "60",
        ],
        timeout=70,
    )


def _launch(device: str, runner=_run):
    runner(
        [
            "xcrun",
            "devicectl",
            "device",
            "process",
            "launch",
            "--device",
            device,
            "--terminate-existing",
            "--timeout",
            "30",
            BUNDLE_ID,
        ],
        timeout=40,
    )


def _read_result(device: str, destination: Path, runner=_run, *, source=RESULT_PATH):
    try:
        raw = runner(
            [
                "xcrun",
                "devicectl",
                "device",
                "copy",
                "from",
                "--device",
                device,
                "--source",
                source,
                "--destination",
                str(destination),
                "--domain-type",
                "appDataContainer",
                "--domain-identifier",
                BUNDLE_ID,
                "--timeout",
                "10",
            ],
            timeout=12,
        )
        return raw
    except PairingError:
        return None


def pair(
    device: str,
    host: str,
    contact_file: Path,
    *,
    runner=_run,
    get_remote_pair=_get_remote_pair,
    copy_to=_copy_to,
    launch=_launch,
    read_result=_read_result,
    check_unlocked=device_is_unlocked,
    parse_result=parse_phone_receipt,
    clock=time.time,
    sleeper=time.sleep,
):
    try:
        devices = json.loads(
            runner(["xcrun", "devicectl", "list", "devices", "--json-output", "-"])
        )
    except (json.JSONDecodeError, PairingError) as exc:
        raise PairingError("the paired-device list could not be read") from exc
    if not device_is_ready(device, devices):
        raise PairingError("select an already paired physical iPhone")
    try:
        lock_state = json.loads(
            runner(
                [
                    "xcrun",
                    "devicectl",
                    "device",
                    "info",
                    "lockState",
                    "--device",
                    device,
                    "--json-output",
                    "-",
                ]
            )
        )
    except (json.JSONDecodeError, PairingError) as exc:
        raise PairingError("the iPhone lock state could not be read") from exc
    if not check_unlocked(lock_state):
        raise PairingError("unlock the iPhone and retry")
    contact = _load_contact(contact_file)
    endpoint, bearer, _host_jobs = get_remote_pair(host)
    payload = make_pairing_payload(
        contact=contact, endpoint=endpoint, bearer=bearer, now=clock()
    )

    with tempfile.TemporaryDirectory(prefix="mairon-pair-") as temporary:
        os.chmod(temporary, 0o700)
        staged = Path(temporary) / "mairon-pair.json"
        descriptor = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as handle:
            json.dump(payload, handle)
        # Do not retain the secret in another local object after staging.
        bearer = None
        staged_nonce = payload["nonce"]
        payload["bearer"] = ""
        try:
            copy_to(device, staged, runner)
            staged.unlink()
            launch(device, runner)
        except (OSError, PairingError):
            _clear_staged_pair(device, temporary, copy_to, runner)
            raise PairingError("the iPhone could not receive or launch Mairon setup")
        result_path = Path(temporary) / "mairon-pair-result.json"
        deadline = time.monotonic() + 70
        while time.monotonic() < deadline:
            try:
                result = read_result(device, result_path, runner)
            except (OSError, subprocess.TimeoutExpired):
                result = None
            if result is not None and result_path.is_file():
                try:
                    jobs = parse_result(result_path.read_text(), staged_nonce)
                    return jobs
                except StalePairingReceipt:
                    pass
                except ConnectionUnconfirmed:
                    raise
                except (OSError, UnicodeError, PairingError):
                    _clear_staged_pair(device, temporary, copy_to, runner)
                    raise
            sleeper(1)
        _clear_staged_pair(device, temporary, copy_to, runner)
        raise PairingError("no matching iPhone receipt within the setup wait")


def _clear_staged_pair(device, temporary, copy_to, runner):
    clear_file = Path(temporary) / "mairon-pair-clear.json"
    try:
        clear_file.write_text("{}")
        os.chmod(clear_file, 0o600)
        copy_to(device, clear_file, runner)
    except (OSError, PairingError) as exc:
        raise PairingError(
            "could not clear staged data. Reconnect the phone and retry pairing. "
            "Rotate the gateway credential if the device is no longer trusted."
        ) from exc


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--device", required=True, help="identifier of the paired iPhone"
    )
    parser.add_argument(
        "--host", required=True, help="SSH alias for the Linux queue host"
    )
    parser.add_argument(
        "--contact-file", required=True, type=Path, help="local Instinct config JSON"
    )
    args = parser.parse_args(argv)
    try:
        # Authority: mairon/README.md:107-109 requires serialized setup and lock release on exit.
        # A single paired installer owns the phone cache and receipt slot.
        # The OS releases this advisory lock on exit, including interruption.
        cache = Path.home() / "Library/Caches/Mairon"
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (cache / "pair.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise PairingError("another pairing is running on this Mac") from exc
            jobs = pair(args.device, args.host, args.contact_file)
    except (OSError, ValueError):
        print(
            "Pairing failed. Check the private configuration and device connection.",
            file=sys.stderr,
        )
        return 1
    except PairingError as exc:
        print(f"Pairing failed: {exc}", file=sys.stderr)
        return 1
    print(
        f"Mairon is set up. The iPhone can reach the supervisor; {jobs} jobs are available."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
