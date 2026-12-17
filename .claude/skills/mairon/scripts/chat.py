"""Send once via Mairon Chat. Read receipts and later replies without resending."""
import argparse
import http.client
import json
from pathlib import Path
import runpy
import sqlite3
import sys
import uuid
from contextlib import closing

STATE = Path.home() / ".local/share/mairon/chat"
DB = Path.home() / "Library/Messages/chat.db"
PORT = 18796


def receipts(identifier, relay_dir):
    # The relay caches the first answer, which may only acknowledge the task.
    peer = (STATE / "peer").read_text().strip()
    decoder = runpy.run_path(str(relay_dir / "mairon_thread.py"))
    prefix = "MAIRON " + identifier
    # A relay without Track support leaves the reply whole.
    extract = decoder.get("extract_track") or (lambda text: (text, None))
    delivered, replies, track = False, [], None
    with closing(sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("""
            SELECT m.is_from_me, m.is_delivered, m.text, m.attributedBody
            FROM chat c JOIN chat_message_join j ON c.rowid=j.chat_id
            JOIN message m ON j.message_id=m.rowid LEFT JOIN handle h ON h.rowid=m.handle_id
            WHERE c.chat_identifier=? AND c.style=45 AND m.service='iMessage'
            AND (m.is_from_me=1 OR h.id=?)
            AND (instr(m.text, 'MAIRON')>0 OR instr(m.attributedBody, CAST('MAIRON' AS BLOB))>0)
            ORDER BY m.rowid""", (peer, peer))
        for mine, confirmed, text, body in rows:
            text = (text or decoder["decode_attributed_body"](body) or "").strip()
            if mine:
                if text.startswith(prefix + "\n") and confirmed:
                    delivered = True
            else:
                match = decoder["REPLY"].match(text)
                if match and match[1].lower() == identifier and match[2].strip():
                    reply, found = extract(match[2].strip())
                    replies.append(reply)
                    track = found or track
    return delivered, replies, track


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("op", choices=["send", "status"])
    parser.add_argument("id", type=uuid.UUID)
    parser.add_argument("--wait", action="store_true", help="long poll status once")
    parser.add_argument("--relay-dir", type=Path, default=STATE,
                        help="trusted Mairon scripts directory for reading Messages")
    args = parser.parse_args()
    identifier = str(args.id)
    body = dict(op=args.op, id=identifier, lane="instinct")
    if args.op == "send":
        body["text"] = sys.stdin.read()
        # Authority: /mairon <request> (bd-ugj6) requires a message. Only status polls.
        if not body["text"].strip() or args.wait:
            parser.error("send requires message text on stdin and no --wait")
    elif args.wait:
        body["wait_ms"] = 10000
    report = dict(id=identifier, lane=body["lane"], delivery="unverified")
    try:
        try:
            token = (STATE / "bearer").read_text().strip()
        except OSError:
            report["error"] = "Mairon pairing unavailable"
            return 1
        with closing(http.client.HTTPConnection("127.0.0.1", PORT, timeout=60)) as client:
            client.request("POST", "/v1/chat", json.dumps(body),
                           {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
            response = client.getresponse()
            turn = json.loads(response.read())
        if response.status != 200:
            report.update(http=response.status, error=turn.get("error", "relay error"))
            if turn.get("not_sent") is True:
                report["dispatch"] = "not sent"
            return 1
        # Authority: bd-ugj6 requires delivery and replies correlated to this request.
        if (turn.get("id") != identifier or turn.get("lane") != body["lane"]
                or turn.get("state") not in ("pending", "uncertain", "replied")
                or (args.op == "send" and turn.get("text") != body["text"])):
            report["error"] = "Unexpected relay receipt"
            return 1
        report["state"] = turn["state"]
        report["replies"] = [turn["reply"]] if turn.get("reply") else []
        if isinstance(turn.get("track"), str):
            report["track"] = turn["track"]
        try:
            delivered, replies, track = receipts(identifier, args.relay_dir)
            if delivered:
                report["delivery"] = "confirmed"
            if replies:
                report["replies"] = replies
            if track:
                report["track"] = track
        except (ImportError, OSError, sqlite3.Error):
            report["history"] = "unavailable, relay only"
        if report["replies"] and report["delivery"] == "unverified":
            report["delivery"] = "evidenced by reply"
        return int(turn["state"] == "uncertain" and not report["replies"])
    except (OSError, ValueError, http.client.HTTPException, AttributeError) as exc:
        report["error"] = type(exc).__name__
        return 1
    finally:
        print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    sys.exit(main())
