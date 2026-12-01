"""0.6.1 interface polish: scope toggle in palette and health, shortcuts, help page, offline banner, unsaved-changes guard, filter chips, setup checklist."""
import json


def test_health_has_scope_toggle_and_filters(make_session):
    s = make_session("admin")
    s.goto("health")
    btn = s.page.locator("#main .scope-btn[data-scope=user]")
    assert btn.count() == 1 and btn.get_attribute("aria-pressed") == "false"
    all_rows = s.page.locator("#main tbody tr").count()
    btn.click()
    s.page.wait_for_timeout(600)
    assert s.page.locator("#main .scope-btn[data-scope=user]").get_attribute("aria-pressed") == "true"
    assert "sys=user" in s.page.url
    assert s.page.locator("#main tbody tr .badge-system").count() == 0
    assert s.page.locator("#main tbody tr").count() <= all_rows
    s.page.locator("#main .scope-btn[data-scope=user]").click()  # restore the remembered default for later tests


def test_health_table_headers_not_clipped(make_session):
    s = make_session("admin", viewport=(1280, 800))
    s.goto("health")
    bad = s.page.evaluate("""() => [...document.querySelectorAll('#main .health-group th')].filter(th => th.scrollWidth > th.clientWidth + 1).map(th => th.textContent)""")
    assert bad == []
    cut = s.page.evaluate("""() => [...document.querySelectorAll('#main .health-group td')].filter(td => td.scrollWidth > td.clientWidth + 1).map(td => td.textContent)""")
    assert cut == [], cut
    over = s.page.evaluate("() => document.documentElement.scrollWidth > document.documentElement.clientWidth")
    assert not over


def test_palette_scope_toggle_is_sent_to_search(make_session):
    s = make_session("admin")
    s.goto("dashboard")
    s.page.keyboard.press("Control+k")
    s.page.wait_for_selector(".modal-palette .scope-btn[data-scope=user]")
    urls = []
    s.page.on("request", lambda r: urls.append(r.url) if "/api/search" in r.url else None)
    s.page.fill(".pal-input", "payments")
    s.page.wait_for_timeout(700)
    assert urls and "scope=" not in urls[-1]
    s.page.click(".modal-palette .scope-btn[data-scope=user]")
    s.page.wait_for_timeout(700)
    assert "scope=user" in urls[-1]
    assert s.page.locator(".modal-palette .scope-btn[data-scope=user]").get_attribute("aria-pressed") == "true"
    s.page.keyboard.press("Escape")
    s.page.click(".modal-palette .scope-btn", timeout=500) if False else None
    s.page.evaluate("() => localStorage.clear()")


def test_keyboard_shortcuts(make_session):
    s = make_session("admin")
    s.goto("dashboard")
    s.page.keyboard.press("?")
    dlg = s.page.locator("[role=dialog]")
    dlg.wait_for()
    assert "g" in dlg.inner_text() and dlg.locator("kbd").count() >= 8
    s.page.keyboard.press("Escape")
    assert s.page.locator("[role=dialog]").count() == 0
    s.page.keyboard.press("g"); s.page.keyboard.press("c")
    s.page.wait_for_function("location.hash.startsWith('#/certificates')")
    s.ready()
    s.page.keyboard.press("/")
    assert s.page.evaluate("document.activeElement.type") == "search"
    s.page.keyboard.type("g")  # typing in a field must not trigger navigation
    assert s.page.url.endswith("certificates") or "certificates" in s.page.url


def test_help_page_lists_every_phase_and_glossary(make_session):
    s = make_session("viewer", locale="tr-TR")
    s.goto("help")
    txt = s.page.inner_text("#main")
    for word in ("Yenileme yaşam döngüsü", "Sözlük", "Onay bekliyor", "Geri alındı", "Klavye kısayolları", "Süresi yaklaşıyor"):
        assert word in txt, word
    assert s.page.locator("#main h2").count() == 4
    assert s.page.locator("#main dt").count() >= 12


def test_offline_banner_and_retry(make_session):
    s = make_session("admin")
    s.goto("certificates")
    s.page.route("**/api/**", lambda r: r.abort())
    s.page.evaluate("() => window.dispatchEvent(new Event('cr:rerender'))")
    s.page.wait_for_selector(".offline-banner[role=alert]")
    assert "ulaşılamıyor" in s.page.inner_text(".offline-banner") or "Cannot reach" in s.page.inner_text(".offline-banner")
    s.page.unroute("**/api/**")
    s.page.click(".offline-banner .btn")
    s.page.wait_for_selector(".offline-banner", state="detached")
    s.ready()


def test_unsaved_changes_guard_on_settings(make_session):
    s = make_session("admin")
    s.goto("settings/ldap")
    s.page.wait_for_selector("#main input")
    s.page.locator("#main input[type=text], #main input:not([type])").first.fill("ldaps://dc.example.test:636")
    s.page.click("a.nav-link:has-text('Pano'), a.nav-link:has-text('Dashboard')")
    dlg = s.page.locator("[role=dialog]")
    dlg.wait_for()
    assert "settings/ldap" in s.page.url
    s.page.click("[role=dialog] .btn:not(.btn-danger)")  # stay
    assert s.page.locator("[role=dialog]").count() == 0 and "settings/ldap" in s.page.url
    s.page.click("a.nav-link:has-text('Pano'), a.nav-link:has-text('Dashboard')")
    s.page.click("[role=dialog] .btn-danger")
    s.page.wait_for_function("location.hash.startsWith('#/dashboard')")


def test_filter_chips_show_and_clear(make_session):
    s = make_session("admin")
    s.goto("certificates?status=critical")
    chip = s.page.locator("#main .chip-x")
    assert chip.count() >= 1 and "Critical" in chip.first.inner_text()
    n = s.page.locator("#main tbody tr").count()
    chip.first.locator("button").click()
    s.page.wait_for_timeout(200)
    assert "status=critical" not in s.page.url
    assert s.page.locator("#main tbody tr").count() >= n
    s.page.evaluate("() => localStorage.clear()")


def test_setup_checklist_from_real_state(make_session):
    s = make_session("admin")
    s.page.route("**/api/issuers", lambda r: r.fulfill(status=200, content_type="application/json", body="[]"))
    s.page.route("**/api/policies", lambda r: r.fulfill(status=200, content_type="application/json", body="[]"))
    s.goto("dashboard")
    steps = s.page.locator("#main .setup-list li")
    assert steps.count() == 3
    assert s.page.locator("#main .setup-list li.is-done").count() == 1  # cluster exists in demo data
    assert s.page.locator("#main .setup-list .btn-primary").count() == 1
    assert "!" not in s.page.inner_text("#main .setup-list")


def test_status_is_never_colour_only(make_session):
    s = make_session("viewer")
    s.goto("certificates")
    cells = s.page.evaluate("""() => [...document.querySelectorAll('#main tbody tr')].slice(0,10).map(tr => [...tr.querySelectorAll('.badge')].map(b => b.textContent.trim()).join('|'))""")
    assert all(c for c in cells)


def test_topbar_fits_common_laptop_widths(make_session):
    for w in (1100, 1280, 1366, 1440):
        s = make_session("admin", viewport=(w, 800))
        s.goto("dashboard")
        right = s.page.evaluate("() => document.querySelector('.user-btn').getBoundingClientRect().right")
        assert right <= w, f"user menu pushed out of view at {w}px"
        assert not s.page.evaluate("() => document.documentElement.scrollWidth > document.documentElement.clientWidth"), w
