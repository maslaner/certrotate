"""Command palette, expiry calendar, saved views and certificate notes/tags/owner (browser level)."""
import json
import re
import urllib.parse
from datetime import date, timedelta

import pytest

from test_i18n import load

EN = load("en")
TR = load("tr")
XSS = "<img src=x onerror=window.__xss=1><script>window.__xss=2</script>"


def opts_label(key):
    return EN[key]


def open_palette(s):
    s.page.keyboard.press("Control+k")
    s.page.wait_for_selector("input[role=combobox][aria-controls]")
    return s.page.locator("input[role=combobox][aria-controls]")


def cert_uid(s, i=0):
    st, certs = s.api("get", "/api/certificates")
    return certs[i]["uid"], certs[i]


def enc(uid):
    return urllib.parse.quote(uid, safe="")


# ------------------------------------------------------------------ palette
def test_palette_opens_with_shortcut_and_is_a_labelled_combobox(make_session):
    s = make_session("admin")
    s.goto("dashboard")
    box = open_palette(s)
    dlg = s.page.locator("[role=dialog]")
    assert dlg.count() == 1 and dlg.get_attribute("aria-modal") == "true"
    assert box.get_attribute("aria-expanded") == "true" and box.get_attribute("aria-autocomplete") == "list"
    assert box.get_attribute("aria-label")
    listbox_id = box.get_attribute("aria-controls")
    assert s.page.locator(f"#{listbox_id}").get_attribute("role") == "listbox"
    assert s.page.evaluate("document.activeElement === document.querySelector('input[role=combobox][aria-controls]')")
    # empty query: actions and pages, every option reachable by arrow keys
    assert s.page.locator("[role=option]").count() >= 5
    box.press("ArrowDown")
    act = box.get_attribute("aria-activedescendant")
    assert act and s.page.locator(f"#{act}").get_attribute("aria-selected") == "true"
    assert s.page.locator("[role=option][aria-selected=true]").count() == 1
    # groups are labelled
    for g in s.page.locator(".pal-list [role=group]").all():
        assert s.page.locator("#" + g.get_attribute("aria-labelledby")).inner_text().strip()
    s.page.keyboard.press("Escape")
    assert s.page.locator("[role=dialog]").count() == 0
    # opened from the header button, closing returns the focus to it
    s.page.locator("button.palette-btn").click()
    s.page.wait_for_selector("input[role=combobox][aria-controls]")
    s.page.keyboard.press("Escape")
    assert s.page.evaluate("document.activeElement.classList.contains('palette-btn')")
    assert not s.problems, s.problems


def test_palette_toggles_with_the_shortcut_and_traps_focus(make_session):
    s = make_session("admin")
    s.goto("dashboard")
    open_palette(s)
    for _ in range(5):
        s.page.keyboard.press("Tab")
        assert s.page.evaluate("!!document.activeElement.closest('[role=dialog]')")
    s.page.keyboard.press("Shift+Tab")
    assert s.page.evaluate("!!document.activeElement.closest('[role=dialog]')")
    s.page.keyboard.press("Control+k")
    assert s.page.locator("[role=dialog]").count() == 0


def test_palette_searches_certificates_and_enter_opens_the_hit(make_session):
    s = make_session("admin")
    uid, rec = cert_uid(s)
    s.goto("dashboard")
    box = open_palette(s)
    box.fill(rec["name"][:6])
    s.page.wait_for_function("() => [...document.querySelectorAll('.pal-group-title')].some(e => e.id.endsWith('-g-certificates'))")
    heads = [h.inner_text() for h in s.page.locator(".pal-group-title").all()]
    assert any(h.lower().startswith("certificates") for h in heads)
    # type the exact name, select first certificate option with the keyboard and open it
    box.fill(rec["name"])
    s.page.wait_for_selector("[role=option]:has-text('%s')" % rec["name"])
    s.page.wait_for_timeout(300)
    opt = s.page.locator("[role=option]").filter(has_text=rec["name"]).first
    opt.hover()
    box.press("Enter")
    s.page.wait_for_function("() => location.hash.startsWith('#/certificates/')")
    assert s.page.locator("[role=dialog]").count() == 0
    s.ready()
    assert rec["name"] in s.page.inner_text("h1")
    assert not s.problems, s.problems


def test_palette_is_role_aware(make_session):
    admin, viewer, operator = make_session("admin"), make_session("viewer"), make_session("operator")
    for who, settings, renewal in ((admin, True, True), (operator, False, True), (viewer, False, False)):
        who.goto("dashboard")
        box = open_palette(who)
        box.fill("settings")
        who.page.wait_for_timeout(500)
        texts = " | ".join(o.inner_text() for o in who.page.locator(".pal-list [role=option]").all())
        assert (EN["palette.go_settings"] in texts) == settings, (who, texts)
        box.fill("new renewal")
        who.page.wait_for_timeout(300)
        texts = " | ".join(o.inner_text() for o in who.page.locator(".pal-list [role=option]").all())
        assert (EN["palette.new_renewal"] in texts) == renewal, (who, texts)
        who.page.keyboard.press("Escape")
    # go to settings with the keyboard
    admin.goto("dashboard")
    box = open_palette(admin)
    box.fill("go to settings")
    admin.page.wait_for_timeout(300)
    box.press("Enter")
    admin.page.wait_for_function("() => location.hash.startsWith('#/settings')")


def test_palette_header_button_on_a_phone_and_recent_list(make_session):
    s = make_session("admin", viewport=(390, 844))
    s.goto("dashboard")
    btn = s.page.locator("button.palette-btn")
    box = btn.bounding_box()
    assert box["width"] >= 43.5 and box["height"] >= 43.5
    btn.click()
    s.page.wait_for_selector("input[role=combobox][aria-controls]")
    inp = s.page.locator("input[role=combobox][aria-controls]")
    assert s.page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
    inp.fill("audit")
    s.page.wait_for_timeout(300)
    inp.press("Enter")
    s.page.wait_for_function("() => location.hash === '#/audit'")
    s.ready()
    btn.click()
    s.page.wait_for_selector("input[role=combobox][aria-controls]")
    assert s.page.locator(".pal-group-title", has_text=EN["palette.g_recent"]).count() == 1
    stored = json.loads(s.page.evaluate("localStorage.getItem('cr.recent')"))
    assert stored[0]["href"] == "#/audit"
    s.page.get_by_role("option", name=EN["palette.clear_recent"]).click()
    s.page.wait_for_function("() => document.querySelector('input[role=combobox][aria-controls]') !== null")
    assert json.loads(s.page.evaluate("localStorage.getItem('cr.recent')")) == []


def test_palette_works_without_localstorage(browser, server):
    from conftest import Session
    s = Session(browser, server, "admin")
    try:
        s.page.add_init_script("Storage.prototype.getItem = () => { throw new Error('blocked'); }; Storage.prototype.setItem = () => { throw new Error('blocked'); };")
        s.page.goto(server + "/#/dashboard")
        s.page.wait_for_selector("h1")
        s.page.keyboard.press("Control+k")
        box = s.page.locator("input[role=combobox][aria-controls]")
        box.wait_for()
        box.fill("calendar")
        s.page.wait_for_timeout(300)
        box.press("Enter")
        s.page.wait_for_function("() => location.hash === '#/calendar'")
        assert not [p for p in s.problems if "blocked" in p and "pageerror" in p]
    finally:
        s.close()


def test_palette_renders_hostile_names_as_text(make_session):
    s = make_session("admin")
    name = "zzq " + XSS
    st, pol = s.api("post", "/api/policies", {"name": name, "mode": "Manual", "selector": {}})
    assert st == 200, pol
    try:
        s.goto("dashboard")
        box = open_palette(s)
        box.fill("zzq <img")
        s.page.wait_for_selector("[role=option]:has-text('zzq')")
        assert s.page.locator(".pal-list img, .pal-list script").count() == 0
        assert XSS in s.page.locator(".pal-list").inner_text()
        assert s.page.evaluate("window.__xss") is None
    finally:
        s.api("delete", "/api/policies/" + pol["id"])


def test_palette_is_localised(make_session):
    s = make_session("admin")
    s.api("put", "/api/auth/prefs", {"language": "tr"})
    try:
        s.goto("dashboard")
        box = open_palette(s)
        assert s.page.locator(".modal h2").inner_text() == TR["palette.title"]
        box.fill("ayarlar")
        s.page.wait_for_timeout(400)
        assert TR["palette.go_settings"] in s.page.locator(".pal-list").inner_text()
    finally:
        s.api("put", "/api/auth/prefs", {"language": "en"})


# ------------------------------------------------------------------ calendar
def day_with_expiry(s):
    today = date.today()
    st, cal = s.api("get", f"/api/calendar?from={today.isoformat()}&to={(today + timedelta(days=300)).isoformat()}&include=&tz=UTC")
    assert st == 200 and cal["items"], "demo data should expire within 300 days"
    first = cal["items"][0]
    return first, cal


def test_calendar_month_grid_is_a_keyboard_operable_grid(make_session):
    s = make_session("admin")
    item, _ = day_with_expiry(s)
    s.goto(f"calendar?date={item['date']}")
    s.page.wait_for_selector("[role=grid]")
    assert s.page.locator("[role=columnheader]").count() == 7 and s.page.locator("[role=row]").count() == 7
    assert s.page.locator("[role=gridcell]").count() == 42
    assert s.page.locator("[role=gridcell][tabindex='0']").count() == 1
    cell = s.page.locator(f"[data-day='{item['date']}']")
    assert "certificate" in cell.get_attribute("aria-label")
    cell.focus()
    s.page.keyboard.press("ArrowRight")
    nxt = (date.fromisoformat(item["date"]) + timedelta(days=1)).isoformat()
    assert s.page.evaluate("document.activeElement.dataset.day") == nxt
    s.page.keyboard.press("ArrowLeft")
    s.page.keyboard.press("Enter")
    assert cell.get_attribute("aria-selected") == "true"
    s.page.wait_for_selector(".cal-detail table")
    assert item["name"] in s.page.locator(".cal-detail").inner_text()
    assert s.page.locator(".cal-detail a", has_text=item["name"]).first.get_attribute("href").startswith("#/certificates/")
    assert "day=" + item["date"] in s.page.url
    assert not s.problems, s.problems


def test_calendar_navigation_colours_overlays_and_deep_link(make_session):
    s = make_session("admin")
    item, _ = day_with_expiry(s)
    s.goto(f"calendar?date={item['date']}&day={item['date']}")
    s.page.wait_for_selector(".cal-detail table")  # a day link opens with that day selected
    title = s.page.locator("#cal-title")
    before = title.inner_text()
    s.page.get_by_role("button", name="Next").click()
    s.page.wait_for_function("(b) => document.querySelector('#cal-title').textContent !== b", arg=before)
    s.page.get_by_role("button", name="Previous").click()
    s.page.wait_for_function("(b) => document.querySelector('#cal-title').textContent === b", arg=before)
    s.page.get_by_role("button", name="Today").click()
    s.page.wait_for_selector(".cal-cell.is-today")
    # colour comes with a count; its class carries the urgency and the aria-label says it in words
    counts = s.page.locator(".cal-count").all()
    assert counts and all(re.search(r"u-(expired|critical|expiring|ok)", c.get_attribute("class")) for c in counts)
    # maintenance windows of the demo policies are overlaid and can be hidden
    s.page.wait_for_selector(".cal-mark")
    assert s.page.locator(".cal-grid .cal-mark", has_text="W").count() > 0
    s.page.get_by_role("checkbox", name=EN["cal.show_windows"]).uncheck()
    s.page.wait_for_function("() => document.querySelectorAll('.cal-grid .cal-mark').length === 0 || ![...document.querySelectorAll('.cal-grid .cal-mark')].some(m => m.textContent === 'W')")
    # week and year views
    s.page.get_by_role("button", name=EN["cal.m_week"]).click()
    s.page.wait_for_selector(".cal-week-col")
    assert s.page.locator(".cal-week-col").count() == 7
    s.page.get_by_role("button", name=EN["cal.m_year"]).click()
    s.page.wait_for_selector(".cal-month-card")
    assert s.page.locator(".cal-month-card").count() == 12
    s.page.locator(".cal-month-card").first.click()
    s.page.wait_for_selector("[role=grid]")
    assert not s.problems, s.problems


def test_calendar_ics_download_and_tabs(make_session):
    s = make_session("admin")
    s.goto("certificates")
    s.page.get_by_role("link", name=EN["cal.tab"]).click()
    s.page.wait_for_function("() => location.hash.startsWith('#/calendar')")
    s.ready()
    with s.page.expect_download() as dl:
        s.page.get_by_role("button", name=EN["cal.export_ics"]).click()
    d = dl.value
    text = open(d.path(), encoding="utf-8", newline="").read()
    assert d.suggested_filename == "certrotate-calendar.ics"
    assert text.startswith("BEGIN:VCALENDAR\r\n") and "END:VCALENDAR" in text and "BEGIN:VEVENT" in text
    s.page.get_by_role("link", name=EN["cert.tab_list"]).click()
    s.page.wait_for_function("() => location.hash.startsWith('#/certificates')")


def test_calendar_phone_shows_an_agenda_instead_of_the_grid(make_session):
    s = make_session("admin", viewport=(390, 844))
    item, _ = day_with_expiry(s)
    s.goto(f"calendar?date={item['date']}")
    s.page.wait_for_selector(".cal-agenda")
    assert not s.page.locator("[role=grid]").is_visible()
    assert s.page.locator(".cal-agenda").first.is_visible()
    assert item["name"] in s.page.locator(".cal-agenda").first.inner_text()
    assert s.page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
    small = s.page.evaluate("""() => [...document.querySelectorAll('#main button, #main a.btn, #main input, #main .cal-month-card')].filter(e => e.offsetParent !== null && !e.closest('[hidden]') && e.type !== 'checkbox').map(e => { const r = e.getBoundingClientRect(); return [e.className, r.width, r.height]; }).filter(x => x[1] < 43.5 || x[2] < 43.5)""")
    assert not small, small


def test_calendar_is_localised(make_session):
    s = make_session("admin")
    s.api("put", "/api/auth/prefs", {"language": "tr"})
    try:
        s.goto("calendar")
        s.page.wait_for_selector("[role=grid]")
        assert s.page.locator("h1").inner_text() == TR["nav.calendar"]
        assert s.page.locator(".cal-head").first.inner_text() in ("Pzt", "Pzt.")
    finally:
        s.api("put", "/api/auth/prefs", {"language": "en"})


# ------------------------------------------------------------------ saved views
def pick(page, label, option):
    page.click(f'button[role=combobox][aria-label="{label}"]')
    page.click(f'.select-opt:has-text("{option}")')


def views_menu(s):
    s.page.get_by_role("button", name=re.compile("^(Views|View:)")).click()


def clean_views(s):
    st, rows = s.api("get", "/api/views")
    for v in rows:
        if v["owner"] == s.user:
            s.api("delete", "/api/views/" + v["id"])


def test_saved_view_save_apply_default_and_delete(make_session):
    s = make_session("operator")
    s.user = "operator"
    clean_views(s)
    try:
        s.goto("certificates")
        pick(s.page, EN["cert.f_status"], "Critical")
        views_menu(s)
        s.page.get_by_role("menuitem", name=EN["views.save_new"]).click()
        s.page.get_by_label(EN["views.name"]).fill("My critical")
        s.page.get_by_role("button", name="Save", exact=True).click()
        s.page.wait_for_selector("text=" + EN["views.saved"])
        assert "My critical" in s.page.get_by_role("button", name=re.compile("View: My critical")).inner_text()
        st, rows = s.api("get", "/api/views?page=certificates")
        assert rows[0]["filters"] == {"status": "critical"} and rows[0]["shared"] is False
        # make it the default and open the page fresh: the filter is applied from the server
        views_menu(s)
        s.page.get_by_role("menuitem", name=EN["views.set_default"]).click()
        s.page.wait_for_selector("text=" + EN["views.updated"])
        s.goto("dashboard")
        s.goto("certificates")
        s.page.wait_for_function("() => location.hash.includes('status=critical')")
        assert s.page.get_by_role("button", name=re.compile("View: My critical")).count() == 1
        # a link to the view carries the id
        views_menu(s)
        s.page.get_by_role("menuitem", name=EN["views.copy_link"]).click()
        vid = rows[0]["id"]
        s.goto(f"certificates?view={vid}")
        s.page.wait_for_function("() => location.hash.includes('status=critical')")
        # changing a filter marks the view as modified
        pick(s.page, EN["cert.f_kind"], "Route")
        s.page.wait_for_selector("button:has-text('My critical *')")
        # rename + delete
        views_menu(s)
        s.page.get_by_role("menuitem", name=EN["views.rename"]).click()
        s.page.get_by_label(EN["views.name"]).fill("Renamed one")
        s.page.get_by_role("button", name="Save", exact=True).click()
        s.page.wait_for_selector("button:has-text('Renamed one')")
        views_menu(s)
        s.page.get_by_role("menuitem", name=EN["views.delete"]).click()
        s.page.get_by_role("button", name="Delete", exact=True).click()
        s.page.wait_for_selector("text=" + EN["views.deleted"])
        assert s.api("get", "/api/views")[1] == []
    finally:
        clean_views(s)


def test_views_exist_on_renewals_and_audit_and_apply_their_filters(make_session):
    s = make_session("operator")
    s.user = "operator"
    clean_views(s)
    try:
        s.api("post", "/api/views", {"page": "renewals", "name": "Problems", "filters": {"tab": "problems"}})
        s.api("post", "/api/views", {"page": "audit", "name": "Logins", "filters": {"action": "login"}})
        s.goto("renewals")
        views_menu(s)
        s.page.get_by_role("menuitem", name="Problems").click()
        s.page.wait_for_function("() => location.hash.includes('tab=problems')")
        s.goto("audit")
        views_menu(s)
        s.page.get_by_role("menuitem", name="Logins").click()
        s.page.wait_for_function("() => location.hash.includes('action=login')")
        # views of another page are not offered here
        views_menu(s)
        assert s.page.get_by_role("menuitem", name="Problems").count() == 0
    finally:
        clean_views(s)


def test_shared_views_are_visible_to_all_but_only_changeable_by_owner_or_admin(make_session):
    admin, viewer = make_session("admin"), make_session("viewer")
    admin.user, viewer.user = "admin", "viewer"
    clean_views(admin)
    clean_views(viewer)
    try:
        st, v = admin.api("post", "/api/views", {"page": "certificates", "name": "Team view", "filters": {"kind": "Route"}, "shared": True})
        assert st == 200
        st, mine = viewer.api("post", "/api/views", {"page": "certificates", "name": "Viewer private", "filters": {"status": "ok"}})
        assert st == 200
        assert viewer.api("post", "/api/views", {"page": "certificates", "name": "nope", "shared": True})[0] == 403
        viewer.goto("certificates")
        views_menu(viewer)
        assert viewer.page.get_by_role("menuitem", name="Team view").count() == 1
        viewer.page.get_by_role("menuitem", name="Team view").click()
        viewer.page.wait_for_function("() => location.hash.includes('kind=Route')")
        views_menu(viewer)
        assert viewer.page.get_by_role("menuitem", name=EN["views.rename"]).count() == 0
        assert viewer.page.get_by_role("menuitem", name=EN["views.delete"]).count() == 0
        assert viewer.page.get_by_role("menuitem", name=EN["views.share"]).count() == 0
        assert viewer.api("put", "/api/views/" + v["id"], {"name": "x"})[0] == 403
        viewer.page.keyboard.press("Escape")
        # the administrator does not see the viewer's private view, but can share their own
        admin.goto("certificates")
        views_menu(admin)
        assert admin.page.get_by_role("menuitem", name="Viewer private").count() == 0
        admin.page.get_by_role("menuitem", name="Team view").click()
        views_menu(admin)
        assert admin.page.get_by_role("menuitem", name=EN["views.unshare"]).count() == 1
    finally:
        clean_views(admin)
        clean_views(viewer)


# ------------------------------------------------------------------ notes, tags, owner override
def ann_target(s):
    st, certs = s.api("get", "/api/certificates")
    return certs[0]


def reset_ann(s, uid):
    path = "/api/certificates/" + "/".join(urllib.parse.quote(p, safe="") for p in uid.split("/"))
    s.api("put", path + "/tags", {"tags": []})
    s.api("delete", path + "/owner-override")
    st, a = s.api("get", path + "/annotations")
    for n in a["notes"]:
        s.api("delete", f"{path}/notes/{n['id']}")
    return path


def test_operator_adds_tags_notes_and_owner_and_everything_is_text(make_session):
    s = make_session("operator")
    rec = ann_target(s)
    path = reset_ann(s, rec["uid"])
    try:
        s.goto(f"certificates/{enc(rec['uid'])}")
        panel = s.page.locator(".ann-panel")
        # tags: add through the input, autocomplete list is a datalist, invalid tags are refused in words
        inp = panel.get_by_label(EN["ann.add_tag"]).first
        inp.fill("Prod")
        inp.press("Enter")
        panel.locator(".tag-chip", has_text="prod").wait_for()
        inp.fill("bad tag!")
        inp.press("Enter")
        assert EN["ann.tag_invalid"] in panel.inner_text()
        s.page.reload()
        s.ready()
        assert s.page.locator(".ann-panel .tag-chip", has_text="prod").count() == 1
        # notes: hostile text stays text
        ta = s.page.locator(".ann-panel textarea")
        ta.fill("check with team\n" + XSS)
        s.page.get_by_role("button", name=EN["ann.add_note"]).first.click()
        s.page.locator(".note-item").first.wait_for()
        item = s.page.locator(".note-item").first
        assert XSS in item.locator(".note-text").inner_text()
        assert "operator" in item.locator(".note-meta").inner_text()
        assert s.page.locator(".ann-panel img, .ann-panel script").count() == 0
        assert s.page.evaluate("window.__xss") is None
        s.page.reload()
        s.ready()
        assert XSS in s.page.locator(".note-text").first.inner_text()
        assert s.page.evaluate("window.__xss") is None
        # owner override dialog
        s.page.get_by_role("button", name=EN["ann.owner_set"]).click()
        s.page.get_by_label(EN["cert.owner_emails"]).fill("lena@corp.test")
        s.page.get_by_label(EN["cert.owner_emails"]).press("Enter")
        s.page.get_by_label(EN["cert.owner_team"]).fill("platform")
        s.page.get_by_role("button", name="Save", exact=True).click()
        s.page.wait_for_selector("text=" + EN["ann.owner_saved"])
        s.page.wait_for_selector(".ann-panel .badge:has-text('%s')" % EN["ann.source_override"])
        assert "lena@corp.test" in s.page.locator(".ann-panel").inner_text()
        # inventory: tag filter and column
        s.goto("certificates")
        pick(s.page, EN["cert.f_tag"], "prod")
        s.page.wait_for_function("() => location.hash.includes('tag=prod')")
        assert s.page.locator("tbody tr").count() == 1
        assert "prod" in s.page.locator("tbody tr").first.inner_text()
        # audited
        st, rows = s.api("get", "/api/audit?action=annotation.*&limit=20")
        assert {"annotation.tags", "annotation.note_added", "annotation.owner_set"} <= {r["action"] for r in rows}
        assert not s.problems, s.problems
    finally:
        reset_ann(s, rec["uid"])


def test_viewer_sees_but_cannot_change_annotations(make_session):
    op, viewer = make_session("operator"), make_session("viewer")
    rec = ann_target(op)
    path = reset_ann(op, rec["uid"])
    try:
        op.api("put", path + "/tags", {"tags": ["pci"]})
        op.api("post", path + "/notes", {"text": "visible to all"})
        viewer.goto(f"certificates/{enc(rec['uid'])}")
        panel = viewer.page.locator(".ann-panel")
        assert panel.locator(".tag-chip", has_text="pci").count() == 1
        assert "visible to all" in panel.inner_text()
        assert panel.locator("input, textarea, button").count() == 0
        assert EN["ann.readonly"] in panel.inner_text()
        assert viewer.api("put", path + "/tags", {"tags": []})[0] == 403
        assert viewer.api("post", path + "/notes", {"text": "x"})[0] == 403
        assert viewer.api("put", path + "/owner-override", {"team": "x"})[0] == 403
    finally:
        reset_ann(op, rec["uid"])


def test_annotations_panel_on_a_phone_has_no_sideways_scroll_and_big_targets(make_session):
    s = make_session("operator", viewport=(390, 844))
    rec = ann_target(s)
    path = reset_ann(s, rec["uid"])
    try:
        s.api("put", path + "/tags", {"tags": ["a-very-long-tag-name-that-wraps-around-1234"]})
        s.api("post", path + "/notes", {"text": "x" * 400})
        s.goto(f"certificates/{enc(rec['uid'])}")
        assert s.page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
        small = s.page.evaluate("""() => [...document.querySelectorAll('.ann-panel button, .ann-panel input, .ann-panel textarea')].filter(e => e.offsetParent !== null).map(e => { const r = e.getBoundingClientRect(); return [e.className, Math.round(r.width), Math.round(r.height)]; }).filter(x => x[1] < 43.5 || x[2] < 43.5)""")
        assert not small, small
    finally:
        reset_ann(s, rec["uid"])


# ------------------------------------------------------------------ accessibility of the new surfaces
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_new_surfaces_meet_contrast_and_dom_audit(browser, server, theme):
    from conftest import Session
    from test_a11y import AUDIT_JS, CONTRAST_JS
    s = Session(browser, server, "operator")
    s.page.emulate_media(color_scheme=theme)
    s.page.add_init_script(f"try {{ localStorage.setItem('certrotate.theme', '{theme}'); }} catch (e) {{}}")
    try:
        st, certs = s.api("get", "/api/certificates")
        rec = certs[0]
        path = reset_ann(s, rec["uid"])
        s.api("put", path + "/tags", {"tags": ["prod", "pci"]})
        s.api("post", path + "/notes", {"text": "plain note\nsecond line"})
        problems = {}
        s.goto(f"certificates/{enc(rec['uid'])}")
        problems["detail"] = s.page.evaluate(CONTRAST_JS)
        assert s.page.evaluate(AUDIT_JS) == []
        item, _ = day_with_expiry(s)
        s.goto(f"calendar?date={item['date']}&day={item['date']}")
        s.page.wait_for_selector(".cal-detail table")
        problems["calendar"] = s.page.evaluate(CONTRAST_JS)
        assert s.page.evaluate(AUDIT_JS) == []
        s.goto("certificates")
        s.page.get_by_role("button", name=re.compile("^Views")).click()
        s.page.keyboard.press("Escape")
        open_palette(s).fill(rec["name"][:5])
        s.page.wait_for_function("() => [...document.querySelectorAll('.pal-group-title')].some(e => e.id.endsWith('-g-certificates'))")
        problems["palette"] = s.page.evaluate(CONTRAST_JS.replace("document.getElementById('app')", "document.querySelector('.overlay')"))
        assert s.page.evaluate(AUDIT_JS.replace("document.querySelectorAll('main, [role=main]').length !== 1", "false")) == []
        problems = {k: sorted(set(v))[:6] for k, v in problems.items() if v}
        assert not problems, problems
        reset_ann(s, rec["uid"])
    finally:
        s.close()
