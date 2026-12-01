"""Server-side sessions. The JWT carries a `sid`; the row here decides whether it is still valid, so a
session can be listed, revoked, expired by idle time and signed out everywhere. Tokens without `sid`
(issued before the upgrade, or by tests) keep working until their own expiry, unless the user's `tokens_valid_after`
stamp (users table; set by "sign out everywhere", disabling, directory resync) is newer than the token's `iat`, or the
security setting `reject_legacy_tokens` is on."""
import secrets
import threading
import time

TOUCH_EVERY = 30  # seconds between last_seen writes
SCHEMA = [
    """CREATE TABLE IF NOT EXISTS sessions (
        sid TEXT PRIMARY KEY, username TEXT NOT NULL, source TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL,
        last_seen DOUBLE PRECISION NOT NULL, expires_at DOUBLE PRECISION NOT NULL, revoked_at DOUBLE PRECISION,
        ip TEXT, agent TEXT, mfa INTEGER NOT NULL DEFAULT 0)""",
    "CREATE INDEX IF NOT EXISTS sessions_by_user ON sessions(username, source)",
]
_lock = threading.Lock()


def of(ctx):
    s = getattr(ctx, "_sessions", None)
    if s is None:
        with _lock:
            s = getattr(ctx, "_sessions", None)
            if s is None:
                s = ctx._sessions = Sessions(ctx.repo.db)
    return s


def describe_agent(ua):
    ua = ua or ""
    browser = next((n for k, n in (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"), ("Safari/", "Safari"), ("curl/", "curl"), ("python", "Python"), ("Playwright", "Playwright")) if k.lower() in ua.lower()), "")
    system = next((n for k, n in (("Android", "Android"), ("iPhone", "iOS"), ("iPad", "iOS"), ("Windows", "Windows"), ("Mac OS X", "macOS"), ("Linux", "Linux")) if k in ua), "")
    return " / ".join(x for x in (browser, system) if x) or (ua[:60] if ua else "")


class Sessions:
    def __init__(self, db):
        self.db = db
        for stmt in SCHEMA:
            try:
                db.run(stmt)
            except Exception:  # replicas starting together can race on CREATE; the second one finds the table
                db.run(stmt)

    def create(self, username, source, ttl, ip="", agent="", mfa=False):
        sid = secrets.token_urlsafe(24)
        now = time.time()
        self.db.run("INSERT INTO sessions(sid,username,source,created_at,last_seen,expires_at,ip,agent,mfa) VALUES(?,?,?,?,?,?,?,?,?)",
                    (sid, username, source, now, now, now + ttl, (ip or "")[:64], (agent or "")[:300], 1 if mfa else 0))
        self.db.run("DELETE FROM sessions WHERE expires_at < ? OR (revoked_at IS NOT NULL AND revoked_at < ?)", (now - 86400, now - 86400))
        return sid

    def check(self, sid, idle_seconds=0):
        """The live session row, or None when unknown / revoked / expired / idle too long. Touches last_seen."""
        row = self.db.one("SELECT * FROM sessions WHERE sid=?", (sid,))
        now = time.time()
        if not row or row["revoked_at"] is not None or row["expires_at"] <= now:
            return None
        if idle_seconds and now - row["last_seen"] > idle_seconds:
            self.revoke(sid)
            return None
        if now - row["last_seen"] > TOUCH_EVERY:
            self.db.run("UPDATE sessions SET last_seen=? WHERE sid=?", (now, sid))
            row["last_seen"] = now
        return row

    def _live(self):
        return "revoked_at IS NULL AND expires_at > ?"

    def list_user(self, username, source=None):
        q, args = f"SELECT * FROM sessions WHERE username=? AND {self._live()}", [username, time.time()]  # noqa: S608 - _live() is a constant fragment
        if source:
            q, args = q + " AND source=?", args + [source]
        return self.db.all(q + " ORDER BY last_seen DESC", tuple(args))

    def list_all(self, limit=500):
        return self.db.all(f"SELECT * FROM sessions WHERE {self._live()} ORDER BY last_seen DESC LIMIT {int(limit)}", (time.time(),))  # noqa: S608 - _live() is a constant fragment

    def revoke(self, sid, username=None):
        q, args = f"UPDATE sessions SET revoked_at=? WHERE sid=? AND {self._live()}", [time.time(), sid, time.time()]  # noqa: S608 - _live() is a constant fragment
        if username is not None:
            q, args = q + " AND username=?", args + [username]
        return self.db.run(q, tuple(args)).rowcount

    def revoke_user(self, username, source=None, except_sid=None):
        q, args = f"UPDATE sessions SET revoked_at=? WHERE username=? AND {self._live()}", [time.time(), username, time.time()]  # noqa: S608 - _live() is a constant fragment
        if source:
            q, args = q + " AND source=?", args + [source]
        if except_sid:
            q, args = q + " AND sid<>?", args + [except_sid]
        return self.db.run(q, tuple(args)).rowcount


def public(row, current_sid=""):
    return {"sid": row["sid"], "username": row["username"], "source": row["source"], "created_at": row["created_at"], "last_seen": row["last_seen"], "expires_at": row["expires_at"],
            "ip": row["ip"], "client": describe_agent(row["agent"]), "mfa": bool(row["mfa"]), "current": row["sid"] == current_sid}


SECURITY_DEFAULTS = {"idle_timeout_minutes": 0, "totp_enforce_admin": False, "reject_legacy_tokens": False}


def security_cfg(repo):
    return {**SECURITY_DEFAULTS, **(repo.kv_get("security", {}) or {})}
