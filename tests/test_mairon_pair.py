import json
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from scripts.mairon_pair import (
    PairingError,
    device_is_ready,
    device_is_unlocked,
    find_supervisor_endpoint,
    main,
    make_pairing_payload,
    pair,
    parse_instinct_contact,
    parse_phone_receipt,
)


class MaironPairTests(unittest.TestCase):
    def test_overlapping_installer_cannot_start_another_transfer(self):
        argv = ["--device", "phone", "--host", "queue", "--contact-file", "local.json"]
        calls = []

        def transfer(*args):
            calls.append(args)
            if len(calls) == 1:
                self.assertEqual(main(argv), 1)
            return 0

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("pathlib.Path.home", return_value=Path(tmp)),
            patch("scripts.mairon_pair.pair", side_effect=transfer),
        ):
            self.assertEqual(main(argv), 0)
            self.assertEqual(len(calls), 1)
            self.assertEqual(main(argv), 0)

    def test_contact_accepts_one_phone_or_email(self):
        self.assertEqual(parse_instinct_contact(" +15551234567 "), "+15551234567")
        self.assertEqual(parse_instinct_contact("peer@example.org"), "peer@example.org")
        for value in (
            "",
            "+15551234567,+15550000000",
            "first@example.org second@example.org",
            "peer@example.org;other@example.org",
            "https://example.org",
        ):
            with self.subTest(value=value), self.assertRaises(PairingError):
                parse_instinct_contact(value)

    def test_selects_only_the_unique_loopback_supervisor_route(self):
        serve = {
            "Web": {
                "https://ubuntu.example.ts.net:8443": {
                    "Handlers": {"/": {"Proxy": "http://127.0.0.1:18794"}}
                },
                "https://other.example.ts.net:8443": {
                    "Handlers": {"/": {"Proxy": "http://127.0.0.1:3000"}}
                },
            }
        }
        self.assertEqual(
            find_supervisor_endpoint(serve, "ubuntu.example.ts.net."),
            "https://ubuntu.example.ts.net:8443",
        )
        serve["Web"]["https://duplicate.example.ts.net:8443"] = serve["Web"][
            "https://ubuntu.example.ts.net:8443"
        ]
        with self.assertRaises(PairingError):
            find_supervisor_endpoint(serve, "ubuntu.example.ts.net")
        with self.assertRaises(PairingError):
            find_supervisor_endpoint({"Web": {}}, "ubuntu.example.ts.net")
        for serve_status in (
            None,
            {"Web": None},
            {"Web": {"bad": None}},
            {"Web": {"bad": {"Handlers": {"/": None}}}},
        ):
            with self.subTest(serve_status=serve_status), self.assertRaises(PairingError):
                find_supervisor_endpoint(serve_status, "ubuntu.example.ts.net")
        with self.assertRaises(PairingError):
            find_supervisor_endpoint(
                {
                    "Web": {
                        "other.ts.net:8443": serve["Web"][
                            "https://ubuntu.example.ts.net:8443"
                        ]
                    }
                },
                "ubuntu.example.ts.net",
            )

    def test_shadowed_work_route_refuses_pairing(self):
        for subpath in ("/v1", "/v1/", "/v1/work"):
            serve = {
                "Web": {
                    "queue.example.ts.net:8443": {
                        "Handlers": {
                            "/": {"Proxy": "http://127.0.0.1:18794"},
                            subpath: {"Proxy": "http://127.0.0.1:9999"},
                        }
                    }
                }
            }
            with self.subTest(subpath=subpath), self.assertRaises(PairingError):
                find_supervisor_endpoint(serve, "queue.example.ts.net")

    def test_pairing_payload_has_short_lifetime_and_valid_nonce(self):
        payload = make_pairing_payload(
            contact="peer@example.org",
            endpoint="https://ubuntu.example.ts.net:8443",
            bearer="b" * 40,
            now=100,
            nonce="12345678-1234-4234-8234-123456789abc",
        )
        self.assertEqual(
            set(payload), {"contact", "endpoint", "bearer", "nonce", "expires"}
        )
        self.assertEqual(payload["expires"], 400)
        self.assertEqual(str(uuid.UUID(payload["nonce"])), payload["nonce"])
        for endpoint in (
            "http://ubuntu.example.ts.net:8443",
            "https://user:secret@ubuntu.example.ts.net:8443",
            "https://ubuntu.example.ts.net:8443/path",
        ):
            with self.subTest(endpoint=endpoint), self.assertRaises(PairingError):
                make_pairing_payload(
                    contact="peer@example.org",
                    endpoint=endpoint,
                    bearer="b" * 40,
                    now=100,
                )

    def test_phone_receipt_must_match_nonce_and_confirm_live_queue(self):
        nonce = "12345678-1234-4234-8234-123456789abc"
        receipt = json.dumps({"nonce": nonce, "status": "connected", "jobs": 13})
        self.assertEqual(parse_phone_receipt(receipt, nonce), 13)
        with self.assertRaises(PairingError):
            parse_phone_receipt(
                json.dumps({"nonce": "old-attempt", "status": "connected", "jobs": 1}),
                nonce,
            )
        for value in (
            {"nonce": "other", "status": "connected", "jobs": 13},
            {"nonce": nonce, "status": "offline", "jobs": 13},
            {"nonce": nonce, "status": [], "jobs": 13},
            {"nonce": nonce, "status": "connected", "jobs": -1},
            {"nonce": nonce, "status": "connected", "jobs": "13"},
        ):
            with self.subTest(value=value), self.assertRaises(PairingError):
                parse_phone_receipt(json.dumps(value), nonce)

    def test_paired_physical_iphone_is_selected_by_identifier_or_udid(self):
        listing = {
            "result": {
                "devices": [
                    {
                        "identifier": "device-id",
                        "hardwareProperties": {
                            "udid": "phone-udid",
                            "reality": "physical",
                            "deviceType": "iPhone",
                        },
                        "connectionProperties": {
                            "pairingState": "paired",
                            "tunnelState": "disconnected",
                        },
                    }
                ]
            }
        }
        self.assertTrue(device_is_ready("device-id", listing))
        self.assertTrue(device_is_ready("phone-udid", listing))
        self.assertFalse(device_is_ready("unknown", listing))

    def test_lock_state_requires_unlocked_device(self):
        self.assertTrue(
            device_is_unlocked(
                {"result": {"passcodeRequired": False, "unlockedSinceBoot": True}}
            )
        )
        self.assertFalse(
            device_is_unlocked(
                {"result": {"passcodeRequired": True, "unlockedSinceBoot": True}}
            )
        )
        self.assertFalse(
            device_is_unlocked(
                {"result": {"passcodeRequired": False, "unlockedSinceBoot": False}}
            )
        )

    def test_pair_stages_private_payload_and_waits_for_nonce_receipt(self):
        with tempfile.TemporaryDirectory() as temporary:
            contact_file = Path(temporary) / "instinct.json"
            contact_file.write_text(json.dumps({"imsg_contact": "+15551234567"}))
            copied = []
            calls = []
            poll_receipts = []

            def runner(argv, **kwargs):
                calls.append(argv)
                if "list" in argv:
                    return json.dumps(
                        {
                            "result": {
                                "devices": [
                                    {
                                        "identifier": "phone-id",
                                        "properties": {
                                            "hardware": {
                                                "reality": "physical",
                                                "deviceType": "iPhone",
                                            },
                                            "connection": {
                                                "pairingState": "paired",
                                                "state": "disconnected",
                                            },
                                        },
                                    }
                                ]
                            }
                        }
                    )
                return json.dumps(
                    {"result": {"passcodeRequired": False, "unlockedSinceBoot": True}}
                )

            def get_remote_pair(host):
                self.assertEqual(host, "linux")
                return "https://ubuntu.example.ts.net:8443", "s" * 40, 12

            def copy_to(device, source, command_runner):
                self.assertEqual(device, "phone-id")
                self.assertIs(command_runner, runner)
                value = json.loads(source.read_text())
                self.assertEqual(os.stat(source).st_mode & 0o777, 0o600)
                copied.append(value)

            def launch(device, command_runner):
                self.assertEqual(device, "phone-id")

            def read_result(device, destination, command_runner):
                if len(poll_receipts) == 0:
                    poll_receipts.append("stale")
                    destination.write_text(
                        json.dumps(
                            {
                                "nonce": "previous-attempt",
                                "status": "connected",
                                "jobs": 1,
                            }
                        )
                    )
                    return "copied"
                destination.write_text(
                    json.dumps(
                        {"nonce": copied[0]["nonce"], "status": "connected", "jobs": 12}
                    )
                )
                return "copied"

            self.assertEqual(
                pair(
                    "phone-id",
                    "linux",
                    contact_file,
                    runner=runner,
                    get_remote_pair=get_remote_pair,
                    copy_to=copy_to,
                    launch=launch,
                    read_result=read_result,
                    clock=lambda: 100,
                    sleeper=lambda _seconds: None,
                ),
                12,
            )
            self.assertEqual(copied[0]["expires"], 400)
            self.assertEqual(copied[0]["bearer"], "s" * 40)
            self.assertTrue(all("s" * 40 not in str(argv) for argv in calls))

    def test_failed_launch_attempts_to_clear_staged_payload(self):
        with tempfile.TemporaryDirectory() as temporary:
            contact_file = Path(temporary) / "instinct.json"
            contact_file.write_text(json.dumps({"imsg_contact": "+15551234567"}))
            staged = []

            def runner(argv, **kwargs):
                if "list" in argv:
                    return json.dumps(
                        {
                            "result": {
                                "devices": [
                                    {
                                        "identifier": "phone-id",
                                        "properties": {
                                            "hardware": {
                                                "reality": "physical",
                                                "deviceType": "iPhone",
                                            },
                                            "connection": {"pairingState": "paired"},
                                        },
                                    }
                                ]
                            }
                        }
                    )
                return json.dumps(
                    {"result": {"passcodeRequired": False, "unlockedSinceBoot": True}}
                )

            def copy_to(_device, source, _runner):
                staged.append(json.loads(source.read_text()))

            def launch(_device, _runner):
                raise PairingError("launch failed")

            with self.assertRaises(PairingError):
                pair(
                    "phone-id",
                    "linux",
                    contact_file,
                    runner=runner,
                    get_remote_pair=lambda _host: (
                        "https://ubuntu.example.ts.net:8443",
                        "s" * 40,
                        0,
                    ),
                    copy_to=copy_to,
                    launch=launch,
                    clock=lambda: 100,
                )
            self.assertEqual(staged[0]["bearer"], "s" * 40)
            self.assertEqual(staged[1], {})


if __name__ == "__main__":
    unittest.main()
