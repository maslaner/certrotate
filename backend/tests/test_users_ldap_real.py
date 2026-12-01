# ruff: noqa: F811
"""Users > Directory and login bookkeeping against a real OpenLDAP (slapd with the memberOf overlay). Skipped without slapd / ldap-utils."""
import subprocess

import pytest

from app.infra import ldap as directory
from tests.test_ldap_real import LDIF, SLAPD, cfg_for, pki, slapd  # noqa: F401  (fixtures)

pytestmark = pytest.mark.skipif(not SLAPD or not __import__("shutil").which("ldapadd") or not LDIF.exists(), reason="slapd / ldap-utils not installed")
H = {"X-CertRotate-CSRF": "1"}
EXTRA = 30


@pytest.fixture(scope="module")
def populated(slapd):  # noqa: F811
    users = []
    for i in range(1, EXTRA + 1):
        users.append(f"dn: uid=u{i:02d},ou=people,dc=corp,dc=test\nobjectClass: inetOrgPerson\nuid: u{i:02d}\ncn: User {i:02d}\nsn: U{i:02d}\nmail: u{i:02d}@corp.test\nuserPassword: pw{i:02d}\n")
    users.append("dn: uid=star,ou=people,dc=corp,dc=test\nobjectClass: inetOrgPerson\nuid: star\ncn: Star * (literal) \\ user\nsn: S\nmail: star@corp.test\nuserPassword: pwstar\n")
    members = "".join(f"member: uid=u{i:02d},ou=people,dc=corp,dc=test\n" for i in range(1, 11))
    mod = "dn: cn=cert-viewers,ou=groups,dc=corp,dc=test\nchangetype: modify\nadd: member\n" + members
    base = ["-x", "-H", f"ldap://127.0.0.1:{slapd['plain']}", "-D", "cn=admin,dc=corp,dc=test", "-w", "svcpass"]
    subprocess.run(["ldapadd", *base], input="\n".join(users).encode(), check=True, capture_output=True)
    subprocess.run(["ldapmodify", *base], input=mod.encode(), check=True, capture_output=True)
    return slapd


def store_cfg(ctx, populated, pki, **kw):
    cfg = {"enabled": True, "url": f"ldaps://127.0.0.1:{populated['tls']}", "ca_pem": (pki / "ca.pem").read_text(), "bind_dn": "cn=admin,dc=corp,dc=test", "bind_password": "svcpass",
           "user_base": "ou=people,dc=corp,dc=test", "user_filter": "(&(objectClass=inetOrgPerson)(|(uid={username})(mail={username})))", "group_attr": "memberOf", "display_attr": "displayName",
           "admin_groups": ["cert-admins"], "viewer_groups": ["cert-viewers"], **kw}
    ctx.repo.kv_set("ldap", cfg, kind="ldap")


@pytest.fixture
def directory_app(client, ctx, populated, pki):
    store_cfg(ctx, populated, pki)
    return client


def browse(client, admin, **q):
    r = client.get("/api/users/directory", params=q, headers=admin)
    assert r.status_code == 200, r.text
    return r.json()


def names(res):
    return [i["username"] for i in res["items"]]


def test_browse_lists_everyone_with_roles_and_denied_flag(directory_app, admin):
    res = browse(directory_app, admin, size=200)
    assert res["total"] == 3 + EXTRA + 1 and res["truncated"] is False and res["page"] == 1
    by = {i["username"]: i for i in res["items"]}
    assert by["ayse"]["role"] == "admin" and by["ayse"]["roles"] == ["admin"] and not by["ayse"]["denied"] and by["ayse"]["email"] == "ayse@corp.test"
    assert by["ayse"]["display"] == "Ayşe Yılmaz" and by["ayse"]["groups_count"] == 1
    assert by["mehmet"]["role"] == "viewer" and by["u05"]["role"] == "viewer"
    # in no allowed group -> flagged, no role
    assert by["nobody"]["denied"] is True and by["nobody"]["role"] == "" and by["u20"]["denied"] is True
    assert all(i["logged_in"] is False for i in res["items"])
    assert names(res) == sorted(names(res))
    assert res["base"] == "ou=people,dc=corp,dc=test" and res["mapping_configured"] is True


def test_paging_covers_everything_exactly_once(directory_app, admin):
    seen = []
    first = browse(directory_app, admin, size=10)
    assert first["pages"] == 4 and first["total"] == 34
    for p in range(1, first["pages"] + 1):
        page = browse(directory_app, admin, size=10, page=p)
        assert len(page["items"]) <= 10
        seen += names(page)
    assert len(seen) == 34 and len(set(seen)) == 34
    assert browse(directory_app, admin, size=10, page=99)["items"] == []
    assert browse(directory_app, admin, size=5000)["size"] == 200          # never more than 200 per page


def test_search_by_name_uid_and_mail(directory_app, admin):
    assert names(browse(directory_app, admin, q="ayse")) == ["ayse"]
    assert names(browse(directory_app, admin, q="Yılmaz")) == ["ayse"]           # displayName / cn
    assert names(browse(directory_app, admin, q="mehmet@")) == []                # mehmet has no mail
    assert names(browse(directory_app, admin, q="u1@")) == []
    assert browse(directory_app, admin, q="@corp.test")["total"] == 1 + EXTRA + 1   # everyone with a mail
    assert names(browse(directory_app, admin, q="U07")) == ["u07"]                # case-insensitive
    assert browse(directory_app, admin, q="no-such-person")["items"] == []


@pytest.mark.parametrize("evil", ["*", "*)(uid=*", "ayse)(uid=mehmet", "ayse*)(|(uid=*", "\\", "\\2a", ")(", "*))(|(objectClass=*", "a" * 100])
def test_filter_injection_is_inert(directory_app, admin, evil):
    res = directory_app.get("/api/users/directory", params={"q": evil, "size": 200}, headers=admin)
    assert res.status_code == 200, res.text
    got = names(res.json())
    # only the one entry whose cn really contains a backslash / star may match the literal text; nothing may "match everything"
    assert len(got) <= 1 and set(got) <= {"star"}


def test_literal_star_and_backslash_find_only_the_entry_that_has_them(directory_app, admin):
    assert names(browse(directory_app, admin, q="*")) == ["star"]
    assert names(browse(directory_app, admin, q="(literal)")) == ["star"]
    assert names(browse(directory_app, admin, q="\\")) == ["star"]


@pytest.mark.parametrize("q", ["\x00", "ayse\x00", "a\nb", "\x7f"])
def test_control_characters_are_refused(directory_app, admin, q):
    r = directory_app.get("/api/users/directory", params={"q": q}, headers=admin)
    assert r.status_code == 422 and r.json()["code"] == "users.query_invalid"


def test_query_length_limit(directory_app, admin):
    r = directory_app.get("/api/users/directory", params={"q": "a" * 101}, headers=admin)
    assert r.status_code == 422 and r.json()["code"] == "users.query_too_long"


def test_cap_marks_results_as_truncated(slapd, pki, populated):  # noqa: F811
    cfg = cfg_for(populated, pki, user_filter="(&(objectClass=inetOrgPerson)(uid={username}))")
    res = directory.browse_users(cfg, "", 0, 50, cap=10)
    assert res["truncated"] is True and res["total"] == 10 and len(res["entries"]) == 10
    full = directory.browse_users(cfg, "", 0, 500, cap=100)
    assert full["truncated"] is False and full["total"] == 34
    # tiny internal page size: the RFC 2696 loop must still return every entry
    c = directory.default_factory(cfg)
    assert directory.open_bound(c, cfg)
    info = {}
    rows = directory.search_paged(c, cfg["user_base"], directory.list_filter(cfg), ["uid"], page=3, limit=1000, info=info)
    c.unbind()
    assert len(rows) == 34 and "size_limit" not in info


def test_browse_marks_logged_in_disabled_and_blocks_login(directory_app, admin, ctx):
    c = directory_app
    r = c.post("/api/auth/login", json={"username": "ayse", "password": "ayse-pass"}, headers=H)
    assert r.status_code == 200 and r.json()["user"]["roles"] == ["admin"]
    row = next(i for i in c.get("/api/users", params={"q": "ayse"}, headers=admin).json()["items"] if i["source"] == "ldap")
    assert row["email"] == "ayse@corp.test" and row["groups_count"] == 1 and row["login_count"] == 1 and row["role"] == "admin" and row["sessions"] == 1 and row["totp"] is False
    d = {i["username"]: i for i in browse(c, admin, size=200)["items"]}
    assert d["ayse"]["logged_in"] is True and d["ayse"]["last_login"] and d["mehmet"]["logged_in"] is False
    detail = c.get(f"/api/users/{row['uid']}/permissions", headers=admin).json()
    assert detail["basis"] == "mapping" and detail["groups"] == ["cn=cert-admins,ou=groups,dc=corp,dc=test"]
    assert {x["role"]: x for x in detail["role_details"]}["admin"]["via"] == ["cn=cert-admins,ou=groups,dc=corp,dc=test"]
    # a second spelling of the same directory person gets its own row, but the same DN
    assert c.post("/api/auth/login", json={"username": "ayse@corp.test", "password": "ayse-pass"}, headers=H).status_code == 200
    # disable: both spellings are refused with the coded error, existing sessions end
    assert c.post(f"/api/users/{row['uid']}/disable", headers={**admin, **H}).json()["disabled"] is True
    for who in ("ayse", "ayse@corp.test"):
        r = c.post("/api/auth/login", json={"username": who, "password": "ayse-pass"}, headers=H)
        assert r.status_code == 403 and r.json()["code"] == "auth.user_disabled", who
    assert c.get("/api/auth/me").status_code in (401, 403)          # the cookie session from the first login is gone
    d = {i["username"]: i for i in browse(c, admin, size=200)["items"]}
    assert d["ayse"]["disabled"] is True
    assert c.post(f"/api/users/{row['uid']}/enable", headers={**admin, **H}).json()["disabled"] is False
    assert c.post("/api/auth/login", json={"username": "ayse", "password": "ayse-pass"}, headers=H).status_code == 200


def test_disable_in_advance_from_the_directory(directory_app, admin):
    c = directory_app
    item = next(i for i in browse(c, admin, q="mehmet")["items"])
    stub = c.post("/api/users", json={"source": "ldap", "username": item["username"], "display": item["display"], "email": item["email"], "dn": item["dn"]}, headers={**admin, **H}).json()
    assert stub["login_count"] == 0 and stub["uid"] == item["uid"]
    assert c.post(f"/api/users/{stub['uid']}/disable", headers={**admin, **H}).json()["disabled"] is True
    r = c.post("/api/auth/login", json={"username": "mehmet", "password": "mehmet-pass"}, headers=H)
    assert r.status_code == 403 and r.json()["code"] == "auth.user_disabled"
    assert browse(c, admin, q="mehmet")["items"][0]["disabled"] is True
    assert c.post("/api/users", json={"source": "oidc", "username": "x"}, headers={**admin, **H}).json()["code"] == "users.stub_invalid"


def test_user_in_no_allowed_group_cannot_log_in_and_is_flagged(directory_app, admin):
    r = directory_app.post("/api/auth/login", json={"username": "nobody", "password": "nobody-pass"}, headers=H)
    assert r.status_code == 401 and r.json()["code"] == "auth.denied"
    assert next(i for i in browse(directory_app, admin, q="nobody")["items"])["denied"] is True


def test_bad_service_credentials_give_a_coded_error(client, ctx, admin, populated, pki):
    store_cfg(ctx, populated, pki, bind_password="wrong")
    r = client.get("/api/users/directory", headers=admin)
    assert r.status_code == 502 and r.json()["code"] == "users.directory_unavailable"


def test_empty_mapping_means_everyone_is_viewer(client, ctx, admin, populated, pki):
    store_cfg(ctx, populated, pki, admin_groups=[], viewer_groups=[])
    res = browse(client, admin, size=200)
    assert all(i["role"] == "viewer" and not i["denied"] for i in res["items"]) and res["mapping_configured"] is False


def test_directory_search_is_audited_and_users_only_for_admins(directory_app, admin, ctx, settings):
    browse(directory_app, admin, q="ayse")
    assert any(a["action"] == "users.directory_search" and a["query"] == "ayse" for a in ctx.repo.audit_read(20))
    from tests.conftest import token_for
    assert directory_app.get("/api/users/directory", headers=token_for(settings, "v", ["viewer"])).status_code == 403
