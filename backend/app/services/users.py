"""Every principal CertRotate has seen. A row is upserted at each successful login (so it only knows people who
have signed in, plus stubs an administrator created from the directory view), and carries the administrative
`disabled` flag. The table is created lazily, like `sessions`. Identity is (source, lower(username))."""
import hashlib
import json
import threading
import time

from . import auth, sessions as sessions_mod, totp

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS users (
        uid TEXT PRIMARY KEY, source TEXT NOT NULL, ukey TEXT NOT NULL, username TEXT NOT NULL, display TEXT NOT NULL DEFAULT '',
        email TEXT NOT NULL DEFAULT '', dn TEXT NOT NULL DEFAULT '', roles_json TEXT NOT NULL DEFAULT '[]', groups_json TEXT NOT NULL DEFAULT '[]',
        first_seen DOUBLE PRECISION, last_login DOUBLE PRECISION, login_count INTEGER NOT NULL DEFAULT 0,
        disabled INTEGER NOT NULL DEFAULT 0, disabled_at DOUBLE PRECISION, disabled_by TEXT NOT NULL DEFAULT '', tokens_valid_after DOUBLE PRECISION)""",
    "CREATE INDEX IF NOT EXISTS users_by_name ON users(source, ukey)",
    "CREATE INDEX IF NOT EXISTS users_by_dn ON users(dn)",
]
SOURCES = ("local", "ldap", "oidc")
_lock = threading.Lock()


def of(ctx):
    s = getattr(ctx, "_users", None)
    if s is None:
        with _lock:
            s = getattr(ctx, "_users", None)
            if s is None:
                s = ctx._users = Users(ctx.repo.db)
    return s


def ukey(username):
    return str(username).strip().lower()


def make_uid(source, username):
    return hashlib.sha256(f"{source}\0{ukey(username)}".encode()).hexdigest()[:20]


def is_break_glass(settings, source, username):
    """The local administrator from LOCAL_ADMIN_USER / LOCAL_ADMIN_PASSWORD: the way back in when the directory or SSO is down."""
    return bool(settings.local_admin_password) and source == "local" and ukey(username) == ukey(settings.local_admin_user)


def top_role(roles):
    return next((r for r in auth.ORDER if r in (roles or [])), "viewer")


class Users:
    def __init__(self, db):
        self.db = db
        for stmt in SCHEMA + sessions_mod.SCHEMA:   # revoking sessions must work before anyone has signed in on this replica
            try:
                db.run(stmt)
            except Exception:  # replicas starting together can race on CREATE
                db.run(stmt)
        self._add_column("tokens_valid_after", "DOUBLE PRECISION")   # tables created by 0.6.0 lack it

    def _add_column(self, name, ddl):
        try:
            if self.db.dialect == "postgres":
                self.db.run(f"ALTER TABLE users ADD COLUMN IF NOT EXISTS {name} {ddl}")  # noqa: S608 - constants
            elif name not in {r["name"] for r in self.db.all("PRAGMA table_info(users)")}:
                self.db.run(f"ALTER TABLE users ADD COLUMN {name} {ddl}")
        except Exception:   # a replica starting at the same moment added it first
            if name not in self.columns():
                raise

    def columns(self):
        if self.db.dialect == "postgres":
            return {r["column_name"] for r in self.db.all("SELECT column_name FROM information_schema.columns WHERE table_name='users' AND table_schema=current_schema()")}
        return {r["name"] for r in self.db.all("PRAGMA table_info(users)")}

    # ---- writes -------------------------------------------------------------------------------------------------
    def record_login(self, p, email="", dn=""):
        now = time.time()
        email, dn = (email or getattr(p, "email", "") or "")[:200], (dn or getattr(p, "dn", "") or "")[:500]
        self.db.run(
            "INSERT INTO users(uid,source,ukey,username,display,email,dn,roles_json,groups_json,first_seen,last_login,login_count) VALUES(?,?,?,?,?,?,?,?,?,?,?,1) "
            "ON CONFLICT(uid) DO UPDATE SET display=excluded.display, email=CASE WHEN excluded.email<>'' THEN excluded.email ELSE users.email END, "
            "dn=CASE WHEN excluded.dn<>'' THEN excluded.dn ELSE users.dn END, roles_json=excluded.roles_json, groups_json=excluded.groups_json, "
            "first_seen=COALESCE(users.first_seen, excluded.first_seen), last_login=excluded.last_login, login_count=users.login_count+1",
            (make_uid(p.source, p.username), p.source, ukey(p.username), p.username[:128], (p.display or p.username)[:200], email, dn,
             json.dumps(list(p.roles)), json.dumps([str(g) for g in (p.groups or [])][:300]), now, now))

    def stub(self, source, username, display="", email="", dn=""):
        """A directory user nobody has seen sign in yet (so that they can be disabled in advance)."""
        uid = make_uid(source, username)
        self.db.run("INSERT INTO users(uid,source,ukey,username,display,email,dn) VALUES(?,?,?,?,?,?,?) ON CONFLICT(uid) DO NOTHING",
                    (uid, source, ukey(username), username[:128], (display or username)[:200], email[:200], dn[:500]))
        return self.get(uid)

    def set_disabled(self, row, flag, by):
        """Flag the row and every row sharing its directory DN (the same person typing `ayse` and `ayse@corp`). Returns the affected rows."""
        now = time.time()
        rows = [row]
        if row["dn"]:
            rows = self.db.all("SELECT * FROM users WHERE lower(dn)=?", (row["dn"].lower(),)) or [row]
        for r in rows:
            self.db.run("UPDATE users SET disabled=?, disabled_at=?, disabled_by=? WHERE uid=?", (1 if flag else 0, now if flag else None, by if flag else "", r["uid"]))
        return rows

    def stamp_tokens(self, source, username, now=None):
        """Every JWT without a server-side session (`sid`) issued up to now stops working for this user. Creates a stub row
        for a principal the table has not seen (a legacy token can belong to someone who never signed in here)."""
        now = now or time.time()
        n = self.db.run("UPDATE users SET tokens_valid_after=? WHERE uid=?", (now, make_uid(source, username))).rowcount
        if not n:
            self.stub(source, username)
            self.db.run("UPDATE users SET tokens_valid_after=? WHERE uid=?", (now, make_uid(source, username)))

    def tokens_valid_after(self, source, username):
        row = self.db.one("SELECT tokens_valid_after AS t FROM users WHERE uid=?", (make_uid(source, username),))
        return float(row["t"]) if row and row["t"] is not None else 0.0

    def row_roles(self, source, username):
        """Roles the users table currently holds for a principal, or None when the table does not know them."""
        row = self.db.one("SELECT roles_json FROM users WHERE uid=?", (make_uid(source, username),))
        return None if row is None else json.loads(row["roles_json"] or "[]")

    def revoke_sessions(self, rows):
        n, now = 0, time.time()
        for r in rows:
            self.stamp_tokens(r["source"], r["username"], now)
            n += self.db.run("UPDATE sessions SET revoked_at=? WHERE lower(username)=? AND source=? AND revoked_at IS NULL AND expires_at>?", (now, r["ukey"], r["source"], now)).rowcount
        return n

    # ---- reads --------------------------------------------------------------------------------------------------
    def get(self, uid):
        return self.db.one("SELECT * FROM users WHERE uid=?", (uid,))

    def find(self, source, username):
        return self.db.one("SELECT * FROM users WHERE uid=?", (make_uid(source, username),))

    def all(self):
        return self.db.all("SELECT * FROM users")

    def is_disabled(self, source, username, dn=""):
        k = ukey(username)
        row = self.db.one("SELECT 1 AS x FROM users WHERE disabled=1 AND ((source=? AND ukey=?) OR (dn<>'' AND (lower(dn)=? OR dn IN (SELECT dn FROM users WHERE source=? AND ukey=?)))) LIMIT 1",
                          (source, k, (dn or "").lower() or None, source, k))  # NULL never equals a DN (PostgreSQL text cannot hold a NUL sentinel)
        return row is not None

    def active_sessions(self):
        try:
            rows = self.db.all("SELECT lower(username) AS u, source, COUNT(*) AS n FROM sessions WHERE revoked_at IS NULL AND expires_at>? GROUP BY lower(username), source", (time.time(),))
        except Exception:
            return {}
        return {(r["source"], r["u"]): r["n"] for r in rows}


def enabled_admin_exists(ctx, excluding_uid):
    if ctx.settings.local_admin_password and excluding_uid != make_uid("local", ctx.settings.local_admin_user):
        return True
    return any(r["uid"] != excluding_uid and not r["disabled"] and "admin" in json.loads(r["roles_json"]) for r in of(ctx).all())


def view(row, sessions=None, tokens=None, repo=None, settings=None):
    roles = json.loads(row["roles_json"] or "[]")
    src = row["source"]
    out = {"uid": row["uid"], "username": row["username"], "display": row["display"] or row["username"], "email": row["email"], "source": src, "roles": roles, "role": top_role(roles) if roles else "",
           "groups_count": len(json.loads(row["groups_json"] or "[]")), "first_seen": row["first_seen"], "last_login": row["last_login"], "login_count": row["login_count"],
           "disabled": bool(row["disabled"]), "disabled_at": row["disabled_at"], "disabled_by": row["disabled_by"],
           "sessions": (sessions or {}).get((src, row["ukey"]), 0), "tokens": (tokens or {}).get((src, row["ukey"]), 0),
           "break_glass": bool(settings and is_break_glass(settings, src, row["username"]))}
    out["totp"] = totp.TotpStore(repo).enabled(src, row["username"]) if repo is not None and src in totp.SOURCES else None
    return out


def break_glass_row(settings):
    u = settings.local_admin_user
    return {"uid": make_uid("local", u), "source": "local", "ukey": ukey(u), "username": u, "display": u, "email": "", "dn": "", "roles_json": '["admin"]', "groups_json": "[]",
            "first_seen": None, "last_login": None, "login_count": 0, "disabled": 0, "disabled_at": None, "disabled_by": ""}


def listing(ctx, tokens_by_owner, query):
    """Filtered, sorted page of every known principal. `query`: q, source, role, status, sort, dir, page, size."""
    store = of(ctx)
    rows = store.all()
    if ctx.settings.local_admin_password and not any(r["uid"] == make_uid("local", ctx.settings.local_admin_user) for r in rows):
        rows.append(break_glass_row(ctx.settings))
    sess = store.active_sessions()
    items = [view(r, sess, tokens_by_owner, None, ctx.settings) for r in rows]
    q = (query.get("q") or "").strip().lower()
    if q:
        by_uid = {r["uid"]: r for r in rows}
        items = [i for i in items if q in i["username"].lower() or q in i["display"].lower() or q in i["email"].lower() or any(q in g.lower() for g in json.loads(by_uid[i["uid"]]["groups_json"] or "[]"))]
    if query.get("source"):
        items = [i for i in items if i["source"] == query["source"]]
    if query.get("role"):
        items = [i for i in items if i["role"] == query["role"]]
    st = query.get("status")
    if st == "disabled":
        items = [i for i in items if i["disabled"]]
    elif st == "active":
        items = [i for i in items if not i["disabled"]]
    elif st == "never":
        items = [i for i in items if i["login_count"] == 0]
    elif st == "online":
        items = [i for i in items if i["sessions"] > 0]
    key = query.get("sort") if query.get("sort") in ("username", "display", "source", "role", "last_login", "login_count", "sessions", "first_seen") else "username"
    rank = {r: n for n, r in enumerate(reversed(auth.ORDER), 1)}

    def k(i):
        v = rank.get(i["role"], 0) if key == "role" else i[key]
        if isinstance(v, str):
            v = v.lower()
        return (v is None, v if v is not None else 0)
    present = [i for i in items if k(i)[0] is False]
    absent = [i for i in items if k(i)[0] is True]
    present.sort(key=k, reverse=query.get("dir") == "desc")
    items = present + absent
    size = max(1, min(200, int(query.get("size") or 50)))
    pages = max(1, -(-len(items) // size))
    page = min(max(1, int(query.get("page") or 1)), pages)
    chunk = items[(page - 1) * size: page * size]
    for i in chunk:
        i["totp"] = totp.TotpStore(ctx.repo).enabled(i["source"], i["username"]) if i["source"] in totp.SOURCES else None
    return {"items": chunk, "total": len(items), "page": page, "pages": pages, "size": size}


# ---- effective permissions ------------------------------------------------------------------------------------------
def _oidc_norm(g):
    return str(g).strip().lower().lstrip("/")


def _via_ldap(groups, patterns):
    return [g for g in groups if patterns and auth._matches(g, patterns)]


def _via_oidc(groups, patterns):
    want = {_oidc_norm(x) for x in patterns}
    return [g for g in groups if want & {_oidc_norm(g), _oidc_norm(g).rsplit("/", 1)[-1]}]


def explain_for(ctx, source, username, groups, roles, seen=True, disabled=False, uid=""):
    """Which roles a person holds, which of their groups granted each one, and which group patterns are configured."""
    from . import oidc
    cfg, via_fn, now_fn = {}, None, None
    if source == "ldap":
        cfg, via_fn, now_fn = ctx.ldap_cfg(), _via_ldap, auth.roles_for
    elif source == "oidc":
        cfg, via_fn, now_fn = oidc.load(ctx.repo), _via_oidc, oidc.roles_for
    bg = is_break_glass(ctx.settings, source, username)
    configured = bool(cfg) and any(cfg.get(f"{r}_groups") for r in auth.ORDER)
    basis = "break_glass" if bg else ("local" if source == "local" else ("mapping" if configured else "default"))
    details = []
    for r in auth.ORDER:
        pats = list(cfg.get(f"{r}_groups") or []) if cfg else []
        details.append({"role": r, "granted": r in roles, "caps": sorted(auth.CAPS[r]), "patterns": pats, "via": via_fn(groups, pats) if via_fn else []})
    caps = sorted({c for r in roles for c in auth.CAPS.get(r, ())})
    now_roles = now_fn(groups, cfg) if now_fn else roles
    return {"uid": uid, "username": username, "source": source, "basis": basis, "roles": roles, "role": top_role(roles) if roles else "", "caps": caps, "groups": groups,
            "role_details": details, "roles_now": now_roles, "stale": seen and sorted(now_roles) != sorted(roles), "disabled": bool(disabled)}


def explain(ctx, row):
    return explain_for(ctx, row["source"], row["username"], json.loads(row["groups_json"] or "[]"), json.loads(row["roles_json"] or "[]"), row["login_count"] > 0, row["disabled"], row["uid"])
