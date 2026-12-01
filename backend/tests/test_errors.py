"""Error envelope: detail stays English, code/params are stable and machine-readable."""
from tests.conftest import token_for


def test_not_found_has_code_and_detail(client, admin):
    r = client.get("/api/policies/nope", headers=admin)
    assert r.status_code == 404
    assert r.json() == {"detail": "policy not found", "code": "policy.not_found"}


def test_unauthenticated_and_permission_codes(client, settings):
    assert client.get("/api/policies").json()["code"] == "auth.required"
    viewer = token_for(settings, "v", ["viewer"])
    r = client.post("/api/discovery/run", headers=viewer)
    assert r.status_code == 403
    body = r.json()
    assert body["code"] == "auth.permission_required" and body["params"]["cap"] and body["detail"]


def test_params_are_included(client, admin):
    r = client.post("/api/issuers", headers=admin, json={"name": "x", "type": "bogus"})
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "issuer.type_invalid" and "types" in body["params"]


def test_engine_error_is_coded(client, admin):
    r = client.post("/api/requests/doesnotexist/cancel", headers=admin)
    assert r.status_code == 404
    assert r.json()["code"] == "request.not_found"


def test_validation_errors_keep_list_detail_and_get_code(client, admin):
    r = client.post("/api/auth/login", json={})
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "validation.failed" and isinstance(body["detail"], list)


def test_login_failure_and_retry_after(client):
    r = client.post("/api/auth/login", json={"username": "nobody", "password": "x"})
    assert r.status_code == 401 and r.json()["code"] in ("auth.invalid_credentials", "auth.denied")
