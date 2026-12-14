"""Transfer a dedicated Mac chat credential to a paired development iPhone."""

import argparse
import fcntl
import http.client
import json
from functools import partial
from pathlib import Path

import mairon_pair as pairing


def chat_endpoint(state):
    status = json.loads(pairing._run(["tailscale", "status", "--json"]))
    name = status["Self"]["DNSName"].rstrip(".").lower()
    key = f"{name}:10000"
    config = json.loads(pairing._run(["tailscale", "serve", "status", "--json"]))
    handlers = config["Web"][key]["Handlers"]
    if handlers != {"/": {"Proxy": "http://127.0.0.1:18796"}} or config.get(
        "AllowFunnel", {}
    ).get(key):
        raise pairing.PairingError("chat requires its own private Mac HTTPS origin")
    bearer = (state / "bearer").read_text().strip()
    conn = http.client.HTTPSConnection(name, 10000, timeout=12)
    try:
        conn.request(
            "POST",
            "/v1/chat",
            '{"op":"ping"}',
            {"Authorization": "Bearer " + bearer, "Content-Type": "application/json"},
        )
        response = conn.getresponse()
        if response.status != 200 or json.load(response) != {"ok": True}:
            raise pairing.PairingError(
                "the Mac could not confirm the Instinct conversation"
            )
    finally:
        conn.close()
    return "https://" + key, bearer, None


def receipt(raw, nonce):
    result = json.loads(raw)
    if not isinstance(result, dict) or result.get("nonce") != nonce:
        raise pairing.StalePairingReceipt("waiting for the current phone")
    if result.get("status") != "connected":
        raise pairing.ConnectionUnconfirmed("the phone did not reach Mac Messages")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", required=True)
    args = parser.parse_args()
    state = Path.home() / ".local/share/mairon/chat"
    contact = Path.home() / ".config/instinct/config.json"
    cache = Path.home() / "Library/Caches/Mairon"
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (cache / "pair.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if (state / "peer").read_text().strip() != pairing._load_contact(contact):
            raise pairing.PairingError("the bridge peer does not match Instinct")
        pairing.pair(
            args.device,
            state,
            contact,
            get_remote_pair=chat_endpoint,
            copy_to=partial(pairing._copy_to, target="Library/Caches/mairon-chat.json"),
            read_result=partial(
                pairing._read_result, source="Library/Caches/mairon-chat-result.json"
            ),
            parse_result=receipt,
        )
    print("The iPhone confirmed the authenticated Mac chat route. No message sent.")


if __name__ == "__main__":
    try:
        main()
    except pairing.PairingError as exc:
        raise SystemExit(str(exc)) from None
    except (OSError, KeyError, TypeError, ValueError, http.client.HTTPException):
        raise SystemExit(
            "Check the Mac chat service, private route and paired device."
        ) from None
