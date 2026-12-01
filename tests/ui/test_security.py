"""Profile / security page, TOTP enrolment and login, session revocation, SSO button and settings (demo server)."""
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.services import totp  # noqa: E402

from conftest import Session  # noqa: E402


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
        return e.code, None


def code_for(secret, ahead=0):
    return totp.code_at(secret, int(time.time() // 30) + ahead)


def test_profile_page_shows_account_sessions_and_totp(make_session):
    s = make_session("viewer")
    s.goto("profile")
    assert s.page.inner_text("#main h1").strip() == "Profile and security"
    assert "viewer" in s.page.inner_text("#main dl")
    row = s.page.locator("table[aria-label='Active sessions'] tbody tr").first
    assert "This session" in row.inner_text()
    assert row.get_by_role("button", name="Revoke").count() == 0          # the current session has no revoke button
    assert s.page.get_by_role("button", name="Set up").is_visible()
    assert s.problems == []


def test_user_menu_links_to_profile(make_session):
    s = make_session("operator")
    s.goto("dashboard")
    s.page.click(".user-btn")
    s.page.get_by_role("menuitem", name="Profile and security").click()
    s.page.wait_for_function("location.hash === '#/profile'")
    s.ready()
    assert "Profile and security" in s.page.inner_text("#main h1")


def test_turkish_profile_has_no_missing_keys(make_session):
    s = make_session("viewer", locale="tr-TR")
    s.goto("profile")
    text = s.page.inner_text("#main")
    assert "Etkin oturumlar" in text and "İki adımlı doğrulama" in text and "Bu oturum" in text
    assert not re.search(r"\b(prof|sec|sso)\.[a-z_]+", text), text


def test_revoke_other_session_from_the_page(make_session, server):
    s = make_session("operator")
    st, body = post(server, "/api/auth/login", {"username": "operator", "password": "demo"})
    other_token = body["token"]
    s.goto("profile")
    rows = s.page.locator("table[aria-label='Active sessions'] tbody tr")
    s.page.wait_for_function("document.querySelectorAll(\"table[aria-label='Active sessions'] tbody tr\").length >= 2")
    other = s.page.locator("table[aria-label='Active sessions'] tbody tr:not(:has-text('This session'))").first
    other.get_by_role("button", name="Revoke").click()
    s.page.wait_for_selector(".toast:has-text('Session revoked')")
    assert get(server, "/api/auth/me", other_token)[0] == 401
    assert s.page.locator("table[aria-label='Active sessions'] tbody tr:not(:has-text('This session'))").count() == 0 or rows.count() >= 1
    st, me = s.api("get", "/api/auth/me")
    assert st == 200


def test_sign_out_other_sessions_button(make_session, server):
    s = make_session("viewer")
    toks = [post(server, "/api/auth/login", {"username": "viewer", "password": "demo"})[1]["token"] for _ in range(2)]
    s.goto("profile")
    s.page.get_by_role("button", name="Sign out other sessions").click()
    s.page.wait_for_selector(".toast:has-text('other session')")
    assert all(get(server, "/api/auth/me", t)[0] == 401 for t in toks)
    assert s.api("get", "/api/auth/me")[0] == 200


def test_totp_enrol_login_and_disable(make_session, browser, server):
    user = "approver"
    s = make_session(user)
    try:
        s.goto("profile")
        s.page.get_by_role("button", name="Set up").click()
        img = s.page.locator("img.totp-qr")
        img.wait_for()
        assert img.get_attribute("src").startswith("data:image/svg+xml;base64,") and img.get_attribute("alt")
        assert img.evaluate("el => el.complete && el.naturalWidth > 0")           # the SVG really decodes
        secret = s.page.inner_text("#totp-secret").strip()
        s.page.get_by_label("Code", exact=True).fill("000000")
        s.page.get_by_role("button", name="Turn on").click()
        s.page.wait_for_selector("#totp-error:not([hidden])")
        assert "wrong" in s.page.inner_text("#totp-error")
        s.page.get_by_label("Code", exact=True).fill(code_for(secret))
        s.page.get_by_role("button", name="Turn on").click()
        s.page.wait_for_selector("ul.recovery-codes li")
        codes = [li.inner_text().strip() for li in s.page.locator("ul.recovery-codes li").all()]
        assert len(codes) == 10 and all(re.fullmatch(r"[a-z0-9]{5}-[a-z0-9]{5}", c) for c in codes)
        s.page.get_by_role("button", name="I have saved them").click()
        s.page.wait_for_selector('text="Off"', state="detached")
        assert "On" in s.page.inner_text("#main")

        # fresh browser: password, then the code step
        t = Session(browser, server, user, login=False)
        p = t.page
        p.goto(server + "/")
        p.fill("#login-user", user)
        p.fill("input[type=password]", "demo")
        p.click("button[type=submit]")
        p.wait_for_selector("#login-code")
        assert "Two-factor" in p.inner_text(".login-step")
        p.fill("#login-code", "123456")
        p.click("button[type=submit]")
        p.wait_for_selector(".login-error:not([hidden])")
        assert "wrong or was already used" in p.inner_text(".login-error")
        p.fill("#login-code", code_for(secret, 1))
        p.click("button[type=submit]")
        p.wait_for_selector("#main h1")
        t.close()

        # turn it off with a recovery code
        s.goto("profile")
        s.page.get_by_role("button", name="Turn off").click()
        s.page.locator(".modal input").fill(codes[0])
        s.page.locator(".modal-foot").get_by_role("button", name="Turn off").click()
        s.page.wait_for_selector(".toast:has-text('Two-factor verification is off')")
    finally:
        # leave the shared demo user the way other tests expect it
        tok = post(server, "/api/auth/login", {"username": user, "password": "demo"})[1]
        if tok.get("mfa_required"):
            admin = post(server, "/api/auth/login", {"username": "admin", "password": "admin123"})[1]["token"]
            req = urllib.request.Request(server + f"/api/admin/users/local/{user}/totp", method="DELETE", headers={"Authorization": "Bearer " + admin, "X-CertRotate-CSRF": "1"})
            urllib.request.urlopen(req, timeout=15).read()


def test_login_page_offers_sso_and_explains_errors(browser, server, make_session):
    admin = make_session("admin")
    try:
        assert admin.api("put", "/api/settings/oidc", {"enabled": True, "issuer": "https://idp.example.test/realms/corp", "client_id": "certrotate", "label": "Test SSO"})[0] == 200
        t = Session(browser, server, "admin", login=False)
        p = t.page
        p.goto(server + "/?sso_error=denied")
        p.wait_for_selector("#login-sso")
        link = p.locator("#login-sso")
        assert link.get_attribute("href") == "/api/auth/oidc/login" and link.inner_text().strip() == "Sign in with Test SSO"
        assert "not a member of any group" in p.inner_text(".login-error")
        assert "sso_error" not in p.url                      # the code is removed from the address bar after it was shown
        assert p.locator("#login-user").is_visible()          # break-glass password form stays
        t.close()
    finally:
        admin.api("put", "/api/settings/oidc", {"enabled": False})
    t = Session(browser, server, "admin", login=False)
    t.page.goto(server + "/")
    t.page.wait_for_selector("#login-user")
    assert t.page.locator("#login-sso").count() == 0
    t.close()


def test_sso_settings_page_test_button_reports_unreachable(make_session):
    s = make_session("admin")
    s.goto("settings/sso")
    s.page.get_by_label("Issuer URL").fill("http://127.0.0.1:1/realms/none")
    s.page.get_by_role("button", name="Test provider").click()
    s.page.wait_for_selector(".steps-result li")
    assert "The provider test failed." in s.page.inner_text("#main")
    assert "Discovery document" in s.page.inner_text(".steps-result")


def test_sso_settings_save_roundtrip_hides_secret(make_session):
    s = make_session("admin")
    try:
        s.goto("settings/sso")
        s.page.get_by_label("Issuer URL").fill("https://idp.example.test/realms/corp")
        s.page.get_by_label("Client ID").fill("certrotate")
        s.page.get_by_label("Client secret").fill("super-secret-value")
        s.page.get_by_role("button", name="Save").click()
        s.page.wait_for_selector(".toast:has-text('Saved')")
        st, cfg = s.api("get", "/api/settings/oidc")
        assert cfg["issuer"].endswith("/realms/corp") and cfg["has_client_secret"] is True and "super-secret-value" not in json.dumps(cfg)
        s.goto("settings/sso")
        assert s.page.get_by_label("Client secret").input_value() == ""
        assert "stored" in s.page.inner_text("#main")
    finally:
        s.api("put", "/api/settings/oidc", {"issuer": "", "client_id": "", "enabled": False})


def test_security_settings_idle_timeout_and_sessions_table(make_session, server):
    s = make_session("admin")
    try:
        post(server, "/api/auth/login", {"username": "viewer", "password": "demo"})
        s.goto("settings/security")
        s.page.get_by_label("Idle timeout (minutes)").fill("45")
        s.page.get_by_role("button", name="Save").click()
        s.page.wait_for_selector(".toast:has-text('Saved')")
        assert s.api("get", "/api/settings/security")[1]["idle_timeout_minutes"] == 45
        s.goto("settings/security")
        assert s.page.get_by_label("Idle timeout (minutes)").input_value() == "45"
        table = s.page.locator("table[aria-label='Active sessions of all users']")
        assert "viewer" in table.inner_text() and "This session" in table.inner_text()
        assert s.page.get_by_role("switch", name="Require two-factor verification for administrators").is_visible()
    finally:
        s.api("put", "/api/settings/security", {"idle_timeout_minutes": 0, "totp_enforce_admin": False})


def test_admin_can_sign_out_a_user_from_the_security_page(make_session, server):
    s = make_session("admin")
    tok = post(server, "/api/auth/login", {"username": "viewer", "password": "demo"})[1]["token"]
    s.goto("settings/security")
    row = s.page.locator("table[aria-label='Active sessions of all users'] tbody tr:has-text('viewer')").first
    row.get_by_role("button", name=re.compile("Sign out user")).click()
    s.page.wait_for_selector(".toast:has-text('signed out')")
    assert get(server, "/api/auth/me", tok)[0] == 401


def test_idle_timeout_ends_the_ui_session(make_session, server):
    s = make_session("viewer")
    admin = make_session("admin")
    try:
        admin.api("put", "/api/settings/security", {"idle_timeout_minutes": 1})
        s.goto("dashboard")
        # backdate activity in the database the server uses
        import sqlite3
        from conftest import SERVER_DB_DIR
        db = sqlite3.connect(SERVER_DB_DIR["path"] + "/certrotate.db", timeout=30)
        db.execute("UPDATE sessions SET last_seen = last_seen - 600 WHERE username='viewer'")
        db.commit()
        db.close()
        s.page.reload()
        s.page.wait_for_selector("#login-user", timeout=20000)
    finally:
        admin.api("put", "/api/settings/security", {"idle_timeout_minutes": 0})
