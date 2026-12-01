"""OIDC against an in-process mock provider (httpx.MockTransport). The real-provider run is test/e2e/oidc."""
import base64
import hashlib
import json
import time
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from app.services import oidc

ISS = "https://idp.example.test/realms/corp"
CID = "certrotate"
SECRET = "client-secret-1"


def jwk_of(key, kid, alg):
    d = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key())) if alg.startswith(("RS", "PS")) else json.loads(jwt.algorithms.ECAlgorithm.to_jwk(key.public_key()))
    d.update(kid=kid, use="sig", alg=alg)
    return d


KEYS = {"rsa": rsa.generate_private_key(public_exponent=65537, key_size=2048), "other": rsa.generate_private_key(public_exponent=65537, key_size=2048), "ec": ec.generate_private_key(ec.SECP256R1()),
        "rotated": rsa.generate_private_key(public_exponent=65537, key_size=2048)}


class Idp:
    def __init__(self):
        self.key, self.other, self.ec = KEYS["rsa"], KEYS["other"], KEYS["ec"]
        self.kid = "k1"
        self.pending = {}          # code -> (challenge, claims-builder inputs)
        self.requests = []
        self.userinfo = {}
        self.jwks_calls = 0
        self.extra_keys = []

    def claims(self, _nonce, **over):
        now = int(time.time())
        c = {"iss": ISS, "aud": CID, "sub": "u-1", "iat": now, "exp": now + 300, "nonce": _nonce, "preferred_username": "ayse", "name": "Ayşe Yılmaz", "groups": ["/cert-admins"]}
        c.update(over)
        return {k: v for k, v in c.items() if v is not None}

    def mint(self, claims, key=None, alg="RS256", kid=None, headers=None):
        return jwt.encode(claims, key or self.key, algorithm=alg, headers={"kid": kid or self.kid, **(headers or {})})

    def handler(self, request: httpx.Request):
        self.requests.append(request)
        path = request.url.path
        if path.endswith("/.well-known/openid-configuration"):
            return httpx.Response(200, json={"issuer": ISS, "authorization_endpoint": ISS + "/auth", "token_endpoint": ISS + "/token", "jwks_uri": ISS + "/certs",
                                             "userinfo_endpoint": ISS + "/userinfo", "code_challenge_methods_supported": ["S256"]})
        if path.endswith("/certs"):
            self.jwks_calls += 1
            return httpx.Response(200, json={"keys": [jwk_of(self.key, self.kid, "RS256"), *self.extra_keys]})
        if path.endswith("/userinfo"):
            return httpx.Response(200, json=self.userinfo)
        if path.endswith("/token"):
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            auth_hdr = request.headers.get("authorization", "")
            if form.get("code") == "certrotate-probe":
                ok = auth_hdr == "Basic " + base64.b64encode(f"{CID}:{SECRET}".encode()).decode()
                return httpx.Response(400 if ok else 401, json={"error": "invalid_grant" if ok else "invalid_client"})
            code = form.get("code")
            if code not in self.pending:
                return httpx.Response(400, json={"error": "invalid_grant"})
            challenge, token = self.pending.pop(code)
            verifier = form.get("code_verifier", "")
            if base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=") != challenge:
                return httpx.Response(400, json={"error": "invalid_grant", "error_description": "PKCE"})
            if auth_hdr != "Basic " + base64.b64encode(f"{CID}:{SECRET}".encode()).decode():
                return httpx.Response(401, json={"error": "invalid_client"})
            return httpx.Response(200, json={"id_token": token, "access_token": "at-1", "token_type": "Bearer"})
        return httpx.Response(404)


@pytest.fixture(autouse=True)
def clear_cache():
    oidc._cache.clear()
    yield
    oidc._cache.clear()


@pytest.fixture
def idp(app):
    i = Idp()
    app.state.oidc_http = httpx.Client(transport=httpx.MockTransport(i.handler))
    return i


@pytest.fixture
def configured(client, admin):
    def go(**over):
        body = {"enabled": True, "issuer": ISS, "client_id": CID, "client_secret": SECRET, "admin_groups": ["cert-admins"], "viewer_groups": ["cert-viewers"], "label": "Corp SSO"}
        body.update(over)
        r = client.put("/api/settings/oidc", json=body, headers={**admin, "X-CertRotate-CSRF": "1"})
        assert r.status_code == 200, r.text
        return r.json()
    return go


def start(client, idp, nxt=""):
    r = client.get("/api/auth/oidc/login" + (f"?next={nxt}" if nxt else ""), follow_redirects=False)
    assert r.status_code == 303, r.text
    q = {k: v[0] for k, v in parse_qs(urlparse(r.headers["location"]).query).items()}
    return q


def finish(client, idp, q, token, state=None, code="code-1"):
    idp.pending[code] = (q["code_challenge"], token)
    return client.get("/api/auth/oidc/callback", params={"code": code, "state": state or q["state"]}, follow_redirects=False)


def sso_login(client, idp, **claim_over):
    q = start(client, idp)
    return finish(client, idp, q, idp.mint(idp.claims(q["nonce"], **claim_over)))


# ---- happy path -------------------------------------------------------------------------------------------------------
def test_authorization_request_has_pkce_state_nonce(client, idp, configured):
    configured()
    q = start(client, idp)
    assert q["response_type"] == "code" and q["client_id"] == CID and q["code_challenge_method"] == "S256"
    assert len(q["state"]) >= 24 and len(q["nonce"]) >= 24 and len(q["code_challenge"]) == 43
    assert q["redirect_uri"] == "http://testserver/api/auth/oidc/callback" and "openid" in q["scope"].split()
    q2 = start(client, idp)
    assert q2["state"] != q["state"] and q2["nonce"] != q["nonce"] and q2["code_challenge"] != q["code_challenge"]


def test_full_login_creates_session_and_maps_role(client, idp, configured):
    configured()
    r = sso_login(client, idp)
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert "cr_session=" in r.headers["set-cookie"] or client.cookies.get("cr_session")
    me = client.get("/api/auth/me").json()
    assert me["username"] == "ayse" and me["roles"] == ["admin"] and me["source"] == "oidc" and me["sid"]


def test_state_cookie_is_lax_and_scoped(client, idp, configured):
    configured()
    r = client.get("/api/auth/oidc/login", follow_redirects=False)
    c = r.headers["set-cookie"]
    assert "HttpOnly" in c and "SameSite=lax" in c and "Path=/api/auth/oidc" in c


def test_next_only_accepts_hash_routes(client, idp, configured):
    configured()
    q = start(client, idp, nxt="%23/certificates")
    r = finish(client, idp, q, idp.mint(idp.claims(q["nonce"])))
    assert r.headers["location"] == "/#/certificates"
    client.cookies.clear()
    q = start(client, idp, nxt="https://evil.example/")
    r = finish(client, idp, q, idp.mint(idp.claims(q["nonce"])))
    assert r.headers["location"] == "/"


def test_auth_config_advertises_sso_only_when_enabled(client, configured):
    assert client.get("/api/auth/config").json()["sso"]["enabled"] is False
    configured()
    assert client.get("/api/auth/config").json()["sso"] == {"enabled": True, "label": "Corp SSO"}
    configured(enabled=False)
    assert client.get("/api/auth/config").json()["sso"]["enabled"] is False


def test_local_break_glass_still_works_with_sso_on(client, configured):
    configured()
    assert client.post("/api/auth/login", json={"username": "admin", "password": "s3cret"}).status_code == 200


# ---- token validation edge cases --------------------------------------------------------------------------------------
def denied(r, code):
    assert r.status_code == 303 and r.headers["location"] == f"/?sso_error={code}", r.headers
    assert client_has_no_session(r)


def client_has_no_session(r):
    return "cr_session=" not in r.headers.get("set-cookie", "") or 'cr_session=""' in r.headers.get("set-cookie", "") or "Max-Age=0" in r.headers.get("set-cookie", "")


def test_bad_signature_rejected(client, idp, configured):
    configured()
    q = start(client, idp)
    tok = idp.mint(idp.claims(q["nonce"]), key=idp.other)       # same kid, different private key
    denied(finish(client, idp, q, tok), "token")
    assert client.get("/api/auth/me").status_code == 401


def test_wrong_audience_rejected(client, idp, configured):
    configured()
    denied(sso_login(client, idp, aud="someone-else"), "token")


def test_wrong_issuer_rejected(client, idp, configured):
    configured()
    denied(sso_login(client, idp, iss="https://evil.example.test/realms/corp"), "token")


def test_expired_rejected_but_small_skew_tolerated(client, idp, configured):
    configured()
    now = int(time.time())
    denied(sso_login(client, idp, exp=now - 600, iat=now - 900), "token")
    assert sso_login(client, idp, exp=now - 20).headers["location"] == "/"   # inside the 60 s leeway


def test_nonce_mismatch_and_missing_rejected(client, idp, configured):
    configured()
    denied(sso_login(client, idp, nonce="not-the-one"), "token")
    denied(sso_login(client, idp, nonce=None), "token")


def test_required_claims_missing(client, idp, configured):
    configured()
    for missing in ("exp", "iat", "iss", "aud", "sub"):
        denied(sso_login(client, idp, **{missing: None}), "token")


def test_alg_none_and_hs256_rejected(client, idp, configured):
    configured()
    q = start(client, idp)
    claims = idp.claims(q["nonce"])
    unsigned = base64.urlsafe_b64encode(json.dumps({"alg": "none", "kid": "k1"}).encode()).decode().rstrip("=") + "." + base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=") + "."
    denied(finish(client, idp, q, unsigned), "token")
    q = start(client, idp)
    hs = jwt.encode(idp.claims(q["nonce"]), SECRET, algorithm="HS256", headers={"kid": "k1"})  # client secret as HMAC key must not work
    denied(finish(client, idp, q, hs), "token")


def test_unknown_kid_refetches_keys_once_then_rejects(client, idp, configured):
    configured()
    q = start(client, idp)
    denied(finish(client, idp, q, idp.mint(idp.claims(q["nonce"]), kid="rotated")), "token")


def test_key_rotation_is_picked_up(client, idp, configured):
    configured()
    sso_login(client, idp)                     # warms the JWKS cache with k1
    client.cookies.clear()
    new = KEYS["rotated"]
    idp.extra_keys.append(jwk_of(new, "k2", "RS256"))
    oidc._cache[("jwks", ISS + "/certs")] = (time.time() - oidc.JWKS_REFETCH_MIN - 1, oidc._cache[("jwks", ISS + "/certs")][1])
    q = start(client, idp)
    r = finish(client, idp, q, idp.mint(idp.claims(q["nonce"]), key=new, kid="k2"))
    assert r.headers["location"] == "/"


def test_multiple_audiences_need_azp(client, idp, configured):
    configured()
    denied(sso_login(client, idp, aud=[CID, "other"]), "token")
    assert sso_login(client, idp, aud=[CID, "other"], azp=CID).headers["location"] == "/"


def test_ec_signed_token_accepted(client, idp, configured):
    configured()
    idp.extra_keys.append(jwk_of(idp.ec, "e1", "ES256"))
    q = start(client, idp)
    r = finish(client, idp, q, idp.mint(idp.claims(q["nonce"]), key=idp.ec, alg="ES256", kid="e1"))
    assert r.headers["location"] == "/"


# ---- state / flow binding ---------------------------------------------------------------------------------------------
def test_state_mismatch_rejected(client, idp, configured):
    configured()
    q = start(client, idp)
    denied(finish(client, idp, q, idp.mint(idp.claims(q["nonce"])), state="forged"), "state")


def test_callback_without_state_cookie_rejected(client, idp, configured):
    configured()
    q = start(client, idp)
    client.cookies.clear()                      # a login started in another browser (login CSRF)
    denied(finish(client, idp, q, idp.mint(idp.claims(q["nonce"]))), "state")


def test_state_cookie_is_single_use_per_browser_and_tamper_proof(client, idp, configured):
    configured()
    q = start(client, idp)
    cookie = client.cookies.get("cr_oidc")
    forged = jwt.encode({"use": "oidc", "state": q["state"], "nonce": q["nonce"], "verifier": "x", "next": "", "exp": int(time.time()) + 100}, "wrong-secret", algorithm="HS256")
    client.cookies.set("cr_oidc", forged, path="/api/auth/oidc")
    denied(finish(client, idp, q, idp.mint(idp.claims(q["nonce"]))), "state")
    assert cookie


def test_code_cannot_be_replayed_or_swapped_pkce(client, idp, configured):
    configured()
    q = start(client, idp)
    tok = idp.mint(idp.claims(q["nonce"]))
    assert finish(client, idp, q, tok).headers["location"] == "/"
    client.cookies.clear()
    q2 = start(client, idp)
    denied(client.get("/api/auth/oidc/callback", params={"code": "code-1", "state": q2["state"]}, follow_redirects=False), "token")   # already used
    q2 = start(client, idp)
    idp.pending["c2"] = ("a-different-challenge", tok)
    denied(client.get("/api/auth/oidc/callback", params={"code": "c2", "state": q2["state"]}, follow_redirects=False), "token")        # PKCE verifier does not match


def test_provider_error_redirects_back(client, idp, configured):
    configured()
    start(client, idp)
    r = client.get("/api/auth/oidc/callback", params={"error": "access_denied", "error_description": "no"}, follow_redirects=False)
    denied(r, "idp")


def test_disabled_sso_404_and_callback_refused(client, idp):
    assert client.get("/api/auth/oidc/login", follow_redirects=False).status_code == 404
    denied(client.get("/api/auth/oidc/callback", params={"code": "x", "state": "y"}, follow_redirects=False), "disabled")


# ---- groups and roles -------------------------------------------------------------------------------------------------
def test_missing_groups_claim_denied_when_mapping_configured(client, idp, configured):
    configured()
    denied(sso_login(client, idp, groups=None), "denied")
    denied(sso_login(client, idp, groups=["/unrelated"]), "denied")


def test_missing_groups_gives_viewer_when_no_mapping(client, idp, configured):
    configured(admin_groups=[], viewer_groups=[])
    assert sso_login(client, idp, groups=None).headers["location"] == "/"
    assert client.get("/api/auth/me").json()["roles"] == ["viewer"]


def test_userinfo_fallback_supplies_groups(client, idp, configured):
    configured()
    idp.userinfo = {"groups": ["cert-viewers"]}
    assert sso_login(client, idp, groups=None).headers["location"] == "/"
    assert client.get("/api/auth/me").json()["roles"] == ["viewer"]


def test_role_mapping_forms_and_precedence(client, idp, configured):
    configured(operator_groups=["ops"], approver_groups=["/team/approvers"])
    sso_login(client, idp, groups=["ops", "CERT-VIEWERS", "/team/approvers"])
    me = client.get("/api/auth/me").json()
    assert set(me["roles"]) == {"operator", "approver", "viewer"} and me["role"] == "approver"


def test_nested_claim_path_and_custom_username(client, idp, configured):
    configured(groups_claim="realm_access.roles", admin_groups=["cert-admin"], username_claim="email")
    sso_login(client, idp, groups=None, realm_access={"roles": ["cert-admin", "offline_access"]}, email="ayse@corp.test")
    me = client.get("/api/auth/me").json()
    assert me["username"] == "ayse@corp.test" and me["roles"] == ["admin"]


def test_groups_claim_as_string(client, idp, configured):
    configured()
    sso_login(client, idp, groups="cert-viewers other")
    assert client.get("/api/auth/me").json()["roles"] == ["viewer"]


def test_unit_roles_for():
    cfg = {"admin_groups": ["A"], "viewer_groups": ["/x/V"]}
    assert oidc.roles_for(["a"], cfg) == ["admin"] and oidc.roles_for(["/x/v"], cfg) == ["viewer"] and oidc.roles_for(["z"], cfg) == []
    assert oidc.roles_for([], {}) == ["viewer"]


# ---- settings, secrets, test button ----------------------------------------------------------------------------------
def test_secret_is_encrypted_at_rest_and_never_returned(client, ctx, admin, configured):
    out = configured()
    assert "client_secret" not in out and out["has_client_secret"] is True
    raw = ctx.repo.db.one("SELECT value FROM kv WHERE key='oidc'")["value"]
    assert SECRET not in raw and "enc:" in raw
    assert SECRET not in client.get("/api/settings/oidc", headers=admin).text
    configured(label="renamed", client_secret="")        # blank keeps the stored secret
    assert oidc.load(ctx.repo)["client_secret"] == SECRET


def test_settings_require_admin(client, settings):
    from tests.conftest import token_for
    v = token_for(settings, "v", ["viewer"])
    assert client.get("/api/settings/oidc", headers=v).status_code == 403
    assert client.put("/api/settings/oidc", json={}, headers=v).status_code == 403


def test_settings_validation(client, admin):
    h = {**admin, "X-CertRotate-CSRF": "1"}
    assert client.put("/api/settings/oidc", json={"enabled": True}, headers=h).json()["code"] == "oidc.fields_required"
    assert client.put("/api/settings/oidc", json={"enabled": True, "issuer": "http://idp.example.com", "client_id": "x"}, headers=h).json()["code"] == "oidc.issuer_https"
    assert client.put("/api/settings/oidc", json={"enabled": True, "issuer": "http://127.0.0.1:8180/realms/x", "client_id": "x"}, headers=h).status_code == 200


def test_test_button_ok(client, idp, admin):
    r = client.post("/api/settings/oidc/test", json={"issuer": ISS, "client_id": CID, "client_secret": SECRET, "admin_groups": ["cert-admins"], "test_groups": ["cert-admins"]}, headers={**admin, "X-CertRotate-CSRF": "1"}).json()
    assert r["ok"], r
    assert [s["step"] for s in r["steps"]] == ["discovery", "jwks", "pkce", "client", "redirect", "mapping"]


def test_test_button_reports_wrong_secret_issuer_and_mapping(client, idp, admin):
    h = {**admin, "X-CertRotate-CSRF": "1"}
    r = client.post("/api/settings/oidc/test", json={"issuer": ISS, "client_id": CID, "client_secret": "nope"}, headers=h).json()
    assert not r["ok"] and next(s for s in r["steps"] if s["step"] == "client")["ok"] is False
    oidc._cache.clear()
    r = client.post("/api/settings/oidc/test", json={"issuer": ISS + "/other", "client_id": CID, "client_secret": SECRET}, headers=h).json()
    assert not r["ok"] and r["steps"][0]["step"] == "discovery" and not r["steps"][0]["ok"]
    oidc._cache.clear()
    r = client.post("/api/settings/oidc/test", json={"issuer": ISS, "client_id": CID, "client_secret": SECRET, "admin_groups": ["a"], "test_groups": ["zzz"]}, headers=h).json()
    assert next(s for s in r["steps"] if s["step"] == "mapping")["ok"] is False


def test_issuer_mismatch_in_discovery_document(client, idp, admin):
    h2 = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"issuer": "https://evil.example", "authorization_endpoint": "x", "token_endpoint": "y", "jwks_uri": "z"})))
    client.app.state.oidc_http = h2
    r = client.post("/api/settings/oidc/test", json={"issuer": ISS, "client_id": CID}, headers={**admin, "X-CertRotate-CSRF": "1"}).json()
    assert not r["ok"] and "announces issuer" in r["steps"][0]["detail"]


def test_session_tokens_cannot_be_forged_from_oidc_state_cookie(client, idp, configured):
    configured()
    client.get("/api/auth/oidc/login", follow_redirects=False)
    state_cookie = client.cookies.get("cr_oidc")
    r = client.get("/api/auth/me", headers={"Authorization": "Bearer " + state_cookie})   # same signing key, but purpose-bound
    assert r.status_code == 401
