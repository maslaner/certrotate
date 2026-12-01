"""Users section (administrators only) and personal API tokens."""
import json

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from .errors import ApiError
from ..infra import ldap as directory
from ..services import auth, directory_sync, tokens, totp, users
from . import deps

router = APIRouter(prefix="/api", tags=["users"])


def _row(ctx, uid):
    row = users.of(ctx).get(uid)
    if row is None:
        # the local break-glass administrator exists before the first login
        bg = users.break_glass_row(ctx.settings) if ctx.settings.local_admin_password else None
        if bg and bg["uid"] == uid:
            return bg
        raise ApiError(404, "users.not_found", "user not found")
    return row


def _view(ctx, row):
    sess = users.of(ctx).active_sessions()
    return users.view(row, sess, tokens.of(ctx).counts_by_owner(), ctx.repo, ctx.settings)


@router.get("/users")
def list_users(request: Request, q: str = "", source: str = "", role: str = "", status: str = "", sort: str = "username", dir: str = "asc", page: int = 1, size: int = 50, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    if source and source not in users.SOURCES:
        raise ApiError(422, "users.filter_invalid", "unknown source")
    return users.listing(ctx, tokens.of(ctx).counts_by_owner(), {"q": q, "source": source, "role": role, "status": status, "sort": sort, "dir": dir, "page": page, "size": size})


# ---- directory ----------------------------------------------------------------------------------------------------
@router.get("/users/directory")
def browse_directory(request: Request, q: str = "", page: int = 1, size: int = 50, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    cfg = ctx.ldap_cfg()
    if not cfg.get("enabled"):
        raise ApiError(409, "users.directory_disabled", "LDAP is not enabled")
    if len(q) > 100:
        raise ApiError(422, "users.query_too_long", "search text is limited to 100 characters")
    if any(ord(c) < 32 or ord(c) == 127 for c in q):
        raise ApiError(422, "users.query_invalid", "search text must not contain control characters")
    size = max(1, min(200, size))
    page = max(1, page)
    try:
        res = directory.browse_users(cfg, q, (page - 1) * size, size, ctx.ldap_factory)
    except directory.DirectoryError as e:
        ctx.repo.audit(p.username, "users.directory_failed", reason=str(e)[:300])
        raise ApiError(502, "users.directory_unavailable", "the directory could not be searched; check Settings > LDAP")
    store = users.of(ctx)
    known = {(r["ukey"]): r for r in store.all() if r["source"] == "ldap"}
    by_dn = {r["dn"].lower(): r for r in known.values() if r["dn"]}
    items = []
    for e in res["entries"]:
        roles = auth.roles_for(e["groups"], cfg)
        r = by_dn.get(e["dn"].lower()) or known.get(users.ukey(e["username"]))
        items.append({"username": e["username"], "dn": e["dn"], "display": e["display"], "email": e["email"], "groups_count": len(e["groups"]), "groups": e["groups"][:50],
                      "roles": roles, "role": users.top_role(roles) if roles else "", "denied": not roles,
                      "permissions": users.explain_for(ctx, "ldap", e["username"], e["groups"], roles, False, bool(r and r["disabled"]), r["uid"] if r else users.make_uid("ldap", e["username"])),
                      "logged_in": bool(r and r["login_count"]), "last_login": r["last_login"] if r else None, "disabled": bool(r and r["disabled"]),
                      "uid": r["uid"] if r else users.make_uid("ldap", e["username"])})
    ctx.repo.audit(p.username, "users.directory_search", query=q[:100], results=len(items))
    pages = max(1, -(-res["total"] // size))
    return {"items": items, "total": res["total"], "page": page, "pages": pages, "size": size, "truncated": res["truncated"], "cap": directory.BROWSE_CAP,
            "base": cfg.get("user_base", ""), "mapping_configured": any(cfg.get(f"{r}_groups") for r in auth.ORDER)}


class StubBody(BaseModel):
    source: str = "ldap"
    username: str
    display: str = ""
    email: str = ""
    dn: str = ""


@router.post("/users")
def add_stub(body: StubBody, request: Request, p=Depends(deps.admin)):
    """Register a directory user who has not signed in yet, so that they can be disabled in advance."""
    ctx = deps.ctx_of(request)
    name = body.username.strip()
    if body.source != "ldap" or not name or len(name) > 128:
        raise ApiError(422, "users.stub_invalid", "only directory (LDAP) users with a login name can be registered")
    row = users.of(ctx).stub("ldap", name, body.display.strip(), body.email.strip(), body.dn.strip())
    ctx.repo.audit(p.username, "users.registered", target=name, source="ldap")
    return _view(ctx, row)


@router.post("/admin/users/resync")
def resync_users(request: Request, p=Depends(deps.admin)):
    """Re-read the roles of every enabled LDAP user from the directory now (the scheduler does the same every LDAP_RESYNC_INTERVAL seconds)."""
    ctx = deps.ctx_of(request)
    res = directory_sync.resync(ctx, actor=p.username, manual=True)
    if res["status"] == "disabled":
        raise ApiError(409, "users.directory_disabled", "LDAP is not enabled")
    if res["status"] == "busy":
        raise ApiError(409, "users.resync_busy", "a directory resync is already running")
    if res["status"] == "unreachable":
        raise ApiError(502, "users.directory_unavailable", "the directory could not be reached; no role was changed")
    if res["status"] == "aborted":
        raise ApiError(409, "users.resync_aborted", "none of the known users was found in the directory; check the user filter and base (nothing was changed)", checked=res["checked"])
    return res


# ---- API token overview ---------------------------------------------------------------------------------------------
@router.get("/users/tokens")
def all_tokens(request: Request, status: str = "", q: str = "", p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    rows = [tokens.public(r) for r in tokens.of(ctx).list_all()]
    if status:
        rows = [r for r in rows if r["status"] == status]
    if q.strip():
        rows = [r for r in rows if q.strip().lower() in (r["owner"] + " " + r["name"]).lower()]
    return rows


# ---- one user -------------------------------------------------------------------------------------------------------
@router.get("/users/{uid}")
def get_user(uid: str, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    return _view(ctx, _row(ctx, uid))


@router.get("/users/{uid}/permissions")
def permissions(uid: str, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    return users.explain(ctx, _row(ctx, uid))


@router.post("/users/{uid}/disable")
def disable(uid: str, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    row = _row(ctx, uid)
    if users.is_break_glass(ctx.settings, row["source"], row["username"]):
        raise ApiError(409, "users.break_glass", "the local break-glass administrator can never be disabled")
    if "admin" in json.loads(row["roles_json"] or "[]") and not users.enabled_admin_exists(ctx, row["uid"]):
        raise ApiError(409, "users.last_admin", "this is the last enabled administrator and cannot be disabled")
    if row["disabled"]:
        return _view(ctx, row)
    affected = users.of(ctx).set_disabled(row, True, p.username)
    n = users.of(ctx).revoke_sessions(affected)
    t = 0
    for r in affected:
        t += tokens.of(ctx).revoke_owner(r["source"], r["username"], p.username)
    ctx.repo.audit(p.username, "users.disabled", target=row["username"], source=row["source"], sessions_revoked=n, tokens_revoked=t, self_action=row["ukey"] == users.ukey(p.username) and row["source"] == p.source)
    return _view(ctx, users.of(ctx).get(uid))


@router.post("/users/{uid}/enable")
def enable(uid: str, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    row = _row(ctx, uid)
    if row["disabled"]:
        users.of(ctx).set_disabled(row, False, p.username)
        ctx.repo.audit(p.username, "users.enabled", target=row["username"], source=row["source"])
    return _view(ctx, users.of(ctx).get(uid) or row)


@router.post("/users/{uid}/sessions/revoke")
def revoke_sessions(uid: str, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    row = _row(ctx, uid)
    n = users.of(ctx).revoke_sessions([row])
    ctx.repo.audit(p.username, "users.sessions_revoked", target=row["username"], source=row["source"], count=n)
    return {"revoked": n}


@router.delete("/users/{uid}/totp")
def reset_totp(uid: str, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    row = _row(ctx, uid)
    if row["source"] not in totp.SOURCES:
        raise ApiError(400, "totp.not_available", "this account signs in through the identity provider; configure two-factor there")
    totp.TotpStore(ctx.repo).remove(row["source"], row["username"])
    n = users.of(ctx).revoke_sessions([row])
    ctx.repo.audit(p.username, "totp.reset_by_admin", target=row["username"], source=row["source"], sessions=n)
    return {"ok": True, "revoked": n}


# ---- personal API tokens ----------------------------------------------------------------------------------------------
class TokenBody(BaseModel):
    name: str
    role: str
    expires_in_days: int
    allowed_cidrs: list[str] = []


def _interactive(p):
    if p.via_token:
        raise ApiError(403, "token.not_allowed", "API tokens cannot manage sign-in credentials, sessions or tokens")


@router.get("/tokens")
def my_tokens(request: Request, p=Depends(deps.current)):
    ctx = deps.ctx_of(request)
    return [tokens.public(r) for r in tokens.of(ctx).list_owner(p.source, p.username)]


@router.post("/tokens")
def create_token(body: TokenBody, request: Request, p=Depends(deps.current)):
    ctx = deps.ctx_of(request)
    _interactive(p)
    if not p.can("operate"):
        raise ApiError(403, "token.not_permitted", "only administrators and operators can create API tokens")
    name = body.name.strip()
    if not name or len(name) > 80 or any(ord(c) < 32 for c in name):
        raise ApiError(422, "token.name_invalid", "give the token a name of 1 to 80 characters")
    if body.role not in auth.ORDER:
        raise ApiError(422, "token.role_invalid", "unknown role")
    if not tokens.caps_of([body.role]) <= tokens.caps_of(p.roles):
        raise ApiError(403, "token.role_exceeds", "a token cannot hold more permissions than its owner", role=body.role)
    if not 1 <= body.expires_in_days <= tokens.MAX_DAYS:
        raise ApiError(422, "token.expiry_invalid", f"expiry must be between 1 and {tokens.MAX_DAYS} days", max=tokens.MAX_DAYS)
    try:
        cidrs = tokens.parse_cidrs(body.allowed_cidrs)
    except ValueError as e:
        raise ApiError(422, "token.cidr_invalid", f"not a valid address range: {e}", value=str(e)[:60])
    store = tokens.of(ctx)
    if store.active_count(p.source, p.username) >= tokens.MAX_ACTIVE:
        raise ApiError(409, "token.limit", f"at most {tokens.MAX_ACTIVE} active tokens per user", max=tokens.MAX_ACTIVE)
    row, plain = store.create(p, name, body.role, body.expires_in_days, cidrs)
    ctx.repo.audit(p.username, "token.created", token=row["id"], name=name, role=body.role, days=body.expires_in_days, cidrs=cidrs)
    return {**tokens.public(row), "token": plain}


@router.delete("/tokens/{tid}")
def revoke_token(tid: str, request: Request, p=Depends(deps.current)):
    ctx = deps.ctx_of(request)
    _interactive(p)
    store = tokens.of(ctx)
    row = store.get(tid)
    mine = row and row["owner_source"] == p.source and row["owner_key"] == users.ukey(p.username)
    if row is None or not (mine or p.can("admin")):
        raise ApiError(404, "token.not_found", "token not found")
    if store.revoke(tid, p.username):
        ctx.repo.audit(p.username, "token.revoked", token=tid, name=row["name"], owner=row["owner"], own=bool(mine))
    return tokens.public(store.get(tid))
