"""Read-only merged view of the one-to-one Instinct conversation.

Rows come straight from the Messages database (read-only), pinned to the one
resolved chat. Pure helpers (cursor codec, text decoding, correlate, merge) are
separate from the reader so tests can drive them without a database.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import mimetypes
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

CURSOR = re.compile(r"^v3:([0-9]{1,15}):([0-9a-f]{16})$")
HEADER = re.compile(r"^MAIRON ([0-9a-fA-F-]{36})$")
REPLY = re.compile(r"^MAIRON\s+([0-9a-fA-F-]{36})\s*\|\s*(.*)$", re.DOTALL)
TRACK = re.compile(r"^Track: (none|[A-Za-z0-9][A-Za-z0-9._-]{1,80})$")
APPLE_EPOCH_MS = 978307200000
MAX_LIMIT = 200
MAX_TEXT = 64 * 1024
BODY_BUDGET = 1536 * 1024
EXCERPT = 140
ATTACHMENT_GAP_MS = 10_000
TAPBACK_SQL = "COALESCE(m.associated_message_type, 0) BETWEEN 2000 AND 3999"
REACTIONS = {
    0: ("love", "\u2764\ufe0f"),
    1: ("like", "\U0001f44d"),
    2: ("dislike", "\U0001f44e"),
    3: ("laugh", "\U0001f602"),
    4: ("emphasis", "\u203c\ufe0f"),
    5: ("question", "\u2753"),
    6: ("custom", None),
}
ROW = (
    "SELECT m.ROWID AS rowid, m.guid, m.date, m.is_from_me, m.text, m.attributedBody AS body,"
    " m.thread_originator_guid AS orig, m.cache_has_attachments AS has_att,"
    " m.date_edited AS edited, m.date_retracted AS retracted, h.id AS handle,"
    " COALESCE(m.associated_message_type, 0) AS atype, m.associated_message_guid AS aguid"
    " FROM message m JOIN chat_message_join j ON j.message_id = m.ROWID"
    " LEFT JOIN handle h ON h.ROWID = m.handle_id WHERE j.chat_id = ?"
)


class ThreadInvalid(ValueError):
    pass


class ChatUnavailable(Exception):
    pass


def encode_cursor(rowid, digest):
    return f"v3:{int(rowid)}:{digest}"


def decode_cursor(value):
    match = CURSOR.match(value) if isinstance(value, str) else None
    if not match:
        raise ThreadInvalid("cursor is invalid")
    return int(match.group(1)), match.group(2)


def apple_ms(value):
    if not value:
        return 0
    millis = value // 1_000_000 if abs(value) > 1e11 else int(value * 1000)
    return millis + APPLE_EPOCH_MS


def decode_attributed_body(blob):
    """Extract the plain string from an NSAttributedString typedstream."""
    if not blob:
        return None
    start = blob.find(b"NSString")
    if start < 0:
        return None
    position = start + len(b"NSString") + 5
    try:
        size = blob[position]
        position += 1
        if size == 0x81:
            size = int.from_bytes(blob[position : position + 2], "little")
            position += 2
        elif size == 0x82:
            size = int.from_bytes(blob[position : position + 4], "little")
            position += 4
        elif size > 0x82:
            return None
        chunk = blob[position : position + size]
        if len(chunk) != size:
            return None
        return chunk.decode("utf-8")
    except (IndexError, UnicodeDecodeError):
        return None


def row_text(row):
    """Return (text, decode_failed). Object-replacement marks are not text."""
    text = row["text"]
    failed = False
    if not text:
        text = decode_attributed_body(row["body"])
        failed = text is None and bool(row["body"])
    if text:
        text = text.replace("\ufffc", "")
        if not text.strip():
            text = None
    return text or None, failed and text is None


def first_line(text):
    return text.split("\n", 1)[0].strip() if text else ""


def tapback_target(value):
    if not isinstance(value, str):
        return None
    if value.startswith("bp:"):
        return value[3:] or None
    match = re.match(r"^p:\d+/(.+)$", value)
    return match.group(1) if match else value or None


def clean_name(name, peer):
    name = Path(name or "").name or "attachment"
    for token in {peer, re.sub(r"\D", "", peer or "")}:
        if token and len(token) >= 4:
            name = name.replace(token, "contact")
    return name


def kind_of(mime):
    mime = mime or ""
    return "image" if mime.startswith("image/") else "video" if mime.startswith("video/") else "file"


def extract_track(text):
    """Split an optional final `Track: <id>` line from a reply body.

    Structure only: the last non-empty line must match TRACK exactly and at
    least one other non-empty line must remain, so a reply is never emptied.
    Returns (body, track) where track is None when there is no trailer.
    """
    if not isinstance(text, str):
        return text, None
    lines = text.rstrip().split("\n")
    match = TRACK.match(lines[-1].strip("\r")) if lines else None
    body = "\n".join(lines[:-1]).rstrip()
    if not match or not body.strip():
        return text, None
    return body, match.group(1)


class Index:
    """Incremental map of Mairon header rows and peer replies, keyed by turn uuid."""

    def __init__(self):
        self.chat = None
        self.scanned = 0
        self.headers = {}
        self.replies = {}

    def refresh(self, db, chat, peer, top):
        if self.chat != chat or top < self.scanned:
            self.chat, self.scanned, self.headers, self.replies = chat, 0, {}, {}
        if top == self.scanned:
            return
        rows = db.execute(
            ROW
            + " AND m.ROWID > ? AND m.ROWID <= ? AND (instr(m.text, 'MAIRON ') > 0"
            " OR instr(m.attributedBody, CAST('MAIRON ' AS BLOB)) > 0) ORDER BY m.ROWID",
            (chat, self.scanned, top),
        ).fetchall()
        for row in rows:
            text, _ = row_text(row)
            entry = (apple_ms(row["date"]), row["guid"], row["rowid"])
            if row["is_from_me"]:
                match = HEADER.match(first_line(text))
                if match:
                    self.headers.setdefault(match.group(1).lower(), []).append(entry)
            elif row["handle"] == peer and text:
                match = REPLY.match(text.strip())
                if match and match.group(2).strip():
                    self.replies.setdefault(match.group(1).lower(), []).append(
                        entry + extract_track(match.group(2).strip())
                    )
        self.scanned = top


def correlate(index, ledger):
    """Single place that decides which rows belong to which ledger turn."""
    header_of, reply_of, answers, tracks = {}, {}, {}, {}
    for key, turn in ledger.items():
        if not key.startswith("instinct:") or not isinstance(turn, dict):
            continue
        uuid = key[len("instinct:") :]
        headers = index.headers.get(uuid, [])
        stored = turn.get("message_guid")
        # A pinned row must never be replaced by another row with matching text.
        # Legacy unpinned rows keep their existing single-candidate presentation
        # only when there is no ambiguity. Neither path attests reply parentage.
        if stored:
            pick = next((h for h in headers if h[1] == stored), None)
        else:
            pick = headers[0] if len(headers) == 1 else None
        if pick:
            header_of[pick[1]] = uuid
        replies = index.replies.get(uuid, [])
        stored = turn.get("reply_guid")
        pick = next((r for r in replies if r[1] == stored), None) or min(replies, default=None)
        if pick:
            reply_of[pick[1]] = uuid
            answers[pick[1]] = pick[3]
            if pick[4] is not None:
                tracks[pick[1]] = pick[4]
    return {"header_of": header_of, "reply_of": reply_of, "answers": answers, "tracks": tracks}


def merge_thread(rows, ledger, canon, origins=None, follow=None, hidden=()):
    """Pure merge of normalised rows with the ledger. Returns (items, ledger_updates)."""
    origins = origins or {}
    follow = follow or {}
    items, updates = [], {}
    for row in rows:
        guid = row["guid"]
        if guid in hidden:
            continue
        item = {
            "guid": guid,
            "ts": row["ts"],
            "from_me": row["from_me"],
            "text": row["text"],
            "reply_to": None,
            "reactions": row["reactions"],
            "attachments": row["attachments"],
            "edited": row["edited"],
            "retracted": row["retracted"],
            "origin": "external",
            "turn": None,
        }
        if row["truncated"]:
            item["truncated"] = True
        uuid = canon["header_of"].get(guid)
        reply_uuid = canon["reply_of"].get(guid)
        if uuid and row["from_me"] and ("instinct:" + uuid) in ledger:
            turn = ledger["instinct:" + uuid]
            item["origin"] = "mairon"
            item["text"] = None if row["retracted"] else turn.get("text")
            item["attachments"] = item["attachments"] + follow.get(guid, [])
            item["turn"] = {"id": uuid, "state": turn.get("state"), "answers": None}
            updates.setdefault("instinct:" + uuid, {})["message_guid"] = guid
        elif reply_uuid and not row["from_me"] and row["peer"] and ("instinct:" + reply_uuid) in ledger:
            turn = ledger["instinct:" + reply_uuid]
            item["text"] = None if row["retracted"] else canon["answers"][guid]
            item["turn"] = {"id": None, "state": turn.get("state"), "answers": reply_uuid}
            # An inferred reply GUID cannot attest where a legacy track came from.
            # Emit only a trailer extracted from the current canonical reply row.
            track = canon.get("tracks", {}).get(guid)
            if not row["retracted"] and isinstance(track, str) and TRACK.fullmatch("Track: " + track):
                item["track"] = track
            updates.setdefault("instinct:" + reply_uuid, {})["reply_guid"] = guid
        if row["orig"] and row["orig"] in origins:
            item["reply_to"] = {"guid": row["orig"], "excerpt": origins[row["orig"]]}
        items.append(item)
    items.sort(key=lambda value: (value["ts"], value["guid"]))
    return items, updates


def placeholder(uuid, turn):
    timeline = turn.get("timeline") or {}
    stamp = timeline.get("dispatch") or timeline.get("accepted") or time.time()
    return {
        "guid": "turn:" + uuid,
        "ts": int(stamp * 1000),
        "from_me": True,
        "text": turn.get("text"),
        "reply_to": None,
        "reactions": [],
        "attachments": [],
        "edited": False,
        "retracted": False,
        "origin": "mairon",
        "turn": {"id": uuid, "state": turn.get("state"), "answers": None},
    }


class ThreadReader:
    def __init__(self, database, peer, secret, attachment_root=None):
        self.database, self.peer, self.secret = database, peer, secret
        self.attachment_root = attachment_root
        self.index = Index()

    def connect(self):
        if not self.database or not self.peer:
            raise ChatUnavailable("chat unavailable")
        try:
            db = sqlite3.connect(Path(self.database).as_uri() + "?mode=ro", uri=True, timeout=1)
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            return db
        except sqlite3.Error as exc:
            raise ChatUnavailable("chat unavailable") from exc

    def chat(self, db):
        try:
            chats = db.execute(
                "SELECT ROWID, guid FROM chat WHERE chat_identifier = ?"
                " AND service_name = 'iMessage' AND style = 45",
                (self.peer,),
            ).fetchall()
        except sqlite3.Error as exc:
            raise ChatUnavailable("chat unavailable") from exc
        if len(chats) != 1:
            raise ChatUnavailable("chat unavailable")
        return chats[0][0], chats[0][1]

    def epoch(self, rowid, guid):
        identity = {"epoch": 1, "chat_rowid": rowid, "chat_guid": guid}
        return hmac.digest(
            self.secret, json.dumps(identity, sort_keys=True).encode(), "sha256"
        ).hex()

    @staticmethod
    def digest(db, chat):
        rows = db.execute(
            "SELECT m.guid, m.date_edited, m.date_retracted FROM message m"
            " JOIN chat_message_join j ON j.message_id = m.ROWID WHERE j.chat_id = ?"
            " AND (m.date_edited > 0 OR m.date_retracted > 0)",
            (chat,),
        ).fetchall()
        text = "\n".join(sorted(f"{r[0]}:{r[1]}:{r[2]}" for r in rows))
        return hashlib.sha256(text.encode()).hexdigest()[:16]

    @staticmethod
    def top(db, chat):
        return db.execute(
            "SELECT COALESCE(MAX(message_id), 0) FROM chat_message_join WHERE chat_id = ?", (chat,)
        ).fetchone()[0]

    def probe(self):
        with closing(self.connect()) as db:
            chat, _ = self.chat(db)
            return self.top(db, chat), self.digest(db, chat)

    def token(self, guid, attachment):
        return hmac.digest(self.secret, f"{guid}:{attachment}".encode(), "sha256").hex()[:32]

    def by_guids(self, db, chat, guids):
        guids = sorted(set(guids))
        found = []
        for start in range(0, len(guids), 400):
            part = guids[start : start + 400]
            found += db.execute(
                ROW + f" AND m.guid IN ({','.join('?' * len(part))})", (chat, *part)
            ).fetchall()
        return found

    def reactions(self, db, chat, guids):
        result = {guid: {} for guid in guids}
        guids = sorted(guids)
        for start in range(0, len(guids), 400):
            part = guids[start : start + 400]
            expression = (
                "CASE WHEN m.associated_message_guid LIKE 'bp:%' THEN substr(m.associated_message_guid, 4)"
                " WHEN m.associated_message_guid LIKE 'p:%/%' THEN substr(m.associated_message_guid,"
                " instr(m.associated_message_guid, '/') + 1) ELSE m.associated_message_guid END"
            )
            rows = db.execute(
                "SELECT m.ROWID, m.is_from_me, m.handle_id, m.date, m.associated_message_type AS atype,"
                f" m.associated_message_emoji AS emoji, {expression} AS target FROM message m"
                " JOIN chat_message_join j ON j.message_id = m.ROWID WHERE j.chat_id = ? AND "
                + TAPBACK_SQL
                + f" AND {expression} IN ({','.join('?' * len(part))}) ORDER BY m.ROWID",
                (chat, *part),
            ).fetchall()
            for row in rows:
                base = row["atype"] % 1000
                sender = "me" if row["is_from_me"] else row["handle_id"]
                key = (sender, base, row["emoji"] if base == 6 else None)
                if row["atype"] >= 3000:
                    result[row["target"]].pop(key, None)
                    continue
                name, emoji = REACTIONS.get(base, ("custom", None))
                result[row["target"]][key] = {
                    "type": name,
                    "emoji": row["emoji"] or emoji,
                    "from_me": bool(row["is_from_me"]),
                    "ts": apple_ms(row["date"]),
                }
        return {
            guid: sorted(value.values(), key=lambda r: (r["ts"], r["type"]))
            for guid, value in result.items()
        }

    def attachments(self, db, rows):
        by_rowid = {r["rowid"]: r["guid"] for r in rows if r["has_att"]}
        result = {guid: [] for guid in by_rowid.values()}
        for start in range(0, len(by_rowid), 400):
            part = list(by_rowid)[start : start + 400]
            found = db.execute(
                "SELECT maj.message_id AS message, a.ROWID AS id, a.transfer_name AS name,"
                " a.filename AS filename, a.mime_type AS mime, a.total_bytes AS size"
                " FROM message_attachment_join maj JOIN attachment a ON a.ROWID = maj.attachment_id"
                f" WHERE maj.message_id IN ({','.join('?' * len(part))}) ORDER BY a.ROWID",
                part,
            ).fetchall()
            for a in found:
                guid = by_rowid[a["message"]]
                mime = a["mime"] or mimetypes.guess_type(a["name"] or a["filename"] or "")[0] or ""
                result[guid].append(
                    {
                        "id": self.token(guid, a["id"]),
                        "kind": kind_of(mime),
                        "name": clean_name(a["name"] or a["filename"], self.peer),
                        "mime": mime,
                        "size": a["size"] or 0,
                        "_raw_name": a["name"],
                    }
                )
        return result

    def normalise(self, db, chat, rows):
        guids = [r["guid"] for r in rows]
        reactions = self.reactions(db, chat, guids)
        attachments = self.attachments(db, rows)
        output = []
        for row in rows:
            text, failed = row_text(row)
            retracted = bool(row["retracted"])
            truncated = bool(text) and len(text.encode()) > MAX_TEXT
            if truncated:
                text = text.encode()[:MAX_TEXT].decode("utf-8", "ignore")
            output.append(
                {
                    "rowid": row["rowid"],
                    "guid": row["guid"],
                    "ts": apple_ms(row["date"]),
                    "from_me": bool(row["is_from_me"]),
                    "peer": row["handle"] == self.peer,
                    "text": None if retracted else text,
                    "failed": failed and not retracted and not row["has_att"],
                    "truncated": truncated,
                    "orig": row["orig"],
                    "reactions": reactions.get(row["guid"], []),
                    "attachments": [
                        {k: v for k, v in a.items() if k != "_raw_name"}
                        for a in attachments.get(row["guid"], [])
                    ],
                    "raw_attachments": attachments.get(row["guid"], []),
                    "edited": bool(row["edited"]),
                    "retracted": retracted,
                    "attachment_only": bool(row["has_att"]) and not text,
                }
            )
        return output

    def followers(self, db, chat, ledger, canon):
        """Header-less attachment rows Messages writes right after a Mairon header row."""
        follow, hidden = {}, {}
        by_uuid = {uuid: guid for guid, uuid in canon["header_of"].items()}
        for uuid, guid in by_uuid.items():
            turn = ledger.get("instinct:" + uuid) or {}
            upload = turn.get("upload")
            if not upload:
                continue
            name = upload[0] if isinstance(upload[0], str) else upload[0][0]
            head = self.by_guids(db, chat, [guid])
            if not head:
                continue
            nxt = db.execute(
                ROW + " AND m.ROWID > ? AND NOT " + TAPBACK_SQL + " ORDER BY m.ROWID LIMIT 1",
                (chat, head[0]["rowid"]),
            ).fetchone()
            if not nxt or not nxt["is_from_me"] or not nxt["has_att"]:
                continue
            candidate = self.normalise(db, chat, [nxt])[0]
            if (
                not candidate["attachment_only"]
                or first_line(candidate["text"])
                or abs(candidate["ts"] - apple_ms(head[0]["date"])) > ATTACHMENT_GAP_MS
                or not any(a["_raw_name"] == name for a in candidate["raw_attachments"])
            ):
                continue
            follow[guid] = candidate["attachments"]
            hidden[nxt["guid"]] = guid
        return follow, hidden

    def origins(self, db, chat, rows, ledger, canon):
        wanted = {r["orig"] for r in rows if r["orig"]}
        output = {}
        for original in self.by_guids(db, chat, wanted):
            guid = original["guid"]
            text, _ = row_text(original)
            if original["retracted"]:
                text = None
            elif guid in canon["header_of"]:
                turn = ledger.get("instinct:" + canon["header_of"][guid]) or {}
                text = turn.get("text")
            elif guid in canon["reply_of"]:
                text = canon["answers"][guid]
            output[guid] = text[:EXCERPT] if text else None
        return output

    def page(self, ledger, after=None, before=None, limit=100, *, proof=None):
        with closing(self.connect()) as db:
            chat, chat_guid = self.chat(db)
            top = self.top(db, chat)
            digest = self.digest(db, chat)
            self.index.refresh(db, chat, self.peer, top)
            cursor = decode_cursor(after) if after else None
            reset = bool(cursor and cursor[0] > top)
            if reset:
                cursor = None
            older = decode_cursor(before)[0] if before else None
            touched, consumed, stale, cut = set(), [], False, False
            if cursor:
                rows, items = [], 0
                for row in db.execute(
                    ROW + " AND m.ROWID > ? ORDER BY m.ROWID", (chat, cursor[0])
                ):
                    if row["atype"] and 2000 <= row["atype"] < 4000:
                        consumed.append(row)
                        continue
                    if items == limit:
                        break
                    consumed.append(row)
                    rows.append(row)
                    items += 1
                selected = rows
            elif older is not None:
                selected = db.execute(
                    ROW + " AND m.ROWID < ? AND NOT " + TAPBACK_SQL + " ORDER BY m.ROWID DESC LIMIT ?",
                    (chat, older, limit),
                ).fetchall()[::-1]
            else:
                selected = db.execute(
                    ROW + " AND NOT " + TAPBACK_SQL + " ORDER BY m.ROWID DESC LIMIT ?", (chat, limit)
                ).fetchall()[::-1]
            normal = self.normalise(db, chat, selected)
            if cursor:
                stop = next((n["rowid"] for n in normal if n["failed"]), None)
                stale = stop is not None
                used = 0
                for entry in normal:
                    used += len(entry["text"] or "")
                    if stop is None and used > BODY_BUDGET and entry is not normal[0]:
                        stop, cut = entry["rowid"], True
                        break
                if stop is not None:
                    normal = [n for n in normal if n["rowid"] < stop]
                    consumed = [r for r in consumed if r["rowid"] < stop]
                processed = consumed[-1]["rowid"] if consumed else cursor[0]
                kept = {n["guid"] for n in normal}
                for row in consumed:
                    if row["atype"] and 2000 <= row["atype"] < 4000:
                        target = tapback_target(row["aguid"])
                        if target:
                            touched.add(target)
                digest_changed = digest != cursor[1]
            else:
                used, budget_cut = 0, None
                ordered = normal[::-1]
                for index, entry in enumerate(ordered):
                    used += len(entry["text"] or "")
                    if used > BODY_BUDGET and index:
                        budget_cut = index
                        break
                if budget_cut:
                    normal = ordered[:budget_cut][::-1]
                kept = {n["guid"] for n in normal}
                processed = top
                digest_changed = False
            canon = correlate(self.index, ledger)
            follow, hidden = self.followers(db, chat, ledger, canon)
            recovered = set()
            for guid in list(kept):
                # Refresh an already-delivered header in cursor mode, or pull in
                # the parent header whenever a page boundary or budget cut splits
                # a folded attachment follower row from its header row.
                if guid in hidden:
                    parent = hidden[guid]
                    touched.add(parent)
                    if not cursor and parent not in kept:
                        recovered.add(parent)
            if cursor and digest_changed:
                changed = db.execute(
                    "SELECT m.guid FROM message m JOIN chat_message_join j ON j.message_id = m.ROWID"
                    " WHERE j.chat_id = ? AND (m.date_edited > 0 OR m.date_retracted > 0)",
                    (chat,),
                ).fetchall()
                touched.update(r[0] for r in changed)
            extra = self.by_guids(db, chat, touched - kept)
            extra = [r for r in extra if not (2000 <= r["atype"] < 4000)]
            normal += self.normalise(db, chat, extra)
            origins = self.origins(db, chat, selected + extra, ledger, canon)
            items, updates = merge_thread(normal, ledger, canon, origins, follow, hidden)
            if cursor and stale:
                has_more = False
            elif cursor:
                has_more = (
                    db.execute(
                        "SELECT 1 FROM chat_message_join WHERE chat_id = ? AND message_id > ? LIMIT 1",
                        (chat, processed),
                    ).fetchone()
                    is not None
                )
            else:
                has_more = False
            newest_mode = not cursor and older is None
            if newest_mode or cursor:
                resolved = {i["turn"]["id"] for i in items if i["turn"] and i["turn"]["id"]}
                for key, turn in ledger.items():
                    uuid = key[len("instinct:") :]
                    if (
                        key.startswith("instinct:")
                        and isinstance(turn, dict)
                        and uuid not in resolved
                        and uuid not in self.index.headers
                    ):
                        items.append(placeholder(uuid, turn))
                items.sort(key=lambda value: (value["ts"], value["guid"]))
            rowids = [n["rowid"] for n in normal if n["guid"] in kept or n["guid"] in recovered]
            earliest = min(rowids, default=None)
            has_earlier = False
            if earliest is not None and not cursor:
                has_earlier = (
                    db.execute(
                        "SELECT 1 FROM message m JOIN chat_message_join j ON j.message_id = m.ROWID"
                        " WHERE j.chat_id = ? AND m.ROWID < ? AND NOT " + TAPBACK_SQL + " LIMIT 1",
                        (chat, earliest),
                    ).fetchone()
                    is not None
                )
            epoch = self.epoch(chat, chat_guid)
            response = {
                "items": items,
                "next_after": None if older is not None else encode_cursor(processed, digest),
                "prev_before": encode_cursor(earliest, digest) if has_earlier else None,
                "has_earlier": has_earlier,
                "has_more": has_more,
                "stale": stale,
                "reset": reset,
                "epoch": epoch,
                "server_time": int(time.time() * 1000),
            }
            if proof is not None:
                def verified_directions(guids):
                    directions = {}
                    duplicate = set()
                    for row in self.by_guids(db, chat, guids):
                        if row["atype"] and 2000 <= row["atype"] < 4000:
                            continue
                        if not row["is_from_me"] and row["handle"] != self.peer:
                            continue
                        guid = row["guid"]
                        if guid in directions:
                            duplicate.add(guid)
                        directions[guid] = bool(row["is_from_me"])
                    return {guid: outgoing for guid, outgoing in directions.items() if guid not in duplicate}

                proof_page = proof.render(self.peer, epoch, normal, ledger, verified_directions)
                if proof_page is not None:
                    response["transcript_proof"] = proof_page
            return response, updates

    def attachment(self, guid, token):
        """Resolve one attachment strictly inside the configured chat."""
        with closing(self.connect()) as db:
            chat, _ = self.chat(db)
            rows = self.by_guids(db, chat, [guid])
            if not rows:
                return None
            # followers() folds a sent upload's file row into its header item, so the
            # client asks with the header guid; the token stays bound to the file's row.
            nxt = db.execute(
                ROW + " AND m.ROWID > ? AND NOT " + TAPBACK_SQL + " ORDER BY m.ROWID LIMIT 1",
                (chat, rows[0]["rowid"]),
            ).fetchone()
            if nxt and nxt["is_from_me"] and nxt["has_att"]:
                rows.append(nxt)
            for row in rows:
                found = db.execute(
                    "SELECT a.ROWID AS id, a.filename AS filename, a.mime_type AS mime FROM attachment a"
                    " JOIN message_attachment_join maj ON maj.attachment_id = a.ROWID"
                    " WHERE maj.message_id = ?",
                    (row["rowid"],),
                ).fetchall()
                for a in found:
                    if hmac.compare_digest(self.token(row["guid"], a["id"]), token) and a["filename"]:
                        mime = a["mime"] or mimetypes.guess_type(a["filename"])[0] or ""
                        return a["filename"], mime
        return None
