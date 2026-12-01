"""RP-initiated logout against the in-process OIDC mock (tests/test_oidc.py): end_session_endpoint discovery, id_token_hint storage."""
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.services import oidc
from tests.test_oidc import CID, ISS, Idp, clear_cache, configured, sso_login  # noqa: F401 - fixtures

H = {"X-CertRotate-CSRF": "1"}
END = ISS + "/logout"


class IdpWithLogout(Idp):
    end_session = END

    def handler(self, request: httpx.Request):
        r = super().handler(request)
        if request.url.path.endswith("/.well-known/openid-configuration") and self.end_session:
            doc = r.json()
            doc["end_session_endpoint"] = self.end_session
            return httpx.Response(200, json=doc)
        return r


@pytest.fixture
def idp(app):
    i = IdpWithLogout()
    app.state.oidc_http = httpx.Client(transport=httpx.MockTransport(i.handler))
    return i


def stored_ids(ctx):
    return ctx.repo.db.all("SELECT key, value FROM kv WHERE key LIKE ?", ("oidc-idt:%",))


def test_logout_returns_provider_url_with_hint_and_clears_the_stored_token(client, ctx, idp, configured):
    configured()
    sso_login(client, idp)
    sid = client.get("/api/auth/me").json()["sid"]
    (row,) = stored_ids(ctx)
    assert row["key"] == "oidc-idt:" + sid and "eyJ" not in row["value"]          # sealed, not the raw JWT
    r = client.post("/api/auth/logout", headers=H)
    assert r.status_code == 200 and r.json()["ok"] is True
    u = urlparse(r.json()["logout_url"])
    q = {k: v[0] for k, v in parse_qs(u.query).items()}
    assert f"{u.scheme}://{u.netloc}{u.path}" == END
    assert q["post_logout_redirect_uri"] == "http://testserver/" and q["client_id"] == CID
    assert q["id_token_hint"].count(".") == 2                                       # the ID token handed back
    assert stored_ids(ctx) == []
    assert client.get("/api/auth/me").status_code == 401                            # local session is gone either way
    assert [a for a in ctx.repo.audit_read(20) if a["action"] == "logout"][0]["sso_logout"] is True


def test_post_logout_uri_uses_public_url_when_configured(client, ctx, idp, configured):
    ctx.settings.public_url = "https://certrotate.corp.test/"
    configured()
    sso_login(client, idp)
    q = parse_qs(urlparse(client.post("/api/auth/logout", headers=H).json()["logout_url"]).query)
    assert q["post_logout_redirect_uri"] == ["https://certrotate.corp.test/"]


def test_provider_without_end_session_endpoint_keeps_the_old_behaviour(client, ctx, idp, configured):
    idp.end_session = None
    configured()
    sso_login(client, idp)
    assert stored_ids(ctx) == []
    r = client.post("/api/auth/logout", headers=H)
    assert r.status_code == 200 and r.json() == {"ok": True}


def test_local_and_ldap_logout_never_get_a_url(client, ctx, idp, configured):
    configured()
    client.post("/api/auth/login", json={"username": "admin", "password": "s3cret"}, headers=H)
    assert client.post("/api/auth/logout", headers=H).json() == {"ok": True}


def test_endpoint_query_string_is_extended_and_odd_schemes_are_ignored(client, ctx, idp, configured):
    idp.end_session = END + "?tenant=a"
    configured()
    sso_login(client, idp)
    url = client.post("/api/auth/logout", headers=H).json()["logout_url"]
    assert url.startswith(END + "?tenant=a&post_logout_redirect_uri=")
    oidc._cache.clear()
    idp.end_session = "javascript:alert(1)"
    sso_login(client, idp)
    assert client.post("/api/auth/logout", headers=H).json() == {"ok": True}


def test_logout_survives_an_unreachable_provider(client, ctx, idp, configured):
    configured()
    sso_login(client, idp)
    oidc._cache.clear()

    def dead(request):
        raise httpx.ConnectError("down")
    client.app.state.oidc_http = httpx.Client(transport=httpx.MockTransport(dead))
    r = client.post("/api/auth/logout", headers=H)
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert client.get("/api/auth/me").status_code == 401


def test_expired_hints_are_swept_and_not_used(ctx):
    repo = ctx.repo
    oidc.keep_id_token(repo, "old", "tok-old", ttl=-10)
    oidc.keep_id_token(repo, "new", "tok-new", ttl=100)
    assert [r["key"] for r in stored_ids(ctx)] == ["oidc-idt:new"]
    assert oidc.take_id_token(repo, "new") == "tok-new" and oidc.take_id_token(repo, "new") == ""
    oidc.keep_id_token(repo, "exp", "tok", ttl=-1)
    assert oidc.take_id_token(repo, "exp") == ""
