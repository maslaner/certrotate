"""Accessibility checks that need no external engine (axe-core is not vendored): DOM audits, keyboard flows, contrast."""
import re

import pytest

from test_ui import all_routes

# Simplified accessible-name audit run inside the page. Returns a list of problems.
AUDIT_JS = r"""() => {
  const vis = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return (r.width > 0 || r.height > 0) && cs.visibility !== 'hidden' && cs.display !== 'none'; };
  const txt = (el) => (el.textContent || '').replace(/\s+/g, ' ').trim();
  const nameOf = (el) => {
    const al = el.getAttribute('aria-label'); if (al && al.trim()) return al.trim();
    const lb = el.getAttribute('aria-labelledby');
    if (lb) { const s = lb.split(/\s+/).map((i) => document.getElementById(i)).filter(Boolean).map(txt).join(' ').trim(); if (s) return s; }
    if (el.labels && el.labels.length) { const s = [...el.labels].map(txt).join(' ').trim(); if (s) return s; }
    const wrap = el.closest('label'); if (wrap && txt(wrap)) return txt(wrap);
    if (['BUTTON', 'A'].includes(el.tagName) || el.getAttribute('role') === 'button') { const s = txt(el); if (s) return s; const img = el.querySelector('[aria-label], title'); if (img) return (img.getAttribute('aria-label') || img.textContent || '').trim(); }
    return (el.getAttribute('title') || '').trim();
  };
  const bad = [];
  const where = (el) => `${el.tagName.toLowerCase()}${el.id ? '#' + el.id : ''}${el.className && typeof el.className === 'string' ? '.' + el.className.trim().split(/\s+/).join('.') : ''}`;
  document.querySelectorAll('input:not([type=hidden]), select, textarea, button, a[href], [role=button], [role=combobox], [role=tab], [role=menuitem], [role=radio], [role=checkbox]').forEach((el) => {
    if (!vis(el) && el.type !== 'checkbox' && el.type !== 'radio') return;
    if (el.closest('[hidden], [inert]')) return;
    if (!nameOf(el)) bad.push('no accessible name: ' + where(el));
  });
  document.querySelectorAll('svg[role=img]').forEach((el) => { if (!nameOf(el) && !el.querySelector('title')) bad.push('svg img without name'); });
  document.querySelectorAll('[id]').forEach((el) => { if (document.querySelectorAll('[id="' + CSS.escape(el.id) + '"]').length > 1) bad.push('duplicate id ' + el.id); });
  document.querySelectorAll('[aria-labelledby],[aria-describedby],[aria-controls]').forEach((el) => {
    ['aria-labelledby', 'aria-describedby'].forEach((a) => (el.getAttribute(a) || '').split(/\s+/).filter(Boolean).forEach((i) => { if (!document.getElementById(i)) bad.push(a + ' points to missing #' + i + ' on ' + where(el)); }));
  });
  if (document.querySelectorAll('main, [role=main]').length !== 1) bad.push('expected exactly one main landmark');
  if (document.querySelectorAll('h1').length !== 1) bad.push('expected exactly one h1, got ' + document.querySelectorAll('h1').length);
  if (!document.documentElement.lang) bad.push('missing html lang');
  document.querySelectorAll('img:not([alt])').forEach(() => bad.push('img without alt'));
  document.querySelectorAll('table').forEach((tb) => { if (!tb.querySelector('th')) bad.push('table without header cells'); });
  return bad;
}"""


def test_every_route_passes_dom_audit(make_session):
    s = make_session("admin")
    problems = {}
    for r in all_routes(s):
        s.goto(r)
        found = s.page.evaluate(AUDIT_JS)
        if found:
            problems[r] = sorted(set(found))
    assert not problems, problems


def test_dom_audit_in_turkish_and_on_phone(make_session):
    s = make_session("admin", viewport=(390, 844))
    s.api("put", "/api/auth/prefs", {"language": "tr"})
    try:
        for r in ("dashboard", "certificates", "renewals", "policies/new", "approvals", "settings/clusters"):
            s.goto(r)
            assert s.page.get_attribute("html", "lang") == "tr"
            assert s.page.evaluate(AUDIT_JS) == [], r
    finally:
        s.api("put", "/api/auth/prefs", {"language": "en"})


def test_login_page_audit_and_lang_attribute(browser, server):
    from conftest import Session
    s = Session(browser, server, "admin", login=False)
    p = s.page
    p.goto(server + "/")
    p.wait_for_selector("#login-user")
    assert p.evaluate(AUDIT_JS) == []
    assert p.get_attribute("html", "lang") == "en"
    p.click(".login-foot button[lang=tr]")
    assert p.get_attribute("html", "lang") == "tr"
    assert p.locator(".login-foot button[lang=tr]").get_attribute("aria-pressed") == "true"
    p.click(".login-foot button[lang=en]")
    assert p.get_attribute("html", "lang") == "en"
    s.close()


def test_skip_link_is_first_stop_and_moves_focus(make_session):
    s = make_session("admin")
    s.goto("certificates")
    p = s.page
    p.evaluate("document.activeElement && document.activeElement.blur()")
    p.keyboard.press("Tab")
    assert p.evaluate("document.activeElement.className") == "skip-link"
    assert p.evaluate("document.activeElement.getBoundingClientRect().top") >= 0, "skip link must become visible on focus"
    p.keyboard.press("Enter")
    assert p.evaluate("document.activeElement.id") == "main"


def test_landmarks(make_session):
    s = make_session("admin")
    s.goto("dashboard")
    p = s.page
    assert p.locator("#app > header.topbar").count() == 1
    assert p.locator("nav, [role=navigation]").count() >= 1
    assert p.locator("nav[aria-label='Main navigation'], [role=navigation][aria-label='Main navigation']").count() == 1
    assert p.locator("main").count() == 1


def test_tab_order_reaches_nav_user_menu_then_content(make_session):
    s = make_session("admin")
    s.goto("certificates")
    p = s.page
    p.evaluate("document.activeElement && document.activeElement.blur()")
    seen = []
    for _ in range(40):
        p.keyboard.press("Tab")
        seen.append(p.evaluate("(() => { const a = document.activeElement; return a.getAttribute('aria-label') || (a.textContent || '').trim().slice(0, 30) || a.tagName; })()"))
    joined = " | ".join(seen)
    for expected in ("Skip to content", "Dashboard", "Certificates", "Renewals", "Policies", "Audit", "Settings", "User menu"):
        assert expected in joined, (expected, joined)
    order = [next(i for i, x in enumerate(seen) if x.startswith(k)) for k in ("Skip to content", "Dashboard", "Audit", "User menu")]
    assert order == sorted(order), seen
    assert any(x.startswith("Export") for x in seen), "main content controls must be reachable after the header: " + joined


def focus_ring(page):
    return page.evaluate("(() => { const cs = getComputedStyle(document.activeElement); return [cs.outlineStyle, parseFloat(cs.outlineWidth), cs.boxShadow]; })()")


def test_focus_visible_ring_on_keyboard_focus(make_session):
    s = make_session("admin")
    s.goto("certificates")
    p = s.page
    p.evaluate("document.activeElement && document.activeElement.blur()")
    missing = []
    for _ in range(30):
        p.keyboard.press("Tab")
        style, width, shadow = focus_ring(p)
        if (style == "none" or width == 0) and shadow == "none":
            missing.append(p.evaluate("document.activeElement.outerHTML.slice(0, 120)"))
    assert not missing, missing


def test_user_menu_keyboard(make_session):
    s = make_session("admin")
    s.goto("dashboard")
    p = s.page
    btn = p.locator(".user-btn")
    btn.focus()
    p.keyboard.press("Enter")
    assert btn.get_attribute("aria-expanded") == "true"
    assert p.evaluate("document.activeElement.getAttribute('role')") == "menuitem"
    p.keyboard.press("ArrowDown")
    assert p.evaluate("document.activeElement.getAttribute('role')") == "menuitem"
    p.keyboard.press("Escape")
    assert btn.get_attribute("aria-expanded") == "false"
    assert p.evaluate("document.activeElement.classList.contains('user-btn')"), "focus returns to the trigger"
    # settings dropdown in the nav behaves the same
    trg = p.locator(".nav button.nav-link").filter(has_text="Settings")
    trg.focus()
    p.keyboard.press("ArrowDown")
    assert trg.get_attribute("aria-expanded") == "true"
    p.keyboard.press("Escape")
    assert trg.get_attribute("aria-expanded") == "false"


def test_select_listbox_keyboard(make_session):
    s = make_session("admin")
    s.goto("audit")
    p = s.page
    combo = p.locator("button[role=combobox][aria-label='Action']").first
    if not combo.count():
        combo = p.locator("button[role=combobox]").first
    combo.focus()
    p.keyboard.press("ArrowDown")
    assert combo.get_attribute("aria-expanded") == "true"
    assert combo.get_attribute("aria-controls")
    p.keyboard.press("Escape")
    assert combo.get_attribute("aria-expanded") == "false"
    assert p.evaluate("document.activeElement.getAttribute('role')") == "combobox"


def test_modal_focus_moves_in_and_returns_to_opener(make_session):
    s = make_session("admin")
    s.goto("settings/clusters")
    p = s.page
    opener = p.get_by_role("button", name="Add cluster").first
    opener.focus()
    opener.press("Enter")
    p.wait_for_selector(".modal")
    p.wait_for_function("document.activeElement && document.activeElement.closest('.modal')")
    dlg = p.locator(".modal")
    assert dlg.get_attribute("role") == "dialog" and dlg.get_attribute("aria-modal") == "true"
    labelled = dlg.get_attribute("aria-labelledby")
    assert p.inner_text(f"#{labelled}").strip()
    assert p.evaluate("document.getElementById('app').inert") is True, "background must be inert while a modal is open"
    for _ in range(30):
        p.keyboard.press("Shift+Tab")
        assert p.evaluate("!!document.activeElement.closest('.modal')")
    p.keyboard.press("Escape")
    p.wait_for_selector(".modal", state="detached")
    assert p.evaluate("document.activeElement.textContent.includes('Add cluster')"), "focus returns to the opener"
    assert p.evaluate("document.getElementById('app').inert") is False


def test_confirm_dialog_escape_and_focus_return(make_session):
    s = make_session("admin")
    s.goto("policies")
    p = s.page
    del_btn = p.locator("#main table tbody tr").first.locator("button[aria-label], button[title]").last
    del_btn.focus()
    del_btn.press("Enter")
    p.wait_for_selector(".modal")
    p.keyboard.press("Escape")
    p.wait_for_selector(".modal", state="detached")
    assert p.evaluate("document.activeElement.closest('#main table') !== null"), "focus returns to the row action that opened the dialog"


def test_sortable_headers_are_buttons_with_aria_sort(make_session):
    s = make_session("admin")
    s.goto("certificates")
    p = s.page
    sortable = p.locator("#main thead th[aria-sort]")
    assert sortable.count() >= 3
    assert p.locator("#main thead th[aria-sort] > button.th-sort").count() == sortable.count()
    th = p.locator("#main thead th", has=p.get_by_role("button", name="Days left"))
    btn = th.get_by_role("button", name="Days left")
    btn.focus()
    p.keyboard.press("Enter")
    p.wait_for_timeout(200)
    state1 = p.locator("#main thead th", has_text="Days left").get_attribute("aria-sort")
    assert state1 in ("ascending", "descending")
    assert p.locator("#main thead th[aria-sort=ascending], #main thead th[aria-sort=descending]").count() == 1
    p.locator("#main thead th", has_text="Days left").get_by_role("button").press("Enter")
    p.wait_for_timeout(200)
    state2 = p.locator("#main thead th", has_text="Days left").get_attribute("aria-sort")
    assert state2 != state1 and state2 in ("ascending", "descending")
    assert p.evaluate("document.activeElement.classList.contains('th-sort')"), "focus stays on the sort button after re-render"


def test_toasts_are_announced(make_session):
    s = make_session("admin")
    s.goto("dashboard")
    p = s.page
    p.evaluate("import('/js/ui.js').then((m) => { m.toast('all good', 'ok', 0); m.toast('it broke', 'bad', 0); })")
    p.wait_for_selector(".toast-bad")
    assert p.locator(".toasts").get_attribute("aria-live") == "polite"
    assert p.locator(".toast-ok").get_attribute("role") == "status"
    assert p.locator(".toast-bad").get_attribute("role") == "alert"
    assert p.locator(".toast .toast-x").first.get_attribute("aria-label") == "Close"


def test_form_errors_are_linked_to_fields(make_session):
    s = make_session("admin")
    s.goto("policies/new")
    p = s.page
    p.get_by_role("button", name="Save").click()
    p.wait_for_selector(".field-error:not([hidden])")
    err = p.locator(".field:has(.field-error:not([hidden]))").first
    assert err.locator(".field-error").get_attribute("role") == "alert"
    ctl = err.locator("input, textarea, button[role=combobox]").first
    assert ctl.get_attribute("aria-invalid") == "true"
    err_id = err.locator(".field-error").get_attribute("id")
    assert err_id in (ctl.get_attribute("aria-describedby") or "").split(), "the error message must be referenced by aria-describedby"
    # label is associated with the control
    assert err.locator("label").get_attribute("for") == ctl.get_attribute("id")


def test_hints_are_linked_to_fields(make_session):
    s = make_session("admin")
    s.goto("policies/new")
    p = s.page
    n = p.evaluate("""() => [...document.querySelectorAll('.field:has(.field-hint)')].filter((f) => { const c = f.querySelector('input,textarea,button[role=combobox],select'); const h = f.querySelector('.field-hint'); return c && h.id && !(c.getAttribute('aria-describedby') || '').split(' ').includes(h.id); }).length""")
    assert n == 0, f"{n} hints are not referenced by aria-describedby"


def test_reduced_motion_disables_transitions(browser, server):
    from conftest import Session
    s = Session(browser, server, "admin")
    s.page.emulate_media(reduced_motion="reduce")
    s.goto("dashboard")
    longest = s.page.evaluate("""() => Math.max(...[...document.querySelectorAll('*')].flatMap((e) => { const cs = getComputedStyle(e); return [cs.transitionDuration, cs.animationDuration].flatMap((v) => v.split(',')).map((v) => parseFloat(v) * (v.trim().endsWith('ms') ? 1 : 1000)); }).filter((x) => !isNaN(x)))""")
    assert longest <= 1, f"found a {longest}ms transition/animation under prefers-reduced-motion"
    s.close()


# ---------------------------------------------------------------- contrast
CONTRAST_JS = r"""() => {
  const parse = (c) => { const m = c.match(/rgba?\(([^)]+)\)/); if (!m) return null; const p = m[1].split(/[ ,\/]+/).filter(Boolean).map(Number); return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 }; };
  const over = (top, bottom) => ({ r: top.r * top.a + bottom.r * (1 - top.a), g: top.g * top.a + bottom.g * (1 - top.a), b: top.b * top.a + bottom.b * (1 - top.a), a: 1 });
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }; return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
  const ratio = (a, b) => { const x = lum(a); const y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const bgOf = (el) => { const stack = []; for (let e = el; e; e = e.parentElement) { const c = parse(getComputedStyle(e).backgroundColor); if (c && c.a > 0) { stack.push(c); if (c.a === 1) break; } } let base = { r: 255, g: 255, b: 255, a: 1 }; const root = parse(getComputedStyle(document.body).backgroundColor); if (root && root.a === 1) base = root; return stack.reduceRight((acc, c) => over(c, acc), base); };
  const out = [];
  const walker = document.createTreeWalker(document.getElementById('app'), NodeFilter.SHOW_TEXT);
  const seen = new Set();
  while (walker.nextNode()) {
    const n = walker.currentNode; if (!n.textContent.trim()) continue;
    const el = n.parentElement; if (!el || seen.has(el)) continue; seen.add(el);
    if (el.closest('[hidden], [inert], .sr-only, .skip-link')) continue;
    const cs = getComputedStyle(el); const r = el.getBoundingClientRect();
    if (cs.visibility === 'hidden' || cs.display === 'none' || (r.width === 0 && r.height === 0) || parseFloat(cs.opacity) === 0) continue;
    if (el.closest(':disabled, [aria-disabled=true], .is-disabled')) continue;
    const fg = parse(cs.color); if (!fg) continue;
    const bg = bgOf(el); const eff = over(fg, bg);
    const size = parseFloat(cs.fontSize); const bold = parseInt(cs.fontWeight, 10) >= 700;
    const need = size >= 24 || (size >= 18.66 && bold) ? 3 : 4.5;
    const cr = ratio(eff, bg);
    if (cr < need) out.push(`${cr.toFixed(2)} < ${need} ${el.tagName.toLowerCase()}.${(el.className || '').toString().split(' ')[0]} "${n.textContent.trim().slice(0, 30)}"`);
  }
  return out;
}"""


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_text_contrast_meets_wcag_aa(browser, server, theme):
    from conftest import Session
    s = Session(browser, server, "admin")
    s.page.emulate_media(color_scheme=theme)
    s.page.add_init_script(f"try {{ localStorage.setItem('certrotate.theme', '{theme}'); }} catch (e) {{}}")
    failures = {}
    for r in ("dashboard", "certificates", "renewals", "renewals?tab=problems", "approvals", "policies", "policies/new", "schedule", "calendar", "audit", "notifications/channels", "settings/general", "settings/clusters"):
        s.goto(r)
        assert s.page.evaluate("document.documentElement.getAttribute('data-theme') || ''") in ("", theme)
        found = s.page.evaluate(CONTRAST_JS)
        if found:
            failures[r] = sorted(set(found))[:8]
    s.close()
    assert not failures, failures
