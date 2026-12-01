"""Users > Directory in the browser against a real OpenLDAP (slapd), configured on the shared demo server and switched off again afterwards."""
import importlib.util
import json
import shutil
import sys
import urllib.request
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
_spec = importlib.util.spec_from_file_location("ldap_real_fixtures", BACKEND / "tests" / "test_ldap_real.py")
_real = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_real)
pki, slapd = _real.pki, _real.slapd          # noqa: F811  (fixtures: throw-away CA and a seeded slapd)

pytestmark = pytest.mark.skipif(not _real.SLAPD or not shutil.which("ldapadd"), reason="slapd / ldap-utils not installed")


def post(base, path, data):
    req = urllib.request.Request(base + path, data=json.dumps(data).encode(), headers={"Content-Type": "application/json", "X-CertRotate-CSRF": "1"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


@pytest.fixture
def ldap_on(make_session, slapd, pki):  # noqa: F811
    admin = make_session("admin")
    cfg = {"enabled": True, "url": f"ldaps://127.0.0.1:{slapd['tls']}", "ca_pem": (pki / "ca.pem").read_text(), "verify": True, "bind_dn": "cn=admin,dc=corp,dc=test", "bind_password": "svcpass",
           "user_base": "ou=people,dc=corp,dc=test", "user_filter": "(&(objectClass=inetOrgPerson)(uid={username}))", "group_attr": "memberOf", "display_attr": "displayName",
           "admin_groups": "cert-admins", "viewer_groups": "cert-viewers"}
    st, _ = admin.api("put", "/api/settings/ldap", cfg)
    assert st == 200
    try:
        yield admin
    finally:
        admin.api("put", "/api/settings/ldap", {"enabled": False})


def test_directory_tab_lists_roles_and_denied_and_drives_disable(ldap_on, make_session, server):
    s = ldap_on
    s.goto("users")
    s.page.get_by_role("link", name="Directory").click()
    s.page.wait_for_selector("#main table[aria-label='Directory']")
    table = s.page.locator("#main table[aria-label='Directory']")
    rows = {r.split("\t")[0]: r for r in (x.inner_text() for x in table.locator("tbody tr").all())}
    text = table.inner_text()
    assert "ayse" in text and "mehmet" in text and "nobody" in text
    ayse = table.locator("tbody tr").filter(has_text="ayse")
    assert "Administrator" in ayse.inner_text() and "No" in ayse.inner_text()
    assert "Viewer" in table.locator("tbody tr").filter(has_text="mehmet").inner_text()
    assert "Denied" in table.locator("tbody tr").filter(has_text="nobody").inner_text()
    assert rows
    s.page.get_by_label("Search the directory by name, uid or e-mail").fill("ayse")
    s.page.wait_for_function("() => document.querySelectorAll('#main table[aria-label=Directory] tbody tr').length === 1")
    # injection text is searched literally and finds nothing
    s.page.get_by_label("Search the directory by name, uid or e-mail").fill("*)(uid=*")
    s.page.wait_for_selector("text=No directory users found")
    s.page.get_by_label("Search the directory by name, uid or e-mail").fill("ayse")
    s.page.wait_for_function("() => document.querySelectorAll('#main table[aria-label=Directory] tbody tr').length === 1")
    s.page.get_by_role("button", name="Effective permissions of ayse").click()
    dlg = s.page.get_by_role("dialog")
    assert "cn=cert-admins,ou=groups,dc=corp,dc=test" in dlg.inner_text() and "Granted" in dlg.inner_text()
    s.page.keyboard.press("Escape")
    # disable a person who never signed in, in advance; the login is then refused with the coded error
    s.page.get_by_label("Search the directory by name, uid or e-mail").fill("mehmet")
    s.page.wait_for_function("() => document.querySelectorAll('#main table[aria-label=Directory] tbody tr').length === 1")
    try:
        s.page.get_by_role("button", name="Disable mehmet").click()
        s.page.get_by_role("dialog").get_by_role("button", name="Disable").click()
        s.page.wait_for_selector("#main tbody tr:has-text('mehmet'):has-text('Disabled')")
        st, body = post(server, "/api/auth/login", {"username": "mehmet", "password": "mehmet-pass"})
        assert st == 403 and body["code"] == "auth.user_disabled"
    finally:
        st, res = s.api("get", "/api/users?q=mehmet")
        for u in res["items"]:
            s.api("post", f"/api/users/{u['uid']}/enable")
    assert post(server, "/api/auth/login", {"username": "mehmet", "password": "mehmet-pass"})[0] == 200
    assert s.problems == [] or all("403" in p or "401" in p for p in s.problems)
