"""OpenID Connect sign-in: authorization code flow with PKCE (S256), state + nonce, ID token validation against the
provider's JWKS (PyJWT), and group/role claim mapping to CertRotate roles. No access or refresh token is stored;
the ID token is used once to build the session."""
import base64
import hashlib
import json
import secrets
import threading
import time
from urllib.parse import urlencode, urlparse

import httpx
import jwt

from ..infra.http import call_with_deadline

DEFAULTS = {"enabled": False, "issuer": "", "client_id": "", "client_secret": "", "scopes": "openid profile email", "redirect_uri": "", "label": "",
            "username_claim": "preferred_username", "display_claim": "name", "groups_claim": "groups", "client_auth": "basic", "verify": True, "ca_pem": "",
            "admin_groups": [], "approver_groups": [], "operator_groups": [], "viewer_groups": []}
SIGNING_ALGS = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"]  # asymmetric only: HS* would make the client secret a signing key
HARD_DEADLINE = 20  # seconds of wall-clock time for one call to the provider
LEEWAY = 60
DISCOVERY_TTL = 600
JWKS_TTL = 600
JWKS_REFETCH_MIN = 30
CALLBACK_PATH = "/api/auth/oidc/callback"
ROLE_KEYS = (("admin", "admin_groups"), ("approver", "approver_groups"), ("operator", "operator_groups"), ("viewer", "viewer_groups"))


class OidcError(Exception):
    def __init__(self, code, detail=""):
        super().__init__(detail or code)
        self.code, self.detail = code, detail or code


# ---- configuration ---------------------------------------------------------------------------------------------------
def load(repo):
    stored = repo.kv_get("oidc", None) or {}
    cfg = {**DEFAULTS, **stored}
    if cfg.get("client_secret"):
        cfg["client_secret"] = repo.box.open(cfg["client_secret"])
    return cfg


def save(repo, cfg):
    data = {k: cfg.get(k, v) for k, v in DEFAULTS.items()}
    if data["client_secret"]:
        data["client_secret"] = repo.box.seal(data["client_secret"])
    repo.kv_set("oidc", data)


def public_info(ctx):
    cfg = load(ctx.repo)
    ok = bool(cfg["enabled"] and cfg["issuer"] and cfg["client_id"])
    return {"enabled": ok, "label": cfg["label"] if ok else ""}


def redirect_uri(ctx, cfg, request):
    if cfg.get("redirect_uri"):
        return cfg["redirect_uri"]
    if ctx.settings.public_url:
        return ctx.settings.public_url.rstrip("/") + CALLBACK_PATH
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}{CALLBACK_PATH}"


def check_issuer_url(url):
    u = urlparse(url or "")
    if u.scheme == "https" and u.netloc:
        return
    if u.scheme == "http" and (u.hostname or "") in ("localhost", "127.0.0.1", "::1"):
        return  # plain http only for a provider on the same host (development / the bundled Keycloak e2e)
    raise OidcError("config", "issuer must be an https:// URL")


# ---- role mapping ----------------------------------------------------------------------------------------------------
def _norm(g):
    return str(g).strip().lower().lstrip("/")


def roles_for(groups, cfg):
    """Same contract as the LDAP mapping: matching roles, ['viewer'] when no mapping is configured, [] when mappings exist but none match.
    Provider group paths ('/team/cert-admins') match the full path or the last segment."""
    names = set()
    for g in groups:
        n = _norm(g)
        names.add(n)
        names.add(n.rsplit("/", 1)[-1])
    mapping = {role: [_norm(x) for x in (cfg.get(key) or [])] for role, key in ROLE_KEYS}
    found = [r for r, wanted in mapping.items() if wanted and any(w in names for w in wanted)]
    if found:
        return found
    return [] if any(mapping.values()) else ["viewer"]


def claim_path(claims, path):
    cur = claims
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def groups_from(claims, path):
    v = claim_path(claims, path) if path else None
    if v is None:
        return []
    if isinstance(v, str):
        return [x for x in v.replace(",", " ").split() if x]
    return [str(x) for x in v] if isinstance(v, (list, tuple)) else []


# ---- PKCE ------------------------------------------------------------------------------------------------------------
def pkce_pair():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


# ---- provider --------------------------------------------------------------------------------------------------------
_cache = {}
_cache_lock = threading.Lock()


class Provider:
    def __init__(self, cfg, http=None, ca_file=None):
        check_issuer_url(cfg.get("issuer"))
        self.cfg = cfg
        self.issuer = cfg["issuer"].rstrip("/")
        self._http = http
        self._ca_file = ca_file

    def http(self):
        if self._http is not None:
            return self._http
        verify = (self._ca_file or True) if self.cfg.get("verify", True) else False
        return httpx.Client(timeout=10, verify=verify, follow_redirects=False)

    def _call(self, method, url, **kw):
        """One HTTP call. With our own client the whole call (not just each socket read) gets a wall-clock deadline, so an identity
        provider that trickles its answer cannot hold the request thread; an injected client (tests) is called directly."""
        client = self.http()
        if self._http is not None:
            return getattr(client, method)(url, **kw)
        return call_with_deadline(lambda: getattr(client, method)(url, **kw), HARD_DEADLINE, exc=httpx.ReadTimeout)

    def _get_json(self, url):
        try:
            r = self._call("get", url, headers={"Accept": "application/json"})
        except httpx.HTTPError as e:
            raise OidcError("idp_unreachable", f"cannot reach {url}: {e}")
        if r.status_code != 200:
            raise OidcError("idp_unreachable", f"{url} answered HTTP {r.status_code}")
        try:
            return r.json()
        except ValueError:
            raise OidcError("idp_unreachable", f"{url} did not return JSON")

    def discovery(self, fresh=False):
        key = ("disc", self.issuer)
        with _cache_lock:
            hit = _cache.get(key)
        if hit and not fresh and time.time() - hit[0] < DISCOVERY_TTL:
            return hit[1]
        doc = self._get_json(self.issuer + "/.well-known/openid-configuration")
        if str(doc.get("issuer", "")).rstrip("/") != self.issuer:
            raise OidcError("issuer_mismatch", f"the provider announces issuer {doc.get('issuer')!r}, configured {self.issuer!r}")
        for k in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            if not doc.get(k):
                raise OidcError("idp_unreachable", f"discovery document has no {k}")
        with _cache_lock:
            _cache[key] = (time.time(), doc)
        return doc

    def jwks(self, fresh=False):
        uri = self.discovery()["jwks_uri"]
        key = ("jwks", uri)
        with _cache_lock:
            hit = _cache.get(key)
        now = time.time()
        if hit and not fresh and now - hit[0] < JWKS_TTL:
            return hit[1]
        if hit and fresh and now - hit[0] < JWKS_REFETCH_MIN:
            return hit[1]  # unknown kid storms must not turn into a request per login
        doc = self._get_json(uri)
        keys = doc.get("keys") if isinstance(doc, dict) else None
        if not isinstance(keys, list) or not keys:
            raise OidcError("jwks", "the provider published no signing keys")
        with _cache_lock:
            _cache[key] = (now, keys)
        return keys

    def _key_for(self, header):
        kid = header.get("kid")
        for attempt in (0, 1):
            keys = self.jwks(fresh=bool(attempt))
            cands = [k for k in keys if (kid is None or k.get("kid") == kid) and k.get("use", "sig") == "sig"]
            if kid is None and len(keys) > 1:
                cands = []
            if cands:
                try:
                    return jwt.PyJWK(cands[0]).key
                except jwt.PyJWTError as e:
                    raise OidcError("token", f"unusable signing key: {e}")
        raise OidcError("token", "no signing key matches the token's kid")

    def authorization_url(self, redirect, state, nonce, challenge):
        q = {"response_type": "code", "client_id": self.cfg["client_id"], "redirect_uri": redirect, "scope": self.cfg.get("scopes") or "openid", "state": state, "nonce": nonce,
             "code_challenge": challenge, "code_challenge_method": "S256"}
        ep = self.discovery()["authorization_endpoint"]
        return ep + ("&" if "?" in ep else "?") + urlencode(q)

    def _client_auth(self, data, headers):
        if self.cfg.get("client_auth") == "post":
            data["client_id"] = self.cfg["client_id"]
            data["client_secret"] = self.cfg["client_secret"]
        else:
            cred = base64.b64encode(f"{_form_quote(self.cfg['client_id'])}:{_form_quote(self.cfg['client_secret'])}".encode()).decode()
            headers["Authorization"] = "Basic " + cred

    def exchange(self, code, verifier, redirect):
        data = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect, "code_verifier": verifier}
        headers = {"Accept": "application/json"}
        if self.cfg.get("client_secret"):
            self._client_auth(data, headers)
        else:
            data["client_id"] = self.cfg["client_id"]
        try:
            r = self._call("post", self.discovery()["token_endpoint"], data=data, headers=headers)
        except httpx.HTTPError as e:
            raise OidcError("idp_unreachable", f"token endpoint unreachable: {e}")
        try:
            body = r.json()
        except ValueError:
            body = {}
        if r.status_code != 200:
            raise OidcError("token", f"token endpoint refused the code: {body.get('error', r.status_code)} {body.get('error_description', '')}".strip())
        if not body.get("id_token"):
            raise OidcError("token", "the token response has no id_token (is the openid scope granted?)")
        return body

    def validate_id_token(self, token, nonce, now=None):
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            raise OidcError("token", "the ID token is not a JWT")
        alg = header.get("alg", "")
        if alg not in SIGNING_ALGS:
            raise OidcError("token", f"signature algorithm {alg!r} is not accepted")
        key = self._key_for(header)
        opts = {"require": ["exp", "iat", "iss", "aud", "sub"]}
        try:
            claims = jwt.decode(token, key=key, algorithms=[alg], audience=self.cfg["client_id"], issuer=self.issuer, leeway=LEEWAY, options=opts)
        except jwt.ExpiredSignatureError:
            raise OidcError("token", "the ID token has expired")
        except jwt.InvalidAudienceError:
            raise OidcError("token", "the ID token was issued for another client")
        except jwt.InvalidIssuerError:
            raise OidcError("token", "the ID token was issued by another issuer")
        except jwt.InvalidSignatureError:
            raise OidcError("token", "the ID token signature is invalid")
        except jwt.PyJWTError as e:
            raise OidcError("token", f"the ID token is invalid: {e}")
        if not nonce or not isinstance(claims.get("nonce"), str) or not secrets.compare_digest(claims["nonce"], nonce):
            raise OidcError("token", "nonce mismatch (replayed or foreign ID token)")
        aud = claims["aud"]
        if isinstance(aud, list) and len(aud) > 1 and claims.get("azp") != self.cfg["client_id"]:
            raise OidcError("token", "multiple audiences without a matching azp claim")
        return claims

    def userinfo(self, access_token):
        ep = self.discovery().get("userinfo_endpoint")
        if not ep or not access_token:
            return {}
        try:
            r = self._call("get", ep, headers={"Authorization": "Bearer " + access_token, "Accept": "application/json"})
            return r.json() if r.status_code == 200 else {}
        except (httpx.HTTPError, ValueError):
            return {}

    def probe_client(self):
        """Posts a bogus code: `invalid_grant` means the client credentials were accepted, `invalid_client` means they were not."""
        data = {"grant_type": "authorization_code", "code": "certrotate-probe", "redirect_uri": "http://127.0.0.1/probe", "code_verifier": secrets.token_urlsafe(48)}
        headers = {"Accept": "application/json"}
        if self.cfg.get("client_secret"):
            self._client_auth(data, headers)
        else:
            data["client_id"] = self.cfg["client_id"]
        r = self._call("post", self.discovery()["token_endpoint"], data=data, headers=headers)
        try:
            return r.status_code, (r.json() or {}).get("error", "")
        except ValueError:
            return r.status_code, ""


def _form_quote(v):
    from urllib.parse import quote_plus
    return quote_plus(v)


def principal_from_claims(claims, cfg, userinfo=None):
    """(username, display, groups, roles) or raises OidcError('denied')."""
    merged = {**{k: v for k, v in (userinfo or {}).items() if k not in claims}, **claims}
    username = str(claim_path(merged, cfg.get("username_claim") or "preferred_username") or merged.get("email") or merged["sub"]).strip()[:128]
    if not username:
        raise OidcError("token", "the token carries no usable user name")
    display = str(claim_path(merged, cfg.get("display_claim") or "name") or username)[:128]
    groups = groups_from(merged, cfg.get("groups_claim"))
    roles = roles_for(groups, cfg)
    if not roles:
        raise OidcError("denied", "user is not a member of an allowed group")
    return username, display, groups, roles


# ---- RP-initiated logout (OpenID Connect RP-Initiated Logout 1.0) ---------------------------------------------------
IDT_PREFIX = "oidc-idt:"


def keep_id_token(repo, sid, id_token, ttl):
    """Remember the ID token of an SSO session (encrypted, keyed by its session id) so that sign-out can send it back as
    `id_token_hint`. Entries expire with the session; expired ones are swept on every store."""
    now = time.time()
    try:
        for row in repo.db.all("SELECT key, value FROM kv WHERE key LIKE ?", (IDT_PREFIX + "%",)):
            try:
                if json.loads(row["value"]).get("exp", 0) < now:
                    repo.kv_delete(row["key"])
            except ValueError:
                repo.kv_delete(row["key"])
    except Exception:
        pass   # housekeeping only
    repo.kv_set(IDT_PREFIX + sid, {"t": repo.box.seal(id_token), "exp": now + ttl})


def take_id_token(repo, sid):
    v = repo.kv_get(IDT_PREFIX + sid)
    if not v:
        return ""
    repo.kv_delete(IDT_PREFIX + sid)
    try:
        return repo.box.open(v["t"]) if v.get("exp", 0) >= time.time() else ""
    except Exception:
        return ""


def logout_url(prov, id_token, post_logout_redirect_uri):
    """Provider sign-out URL, or "" when the provider announces no end_session_endpoint."""
    ep = prov.discovery().get("end_session_endpoint")
    if not ep or urlparse(ep).scheme not in ("https", "http"):
        return ""
    q = {"post_logout_redirect_uri": post_logout_redirect_uri, "client_id": prov.cfg["client_id"]}
    if id_token:
        q["id_token_hint"] = id_token
    return ep + ("&" if "?" in ep else "?") + urlencode(q)
