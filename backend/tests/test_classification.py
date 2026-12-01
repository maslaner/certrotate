import pytest

from app.domain import classify
from tests.conftest import old_cert, token_for

DEFAULTS = classify.DEFAULT_PREFIXES


@pytest.mark.parametrize("ns,expected,reason", [
    ("openshift", True, "namespace"), ("openshift-ingress", True, "namespace"), ("kube-system", True, "namespace"), ("kube-public", True, "namespace"),
    ("kube-node-lease", True, "namespace"), ("default", False, ""), ("shop", False, ""), ("openshiftx", False, ""), ("my-openshift-app", False, ""),
])
def test_namespace_classification(ns, expected, reason):
    assert classify.classify({"namespace": ns, "kind": "Secret"}, DEFAULTS) == (expected, reason)


def test_platform_roles_and_trust_bundle_are_system_in_any_namespace():
    assert classify.classify({"namespace": "custom", "kind": "Secret", "roles": ["apiserver"]}, []) == (True, "platform")
    assert classify.classify({"namespace": "custom", "kind": "TrustBundle"}, []) == (True, "platform")


def test_override_annotations_win():
    assert classify.classify({"namespace": "shop", "system_override": True}, DEFAULTS) == (True, "override")
    assert classify.classify({"namespace": "openshift-monitoring", "system_override": False}, DEFAULTS) == (False, "override_user")
    assert classify.classify({"namespace": "openshift-config", "roles": ["apiserver"], "system_override": False}, DEFAULTS) == (False, "override_user")
    assert classify.override_of({"certrotate.io/system": "True"}) is True
    assert classify.override_of({"certrotate.io/system": "false"}, {"certrotate.io/system": "true"}) is False
    assert classify.override_of(None, {}, {"certrotate.io/system": "maybe"}) is None


def test_parse_patterns_validation():
    assert classify.parse_patterns("Openshift, openshift-* \n kube-*,openshift") == ["openshift", "openshift-*", "kube-*"]
    for bad in (["bad ns"], ["../x"], ["a" * 80], [str(i) for i in range(60)], [5]):
        with pytest.raises(classify.ClassifyError):
            classify.parse_patterns(bad)


def _by_id(client, h, query=""):
    return {c["id"]: c for c in client.get("/api/certificates?refresh=true" + query, headers=h).json()}


def test_records_carry_system_flags(client, admin, kube):
    c, k = old_cert("a.test", 100)
    kube.add_tls_secret("shop", "forced-system", c, k, {"certrotate.io/system": "true"})
    kube.add_tls_secret("openshift-monitoring", "forced-user", c, k, {"certrotate.io/system": "false"})
    kube.add_tls_secret("kube-system", "plain", c, k)
    items = _by_id(client, admin)
    assert items["secret:openshift-ingress:custom-default"]["system"] is True
    assert items["secret:openshift-ingress:custom-default"]["system_reason"] == "platform"
    assert items["secret:shop:forced-system"]["system_reason"] == "override"
    assert items["secret:openshift-monitoring:forced-user"]["system"] is False
    assert items["secret:kube-system:plain"]["system_reason"] == "namespace"
    assert items["route:payments:payments-api"]["system"] is False and items["route:payments:payments-api"]["system_reason"] == ""


def test_namespace_label_override(client, admin, kube):
    c, k = old_cert("b.test", 100)
    kube.add_tls_secret("payments", "tls-b", c, k)
    kube.namespaces["payments"] = ({"owner": "team-payments", "certrotate.io/system": "true"}, {})
    assert _by_id(client, admin)["secret:payments:tls-b"]["system_reason"] == "override"


def test_scope_param_and_counts(client, admin):
    everything = _by_id(client, admin)
    user = client.get("/api/certificates?scope=user", headers=admin)
    system = client.get("/api/certificates?scope=system", headers=admin)
    assert {i["id"] for i in user.json()} == {i for i, r in everything.items() if not r["system"]}
    assert {i["id"] for i in system.json()} == {i for i, r in everything.items() if r["system"]} == {"secret:openshift-ingress:custom-default"}
    assert user.headers["X-Total-Count"] == str(len(user.json())) and len(user.json()) + len(system.json()) == len(everything)
    # combines with the other filters and with paging
    one = client.get("/api/certificates?scope=user&namespace=shop&limit=1", headers=admin)
    assert one.headers["X-Total-Count"] == "2" and len(one.json()) == 1
    assert client.get("/api/certificates?scope=bogus", headers=admin).status_code == 422
    assert len(client.get("/api/certificates", headers=admin).json()) == len(everything)


def test_dashboard_scope(client, admin):
    _by_id(client, admin)
    d = client.get("/api/dashboard", headers=admin).json()
    assert d["scope_counts"] == {"user": 3, "system": 1, "all": 4} and d["total"] == 4 and d["scope"] == "all"
    u = client.get("/api/dashboard?scope=user", headers=admin).json()
    assert u["total"] == 3 and u["scope_counts"]["system"] == 1 and u["critical_targets"] == 0
    s = client.get("/api/dashboard?scope=system", headers=admin).json()
    assert s["total"] == 1 and s["critical_targets"] == 1


def test_policy_preview_and_csv_scope(client, admin):
    _by_id(client, admin)
    body = {"name": "all", "selector": {}, "renew_before_days": 30}
    allv = client.post("/api/policies/preview", json=body, headers=admin).json()
    user = client.post("/api/policies/preview?scope=user", json=body, headers=admin).json()
    assert user["count"] <= allv["count"] and all(not i["system"] for i in user["items"])
    csv_user = client.get("/api/reports/inventory.csv?scope=user", headers=admin).text
    assert "custom-default" not in csv_user and "custom-default" in client.get("/api/reports/inventory.csv", headers=admin).text
    assert isinstance(client.get("/api/schedule?scope=user", headers=admin).json(), list)


def test_classification_settings_roundtrip(client, admin, ctx, settings):
    cur = client.get("/api/settings/classification", headers=admin).json()
    assert cur["system_namespace_prefixes"] == DEFAULTS and cur["source"] == "env"
    pv = client.post("/api/settings/classification/preview", json={"system_namespace_prefixes": ["shop"]}, headers=admin).json()
    assert pv["total"] == 4 and pv["system_namespaces"] == ["openshift-ingress", "shop"] and pv["system"] == 3
    # preview does not save
    assert client.get("/api/settings/classification", headers=admin).json()["system_namespace_prefixes"] == DEFAULTS
    r = client.put("/api/settings/classification", json={"system_namespace_prefixes": "shop, openshift-*"}, headers=admin)
    assert r.status_code == 200 and r.json()["system_namespace_prefixes"] == ["shop", "openshift-*"] and r.json()["source"] == "stored"
    # takes effect without a rescan
    scoped = client.get("/api/certificates?scope=system", headers=admin).json()
    assert {i["namespace"] for i in scoped} == {"shop", "openshift-ingress"}
    assert client.put("/api/settings/classification", json={"system_namespace_prefixes": ["bad name"]}, headers=admin).status_code == 422
    assert client.put("/api/settings/classification", json={"system_namespace_prefixes": []}, headers=admin).json()["system_namespace_prefixes"] == []


def test_classification_settings_admin_only(client, settings):
    for role in ("viewer", "operator", "approver"):
        h = token_for(settings, role, [role])
        assert client.get("/api/settings/classification", headers=h).status_code == 403
        assert client.put("/api/settings/classification", json={"system_namespace_prefixes": []}, headers=h).status_code == 403
        assert client.post("/api/settings/classification/preview", json={}, headers=h).status_code == 403
