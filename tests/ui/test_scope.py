"""System / non-system certificate filter: certificates page, renewal wizard, queue, dashboard, settings, persistence, a11y."""
import re

USER_BTN = ".scope-btn[data-scope=user]"


def counts(s):
    st, all_ = s.api("get", "/api/certificates")
    system = [c for c in all_ if c["system"]]
    assert system and len(system) < len(all_), "demo data must contain system and user certificates"
    return len(all_), len(system)


def rows(s):
    return s.page.locator("#main tbody tr")


def test_certificates_toggle_hides_system_rows_and_is_linkable(make_session):
    s = make_session("viewer")
    total, nsys = counts(s)
    s.goto("certificates")
    btn = s.page.locator(USER_BTN)
    assert btn.get_attribute("aria-pressed") == "false"
    assert f"({total - nsys})" in btn.inner_text()
    s.page.locator(".scope-btn[data-scope=system]").click()
    assert s.page.locator("#main tbody tr").count() == min(nsys, 50)
    assert s.page.locator("#main tbody tr .badge-system").count() == min(nsys, 50)
    badge = s.page.locator("#main tbody tr .badge-system").first
    assert badge.get_attribute("title")  # reason tooltip
    s.page.locator(USER_BTN).click()
    s.page.wait_for_timeout(150)
    assert s.page.locator(USER_BTN).get_attribute("aria-pressed") == "true"
    assert s.page.locator("#main tbody tr .badge-system").count() == 0 and rows(s).count() > 0
    assert "sys=user" in s.page.url
    # reload keeps it (URL), and so does a fresh visit without the query (remembered)
    s.page.reload(); s.ready()
    assert s.page.locator(USER_BTN).get_attribute("aria-pressed") == "true"
    s.goto("approvals")
    s.page.goto(f"{s.base}/#/certificates"); s.ready()
    assert s.page.locator(USER_BTN).get_attribute("aria-pressed") == "true" and "sys=user" in s.page.url
    assert s.page.locator("#main tbody tr .badge-system").count() == 0
    # back to all
    s.page.locator(".scope-btn[data-scope=all]").click()
    assert "sys=" not in s.page.url


def test_keyboard_operation_and_phone_target_size(make_session):
    s = make_session("viewer", viewport=(390, 844))
    s.goto("certificates")
    box = s.page.locator(USER_BTN).bounding_box()
    assert box["height"] >= 43.5
    s.page.locator(USER_BTN).focus()
    s.page.keyboard.press("Enter")
    s.page.wait_for_timeout(150)
    assert s.page.locator(USER_BTN).get_attribute("aria-pressed") == "true"
    assert s.page.evaluate("document.activeElement.dataset.scope") == "user"  # focus survives the redraw


def test_wizard_picker_filters_and_persists(make_session):
    s = make_session("operator")
    s.goto("renewals/new")
    picks = s.page.locator(".pick")
    assert s.page.locator(".pick .badge-system").count() > 0, "wizard lists renewable platform certificates"
    toggle = s.page.locator(USER_BTN)
    assert toggle.get_attribute("aria-pressed") == "false"
    toggle.click()
    s.page.wait_for_timeout(150)
    assert toggle.get_attribute("aria-pressed") == "true"
    assert s.page.locator(".pick .badge-system").count() == 0 and picks.count() > 0
    assert "sys=user" in s.page.url
    s.page.reload(); s.ready()
    assert s.page.locator(USER_BTN).get_attribute("aria-pressed") == "true"
    assert s.page.locator(".pick .badge-system").count() == 0


def test_queue_candidates_filtered(make_session):
    s = make_session("operator")
    s.goto("renewals")
    s.page.wait_for_selector(USER_BTN)
    before = s.page.locator("#main tbody tr").count()
    sys_before = s.page.locator("#main tbody tr .badge-system").count()
    s.page.locator(USER_BTN).click()
    s.page.wait_for_timeout(200)
    assert s.page.locator("#main tbody tr .badge-system").count() == 0
    assert s.page.locator("#main tbody tr").count() == before - sys_before


def test_dashboard_scope_changes_totals(make_session):
    s = make_session("viewer")
    total, nsys = counts(s)
    s.goto("dashboard")
    first = s.page.locator(".kpi-value").first
    assert first.inner_text().replace(",", "").replace(".", "") == str(total)
    s.page.locator(USER_BTN).click()
    s.page.wait_for_function("n => document.querySelector('.kpi-value').textContent.replace(/[.,]/g,'') === String(n)", arg=total - nsys)
    assert "sys=user" in s.page.url
    s.page.locator(".scope-btn[data-scope=system]").click()
    s.page.wait_for_function("n => document.querySelector('.kpi-value').textContent.replace(/[.,]/g,'') === String(n)", arg=nsys)


def test_detail_page_shows_system_badge_with_reason(make_session):
    s = make_session("viewer")
    st, all_ = s.api("get", "/api/certificates")
    sysrec = next(c for c in all_ if c["system"])
    s.page.goto(f"{s.base}/#/certificates/{sysrec['uid']}"); s.ready()
    s.page.wait_for_selector("#main .badge-system")
    assert s.page.locator("#main .badge-system").count() >= 1
    user_forced = next(c for c in all_ if c["system_reason"] == "override_user")
    s.page.goto(f"{s.base}/#/certificates/{user_forced['uid']}")
    s.page.wait_for_function("n => document.querySelector('#main').textContent.includes(n)", arg=user_forced["name"])
    s.page.wait_for_selector("#main dl")
    assert s.page.locator("#main .badge-system").count() == 0 and "certrotate.io/system" in s.page.inner_text("#main")


def test_settings_tab_previews_counts(make_session):
    s = make_session("admin")
    s.goto("settings/classification")
    s.page.wait_for_function("() => document.querySelector('.scope-preview') && /\\d/.test(document.querySelector('.scope-preview').textContent)")
    assert re.search(r"\d+ certificates are system and \d+ are non-system", s.page.inner_text(".scope-preview"))
    field = s.page.locator(".chips-field")
    field.fill("payments-*")
    field.press("Enter")
    s.page.wait_for_timeout(700)
    assert s.page.locator(".chip", has_text="payments-*").count() == 1
    st, cfg = s.api("get", "/api/settings/classification")
    assert "payments-*" not in cfg["system_namespace_prefixes"]  # preview does not save


def test_turkish_labels(make_session):
    s = make_session("viewer", locale="tr-TR")
    s.goto("certificates")
    s.page.evaluate("localStorage.setItem('cr.prefs', JSON.stringify({lang:'tr'}))")
    s.page.reload(); s.ready()
    assert "Sistem dışı" in s.page.locator(USER_BTN).inner_text()
