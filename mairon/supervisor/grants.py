"""Fixture grant boundary. No production signer, clock, or identity adapter."""
import math


class Denied(ValueError):
    """A grant or budget operation is not authorized."""


def verify_grant(grant, *, verifier, authority, now, continuous):
    """Require a verifier and independently established, current authority."""
    if (continuous is not True or type(now) not in (int, float)
            or not math.isfinite(now) or authority.get("revoked")):
        raise Denied("clock continuity or authority is unavailable")
    try:
        claims = verifier(grant)
    except Exception as exc:
        raise Denied("signature verification failed") from exc
    if not isinstance(claims, dict):
        raise Denied("signature verification failed")
    fields = ("principal", "host", "work", "generation", "goal_revision",
              "policy", "resources", "operations", "limit", "expires")
    if any(k not in authority or claims.get(k) != authority[k] for k in fields):
        raise Denied("grant does not match current authority")
    expiry = claims["expires"]
    if type(expiry) not in (int, float) or not math.isfinite(expiry) or expiry <= now:
        raise Denied("grant expired")
    return claims


_SCHEMA = """
CREATE TABLE IF NOT EXISTS budgets (
    work TEXT PRIMARY KEY, total INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS allocations (
    work TEXT NOT NULL REFERENCES budgets(work), host TEXT NOT NULL,
    total INTEGER NOT NULL, PRIMARY KEY (work, host)
);
CREATE TABLE IF NOT EXISTS reservations (
    work TEXT NOT NULL, host TEXT NOT NULL, action TEXT NOT NULL,
    worst INTEGER NOT NULL, actual INTEGER,
    PRIMARY KEY (work, host, action),
    FOREIGN KEY (work, host) REFERENCES allocations(work, host)
);
"""


def _units(value):
    if type(value) is not int or not 0 <= value <= 2**53:
        raise Denied("expected nonnegative integer accounting units")
    return value


class Budget:
    def __init__(self, ledger, work, limit):
        ledger.db.executescript(_SCHEMA)
        with ledger._transaction():
            self._initialize(ledger, work, limit)

    def _initialize(self, ledger, work, limit):
        self.ledger, self.db, self.work = ledger, ledger.db, work
        self.db.execute("INSERT INTO budgets VALUES (?, ?) ON CONFLICT DO NOTHING",
                        (work, _units(limit)))
        row = self.db.execute("SELECT total FROM budgets WHERE work=?", (work,)).fetchone()
        if row[0] != limit:
            raise Denied("budget limit changed")

    def allocate(self, host, units):
        with self.ledger._transaction():
            return self._allocate(host, units)

    def _allocate(self, host, units):
        units = _units(units)
        row = self.db.execute("SELECT total FROM allocations WHERE work=? AND host=?",
                              (self.work, host)).fetchone()
        if row:
            if row[0] != units:
                raise Denied("host allocation changed")
            return False
        available = self.db.execute(
            """SELECT total-(SELECT COALESCE(SUM(total),0) FROM allocations WHERE work=?)
               FROM budgets WHERE work=?""", (self.work, self.work)).fetchone()[0]
        if units > available:
            raise Denied("global budget exceeded")
        self.db.execute("INSERT INTO allocations VALUES (?, ?, ?)", (self.work, host, units))
        return True

    def reserve(self, host, action, worst_case):
        with self.ledger._transaction():
            row = self._reservation(host, action)
            if row:
                if row[0] != worst_case:
                    raise Denied("action ID reused with different cost")
                return False
            if _units(worst_case) > self.remaining(host):
                raise Denied("host allocation exhausted")
            self.db.execute("INSERT INTO reservations VALUES (?, ?, ?, ?, NULL)",
                            (self.work, host, action, worst_case))
            return True

    def _reservation(self, host, action):
        return self.db.execute("SELECT worst, actual FROM reservations WHERE "
                               "work=? AND host=? AND action=?", (self.work, host, action)).fetchone()

    def settle(self, host, action, actual):
        with self.ledger._transaction():
            row = self._reservation(host, action)
            if not row or _units(actual) > row[0]:
                raise Denied("no matching sufficient reservation")
            if row[1] is not None:
                if row[1] != actual:
                    raise Denied("reservation already settled differently")
                return False
            self.db.execute("UPDATE reservations SET actual=? WHERE work=? AND host=? AND action=?",
                            (actual, self.work, host, action))
            return True

    def remaining(self, host):
        row = self.db.execute(
            """SELECT total-(SELECT COALESCE(SUM(COALESCE(actual,worst)),0) FROM reservations
               WHERE work=? AND host=?) FROM allocations WHERE work=? AND host=?""",
            (self.work, host, self.work, host)).fetchone()
        if row is None:
            raise Denied("host has no allocation")
        return row[0]
