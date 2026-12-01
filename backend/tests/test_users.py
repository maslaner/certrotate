"""Users section (list, disable / enable, sessions, permissions) and personal API tokens, against the local-auth test app."""
import time

import pytest

from app.services import auth, sessions, tokens, totp, users
from tests.conftest import token_for

H = {"X-CertRotate-CSRF": "1"}


def login_admin(client, password="s3cret"):
    r = client.post("/api/auth/login", json={"username": "admin", "password": password}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def add_user(ctx, name, roles, source="ldap", groups=(), dn="", email=""):
    p = auth.Principal(name, name.title(), list(roles), source=source, groups=list(groups), email=email, dn=dn)
    users.of(ctx).record_login(p)
    return users.make_uid(source, name)


@pytest.fixture(autouse=True)
def _admin_row(ctx):
    """token_for() builds an `ldap` principal named admin; like a real one it has signed in before."""
    add_user(ctx, "admin", ["admin"])


def bearer(settings, name, roles):
    return token_for(settings, name, roles)


def by_name(items, name, source=None):
    return next(i for i in items if i["username"] == name and (source is None or i["source"] == source))


# ---- listing --------------------------------------------------------------------------------------------------------
def test_login_upserts_user_and_counts(client, ctx):
    login_admin(client)
    login_admin(client)
    rows = client.get("/api/users").json()["items"]
    a = by_name(rows, "admin", "local")
    assert a["login_count"] == 2 and a["sessions"] == 2 and a["role"] == "admin" and a["source"] == "local" and a["break_glass"] is True
    assert a["totp"] is False and a["first_seen"] <= a["last_login"]


def test_break_glass_listed_before_first_login(client, admin):
    got = client.get("/api/users", headers=admin).json()
    a = by_name(got["items"], "admin", "local")
    assert a["login_count"] == 0 and a["last_login"] is None and a["break_glass"] and a["role"] == "admin"


@pytest.mark.parametrize("roles", [["viewer"], ["operator"], ["approver"]])
def test_non_admins_get_403_everywhere(client, settings, ctx, roles):
    add_user(ctx, "x", roles)
    h = bearer(settings, "x", roles)
    for path in ("/api/users", "/api/users/directory", "/api/users/tokens", "/api/users/abc", "/api/users/abc/permissions"):
        r = client.get(path, headers=h)
        assert r.status_code == 403 and r.json()["code"] == "auth.permission_required", path
    for path in ("/api/users/abc/disable", "/api/users/abc/enable", "/api/users/abc/sessions/revoke"):
        assert client.post(path, headers={**h, **H}).status_code == 403
    assert client.delete("/api/users/abc/totp", headers={**h, **H}).status_code == 403
    assert client.get("/api/users").status_code == 401


def test_search_filter_sort_page(client, ctx, admin):
    for i in range(7):
        add_user(ctx, f"user{i}", ["viewer"] if i % 2 else ["operator"], source="oidc", email=f"user{i}@corp.test", groups=[f"cn=team{i % 3},ou=g"])
    add_user(ctx, "carol", ["approver"], source="local", email="carol@idp.test")
    g = lambda **q: client.get("/api/users", params=q, headers=admin).json()
    assert g(q="user3")["total"] == 1 and g(q="CORP.TEST")["total"] == 7 and g(q="team1")["total"] == 2
    assert g(source="local", q="carol")["items"][0]["username"] == "carol" and g(role="approver")["total"] == 1
    assert g(source="oidc", role="viewer")["total"] == 3
    first = g(source="oidc", sort="username", dir="desc", size=3)
    assert [i["username"] for i in first["items"]] == ["user6", "user5", "user4"] and first["pages"] == 3
    assert [i["username"] for i in g(source="oidc", sort="username", dir="desc", size=3, page=3)["items"]] == ["user0"]
    assert g(size=500)["size"] == 200 and g(page=99, size=3)["page"] == g(page=99, size=3)["pages"]
    assert client.get("/api/users", params={"source": "bogus"}, headers=admin).status_code == 422
    assert g(status="never")["total"] == 1   # only the break-glass admin has no login (the ldap `admin` row exists)


def test_totp_flag_and_reset(client, ctx, admin):
    uid = add_user(ctx, "tina", ["operator"], source="local")
    st = totp.TotpStore(ctx.repo)
    st.begin("local", "tina")
    code = totp.code_at(st.secret_of("local", "tina"), int(time.time() // 30))
    assert st.confirm("local", "tina", code)
    assert by_name(client.get("/api/users", headers=admin).json()["items"], "tina")["totp"] is True
    sessions.of(ctx).create("tina", "local", 3600)
    r = client.delete(f"/api/users/{uid}/totp", headers={**admin, **H})
    assert r.status_code == 200 and r.json()["revoked"] == 1
    assert by_name(client.get("/api/users", headers=admin).json()["items"], "tina")["totp"] is False
    oid = add_user(ctx, "olga", ["viewer"], source="oidc")
    r = client.delete(f"/api/users/{oid}/totp", headers={**admin, **H})
    assert r.status_code == 400 and r.json()["code"] == "totp.not_available"


# ---- disable / enable -----------------------------------------------------------------------------------------------
def test_disable_blocks_requests_and_revokes_sessions_then_enable(client, ctx, settings, admin):
    uid = add_user(ctx, "ayse", ["operator"])
    sid = sessions.of(ctx).create("ayse", "ldap", 3600)
    tok = auth.issue_token(settings, auth.Principal("ayse", "Ayse", ["operator"], sid=sid), sid)
    h = {"Authorization": "Bearer " + tok}
    assert client.get("/api/certificates", headers=h).status_code == 200
    r = client.post(f"/api/users/{uid}/disable", headers={**admin, **H})
    assert r.status_code == 200 and r.json()["disabled"] is True and r.json()["sessions"] == 0
    r = client.get("/api/certificates", headers=h)
    assert r.status_code == 403 and r.json()["code"] == "auth.user_disabled"
    assert sessions.of(ctx).check(sid) is None
    audit = [a for a in ctx.repo.audit_read(50) if a["action"] == "users.disabled"]
    assert audit and audit[0]["actor"] == "admin" and audit[0]["target"] == "ayse" and audit[0]["sessions_revoked"] == 1
    # an old token without a session id is stopped as well
    assert client.get("/api/certificates", headers=bearer(settings, "ayse", ["operator"])).status_code == 403
    assert client.post(f"/api/users/{uid}/enable", headers={**admin, **H}).json()["disabled"] is False
    assert client.get("/api/certificates", headers=bearer(settings, "ayse", ["operator"])).status_code == 401   # disabling ended every session-less JWT issued up to that second (fail closed)
    time.sleep(1.1)
    assert client.get("/api/certificates", headers=bearer(settings, "ayse", ["operator"])).status_code == 200   # a token issued afterwards works
    assert any(a["action"] == "users.enabled" for a in ctx.repo.audit_read(50))


def test_disabled_login_is_refused_with_code_even_with_right_password(client, ctx, admin, monkeypatch):
    uid = add_user(ctx, "bora", ["operator"], source="local")
    orig = auth.local_login
    monkeypatch.setattr(auth, "local_login", lambda s, u, p: auth.Principal(u, u, ["operator"], source="local") if (u, p) == ("bora", "pw") else orig(s, u, p))
    assert client.post("/api/auth/login", json={"username": "bora", "password": "pw"}, headers=H).status_code == 200
    client.post(f"/api/users/{uid}/disable", headers={**admin, **H})
    r = client.post("/api/auth/login", json={"username": "bora", "password": "pw"}, headers=H)
    assert r.status_code == 403 and r.json()["code"] == "auth.user_disabled"
    assert "cr_session" not in r.cookies
    assert any(a["action"] == "login.denied" and a["actor"] == "bora" for a in ctx.repo.audit_read(50))
    # wrong password still looks like any other failure: the disabled state is not revealed without credentials
    assert client.post("/api/auth/login", json={"username": "bora", "password": "nope"}, headers=H).json()["code"] != "auth.user_disabled"
    client.post(f"/api/users/{uid}/enable", headers={**admin, **H})
    assert client.post("/api/auth/login", json={"username": "bora", "password": "pw"}, headers=H).status_code == 200


def test_break_glass_can_never_be_disabled(client, ctx, admin):
    login_admin(client)
    uid = users.make_uid("local", "admin")
    for _ in range(2):
        r = client.post(f"/api/users/{uid}/disable", headers={**admin, **H})
        assert r.status_code == 409 and r.json()["code"] == "users.break_glass"
    assert login_admin(client)["user"]["username"] == "admin"


def test_last_admin_cannot_be_disabled_but_another_admin_can(client, ctx, settings, tmp_path):
    from app.config import Settings
    from app.main import create_app
    from fastapi.testclient import TestClient
    s2 = Settings(auth_mode="local", local_admin_password="", jwt_secret="y" * 32, data_dir=str(tmp_path / "nb"), namespace="x")
    c = TestClient(create_app(s2, background=False))
    ctx2 = c.app.state.ctx
    me, other = add_user(ctx2, "root1", ["admin"]), add_user(ctx2, "root2", ["admin"])
    h = token_for(s2, "root1", ["admin"])
    assert c.post(f"/api/users/{other}/disable", headers={**h, **H}).status_code == 200      # root1 remains
    r = c.post(f"/api/users/{me}/disable", headers={**h, **H})                                  # now root1 is the last one, and it is themselves
    assert r.status_code == 409 and r.json()["code"] == "users.last_admin"
    c.post(f"/api/users/{other}/enable", headers={**h, **H})
    assert c.post(f"/api/users/{me}/disable", headers={**h, **H}).status_code == 200


def test_disable_unknown_user_and_idempotence(client, admin, ctx):
    assert client.post("/api/users/nope/disable", headers={**admin, **H}).json()["code"] == "users.not_found"
    uid = add_user(ctx, "dup", ["viewer"])
    client.post(f"/api/users/{uid}/disable", headers={**admin, **H})
    client.post(f"/api/users/{uid}/disable", headers={**admin, **H})
    assert len([a for a in ctx.repo.audit_read(100) if a["action"] == "users.disabled"]) == 1


def test_username_case_cannot_dodge_disable(client, ctx, settings, admin):
    uid = add_user(ctx, "Mixed", ["viewer"], source="ldap")
    client.post(f"/api/users/{uid}/disable", headers={**admin, **H})
    assert users.of(ctx).is_disabled("ldap", "mixed") and users.of(ctx).is_disabled("ldap", "MIXED")
    assert not users.of(ctx).is_disabled("local", "mixed")


def test_same_dn_different_login_spelling_is_disabled_together(client, ctx, admin):
    a = add_user(ctx, "ayse", ["admin"], source="ldap", dn="uid=ayse,ou=people,dc=corp")
    b = add_user(ctx, "ayse@corp.test", ["admin"], source="ldap", dn="UID=Ayse,ou=people,dc=corp")
    sessions.of(ctx).create("ayse@corp.test", "ldap", 3600)
    client.post(f"/api/users/{a}/disable", headers={**admin, **H})
    assert users.of(ctx).get(b)["disabled"] == 1
    assert users.of(ctx).is_disabled("ldap", "never-seen", dn="uid=ayse,ou=people,dc=corp")
    assert sessions.of(ctx).list_user("ayse@corp.test") == []


def test_revoke_sessions_action(client, ctx, admin):
    uid = add_user(ctx, "sam", ["viewer"], source="local")
    for _ in range(3):
        sessions.of(ctx).create("sam", "local", 3600)
    assert by_name(client.get("/api/users", headers=admin).json()["items"], "sam")["sessions"] == 3
    assert client.post(f"/api/users/{uid}/sessions/revoke", headers={**admin, **H}).json() == {"revoked": 3}
    assert by_name(client.get("/api/users", headers=admin).json()["items"], "sam")["sessions"] == 0
    assert any(a["action"] == "users.sessions_revoked" and a["count"] == 3 for a in ctx.repo.audit_read(50))


# ---- permissions ------------------------------------------------------------------------------------------------------
def test_permissions_explain_groups(client, ctx, admin):
    ctx.repo.kv_set("ldap", {"enabled": True, "url": "ldaps://x", "user_base": "dc=x", "admin_groups": ["cert-admins"], "operator_groups": ["cn=ops,ou=g,dc=x"], "viewer_groups": ["all-staff"]}, kind="ldap")
    groups = ["cn=cert-admins,ou=groups,dc=x", "cn=ops,ou=g,dc=x", "cn=other,ou=g,dc=x"]
    uid = add_user(ctx, "pia", ["admin", "operator"], source="ldap", groups=groups)
    d = client.get(f"/api/users/{uid}/permissions", headers=admin).json()
    assert d["basis"] == "mapping" and d["role"] == "admin" and set(d["caps"]) == {"read", "operate", "approve", "admin"}
    det = {r["role"]: r for r in d["role_details"]}
    assert det["admin"]["via"] == [groups[0]] and det["operator"]["via"] == [groups[1]] and det["viewer"]["via"] == [] and not det["viewer"]["granted"]
    assert d["stale"] is False
    ctx.repo.kv_set("ldap", {"enabled": True, "url": "ldaps://x", "user_base": "dc=x", "viewer_groups": ["cert-admins"]}, kind="ldap")
    d = client.get(f"/api/users/{uid}/permissions", headers=admin).json()
    assert d["stale"] is True and d["roles_now"] == ["viewer"]


def test_permissions_local_and_oidc(client, ctx, admin):
    d = client.get(f"/api/users/{users.make_uid('local', 'admin')}/permissions", headers=admin).json()
    assert d["basis"] == "break_glass" and d["role"] == "admin"
    ctx.repo.kv_set("oidc", {"enabled": True, "admin_groups": ["cert-admins"]})
    uid = add_user(ctx, "oli", ["admin"], source="oidc", groups=["/team/cert-admins"])
    d = client.get(f"/api/users/{uid}/permissions", headers=admin).json()
    assert d["basis"] == "mapping" and {r["role"]: r for r in d["role_details"]}["admin"]["via"] == ["/team/cert-admins"]


# ---- directory (disabled / errors; the real directory is in test_users_ldap_real.py) ---------------------------------------
def test_directory_needs_ldap_enabled(client, admin):
    r = client.get("/api/users/directory", headers=admin)
    assert r.status_code == 409 and r.json()["code"] == "users.directory_disabled"


def test_directory_unreachable_is_a_coded_error(client, ctx, admin):
    ctx.repo.kv_set("ldap", {"enabled": True, "url": "ldap://127.0.0.1:9", "user_base": "dc=x", "user_filter": "(uid={username})"}, kind="ldap")
    r = client.get("/api/users/directory", headers=admin)
    assert r.status_code == 502 and r.json()["code"] == "users.directory_unavailable"


def test_ldap_filter_construction_escapes_input():
    from app.infra import ldap as d
    cfg = {"user_filter": "(&(objectClass=person)(sAMAccountName={username}))", "display_attr": "displayName"}
    assert d.list_filter(cfg) == "(&(objectClass=person)(sAMAccountName=*))"
    f = d.list_filter(cfg, "a*)(uid=*))(|(x=\\")
    assert "(uid=*))" not in f and "\\2a" in f and "\\29" in f and "\\28" in f and "\\5c" in f
    assert f.count("(") - f.count("\\28") * 0 >= 1
    assert d.login_attr(cfg) == "sAMAccountName" and d.login_attr({"user_filter": "(&(objectClass=inetOrgPerson)(uid={username}))"}) == "uid"
    assert d.login_attr({"user_filter": "(|(sAMAccountName={local})(userPrincipalName={username}))"}) == "sAMAccountName"


# ---- API tokens ---------------------------------------------------------------------------------------------------------
def mk(client, headers, **kw):
    body = {"name": "ci", "role": "operator", "expires_in_days": 30, "allowed_cidrs": [], **kw}
    return client.post("/api/tokens", json=body, headers={**headers, **H})


def test_token_roundtrip_and_hash_only(client, ctx, admin):
    r = mk(client, admin, name="pipeline")
    assert r.status_code == 200
    body = r.json()
    tok = body["token"]
    assert tok.startswith("crt_" + body["id"] + "_") and len(tok) > 40 and body["status"] == "active"
    row = tokens.of(ctx).get(body["id"])
    assert tok.split("_", 2)[2] not in str(row.values()) and row["hash"] and row["salt"]
    listed = client.get("/api/tokens", headers=admin).json()
    assert listed[0]["id"] == body["id"] and "token" not in listed[0] and "hash" not in listed[0]
    me = client.get("/api/auth/me", headers={"Authorization": "Bearer " + tok})
    assert me.status_code == 200 and me.json()["roles"] == ["operator"] and me.json()["username"] == "admin"
    assert client.get("/api/certificates", headers={"Authorization": "Bearer " + tok}).status_code == 200
    row = tokens.of(ctx).get(body["id"])
    assert row["last_used_at"] and row["last_used_ip"] == "testclient"
    assert any(a["action"] == "token.created" and a["name"] == "pipeline" for a in ctx.repo.audit_read(50))


def test_two_tokens_have_different_salts(client, admin, ctx):
    a, b = mk(client, admin).json(), mk(client, admin).json()
    ra, rb = tokens.of(ctx).get(a["id"]), tokens.of(ctx).get(b["id"])
    assert ra["salt"] != rb["salt"] and ra["hash"] != rb["hash"]


def test_token_acts_with_its_own_role_not_the_owners(client, admin):
    tok = mk(client, admin, role="viewer").json()["token"]
    h = {"Authorization": "Bearer " + tok}
    assert client.get("/api/certificates", headers=h).status_code == 200
    r = client.get("/api/settings/ldap", headers=h)
    assert r.status_code == 403 and r.json()["code"] == "auth.permission_required"
    assert client.post("/api/bulk/requests/cancel", json={"ids": ["x"]}, headers=h).status_code == 403


def test_bearer_token_needs_no_csrf_but_cookie_still_does(client, admin):
    tok = mk(client, admin, role="admin").json()["token"]
    r = client.put("/api/settings/security", json={"idle_timeout_minutes": 0}, headers={"Authorization": "Bearer " + tok})   # no CSRF header
    assert r.status_code == 200
    login_admin(client)
    r = client.put("/api/settings/security", json={"idle_timeout_minutes": 0})   # cookie session, no header
    assert r.status_code == 403 and r.json()["code"] == "auth.csrf_missing"


def test_over_role_creation_refused(client, ctx, settings):
    add_user(ctx, "olive", ["operator"])
    h = bearer(settings, "olive", ["operator"])
    for role in ("admin", "approver"):
        r = mk(client, h, role=role)
        assert r.status_code == 403 and r.json()["code"] == "token.role_exceeds"
    assert mk(client, h, role="viewer").status_code == 200 and mk(client, h, role="operator").status_code == 200
    assert mk(client, h, role="root").json()["code"] == "token.role_invalid"


def test_viewer_and_approver_cannot_create(client, ctx, settings):
    for n, roles in (("v1", ["viewer"]), ("a1", ["approver"])):
        add_user(ctx, n, roles)
        r = mk(client, bearer(settings, n, roles), role="viewer")
        assert r.status_code == 403 and r.json()["code"] == "token.not_permitted"


@pytest.mark.parametrize("days,ok", [(1, True), (365, True), (0, False), (-5, False), (366, False), (100000, False)])
def test_expiry_required_and_capped(client, admin, days, ok):
    r = mk(client, admin, expires_in_days=days)
    assert (r.status_code == 200) is ok
    if not ok:
        assert r.json()["code"] == "token.expiry_invalid"
    r = client.post("/api/tokens", json={"name": "x", "role": "viewer"}, headers={**admin, **H})
    assert r.status_code == 422                              # expiry is mandatory


def test_expired_token(client, admin, ctx):
    b = mk(client, admin).json()
    ctx.repo.db.run("UPDATE api_tokens SET expires_at=? WHERE id=?", (time.time() - 5, b["id"]))
    r = client.get("/api/auth/me", headers={"Authorization": "Bearer " + b["token"]})
    assert r.status_code == 401 and r.json()["code"] == "auth.token_expired"
    assert client.get("/api/tokens", headers=admin).json()[0]["status"] == "expired"


def test_revoked_token(client, admin, ctx):
    b = mk(client, admin).json()
    h = {"Authorization": "Bearer " + b["token"]}
    assert client.get("/api/auth/me", headers=h).status_code == 200
    r = client.delete(f"/api/tokens/{b['id']}", headers={**admin, **H})
    assert r.status_code == 200 and r.json()["status"] == "revoked"
    r = client.get("/api/auth/me", headers=h)
    assert r.status_code == 401 and r.json()["code"] == "auth.token_revoked"
    assert any(a["action"] == "token.revoked" for a in ctx.repo.audit_read(50))


def test_ip_restricted_token(client, admin):
    b = mk(client, admin, allowed_cidrs=["10.1.0.0/16", "192.0.2.7"]).json()
    assert b["allowed_cidrs"] == ["10.1.0.0/16", "192.0.2.7/32"]
    r = client.get("/api/auth/me", headers={"Authorization": "Bearer " + b["token"]})        # TestClient peer is "testclient": not an address
    assert r.status_code == 403 and r.json()["code"] == "auth.token_ip_denied"
    assert mk(client, admin, allowed_cidrs=["not-a-cidr"]).json()["code"] == "token.cidr_invalid"
    assert mk(client, admin, allowed_cidrs=["10.0.0.0/8"] * 21).status_code == 422


def test_ip_allow_list_matches(ctx):
    assert tokens.ip_allowed(["10.0.0.0/8"], "10.9.8.7") and not tokens.ip_allowed(["10.0.0.0/8"], "11.0.0.1")
    assert tokens.ip_allowed([], "anything") and not tokens.ip_allowed(["::1/128"], "127.0.0.1") and tokens.ip_allowed(["fd00::/8"], "fd00::5")
    assert not tokens.ip_allowed(["10.0.0.0/8"], "-")


def test_wrong_secret_is_rejected_and_throttled(client, admin, ctx):
    b = mk(client, admin).json()
    bad = f"crt_{b['id']}_" + "x" * 43
    for _ in range(20):
        r = client.get("/api/auth/me", headers={"Authorization": "Bearer " + bad})
        assert r.status_code == 401 and r.json()["code"] == "auth.token_invalid"
    r = client.get("/api/auth/me", headers={"Authorization": "Bearer " + bad})
    assert r.status_code == 429 and "retry-after" in r.headers
    # the genuine token is stopped too while this address is blocked
    assert client.get("/api/auth/me", headers={"Authorization": "Bearer " + b["token"]}).status_code == 429
    assert any(a["action"] == "token.auth_failed" for a in ctx.repo.audit_read(5))
    assert b["token"] not in str(ctx.repo.audit_read(100))


@pytest.mark.parametrize("junk", ["crt_", "crt_abc", "crt_abc_def", "crt__", "crt_" + "a" * 500, "crt_zz_"])
def test_junk_tokens(client, junk):
    r = client.get("/api/auth/me", headers={"Authorization": "Bearer " + junk})
    assert r.status_code == 401 and r.json()["code"] == "auth.token_invalid"


def test_session_jwt_still_works_as_bearer(client, admin):
    assert client.get("/api/auth/me", headers=admin).status_code == 200


def test_owner_disabled_or_demoted_stops_token(client, ctx, settings, admin):
    uid = add_user(ctx, "dora", ["operator"])
    b = mk(client, bearer(settings, "dora", ["operator"])).json()
    h = {"Authorization": "Bearer " + b["token"]}
    assert client.get("/api/auth/me", headers=h).status_code == 200
    ctx.repo.db.run("UPDATE users SET roles_json='[\"viewer\"]' WHERE uid=?", (uid,))      # demoted in the directory since the last login
    r = client.get("/api/auth/me", headers=h)
    assert r.status_code == 403 and r.json()["code"] == "auth.token_owner_denied"
    ctx.repo.db.run("UPDATE users SET roles_json='[\"operator\"]' WHERE uid=?", (uid,))
    assert client.get("/api/auth/me", headers=h).status_code == 200
    client.post(f"/api/users/{uid}/disable", headers={**admin, **H})
    assert tokens.of(ctx).get(b["id"])["revoked_at"] is not None                             # disabling revokes the owner's tokens
    assert client.get("/api/auth/me", headers=h).status_code == 401


def test_token_cannot_manage_credentials(client, admin):
    tok = mk(client, admin, role="admin").json()["token"]
    h = {"Authorization": "Bearer " + tok, **H}
    assert mk(client, h).json()["code"] == "token.not_allowed"
    assert client.get("/api/auth/sessions", headers=h).json()["code"] == "token.not_allowed"
    assert client.post("/api/auth/totp/setup", headers=h).status_code == 403
    assert client.delete("/api/tokens/whatever", headers=h).json()["code"] == "token.not_allowed"
    assert client.get("/api/tokens", headers=h).status_code == 200


def test_mutations_by_token_are_audited(client, admin, ctx):
    b = mk(client, admin, role="admin", name="deploy-bot").json()
    client.put("/api/settings/security", json={"idle_timeout_minutes": 5}, headers={"Authorization": "Bearer " + b["token"]})
    rows = [a for a in ctx.repo.audit_read(20) if a["action"] == "token.request"]
    assert rows and rows[0]["token"] == b["id"] and rows[0]["path"] == "/api/settings/security" and rows[0]["name"] == "deploy-bot"


def test_users_cannot_revoke_each_others_tokens_but_admin_can(client, ctx, settings, admin):
    add_user(ctx, "e1", ["operator"])
    add_user(ctx, "e2", ["operator"])
    t1 = mk(client, bearer(settings, "e1", ["operator"])).json()
    r = client.delete(f"/api/tokens/{t1['id']}", headers={**bearer(settings, "e2", ["operator"]), **H})
    assert r.status_code == 404 and r.json()["code"] == "token.not_found"
    assert client.get("/api/tokens", headers=bearer(settings, "e2", ["operator"])).json() == []
    assert client.delete(f"/api/tokens/{t1['id']}", headers={**admin, **H}).json()["status"] == "revoked"
    assert client.delete("/api/tokens/zzz", headers={**admin, **H}).status_code == 404


def test_admin_overview_and_limit(client, ctx, settings, admin):
    add_user(ctx, "o1", ["operator"])
    h = bearer(settings, "o1", ["operator"])
    for i in range(tokens.MAX_ACTIVE):
        assert mk(client, h, name=f"t{i}").status_code == 200
    r = mk(client, h)
    assert r.status_code == 409 and r.json()["code"] == "token.limit"
    allr = client.get("/api/users/tokens", headers=admin).json()
    assert len(allr) == 25 and allr[0]["owner"] == "o1" and "hash" not in allr[0]
    tid = allr[0]["id"]
    client.delete(f"/api/tokens/{tid}", headers={**admin, **H})
    assert len(client.get("/api/users/tokens", params={"status": "revoked"}, headers=admin).json()) == 1
    assert len(client.get("/api/users/tokens", params={"q": "t3"}, headers=admin).json()) == 1
    assert by_name(client.get("/api/users", headers=admin).json()["items"], "o1")["tokens"] == 24
    assert client.get("/api/users/tokens", headers=h).status_code == 403


def test_bad_names(client, admin):
    for n in ("", "   ", "x" * 81, "a\nb"):
        assert mk(client, admin, name=n).json()["code"] == "token.name_invalid"
