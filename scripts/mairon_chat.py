#!/usr/bin/env python3
"""Loopback-only Instinct Messages relay and HTTPS chat-lane proxy."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import itertools
import json
import math
import mimetypes
import os
import re
import sqlite3
import stat
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import weakref
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

try:
    from .mairon_poll import PollSchedule
    from .mairon_routing import SYSTEM_HEADER
    from .mairon_thread import (
        ChatUnavailable,
        ThreadInvalid,
        ThreadReader,
        TRACK,
        decode_attributed_body,
        decode_cursor,
        extract_track,
    )
    from .mairon_upload import (
        MAX_ENCODED_BYTES,
        decode_attachments,
        private_file,
        supports_attachments,
        supports_attachment_kinds,
        attachment_limit,
        upload_signature,
    )
except ImportError:
    from mairon_poll import PollSchedule
    from mairon_routing import SYSTEM_HEADER
    from mairon_thread import (
        ChatUnavailable,
        ThreadInvalid,
        ThreadReader,
        TRACK,
        decode_attributed_body,
        decode_cursor,
        extract_track,
    )
    from mairon_upload import (
        MAX_ENCODED_BYTES,
        decode_attachments,
        private_file,
        supports_attachments,
        supports_attachment_kinds,
        attachment_limit,
        upload_signature,
    )

IDENTIFIER = re.compile(r"^[A-Za-z0-9._+@-]{3,254}$")
REPLY = re.compile(r"^MAIRON\s+([0-9a-fA-F-]{36})\s*\|\s*(.*)$", re.DOTALL)
MAX_MEDIA = 32 * 1024 * 1024
# A Dot send pings and then sends inside one request; mairon/desktop/server.py
# CHAT_UPSTREAM_TIMEOUT must exceed their sum.
DOT_PING_TIMEOUT = 45
DOT_SEND_TIMEOUT = 120
DESTINATION_ID = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
THREAD_KEYS = {"op", "lane", "after", "before", "limit", "wait_ms", "transcript_contract"}
THREAD_POLL_SECONDS = 0.65
THREAD_CACHE_SECONDS = 0.5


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
                timeout=DOT_PING_TIMEOUT if body["op"] == "ping" else DOT_SEND_TIMEOUT,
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

    def account_label(self, lane):
        """Optional display name/email, read only from machine-local destinations.json."""

        def clean(value, limit):
            if isinstance(value, str) and 0 < len(value.strip()) <= limit:
                return value.strip() if value.strip().isprintable() else None

        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}
        raw = data.get(lane["id"]) if isinstance(data, dict) else None
        raw = raw if isinstance(raw, dict) else {}
        label = {
            "account_name": clean(raw.get("account_name"), 120),
            "account_email": clean(raw.get("account_email"), 254),
        }
        return {k: v for k, v in label.items() if v}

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


def desktop_trace(phase, identifier):
    # Older service bundles can keep running before the trace module is deployed.
    try:
        from .mairon_send_trace import record
    except ImportError:
        try:
            from mairon_send_trace import record
        except ImportError:
            return
    record(Path.home() / '.local/state/mairon/send-trace', phase, identifier)


class Store:
    def __init__(self, state: Path):
        self.state = state
        self.path = state / "chat-ledger.json"
        self.lock = threading.RLock()
        self.locks = weakref.WeakValueDictionary()
        self.changed = threading.Condition(self.lock)
        self.listeners = []
        self.send_trace = lambda phase, identifier: None

    def wait_for_reply(self, key, seconds):
        with self.changed:

            def terminal():
                item = self.read().get(key)
                return not item or item["state"] == "replied"

            self.changed.wait_for(terminal, timeout=seconds)

    def turn_lock(self, key):
        with self.lock:
            return self.locks.setdefault(key, threading.RLock())

    def snapshot(self):
        with self.lock:
            return self.read()

    def commit(self, key, snapshot):
        # Merge just this turn; another recipient may have progressed during I/O.
        with self.lock:
            current = self.read()
            if current.get(key, {}).get("state") == "removed":
                return  # A stale result must not replace a durable removal marker.
            if key in snapshot:
                current[key] = snapshot[key]
            else:
                current.pop(key, None)
            self.write(current)
            self.changed.notify_all()
        for listener in self.listeners:
            listener()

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
    def __init__(self, peer, executable="imsg", run=subprocess.run, attachment_root=None):
        if peer and not IDENTIFIER.fullmatch(peer):
            raise BridgeError("configured peer is invalid")
        self.peer, self.executable, self.run = peer, executable, run
        self.last_full_read = 0.0
        self.attachment_root = Path(attachment_root) if attachment_root else (
            Path.home() / "Library" / "Messages" / "Attachments"
        )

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
        if self.run is subprocess.run:
            database = Path.home() / "Library/Messages/chat.db"
            try:
                with closing(
                    sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=1)
                ) as db:
                    ids = db.execute(
                        "SELECT rowid FROM chat WHERE chat_identifier=? AND service_name='iMessage' AND style=45",
                        (self.peer,),
                    ).fetchall()
                if len(ids) == 1:
                    return str(ids[0][0])
            except sqlite3.Error:
                pass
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

    def send(self, text, chat, path=None):
        args = ["send", "--chat-id", chat, "--service", "imessage", "--text", text]
        if path is not None:
            args.extend(["--file", str(path)])
        self.command(*args)

    @staticmethod
    def _attachment_id(value):
        value = value.get("guid", value.get("id"))
        if isinstance(value, (str, int)) and str(value):
            return str(value)
        return None

    def _read_attachment_file(self, source):
        root = self.attachment_root.expanduser().absolute()
        if root.is_symlink():
            return None
        candidate = Path(source).expanduser()
        if not candidate.is_absolute():
            return None
        try:
            relative = candidate.relative_to(root)
        except ValueError:
            return None
        parts = relative.parts
        if not parts or any(part in ("", ".", "..") for part in parts):
            return None
        directory_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        file_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        directory_fd = None
        file_fd = None
        try:
            directory_fd = os.open(root, directory_flags)
            for part in parts[:-1]:
                next_fd = os.open(part, directory_flags, dir_fd=directory_fd)
                os.close(directory_fd)
                directory_fd = next_fd
            file_fd = os.open(parts[-1], file_flags, dir_fd=directory_fd)
            metadata = os.fstat(file_fd)
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > MAX_MEDIA:
                return None
            with os.fdopen(file_fd, "rb") as stream:
                file_fd = None
                data = stream.read(MAX_MEDIA + 1)
            if len(data) > MAX_MEDIA:
                return None
            return data
        except OSError:
            return None
        finally:
            if file_fd is not None:
                os.close(file_fd)
            if directory_fd is not None:
                os.close(directory_fd)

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
                kind = "file"
            label = attachment.get("label")
            if label not in ("before", "after"):
                label = None
            output.append({"id": identifier, "kind": kind, "label": label})
        return output

    def indexed_replies(self, database, identifiers):
        """Use read-only, exact peer + turn lookups for text receipts outside the recent window."""
        found = {}
        if not self.peer or not identifiers:
            return found
        try:
            with closing(
                sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=1)
            ) as db:
                for identifier in identifiers:
                    rows = db.execute(
                        """SELECT m.text, m.attributedBody FROM message m
                           JOIN chat_message_join j ON j.message_id = m.rowid
                           JOIN chat c ON c.rowid = j.chat_id
                           JOIN handle h ON h.rowid = m.handle_id
                           WHERE c.chat_identifier = ? AND h.id = ?
                             AND m.is_from_me = 0 AND m.service = 'iMessage'
                             AND m.cache_has_attachments = 0
                             AND (m.text LIKE ?
                                  OR instr(m.attributedBody, CAST(? AS BLOB)) > 0)
                           ORDER BY m.date ASC, m.rowid ASC LIMIT 4""",
                        (
                            self.peer,
                            self.peer,
                            "MAIRON " + identifier + " |%",
                            "MAIRON " + identifier,
                        ),
                    )
                    for text, body in rows:
                        text = text or decode_attributed_body(body)
                        match = REPLY.match(text.strip()) if text else None
                        if (
                            match
                            and match.group(1).lower() == identifier
                            and match.group(2).strip()
                        ):
                            found[identifier] = reply_result(match.group(2).strip(), [])
                            break
        except sqlite3.Error:
            # Older schemas or unavailable Messages access use the CLI reader.
            return {}
        return found

    def outgoing_errors(self, database, guids):
        """Read-only delivery-error lookup for rows this Mac dispatched."""
        found = {}
        if not guids:
            return found
        try:
            with closing(
                sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=1)
            ) as db:
                for guid in guids:
                    rows = db.execute(
                        "SELECT m.error FROM message m"
                        " WHERE m.guid = ? AND m.is_from_me = 1 LIMIT 1",
                        (guid,),
                    ).fetchall()
                    if rows:
                        found[guid] = rows[0][0] or 0
        except sqlite3.Error:
            return {}
        return found

    def indexed_thread_replies(self, database, guid_map):
        """Exact native reply edges only: inbound rows Messages marked as replies
        to one of our dispatched GUIDs via thread_originator_guid (the same raw
        equality the thread reader uses). Tapbacks, edits and retractions never
        match; zero, multiple or blank edges stay unresolved."""
        found = {}
        if not self.peer or not guid_map:
            return found
        try:
            with closing(
                sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=1)
            ) as db:
                for guid, identifier in guid_map.items():
                    rows = db.execute(
                        """SELECT m.text, m.attributedBody FROM message m
                           JOIN chat_message_join j ON j.message_id = m.rowid
                           JOIN chat c ON c.rowid = j.chat_id
                           JOIN handle h ON h.rowid = m.handle_id
                           WHERE c.chat_identifier = ? AND h.id = ?
                             AND m.is_from_me = 0 AND m.service = 'iMessage'
                             AND m.thread_originator_guid = ?
                             AND COALESCE(m.date_retracted, 0) = 0
                             AND COALESCE(m.associated_message_type, 0) NOT BETWEEN 2000 AND 3999
                           ORDER BY m.date ASC, m.rowid ASC LIMIT 2""",
                        (self.peer, self.peer, guid),
                    ).fetchall()
                    if len(rows) != 1:
                        continue
                    text, body = rows[0]
                    text = text or decode_attributed_body(body)
                    if isinstance(text, str) and text.strip():
                        found[identifier] = reply_result(text.strip(), [])
        except sqlite3.Error:
            return {}
        return found

    def replies(self, identifiers, full=False):
        if self.run is subprocess.run and not full:
            indexed = self.indexed_replies(
                Path.home() / "Library/Messages/chat.db", identifiers
            )
            if indexed or time.monotonic() - self.last_full_read < 15:
                return indexed
            self.last_full_read = time.monotonic()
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
        found = {}
        for message in messages:
            if (
                not isinstance(message, dict)
                or message.get("is_from_me") is not False
                or message.get("sender") != self.peer
            ):
                continue
            text = message.get("text")
            match = REPLY.match(text.strip()) if isinstance(text, str) else None
            if not match:
                continue
            identifier, answer = match.group(1).lower(), match.group(2).strip()
            if identifier in identifiers and answer:
                found.setdefault(
                    identifier, reply_result(answer, self._media(message))
                )
        return found

    def matched_message(self, message_id):
        return self.replies({message_id}).get(message_id)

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
            attachments = message.get("attachments", [])
            if not isinstance(attachments, list):
                continue
            for attachment in attachments:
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
                data = self._read_attachment_file(source)
                if data is None:
                    break
                if mime.startswith(("image/", "video/")):
                    return data, mime
                return data, "application/octet-stream"
        raise BridgeError("attachment is unavailable")


def reply_result(text, media):
    """One reply shape for every reader: the trailer is stored, never shown."""
    body, track = extract_track(text)
    result = {"reply": body, "media": media}
    if track is not None:
        result["track"] = track
    return result


def stamp(item, stage):
    """Record when a turn first reached a delivery stage (dispatch, accepted, replied)."""
    item.setdefault("timeline", {}).setdefault(stage, round(time.time(), 3))


def accept_reply(item, result):
    if not result or item["state"] not in ("pending", "uncertain"):
        return False
    if item.get("app_history"):
        try:
            if len(result["reply"].encode("utf-8")) > 64 * 1024:
                return False
        except UnicodeEncodeError:
            return False
        stamp(item, "accepted")  # A verified peer answer can resolve uncertainty.
    item.update(result, state="replied")
    stamp(item, "replied")
    return True


# Match the bytes emitted by Handler.respond (including JSON escaping).
APP_HISTORY_BUDGET = 1536 * 1024


def app_history_member(item, revision):
    return (isinstance(item, dict) and item.get("app_history") is True
            and item.get("lane") == "instinct" and item.get("reply_revision") == revision)


def app_history_entry(item):
    removed = item.get("state") == "removed"
    accepted = item.get("timeline", {}).get("accepted")
    if type(accepted) not in (int, float) or not math.isfinite(accepted):
        if removed:
            raise BridgeError("saved history is unavailable")
        return None
    if not removed and item.get("state") not in ("pending", "replied"):
        return None
    target = item.get("reply_to") or {}
    kind = target.get("kind")
    parent = target.get("id")
    entry = {"id": item["id"], "accepted_at": accepted,
             "parent_id": parent.removesuffix(":reply") if kind == "reply_id" and parent else parent,
             "parent_kind": kind, "state": "removed" if removed else "accepted"}
    if not removed:
        body = item.get("text")
        answer = item.get("reply") if item.get("state") == "replied" else None
        if (not isinstance(body, str) or not body.strip() or len(body) > 12000
                or (answer is not None and (not isinstance(answer, str)
                                            or len(answer.encode("utf-8")) > 64 * 1024))):
            raise BridgeError("saved history is unavailable")
        entry.update(text=body, answer=answer)
    return entry


def app_history_page(ledger, revision, cursor, secret):
    entries = []
    for key, item in ledger.items():
        if app_history_member(item, revision) and key == "instinct:" + item.get("id", ""):
            entry = app_history_entry(item)
            if entry is not None:
                entries.append(entry)
    entries.sort(key=lambda row: (row["accepted_at"], row["id"]))
    serialized = [json.dumps(row, sort_keys=True).encode() for row in entries]
    digest = hashlib.sha256(revision.encode())
    for row in serialized:
        if len(row) + 1024 > APP_HISTORY_BUDGET:
            raise BridgeError("saved history is unavailable")
        digest.update(row)
        digest.update(b"\x00")
    snapshot = digest.hexdigest()

    def token(sha, offset):
        payload = f"{revision}:{sha}:{offset}"
        return f"{sha}.{offset}.{hmac.digest(secret, payload.encode(), 'sha256').hex()}"

    start = 0
    if cursor is not None:
        if not isinstance(cursor, str):
            raise ValueError
        parsed = re.fullmatch(r"([0-9a-f]{64})\.([0-9]{1,12})\.([0-9a-f]{64})", cursor)
        if not parsed:
            raise ValueError
        sha, offset, _ = parsed.groups()
        start = int(offset)
        if (not hmac.compare_digest(cursor, token(sha, start)) or sha != snapshot
                or not 0 < start < len(entries)):
            return 409, {"error": "Saved history changed"}
    count, used = start, 1024
    while count < len(entries) and used + len(serialized[count]) + 2 <= APP_HISTORY_BUDGET:
        used += len(serialized[count]) + 2
        count += 1
    result = {"revision": revision, "snapshot": snapshot, "entries": entries[start:count],
              "next": token(snapshot, count) if count < len(entries) else None}
    if len(json.dumps(result).encode()) > APP_HISTORY_BUDGET:
        raise BridgeError("saved history is unavailable")
    return 200, result


def reconcile_replies(store, imsg, *, indexed_only=False, full=False, database=None):
    """Read only peer receipts. This path has no send or worker operation."""
    pending = {
        turn["id"]
        for key, turn in store.snapshot().items()
        if key == "instinct:" + turn["id"] and turn["state"] in ("pending", "uncertain")
    }
    if not pending:
        return 0
    matches = (
        imsg.indexed_replies(Path.home() / "Library/Messages/chat.db", pending)
        if indexed_only and imsg.run is subprocess.run
        else imsg.replies(pending, full=True)
        if full
        else imsg.replies(pending)
    )
    if imsg.run is subprocess.run:
        guid_map = {}
        for key, turn in store.snapshot().items():
            if key != "instinct:" + str(turn.get("id")):
                continue
            if turn.get("state") not in ("pending", "uncertain"):
                continue
            if turn["id"] not in pending or turn["id"] in matches:
                continue
            guid = turn.get("message_guid")
            if isinstance(guid, str) and guid:
                guid_map[guid] = turn["id"]
        if guid_map:
            edged = imsg.indexed_thread_replies(
                database or Path.home() / "Library/Messages/chat.db", guid_map
            )
            for identifier, reply in edged.items():
                matches.setdefault(identifier, reply)
    count = 0
    for identifier, reply in matches.items():
        key = "instinct:" + identifier
        with store.turn_lock(key):
            ledger = store.snapshot()
            item = ledger.get(key)
            if item and accept_reply(item, reply):
                store.commit(key, ledger)
                if not item.get("upload") and not item.get("reply_to"):
                    store.send_trace("reply_received", identifier)
                count += 1
    return count


# A dispatched turn this old whose Messages row reports a send error can never
# gain a reply; mark it failed once instead of leaving it pending forever.
FAILURE_GRACE_SECONDS = 300


def reconcile_failures(store, imsg, *, now=None, database=None):
    """Mark stale dispatched turns whose Messages row reports a send error.

    Read-only against Messages; never resends and never touches replied turns.
    """
    now = time.time() if now is None else now
    database = database or Path.home() / "Library/Messages/chat.db"
    if imsg.run is not subprocess.run:
        return 0
    stale = {}
    for key, turn in store.snapshot().items():
        if not isinstance(turn, dict) or key != "instinct:" + str(turn.get("id")):
            continue
        if turn.get("state") not in ("pending", "uncertain"):
            continue
        guid = turn.get("message_guid")
        dispatched = (turn.get("timeline") or {}).get("dispatch")
        if not isinstance(guid, str) or not guid:
            continue
        if type(dispatched) not in (int, float) or now - dispatched < FAILURE_GRACE_SECONDS:
            continue
        stale[key] = guid
    if not stale:
        return 0
    errors = imsg.outgoing_errors(database, set(stale.values()))
    count = 0
    for key, guid in stale.items():
        if not errors.get(guid):
            continue
        with store.turn_lock(key):
            ledger = store.snapshot()
            item = ledger.get(key)
            if item and item["state"] in ("pending", "uncertain"):
                item["state"] = "failed"
                stamp(item, "failed")
                store.commit(key, ledger)
                count += 1
    return count


def poll_tick(store, imsg):
    """One scheduled check: at most one indexed read and one history read."""
    count = 0
    if imsg.run is subprocess.run:
        count = reconcile_replies(store, imsg, indexed_only=True)
        reconcile_failures(store, imsg)
    try:
        return count + reconcile_replies(store, imsg, full=True)
    except (BridgeError, OSError):
        # A read failure does not revoke an accepted send; keep the indexed matches.
        return count


def create_handler(
    state: Path,
    bearer: str,
    peer: str,
    runner=subprocess.run,
    executable="imsg",
    https_factory=None,
    background=False,
    attachment_root=None,
    dot_factory=None,
    database=None,
    thread_sleep=time.sleep,
    thread_clock=time.monotonic,
    schedule=None,
    thread_provenance_source=None,
    send_trace=None,
    outbox_enabled=False,
):
    # Explicit opt-in only. The installed service does not select this draft.
    if type(outbox_enabled) is not bool:
        raise ValueError("desktop outbox setting must be boolean")
    # Stock imsg does not attest exact associations. This slice supplies a
    # separate contract exercised only with an explicitly isolated transport.
    proof = None
    if thread_provenance_source is not None:
        if runner is subprocess.run:
            raise ValueError("stock imsg does not support transcript provenance")
        try:
            from .mairon_thread_provenance import TranscriptProof
        except ImportError:
            from mairon_thread_provenance import TranscriptProof
        proof = TranscriptProof(state, bearer, thread_provenance_source)
    store = Store(state)
    if send_trace is not None:
        store.send_trace = send_trace
    trace_mailbox = None
    if outbox_enabled and send_trace is not None:
        try:
            from .mairon_send_trace import TraceMailbox
        except ImportError:
            from mairon_send_trace import TraceMailbox
        trace_mailbox = TraceMailbox(send_trace)
    schedule = schedule or PollSchedule()
    imsg = Imessage(peer, executable=executable, run=runner, attachment_root=attachment_root)
    destinations = Destinations(state)
    if database is None and runner is subprocess.run:
        database = Path.home() / "Library/Messages/chat.db"
    reader = ThreadReader(
        database, peer, bearer.encode(), attachment_root=imsg.attachment_root
    )
    generations, thread_cache, thread_lock = itertools.count(), {}, threading.Lock()
    current = [next(generations)]
    # Any ledger write (send, watcher transition) invalidates shared thread pages.
    store.listeners.append(lambda: current.__setitem__(0, next(generations)))

    def thread_response(body):
        try:
            if set(body) - THREAD_KEYS or body.get("lane", "instinct") != "instinct":
                raise ThreadInvalid
            request_contract = body.get("transcript_contract")
            if request_contract is not None and (not isinstance(request_contract, str) or len(request_contract) > 64):
                raise ThreadInvalid
            negotiated = proof is not None and request_contract == proof.contract
            after, before = body.get("after"), body.get("before")
            if after is not None and before is not None:
                raise ThreadInvalid
            cursor = decode_cursor(after) if after is not None else None
            if before is not None:
                decode_cursor(before)
            limit, wait = body.get("limit", 100), body.get("wait_ms", 0)
            if (
                type(limit) is not int
                or not 1 <= limit <= 200
                or type(wait) is not int
                or not 0 <= wait <= 10000
                or (wait and cursor is None)
            ):
                raise ThreadInvalid
        except ThreadInvalid:
            return 400, {"error": "invalid thread request", "code": "thread_invalid"}
        try:
            deadline = thread_clock() + wait / 1000
            while wait and reader.probe() == (cursor[0], cursor[1]) and thread_clock() < deadline:
                thread_sleep(THREAD_POLL_SECONDS)
            key = (after, before, limit)
            with thread_lock:
                hit = thread_cache.get(key)
                if (
                    not negotiated
                    and hit
                    and hit[0] == current[0]
                    and thread_clock() - hit[1] < THREAD_CACHE_SECONDS
                ):
                    return 200, hit[2]
                generation = current[0]
                snapshot = store.snapshot()
                legacy = {key: value for key, value in snapshot.items()
                          if not (isinstance(value, dict) and value.get("app_history"))}
                response, updates = reader.page(legacy, after, before, limit, proof=proof if negotiated else None)
                if before is None and not response["stale"] and not response["reset"]:
                    proof_receipts = (response.get("transcript_proof", {}).get("same_row_receipts", [])
                                      if negotiated and after is None else [])
                    links = logical_reply_snapshot(legacy, destinations.lane("instinct"), proof_receipts)
                    # A proven newest read distinguishes zero edges from missing proof.
                    if links["edges"] or (negotiated and after is None and "transcript_proof" in response):
                        response["app_reply_links"] = links
                for turn_key, fields in updates.items():
                    with store.turn_lock(turn_key):
                        ledger = store.snapshot()
                        turn = ledger.get(turn_key)
                        if turn and any(not turn.get(f) for f in fields):
                            for field, value in fields.items():
                                turn.setdefault(field, value)
                            store.commit(turn_key, ledger)
                # Provider identity or capability can change independently of
                # the ledger, including within the legacy cache's TTL.
                if not negotiated:
                    thread_cache.clear()
                    thread_cache[key] = (generation, thread_clock(), response)
                return 200, response
        except (ChatUnavailable, sqlite3.Error):
            return 503, {"error": "chat unavailable"}

    def watch_replies():
        while schedule.wait():
            try:
                matched = poll_tick(store, imsg)
                if matched:
                    schedule.kick()
                print(
                    f"mairon_poll: tick matched={matched} next={schedule.next_delay()}",
                    file=sys.stderr,
                )
            except Exception as exc:
                # One loop owns all polling: any failure is logged and retried next tick.
                print("mairon_poll: tick failed:", repr(exc), file=sys.stderr)

    def external_lane(lane_id):
        lane = destinations.lane(lane_id)
        if lane["kind"] not in ("https", "dot"):
            raise BridgeError("destination is unavailable")
        if lane["kind"] == "dot" and dot_factory:
            return lane, dot_factory(state, lane)
        return lane, destinations.client(lane, https_factory)

    def lane_revision(lane):
        # Bind the displayed address/profile without disclosing it to a client.
        identity = dict(lane)
        if lane["kind"] == "imessage":
            identity["peer"] = imsg.peer
        return hmac.digest(
            bearer.encode(), json.dumps(identity, sort_keys=True).encode(), "sha256"
        ).hex()

    def desktop_outbox():
        # Never import or initialize the SQLite store unless explicitly enabled.
        try:
            from .mairon_desktop_outbox import DesktopOutbox
        except ImportError:
            from mairon_desktop_outbox import DesktopOutbox
        return DesktopOutbox(
            state / "desktop-outbox", trace_offer=trace_mailbox.offer if trace_mailbox else None,
        )

    def legacy_owns_turn(identifier):
        # Store.read() migrates old keys as a side effect; the draft must not.
        try:
            ledger = json.loads(store.path.read_text())
        except FileNotFoundError:
            return False
        except (OSError, ValueError) as exc:
            raise BridgeError("chat state is unreadable") from exc
        if not isinstance(ledger, dict):
            raise BridgeError("chat state is invalid")
        if "instinct:" + identifier in ledger:
            return True
        for key in ledger:
            try:
                if str(uuid.UUID(key)) == identifier:
                    return True
            except ValueError:
                continue
        return False

    def outbox_response(body):
        if not outbox_enabled:
            return 404, {"error": "outbox_disabled"}
        try:
            from .mairon_desktop_outbox import OutboxConflict, Turn, read_receipt, request_key
        except ImportError:
            from mairon_desktop_outbox import OutboxConflict, Turn, read_receipt, request_key
        enqueue = body["op"] == "app_outbox_enqueue"
        identifier, revision = request_key(body, enqueue=enqueue)
        bound = {"lane": "instinct", "id": identifier, "revision": revision}
        current_revision = lane_revision(destinations.lane("instinct"))
        if not hmac.compare_digest(revision, current_revision):
            return 409, {**bound, "error": "destination_changed", "retry": "status_only"}
        key = "instinct:" + identifier
        with store.turn_lock(key):
            try:
                if enqueue:
                    if trace_mailbox is not None:
                        trace_mailbox.offer("relay_entry", identifier)
                    if legacy_owns_turn(identifier):
                        return 409, {**bound, "error": "legacy_turn_exists"}
                    result = desktop_outbox().enqueue(Turn(identifier, revision, body["text"]))
                else:
                    result = read_receipt(state / "desktop-outbox", identifier, revision)
                    if result is None:
                        return 404, {**bound, "state": "unknown", "retry": "status_only"}
            except OutboxConflict:
                return 409, {**bound, "error": "id_conflict"}
            except (OSError, sqlite3.Error, BridgeError):
                return 503, {**bound, "state": "uncertain", "retry": "status_only"}
            return (202 if enqueue else 200), {
                **bound, "state": result["state"], "reason": result["reason"],
                "retry": "status_only",
            }

    def lane_status(lane_id):
        lane = destinations.lane(lane_id)
        attachments = lane["kind"] == "imessage"
        max_attachments = 1 if attachments else 0
        # iMessage lane: in-app reply association by message ID (flat delivery, never native threads).
        threaded_replies = lane["kind"] == "imessage"
        busy = False
        attachment_kinds = ["image", "video", "file"] if attachments else []
        try:
            if lane["kind"] == "imessage":
                imsg.chat_id()
            else:
                _, client = external_lane(lane_id)
                capabilities = client.request({"op": "ping", "lane": lane_id})
                if not isinstance(capabilities, dict):
                    raise BridgeError("Destination capability response is invalid")
                attachments = supports_attachments(capabilities)
                max_attachments = attachment_limit(capabilities, https=lane["kind"] == "https")
                threaded_replies = capabilities.get("threaded_replies") is True
                kinds = capabilities.get("attachment_kinds", [])
                attachment_kinds = (
                    [kind for kind in kinds if kind in ("image", "video", "file")]
                    if isinstance(kinds, list)
                    else (["image", "video", "file"] if attachments else [])
                )
                if kinds is None and attachments:
                    attachment_kinds = ["image", "video", "file"]
                if capabilities.get("ok") is not True:
                    raise BridgeError("Destination is offline")
                # Online but held by another session; sends still need an authenticated probe.
                busy = capabilities.get("busy") is True
            online = True
        except BridgeError:
            online = False
        return {
            "id": lane_id,
            "name": lane["name"],
            "kind": lane["kind"],
            "online": online,
            "busy": busy,
            "revision": lane_revision(lane),
            "attachments": attachments,
            "multiple_attachments": max_attachments > 1,
            "max_attachments": max_attachments,
            "attachment_kinds": attachment_kinds,
            "threaded_replies": threaded_replies,
            **({"app_history": True} if lane_id == "instinct" else {}),
            **destinations.account_label(lane),
        }

    def turn_ids(item, lane):
        if lane["kind"] != "imessage" or item.get("lane_config", {}).get("kind") != "imessage":
            return item
        # Derive only for app turns accepted on this exact destination. Legacy and
        # uncertain records have no app-owned parent identity, regardless of history.
        if (item.get("reply_revision") != lane_revision(lane)
                or item.get("state") not in ("pending", "replied")
                or "accepted" not in item.get("timeline", {})):
            return {key: value for key, value in item.items() if key not in ("message_id", "reply_id")}
        result = {**item, "message_id": item["id"]}
        if item.get("state") == "replied" and item.get("reply"):
            result["reply_id"] = f"{item['id']}:reply"
        else:
            result.pop("reply_id", None)
        return result

    def logical_reply_snapshot(ledger, lane, page_receipts=()):
        """Accepted app relationships, never physical identity or transcript contents."""
        revision = lane_revision(lane)
        accepted = {}
        for key, turn in ledger.items():
            if not isinstance(turn, dict) or turn.get("lane") != "instinct":
                continue
            ident = turn.get("id")
            if not isinstance(ident, str) or key != "instinct:" + ident:
                continue
            if (turn.get("lane_config") != {"kind": "imessage", "endpoint": None}
                    or turn.get("reply_revision") != revision):
                continue
            issued = turn_ids(turn, lane)
            if issued.get("message_id") == ident:
                accepted[ident] = issued
        edges = []
        issued = []
        for receipt in page_receipts if isinstance(page_receipts, list) and len(page_receipts) <= 2048 else ():
            if not isinstance(receipt, dict):
                continue
            ident, direction = receipt.get("logical_id"), receipt.get("direction")
            kind = "reply_id" if direction == "in" else "message_id" if direction == "out" else None
            turn = accepted.get(ident) if isinstance(ident, str) else None
            target_id = turn.get(kind) if turn and kind else None
            if isinstance(target_id, str):
                issued.append({"logical_id": ident, "kind": kind, "id": target_id})
        for child, turn in accepted.items():
            target = turn.get("reply_to")
            if not isinstance(target, dict) or target.get("lane") != "instinct":
                continue
            kind, target_id = target.get("kind"), target.get("id")
            if kind not in ("message_id", "reply_id") or not isinstance(target_id, str):
                continue
            parent_id = target_id.removesuffix(":reply") if kind == "reply_id" else target_id
            parent = accepted.get(parent_id)
            if parent_id == child or parent is None or parent.get(kind) != target_id:
                continue
            started = parent["timeline"]["accepted"]
            followed = turn["timeline"]["accepted"]
            if type(started) not in (int, float) or type(followed) not in (int, float) or started > followed:
                continue
            edges.append((followed, child, parent_id, kind))
        edges.sort(reverse=True)
        result = {"revision": revision, "edges": [
            {"child_id": child, "parent_id": parent, "parent_kind": kind}
            for _, child, parent, kind in edges[:50]
        ]}
        if issued:
            result["issued"] = issued
        return result

    def public_turn(item, lane):
        item = turn_ids(item, lane)
        result = {
            key: value
            for key, value in item.items()
            if key
            not in (
                "lane_config", "upload", "reply_to", "reply_revision", "timeline", "message_guid", "reply_guid", "app_history"
            )
        }
        sent = (item.get("timeline") or {}).get("accepted")
        if type(sent) not in (int, float) or not math.isfinite(sent):
            sent = (item.get("timeline") or {}).get("dispatch")
        if type(sent) in (int, float) and math.isfinite(sent):
            result["sent_at"] = sent
        return result

    def app_parent_matches(ledger, child, target, lane):
        if target is None:
            return True
        kind, supplied = target["kind"], target["id"]
        ident = supplied.removesuffix(":reply") if kind == "reply_id" else supplied
        parent = ledger.get("instinct:" + ident)
        return (ident != child and isinstance(parent, dict) and parent.get("id") == ident
                and parent.get("app_history") is True and turn_ids(parent, lane).get(kind) == supplied)

    def send_receipt(item, lane, app_send):
        if app_send:
            result = {"id": item["id"], "lane": "instinct", "revision": item["reply_revision"],
                      "state": item["state"]}
            issued = turn_ids(item, lane)
            result.update({key: issued[key] for key in ("message_id", "reply_id") if key in issued})
            return result
        return public_turn(item, lane)

    def app_read_or_remove(body):
        remove = body["op"] == "app_remove"
        allowed = {"op", "lane", "revision", "id" if remove else "cursor"}
        if (set(body) - allowed or body.get("lane") != "instinct"
                or not isinstance(body.get("revision"), str)
                or (not remove and "cursor" in body and not isinstance(body["cursor"], str))):
            raise ValueError
        lane = destinations.lane("instinct")
        revision = lane_revision(lane)
        if body["revision"] != revision:
            return 409, {"error": "Destination changed"}
        if not remove:
            # Projection is built from one atomic read. A later chunk checks a fresh digest.
            return app_history_page(store.snapshot(), revision, body.get("cursor"), bearer.encode())
        if not isinstance(body.get("id"), str):
            raise ValueError
        ident = str(uuid.UUID(body["id"]))
        key = "instinct:" + ident
        with store.turn_lock(key), store.lock:
            ledger = store.read()
            item = ledger.get(key)
            if (not app_history_member(item, revision) or item.get("id") != ident
                    or app_history_entry(item) is None):
                return 404, {"error": "Saved message not found"}
            if item["state"] != "removed":
                marker = {name: item[name] for name in ("id", "lane", "reply_revision", "app_history")}
                marker.update(state="removed", timeline={"accepted": item["timeline"]["accepted"]})
                if item.get("reply_to"):
                    marker["reply_to"] = item["reply_to"]
                ledger[key] = marker
                store.commit(key, ledger)
        return 200, {"revision": revision, "id": ident, "state": "removed"}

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
            body = None
            identifier = None
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 2 or length > MAX_ENCODED_BYTES + 65536:
                    raise ValueError
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise TypeError
                op = body.get("op")
                if op in ("app_outbox_enqueue", "app_outbox_status"):
                    return self.respond(*outbox_response(body))
                app_send = op == "app_send"
                if (op in ("send", "app_send") and body.get("lane", "instinct") == "instinct"
                        and not any(key in body for key in ("attachment", "attachments", "reply_to"))):
                    store.send_trace("relay_entry", body.get("id"))
                if app_send:
                    if (set(body) - {"op", "lane", "revision", "id", "text", "reply_to"}
                            or body.get("lane") != "instinct" or not isinstance(body.get("revision"), str)
                            or not isinstance(body.get("text"), str)):
                        raise ValueError
                    body["text"].encode("utf-8")
                    op = "send"
                if op in ("app_history", "app_remove"):
                    try:
                        return self.respond(*app_read_or_remove(body))
                    except (BridgeError, UnicodeError, KeyError, TypeError, AttributeError):
                        return self.respond(503, {"error": "Saved history is unavailable"})
                if op in ("reviews", "decide"):
                    try:
                        from .mairon_reviews import handle
                    except ImportError:
                        from mairon_reviews import handle
                    return self.respond(*handle(store.state, body))
                if op == "thread":
                    return self.respond(*thread_response(body))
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
                        capabilities = {"ok": True}
                    else:
                        _, client = external_lane(lane_id)
                        capabilities = client.request({"op": "ping", "lane": lane_id})
                        if (
                            not isinstance(capabilities, dict)
                            or capabilities.get("ok") is not True
                        ):
                            raise BridgeError("Destination capability response is invalid")
                    self.respond(200, capabilities)
                    return
                if op == "media" and "guid" in body:
                    guid, token = body.get("guid"), body.get("attachment")
                    if (
                        set(body) != {"op", "lane", "guid", "attachment"}
                        or lane_id != "instinct"
                        or not isinstance(guid, str)
                        or not 0 < len(guid) <= 128
                        or not isinstance(token, str)
                        or not 0 < len(token) <= 256
                    ):
                        raise ValueError
                    try:
                        found = reader.attachment(guid, token)
                    except (ChatUnavailable, sqlite3.Error):
                        found = None
                    data = imsg._read_attachment_file(found[0]) if found else None
                    if data is None:
                        return self.respond(404, {"error": "attachment not found"})
                    mime = found[1]
                    if not mime.startswith(("image/", "video/")):
                        mime = "application/octet-stream"
                    return self.respond_bytes(200, data, mime)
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
                    with store.turn_lock(lane_id + ":" + identifier):
                        turn = store.snapshot().get(lane_id + ":" + identifier)
                        if not turn or turn.get("state") != "replied" or turn.get("app_history"):
                            return self.respond(404, {"error": "attachment not found"})
                        if not any(
                            isinstance(media, dict) and media.get("id") == attachment_id
                            for media in turn.get("media", [])
                        ):
                            return self.respond(404, {"error": "attachment not found"})
                        selected_media = next(
                            media for media in turn["media"]
                            if isinstance(media, dict) and media.get("id") == attachment_id
                        )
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
                    if selected_media.get("kind") == "file":
                        mime = "application/octet-stream"
                    if (
                        not isinstance(data, bytes)
                        or len(data) > MAX_MEDIA
                        or not isinstance(mime, str)
                        or not (
                            mime.startswith(("image/", "video/"))
                            or mime == "application/octet-stream"
                        )
                    ):
                        raise BridgeError("attachment is unavailable")
                    self.respond_bytes(200, data, mime)
                    return
                if not isinstance(body.get("id"), str):
                    raise TypeError
                identifier = str(uuid.UUID(body["id"]))
                has_single = "attachment" in body
                has_multiple = "attachments" in body
                if has_single and has_multiple:
                    raise ValueError
                if op != "send" and (has_single or has_multiple):
                    raise ValueError
                upload_key = (
                    "attachment" if has_single else
                    "attachments" if has_multiple else None
                )
                uploads = (
                    decode_attachments(
                        [body["attachment"]] if has_single else body["attachments"]
                    )
                    if upload_key
                    else []
                )
                signature = upload_signature(uploads)
                reply_to = body.get("reply_to")
                if reply_to is not None:
                    if (
                        op != "send"
                        or
                        not isinstance(reply_to, dict)
                        or set(reply_to) != {"lane", "kind", "id"}
                        or reply_to.get("lane") != lane_id
                        or reply_to.get("kind") not in ("reply_id", "message_id")
                        or not isinstance(reply_to.get("id"), str)
                        or not reply_to["id"].strip()
                        or len(reply_to["id"]) > 512
                    ):
                        return self.respond(
                            409,
                            {"error": "Reply target is invalid or belongs to another lane",
                             "not_sent": True, "id": identifier, "lane": lane_id},
                        )
                turn_key = lane_id + ":" + identifier
                if background and lane_id == "instinct" and op == "status":
                    wait = body.get("wait_ms", 0)
                    if type(wait) is not int or not 0 <= wait <= 10000:
                        raise ValueError
                    if wait:
                        store.wait_for_reply(turn_key, wait / 1000)
                with store.turn_lock(turn_key):
                    if (outbox_enabled and lane_id == "instinct" and op == "send"
                            and (state / "desktop-outbox" / "outbox.sqlite3").exists()):
                        try:
                            reserved = desktop_outbox().has_id(identifier)
                        except (OSError, sqlite3.Error):
                            return self.respond(503, {"error": "outbox_state_unavailable"})
                        if reserved:
                            return self.respond(409, {"error": "outbox_turn_exists"})
                    ledger = store.snapshot()
                    item = ledger.get(turn_key)
                    if item and item.get("app_history") and op == "status":
                        lane = destinations.lane(lane_id)
                        revision = lane_revision(lane)
                        if body.get("revision") != revision or item.get("reply_revision") != revision:
                            return self.respond(409, {"error": "Destination changed"})
                        if item.get("state") == "removed":
                            return self.respond(200, send_receipt(item, lane, True))
                    if (
                        op == "send"
                        and item
                        and (
                            bool(item.get("app_history")) != app_send
                            or (app_send and item.get("reply_revision") != body["revision"])
                            or item.get("upload") != signature
                            or item.get("text") != body.get("text", "")
                            or item.get("reply_to") != reply_to
                        )
                    ):
                        return self.respond(
                            409,
                            {
                                "error": "This message ID already belongs to another payload"
                            },
                        )
                    lane = destinations.lane(lane_id)
                    # The installed imsg send interface has one --file and no parent GUID.
                    # Refuse the whole turn before staging files or invoking Messages.
                    # reply_to on the iMessage lane is an in-app association by relay message ID only.
                    # The text still goes out as a flat iMessage; no native thread is claimed or created.
                    if lane["kind"] == "imessage" and len(uploads) > 1:
                        return self.respond(
                            422, {"error": "The current Mac sender accepts only one attachment per message.",
                                  "not_sent": True, "id": identifier, "lane": lane_id},
                        )
                    if reply_to is not None and not app_send:
                        originals = [
                            turn for key, turn in ledger.items()
                            if key.startswith(lane_id + ":")
                            and isinstance(turn, dict)
                            and turn_ids(turn, lane).get(reply_to["kind"]) == reply_to["id"]
                        ]
                        if (
                            len(originals) != 1
                            or (lane["kind"] == "imessage" and originals[0].get("id") == identifier)
                            or originals[0].get("lane_config") != {
                                "kind": lane["kind"],
                                "endpoint": lane.get("endpoint"),
                            }
                        ):
                            return self.respond(
                                409,
                                {"error": "Reply target is not a server-issued message on this lane",
                                 "not_sent": True, "id": identifier, "lane": lane_id},
                            )
                    if "revision" in body and body["revision"] != lane_revision(lane):
                        refused = {"error": "Destination changed. Select it again."}
                        if op == "send" and not item:
                            # Refused before any ledger write or dispatch: safe to report not sent.
                            refused.update(not_sent=True, id=identifier, lane=lane_id)
                        return self.respond(409, refused)
                    if item and item.get("lane_config") != {
                        "kind": lane["kind"],
                        "endpoint": lane.get("endpoint"),
                    }:
                        raise BridgeError("destination changed; refusing to reroute")
                    if app_send and not app_parent_matches(ledger, identifier, reply_to, lane):
                        refusal = {"error": "Reply target unavailable"}
                        if not item:
                            refusal.update(not_sent=True, id=identifier, lane=lane_id)
                        return self.respond(409, refusal)
                    if item and item.get("state") == "replied" and op in ("send", "status"):
                        return self.respond(200, send_receipt(item, lane, item.get("app_history") is True))
                    if lane["kind"] in ("https", "dot"):
                        _, remote = external_lane(lane_id)
                        if op == "send":
                            text = body.get("text", "")
                            if (
                                not isinstance(text, str)
                                or (not text.strip() and not uploads)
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
                                    caps = remote.request(
                                        {"op": "ping", "lane": lane_id}
                                    )
                                    if not isinstance(caps, dict):
                                        raise BridgeError(
                                            "Destination capability response is invalid"
                                        )
                                    if caps.get("ok") is not True:
                                        raise BridgeError("Destination is offline")
                                    if caps.get("busy") is True:
                                        # Held by another session: refuse before any ledger write.
                                        raise BridgeError("Destination is busy")
                                    if uploads and not supports_attachments(caps):
                                        return self.respond(
                                            422,
                                            {
                                                "error": "Attachments unsupported for this destination",
                                                "not_sent": True,
                                                "id": identifier,
                                                "state": "pending",
                                                "lane": lane_id,
                                            },
                                        )
                                    if uploads and not supports_attachment_kinds(caps, uploads):
                                        return self.respond(
                                            422,
                                            {"error": "Destination does not support these attachment types",
                                             "not_sent": True, "id": identifier, "lane": lane_id},
                                        )
                                    # Owner request: up to 20 on a capable route;
                                    # reject over the freshly advertised cap before dispatch.
                                    limit = attachment_limit(caps, https=lane["kind"] == "https")
                                    if uploads and len(uploads) > limit:
                                        return self.respond(
                                            422,
                                            {"error": f"Destination accepts at most {limit} attachments in one message",
                                             "not_sent": True, "id": identifier, "lane": lane_id},
                                        )
                                    if reply_to is not None and caps.get("threaded_replies") is not True:
                                        return self.respond(
                                            422,
                                            {"error": "Destination does not support threaded replies",
                                             "not_sent": True, "id": identifier, "lane": lane_id},
                                        )
                                except BridgeError:
                                    return self.respond(
                                        503,
                                        {
                                            "error": "destination is offline",
                                            "not_sent": True,
                                            "id": identifier,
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
                                item["upload"] = signature
                                item["reply_to"] = reply_to
                                ledger[turn_key] = item
                                store.commit(turn_key, ledger)
                                request = {
                                    "op": "send",
                                    "id": identifier,
                                    "text": text,
                                    "lane": lane_id,
                                }
                                if reply_to is not None:
                                    request["reply_to"] = reply_to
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
                                if uploads:
                                    request[upload_key] = body[upload_key]
                                send_may_be_accepted = True
                            result = remote.request(request)
                        except BridgeError:
                            # Transport failure after dispatch is never a negative acknowledgment.
                            return self.respond(
                                502,
                                {
                                    "error": "delivery status unknown",
                                    "lane": lane_id,
                                    "id": identifier,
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
                        for id_field in ("message_id", "reply_id"):
                            if id_field in result and result[id_field] is not None and (
                                not isinstance(result[id_field], str)
                                or not result[id_field].strip()
                                or len(result[id_field]) > 512
                            ):
                                raise BridgeError(
                                    "destination returned an invalid message identifier"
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
                            for key in (
                                "id", "text", "reply", "state", "media",
                                "message_id", "reply_id",
                            )
                        }
                        track = result.get("track")
                        if isinstance(track, str) and TRACK.match("Track: " + track):
                            saved["track"] = track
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
                            saved["upload"] = item.get("upload")
                            saved["reply_to"] = item.get("reply_to")
                            if not saved["text"] and not saved["upload"]:
                                raise BridgeError(
                                    "destination returned an invalid response"
                                )
                            ledger[turn_key] = saved
                            store.commit(turn_key, ledger)
                        result = {
                            key: value
                            for key, value in saved.items()
                            if key not in ("lane_config", "upload")
                        }
                        result["lane"] = lane_id
                        if result.get("media") is None:
                            result.pop("media", None)
                        return self.respond(200, result)
                    if op == "send":
                        text = body.get("text", "")
                        if (
                            not isinstance(text, str)
                                or (not text.strip() and not uploads)
                            or len(text) > 12000
                        ):
                            raise ValueError
                        if item:
                            if item["text"] != text:
                                raise BridgeError(
                                    "message ID already belongs to different text"
                                )
                            return self.respond(200, send_receipt(item, lane, app_send))
                        chat = imsg.chat_id()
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
                            "reply_revision": lane_revision(lane),
                        }
                        item["upload"] = signature
                        item["reply_to"] = reply_to
                        if app_send:
                            item["app_history"] = True
                            with store.lock:
                                ledger = store.read()
                                if not app_parent_matches(ledger, identifier, reply_to, lane):
                                    return self.respond(409, {"error": "Reply target unavailable", "not_sent": True,
                                                      "id": identifier, "lane": "instinct"})
                                ledger[turn_key] = item
                                store.commit(turn_key, ledger)
                            send_may_be_accepted = True
                        else:
                            ledger[turn_key] = item
                            store.commit(turn_key, ledger)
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
                        stamp(item, "dispatch")
                        store.commit(turn_key, ledger)
                        traced = not uploads and not reply_to
                        if traced:
                            store.send_trace("messages_dispatch", identifier)
                        try:
                            if uploads:
                                with private_file(state, uploads[0]) as path:
                                    imsg.send(outgoing, chat, path)
                            else:
                                imsg.send(outgoing, chat)
                            stamp(item, "accepted")
                            if traced:
                                store.send_trace("messages_accepted", identifier)
                            item["state"] = "pending"
                            ledger[turn_key] = item
                            store.commit(turn_key, ledger)
                        except BridgeError:
                            pass
                        finally:
                            # The send was dispatched: poll on the fast ladder.
                            schedule.kick()
                        return self.respond(200, send_receipt(item, lane, app_send))
                    if op == "status":
                        if not item:
                            return self.respond(404, {"error": "message not found"})
                        if not background and item["state"] in ("pending", "uncertain"):
                            try:
                                answer = imsg.matched_message(identifier)
                            except BridgeError:
                                answer = None
                            if accept_reply(item, answer):
                                item["lane"] = lane_id
                                ledger[turn_key] = item
                                store.commit(turn_key, ledger)
                                if not item.get("upload") and not item.get("reply_to"):
                                    store.send_trace("reply_received", identifier)
                        return self.respond(200, send_receipt(item, lane, item.get("app_history") is True))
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
                if isinstance(body, dict) and body.get("op") in ("send", "app_send"):
                    return self.respond(
                        503,
                        {
                            "error": "chat destination is unavailable",
                            "not_sent": True,
                            "id": identifier,
                            "state": "pending",
                            "lane": body.get("lane", "instinct"),
                        },
                    )
                return self.respond(503, {"error": "chat destination is unavailable"})

    Handler.watch_replies = staticmethod(watch_replies)
    def stop_watcher():
        schedule.stop()
        if trace_mailbox is not None:
            trace_mailbox.close()

    Handler.stop_watcher = staticmethod(stop_watcher if trace_mailbox is not None else schedule.stop)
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
        Handler = create_handler(
            args.state, bearer, peer, executable=args.imsg, background=True, send_trace=desktop_trace
        )
        # Keep chat secrets and peer identity bound to this Mac.
        with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
            threading.Thread(target=Handler.watch_replies, daemon=True).start()
            try:
                server.serve_forever()
            finally:
                Handler.stop_watcher()
    except (OSError, BridgeError) as exc:
        parser.exit(1, f"mairon_chat: {exc}\n")


if __name__ == "__main__":
    main()
