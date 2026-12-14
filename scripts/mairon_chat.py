#!/usr/bin/env python3
"""Loopback-only, fixed-peer iMessage bridge for Mairon Instinct chat."""

from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import subprocess
import tempfile
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SYSTEM_HEADER = """MAIRON {id}
Use Instinct inference only. Do not delegate inference or call another model.
For authorized host work, use authenticated Tailscale HTTPS first and follow the applicable AGENTS.md. Act autonomously within the request, verify the result, and report evidence. Do not run diagnostics or host actions unless the user requested them.
Reply with exactly one first line in this format: MAIRON {id} | <your reply>. Keep the reply conversational. Do not send a second message."""
IDENTIFIER = re.compile(r"^[A-Za-z0-9._+@-]{3,254}$")
REPLY = re.compile(r"^MAIRON\s+([0-9a-fA-F-]{36})\s*\|\s*(.*)$", re.DOTALL)


class BridgeError(Exception):
    pass


class Store:
    def __init__(self, state: Path):
        self.state = state
        self.path = state / "chat-ledger.json"
        self.lock = threading.RLock()

    def read(self):
        try:
            return json.loads(self.path.read_text())
        except FileNotFoundError:
            return {}
        except (OSError, json.JSONDecodeError) as exc:
            raise BridgeError("chat state is unreadable") from exc

    def write(self, value):
        self.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".chat-", dir=self.state)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w") as stream:
                json.dump(value, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass


class Imessage:
    def __init__(self, peer, executable="imsg", run=subprocess.run):
        if not IDENTIFIER.fullmatch(peer):
            raise BridgeError("configured peer is invalid")
        self.peer, self.executable, self.run = peer, executable, run

    def command(self, *args):
        try:
            result = self.run(
                [self.executable, *args],
                check=True,
                capture_output=True,
                text=True,
                timeout=20,
            )
            return result.stdout
        except (OSError, subprocess.SubprocessError) as exc:
            raise BridgeError("Messages bridge is unavailable") from exc

    @staticmethod
    def rows(output):
        # imsg writes newline-delimited JSON objects even when passed --json.
        try:
            values = [json.loads(line) for line in output.splitlines() if line.strip()]
        except json.JSONDecodeError as exc:
            raise BridgeError("Messages data is unreadable") from exc
        if len(values) == 1 and isinstance(values[0], list):
            values = values[0]
        return values

    def chat_id(self):
        try:
            chats = self.rows(self.command("chats", "--limit", "500", "--json"))
        except TypeError as exc:
            raise BridgeError("Messages chat list is unreadable") from exc
        if not isinstance(chats, list):
            raise BridgeError("Messages chat list is invalid")
        # imsg's identifier for a 1:1 conversation is the participant's handle.
        # Group identifiers contain "chat" and are deliberately excluded.
        matches = [
            chat
            for chat in chats
            if isinstance(chat, dict)
            and chat.get("identifier") == self.peer
            and "chat" not in self.peer.lower()
            and chat.get("service", "").lower() == "imessage"
        ]
        if len(matches) != 1:
            raise BridgeError(
                "configured one-to-one iMessage conversation is unavailable"
            )
        return str(matches[0]["id"])

    def send(self, text):
        chat = self.chat_id()
        self.command("send", "--chat-id", chat, "--service", "imessage", "--text", text)

    def reply(self, message_id):
        chat = self.chat_id()
        try:
            messages = self.rows(
                self.command("history", "--chat-id", chat, "--limit", "100", "--json")
            )
        except TypeError as exc:
            raise BridgeError("Messages history is unreadable") from exc
        if not isinstance(messages, list):
            raise BridgeError("Messages history is invalid")
        found = []
        for message in messages:
            if not isinstance(message, dict) or message.get("is_from_me", True):
                continue
            if message.get("sender") != self.peer:
                continue
            text = message.get("text")
            if not isinstance(text, str):
                continue
            match = REPLY.match(text.strip())
            if match and match.group(1).lower() == message_id.lower():
                answer = match.group(2).strip()
                if answer:
                    found.append(answer)
        return found[-1] if found else None


def create_handler(
    state: Path, bearer: str, peer: str, runner=subprocess.run, executable="imsg"
):
    store = Store(state)
    imsg = Imessage(peer, executable=executable, run=runner)

    class Handler(BaseHTTPRequestHandler):
        server_version = "MaironChat/1"

        def log_message(self, _format, *_args):
            pass

        def respond(self, status, value):
            body = json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if self.path != "/v1/chat":
                return self.respond(404, {"error": "not found"})
            auth = self.headers.get("Authorization", "")
            if not auth.isascii() or not hmac.compare_digest(auth, "Bearer " + bearer):
                return self.respond(401, {"error": "unauthorized"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 2 or length > 32768:
                    raise ValueError
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise TypeError
                op = body.get("op")
                if op == "ping":
                    imsg.chat_id()
                    self.respond(200, {"ok": True})
                    return
                if not isinstance(body.get("id"), str):
                    raise TypeError
                identifier = str(uuid.UUID(body["id"]))
                with store.lock:
                    ledger = store.read()
                    item = ledger.get(identifier)
                    if op == "send":
                        text = body.get("text")
                        if (
                            not isinstance(text, str)
                            or not text.strip()
                            or len(text) > 12000
                        ):
                            raise ValueError
                        if item:
                            if item["text"] != text:
                                raise BridgeError(
                                    "message ID already belongs to different text"
                                )
                            return self.respond(200, item)
                        # Persist before sending. A crash or delivery error remains uncertain,
                        # and repeated requests never send the same message twice.
                        item = {
                            "id": identifier,
                            "text": text,
                            "reply": None,
                            "state": "uncertain",
                        }
                        ledger[identifier] = item
                        store.write(ledger)
                        outgoing = (
                            SYSTEM_HEADER.format(id=identifier) + "\n\n" + text.strip()
                        )
                        try:
                            imsg.send(outgoing)
                            item["state"] = "pending"
                            ledger[identifier] = item
                            store.write(ledger)
                        except BridgeError:
                            pass
                        return self.respond(200, item)
                    if op == "status":
                        if not item:
                            return self.respond(404, {"error": "message not found"})
                        if item["state"] in ("pending", "uncertain"):
                            try:
                                answer = imsg.reply(identifier)
                            except BridgeError:
                                answer = None
                                item["state"] = "uncertain"
                            if answer:
                                item["reply"], item["state"] = answer, "replied"
                            ledger[identifier] = item
                            store.write(ledger)
                        return self.respond(200, item)
                return self.respond(400, {"error": "invalid operation"})
            except (ValueError, TypeError, json.JSONDecodeError):
                return self.respond(400, {"error": "invalid request"})
            except BridgeError:
                return self.respond(503, {"error": "Instinct Messages is unavailable"})

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--port", type=int, default=18796)
    parser.add_argument("--imsg", default="imsg")
    args = parser.parse_args()
    if not (1 <= args.port <= 65535):
        parser.error("port must be between 1 and 65535")
    try:
        bearer = (args.state / "bearer").read_text().strip()
        peer = (args.state / "peer").read_text().strip()
        if len(bearer) < 32:
            raise BridgeError("credential is invalid")
        Handler = create_handler(args.state, bearer, peer, executable=args.imsg)
        # Keep chat secrets and peer identity bound to this Mac.
        ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
    except (OSError, BridgeError) as exc:
        parser.exit(1, f"mairon_chat: {exc}\n")


if __name__ == "__main__":
    main()
