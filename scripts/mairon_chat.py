#!/usr/bin/env python3
"""Loopback-only Instinct Messages relay and HTTPS chat-lane proxy."""

from __future__ import annotations

import argparse
import hmac
import json
import mimetypes
import os
import re
import ssl
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

try:
    from .mairon_routing import SYSTEM_HEADER
except ImportError:
    from mairon_routing import SYSTEM_HEADER

IDENTIFIER = re.compile(r"^[A-Za-z0-9._+@-]{3,254}$")
REPLY = re.compile(r"^MAIRON\s+([0-9a-fA-F-]{36})\s*\|\s*(.*)$", re.DOTALL)
MAX_MEDIA = 32 * 1024 * 1024
DESTINATION_ID = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


class BridgeError(Exception):
    pass


def safe_json_lines(output):
    try:
        values = [json.loads(line) for line in output.splitlines() if line.strip()]
    except json.JSONDecodeError as exc:
        raise BridgeError("upstream returned invalid JSON") from exc
    if len(values) == 1 and isinstance(values[0], list):
        values = values[0]
    return values


def validate_https_endpoint(value):
    if not isinstance(value, str):
        raise BridgeError("destination endpoint is invalid")
    parts = urlsplit(value)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
    ):
        raise BridgeError("destination must be an HTTPS origin")
    return value.rstrip("/")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HTTPSLane:
    def __init__(self, endpoint, token, opener=None):
        self.endpoint = validate_https_endpoint(endpoint)
        if not isinstance(token, str) or len(token) < 16:
            raise BridgeError("destination credential is invalid")
        self.token = token
        self.opener = opener or urllib.request.build_opener(
            NoRedirect(),
            urllib.request.HTTPSHandler(context=ssl.create_default_context()),
        )

    def request(self, body, timeout=8):
        data = json.dumps(body).encode()
        request = urllib.request.Request(
            self.endpoint + "/v1/chat",
            data=data,
            headers={
                "Authorization": "Bearer " + self.token,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with self.opener.open(request, timeout=timeout) as response:
                if response.geturl() != request.full_url or response.status != 200:
                    raise BridgeError("destination is unavailable")
                payload = response.read(65536)
                return json.loads(payload)
        except urllib.error.HTTPError as exc:
            if exc.code == 503:
                raise BridgeError("destination reports not sent") from exc
            raise BridgeError("destination is unavailable") from exc
        except (
            OSError,
            urllib.error.URLError,
            TimeoutError,
            json.JSONDecodeError,
        ) as exc:
            raise BridgeError("destination is unreachable") from exc

    def media(self, body, timeout=8):
        data = json.dumps(body).encode()
        request = urllib.request.Request(
            self.endpoint + "/v1/chat",
            data=data,
            headers={
                "Authorization": "Bearer " + self.token,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with self.opener.open(request, timeout=timeout) as response:
                if response.geturl() != request.full_url or response.status != 200:
                    raise BridgeError("destination media is unavailable")
                mime = response.headers.get_content_type()
                if not mime.startswith(("image/", "video/")):
                    raise BridgeError("destination media type is invalid")
                length = response.headers.get("Content-Length")
                if length and int(length) > MAX_MEDIA:
                    raise BridgeError("destination media exceeds size limit")
                content = response.read(MAX_MEDIA + 1)
                if len(content) > MAX_MEDIA:
                    raise BridgeError("destination media exceeds size limit")
                return content, mime
        except urllib.error.HTTPError as exc:
            raise BridgeError("destination media is unavailable") from exc
        except (OSError, urllib.error.URLError, TimeoutError, ValueError) as exc:
            raise BridgeError("destination media is unavailable") from exc


class DotLane:
    """Resolve credentials in the named browser profile on this host."""

    def __init__(self, state, lane):
        self.command = [
            sys.executable,
            str(Path(__file__).with_name("mairon_dot.py")),
            "--account",
            lane["account"],
            "--lane",
            lane["id"],
            "--state",
            str(state / ("dot-" + lane["id"])),
            "--dot",
            str(Path.home() / ".claude/skills/dot/scripts/dot.sh"),
        ]

    def request(self, body):
        try:
            result = subprocess.run(
                self.command,
                input=json.dumps(body),
                text=True,
                capture_output=True,
                timeout=10 if body["op"] == "ping" else 120,
                check=False,
            )
            data = json.loads(result.stdout)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            raise BridgeError("Dot transport unavailable") from exc
        if not isinstance(data, dict) or (
            body["op"] == "ping" and data.get("ok") is not True
        ):
            raise BridgeError("Dot profile is offline")
        return data

    def media(self, body):
        raise BridgeError("Dot has no authenticated media adapter")


class Destinations:
    def __init__(self, state):
        self.state = Path(state)
        self.path = self.state / "destinations.json"

    def load(self):
        try:
            data = json.loads(self.path.read_text())
        except FileNotFoundError:
            data = {}
        except (OSError, json.JSONDecodeError) as exc:
            raise BridgeError("destination configuration is unreadable") from exc
        if not isinstance(data, dict):
            raise BridgeError("destination configuration must be an object")
        parsed = {}
        for lane_id, value in data.items():
            if lane_id == "instinct":
                continue
            if not DESTINATION_ID.fullmatch(lane_id) or not isinstance(value, dict):
                raise BridgeError("destination configuration is invalid")
            name, kind = value.get("name"), value.get("kind")
            if (
                not isinstance(name, str)
                or not name.strip()
                or kind not in ("https", "dot")
            ):
                raise BridgeError("destination configuration is invalid")
            if kind == "dot":
                account = value.get("account")
                if not isinstance(account, str) or not DESTINATION_ID.fullmatch(
                    account
                ):
                    raise BridgeError("Dot profile is invalid")
                parsed[lane_id] = {
                    "id": lane_id,
                    "name": name.strip(),
                    "kind": kind,
                    "account": account,
                    "endpoint": "dot:" + account,
                }
                continue
            endpoint = validate_https_endpoint(value.get("endpoint"))
            credential = value.get("credential")
            if (
                not isinstance(credential, str)
                or not credential
                or Path(credential).name != credential
            ):
                raise BridgeError("destination credential must name a file in state")
            parsed[lane_id] = {
                "id": lane_id,
                "name": name.strip(),
                "kind": "https",
                "endpoint": endpoint,
                "credential": credential,
            }
        return parsed

    def lane(self, lane_id):
        if lane_id == "instinct":
            return {"id": "instinct", "name": "Instinct", "kind": "imessage"}
        try:
            return self.load()[lane_id]
        except KeyError as exc:
            raise BridgeError("requested destination is not configured") from exc

    def client(self, lane, factory=None):
        if lane["kind"] == "dot":
            return DotLane(self.state, lane)
        path = self.state / lane["credential"]
        try:
            token = path.read_text().strip()
        except OSError as exc:
            raise BridgeError("destination credential is unavailable") from exc
        return (
            factory(lane["endpoint"], token)
            if factory
            else HTTPSLane(lane["endpoint"], token)
        )


class Store:
    def __init__(self, state: Path):
        self.state = state
        self.path = state / "chat-ledger.json"
        self.lock = threading.RLock()

    def read(self):
        try:
            ledger = json.loads(self.path.read_text())
        except FileNotFoundError:
            return {}
        except (OSError, json.JSONDecodeError) as exc:
            raise BridgeError("chat state is unreadable") from exc
        if not isinstance(ledger, dict):
            raise BridgeError("chat state is invalid")
        migrated = False
        for key in list(ledger):
            try:
                identifier = str(uuid.UUID(key))
            except (ValueError, TypeError, AttributeError):
                continue
            destination = "instinct:" + identifier
            if destination in ledger:
                raise BridgeError("chat state migration collision")
            item = ledger[key]
            if not isinstance(item, dict):
                raise BridgeError("chat state is invalid")
            item.setdefault("lane", "instinct")
            item.setdefault("lane_config", {"kind": "imessage", "endpoint": None})
            item.setdefault("media", [])
            del ledger[key]
            ledger[destination] = item
            migrated = True
        if migrated:
            self.write(ledger)
        return ledger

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
        if peer and not IDENTIFIER.fullmatch(peer):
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
        return safe_json_lines(output)

    def chat_id(self):
        if not self.peer:
            raise BridgeError("configured iMessage peer is unavailable")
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

    @staticmethod
    def _attachment_id(value):
        value = value.get("guid", value.get("id"))
        if isinstance(value, (str, int)) and str(value):
            return str(value)
        return None

    @staticmethod
    def _media(item):
        output = []
        attachments = item.get("attachments", [])
        if not isinstance(attachments, list):
            return output
        for attachment in attachments:
            if not isinstance(attachment, dict):
                continue
            identifier = Imessage._attachment_id(attachment)
            path = attachment.get("path") or attachment.get("filename")
            if not identifier or not isinstance(path, str):
                continue
            mime = attachment.get("mime_type") or attachment.get("mimeType")
            mime = (
                mime if isinstance(mime, str) else mimetypes.guess_type(path)[0] or ""
            )
            if mime.startswith("image/"):
                kind = "image"
            elif mime.startswith("video/"):
                kind = "video"
            else:
                continue
            label = attachment.get("label")
            if label not in ("before", "after"):
                label = None
            output.append({"id": identifier, "kind": kind, "label": label})
        return output

    def matched_message(self, message_id):
        chat = self.chat_id()
        try:
            messages = self.rows(
                self.command("history", "--chat-id", chat, "--limit", "100", "--json")
            )
        except TypeError as exc:
            raise BridgeError("Messages history is unreadable") from exc
        if not isinstance(messages, list):
            raise BridgeError("Messages history is invalid")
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
                    return {"reply": answer, "media": self._media(message)}
        return None

    def attachment(self, message_id, attachment_id):
        chat = self.chat_id()
        messages = self.rows(
            self.command(
                "history",
                "--chat-id",
                chat,
                "--limit",
                "100",
                "--attachments",
                "--json",
            )
        )
        for message in messages:
            if (
                not isinstance(message, dict)
                or message.get("is_from_me", True)
                or message.get("sender") != self.peer
            ):
                continue
            text = message.get("text")
            match = REPLY.match(text.strip()) if isinstance(text, str) else None
            if not match or match.group(1).lower() != message_id.lower():
                continue
            for attachment in message.get("attachments", []):
                if (
                    not isinstance(attachment, dict)
                    or self._attachment_id(attachment) != attachment_id
                ):
                    continue
                source = attachment.get("path") or attachment.get("filename")
                mime = attachment.get("mime_type") or attachment.get("mimeType")
                if not isinstance(source, str):
                    break
                mime = (
                    mime
                    if isinstance(mime, str)
                    else mimetypes.guess_type(source)[0] or ""
                )
                if not mime.startswith(("image/", "video/")):
                    break
                try:
                    path = Path(source).resolve(strict=True)
                    if not path.is_file() or path.stat().st_size > MAX_MEDIA:
                        break
                    data = path.read_bytes()
                except OSError:
                    break
                if len(data) > MAX_MEDIA:
                    break
                return data, mime
        raise BridgeError("attachment is unavailable")


def create_handler(
    state: Path,
    bearer: str,
    peer: str,
    runner=subprocess.run,
    executable="imsg",
    https_factory=None,
):
    store = Store(state)
    imsg = Imessage(peer, executable=executable, run=runner)
    destinations = Destinations(state)

    def external_lane(lane_id):
        lane = destinations.lane(lane_id)
        if lane["kind"] not in ("https", "dot"):
            raise BridgeError("destination is unavailable")
        return lane, destinations.client(lane, https_factory)

    def lane_status(lane_id):
        lane = destinations.lane(lane_id)
        try:
            if lane["kind"] == "imessage":
                imsg.chat_id()
            else:
                _, client = external_lane(lane_id)
                if (
                    client.request({"op": "ping", "lane": lane_id}).get("ok")
                    is not True
                ):
                    raise BridgeError("Destination is offline")
            online = True
        except BridgeError:
            online = False
        return {
            "id": lane_id,
            "name": lane["name"],
            "kind": lane["kind"],
            "online": online,
        }

    def public_turn(item):
        return {key: value for key, value in item.items() if key != "lane_config"}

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

        def respond_bytes(self, status, value, mime):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(value)))
            self.end_headers()
            self.wfile.write(value)

        def do_POST(self):
            if self.path != "/v1/chat":
                return self.respond(404, {"error": "not found"})
            auth = self.headers.get("Authorization", "")
            if not auth.isascii() or not hmac.compare_digest(auth, "Bearer " + bearer):
                return self.respond(401, {"error": "unauthorized"})
            send_may_be_accepted = False
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 2 or length > 32768:
                    raise ValueError
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise TypeError
                op = body.get("op")
                if op in ("reviews", "decide"):
                    try:
                        from .mairon_reviews import handle
                    except ImportError:
                        from mairon_reviews import handle
                    return self.respond(*handle(store.state, body))
                if op == "lanes":
                    configured = destinations.load()
                    lane_ids = ["instinct", *configured]
                    with ThreadPoolExecutor(max_workers=min(8, len(lane_ids))) as pool:
                        lanes = list(pool.map(lane_status, lane_ids))
                    return self.respond(200, {"lanes": lanes})
                lane_id = body.get("lane", "instinct")
                if not isinstance(lane_id, str) or not DESTINATION_ID.fullmatch(
                    lane_id
                ):
                    raise ValueError
                if op == "ping":
                    lane = destinations.lane(lane_id)
                    if lane["kind"] == "imessage":
                        imsg.chat_id()
                    else:
                        _, client = external_lane(lane_id)
                        client.request({"op": "ping", "lane": lane_id})
                    self.respond(200, {"ok": True})
                    return
                if op == "media":
                    if not isinstance(body.get("id"), str):
                        raise TypeError
                    identifier = str(uuid.UUID(body.get("id", "")))
                    attachment_id = body.get("attachment")
                    if (
                        not isinstance(attachment_id, str)
                        or not attachment_id
                        or len(attachment_id) > 256
                    ):
                        raise ValueError
                    with store.lock:
                        turn = store.read().get(lane_id + ":" + identifier)
                        if not turn or turn.get("state") != "replied":
                            return self.respond(404, {"error": "attachment not found"})
                        if not any(
                            isinstance(media, dict) and media.get("id") == attachment_id
                            for media in turn.get("media", [])
                        ):
                            return self.respond(404, {"error": "attachment not found"})
                        lane = destinations.lane(lane_id)
                        if turn.get("lane_config") != {
                            "kind": lane["kind"],
                            "endpoint": lane.get("endpoint"),
                        }:
                            raise BridgeError(
                                "destination changed; refusing to reroute"
                            )
                        if lane_id == "instinct":
                            data, mime = imsg.attachment(identifier, attachment_id)
                        else:
                            _, client = external_lane(lane_id)
                            data, mime = client.media(
                                {
                                    "op": "media",
                                    "lane": lane_id,
                                    "id": identifier,
                                    "attachment": attachment_id,
                                }
                            )
                    if (
                        len(data) > MAX_MEDIA
                        or not isinstance(mime, str)
                        or not mime.startswith(("image/", "video/"))
                    ):
                        raise BridgeError("attachment is unavailable")
                    self.respond_bytes(200, data, mime)
                    return
                if not isinstance(body.get("id"), str):
                    raise TypeError
                identifier = str(uuid.UUID(body["id"]))
                with store.lock:
                    ledger = store.read()
                    turn_key = lane_id + ":" + identifier
                    item = ledger.get(turn_key)
                    lane = destinations.lane(lane_id)
                    if item and item.get("lane_config") != {
                        "kind": lane["kind"],
                        "endpoint": lane.get("endpoint"),
                    }:
                        raise BridgeError("destination changed; refusing to reroute")
                    if lane["kind"] in ("https", "dot"):
                        _, remote = external_lane(lane_id)
                        if op == "send":
                            text = body.get("text")
                            if (
                                not isinstance(text, str)
                                or not text.strip()
                                or len(text) > 12000
                            ):
                                raise ValueError
                            if item:
                                if item.get("text") != text:
                                    raise BridgeError(
                                        "message ID already belongs to different text"
                                    )
                                request = {
                                    "op": "status",
                                    "id": identifier,
                                    "lane": lane_id,
                                }
                            else:
                                try:
                                    if (
                                        remote.request(
                                            {"op": "ping", "lane": lane_id}
                                        ).get("ok")
                                        is not True
                                    ):
                                        raise BridgeError("Destination is offline")
                                except BridgeError:
                                    return self.respond(
                                        503,
                                        {
                                            "error": "destination is offline",
                                            "not_sent": True,
                                            "state": "pending",
                                            "lane": lane_id,
                                        },
                                    )
                                item = {
                                    "id": identifier,
                                    "lane": lane_id,
                                    "text": text,
                                    "reply": None,
                                    "media": [],
                                    "state": "uncertain",
                                    "lane_config": {
                                        "kind": lane["kind"],
                                        "endpoint": lane["endpoint"],
                                    },
                                }
                                ledger[turn_key] = item
                                store.write(ledger)
                                request = {
                                    "op": "send",
                                    "id": identifier,
                                    "text": text,
                                    "lane": lane_id,
                                }
                        elif op == "status":
                            if not item:
                                return self.respond(404, {"error": "message not found"})
                            request = {
                                "op": "status",
                                "id": identifier,
                                "lane": lane_id,
                            }
                        else:
                            return self.respond(400, {"error": "invalid operation"})
                        try:
                            if request["op"] == "send":
                                send_may_be_accepted = True
                            result = remote.request(request)
                        except BridgeError as exc:
                            not_sent = (
                                request["op"] == "send"
                                and str(exc) == "destination reports not sent"
                            )
                            if request["op"] == "send" and not_sent:
                                send_may_be_accepted = False
                                ledger.pop(turn_key, None)
                                store.write(ledger)
                            return self.respond(
                                503 if not_sent else 502,
                                {
                                    "error": "destination unavailable",
                                    "not_sent": not_sent,
                                    "state": "pending" if not_sent else "uncertain",
                                    "lane": lane_id,
                                },
                            )
                        if (
                            not isinstance(result, dict)
                            or result.get("id") != identifier
                        ):
                            raise BridgeError(
                                "destination returned an invalid response"
                            )
                        if result.get("lane") not in (None, lane_id):
                            raise BridgeError("destination returned a different lane")
                        if result.get("state") not in (
                            "pending",
                            "replied",
                            "uncertain",
                        ):
                            raise BridgeError("destination returned an invalid state")
                        if not isinstance(result.get("text"), str):
                            raise BridgeError(
                                "destination returned an invalid response"
                            )
                        if item and result["text"] != item["text"]:
                            raise BridgeError(
                                "destination returned a different message"
                            )
                        if result["state"] == "replied" and not isinstance(
                            result.get("reply"), str
                        ):
                            raise BridgeError("destination returned an invalid reply")
                        saved = {
                            key: result.get(key)
                            for key in ("id", "text", "reply", "state", "media")
                        }
                        saved["lane"] = lane_id
                        saved["lane_config"] = {
                            "kind": lane["kind"],
                            "endpoint": lane["endpoint"],
                        }
                        if result["state"] == "uncertain":
                            saved["text"] = body.get(
                                "text", item.get("text") if item else ""
                            )
                        if op in ("send", "status"):
                            if not saved["text"]:
                                raise BridgeError(
                                    "destination returned an invalid response"
                                )
                            ledger[turn_key] = saved
                            store.write(ledger)
                        result = {
                            key: value
                            for key, value in saved.items()
                            if key != "lane_config"
                        }
                        result["lane"] = lane_id
                        if result.get("media") is None:
                            result.pop("media", None)
                        return self.respond(200, result)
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
                            return self.respond(200, public_turn(item))
                        # Persist before sending. A crash or delivery error remains uncertain,
                        # and repeated requests never send the same message twice.
                        item = {
                            "id": identifier,
                            "lane": lane_id,
                            "text": text,
                            "reply": None,
                            "state": "uncertain",
                            "media": [],
                            "lane_config": {"kind": lane["kind"], "endpoint": None},
                        }
                        ledger[turn_key] = item
                        store.write(ledger)
                        available = ", ".join(
                            f"{entry['id']} ({entry['name']})"
                            for entry in destinations.load().values()
                        )
                        context = (
                            f"\n\nConfigured destinations: {available}."
                            if available
                            else ""
                        )
                        outgoing = (
                            SYSTEM_HEADER.format(id=identifier)
                            + context
                            + "\n\n"
                            + text.strip()
                        )
                        try:
                            imsg.send(outgoing)
                            item["state"] = "pending"
                            ledger[turn_key] = item
                            store.write(ledger)
                        except BridgeError:
                            pass
                        return self.respond(200, public_turn(item))
                    if op == "status":
                        if not item:
                            return self.respond(404, {"error": "message not found"})
                        if item["state"] in ("pending", "uncertain"):
                            try:
                                answer = imsg.matched_message(identifier)
                            except BridgeError:
                                answer = None
                                item["state"] = "uncertain"
                            if answer:
                                item["reply"], item["media"], item["state"] = (
                                    answer["reply"],
                                    answer["media"],
                                    "replied",
                                )
                            item["lane"] = lane_id
                            ledger[turn_key] = item
                            store.write(ledger)
                        return self.respond(200, public_turn(item))
                return self.respond(400, {"error": "invalid operation"})
            except (ValueError, TypeError, json.JSONDecodeError):
                return self.respond(400, {"error": "invalid request"})
            except BridgeError:
                if send_may_be_accepted:
                    return self.respond(
                        502,
                        {
                            "error": "delivery status is uncertain",
                            "not_sent": False,
                            "state": "uncertain",
                            "lane": body.get("lane", "instinct"),
                        },
                    )
                if isinstance(body, dict) and body.get("op") == "send":
                    return self.respond(
                        503,
                        {
                            "error": "chat destination is unavailable",
                            "not_sent": True,
                            "state": "pending",
                            "lane": body.get("lane", "instinct"),
                        },
                    )
                return self.respond(503, {"error": "chat destination is unavailable"})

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
        try:
            peer = (args.state / "peer").read_text().strip()
        except FileNotFoundError:
            peer = ""
        if len(bearer) < 32:
            raise BridgeError("credential is invalid")
        Handler = create_handler(args.state, bearer, peer, executable=args.imsg)
        # Keep chat secrets and peer identity bound to this Mac.
        ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
    except (OSError, BridgeError) as exc:
        parser.exit(1, f"mairon_chat: {exc}\n")


if __name__ == "__main__":
    main()
