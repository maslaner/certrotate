"""Browser tests against the demo server (see README.md)."""
import json
import re
import urllib.parse

import pytest

from conftest import choose

XSS = "<img src=x onerror=window.__xss=1>"


def first(items, pred):
    return next(i for i in items if pred(i))


# ---------------------------------------------------------------- login
def test_login_failure_then_success(browser, server):
    from conftest import Session
    s = Session(browser, server, "admin", login=False)
    p = s.page
    p.goto(server + "/")
    p.wait_for_selector("#login-user")
    p.wait_for_selector(".login-mode:has-text(\"local account\")")
    p.fill("#login-user", "admin")
    p.fill("input[type=password]", "wrong-password")
    p.click("button[type=submit]")
    p.wait_for_selector(".login-error:not([hidden])")
    assert "Invalid username or password" in p.inner_text(".login-error")
    p.fill("#login-user", "admin")
    p.fill("input[type=password]", "admin123")
    p.click("button[type=submit]")
    p.wait_for_selector("#main h1")
    assert "Dashboard" in p.inner_text("#main h1")
    assert p.locator(".topbar .user-btn").count() == 1
    s.close()


def test_unauthenticated_route_is_preserved_after_login(browser, server):
    from conftest import Session
    s = Session(browser, server, "admin", login=False)
    p = s.page
    p.goto(server + "/#/audit")
    p.wait_for_selector("#login-user")
    p.fill("#login-user", "admin")
    p.fill("input[type=password]", "admin123")
    p.click("button[type=submit]")
    p.wait_for_selector("#main h1")
    assert "Audit" in p.inner_text("#main h1")
    s.close()


# ---------------------------------------------------------------- routes
def all_routes(s):
    st, certs = s.api("get", "/api/certificates")
    st, reqs = s.api("get", "/api/requests")
    st, pols = s.api("get", "/api/policies")
    uid = urllib.parse.quote(certs[0]["uid"], safe="")
    routes = ["dashboard", "certificates", f"certificates/{uid}", "renewals", "renewals?tab=problems", "renewals/new", f"renewals/{reqs[0]['id']}", "approvals", "policies", "policies/new",
              f"policies/{pols[0]['id']}", "schedule", "calendar", "audit", "profile", "health", "health?severity=high"]
    routes += [f"notifications/{t}" for t in ("channels", "rules", "history", "settings")]
    routes += [f"settings/{t}" for t in ("general", "ldap", "sso", "security", "clusters", "issuers", "audit-export", "system")]
    return routes


def test_every_route_renders_without_errors(make_session):
    s = make_session("admin")
    for r in all_routes(s):
        s.problems.clear()
        s.goto(r)
        assert s.page.inner_text("#main h1").strip(), r
        assert not s.page.locator("#main .empty-error").count(), f"{r}: error state shown"
        assert s.problems == [], f"{r}: {s.problems}"


def test_no_horizontal_overflow_on_phone(make_session):
    s = make_session("admin", viewport=(390, 844))
    for r in all_routes(s):
        s.goto(r)
        over = s.page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert over <= 0, f"{r}: page overflows by {over}px"
    # the hamburger drawer exists on phones
    assert s.page.locator(".nav-toggle").is_visible()


def test_mobile_drawer_navigation(make_session):
    s = make_session("admin", viewport=(390, 844))
    s.goto("dashboard")
    s.page.click(".nav-toggle")
    s.page.click("#main-nav >> text=Certificates")
    s.page.wait_for_selector("#main h1:has-text('Certificates')")
    assert not s.page.locator(".nav.is-open").count()


# ---------------------------------------------------------------- i18n
def test_language_switch_persists(make_session):
    s = make_session("admin")
    s.goto("dashboard")
    assert "Dashboard" in s.page.inner_text(".nav")
    s.page.click(".topbar .lang-switch button[lang=tr]")
    s.page.wait_for_selector(".nav >> text=Pano")
    assert "Sertifikalar" in s.page.inner_text(".nav")
    assert s.page.get_attribute("html", "lang") == "tr"
    s.page.reload()
    s.ready()
    assert "Pano" in s.page.inner_text(".nav")
    st, me = s.api("get", "/api/auth/me")
    assert me["prefs"].get("language") == "tr"
    # backend values are localized
    s.goto("certificates")
    body = s.page.inner_text("#main")
    assert "Süresi dolmuş" in body or "Kritik" in body
    s.page.click(".topbar .lang-switch button[lang=en]")
    s.page.wait_for_selector(".nav >> text=Dashboard")
    s.api("put", "/api/auth/prefs", {"language": "en"})


def test_login_page_language_switch(browser, server):
    from conftest import Session
    s = Session(browser, server, "admin", login=False)
    s.page.goto(server + "/")
    s.page.wait_for_selector("#login-user")
    s.page.click(".login-foot button[lang=tr]")
    assert "Kullanıcı adı" in s.page.inner_text(".login-panel")
    s.close()


# ---------------------------------------------------------------- roles
def test_viewer_sees_no_admin_ui(make_session):
    s = make_session("viewer")
    s.goto("dashboard")
    nav = s.page.inner_text(".nav")
    assert "Settings" not in nav and "Notifications" not in nav
    s.goto("policies")
    assert s.page.get_by_text("New policy").count() == 0
    s.goto("settings/general")
    assert "Requires administrator" in s.page.inner_text("#main")
    s.goto("notifications/channels")
    assert "Requires administrator" in s.page.inner_text("#main")
    s.goto("policies/new")
    assert "Requires administrator" in s.page.inner_text("#main")
    st, certs = s.api("get", "/api/certificates")
    s.goto("certificates/" + urllib.parse.quote(first(certs, lambda c: c["rotatable"] and not c["readonly"] and not c["request"])["uid"], safe=""))
    assert s.page.get_by_role("button", name="Start renewal").count() == 0


def test_operator_cannot_edit_policies_but_can_renew(make_session):
    s = make_session("operator")
    s.goto("policies")
    assert s.page.get_by_text("New policy").count() == 0
    assert s.page.locator("#main table .btn-icon").count() == 0
    s.goto("policies/production-routes")
    assert s.page.locator("fieldset.editor-fields[disabled]").count() == 1
    assert s.page.get_by_role("button", name="Save").count() == 0
    assert "Settings" not in s.page.inner_text(".nav")
    s.goto("renewals")
    assert s.page.get_by_text("Start renewal").count() >= 1


# ---------------------------------------------------------------- flows
def test_create_policy_through_editor(make_session):
    s = make_session("admin")
    s.goto("policies/new")
    name = "UI test policy"
    s.page.get_by_label("Name", exact=True).fill(name)
    s.page.get_by_label("Description").fill("created by the browser test")
    s.page.click('button:has-text("Route")')
    s.page.get_by_label("Namespaces", exact=True).fill("ui-test-*")
    s.page.keyboard.press("Enter")
    s.page.wait_for_selector(".preview-stats")
    s.page.get_by_role("button", name="Save").click()
    s.page.wait_for_url(re.compile(r"#/policies$"))
    s.ready()
    assert name in s.page.inner_text("#main table")
    st, pols = s.api("get", "/api/policies")
    saved = first(pols, lambda p: p["name"] == name)
    assert saved["selector"]["namespaces"] == ["ui-test-*"] and saved["selector"]["kinds"] == ["Route"]


def test_policy_editor_shows_validation_error_inline(make_session):
    s = make_session("admin")
    s.goto("policies/new")
    s.page.get_by_role("button", name="Save").click()
    s.page.wait_for_selector(".field-error:not([hidden])")
    assert "name is required" in s.page.inner_text("#main")


def test_policy_window_builder_and_preview(make_session):
    s = make_session("admin")
    s.goto("policies/new")
    s.page.get_by_text("Restrict applying to a maintenance window").click()
    s.page.click('.chip-toggle button:has-text("Mon")')
    s.page.wait_for_selector(".win-list li")
    assert s.page.input_value("#main input.mono") == "0 2 * * 1,6"
    assert s.page.locator(".win-list li").count() == 6


def test_start_manual_renewal_shows_csr(make_session):
    s = make_session("operator")
    st, certs = s.api("get", "/api/certificates")
    c = first(certs, lambda c: c["rotatable"] and not c["readonly"] and not c["ignored"] and not c["request"] and not c["critical"])
    s.goto("certificates/" + urllib.parse.quote(c["uid"], safe=""))
    s.page.get_by_role("button", name="Start renewal").first.click()
    s.page.wait_for_selector(".modal")
    assert "Manual" in s.page.inner_text(".modal")
    s.page.locator(".modal-foot").get_by_role("button", name="Start renewal").click()
    s.page.wait_for_url(re.compile(r"#/renewals/rq-"))
    s.ready()
    s.page.wait_for_selector(".codeblock")
    assert "BEGIN CERTIFICATE REQUEST" in s.page.inner_text(".codeblock")
    assert "Awaiting CA" in s.page.inner_text("#main h1")
    assert s.page.get_by_role("button", name="Import certificate").is_visible()
    # import validation error is shown verbatim
    s.page.get_by_role("button", name="Import certificate").click()
    s.page.locator(".modal textarea").first.fill("not a certificate")
    s.page.locator(".modal-foot").get_by_role("button", name="Import certificate").click()
    s.page.wait_for_selector(".form-error:not([hidden])")
    assert s.page.inner_text(".form-error").strip()


def test_approver_can_approve_pending_request(make_session):
    s = make_session("approver")
    st, pending = s.api("get", "/api/approvals")
    assert pending, "demo data should contain a request awaiting approval"
    rid = pending[0]["id"]
    s.goto("approvals")
    assert s.page.locator(".appr-card").count() >= 1
    s.page.locator(".appr-card").first.get_by_role("button", name="Approve").click()
    s.page.wait_for_selector(".modal")
    s.page.locator(".modal textarea").fill("approved by ui test")
    s.page.locator(".modal-foot").get_by_role("button", name="Approve").click()
    s.page.wait_for_selector(".toast:has-text('Approval recorded')")
    st, req = s.api("get", f"/api/requests/{rid}")
    assert any(d["by"] == "approver" and d["comment"] == "approved by ui test" for d in req["approval"]["decisions"])
    # a second click by the same user is explained and disabled
    s.page.reload()
    s.ready()
    if s.page.locator(".appr-card").count():
        card = s.page.locator(".appr-card").first
        assert card.get_by_role("button", name="Approve").is_disabled()
        assert "already decided" in card.inner_text()


def test_requester_cannot_approve_own_request(make_session):
    s = make_session("operator")
    st, pending = s.api("get", "/api/approvals")
    own = [p for p in pending if p["requested_by"] == "operator"]
    if not own:
        pytest.skip("no pending request created by operator")
    s.goto("approvals")
    assert s.page.get_by_role("button", name="Approve").first.is_disabled()
    assert "requested this renewal" in s.page.inner_text("#main") or "approver role" in s.page.inner_text("#main")


def test_dashboard_has_charts_and_opens_certificate(make_session):
    s = make_session("admin")
    s.goto("dashboard")
    assert s.page.locator("svg.donut").count() == 1
    assert s.page.locator("svg.cols-svg").count() == 3  # expiry distribution, timeline, renewals per day (operations)
    assert s.page.locator("svg[role=img] title").count() >= 4
    s.page.locator(".panel:has(h2:text('Expiring soonest')) tbody tr").first.locator("a").first.click()
    s.page.wait_for_url(re.compile(r"#/certificates/.+"))
    s.ready()
    assert s.page.locator("dl.dl").count() >= 1


def test_certificates_list_filters_sort_and_export(make_session):
    s = make_session("admin")
    s.goto("certificates?status=expired")
    rows = s.page.locator("#main tbody tr")
    assert rows.count() >= 1
    for i in range(rows.count()):
        assert "Expired" in rows.nth(i).inner_text()
    s.page.get_by_label("Search", exact=True).fill("zzz-no-such-cert")
    s.page.wait_for_selector(".empty")
    assert "#/certificates" in s.page.url and "q=zzz" in s.page.url
    s.goto("certificates")
    with s.page.expect_download() as dl:
        s.page.get_by_role("button", name="Export").click()
        s.page.get_by_role("menuitem", name="CSV (UTF-8)", exact=True).click()
    assert dl.value.suggested_filename.endswith(".csv")
    first_row = s.page.locator("#main tbody tr").first.inner_text()
    s.page.get_by_role("button", name="Days left").click()
    s.page.wait_for_timeout(200)
    assert s.page.locator("#main tbody tr").first.inner_text() != first_row


def test_audit_verify_and_expand(make_session):
    s = make_session("admin")
    s.goto("audit")
    s.page.get_by_role("button", name="Verify integrity").click()
    s.page.wait_for_selector(".alert-ok")
    assert "records checked" in s.page.inner_text(".alert-ok")
    s.page.locator("#main tbody tr button").first.click()
    s.page.wait_for_selector("tr.detail-row")


def test_modal_traps_focus_and_escape_closes(make_session):
    s = make_session("admin")
    s.goto("settings/clusters")
    s.page.get_by_role("button", name="Add cluster").click()
    s.page.wait_for_selector(".modal")
    for _ in range(25):
        s.page.keyboard.press("Tab")
        assert s.page.evaluate("!!document.activeElement.closest('.modal')"), "focus escaped the modal"
    s.page.keyboard.press("Escape")
    s.page.wait_for_selector(".modal", state="detached")


def test_settings_general_theme_and_pages(make_session):
    s = make_session("admin")
    s.goto("settings/general")
    s.page.get_by_role("button", name="Dark").click()
    assert s.page.get_attribute("html", "data-theme") == "dark"
    s.page.get_by_role("button", name="Follow system").click()
    assert s.page.get_attribute("html", "data-theme") is None
    s.goto("settings/ldap")
    assert "Test connection" in s.page.inner_text("#main")
    s.goto("settings/clusters")
    assert "Prod OCP Istanbul" in s.page.inner_text("#main")


# ---------------------------------------------------------------- XSS
def test_attacker_controlled_names_are_rendered_literally(make_session):
    s = make_session("admin")
    st, body = s.api("post", "/api/policies", {"name": XSS, "description": XSS, "mode": "Manual", "selector": {"namespaces": [XSS]}})
    assert st == 200, body
    pid = body["id"]
    s.page.add_init_script("window.__probe = true")
    for route in ("policies", f"policies/{pid}", "dashboard", "audit"):
        s.goto(route)
        s.page.wait_for_timeout(300)
        assert s.page.evaluate("window.__xss") is None, route
        assert s.page.locator("#main img[src=x]").count() == 0, route
    s.goto("policies")
    assert XSS in s.page.inner_text("#main table")
    s.goto(f"policies/{pid}")
    assert s.page.get_by_label("Name", exact=True).input_value() == XSS
    s.api("delete", f"/api/policies/{pid}")


def test_user_menu_sign_out(make_session):
    s = make_session("admin")
    s.goto("dashboard")
    s.page.click(".user-btn")
    s.page.get_by_role("menuitem", name="Sign out").click()
    s.page.wait_for_selector("#login-user")
    st, _ = s.api("get", "/api/auth/me")
    assert st == 401


# ---------------------------------------------------------------- coded errors
def test_api_error_is_translated_by_code(make_session):
    s = make_session("admin")
    s.goto("dashboard")
    out = s.page.evaluate("""async () => {
        const { api } = await import('./js/api.js');
        const { toastError } = await import('./js/ui.js');
        try { await api.get('/api/policies/does-not-exist'); } catch (e) { toastError(e); return { code: e.code, detail: e.detail, message: e.message }; }
    }""")
    assert out["code"] == "policy.not_found" and out["detail"] == "policy not found"
    assert out["message"] == "Policy not found"
    s.page.wait_for_selector(".toast >> text=Policy not found")
    s.page.click(".topbar .lang-switch button[lang=tr]")
    s.page.wait_for_selector(".nav >> text=Pano")
    out = s.page.evaluate("""async () => {
        const { api } = await import('./js/api.js');
        const { toastError } = await import('./js/ui.js');
        try { await api.get('/api/policies/does-not-exist'); } catch (e) { toastError(e); return e.message; }
    }""")
    assert out == "Politika bulunamadı"
    s.page.wait_for_selector(".toast >> text=Politika bulunamadı")
    s.page.click(".topbar .lang-switch button[lang=en]")
    s.page.wait_for_selector(".nav >> text=Dashboard")
    s.api("put", "/api/auth/prefs", {"language": "en"})


# ---------------------------------------------------------------- owners and message templates
def test_owner_shown_in_inventory_filter_and_detail(make_session):
    s = make_session("admin")
    st, certs = s.api("get", "/api/certificates")
    owned = [c for c in certs if c.get("owner_emails")]
    assert owned, "demo data names an owner"
    c = owned[0]
    assert c["owner_emails"] == ["ayse@corp.test", "payments-oncall@corp.test"] and c["owner_team"] == "payments"
    s.goto("certificates")
    row = s.page.locator(f'tbody tr[data-key="{c["uid"]}"]')
    assert "payments" in row.inner_text() and "ayse@corp.test" in row.inner_text()
    # the owner filter accepts an address or a team name
    s.goto("certificates?owner=ayse@corp.test")
    keys = s.page.locator("tbody tr").evaluate_all("rows => rows.map(r => r.dataset.key)")
    assert keys and set(keys) <= {x["uid"] for x in certs if "ayse@corp.test" in x.get("owner_emails", [])}
    s.goto("certificates/" + urllib.parse.quote(c["uid"], safe=""))
    text = s.page.inner_text("#main")
    assert "ayse@corp.test, payments-oncall@corp.test" in text and "Owner team" in text
    st, only = s.api("get", "/api/certificates?owner=platform")
    assert only and all("platform" in (x["owner"], x["owner_team"]) for x in only) and any(x["owner_team"] == "platform" for x in only)


def test_notification_templates_preview_reset_and_validation(make_session):
    s = make_session("admin")
    s.goto("notifications/settings")
    p = s.page
    p.get_by_role("button", name="Email").click()
    body = p.get_by_label("Expiry threshold reached: Message").first
    body.fill("Hello <b>{name}</b> ({days}d)")
    p.get_by_label("Expiry threshold reached: Subject").first.fill("Soon: {ns}/{name}")
    p.get_by_role("button", name="Preview").first.click()
    dlg = p.locator(".modal")
    dlg.wait_for()
    t = dlg.inner_text()
    assert "Soon: payments/payments-api" in t and "Hello <b>payments-api</b> (7d)" in t
    assert "&lt;b&gt;payments-api&lt;/b&gt;" in t, "the e-mail HTML part must be escaped"
    p.locator(".modal-foot").get_by_role("button", name="Close").click()
    # injection attempts are refused with a readable message, and nothing is saved
    body.fill("{0.__class__}")
    p.get_by_role("button", name="Preview").first.click()
    p.wait_for_selector(".toast:has-text('Unknown placeholder')")
    p.get_by_role("button", name="Save", exact=True).click()
    p.wait_for_selector(".toast:has-text('Unknown placeholder: 0.__class__')")
    st, saved = s.api("get", "/api/notifications/settings")
    assert "email" not in saved["templates"]
    # a valid template is saved, then reset to default removes it
    body.fill("Valid {name}")
    p.get_by_role("button", name="Save", exact=True).click()
    p.wait_for_selector(".toast:has-text('Saved')")
    st, saved = s.api("get", "/api/notifications/settings")
    assert saved["templates"]["email"]["tr"]["expiry"]["body"] == "Valid {name}" or saved["templates"]["email"].get("en", {}).get("expiry", {}).get("body") == "Valid {name}"
    p.get_by_role("button", name="Reset to default").first.click()
    assert body.input_value() == ""
    p.get_by_role("button", name="Save", exact=True).click()
    p.wait_for_selector(".toast:has-text('Saved')")
    st, saved = s.api("get", "/api/notifications/settings")
    assert "email" not in saved["templates"]


def test_owner_notifications_toggle_defaults_off_and_saves(make_session):
    s = make_session("admin")
    st, cur = s.api("get", "/api/notifications/settings")
    assert cur["notify_owners"] is False
    s.goto("notifications/settings")
    p = s.page
    sw = p.get_by_role("switch", name="Notify certificate owners")
    assert not sw.is_checked()
    sw.check(force=True)
    p.get_by_role("button", name="Add team mapping").click()
    p.get_by_label("Team", exact=True).fill("payments")
    p.get_by_label("Extra e-mail addresses").fill("bad address")
    p.get_by_role("button", name="Save", exact=True).click()
    p.wait_for_selector(".toast:has-text('Invalid e-mail address')")
    p.get_by_label("Extra e-mail addresses").fill("team@corp.test")
    p.get_by_role("button", name="Save", exact=True).click()
    p.wait_for_selector(".toast:has-text('Saved')")
    st, cur = s.api("get", "/api/notifications/settings")
    assert cur["notify_owners"] is True and cur["team_routes"]["payments"]["emails"] == ["team@corp.test"]
    s.api("put", "/api/notifications/settings", {"lang": cur["lang"], "thresholds": cur["thresholds"], "owner_routes": cur["owner_routes"]})  # restore defaults
