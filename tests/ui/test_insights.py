"""Certificate health, renewal operations, policy simulation, policy export/import and inventory export in the browser."""
import csv
import io
import json

import yaml


def download_text(page, trigger):
    with page.expect_download() as d:
        trigger()
    return d.value, open(d.value.path(), "rb").read()


# ---------------------------------------------------------------- health
def test_health_page_groups_by_severity_and_filters(make_session):
    s = make_session("viewer")
    s.goto("health")
    assert s.page.locator("#main h1").inner_text().strip() == "Health"
    assert s.page.locator(".health-group").count() >= 3
    first = s.page.locator(".health-group h2").first.inner_text()
    assert "Critical" in first
    # the severity cards filter
    s.page.get_by_role("button", name="Critical").click()
    s.page.wait_for_function("() => document.querySelectorAll('.health-group').length === 1")
    assert s.page.url.endswith("severity=critical")
    s.page.get_by_role("button", name="Reset").click()
    s.page.wait_for_function("() => document.querySelectorAll('.health-group').length > 1")
    # filter by finding type
    s.page.click('button[role=combobox][aria-label="All finding types"]')
    s.page.click(".select-opt:has-text('Weak RSA key')")
    s.page.wait_for_function("() => document.querySelectorAll('.health-group').length === 1")
    body = s.page.inner_text("#main")
    assert "RSA key is only 1024 bits" in body and "Re-issue the certificate" in body
    assert s.problems == []


def test_health_page_in_turkish(make_session):
    s = make_session("viewer", locale="tr-TR")
    s.goto("health")
    text = s.page.inner_text("#main")
    assert "Sağlık" in text and "Kritik" in text and "RSA anahtarı yalnızca" in text
    import re
    assert not re.search(r"\b(finding|health|severity)\.[a-z_.]+", text), text


def test_certificate_findings_column_filter_and_tab(make_session):
    s = make_session("viewer")
    st, items = s.api("get", "/api/findings?severity=critical")
    weak = next(i for i in items["items"] if i["code"] == "key.weak_rsa")
    s.goto("certificates")
    assert s.page.locator("th:has-text('Findings')").count() == 1
    s.page.click('button[role=combobox][aria-label="All findings"]')
    s.page.click(".select-opt:has-text('Critical')")
    s.page.wait_for_timeout(300)
    assert s.page.locator("tbody tr").count() >= 1
    # detail page tab
    import urllib.parse
    s.goto("certificates/" + urllib.parse.quote(weak["uid"], safe=""))
    assert s.page.locator("#cert-pane-findings").is_hidden()
    s.page.get_by_role("tab", name="Findings").click()
    assert s.page.locator("#cert-pane-findings").is_visible() and s.page.locator("#cert-pane-overview").is_hidden()
    assert "RSA key is only 1024 bits" in s.page.inner_text("#cert-pane-findings")
    assert s.page.get_by_role("tab", name="Findings").get_attribute("aria-selected") == "true"
    s.page.get_by_role("tab", name="Overview").click()
    assert s.page.locator("#cert-pane-overview").is_visible()


def test_dashboard_health_and_operations(make_session):
    s = make_session("viewer")
    s.goto("dashboard")
    text = s.page.inner_text("#main")
    assert "Certificate health" in text and "Renewal operations" in text
    assert s.page.locator(".ops-stats .ops-num").count() >= 7
    assert "Success rate" in text and "Mean time to recover" in text
    s.page.get_by_role("button", name="90 days").click()
    assert s.page.get_by_role("button", name="90 days").get_attribute("aria-pressed") == "true"
    s.page.locator(".panel:has(h2:has-text('Certificate health'))").get_by_role("link", name="Critical").click()
    s.page.wait_for_selector("h1:has-text('Health')")
    assert "severity=critical" in s.page.url


# ---------------------------------------------------------------- simulation
def test_policy_editor_simulate_shows_table_and_timeline(make_session):
    s = make_session("viewer")
    st, pols = s.api("get", "/api/policies")
    pid = next(p["id"] for p in pols if p["name"] == "Production routes")
    s.goto(f"policies/{pid}")
    s.page.get_by_role("button", name="Simulate").click()
    dlg = s.page.locator("[role=dialog]")
    dlg.wait_for()
    dlg.locator("table").first.wait_for()
    text = dlg.inner_text()
    assert "Policy simulation" in text and "Automatic" in text
    assert dlg.locator(".sim-timeline svg").count() == 1
    assert dlg.locator("tbody tr").count() >= 1
    dlg.get_by_role("button", name="90 days").click()
    s.page.wait_for_timeout(500)
    dlg.locator("table").first.wait_for()
    s.page.keyboard.press("Escape")
    s.page.wait_for_selector("[role=dialog]", state="detached")
    assert s.problems == []


def test_unsaved_draft_simulation_uses_form_values(make_session):
    s = make_session("admin")
    s.goto("policies/new")
    s.page.get_by_label("Name", exact=True).fill("Everything at once")
    s.page.get_by_label("Priority").fill("9000")
    s.page.get_by_role("button", name="Simulate").click()
    dlg = s.page.locator("[role=dialog]")
    dlg.locator("tbody tr").first.wait_for()
    assert "Everything at once" in dlg.inner_text()
    st, pols = s.api("get", "/api/policies")
    assert all(p["name"] != "Everything at once" for p in pols)  # nothing was saved


def test_policies_list_simulate_all_with_multi_match(make_session):
    s = make_session("viewer")
    s.goto("policies")
    s.page.get_by_role("button", name="Simulate all").click()
    dlg = s.page.locator("[role=dialog]")
    dlg.locator("tbody tr").first.wait_for()
    dlg.get_by_role("tab", name="Uncovered").click()
    assert dlg.locator("tbody tr").count() >= 1 or "covered by a policy" in dlg.inner_text()
    dlg.get_by_role("tab", name="All").click()
    assert dlg.locator("tbody tr").count() >= 1


# ---------------------------------------------------------------- policy export / import
def test_policy_export_download_and_import_flow(make_session, tmp_path):
    s = make_session("admin")
    s.goto("policies")
    # export all as YAML
    s.page.get_by_role("button", name="Export").click()
    dl, raw = download_text(s.page, lambda: s.page.get_by_role("menuitem", name="All policies (YAML)").click())
    doc = yaml.safe_load(raw)
    assert doc["format"] == "certrotate-policies" and len(doc["policies"]) >= 3 and dl.suggested_filename.endswith(".yaml")
    assert "token" not in raw.decode() and "password" not in raw.decode()
    # selected only
    s.page.locator("tbody tr").first.locator("input[type=checkbox]").check()
    s.page.get_by_role("button", name="Export").click()
    dl, raw = download_text(s.page, lambda: s.page.get_by_role("menuitem", name="Selected, 1 (JSON)").click())
    assert len(json.loads(raw)["policies"]) == 1
    # import: change one policy, add a new one
    doc["policies"][0]["renew_before_days"] = 44
    doc["policies"].append({"name": "Imported from file", "mode": "Manual", "issuer": None, "description": "Türkçe açıklama ğüşiöç"})
    f = tmp_path / "pols.yaml"
    f.write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
    s.page.get_by_role("button", name="Import").click()
    dlg = s.page.locator("[role=dialog]")
    dlg.locator("input[type=file]").set_input_files(str(f))
    dlg.locator("tbody tr").first.wait_for()
    assert "Create: 1" in dlg.inner_text() and "Skip: 3" in dlg.inner_text()
    apply_btn = dlg.get_by_role("button", name="Import")
    assert apply_btn.is_enabled()
    # nothing written by the preview
    assert all(p["name"] != "Imported from file" for p in s.api("get", "/api/policies")[1])
    s.page.click('[role=dialog] button[role=combobox][aria-label="When a policy with the same name exists"]')
    s.page.click(".select-opt:has-text('Update it')")
    dlg.get_by_text("Update: 1").wait_for()
    text = dlg.inner_text()
    assert "Update: 1" in text and "renew_before_days" in text and "44" in text
    apply_btn.click()
    s.page.wait_for_selector(".toast:has-text('imported')")
    st, pols = s.api("get", "/api/policies")
    names = {p["name"]: p for p in pols}
    assert names["Imported from file"]["description"] == "Türkçe açıklama ğüşiöç"
    assert names[doc["policies"][0]["name"]]["renew_before_days"] == 44
    st, audit = s.api("get", "/api/audit?action=policy.import*")
    assert any(a["action"] == "policy.import" for a in audit)


def test_import_shows_errors_and_blocks_apply(make_session):
    s = make_session("admin")
    s.goto("policies")
    s.page.get_by_role("button", name="Import").click()
    dlg = s.page.locator("[role=dialog]")
    dlg.locator("textarea").fill(json.dumps({"format": "certrotate-policies", "version": 1, "policies": [{"name": "bad", "mode": "Sometimes"}]}))
    dlg.get_by_role("button", name="Preview").click()
    dlg.locator("tbody tr").first.wait_for()
    assert "mode must be" in dlg.inner_text() and "Invalid: 1" in dlg.inner_text()
    assert dlg.get_by_role("button", name="Import").is_disabled()
    dlg.locator("textarea").fill("not a policy file: [")
    dlg.get_by_role("button", name="Preview").click()
    dlg.locator(".alert-bad").wait_for()


def test_import_hidden_for_non_admin(make_session):
    s = make_session("operator")
    s.goto("policies")
    assert s.page.get_by_role("button", name="Import").count() == 0
    assert s.page.get_by_role("button", name="Export").count() == 1


# ---------------------------------------------------------------- inventory export
def test_inventory_export_quick_csv_and_json(make_session):
    s = make_session("viewer")
    s.goto("certificates")
    s.page.get_by_role("button", name="Export").click()
    dl, raw = download_text(s.page, lambda: s.page.get_by_role("menuitem", name="CSV for Excel (UTF-8 with BOM)").click())
    assert raw.startswith(b"\xef\xbb\xbf") and dl.suggested_filename.endswith(".csv")
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
    st, api_items = s.api("get", "/api/certificates")
    assert len(rows) - 1 == len(api_items)
    s.page.get_by_role("button", name="Export").click()
    dl, raw = download_text(s.page, lambda: s.page.get_by_role("menuitem", name="JSON").click())
    assert len(json.loads(raw)) == len(api_items)


def test_inventory_export_respects_filters_and_chosen_columns(make_session):
    s = make_session("viewer")
    s.goto("certificates?status=expired")
    s.page.get_by_role("button", name="Export").click()
    s.page.get_by_role("menuitem", name="Choose columns and format...").click()
    dlg = s.page.locator("[role=dialog]")
    assert "status=expired" in dlg.inner_text()
    dlg.get_by_role("button", name="None").click()
    dlg.get_by_label("Name", exact=True).check()
    dlg.get_by_label("Findings", exact=True).check()
    dl, raw = download_text(s.page, lambda: dlg.get_by_role("button", name="Download").click())
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
    assert rows[0] == ["name", "findings"]
    st, api_items = s.api("get", "/api/certificates?status=expired")
    assert len(rows) - 1 == len(api_items) >= 1
    assert all("expiry.expired" in r[1] for r in rows[1:])


def test_inventory_export_dialog_needs_a_column_and_toggles_bom(make_session):
    s = make_session("viewer")
    s.goto("certificates")
    s.page.get_by_role("button", name="Export").click()
    s.page.get_by_role("menuitem", name="Choose columns and format...").click()
    dlg = s.page.locator("[role=dialog]")
    dlg.get_by_role("button", name="None").click()
    dlg.get_by_role("button", name="Download").click()
    s.page.wait_for_selector(".toast:has-text('at least one column')")
    dlg.get_by_role("button", name="Default").click()
    s.page.click('[role=dialog] button[role=combobox][aria-label="Format"]')
    s.page.click(".select-opt:has-text('JSON')")
    assert dlg.get_by_label("Add a UTF-8 byte order mark", exact=False).is_hidden()
    xlsx = s.api("get", "/api/inventory/export/options")[1]["xlsx_available"]
    assert (dlg.locator(".select-opt:has-text('XLSX')").count() > 0) == xlsx  # offered only when openpyxl is installed
