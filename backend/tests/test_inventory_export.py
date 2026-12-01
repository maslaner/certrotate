"""Inventory export: filters, columns, CSV injection, unicode, BOM, streaming and permissions."""
import csv
import io
import json

from app.domain import certs
from app.services import inventory_export as X
from tests.conftest import token_for

EVIL = ['=HYPERLINK("http://evil.example","x")', "+1+1", "-2+3", "@SUM(A1)", "\t=cmd", "\r=cmd", "normal", "ünïcödé ğüşıöç 日本語 🔒"]


def rows(text):
    return list(csv.reader(io.StringIO(text)))


def test_safe_cell_unit():
    assert [X.safe_cell(v) for v in EVIL[:6]] == ["'" + v for v in EVIL[:6]]
    assert X.safe_cell("normal") == "normal" and X.safe_cell(-5) == -5 and X.safe_cell(None) is None and X.safe_cell("") == ""
    assert X.flat(["-x", "y"]) == "-x; y" and X.flat(None) == "" and X.flat(True) == "true"


def test_columns_validation():
    assert X.resolve_columns("name, status,name") == ["name", "status"]
    assert X.resolve_columns(None) == X.DEFAULT_COLUMNS
    for bad in ("name,bogus", " , "):
        try:
            X.resolve_columns(bad)
        except X.ExportError as e:
            assert e.code in ("export.bad_column", "export.no_columns")
        else:
            raise AssertionError(bad)


def test_csv_default_columns_and_filters(client, admin, refresh):
    r = client.get("/api/inventory/export", headers=admin)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"] and r.headers["content-disposition"].endswith('.csv"')
    data = rows(r.text)
    assert data[0] == X.DEFAULT_COLUMNS and len(data) - 1 == int(r.headers["x-total-count"]) >= 4
    assert not r.content.startswith(b"\xef\xbb\xbf")
    # same filters as /api/certificates
    for flt in ({"namespace": "shop"}, {"kind": "Route"}, {"q": "payments"}, {"status": "ok"}, {"owner": "unknown"}, {"cluster": "default"}):
        api = client.get("/api/certificates", params=flt, headers=admin).json()
        got = rows(client.get("/api/inventory/export", params={**flt, "columns": "namespace,name"}, headers=admin).text)[1:]
        assert sorted(g[0] + "/" + g[1] for g in got) == sorted(f"{c['namespace']}/{c['name']}" for c in api), flt
    assert len(rows(client.get("/api/inventory/export", params={"namespace": "nowhere"}, headers=admin).text)) == 1  # header only


def test_selected_columns_order_and_bom(client, admin, refresh):
    r = client.get("/api/inventory/export", params={"columns": "name,namespace,days_left,findings", "bom": "true"}, headers=admin)
    assert r.content.startswith(b"\xef\xbb\xbf")
    data = rows(r.content.decode("utf-8-sig"))
    assert data[0] == ["name", "namespace", "days_left", "findings"]
    assert client.get("/api/inventory/export", params={"columns": "name,secret_key"}, headers=admin).status_code == 422
    assert client.get("/api/inventory/export", params={"format": "pdf"}, headers=admin).status_code == 422


def test_csv_injection_and_unicode_end_to_end(client, admin, kube, refresh):
    cert, key = certs.make_self_signed("evil.test", ["evil.test"], 300)
    kube.add_route("shop", "evil", "evil.test", certs.pem(cert), key and certs.key_pem(key), ann={"certrotate.io/owner": '=HYPERLINK("http://evil.example","x")'})
    kube.add_route("shop", "ünï-日本", "unicode.test", certs.pem(cert), certs.key_pem(key), ann={"certrotate.io/owner": "+90 555 000"})
    kube.add_tls_secret("shop", "dash", certs.pem(cert), certs.key_pem(key), {"certrotate.io/owner": "-cmd|calc"})
    kube.add_tls_secret("shop", "at", certs.pem(cert), certs.key_pem(key), {"certrotate.io/owner": "@SUM(1+1)"})
    client.post("/api/discovery/run", headers=admin)
    text = client.get("/api/inventory/export", params={"namespace": "shop", "columns": "name,owner", "bom": "1"}, headers=admin).content.decode("utf-8-sig")
    by_name = {r[0]: r[1] for r in rows(text)[1:]}
    assert by_name["evil"] == "'=HYPERLINK(\"http://evil.example\",\"x\")"
    assert by_name["dash"] == "'-cmd|calc" and by_name["at"] == "'@SUM(1+1)"
    assert by_name["ünï-日本"] == "'+90 555 000"
    assert "ünï-日本" in text  # unicode intact
    # no cell of any column starts with a dangerous character
    full = rows(client.get("/api/inventory/export", params={"columns": ",".join(X.COLUMNS)}, headers=admin).text)
    for row in full[1:]:
        for cell in row:
            assert cell[:1] not in X.DANGEROUS, cell
    # a negative day count is a number, not text, and stays unquoted
    expired = client.get("/api/inventory/export", params={"columns": "days_left"}, headers=admin).text
    assert all(not c.startswith("'") for (c,) in rows(expired)[1:])


def test_json_export_keeps_types(client, admin, refresh):
    r = client.get("/api/inventory/export", params={"format": "json", "columns": "name,days_left,hosts,critical,findings"}, headers=admin)
    assert r.headers["content-type"].startswith("application/json") and r.headers["content-disposition"].endswith('.json"')
    data = json.loads(r.content)
    assert len(data) == int(r.headers["x-total-count"]) and set(data[0]) == {"name", "days_left", "hosts", "critical", "findings"}
    assert isinstance(data[0]["hosts"], list) and isinstance(data[0]["critical"], bool)
    assert json.loads(client.get("/api/inventory/export", params={"format": "json", "namespace": "nowhere"}, headers=admin).content) == []


def test_ui_only_filters_and_export_is_audited(client, admin, ctx, refresh):
    n_all = len(rows(client.get("/api/inventory/export", params={"columns": "name"}, headers=admin).text)) - 1
    ro = rows(client.get("/api/inventory/export", params={"columns": "readonly", "subset": "readonly"}, headers=admin).text)[1:]
    assert all(c == ["true"] for c in ro)
    soon = client.get("/api/inventory/export", params={"columns": "days_left", "expiring": 30}, headers=admin).text
    assert all(0 <= int(c) <= 30 for (c,) in rows(soon)[1:]) and 0 < len(rows(soon)) - 1 < n_all + 1
    assert client.get("/api/inventory/export", params={"subset": "bogus"}, headers=admin).status_code == 422
    last = [a for a in ctx.repo.audit_read(30) if a["action"] == "inventory.exported"]
    assert last and last[0]["format"] == "csv"


def test_options_permissions_and_xlsx(client, admin, settings, refresh):
    o = client.get("/api/inventory/export/options", headers=admin).json()
    assert "csv" in o["formats"] and "json" in o["formats"] and "name" in o["columns"] and ("xlsx" in o["formats"]) == X.xlsx_available()
    assert client.get("/api/inventory/export").status_code == 401
    assert client.get("/api/inventory/export", headers=token_for(settings, "v", ["viewer"])).status_code == 200
    r = client.get("/api/inventory/export", params={"format": "xlsx"}, headers=admin)
    if X.xlsx_available():
        assert r.status_code == 200 and r.content[:2] == b"PK"
    else:
        assert r.status_code == 422 and r.json()["code"] == "export.format_unavailable"


def test_large_inventory_streams_in_chunks():
    recs = [{"name": f"n{i}", "namespace": "x", "uid": f"u{i}"} for i in range(1000)]
    chunks = list(X.stream_csv(recs, ["name", "namespace"], bom=True))
    assert len(chunks) > 3 and chunks[0] == b"\xef\xbb\xbf"
    assert len(rows(b"".join(chunks).decode("utf-8-sig"))) == 1001


def test_finding_filter_and_search_matches_page_fields(client, admin, refresh):
    got = rows(client.get("/api/inventory/export", params={"finding": "medium", "columns": "name,findings"}, headers=admin).text)[1:]
    assert got and all("expiry.soon" in g[1] or "trust.self_signed" in g[1] or "ku." in g[1] for g in got)
    # q also finds certificates by SAN / used_by, as the page does
    sans = rows(client.get("/api/inventory/export", params={"q": "canary", "columns": "name"}, headers=admin).text)
    assert len(sans) >= 2
    assert client.get("/api/inventory/export", params={"finding": "bogus"}, headers=admin).status_code == 422
