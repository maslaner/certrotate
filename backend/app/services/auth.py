import hmac
import threading
import time
from dataclasses import dataclass, field

import jwt

from ..infra import ldap as directory

CAPS = {"viewer": {"read"}, "operator": {"read", "operate"}, "approver": {"read", "approve"}, "admin": {"read", "operate", "approve", "admin"}}
ORDER = ["admin", "approver", "operator", "viewer"]


class AuthError(Exception):
    pass


@dataclass
class Principal:
    username: str
    display: str
    roles: list = field(default_factory=lambda: ["viewer"])
    source: str = "ldap"
    groups: list = field(default_factory=list)
    sid: str = ""
    email: str = ""
    dn: str = ""
    via_token: str = ""   # id of the API token this request authenticated with ("" for sessions)
    iat: int = 0          # issue time of the session JWT (0 when unknown)

    @property
    def role(self):
        return next((r for r in ORDER if r in self.roles), "viewer")

    def can(self, cap):
        return any(cap in CAPS.get(r, ()) for r in self.roles)


def _matches(group_dn, configured):
    gl = group_dn.lower()
    for c in configured:
        cl = c.lower()
        if "=" in cl:
            if gl == cl:
                return True
        else:
            first = gl.split(",")[0]
            if first.startswith("cn=") and first[3:] == cl:
                return True
    return False


def roles_for(groups, cfg):
    mapping = {"admin": cfg.get("admin_groups", []), "approver": cfg.get("approver_groups", []), "operator": cfg.get("operator_groups", []), "viewer": cfg.get("viewer_groups", [])}
    found = [r for r, gs in mapping.items() if gs and any(_matches(g, gs) for g in groups)]
    if found:
        return found
    if not any(mapping.values()):
        return ["viewer"]
    return []


def ldap_login(cfg, username, password, factory=directory.default_factory):
    try:
        info = directory.lookup_and_bind(cfg, username, password, factory)
    except directory.DirectoryError as e:
        raise AuthError(str(e))
    roles = roles_for(info["groups"], cfg)
    if not roles:
        raise AuthError("user is not a member of an allowed group")
    return Principal(username=username, display=info["display"], roles=roles, groups=info["groups"], source="ldap", email=info.get("mail", ""), dn=info.get("dn", ""))


def local_login(settings, username, password):
    if not settings.local_admin_password:
        raise AuthError("local login is not configured")
    ok_user = hmac.compare_digest(username.encode(), settings.local_admin_user.encode())
    ok_pass = hmac.compare_digest(password.encode(), settings.local_admin_password.encode())
    if not (ok_user and ok_pass):
        raise AuthError("invalid credentials")
    return Principal(username=username, display=username, roles=["admin"], source="local")


def issue_token(settings, p, sid=None):
    now = int(time.time())
    claims = {"sub": p.username, "name": p.display, "roles": p.roles, "src": p.source, "iat": now, "exp": now + settings.jwt_ttl_seconds}
    if sid:
        claims["sid"] = sid
    return jwt.encode(claims, settings.jwt_secret, algorithm="HS256")


def read_token(settings, token):
    try:
        c = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise AuthError("invalid or expired session")
    if c.get("use") or not c.get("sub"):  # purpose tokens (MFA challenge, OIDC state) are never sessions
        raise AuthError("invalid or expired session")
    return Principal(username=c["sub"], display=c.get("name", c["sub"]), roles=c.get("roles") or ["viewer"], source=c.get("src", "ldap"), sid=c.get("sid", ""), iat=int(c.get("iat") or 0))


class Throttle:
    """Sliding-window failure counter. Keys with a prefix get their own ceiling so a
    password spray against one account, or from one address, is stopped even when
    the (ip, user) pair keeps changing.

    With a shared database (PostgreSQL) failures are also persisted in `login_failures`, so the
    limits hold across replicas. SQLite keeps them in memory only. If the database is
    unreachable the in-memory counters still apply (fail closed per replica, never open)."""
    LIMITS = {"user|": 10, "ip|": 30, "tok|": 20}

    def __init__(self, limit=5, window=300, db=None):
        self.limit, self.window = limit, window
        self.hits = {}
        self.lock = threading.Lock()
        self.db = db if db is not None and getattr(db, "shared", False) else None

    def _recent(self, key):
        now = time.time()
        local = [t for t in self.hits.get(key, []) if now - t < self.window]
        self.hits[key] = local
        if not self.db:
            return local
        try:
            rows = self.db.all("SELECT at FROM login_failures WHERE key=? AND at>? ORDER BY at", (key, now - self.window))
            shared = [float(r["at"]) for r in rows]
        except Exception:
            return local  # database unreachable: this replica's own counters still apply
        self.hits[key] = shared  # the database is the truth while it answers (a reset on another replica must win)
        return shared

    def _limit(self, key):
        return next((v for k, v in self.LIMITS.items() if key.startswith(k)), self.limit)

    def blocked(self, key):
        with self.lock:
            return len(self._recent(key)) >= self._limit(key)

    def retry_after(self, key):
        """Seconds until the oldest counted failure expires, 0 when not blocked."""
        with self.lock:
            hits = self._recent(key)
            if len(hits) < self._limit(key):
                return 0
            return max(1, int(self.window - (time.time() - hits[0])))

    def fail(self, key):
        with self.lock:
            now = time.time()
            self._recent(key)
            self.hits[key].append(now)
            if self.db:
                try:
                    self.db.run("INSERT INTO login_failures(key,at) VALUES(?,?)", (key, now))
                    self.db.run("DELETE FROM login_failures WHERE at<?", (now - self.window,))
                except Exception:
                    pass

    def reset(self, key):
        with self.lock:
            self.hits.pop(key, None)
            if self.db:
                try:
                    self.db.run("DELETE FROM login_failures WHERE key=?", (key,))
                except Exception:
                    pass
