"""Own the private real proxy/relay for every edge and run Mac plus optional Linux browser.

The SSH target must already be authorized. Forwarding is restricted to the same
loopback port, and each case has its own disposable synthetic ledger.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import urllib.request
import uuid
from contextlib import ExitStack

from browser_app_history import ROOT, PEER, TOKEN, FakeMessages, Store, create_handler, local_server, server

CASE = Path(__file__).with_name("browser_app_history_edges.py").resolve()
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "StrictHostKeyChecking=yes"]


def seed(relay_port, state):
    req = urllib.request.Request(f"http://127.0.0.1:{relay_port}/v1/chat", data=b'{"op":"lanes"}',
          headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=8) as response:
        lane = next(x for x in json.load(response)["lanes"] if x["id"] == "instinct")
    ledger = {}
    for n in range(1, 81):
        ident = str(uuid.UUID(int=n))
        payload = ("Must not appear after cancellation " if n == 80 else f"Synthetic page row {n} ") + ("🦋" * 10900) + '\\"'
        ledger["instinct:" + ident] = {"id": ident, "lane": "instinct", "app_history": True,
            "reply_revision": lane["revision"], "timeline": {"accepted": n}, "state": "pending", "text": payload}
    Store(state).write(ledger)
    return str(uuid.UUID(int=80))


def scenario(mode, dist, host=None, evidence=None):
    with ExitStack() as stack:
        state = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="mairon-edge-private-")))
        runner = FakeMessages()
        relay_port = server(stack, create_handler(state, TOKEN, PEER, runner))
        if mode == "swift":
            env = {**os.environ, "MAIRON_APP_HISTORY_FIXTURE_PORT": str(relay_port)}
            seed(relay_port, state)
            subprocess.run(["swift", "test", "--filter", "testSyntheticLoopbackLargeSavedHistoryAndFinalRemoval"],
                           cwd=ROOT / "mairon", env=env, timeout=150, check=True)
            assert not runner.sent
            return
        port = server(stack, local_server.create_handler(dist, TOKEN, "https://example.invalid", "unused", chat_port=relay_port))
        rest = [str(port), mode]
        if mode == "assembly": rest += ["--retired", seed(relay_port, state)]
        if evidence is not None and host is None: rest += ["--evidence", str(evidence)]
        if host:
            tunnel = subprocess.Popen([*SSH, "-N", "-o", "ExitOnForwardFailure=yes", "-R",
                f"127.0.0.1:{port}:127.0.0.1:{port}", host], stdin=subprocess.DEVNULL)
            def stop():
                if tunnel.poll() is None: tunnel.terminate()
                tunnel.wait(timeout=8)
            stack.callback(stop)
            subprocess.run([*SSH, host, "python3", "-u", "-", *rest], input=CASE.read_bytes(), timeout=100, check=True)
        else:
            subprocess.run([sys.executable, "-u", str(CASE), *rest], timeout=100, check=True)
        assert len(runner.sent) == (1 if mode == "receipt" else 0), len(runner.sent)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dist", required=True, type=Path)
    p.add_argument("--ssh-observer")
    p.add_argument("--evidence", type=Path)
    p.add_argument("--mode", choices=("pairing", "assembly", "receipt", "swift"), required=True)
    p.add_argument("--host", choices=("mac", "linux"), default="mac")
    a = p.parse_args()
    if a.host == "linux" and not a.ssh_observer: p.error("Missing explicit authorized host")
    scenario(a.mode, a.dist, a.ssh_observer if a.host == "linux" else None, a.evidence)


if __name__ == "__main__":
    main()
