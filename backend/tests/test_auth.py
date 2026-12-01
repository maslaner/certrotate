import pytest
from ldap3 import MOCK_SYNC, Connection, Server

from app.services import auth
from tests.conftest import token_for


@pytest.fixture
def factory():
    server = Server("fake")
    seed = Connection(server, user="cn=svc,dc=corp", password="svcpw", client_strategy=MOCK_SYNC)
    seed.strategy.add_entry("cn=svc,dc=corp", {"userPassword": "svcpw", "objectClass": "person"})
    users = {"ayse": ("pw1", ["cn=cert-admins,ou=groups,dc=corp"]), "veli": ("pw2", ["cn=cert-viewers,ou=groups,dc=corp"]), "can": ("pw4", ["cn=cert-ops,ou=groups,dc=corp", "cn=cert-approvers,ou=groups,dc=corp"]),
             "outsider": ("pw3", [])}
    for u, (pw, groups) in users.items():
        seed.strategy.add_entry(f"cn={u},ou=users,dc=corp", {"userPassword": pw, "objectClass": "person", "sAMAccountName": u, "displayName": u.title(), "memberOf": groups})
    return lambda cfg, user=None, password=None: Connection(server, user=user, password=password, client_strategy=MOCK_SYNC)


CFG = {"enabled": True, "url": "ldaps://fake", "bind_dn": "cn=svc,dc=corp", "bind_password": "svcpw", "user_base": "ou=users,dc=corp", "user_filter": "(&(objectClass=person)(sAMAccountName={username}))",
       "group_attr": "memberOf", "display_attr": "displayName", "admin_groups": ["cert-admins"], "approver_groups": ["cn=cert-approvers,ou=groups,dc=corp"], "operator_groups": ["cert-ops"], "viewer_groups": ["cert-viewers"]}


def test_roles_from_groups(factory):
    assert auth.ldap_login(CFG, "ayse", "pw1", factory).roles == ["admin"]
    assert auth.ldap_login(CFG, "veli", "pw2", factory).roles == ["viewer"]
    can = auth.ldap_login(CFG, "can", "pw4", factory)
    assert set(can.roles) == {"approver", "operator"} and can.can("approve") and can.can("operate") and not can.can("admin")


@pytest.mark.parametrize("u,p", [("ayse", "bad"), ("nobody", "x"), ("ayse", ""), ("", "x"), ("*)(sAMAccountName=*", "pw1"), ("*", "pw1")])
def test_bad_credentials_and_injection(factory, u, p):
    with pytest.raises(auth.AuthError):
        auth.ldap_login(CFG, u, p, factory)


def test_user_without_group_denied(factory):
    with pytest.raises(auth.AuthError, match="allowed group"):
        auth.ldap_login(CFG, "outsider", "pw3", factory)


def test_no_group_config_gives_viewer(factory):
    open_cfg = {**CFG, "admin_groups": [], "approver_groups": [], "operator_groups": [], "viewer_groups": []}
    assert auth.ldap_login(open_cfg, "outsider", "pw3", factory).roles == ["viewer"]


def test_capabilities():
    assert auth.Principal("a", "a", ["viewer"]).can("read") and not auth.Principal("a", "a", ["viewer"]).can("operate")
    assert not auth.Principal("a", "a", ["operator"]).can("approve")
    assert not auth.Principal("a", "a", ["approver"]).can("operate")
    assert all(auth.Principal("a", "a", ["admin"]).can(c) for c in ("read", "operate", "approve", "admin"))
    assert auth.Principal("a", "a", ["viewer", "approver"]).role == "approver"


def test_login_cookie_flags_and_csrf(client, settings):
    r = client.post("/api/auth/login", json={"username": "admin", "password": "s3cret"})
    assert r.status_code == 200
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "cr_session=" in cookie
    assert client.get("/api/auth/me").json()["role"] == "admin"
    assert client.post("/api/discovery/run").status_code == 403
    assert client.post("/api/discovery/run", headers={"X-CertRotate-CSRF": "1"}).status_code == 200
    assert client.post("/api/auth/logout").status_code == 200
    client.cookies.clear()
    assert client.get("/api/auth/me").status_code == 401


def test_bearer_needs_no_csrf(client, admin):
    assert client.post("/api/discovery/run", headers=admin).status_code == 200


def test_tampered_or_missing_token(client):
    assert client.get("/api/clusters").status_code == 401
    assert client.get("/api/clusters", headers={"Authorization": "Bearer junk"}).status_code == 401


def test_throttle_blocks_after_failures(client):
    codes = [client.post("/api/auth/login", json={"username": "admin", "password": "bad"}).status_code for _ in range(7)]
    assert codes[:5] == [401] * 5 and codes[5] == 429


def test_ldap_login_endpoint_and_local_fallback(app, factory, settings):
    from fastapi.testclient import TestClient
    from app.main import create_app
    app2 = create_app(settings, app.state.ctx.manager.default_kube, ldap_factory=factory, background=False)
    c = TestClient(app2)
    h = token_for(settings, "admin", ["admin"])
    body = {k: v for k, v in CFG.items()}
    assert c.put("/api/settings/ldap", json=body, headers=h).status_code == 200
    got = c.get("/api/settings/ldap", headers=h).json()
    assert "bind_password" not in got and got["has_bind_password"] is True
    assert c.get("/api/auth/config").json()["mode"] == "ldap"
    r = c.post("/api/auth/login", json={"username": "can", "password": "pw4"})
    assert r.status_code == 200 and set(r.json()["user"]["roles"]) == {"approver", "operator"}
    assert c.post("/api/auth/login", json={"username": "veli", "password": "nope"}).status_code == 401
    assert c.post("/api/auth/login", json={"username": "admin", "password": "s3cret"}).json()["user"]["source"] == "local"
    t = c.post("/api/settings/ldap/test", json={**body, "bind_password": "", "test_username": "ayse", "test_password": "pw1"}, headers=h).json()
    assert t["ok"] is True and "admin" in t["steps"][-1]["detail"]
    assert c.post("/api/settings/ldap/test", json={**body, "test_username": "ayse", "test_password": "zzz"}, headers=h).json()["ok"] is False
    assert c.put("/api/settings/ldap", json={**body, "url": ""}, headers=h).status_code == 422
    assert c.put("/api/settings/ldap", json={**body, "user_filter": "(uid=x)"}, headers=h).status_code == 422
    assert c.put("/api/settings/ldap", json={**body, "bind_password": ""}, headers=h).status_code == 200
    assert c.post("/api/auth/login", json={"username": "ayse", "password": "pw1"}).status_code == 200


def test_throttle_per_user_and_ip_ceilings():
    t = auth.Throttle(limit=5, window=300)
    for _ in range(10):
        t.fail("user|bob")
    assert t.blocked("user|bob") and t.retry_after("user|bob") > 0
    assert not t.blocked("user|alice")
    for _ in range(29):
        t.fail("ip|1.2.3.4")
    assert not t.blocked("ip|1.2.3.4")
    t.fail("ip|1.2.3.4")
    assert t.blocked("ip|1.2.3.4")
