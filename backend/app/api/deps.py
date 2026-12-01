import hmac

from fastapi import Depends, Request

from .errors import ApiError
from ..services import auth, sessions, tokens, totp, users

COOKIE = "cr_session"
CSRF_HEADER = "x-certrotate-csrf"


def ctx_of(request: Request):
    return request.app.state.ctx


def current(request: Request):
    ctx = request.app.state.ctx
    header = request.headers.get("authorization", "")
    token, via_cookie = None, False
    if header.lower().startswith("bearer "):
        token = header[7:]
    elif request.cookies.get(COOKIE):
        token, via_cookie = request.cookies[COOKIE], True
    if not token:
        raise ApiError(401, "auth.required", "authentication required")
    if via_cookie and request.method not in ("GET", "HEAD", "OPTIONS") and not request.headers.get(CSRF_HEADER):
        raise ApiError(403, "auth.csrf_missing", "missing CSRF header")
    if not via_cookie and tokens.looks_like_token(token):
        return _token_principal(request, ctx, token)
    try:
        p = auth.read_token(ctx.settings, token)
    except auth.AuthError as e:
        raise ApiError(401, "auth.session_invalid", str(e))
    if users.of(ctx).is_disabled(p.source, p.username) and not users.is_break_glass(ctx.settings, p.source, p.username):
        raise ApiError(403, "auth.user_disabled", "this account is disabled", username=p.username)
    cfg = sessions.security_cfg(ctx.repo)
    store = users.of(ctx)
    if p.sid:
        if not sessions.of(ctx).check(p.sid, int(cfg.get("idle_timeout_minutes") or 0) * 60):
            raise ApiError(401, "auth.session_revoked", "session ended (signed out, revoked or idle too long)")
        if p.source in ("ldap", "oidc"):
            # Roles in the JWT are frozen at sign-in; the users table follows the directory (periodic resync, every sign-in), so a demotion
            # applies on the next request. The row decides: it can only be changed by a sign-in or a resync, both of which read the directory.
            held = store.row_roles(p.source, p.username)
            if held is not None:
                if not held:
                    raise ApiError(403, "auth.roles_revoked", "this account no longer holds a role in CertRotate", username=p.username)
                p.roles = [r for r in auth.ORDER if r in held] or p.roles
    else:
        if cfg.get("reject_legacy_tokens"):
            raise ApiError(401, "auth.legacy_token_rejected", "this session token predates server-side sessions; sign in again")
        valid_after = store.tokens_valid_after(p.source, p.username)
        if valid_after and p.iat <= int(valid_after):
            raise ApiError(401, "auth.session_revoked", "session ended (signed out, revoked or idle too long)")
    if cfg.get("totp_enforce_admin") and "admin" in p.roles and p.source in totp.SOURCES and not request.url.path.startswith("/api/auth/") \
            and not totp.TotpStore(ctx.repo).enabled(p.source, p.username):
        raise ApiError(403, "auth.mfa_enrollment_required", "two-factor enrolment is required for administrators before using the application")
    return p


def _token_principal(request, ctx, token):
    """`Authorization: Bearer crt_...`: a personal access token. Failures are throttled per client address."""
    ip = request.client.host if request.client else "-"
    key = f"tok|{ip}"
    wait = ctx.throttle.retry_after(key)
    if wait:
        raise ApiError(429, "auth.too_many_attempts", "too many failed attempts; try again later", headers={"Retry-After": str(wait)})
    try:
        row, p = tokens.of(ctx).authenticate(ctx, token, ip)
    except tokens.TokenError as e:
        ctx.throttle.fail(key)
        ctx.repo.audit("-", "token.auth_failed", token=token[4:14], reason=e.code, ip=ip)
        raise ApiError(e.status, e.code, e.detail)
    path = request.url.path
    if path.startswith("/api/auth/") and path not in ("/api/auth/me", "/api/auth/config"):
        raise ApiError(403, "token.not_allowed", "API tokens cannot manage sign-in credentials, sessions or tokens")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        ctx.repo.audit(p.username, "token.request", token=row["id"], name=row["name"], method=request.method, path=path[:200])
    return p


def require(cap):
    def dep(p=Depends(current)):
        if not p.can(cap):
            raise ApiError(403, "auth.permission_required", f"the {cap} permission is required", cap=cap)
        return p
    return dep


read, operate, approve, admin = require("read"), require("operate"), require("approve"), require("admin")


def metrics_ok(request: Request):
    ctx = request.app.state.ctx
    tok = ctx.settings.metrics_token
    if not tok:
        raise ApiError(404, "common.not_found", "not found")
    given = request.headers.get("authorization", "")[7:]
    if not hmac.compare_digest(given.encode(), tok.encode()):
        raise ApiError(401, "auth.token_invalid", "invalid token")
