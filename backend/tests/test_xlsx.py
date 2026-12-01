"""XLSX export, opened back with openpyxl: values, types, formula safety, characters Excel cannot carry."""
import io

import pytest

openpyxl = pytest.importorskip("openpyxl")

from app.services import inventory_export as X  # noqa: E402

EVIL = ["=1+1", "+SUM(A1)", "-2+3", "@SUM(A1)", "=HYPERLINK(\"http://evil\",\"x\")", "\t=cmd", "\r=cmd"]


def load(data):
    return openpyxl.load_workbook(io.BytesIO(data))


def test_xlsx_round_trip_types_and_header():
    recs = [{"cluster_name": "prod", "name": "api", "namespace": "shop", "days_left": 12, "critical": True, "hosts": ["a.example", "b.example"], "key_size": 3072, "uid": "u1"},
            {"cluster_name": "prod", "name": "ünï-çödé ğ", "namespace": "shop", "days_left": None, "uid": "u2"}]
    cols = ["cluster", "name", "days_left", "critical", "hosts", "key_size"]
    wb = load(X.build_xlsx(recs, cols))
    assert wb.sheetnames == ["inventory"]
    ws = wb["inventory"]
    got = [[c.value for c in row] for row in ws.iter_rows()]
    assert got[0] == cols
    assert got[1] == ["prod", "api", 12, "true", "a.example; b.example", 3072]
    assert got[2][1] == "ünï-çödé ğ" and got[2][2] in (None, "")
    assert ws["C2"].data_type == "n" and ws["B2"].data_type == "s"
    assert ws.freeze_panes == "A2" and ws["A1"].font.bold


@pytest.mark.parametrize("evil", EVIL)
def test_formula_like_text_is_stored_as_text_not_a_formula(evil):
    wb = load(X.build_xlsx([{"name": evil, "uid": "u"}], ["name"]))
    cell = wb["inventory"]["A2"]
    assert cell.data_type == "s" and cell.value == evil.replace("\r", "\n")     # (XML turns a bare CR into LF) # the original text, no formula, no stray apostrophe
    assert cell.quotePrefix is True
    wb2 = openpyxl.load_workbook(io.BytesIO(X.build_xlsx([{"name": evil, "uid": "u"}], ["name"])), data_only=False)
    assert wb2["inventory"]["A2"].data_type != "f"


def test_plain_text_has_no_quote_prefix_and_raw_xml_has_no_formula_element():
    import zipfile
    data = X.build_xlsx([{"name": "=1+1", "namespace": "ok", "uid": "u"}], ["name", "namespace"])
    wb = load(data)
    assert wb["inventory"]["B2"].quotePrefix is False
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        sheet = z.read("xl/worksheets/sheet1.xml").decode()
    assert "<f>" not in sheet and "<f " not in sheet


def test_control_characters_and_huge_text_do_not_break_the_file():
    recs = [{"name": "a\x00b\x07c\x1fd", "subject": "x" * 50000, "uid": "u"}]
    ws = load(X.build_xlsx(recs, ["name", "subject"]))["inventory"]
    assert ws["A2"].value == "abcd" and len(ws["B2"].value) == X.XLSX_MAX_CELL


def test_empty_inventory_is_header_only():
    ws = load(X.build_xlsx([], ["name", "namespace"]))["inventory"]
    assert [[c.value for c in r] for r in ws.iter_rows()] == [["name", "namespace"]]


def test_api_download_matches_csv_and_flags_availability(client, admin, refresh):
    o = client.get("/api/inventory/export/options", headers=admin).json()
    assert o["xlsx_available"] is True and "xlsx" in o["formats"]
    r = client.get("/api/inventory/export", params={"format": "xlsx", "columns": "namespace,name,days_left"}, headers=admin)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    assert r.headers["content-disposition"].endswith('.xlsx"')
    ws = load(r.content)["inventory"]
    got = [[c.value for c in row] for row in ws.iter_rows()]
    assert got[0] == ["namespace", "name", "days_left"]
    csv_rows = client.get("/api/inventory/export", params={"columns": "namespace,name,days_left"}, headers=admin).text.strip().splitlines()
    assert len(got) == len(csv_rows) == int(r.headers["x-total-count"]) + 1


def test_xlsx_unavailable_is_reported(client, admin, monkeypatch):
    monkeypatch.setattr(X, "xlsx_available", lambda: False)
    o = client.get("/api/inventory/export/options", headers=admin).json()
    assert o["xlsx_available"] is False and "xlsx" not in o["formats"]
    r = client.get("/api/inventory/export", params={"format": "xlsx"}, headers=admin)
    assert r.status_code == 422 and r.json()["code"] == "export.format_unavailable"
