"""Personal access tokens for automation: `Authorization: Bearer crt_<id>_<secret>`.
Only a salted SHA-256 of the secret is stored (the secret has 256 bits of entropy, so a fast hash is sufficient and keeps
every API call cheap). The plaintext is returned once, at creation. A token never grants more than its owner holds *now*:
the owner's current roles are re-read on every use."""
import hashlib
import hmac
import ipaddress
import json
import secrets
import threading
import time

from . import auth, users

PREFIX = "crt_"
MAX_DAYS = 365
MAX_ACTIVE = 25
MAX_CIDRS = 20
TOUCH_EVERY = 30
SCHEMA = [
    """CREATE TABLE IF NOT EXISTS api_tokens (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, owner_source TEXT NOT NULL, owner TEXT NOT NULL, owner_key TEXT NOT NULL, role TEXT NOT NULL,
        salt TEXT NOT NULL, hash TEXT NOT NULL, cidrs TEXT NOT NULL DEFAULT '[]', created_at DOUBLE PRECISION NOT NULL, expires_at DOUBLE PRECISION NOT NULL,
        revoked_at DOUBLE PRECISION, revoked_by TEXT NOT NULL DEFAULT '', last_used_at DOUBLE PRECISION, last_used_ip TEXT NOT NULL DEFAULT '', use_count INTEGER NOT NULL DEFAULT 0)""",
    "CREATE INDEX IF NOT EXISTS api_tokens_by_owner ON api_tokens(owner_source, owner_key)",
]
_lock = threading.Lock()


class TokenError(Exception):
    def __init__(self, status, code, detail):
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


def of(ctx):
    s = getattr(ctx, "_tokens", None)
    if s is None:
        with _lock:
            s = getattr(ctx, "_tokens", None)
            if s is None:
                s = ctx._tokens = Tokens(ctx.repo.db)
    return s


def looks_like_token(value):
    return value.startswith(PREFIX)


def _digest(salt, secret):
    return hashlib.sha256(bytes.fromhex(salt) + secret.encode()).hexdigest()


def parse_cidrs(values):
    out = []
    for v in values or []:
        v = str(v).strip()
        if not v:
            continue
        try:
            out.append(str(ipaddress.ip_network(v, strict=False)))
        except ValueError:
            raise ValueError(v)
    if len(out) > MAX_CIDRS:
        raise ValueError("too many")
    return out


def ip_allowed(cidrs, ip):
    if not cidrs:
        return True
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in ipaddress.ip_network(c) for c in cidrs)


def caps_of(roles):
    return {c for r in roles for c in auth.CAPS.get(r, ())}


def status_of(row, now=None):
    now = now or time.time()
    if row["revoked_at"] is not None:
        return "revoked"
    return "expired" if row["expires_at"] <= now else "active"


def public(row):
    return {"id": row["id"], "name": row["name"], "owner": row["owner"], "owner_source": row["owner_source"], "role": row["role"], "allowed_cidrs": json.loads(row["cidrs"] or "[]"),
            "created_at": row["created_at"], "expires_at": row["expires_at"], "revoked_at": row["revoked_at"], "revoked_by": row["revoked_by"], "last_used_at": row["last_used_at"],
            "last_used_ip": row["last_used_ip"], "status": status_of(row), "hint": PREFIX + row["id"] + "_..."}


class Tokens:
    def __init__(self, db):
        self.db = db
        for stmt in SCHEMA:
            try:
                db.run(stmt)
            except Exception:
                db.run(stmt)

    def create(self, owner, name, role, days, cidrs):
        now = time.time()
        tid, secret, salt = secrets.token_hex(5), secrets.token_urlsafe(32), secrets.token_hex(16)
        self.db.run("INSERT INTO api_tokens(id,name,owner_source,owner,owner_key,role,salt,hash,cidrs,created_at,expires_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (tid, name, owner.source, owner.username, users.ukey(owner.username), role, salt, _digest(salt, secret), json.dumps(cidrs), now, now + days * 86400))
        return self.get(tid), f"{PREFIX}{tid}_{secret}"

    def get(self, tid):
        return self.db.one("SELECT * FROM api_tokens WHERE id=?", (tid,))

    def active_count(self, owner_source, owner):
        return self.db.one("SELECT COUNT(*) AS n FROM api_tokens WHERE owner_source=? AND owner_key=? AND revoked_at IS NULL AND expires_at>?", (owner_source, users.ukey(owner), time.time()))["n"]

    def list_owner(self, owner_source, owner):
        return self.db.all("SELECT * FROM api_tokens WHERE owner_source=? AND owner_key=? ORDER BY created_at DESC", (owner_source, users.ukey(owner)))

    def list_all(self):
        return self.db.all("SELECT * FROM api_tokens ORDER BY created_at DESC LIMIT 2000")

    def counts_by_owner(self):
        rows = self.db.all("SELECT owner_source, owner_key, COUNT(*) AS n FROM api_tokens WHERE revoked_at IS NULL AND expires_at>? GROUP BY owner_source, owner_key", (time.time(),))
        return {(r["owner_source"], r["owner_key"]): r["n"] for r in rows}

    def revoke(self, tid, by):
        return self.db.run("UPDATE api_tokens SET revoked_at=?, revoked_by=? WHERE id=? AND revoked_at IS NULL", (time.time(), by, tid)).rowcount

    def revoke_owner(self, owner_source, owner, by):
        return self.db.run("UPDATE api_tokens SET revoked_at=?, revoked_by=? WHERE owner_source=? AND owner_key=? AND revoked_at IS NULL", (time.time(), by, owner_source, users.ukey(owner))).rowcount

    def authenticate(self, ctx, plaintext, ip):
        """The token row and the Principal it acts as, or TokenError. The secret is checked first, so expiry / revocation / address
        details are only revealed to someone who holds a genuine token."""
        parts = plaintext.split("_", 2)
        row = self.get(parts[1]) if len(parts) == 3 and parts[0] == "crt" and 0 < len(parts[1]) <= 20 else None
        given = parts[2] if len(parts) == 3 else ""
        ok = hmac.compare_digest(_digest(row["salt"], given) if row else _digest("00" * 16, given), row["hash"] if row else "0" * 64) and row is not None
        if not ok:
            raise TokenError(401, "auth.token_invalid", "invalid token")
        now = time.time()
        if row["revoked_at"] is not None:
            raise TokenError(401, "auth.token_revoked", "this token was revoked")
        if row["expires_at"] <= now:
            raise TokenError(401, "auth.token_expired", "this token has expired")
        cidrs = json.loads(row["cidrs"] or "[]")
        if not ip_allowed(cidrs, ip):
            raise TokenError(403, "auth.token_ip_denied", "this token may not be used from this address")
        store = users.of(ctx)
        urow = store.find(row["owner_source"], row["owner"])
        if urow is None and users.is_break_glass(ctx.settings, row["owner_source"], row["owner"]):
            urow = users.break_glass_row(ctx.settings)
        if urow is None or store.is_disabled(row["owner_source"], row["owner"], urow["dn"]) and not users.is_break_glass(ctx.settings, row["owner_source"], row["owner"]):
            raise TokenError(403, "auth.token_owner_denied", "the owner of this token is disabled or unknown")
        owner_roles = json.loads(urow["roles_json"] or "[]")
        if not caps_of([row["role"]]) <= caps_of(owner_roles):
            raise TokenError(403, "auth.token_owner_denied", "the owner no longer holds the role of this token")
        if row["last_used_at"] is None or now - row["last_used_at"] > TOUCH_EVERY or row["last_used_ip"] != ip[:64]:
            self.db.run("UPDATE api_tokens SET last_used_at=?, last_used_ip=? WHERE id=?", (now, ip[:64], row["id"]))
        p = auth.Principal(username=urow["username"], display=urow["display"] or urow["username"], roles=[row["role"]], source=row["owner_source"], groups=[], via_token=row["id"])
        return row, p
