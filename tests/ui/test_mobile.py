"""Phone layout (390x844): dense tables become cards, nothing scrolls sideways, controls are reachable and touch-sized."""
import urllib.parse

import pytest

W, H = 390, 844
ROUTES = ["certificates", "calendar", "renewals", "renewals?tab=approval", "approvals", "audit", "policies", "settings/clusters", "settings/issuers", "notifications/settings"]

# Visible interactive elements smaller than 44x44 css px (checkbox/radio inputs are measured through their label/cell).
SMALL_JS = r"""() => {
  const vis = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none' && !el.closest('[hidden],[inert]'); };
  const out = [];
  document.querySelectorAll('#main button, #main a.btn, #main .tab, #main input:not([type=hidden]):not([type=file]), #main textarea, #main [role=combobox], #main summary, .topbar .btn, .topbar select, .topbar .lang-switch button').forEach((el) => {
    if (el.classList.contains('sr-only') || el.classList.contains('switch-input') || !vis(el)) return;
    let r = el.getBoundingClientRect();
    if (el.type === 'checkbox' || el.type === 'radio') {
      const box = el.closest('label, td, th, .check, .radio, .switch') || el;
      r = box.getBoundingClientRect();
    }
    if (r.height < 43.5 || r.width < 43.5) out.push(`${el.tagName.toLowerCase()}.${(el.className && el.className.baseVal === undefined ? el.className : '').toString().trim().split(/\s+/).join('.')} "${(el.getAttribute('aria-label') || el.textContent || '').trim().slice(0, 30)}" ${Math.round(r.width)}x${Math.round(r.height)}`);
  });
  return out;
}"""


def overflow(page):
    return page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")


def test_phone_routes_have_no_sideways_scroll_and_stacked_tables(make_session):
    s = make_session("admin", viewport=(W, H))
    for r in ROUTES:
        s.goto(r)
        assert overflow(s.page) <= 0, f"{r}: page scrolls sideways"
        for i in range(s.page.locator("#main table.table").count()):
            t = s.page.locator("#main table.table").nth(i)
            if not t.is_visible():
                continue
            assert t.evaluate("el => getComputedStyle(el.tBodies[0].rows[0] || el).display") in ("flex", "block"), f"{r}: table {i} is not stacked"
            assert t.evaluate("el => getComputedStyle(el.tHead).display") == "none", f"{r}: header row should be hidden on phones"
            cells = t.evaluate("el => [...el.tBodies[0].rows[0].cells].filter(c => !c.classList.contains('col-check') && c.textContent.trim() && !c.classList.contains('col-main')).every(c => c.hasAttribute('data-label'))")
            assert cells, f"{r}: cells need a data-label"
            wrap_over = t.evaluate("el => el.closest('.table-wrap').scrollWidth - el.closest('.table-wrap').clientWidth")
            assert wrap_over <= 1, f"{r}: table wrapper scrolls sideways by {wrap_over}px"


def test_phone_touch_targets_are_44px(make_session):
    s = make_session("admin", viewport=(W, H))
    problems = {}
    for r in ROUTES + ["dashboard"]:
        s.goto(r)
        small = s.page.evaluate(SMALL_JS)
        if small:
            problems[r] = small[:6]
    assert not problems, problems


def test_phone_key_controls_reachable_on_certificates(make_session):
    s = make_session("admin", viewport=(W, H))
    s.goto("certificates")
    p = s.page
    search = p.get_by_role("searchbox") if p.get_by_role("searchbox").count() else p.locator(".filter-search input")
    box = search.first.bounding_box()
    assert box and box["x"] >= 0 and box["x"] + box["width"] <= W
    first = p.locator("#main tbody tr").first
    first.locator("a.cell-main").click()
    p.wait_for_url(lambda u: "#/certificates/" in u)
    s.ready()
    assert overflow(p) <= 0
    # the main action of the detail page sits inside the viewport
    for b in p.locator("#main .page-actions .btn, #main .page-head .btn").all():
        if b.is_visible():
            bb = b.bounding_box()
            assert bb["x"] >= 0 and bb["x"] + bb["width"] <= W + 1


def test_phone_bulk_bar_is_sticky_and_usable(make_session):
    s = make_session("operator", viewport=(W, H))
    s.goto("renewals")
    p = s.page
    p.locator("#main tbody tr input[type=checkbox]").first.check()
    bar = p.locator(".bulkbar")
    assert bar.is_visible()
    p.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    p.wait_for_timeout(100)
    bb = bar.bounding_box()
    assert bb["y"] + bb["height"] <= H + 1 and bb["y"] >= 0, "the selection bar must stay on screen (below the top bar) while scrolling"
    assert bar.evaluate("el => getComputedStyle(el).position") == "sticky"
    for b in bar.locator("button").all():
        if b.is_visible():
            r = b.bounding_box()
            assert r["height"] >= 43.5 and r["x"] >= 0 and r["x"] + r["width"] <= W + 1


def test_phone_cluster_and_pem_textareas_are_usable(make_session):
    s = make_session("admin", viewport=(W, H))
    s.goto("settings/clusters")
    p = s.page
    p.get_by_role("button", name="Add cluster").click()
    p.wait_for_selector(".modal")
    for method in ("Token", "Kubeconfig"):
        p.locator(".modal .segmented button", has_text=method).first.click()
        ta = p.locator(".modal textarea").first
        ta.scroll_into_view_if_needed()
        b = ta.bounding_box()
        assert b["width"] >= 280 and b["x"] >= 0 and b["x"] + b["width"] <= W, (method, b)
        assert b["height"] >= 100, (method, b)
        ta.fill("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----")
        assert overflow(p) <= 0
    modal = p.locator(".modal").bounding_box()
    assert modal["x"] >= 0 and modal["x"] + modal["width"] <= W + 1
    # the modal's own buttons stay reachable (footer visible without scrolling the page)
    foot = p.locator(".modal-foot").bounding_box()
    assert foot["y"] + foot["height"] <= H + 1


def test_phone_bulk_result_dialog_fits(make_session):
    from test_flows import ApprovalSetup, select_rows
    setup = ApprovalSetup(make_session, n_ops=1, n_approver=1)
    try:
        s = make_session("ayse", viewport=(W, H))
        s.goto("renewals?tab=approval")
        select_rows(s, setup.ids)
        bar = s.page.locator(".bulkbar")
        assert overflow(s.page) <= 0
        bar.get_by_role("button", name="Approve selected").click()
        s.page.wait_for_selector(".modal")
        s.page.locator(".modal-foot").get_by_role("button", name="Approve", exact=True).click()
        dlg = s.page.locator(".modal", has_text="Bulk action result")
        dlg.wait_for()
        assert overflow(s.page) <= 0
        box = dlg.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= W + 1
        close = dlg.get_by_role("button", name="Close").last.bounding_box()
        assert close["y"] + close["height"] <= H + 1 and close["height"] >= 43.5
        assert dlg.locator("tbody tr").count() == 2
        assert dlg.locator(".table-wrap").evaluate("el => el.scrollWidth - el.clientWidth") <= 1
    finally:
        setup.cleanup()
