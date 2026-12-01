import time

import jwt
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel

from .errors import ApiError
from ..services import auth, sessions, totp, users
from . import deps

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginBody(BaseModel):
    username: str
    password: str


class MfaBody(BaseModel):
    mfa_token: str
    code: str


def _secure(ctx, request):
    v = ctx.settings.cookie_secure
    if v in ("true", "1", "yes"):
        return True
    if v in ("false", "0", "no"):
        return False
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


@router.get("/config")
def config(request: Request):
    ctx = deps.ctx_of(request)
    from ..services import oidc
    sso = oidc.public_info(ctx)
    return {"mode": ctx.auth_mode(), "local_fallback": bool(ctx.settings.local_admin_password), "sso": sso}


@router.post("/login")
def login(body: LoginBody, request: Request, response: Response):
    ctx = deps.ctx_of(request)
    ip = request.client.host if request.client else "-"
    keys = (f"{ip}|{body.username.lower()}", f"user|{body.username.lower()}", f"ip|{ip}")
    wait = max(ctx.throttle.retry_after(k) for k in keys)
    if wait:
        raise ApiError(429, "auth.too_many_attempts", "too many failed attempts; try again later", headers={"Retry-After": str(wait)})
    username = body.username.strip()
    cfg = ctx.ldap_cfg()
    p, err = None, None
    if cfg.get("enabled"):
        try:
            p = auth.ldap_login(cfg, username, body.password, ctx.ldap_factory)
        except auth.AuthError as e:
            err = e
        if p is None and ctx.settings.local_admin_password and username == ctx.settings.local_admin_user:
            try:
                p, err = auth.local_login(ctx.settings, username, body.password), None
            except auth.AuthError:
                pass
    else:
        try:
            p = auth.local_login(ctx.settings, username, body.password)
        except auth.AuthError as e:
            err = e
    if p is None:
        for k in keys:
            ctx.throttle.fail(k)
        ctx.repo.audit(username[:64], "login.failed", reason=str(err))
        if "directory" in str(err):   # connection / TLS problems are for the audit log, not for an anonymous caller
            raise ApiError(401, "auth.directory_unavailable", "the directory could not be reached or its certificate was rejected; contact your administrator")
        raise ApiError(401, "auth.invalid_credentials" if "invalid" in str(err) else "auth.denied", "invalid credentials" if "invalid" in str(err) else str(err))
    ctx.throttle.reset(keys[0])
    ensure_enabled(ctx, p)
    if p.source in totp.SOURCES and totp.TotpStore(ctx.repo).enabled(p.source, p.username):
        ctx.repo.audit(p.username, "login.mfa_challenge", source=p.source)
        now = int(time.time())
        challenge = jwt.encode({"use": "mfa", "sub": p.username, "name": p.display, "roles": p.roles, "src": p.source, "grp": [str(g)[:300] for g in p.groups][:100], "em": p.email, "dn": p.dn, "iat": now, "exp": now + MFA_WINDOW}, ctx.settings.jwt_secret, algorithm="HS256")
        return {"mfa_required": True, "mfa_token": challenge}
    return finish_login(ctx, request, response, p)


MFA_WINDOW = 300


def ensure_enabled(ctx, p):
    """Refuse a correct password for an account an administrator disabled (the local break-glass administrator is exempt)."""
    if users.is_break_glass(ctx.settings, p.source, p.username):
        return
    if users.of(ctx).is_disabled(p.source, p.username, p.dn):
        ctx.repo.audit(p.username[:64], "login.denied", reason="disabled", source=p.source)
        raise ApiError(403, "auth.user_disabled", "this account is disabled; contact an administrator", username=p.username)


def user_payload(ctx, p):
    enrol = bool(sessions.security_cfg(ctx.repo).get("totp_enforce_admin")) and "admin" in p.roles and p.source in totp.SOURCES and not totp.TotpStore(ctx.repo).enabled(p.source, p.username)
    return {"username": p.username, "display": p.display, "roles": p.roles, "role": p.role, "source": p.source, "mfa_enroll_required": enrol}


def finish_login(ctx, request, response, p, mfa=False):
    """Create the server-side session, set the cookie and build the login response (shared by password, MFA and SSO logins)."""
    ip = request.client.host if request.client else "-"
    users.of(ctx).record_login(p)
    p.sid = sessions.of(ctx).create(p.username, p.source, ctx.settings.jwt_ttl_seconds, ip, request.headers.get("user-agent", ""), mfa)
    ctx.repo.audit(p.username, "login", roles=p.roles, source=p.source, mfa=mfa, sid=p.sid[:8])
    token = auth.issue_token(ctx.settings, p, p.sid)
    response.set_cookie(deps.COOKIE, token, max_age=ctx.settings.jwt_ttl_seconds, httponly=True, samesite="strict", secure=_secure(ctx, request), path="/")
    prefs = ctx.repo.kv_get(f"pref:{p.username}", {}) or {}
    return {"user": user_payload(ctx, p), "prefs": prefs, "token": token}


@router.post("/mfa")
def mfa(body: MfaBody, request: Request, response: Response):
    ctx = deps.ctx_of(request)
    try:
        c = jwt.decode(body.mfa_token, ctx.settings.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise ApiError(401, "auth.mfa_expired", "the sign-in took too long; start again")
    if c.get("use") != "mfa":
        raise ApiError(401, "auth.mfa_expired", "the sign-in took too long; start again")
    key = f"mfa|{c['src']}|{c['sub'].lower()}"
    wait = ctx.throttle.retry_after(key)
    if wait:
        raise ApiError(429, "auth.too_many_attempts", "too many failed attempts; try again later", headers={"Retry-After": str(wait)})
    if not totp.TotpStore(ctx.repo).check(c["src"], c["sub"], body.code):
        ctx.throttle.fail(key)
        ctx.repo.audit(c["sub"][:64], "login.mfa_failed", source=c["src"])
        raise ApiError(401, "auth.otp_invalid", "invalid or already used code")
    ctx.throttle.reset(key)
    p = auth.Principal(c["sub"], c.get("name", c["sub"]), c.get("roles") or ["viewer"], c["src"], groups=c.get("grp") or [], email=c.get("em", ""), dn=c.get("dn", ""))
    ensure_enabled(ctx, p)
    return finish_login(ctx, request, response, p, mfa=True)


@router.post("/logout")
def logout(request: Request, response: Response):
    ctx = deps.ctx_of(request)
    header = request.headers.get("authorization", "")
    token = header[7:] if header.lower().startswith("bearer ") else request.cookies.get(deps.COOKIE)
    out = {"ok": True}
    if token:
        try:
            p = auth.read_token(ctx.settings, token)
            if p.sid:
                sessions.of(ctx).revoke(p.sid)
                url = ""
                if p.source == "oidc":
                    from .oidc_routes import sso_logout_url
                    url = sso_logout_url(ctx, request, p.sid)
                ctx.repo.audit(p.username, "logout", sid=p.sid[:8], sso_logout=bool(url))
                if url:
                    out["logout_url"] = url   # the browser follows this to end the provider's session as well
        except auth.AuthError:
            pass
    response.delete_cookie(deps.COOKIE, path="/")
    return out


@router.get("/me")
def me(request: Request, p=Depends(deps.current)):
    ctx = deps.ctx_of(request)
    return {**user_payload(ctx, p), "sid": p.sid, "prefs": ctx.repo.kv_get(f"pref:{p.username}", {}) or {}}


@router.put("/prefs")
def put_prefs(body: dict, request: Request, p=Depends(deps.current)):
    ctx = deps.ctx_of(request)
    allowed = {"language", "timezone", "landing", "date_format"}
    prefs = {k: v for k, v in body.items() if k in allowed}
    if prefs.get("language") not in (None, "tr", "en"):
        raise ApiError(422, "settings.lang_invalid", "language must be tr or en")
    cur = ctx.repo.kv_get(f"pref:{p.username}", {}) or {}
    cur.update(prefs)
    ctx.repo.kv_set(f"pref:{p.username}", cur)
    return cur
