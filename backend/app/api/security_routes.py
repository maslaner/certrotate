"""Sessions, two-factor enrolment and the administrator controls around them."""
import base64

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from .errors import ApiError
from ..services import qr, sessions, totp, users
from . import deps

router = APIRouter(prefix="/api", tags=["security"])


class CodeBody(BaseModel):
    code: str


class RevokeAllBody(BaseModel):
    except_current: bool = False


class UserSource(BaseModel):
    source: str = ""


# ---- own sessions --------------------------------------------------------------------------------------------------
@router.get("/auth/sessions")
def my_sessions(request: Request, p=Depends(deps.current)):
    ctx = deps.ctx_of(request)
    return [sessions.public(r, p.sid) for r in sessions.of(ctx).list_user(p.username, p.source)]


@router.delete("/auth/sessions/{sid}")
def revoke_mine(sid: str, request: Request, p=Depends(deps.current)):
    ctx = deps.ctx_of(request)
    n = sessions.of(ctx).revoke(sid, username=p.username)
    if not n:
        raise ApiError(404, "session.not_found", "session not found")
    ctx.repo.audit(p.username, "session.revoked", sid=sid[:8], own=True)
    return {"ok": True, "current": sid == p.sid}


@router.post("/auth/sessions/revoke-all")
def revoke_all(body: RevokeAllBody, request: Request, p=Depends(deps.current)):
    ctx = deps.ctx_of(request)
    n = sessions.of(ctx).revoke_user(p.username, p.source, except_sid=p.sid if body.except_current else None)
    # Tokens without a server-side session cannot be listed or revoked one by one; the stamp ends all of them. When the caller keeps
    # a legacy token of its own (no sid) the stamp would end that one too, so it is skipped then.
    legacy = not (body.except_current and not p.sid)
    if legacy:
        users.of(ctx).stamp_tokens(p.source, p.username)
    ctx.repo.audit(p.username, "session.revoked_all", count=n, keep_current=body.except_current, legacy_tokens_ended=legacy)
    return {"revoked": n, "legacy_tokens_ended": legacy}


# ---- TOTP ----------------------------------------------------------------------------------------------------------
def _store(request):
    return totp.TotpStore(deps.ctx_of(request).repo)


def _require_own_factor(p):
    if p.source not in totp.SOURCES:
        raise ApiError(400, "totp.not_available", "this account signs in through the identity provider; configure two-factor there")


def _enforced(ctx, p):
    return bool(sessions.security_cfg(ctx.repo).get("totp_enforce_admin")) and "admin" in p.roles


def _throttled(ctx, p):
    key = f"mfa|{p.source}|{p.username.lower()}"
    wait = ctx.throttle.retry_after(key)
    if wait:
        raise ApiError(429, "auth.too_many_attempts", "too many failed attempts; try again later", headers={"Retry-After": str(wait)})
    return key


@router.get("/auth/totp")
def totp_status(request: Request, p=Depends(deps.current)):
    ctx = deps.ctx_of(request)
    st = _store(request).status(p.source, p.username) if p.source in totp.SOURCES else {"enabled": False, "pending": False, "recovery_remaining": 0}
    return {**st, "available": p.source in totp.SOURCES, "enforced": _enforced(ctx, p)}


@router.post("/auth/totp/setup")
def totp_setup(request: Request, p=Depends(deps.current)):
    _require_own_factor(p)
    try:
        secret = _store(request).begin(p.source, p.username)
    except ValueError:
        raise ApiError(409, "totp.already_enabled", "two-factor is already enabled; disable it first")
    uri = totp.otpauth_uri(secret, p.username)
    return {"secret": secret, "uri": uri, "qr_svg": qr.svg(uri), "qr_data_url": "data:image/svg+xml;base64," + base64.b64encode(qr.svg(uri).encode()).decode()}


@router.post("/auth/totp/enable")
def totp_enable(body: CodeBody, request: Request, p=Depends(deps.current)):
    ctx = deps.ctx_of(request)
    _require_own_factor(p)
    key = _throttled(ctx, p)
    codes = _store(request).confirm(p.source, p.username, body.code)
    if codes is None:
        ctx.throttle.fail(key)
        raise ApiError(422, "totp.code_invalid", "the code is wrong or no enrolment is pending")
    ctx.throttle.reset(key)
    ctx.repo.audit(p.username, "totp.enabled", source=p.source)
    return {"recovery_codes": codes}


@router.post("/auth/totp/disable")
def totp_disable(body: CodeBody, request: Request, p=Depends(deps.current)):
    ctx = deps.ctx_of(request)
    _require_own_factor(p)
    if _enforced(ctx, p):
        raise ApiError(403, "totp.enforced", "two-factor is required for administrators and cannot be disabled")
    key = _throttled(ctx, p)
    if not _store(request).check(p.source, p.username, body.code):
        ctx.throttle.fail(key)
        raise ApiError(422, "totp.code_invalid", "the code is wrong")
    ctx.throttle.reset(key)
    _store(request).remove(p.source, p.username)
    ctx.repo.audit(p.username, "totp.disabled", source=p.source)
    return {"ok": True}


@router.post("/auth/totp/recovery")
def totp_recovery(body: CodeBody, request: Request, p=Depends(deps.current)):
    ctx = deps.ctx_of(request)
    _require_own_factor(p)
    key = _throttled(ctx, p)
    if not _store(request).check(p.source, p.username, body.code):
        ctx.throttle.fail(key)
        raise ApiError(422, "totp.code_invalid", "the code is wrong")
    ctx.throttle.reset(key)
    codes = _store(request).regenerate(p.source, p.username)
    ctx.repo.audit(p.username, "totp.recovery_regenerated")
    return {"recovery_codes": codes}


# ---- administrator -------------------------------------------------------------------------------------------------
@router.get("/settings/security")
def get_security(request: Request, p=Depends(deps.admin)):
    return sessions.security_cfg(deps.ctx_of(request).repo)


@router.put("/settings/security")
def put_security(body: dict, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    cur = sessions.security_cfg(ctx.repo)
    try:
        idle = int(body.get("idle_timeout_minutes", cur["idle_timeout_minutes"]) or 0)
    except (TypeError, ValueError):
        raise ApiError(422, "security.idle_invalid", "idle timeout must be a number of minutes")
    if not 0 <= idle <= 1440:
        raise ApiError(422, "security.idle_invalid", "idle timeout must be between 0 (off) and 1440 minutes")
    enforce = bool(body.get("totp_enforce_admin", cur["totp_enforce_admin"]))
    legacy = bool(body.get("reject_legacy_tokens", cur["reject_legacy_tokens"]))
    ctx.repo.kv_set("security", {"idle_timeout_minutes": idle, "totp_enforce_admin": enforce, "reject_legacy_tokens": legacy})
    ctx.repo.audit(p.username, "settings.security.updated", idle_timeout_minutes=idle, totp_enforce_admin=enforce, reject_legacy_tokens=legacy)
    return sessions.security_cfg(ctx.repo)


@router.get("/admin/sessions")
def all_sessions(request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    return [sessions.public(r, p.sid) for r in sessions.of(ctx).list_all()]


@router.post("/admin/sessions/{sid}/revoke")
def admin_revoke(sid: str, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    if not sessions.of(ctx).revoke(sid):
        raise ApiError(404, "session.not_found", "session not found")
    ctx.repo.audit(p.username, "session.revoked", sid=sid[:8], own=False)
    return {"ok": True, "current": sid == p.sid}


@router.post("/admin/users/{username}/sessions/revoke")
def admin_revoke_user(username: str, body: UserSource, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    n = sessions.of(ctx).revoke_user(username, body.source or None)
    sources = [body.source] if body.source else [r["source"] for r in users.of(ctx).all() if r["ukey"] == users.ukey(username)]
    for src in (x for x in sources if x in users.SOURCES):
        users.of(ctx).stamp_tokens(src, username)
    ctx.repo.audit(p.username, "session.revoked_user", target=username, count=n, legacy_tokens_ended=True)
    return {"revoked": n}


@router.delete("/admin/users/{source}/{username}/totp")
def admin_reset_totp(source: str, username: str, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    _store(request).remove(source, username)
    n = sessions.of(ctx).revoke_user(username, source)
    users.of(ctx).stamp_tokens(source, username)
    ctx.repo.audit(p.username, "totp.reset_by_admin", target=username, source=source, sessions=n)
    return {"ok": True, "revoked": n}
