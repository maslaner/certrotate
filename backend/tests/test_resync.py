"""Directory resync (role freshness), tokens_valid_after for session-less JWTs and reject_legacy_tokens.

The directory is ldap3's MOCK server rebuilt from a dict on every connection, so a test can change group membership,
remove people or take the directory down between two runs."""
import json
import time

import jwt
import pytest
from ldap3 import MOCK_SYNC, Connection, Server
from ldap3.core.exceptions import LDAPSocketOpenError

from app.config import Settings
from app.main import create_app
from app.services import auth, directory_sync, sessions, tokens, users
from tests.conftest import token_for
from tests.test_users import add_user

H = {"X-CertRotate-CSRF": "1"}
BASE = "ou=users,dc=corp"
CFG = {"enabled": True, "url": "ldaps://fake", "bind_dn": "cn=svc,dc=corp", "bind_password": "svcpw", "user_base": BASE, "user_filter": "(&(objectClass=person)(uid={username}))",
       "group_attr": "memberOf", "display_attr": "displayName", "admin_groups": ["cert-admins"], "operator_groups": ["cert-ops"], "viewer_groups": ["cert-viewers"]}
G_ADMIN, G_OPS, G_VIEW = "cn=cert-admins,ou=g,dc=corp", "cn=cert-ops,ou=g,dc=corp", "cn=cert-viewers,ou=g,dc=corp"


class Directory:
    def __init__(self):
        self.people = {}      # uid -> {"groups": [...], "display": str, "mail": str}
        self.down = False
        self.searches = 0

    def put(self, uid, groups, display=None, mail=""):
        self.people[uid] = {"groups": list(groups), "display": display or uid.title(), "mail": mail}

    def factory(self, cfg, user=None, password=None):
        server = Server("fake")
        conn = Connection(server, user="cn=svc,dc=corp", password="svcpw", client_strategy=MOCK_SYNC)
        conn.strategy.add_entry("cn=svc,dc=corp", {"userPassword": "svcpw", "objectClass": "person"})
        for uid, p in self.people.items():
            conn.strategy.add_entry(f"uid={uid},{BASE}", {"userPassword": "pw", "objectClass": "person", "uid": uid, "displayName": p["display"], "mail": p["mail"] or "none@corp.test", "memberOf": p["groups"]})
        directory = self
        if self.down:
            def boom(*a, **k):
                raise LDAPSocketOpenError("directory down")
            conn.open = boom
        else:
            orig = conn.search

            def counting(*a, **k):
                directory.searches += 1
                return orig(*a, **k)
            conn.search = counting
        return conn


@pytest.fixture
def d(ctx):
    dr = Directory()
    ctx.ldap_factory = dr.factory
    ctx.repo.kv_set("ldap", dict(CFG), kind="ldap")
    return dr


def person(ctx, d, uid, groups, **kw):
    """A directory user who has signed in (users row + live session) under the roles the groups give."""
    d.put(uid, groups, mail=f"{uid}@corp.test")
    roles = auth.roles_for(groups, CFG)
    add_user(ctx, uid, roles, groups=groups, dn=f"uid={uid},{BASE}", email=f"{uid}@corp.test", **kw)
    sid = sessions.of(ctx).create(uid, "ldap", 3600)
    jwt_ = auth.issue_token(ctx.settings, auth.Principal(uid, uid, roles, "ldap", groups), sid)
    return {"Authorization": "Bearer " + jwt_}, sid


def audits(ctx, prefix="users.resync_"):
    return [a for a in ctx.repo.audit_read(200) if a["action"].startswith(prefix)]


def row(ctx, uid):
    return users.of(ctx).find("ldap", uid)


# ---- role shrink / grow ------------------------------------------------------------------------------------------------------
def test_demotion_applies_to_a_live_session_without_signing_in_again(client, ctx, d):
    h, sid = person(ctx, d, "ayse", [G_ADMIN])
    assert client.get("/api/users", headers=h).status_code == 200
    d.put("ayse", [G_VIEW], mail="ayse@corp.test")
    res = directory_sync.resync(ctx)
    assert res["status"] == "ok" and res["roles_changed"] == 1 and res["roles_shrunk"] == 1 and res["denied"] == 0
    assert json.loads(row(ctx, "ayse")["roles_json"]) == ["viewer"]
    r = client.get("/api/users", headers=h)
    assert r.status_code == 403 and r.json()["code"] == "auth.permission_required"
    me = client.get("/api/auth/me", headers=h).json()
    assert me["roles"] == ["viewer"] and me["role"] == "viewer"
    assert sessions.of(ctx).check(sid) is not None          # not signed out, just demoted
    a = audits(ctx)[0]
    assert a["action"] == "users.resync_changed" and a["roles_before"] == ["admin"] and a["roles_after"] == ["viewer"] and a["target"] == "ayse" and a["actor"] == "system"


def test_a_user_who_gains_a_role_gets_it_on_the_next_request(client, ctx, d):
    h, _ = person(ctx, d, "bob", [G_VIEW])
    assert client.post("/api/tokens", json={"name": "t", "role": "viewer", "expires_in_days": 5}, headers={**h, **H}).status_code == 403
    d.put("bob", [G_VIEW, G_OPS])
    res = directory_sync.resync(ctx)
    assert res["roles_changed"] == 1 and res["roles_shrunk"] == 0
    assert client.post("/api/tokens", json={"name": "t", "role": "viewer", "expires_in_days": 5}, headers={**h, **H}).status_code == 200


def test_group_only_change_is_stored_and_audited(ctx, d):
    person(ctx, d, "carol", [G_VIEW])
    d.put("carol", [G_VIEW, "cn=other,ou=g,dc=corp"])
    res = directory_sync.resync(ctx)
    assert res["updated"] == 1 and res["roles_changed"] == 0
    assert "cn=other,ou=g,dc=corp" in json.loads(row(ctx, "carol")["groups_json"])
    a = audits(ctx)[0]
    assert a["action"] == "users.resync_changed" and a["groups_added"] == ["cn=other,ou=g,dc=corp"]


def test_unchanged_run_writes_no_audit_and_no_row_changes(ctx, d):
    person(ctx, d, "carol", [G_VIEW])
    res = directory_sync.resync(ctx)
    assert res["unchanged"] == 1 and res["updated"] == 0 and audits(ctx) == []
    directory_sync.resync(ctx, actor="admin", manual=True)
    assert [a["actor"] for a in audits(ctx, "users.resync")] == ["admin"]        # a manual run leaves a summary entry


# ---- denial: no allowed role / vanished ---------------------------------------------------------------------------------------
def test_user_without_allowed_group_loses_sessions_tokens_and_legacy_jwts(client, ctx, d, settings):
    h, sid = person(ctx, d, "dave", [G_OPS])
    tok = client.post("/api/tokens", json={"name": "ci", "role": "operator", "expires_in_days": 5}, headers={**h, **H}).json()["token"]
    legacy = token_for(settings, "dave", ["operator"])
    assert client.get("/api/certificates", headers={"Authorization": "Bearer " + tok}).status_code == 200
    assert client.get("/api/certificates", headers=legacy).status_code == 200
    d.put("dave", ["cn=nothing,ou=g,dc=corp"])
    res = directory_sync.resync(ctx)
    assert res["denied"] == 1 and res["sessions_revoked"] == 1 and res["tokens_stopped"] == 1
    assert json.loads(row(ctx, "dave")["roles_json"]) == []
    r = client.get("/api/certificates", headers=h)
    assert r.status_code == 401 and r.json()["code"] == "auth.session_revoked"
    r = client.get("/api/certificates", headers={"Authorization": "Bearer " + tok})
    assert r.status_code == 403 and r.json()["code"] == "auth.token_owner_denied"
    r = client.get("/api/certificates", headers=legacy)
    assert r.status_code == 401 and r.json()["code"] == "auth.session_revoked"
    a = audits(ctx)[0]
    assert a["action"] == "users.resync_denied" and a["reason"] == "no_role" and a["roles_after"] == []


def test_user_who_vanished_from_the_directory_is_denied(client, ctx, d):
    h, _ = person(ctx, d, "erin", [G_ADMIN])
    person(ctx, d, "frank", [G_VIEW])
    del d.people["erin"]
    res = directory_sync.resync(ctx)
    assert res["not_found"] == 1 and res["denied"] == 1
    assert client.get("/api/users", headers=h).status_code == 401
    assert audits(ctx)[0]["reason"] == "not_found"
    assert json.loads(row(ctx, "frank")["roles_json"]) == ["viewer"]


def test_a_denied_user_who_is_added_back_gets_roles_again(client, ctx, d):
    person(ctx, d, "gina", [G_OPS])
    d.put("gina", [])
    directory_sync.resync(ctx)
    assert json.loads(row(ctx, "gina")["roles_json"]) == []
    d.put("gina", [G_ADMIN])
    res = directory_sync.resync(ctx)
    assert res["roles_changed"] == 1 and json.loads(row(ctx, "gina")["roles_json"]) == ["admin"]


# ---- failure modes -------------------------------------------------------------------------------------------------------------
def test_unreachable_directory_changes_nothing_and_is_audited_once(client, ctx, d, caplog):
    h, _ = person(ctx, d, "hugo", [G_ADMIN])
    d.down = True
    with caplog.at_level("WARNING", logger="certrotate.directory"):
        r1 = directory_sync.resync(ctx)
        r2 = directory_sync.resync(ctx)
    assert r1["status"] == r2["status"] == "unreachable"
    assert json.loads(row(ctx, "hugo")["roles_json"]) == ["admin"] and client.get("/api/users", headers=h).status_code == 200
    assert len([a for a in audits(ctx) if a["action"] == "users.resync_failed"]) == 1
    assert len([r for r in caplog.records if "unreachable" in r.getMessage()]) == 1
    d.down = False
    assert directory_sync.resync(ctx)["status"] == "ok"
    d.down = True
    directory_sync.resync(ctx)
    assert len([a for a in audits(ctx) if a["action"] == "users.resync_failed"]) == 2      # a new outage is reported again


def test_nobody_found_means_misconfiguration_not_mass_departure(client, ctx, d):
    hs = [person(ctx, d, f"u{i}", [G_ADMIN])[0] for i in range(5)]
    d.people.clear()
    res = directory_sync.resync(ctx)
    assert res["status"] == "aborted"
    assert all(json.loads(row(ctx, f"u{i}")["roles_json"]) == ["admin"] for i in range(5))
    assert client.get("/api/users", headers=hs[0]).status_code == 200
    assert audits(ctx)[0]["action"] == "users.resync_aborted"


def test_only_enabled_ldap_users_are_looked_up(ctx, d):
    person(ctx, d, "ivan", [G_ADMIN])
    person(ctx, d, "judy", [G_ADMIN])
    add_user(ctx, "olga", ["admin"], source="oidc")
    add_user(ctx, "localo", ["admin"], source="local")
    users.of(ctx).set_disabled(row(ctx, "judy"), True, "root")
    d.people.clear()
    d.put("ivan", [G_VIEW])
    res = directory_sync.resync(ctx)
    assert res["checked"] == 1 and res["skipped_disabled"] == 1 and res["skipped_other_source"] >= 2
    assert json.loads(users.of(ctx).find("oidc", "olga")["roles_json"]) == ["admin"]       # SSO roles refresh only at sign-in
    assert json.loads(users.of(ctx).find("local", "localo")["roles_json"]) == ["admin"]
    assert json.loads(row(ctx, "judy")["roles_json"]) == ["admin"]


def test_ldap_off_is_a_no_op(ctx, d):
    person(ctx, d, "ken", [G_ADMIN])
    ctx.repo.kv_set("ldap", {**CFG, "enabled": False}, kind="ldap")
    assert directory_sync.resync(ctx)["status"] == "disabled" and d.searches == 0


def test_ambiguous_filter_match_changes_nobody(ctx, d):
    person(ctx, d, "lena", [G_ADMIN])
    ctx.repo.kv_set("ldap", {**CFG, "user_filter": "(&(objectClass=person)(uid=*))"}, kind="ldap")
    d.put("other", [G_VIEW])
    res = directory_sync.resync(ctx)
    assert res["ambiguous"] >= 1 and json.loads(row(ctx, "lena")["roles_json"]) == ["admin"]


# ---- endpoint + scheduler ------------------------------------------------------------------------------------------------------
def test_resync_endpoint_returns_counts_and_is_admin_only(client, ctx, d, admin, settings):
    person(ctx, d, "mona", [G_ADMIN])
    person(ctx, d, "admin", [G_ADMIN])
    d.put("mona", [G_VIEW], mail="mona@corp.test")
    r = client.post("/api/admin/users/resync", headers={**admin, **H})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok" and body["roles_changed"] == 1 and {"checked", "updated", "denied", "sessions_revoked", "tokens_stopped", "not_found"} <= set(body)
    assert audits(ctx, "users.resync")[0]["actor"] == "admin" and audits(ctx)[0]["actor"] == "admin"
    for roles in (["viewer"], ["operator"], ["approver"]):
        assert client.post("/api/admin/users/resync", headers={**token_for(settings, "x", roles), **H}).status_code == 403
    assert client.post("/api/admin/users/resync", headers=H).status_code == 401


def test_resync_endpoint_error_codes(client, ctx, d, admin):
    add_user(ctx, "admin", ["admin"])
    person(ctx, d, "nina", [G_ADMIN])
    d.down = True
    r = client.post("/api/admin/users/resync", headers={**admin, **H})
    assert r.status_code == 502 and r.json()["code"] == "users.directory_unavailable"
    ctx.repo.kv_set("ldap", {**CFG, "enabled": False}, kind="ldap")
    r = client.post("/api/admin/users/resync", headers={**admin, **H})
    assert r.status_code == 409 and r.json()["code"] == "users.directory_disabled"


def test_scheduler_job_is_registered_by_interval(tmp_path, kube):
    def build(interval):
        s = Settings(auth_mode="local", local_admin_password="x", jwt_secret="x" * 32, data_dir=str(tmp_path / str(interval)), key_algorithm="RSA-2048", ldap_resync_interval=interval)
        return create_app(s, kube, background=False).state.ctx.scheduler
    on, off = build(300), build(0)
    assert "directory-resync" in on.jobs and on.jobs["directory-resync"].interval == 300 and on.jobs["directory-resync"].gate is not None   # leader only
    assert "directory-resync" not in off.jobs
    assert Settings().ldap_resync_interval == 900


# ---- tokens_valid_after / reject_legacy_tokens ----------------------------------------------------------------------------------
def legacy_jwt(settings, name="legacy", roles=("viewer",), age=0):
    now = int(time.time()) - age
    return jwt.encode({"sub": name, "name": name, "roles": list(roles), "src": "ldap", "iat": now, "exp": now + 3600}, settings.jwt_secret, algorithm="HS256")


def test_sign_out_everywhere_ends_session_less_tokens_too(client, ctx, settings):
    add_user(ctx, "olli", ["operator"])
    sid = sessions.of(ctx).create("olli", "ldap", 3600)
    sess = {"Authorization": "Bearer " + auth.issue_token(settings, auth.Principal("olli", "olli", ["operator"], "ldap"), sid)}
    old = {"Authorization": "Bearer " + legacy_jwt(settings, "olli", ["operator"], age=30)}
    assert client.get("/api/certificates", headers=old).status_code == 200
    r = client.post("/api/auth/sessions/revoke-all", json={}, headers={**sess, **H})
    assert r.status_code == 200 and r.json()["legacy_tokens_ended"] is True
    r = client.get("/api/certificates", headers=old)
    assert r.status_code == 401 and r.json()["code"] == "auth.session_revoked"
    assert client.get("/api/certificates", headers=sess).status_code == 401           # the session itself was revoked as before
    # a token that was issued after the stamp (a later sign-in on an old client) works
    users.of(ctx).stamp_tokens("ldap", "olli", now=time.time() - 100)
    assert client.get("/api/certificates", headers={"Authorization": "Bearer " + legacy_jwt(settings, "olli", ["operator"])}).status_code == 200


def test_keep_current_does_not_end_a_session_less_caller(client, ctx, settings):
    add_user(ctx, "pat", ["operator"])
    mine = {"Authorization": "Bearer " + legacy_jwt(settings, "pat", ["operator"], age=5)}
    r = client.post("/api/auth/sessions/revoke-all", json={"except_current": True}, headers={**mine, **H})
    assert r.status_code == 200 and r.json()["legacy_tokens_ended"] is False
    assert client.get("/api/certificates", headers=mine).status_code == 200


def test_admin_actions_stamp_the_user(client, ctx, settings, admin):
    add_user(ctx, "admin", ["admin"])
    uid = add_user(ctx, "quinn", ["viewer"])
    t = {"Authorization": "Bearer " + legacy_jwt(settings, "quinn", age=20)}
    assert client.get("/api/certificates", headers=t).status_code == 200
    assert client.post(f"/api/users/{uid}/sessions/revoke", headers={**admin, **H}).status_code == 200
    assert client.get("/api/certificates", headers=t).json()["code"] == "auth.session_revoked"
    # admin "revoke user sessions" by name, and the totp reset path
    uid2 = add_user(ctx, "rita", ["viewer"])
    t2 = {"Authorization": "Bearer " + legacy_jwt(settings, "rita", age=20)}
    assert client.post("/api/admin/users/rita/sessions/revoke", json={"source": "ldap"}, headers={**admin, **H}).status_code == 200
    assert client.get("/api/certificates", headers=t2).status_code == 401
    uid3 = add_user(ctx, "sam", ["viewer"])
    t3 = {"Authorization": "Bearer " + legacy_jwt(settings, "sam", age=20)}
    assert client.post(f"/api/users/{uid3}/disable", headers={**admin, **H}).status_code == 200
    assert client.get("/api/certificates", headers=t3).status_code == 403             # disabled
    client.post(f"/api/users/{uid3}/enable", headers={**admin, **H})
    assert client.get("/api/certificates", headers=t3).status_code == 401              # and enabling again does not resurrect the old JWT
    assert uid and uid2


def test_stamp_creates_a_row_for_an_unknown_principal_and_other_users_are_unaffected(client, ctx, settings):
    users.of(ctx).stamp_tokens("ldap", "ghost")
    assert users.of(ctx).find("ldap", "ghost") is not None
    ok = {"Authorization": "Bearer " + legacy_jwt(settings, "bystander", age=10)}
    assert client.get("/api/certificates", headers=ok).status_code == 200


def test_reject_legacy_tokens_setting(client, ctx, settings, admin):
    add_user(ctx, "admin", ["admin"])
    h = {**admin, **H}
    assert client.get("/api/settings/security", headers=admin).json()["reject_legacy_tokens"] is False
    assert client.get("/api/certificates", headers=admin).status_code == 200
    r = client.put("/api/settings/security", json={"idle_timeout_minutes": 0, "reject_legacy_tokens": True}, headers=h)
    assert r.status_code == 200 and r.json()["reject_legacy_tokens"] is True
    r = client.get("/api/certificates", headers=admin)
    assert r.status_code == 401 and r.json()["code"] == "auth.legacy_token_rejected"
    # a server-side session still works, and can turn the setting off again
    sid = sessions.of(ctx).create("admin", "ldap", 3600)
    sess = {"Authorization": "Bearer " + auth.issue_token(settings, auth.Principal("admin", "admin", ["admin"], "ldap"), sid), **H}
    assert client.get("/api/certificates", headers=sess).status_code == 200
    # saving other security fields keeps the flag
    assert client.put("/api/settings/security", json={"idle_timeout_minutes": 10}, headers=sess).json()["reject_legacy_tokens"] is True
    assert client.put("/api/settings/security", json={"reject_legacy_tokens": False}, headers=sess).json()["reject_legacy_tokens"] is False
    assert client.get("/api/certificates", headers=admin).status_code == 200
    assert any(a["action"] == "settings.security.updated" and a.get("reject_legacy_tokens") is True for a in ctx.repo.audit_read(50))


def test_api_tokens_are_not_session_less_jwts(client, ctx, settings, admin):
    """crt_ tokens have their own revocation; the legacy switch must not touch them."""
    add_user(ctx, "admin", ["admin"])
    sid = sessions.of(ctx).create("admin", "ldap", 3600)
    sess = {"Authorization": "Bearer " + auth.issue_token(settings, auth.Principal("admin", "admin", ["admin"], "ldap"), sid), **H}
    plain = client.post("/api/tokens", json={"name": "ci", "role": "viewer", "expires_in_days": 3}, headers=sess).json()["token"]
    client.put("/api/settings/security", json={"reject_legacy_tokens": True}, headers=sess)
    assert client.get("/api/certificates", headers={"Authorization": "Bearer " + plain}).status_code == 200
    assert tokens.looks_like_token(plain)


def test_users_table_gets_the_new_column_on_an_existing_database(tmp_path):
    from app.infra.repo import Repo
    repo = Repo(str(tmp_path))
    repo.db.run("CREATE TABLE users (uid TEXT PRIMARY KEY, source TEXT NOT NULL, ukey TEXT NOT NULL, username TEXT NOT NULL, display TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '', dn TEXT NOT NULL DEFAULT '', roles_json TEXT NOT NULL DEFAULT '[]', groups_json TEXT NOT NULL DEFAULT '[]', first_seen DOUBLE PRECISION, last_login DOUBLE PRECISION, login_count INTEGER NOT NULL DEFAULT 0, disabled INTEGER NOT NULL DEFAULT 0, disabled_at DOUBLE PRECISION, disabled_by TEXT NOT NULL DEFAULT '')")
    store = users.Users(repo.db)          # a 0.6.0 table without tokens_valid_after
    assert "tokens_valid_after" in store.columns()
    store.stamp_tokens("ldap", "x", now=5.0)
    assert store.tokens_valid_after("ldap", "x") == 5.0
    users.Users(repo.db)                  # idempotent
