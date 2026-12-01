"""OIDC sign-in endpoints (browser redirects) and the admin settings / test endpoints."""
import os
import secrets
import time
from urllib.parse import quote

import jwt
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from .errors import ApiError
from ..services import auth, oidc
from . import auth_routes, deps

router = APIRouter(prefix="/api", tags=["oidc"])
STATE_COOKIE = "cr_oidc"
STATE_TTL = 600


def _ca_file(ctx, pem):
    if not pem:
        return None
    d = os.path.join(ctx.settings.data_dir, "ca")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "oidc.pem")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(pem)
    return path


def _provider(ctx, request, cfg):
    return oidc.Provider(cfg, getattr(request.app.state, "oidc_http", None), _ca_file(ctx, cfg.get("ca_pem")))


def _fail(ctx, request, code, detail="", user="-"):
    ctx.repo.audit(user[:64], "login.failed", reason=f"sso: {detail or code}", source="oidc")
    r = RedirectResponse("/?sso_error=" + quote(code), status_code=303)
    r.delete_cookie(STATE_COOKIE, path="/api/auth/oidc")
    return r


@router.get("/auth/oidc/login")
def oidc_login(request: Request, next: str = ""):
    ctx = deps.ctx_of(request)
    cfg = oidc.load(ctx.repo)
    if not (cfg["enabled"] and cfg["issuer"] and cfg["client_id"]):
        raise ApiError(404, "oidc.disabled", "single sign-on is not enabled")
    try:
        prov = _provider(ctx, request, cfg)
        verifier, challenge = oidc.pkce_pair()
        state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        url = prov.authorization_url(oidc.redirect_uri(ctx, cfg, request), state, nonce, challenge)
    except oidc.OidcError as e:
        return _fail(ctx, request, e.code if e.code != "config" else "idp", e.detail)
    # The flow state lives in a signed, short-lived cookie so any replica can finish the login. SameSite=Lax
    # because the provider redirects back from another site and a Strict cookie would not be sent.
    nxt = next if next.startswith("#/") and len(next) < 200 else ""
    blob = jwt.encode({"use": "oidc", "state": state, "nonce": nonce, "verifier": verifier, "next": nxt, "exp": int(time.time()) + STATE_TTL}, ctx.settings.jwt_secret, algorithm="HS256")
    r = RedirectResponse(url, status_code=303)
    r.set_cookie(STATE_COOKIE, blob, max_age=STATE_TTL, httponly=True, samesite="lax", secure=auth_routes._secure(ctx, request), path="/api/auth/oidc")
    return r


@router.get("/auth/oidc/callback")
def oidc_callback(request: Request, code: str = "", state: str = "", error: str = "", error_description: str = ""):
    ctx = deps.ctx_of(request)
    cfg = oidc.load(ctx.repo)
    if not cfg["enabled"]:
        return _fail(ctx, request, "disabled")
    if error:
        return _fail(ctx, request, "idp", f"{error} {error_description}".strip())
    try:
        flow = jwt.decode(request.cookies.get(STATE_COOKIE, ""), ctx.settings.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        return _fail(ctx, request, "state", "missing or expired login state cookie")
    if flow.get("use") != "oidc" or not state or not secrets.compare_digest(str(flow.get("state", "")), state):
        return _fail(ctx, request, "state", "state mismatch")
    if not code:
        return _fail(ctx, request, "token", "no authorization code")
    try:
        prov = _provider(ctx, request, cfg)
        tok = prov.exchange(code, flow["verifier"], oidc.redirect_uri(ctx, cfg, request))
        claims = prov.validate_id_token(tok["id_token"], flow["nonce"])
        info = {}
        if cfg.get("groups_claim") and oidc.claim_path(claims, cfg["groups_claim"]) is None:
            info = prov.userinfo(tok.get("access_token"))
        username, display, groups, roles = oidc.principal_from_claims(claims, cfg, info)
    except oidc.OidcError as e:
        return _fail(ctx, request, e.code, e.detail)
    p = auth.Principal(username=username, display=display, roles=roles, source="oidc", groups=groups, email=str(claims.get("email") or info.get("email") or "")[:200])
    try:
        auth_routes.ensure_enabled(ctx, p)
    except ApiError:
        return _fail(ctx, request, "disabled_user", "account is disabled", user=username)
    r = RedirectResponse("/" + (flow.get("next") or ""), status_code=303)
    auth_routes.finish_login(ctx, request, r, p)
    try:
        if prov.discovery().get("end_session_endpoint"):
            oidc.keep_id_token(ctx.repo, p.sid, tok["id_token"], ctx.settings.jwt_ttl_seconds)
    except Exception:
        pass   # sign-out at the provider is a convenience; a failure here must not break the sign-in
    r.delete_cookie(STATE_COOKIE, path="/api/auth/oidc")
    return r


def sso_logout_url(ctx, request, sid):
    """Where the browser should go after a local sign-out to end the provider's session too, or "" (no end_session_endpoint, no stored
    token, provider unreachable): then sign-out behaves exactly as before."""
    cfg = oidc.load(ctx.repo)
    hint = oidc.take_id_token(ctx.repo, sid)
    if not hint or not (cfg["enabled"] and cfg["issuer"]):
        return ""
    base = ctx.settings.public_url.rstrip("/") if ctx.settings.public_url else f"{request.headers.get('x-forwarded-proto') or request.url.scheme}://{request.headers.get('x-forwarded-host') or request.headers.get('host') or request.url.netloc}"
    try:
        return oidc.logout_url(_provider(ctx, request, cfg), hint, base + "/")
    except oidc.OidcError:
        return ""


# ---- settings --------------------------------------------------------------------------------------------------------
def _public(ctx, request, cfg):
    out = {k: v for k, v in cfg.items() if k not in ("client_secret", "ca_pem")}
    out["has_client_secret"] = bool(cfg.get("client_secret"))
    out["has_ca_pem"] = bool(cfg.get("ca_pem"))
    out["effective_redirect_uri"] = oidc.redirect_uri(ctx, cfg, request)
    return out


def _clean_groups(v):
    return [x.strip() for x in (v.split(",") if isinstance(v, str) else v or []) if x and x.strip()]


@router.get("/settings/oidc")
def get_oidc(request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    return _public(ctx, request, oidc.load(ctx.repo))


def _merge(ctx, body, cur):
    cfg = {**cur, **{k: v for k, v in body.items() if k in oidc.DEFAULTS}}
    if not body.get("client_secret"):
        cfg["client_secret"] = cur.get("client_secret", "")
    if not body.get("ca_pem"):
        cfg["ca_pem"] = cur.get("ca_pem", "")
    for _, key in oidc.ROLE_KEYS:
        cfg[key] = _clean_groups(cfg.get(key))
    cfg["issuer"] = str(cfg.get("issuer", "")).strip().rstrip("/")
    cfg["client_id"] = str(cfg.get("client_id", "")).strip()
    return cfg


@router.put("/settings/oidc")
def put_oidc(body: dict, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    cfg = _merge(ctx, body, oidc.load(ctx.repo))
    if cfg["client_auth"] not in ("basic", "post"):
        raise ApiError(422, "oidc.client_auth_invalid", "client authentication must be basic or post")
    if cfg["enabled"]:
        if not cfg["issuer"] or not cfg["client_id"]:
            raise ApiError(422, "oidc.fields_required", "issuer and client ID are required to enable single sign-on")
        try:
            oidc.check_issuer_url(cfg["issuer"])
        except oidc.OidcError:
            raise ApiError(422, "oidc.issuer_https", "the issuer must be an https:// URL")
    oidc.save(ctx.repo, cfg)
    ctx.repo.audit(p.username, "settings.oidc.updated", enabled=cfg["enabled"], issuer=cfg["issuer"])
    return _public(ctx, request, oidc.load(ctx.repo))


@router.post("/settings/oidc/test")
def test_oidc(body: dict, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    cfg = _merge(ctx, body, oidc.load(ctx.repo))
    steps = []

    def step(name, ok, detail=""):
        steps.append({"step": name, "ok": ok, **({"detail": detail[:300]} if detail else {})})
        return ok
    try:
        prov = _provider(ctx, request, cfg)
        doc = prov.discovery(fresh=True)
        step("discovery", True, doc["issuer"])
    except oidc.OidcError as e:
        step("discovery", False, e.detail)
        return {"ok": False, "steps": steps}
    try:
        keys = prov.jwks(fresh=True)
        step("jwks", True, f"{len(keys)} key(s): " + ", ".join(sorted({k.get('alg') or k.get('kty', '?') for k in keys})))
    except oidc.OidcError as e:
        step("jwks", False, e.detail)
    methods = doc.get("code_challenge_methods_supported")
    step("pkce", methods is None or "S256" in methods, "S256 supported" if methods and "S256" in methods else "the provider does not advertise PKCE S256" if methods is not None else "not advertised; assumed supported")
    if cfg["client_id"]:
        try:
            status, err = prov.probe_client()
            ok = err not in ("invalid_client", "unauthorized_client") and status not in (401, 403)
            step("client", ok, "client credentials accepted" if ok else f"the provider rejected the client credentials ({err or status})")
        except Exception as e:
            step("client", False, str(e))
    step("redirect", True, oidc.redirect_uri(ctx, cfg, request))
    sample = body.get("test_groups")
    if sample is not None:
        names = _clean_groups(sample)
        roles = oidc.roles_for(names, cfg)
        step("mapping", bool(roles), "roles: " + (", ".join(roles) if roles else "none: the user would be denied"))
    return {"ok": all(s["ok"] for s in steps), "steps": steps}
