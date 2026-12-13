"""Fixture review records only: no PR mutation or merge operation."""
import json
import math
import re
import secrets

from supervisor.grants import Denied

_ACTIONS = {"approve", "request_changes"}
_FIELDS = ("repo", "pr", "head", "base_policy", "revision")


class Decisions:
    def __init__(self, ledger, current, allowed, clock):
        self.ledger, self.current, self.allowed, self.clock = ledger, current, allowed, clock
        ledger.db.executescript("""
        CREATE TABLE IF NOT EXISTS review_offers (
            nonce TEXT PRIMARY KEY, actor TEXT NOT NULL, card TEXT NOT NULL,
            action TEXT NOT NULL, expiry REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS review_decisions (
            nonce TEXT PRIMARY KEY REFERENCES review_offers(nonce),
            payload TEXT NOT NULL
        );
        """)

    def _fresh(self, actor, card, action):
        if (not isinstance(actor, str) or not actor or action not in _ACTIONS
                or not all(field in card for field in _FIELDS)
                or not isinstance(card["head"], str) or not re.fullmatch("[a-f0-9]{40}", card["head"])
                or self.allowed(actor, dict(card)) is not True):
            raise Denied("review action is not permitted")
        claims = {key: card[key] for key in _FIELDS}
        authoritative = self.current(claims["repo"], claims["pr"])
        if not isinstance(authoritative, dict) or any(authoritative.get(k) != v for k, v in claims.items()):
            raise Denied("stale review card; refresh before deciding")
        now = self.clock()
        if type(now) not in (int, float) or not math.isfinite(now):
            raise Denied("review clock unavailable")
        return claims, now

    def offer(self, actor, card, action, expiry):
        with self.ledger._transaction():
            claims, now = self._fresh(actor, card, action)
            if type(expiry) not in (int, float) or not math.isfinite(expiry) or not now < expiry:
                raise Denied("review offer already expired")
            nonce = secrets.token_urlsafe(32)
            self.ledger.db.execute(
                "INSERT INTO review_offers(nonce,actor,card,action,expiry) VALUES (?,?,?,?,?)",
                (nonce, actor, json.dumps(claims), action, expiry))
            return nonce

    def record(self, actor, card, action, nonce):
        with self.ledger._transaction():
            claims, now = self._fresh(actor, card, action)
            used = self.ledger.db.execute(
                """UPDATE review_offers SET used=1
                WHERE nonce=? AND actor=? AND card=? AND action=? AND expiry>? AND used=0""",
                (nonce, actor, json.dumps(claims), action, now)).rowcount
            if used != 1:
                raise Denied("review offer expired, replayed or mismatched")
            result = {"status": "review_recorded", "actor": actor, "action": action} | claims
            self.ledger.db.execute("INSERT INTO review_decisions VALUES (?,?)",
                                   (nonce, json.dumps(result)))
            return result
