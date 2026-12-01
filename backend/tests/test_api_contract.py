"""API contract: every error has a stable `code`, every list has X-Total-Count, and docs/api-error-codes.md is complete."""
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "backend" / "app"
CODE = r'"([a-z][a-z_0-9]*(?:\.[a-z_0-9]+)+)"'
H = {"X-CertRotate-CSRF": "1"}


def source_codes():
    found = set()
    for f in APP.rglob("*.py"):
        src = f.read_text()
        for pat in (r"ApiError\(\s*\d+\s*,\s*" + CODE, r"TokenError\(\s*\d+\s*,\s*" + CODE, r"EngineError\([^\n]*?,\s*\d+\s*,\s*(?:key\s*=\s*)?" + CODE):
            found |= set(re.findall(pat, src))
        for line in src.splitlines():
            if re.search(r"\b(ExportError|TemplateError|PolicyIOError|AnnotationError|CalendarError)\(", line):
                found |= {c for c in re.findall(CODE, line) if not c.startswith("timeline.")}
    return found


def test_every_error_code_in_the_source_is_documented_and_well_formed():
    doc = (ROOT / "docs" / "api-error-codes.md").read_text()
    documented = set(re.findall(r"^\| `([^`]+)` ", doc, re.M))
    codes = source_codes()
    assert len(codes) > 100
    assert not (codes - documented), f"undocumented error codes: {sorted(codes - documented)}"
    for c in codes | documented:
        assert re.fullmatch(r"[a-z][a-z_0-9]*(\.[a-z_0-9]+)+", c), c


def test_router_level_errors_carry_codes(client, admin):
    r = client.get("/api/nope", headers=admin)
    assert r.status_code == 404 and r.json()["code"] == "common.not_found" and r.json()["detail"]
    r = client.delete("/api/health", headers=admin)
    assert r.status_code == 405 and r.json()["code"] == "common.method_not_allowed"
    r = client.get("/api/certificates", params={"limit": "abc"}, headers=admin)
    assert r.status_code == 422 and r.json()["code"] == "validation.failed"
    assert client.get("/api/certificates").json()["code"] == "auth.required"


def test_unexpected_exception_is_a_coded_500_without_internals(app, admin, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("secret internals /etc/passwd")
    monkeypatch.setattr(app.state.ctx.repo, "audit_count", boom)
    c = TestClient(app, raise_server_exceptions=False)
    r = c.get("/api/audit", headers=admin)
    assert r.status_code == 500 and r.json() == {"detail": "internal error", "code": "common.internal_error"}


LIST_ENDPOINTS = ["/api/admin/sessions", "/api/approvals", "/api/audit", "/api/auth/sessions", "/api/certificates", "/api/issuers", "/api/notifications/channels",
                  "/api/notifications/history", "/api/notifications/rules", "/api/policies", "/api/requests", "/api/tags", "/api/tokens", "/api/users/tokens", "/api/views?page=certificates",
                  "/api/findings", "/api/settings/clusters"]


@pytest.mark.parametrize("path", LIST_ENDPOINTS)
def test_list_endpoints_report_x_total_count(client, admin, refresh, path):
    r = client.get(path, headers=admin)
    assert r.status_code == 200, (path, r.text[:200])
    body = r.json()
    if isinstance(body, list):
        assert r.headers["x-total-count"] == str(len(body)) or int(r.headers["x-total-count"]) >= len(body), path
    else:
        assert "x-total-count" in r.headers or "items" not in body, path


def test_paged_pages_report_total_from_the_body(client, admin, ctx):
    from tests.test_users import add_user
    for i in range(7):
        add_user(ctx, f"u{i}", ["viewer"])
    r = client.get("/api/users", params={"size": 3, "page": 2}, headers=admin)
    assert r.headers["x-total-count"] == str(r.json()["total"]) and len(r.json()["items"]) == 3
    assert int(r.headers["x-total-count"]) >= 7


def test_audit_paging_total_and_offset(client, admin, ctx):
    for i in range(12):
        ctx.repo.audit("tester", "test.event", detail=i)
    full = client.get("/api/audit", params={"action": "test.event", "limit": 100}, headers=admin)
    assert full.headers["x-total-count"] == "12" and len(full.json()) == 12
    p1 = client.get("/api/audit", params={"action": "test.event", "limit": 5}, headers=admin)
    p3 = client.get("/api/audit", params={"action": "test.event", "limit": 5, "offset": 10}, headers=admin)
    assert p1.headers["x-total-count"] == p3.headers["x-total-count"] == "12"
    assert [e["seq"] for e in p1.json()] == [e["seq"] for e in full.json()[:5]] and [e["seq"] for e in p3.json()] == [e["seq"] for e in full.json()[10:]]
    assert client.get("/api/audit", params={"offset": -1}, headers=admin).status_code == 422
    assert client.get("/api/audit", params={"limit": 0}, headers=admin).status_code == 200      # clamped, not an error


def test_requests_paging_total_and_offset(client, admin, ctx, refresh):
    for i in range(6):
        ctx.repo.req_create("c", f"cid{i}", "Failed", requested_by="t")
    r = client.get("/api/requests", params={"cluster": "c", "limit": 4}, headers=admin)
    assert r.headers["x-total-count"] == "6" and len(r.json()) == 4
    r2 = client.get("/api/requests", params={"cluster": "c", "limit": 4, "offset": 4}, headers=admin)
    assert r2.headers["x-total-count"] == "6" and len(r2.json()) == 2
    assert {x["id"] for x in r.json()}.isdisjoint({x["id"] for x in r2.json()})
    assert client.get("/api/requests", params={"cluster": "c", "status": "Failed,Active"}, headers=admin).headers["x-total-count"] == "6"
    assert client.get("/api/requests", params={"cluster": "none"}, headers=admin).headers["x-total-count"] == "0"


def test_streaming_and_non_json_responses_are_untouched(client, admin):
    r = client.get("/api/reports/audit.csv", headers=admin)
    assert r.status_code == 200 and "x-total-count" not in r.headers
    assert client.get("/api/health").json() == {"status": "ok"}
