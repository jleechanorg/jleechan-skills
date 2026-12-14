#!/usr/bin/env python3
"""Synthetic replay of the chat relay and each revision's client delivery policy.

No Messages, network or real peer is used: imsg is a fake runner and time is virtual.
  replay --rev NAME=SCRIPTS_DIR ...   per-stage timings per revision and scenario
  latency                             polling versus long-poll, time to ack and to reply
  media                               outbound and inline photo, video and file through the relay
"""
import argparse
import base64
import importlib.util
import json
import statistics
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from subprocess import CompletedProcess

PEER = "+15551234567"
TOKEN = "synthetic-token-that-is-at-least-thirty-two-chars"


def load(scripts):
    scripts = str(Path(scripts).resolve())
    sys.path.insert(0, scripts)
    try:
        for name in ("mairon_chat", "mairon_poll", "mairon_routing", "mairon_upload", "mairon_thread", "mairon_reviews", "mairon_decision_delivery"):
            sys.modules.pop(name, None)
        spec = importlib.util.spec_from_file_location("chat_" + str(abs(hash(scripts))), scripts + "/mairon_chat.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(scripts)


class Clock:
    now = 0.0


class FakeImsg:
    def __init__(self, reply_at=None, clock=None, send_delay=0.0, attachments=None):
        self.reply_at, self.clock, self.send_delay = reply_at, clock or Clock(), send_delay
        self.attachments, self.sent, self.ids = attachments or [], [], []

    def __call__(self, command, **_kwargs):
        verb = command[1]
        if verb == "chats":
            return CompletedProcess(command, 0, json.dumps({"id": 7, "identifier": PEER, "service": "iMessage"}), "")
        if verb == "send":
            time.sleep(self.send_delay)
            self.sent.append(command)
            return CompletedProcess(command, 0, "{}", "")
        if verb == "history":
            rows = []
            if self.reply_at is not None and self.clock.now >= self.reply_at:
                for identifier in self.ids:
                    rows.append({"sender": PEER, "is_from_me": False,
                                 "text": f"MAIRON {identifier} | synthetic answer",
                                 "attachments": self.attachments})
            return CompletedProcess(command, 0, "\n".join(map(json.dumps, rows)), "")
        raise AssertionError(verb)


class Relay:
    def __init__(self, module, imsg, attachment_root=None, **options):
        self.tmp = tempfile.TemporaryDirectory()
        extra = dict(options)
        if attachment_root and "attachment_root" in module.create_handler.__code__.co_varnames:
            extra["attachment_root"] = attachment_root
        handler = module.create_handler(Path(self.tmp.name), TOKEN, PEER, imsg, **extra)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.handler, self.url = handler, f"http://127.0.0.1:{self.server.server_port}/v1/chat"

    def post(self, body, raw=False):
        request = urllib.request.Request(
            self.url, json.dumps(body).encode(),
            {"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                data = response.read()
                return response.status, (data if raw else json.loads(data)), response.headers.get_content_type()
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read()), None

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()


class Policy:
    """Client delivery policy read from each revision's app source."""

    def __init__(self, polls, delay, stop_on_error, uncertain_overrides, backoff=None):
        self.polls, self.delay, self.stop_on_error = polls, delay, stop_on_error
        self.uncertain_overrides, self.backoff = uncertain_overrides, backoff


POLICIES = {
    # 02585251 MaironApp.sendChat: 12 polls, 3 s apart, any thrown error ends the wait.
    "pre-tab": Policy(12, 3.0, True, False),
    # f9325c85 LaneThreads.startPolling: 20 polls, 3 s apart, a thrown error returns.
    "build7": Policy(20, 3.0, True, True),
    # Head: 0.5 s base, doubling to 8 s after a failed check, no poll cap while the app is active.
    "candidate": Policy(None, 0.5, False, False, backoff=8.0),
}


def run_client(policy, relay, ident, clock, imsg, error_polls, horizon=120.0):
    """Returns (virtual seconds when the app shows the reply or None, final app state)."""
    start = clock.now
    status, turn, _ = relay.post({"op": "send", "id": ident, "text": "Synthetic"})
    imsg.ids.append(ident)
    state, delay, poll = "waiting", policy.delay, 0
    while (policy.polls is None or poll < policy.polls) and clock.now - start < horizon:
        clock.now += delay
        poll += 1
        if poll in error_polls:
            if policy.stop_on_error:
                return None, state
            delay = min(policy.backoff, delay * 2)
            continue
        delay = policy.delay
        _, turn, _ = relay.post({"op": "status", "id": ident})
        if turn["state"] == "replied":
            return round(clock.now - start, 2), "replied"
        if turn["state"] == "uncertain" and policy.uncertain_overrides:
            state = "uncertain"
    return None, state


SCENARIOS = {
    "S1 reply at 4s": dict(reply_after=4.0, errors=set()),
    "S2 reply at 45s": dict(reply_after=45.0, errors=set()),
    "S3 reply at 8s, status error on poll 2": dict(reply_after=8.0, errors={2}),
    "S4 reply at 70s": dict(reply_after=70.0, errors=set()),
}


def replay(revisions):
    rows = []
    for name, scripts in revisions:
        module = load(scripts)
        policy = POLICIES[name]
        for label, scenario in SCENARIOS.items():
            clock = Clock()
            imsg = FakeImsg(reply_at=scenario["reply_after"], clock=clock, send_delay=0.15)
            relay = Relay(module, imsg)
            ident = "f0a1640d-9c12-41ba-884c-2b3d591b0241"
            began = time.perf_counter()
            relay.post({"op": "send", "id": ident, "text": "Synthetic"})
            ack_ms = round((time.perf_counter() - began) * 1000)
            relay.close()
            clock.now = 0.0
            imsg = FakeImsg(reply_at=scenario["reply_after"], clock=clock)
            relay = Relay(module, imsg)
            shown, final = run_client(policy, relay, ident, clock, imsg, scenario["errors"])
            relay.close()
            rows.append({"revision": name, "scenario": label, "ack_ms": ack_ms,
                         "relay_reply_available_s": scenario["reply_after"],
                         "app_shows_reply_s": shown, "final_app_state": final})
    return rows


def latency(module, trials=12):
    results = {}
    for mode in ("poll_0.5s", "long_poll_6s"):
        samples, requests, ack = [], 0, []
        for trial in range(trials):
            imsg = FakeImsg()
            relay = Relay(module, imsg, background=True)
            threading.Thread(target=relay.handler.watch_replies, daemon=True).start()
            ident = "f0a1640d-9c12-41ba-884c-2b3d591b0%03d" % trial
            began = time.perf_counter()
            relay.post({"op": "send", "id": ident, "text": "Synthetic"})
            ack.append((time.perf_counter() - began) * 1000)
            imsg.ids.append(ident)
            planned = began + 1.0 + trial * 0.083
            imsg.reply_at, imsg.clock = 50.0, Clock()
            fired = []

            def fire(i=imsg):
                fired.append(time.perf_counter())
                i.clock.now = 99.0

            threading.Timer(max(0, planned - time.perf_counter()), fire).start()
            body = {"op": "status", "id": ident, "lane": "instinct"}
            if mode == "long_poll_6s":
                body["wait_ms"] = 6000
            while True:
                requests += 1
                _, turn, _ = relay.post(body)
                if turn["state"] == "replied":
                    samples.append((time.perf_counter() - fired[0]) * 1000)
                    break
                if mode == "poll_0.5s":
                    time.sleep(0.5)
            relay.handler.stop_watcher()
            relay.close()
        results[mode] = {"ack_ms_median": round(statistics.median(ack)),
                         "reply_visible_ms_median": round(statistics.median(samples)),
                         "reply_visible_ms_max": round(max(samples)),
                         "requests_per_turn": round(requests / trials, 1)}
    return results


FIXTURES = {
    "image": ("photo.png", base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="), "image/png"),
    "video": ("clip.mp4", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64, "video/mp4"),
    "file": ("notes.txt", b"synthetic file body\n", "text/plain"),
}


def media(module):
    out = {}
    for kind, (name, data, mime) in FIXTURES.items():
        root = tempfile.TemporaryDirectory()
        path = Path(root.name) / "att" / name
        path.parent.mkdir()
        path.write_bytes(data)
        clock = Clock()
        imsg = FakeImsg(reply_at=0.0, clock=clock,
                        attachments=[{"guid": "att-" + kind, "filename": str(path), "mime_type": mime}])
        relay = Relay(module, imsg, attachment_root=root.name)
        ident = {"image": "10000000-0000-4000-8000-000000000001",
                 "video": "10000000-0000-4000-8000-000000000002",
                 "file": "10000000-0000-4000-8000-000000000003"}[kind]
        imsg.ids.append(ident)
        status, turn, _ = relay.post({"op": "send", "id": ident, "text": "Synthetic " + kind,
                                       "attachment": {"name": name, "kind": kind,
                                                      "data": base64.b64encode(data).decode()}})
        outbound = imsg.sent[-1] if imsg.sent else []
        staged = "--file" in outbound
        _, status_turn, _ = relay.post({"op": "status", "id": ident})
        entry = (status_turn.get("media") or [{}])[0]
        code, body, content_type = relay.post(
            {"op": "media", "lane": "instinct", "id": ident, "attachment": entry.get("id", "")}, raw=True)
        out[kind] = {"outbound_http": status, "outbound_state": turn.get("state"), "send_has_file_flag": staged,
                     "inline_state": status_turn.get("state"), "inline_media_kind": entry.get("kind"),
                     "media_http": code, "media_content_type": content_type,
                     "media_bytes_equal": body == data}
        relay.close()
        root.cleanup()
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    replay_parser = sub.add_parser("replay")
    replay_parser.add_argument("--rev", action="append", required=True, metavar="NAME=SCRIPTS_DIR")
    for name in ("latency", "media"):
        sub.add_parser(name).add_argument("--scripts", default=str(Path(__file__).parent))
    args = parser.parse_args()
    if args.command == "replay":
        print(json.dumps(replay([tuple(item.split("=", 1)) for item in args.rev]), indent=1))
    else:
        module = load(args.scripts)
        print(json.dumps(latency(module) if args.command == "latency" else media(module), indent=1))


if __name__ == "__main__":
    main()
