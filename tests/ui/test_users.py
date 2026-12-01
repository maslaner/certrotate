"""Users section and API tokens (demo server: admin/admin123, operator|approver|viewer|ayse with password demo)."""
import json
import urllib.request

from test_mobile import SMALL_JS


def post(base, path, data, token=None):
    h = {"Content-Type": "application/json", "X-CertRotate-CSRF": "1"}
    if token:
        h["Authorization"] = "Bearer " + token
    req = urllib.request.Request(base + path, data=json.dumps(data).encode(), headers=h)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def get(base, path, token):
    req = urllib.request.Request(base + path, headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def user_row(page, username):
    return page.locator("#main table tbody tr").filter(has_text=username)


def test_admin_sees_users_menu_and_list(make_session):
    for u in ("operator", "viewer"):
        make_session(u)          # signing in is what makes a user known
    s = make_session("admin")
    s.goto("dashboard")
    s.page.get_by_role("link", name="Users", exact=True).click()
    s.ready()
    assert s.page.inner_text("#main h1").strip() == "Users"
    body = s.page.inner_text("#main table")
    assert "operator" in body.lower() and "viewer" in body.lower() and "admin" in body.lower()
    assert s.page.locator("#main table").first.get_attribute("aria-label") == "Signed-in users"
    assert s.page.locator("#main th[aria-sort]").count() >= 5
    assert s.page.locator("#main th[aria-sort=ascending]").count() == 1
    assert "Break-glass" in user_row(s.page, "admin").first.inner_text()
    assert s.problems == []


def test_search_filter_sort(make_session):
    make_session("operator"), make_session("viewer")
    s = make_session("admin")
    s.goto("users")
    s.page.get_by_label("Search name, user name, e-mail or group").fill("viewer")
    s.page.wait_for_function("() => document.querySelectorAll('#main tbody tr').length === 1")
    assert "viewer" in s.page.inner_text("#main tbody").lower()
    s.page.get_by_label("Search name, user name, e-mail or group").fill("")
    s.page.wait_for_function("() => document.querySelectorAll('#main tbody tr').length > 1")
    s.page.get_by_role("button", name="Last sign-in").click()
    s.page.wait_for_function("() => document.querySelector('th[aria-sort=descending]')")
    assert "Last sign-in" in s.page.locator("th[aria-sort=descending]").inner_text()
    s.page.get_by_role("button", name="Last sign-in").click()
    s.page.wait_for_function("() => document.querySelector('th[aria-sort=ascending]')")


def test_non_admins_get_no_menu_and_403(make_session):
    for u in ("viewer", "operator", "approver"):
        s = make_session(u)
        s.goto("dashboard")
        assert s.page.get_by_role("link", name="Users", exact=True).count() == 0
        st, body = s.api("get", "/api/users")
        assert st == 403 and body["code"] == "auth.permission_required"
        assert s.api("get", "/api/users/directory")[0] == 403 and s.api("get", "/api/users/tokens")[0] == 403
        s.problems.clear()
        s.goto("users")
        assert "administrator" in s.page.inner_text("#main").lower()
        assert s.page.locator("#main table").count() == 0


def test_disable_flow(make_session, server):
    victim = make_session("ayse")
    st, _ = victim.api("get", "/api/certificates")
    assert st == 200
    admin = make_session("admin")
    admin.goto("users")
    r = user_row(admin.page, "ayse")
    r.get_by_role("button", name="More actions for ayse").click()
    admin.page.get_by_role("menuitem", name="Disable").click()
    dlg = admin.page.get_by_role("dialog")
    assert "Disable ayse?" in dlg.inner_text()
    try:
        dlg.get_by_role("button", name="Disable").click()
        admin.page.wait_for_function("() => [...document.querySelectorAll('#main tbody tr')].some(r => r.textContent.includes('ayse') && r.textContent.includes('Disabled'))")
        # existing session is gone, login is refused with the coded error
        st, body = victim.api("get", "/api/certificates")
        assert st in (401, 403) and body["code"] in ("auth.user_disabled", "auth.session_revoked")
        st, body = post(server, "/api/auth/login", {"username": "ayse", "password": "demo"})
        assert st == 403 and body["code"] == "auth.user_disabled"
        # the login page tells the person why
        s2 = make_session("ayse", login=False)
        s2.page.goto(server + "/#/login")
        s2.page.wait_for_selector("input[type=password]")
        s2.page.locator("input[autocomplete=username], #login-user").first.fill("ayse")
        s2.page.locator("input[type=password]").fill("demo")
        s2.page.locator("button[type=submit]").first.click()
        s2.page.wait_for_selector("text=This account is disabled")
        # break-glass admin has no disable entry
        user_row(admin.page, "admin").first.get_by_role("button", name="More actions for admin").click()
        assert admin.page.get_by_role("menuitem", name="Disable").count() == 0
        admin.page.keyboard.press("Escape")
        assert [a for a in admin.api("get", "/api/audit?action=users.*&limit=20")[1] if a["action"] == "users.disabled"]
        assert admin.api("post", f"/api/users/{_uid(admin, 'admin')}/disable")[1]["code"] == "users.break_glass"
    finally:
        uid = _uid(admin, "ayse")
        admin.api("post", f"/api/users/{uid}/enable")
    assert post(server, "/api/auth/login", {"username": "ayse", "password": "demo"})[0] == 200


def _uid(s, name):
    st, res = s.api("get", f"/api/users?q={name}")
    return next(u["uid"] for u in res["items"] if u["username"] == name)


def test_permissions_drawer_explains_roles(make_session):
    make_session("ayse")
    s = make_session("admin")
    s.goto("users")
    user_row(s.page, "ayse").get_by_role("button", name="Effective permissions of ayse").click()
    dlg = s.page.get_by_role("dialog")
    dlg.wait_for()
    txt = dlg.inner_text()
    assert "Permissions of" in txt and "Operator" in txt and "Approver" in txt and "Granted" in txt
    assert "local account" in txt
    assert dlg.get_by_role("heading", name="Operator").count() >= 1
    s.page.keyboard.press("Escape")
    assert s.page.get_by_role("dialog").count() == 0


def test_directory_tab_only_with_ldap(make_session):
    s = make_session("admin")
    s.goto("users")
    assert s.page.get_by_role("link", name="Directory").count() == 0
    assert s.api("get", "/api/users/directory")[1]["code"] == "users.directory_disabled"


def test_users_pages_phone_layout_and_a11y(make_session):
    make_session("operator")
    s = make_session("admin", viewport=(390, 844))
    for r in ("users", "users/tokens"):
        s.goto(r)
        assert s.page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0, r
        assert s.page.evaluate(SMALL_JS) == [], r
    s.goto("users")
    t = s.page.locator("#main table.table").first
    assert t.evaluate("el => getComputedStyle(el.tBodies[0].rows[0]).display") in ("flex", "block")
    assert s.problems == []


def test_token_lifecycle_in_the_profile_page(make_session, server):
    s = make_session("operator")
    s.goto("profile")
    assert s.page.get_by_role("heading", name="API tokens").count() == 1
    s.page.get_by_role("button", name="Create token").click()
    dlg = s.page.get_by_role("dialog")
    dlg.get_by_label("Name").fill("ci-pipeline")
    dlg.get_by_label("Valid for (days)").fill("30")
    dlg.get_by_label("Allowed addresses").fill("127.0.0.0/8")
    dlg.get_by_role("button", name="Create token").click()
    dlg = s.page.get_by_role("dialog")
    dlg.get_by_role("heading", name="Token created").wait_for()
    tok = dlg.locator("pre code").inner_text().strip()
    assert tok.startswith("crt_") and "shown only once" in dlg.inner_text()
    dlg.get_by_role("button", name="I have copied it").click()
    rowel = s.page.locator("table[aria-label='API tokens'] tbody tr").filter(has_text="ci-pipeline")
    rowel.wait_for()
    assert "Active" in rowel.inner_text() and "127.0.0.0/8" in rowel.inner_text() and tok[-6:] not in s.page.inner_text("#main")
    # the plaintext works as a Bearer token with the token's role and nothing more
    st, me = get(server, "/api/auth/me", tok)
    assert st == 200 and me["username"] == "operator" and me["roles"] == ["operator"]
    assert get(server, "/api/settings/ldap", tok)[0] == 403
    assert post(server, "/api/tokens", {"name": "x", "role": "viewer", "expires_in_days": 5}, tok)[1]["code"] == "token.not_allowed"
    # admin overview, then revoke from the profile
    a = make_session("admin")
    a.goto("users/tokens")
    arow = a.page.locator("#main tbody tr").filter(has_text="ci-pipeline")
    assert "operator" in arow.inner_text() and "Active" in arow.inner_text() and "127.0.0.0/8" in arow.inner_text()
    s.page.get_by_role("button", name="Revoke token ci-pipeline").click()
    s.page.get_by_role("dialog").get_by_role("button", name="Revoke").click()
    s.page.wait_for_selector("table[aria-label='API tokens'] >> text=Revoked")
    st, body = get(server, "/api/auth/me", tok)
    assert st == 401 and body["code"] == "auth.token_revoked"


def test_token_form_validation_and_role_choices(make_session):
    s = make_session("operator")
    s.goto("profile")
    s.page.get_by_role("button", name="Create token").click()
    dlg = s.page.get_by_role("dialog")
    dlg.get_by_label("Valid for (days)").fill("400")
    dlg.get_by_role("button", name="Create token").click()
    dlg.get_by_text("Enter a name").wait_for()
    assert dlg.get_by_text("whole number from 1 to 365").count() == 1
    dlg.get_by_role("combobox", name="Role").click()
    opts = s.page.locator(".select-opt").all_inner_texts()
    assert "Administrator" not in opts and "Approver" not in opts and "Operator" in opts and "Viewer" in opts
    s.page.keyboard.press("Escape")


def test_viewer_has_no_token_creation(make_session):
    s = make_session("viewer")
    s.goto("profile")
    assert s.page.get_by_role("heading", name="API tokens").count() == 0
    st, body = s.api("post", "/api/tokens", {"name": "x", "role": "viewer", "expires_in_days": 5})
    assert st == 403 and body["code"] == "token.not_permitted"
