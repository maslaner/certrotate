import socket

import pytest

from app.domain import certs
from tests.conftest import CA_CERT, CA_KEY, FakeKube, old_cert, sign, token_for

CID = "route:payments:payments-api"
UID = "default/" + CID


def certs_by_id(client, h):
    return {c["id"]: c for c in client.get("/api/certificates?refresh=true", headers=h).json()}


def test_inventory_covers_route_ingress_ingresscontroller(client, admin):
    items = certs_by_id(client, admin)
    route = items[CID]
    assert route["owner"] == "team-payments" or route["owner"] == "unknown"
    assert route["status"] == "expiring" and route["phase"] == "Scheduled" and route["uid"] == UID
    shop = items["secret:shop:shop-tls"]
    assert shop["used_by"] == ["Ingress shop/shop"] and shop["verify"]["host"] == "shop.test"
    ic = items["secret:openshift-ingress:custom-default"]
    assert ic["critical"] and ic["used_by"] == ["IngressController default"] and ic["verify"]["host"] == "canary-openshift-ingress-canary.apps.test"
    assert items["secret:shop:ignored"]["ignored"] is True


def test_platform_and_trust_bundle_discovery(client, admin, kube):
    c, k = old_cert("console.apps.test", 25)
    kube.add_tls_secret("openshift-config", "console-cert", c, k)
    c2, k2 = old_cert("registry.apps.test", 90)
    kube.add_tls_secret("openshift-config", "reg-cert", c2, k2)
    kube.crs["ingresses"] = {"spec": {"componentRoutes": [{"name": "console", "namespace": "openshift-console", "hostname": "console.apps.test", "servingCertKeyPairSecret": {"name": "console-cert"}}]}}
    kube.crs["imageregistry"] = None
    kube.crs["configs"] = {"spec": {"routes": [{"name": "r", "hostname": "registry.apps.test", "secretName": "reg-cert"}]}}
    kube.crs["proxies"] = {"spec": {"trustedCA": {"name": "user-ca-bundle"}}}
    ca_pem = certs.pem(CA_CERT)
    kube.configmaps[("openshift-config", "user-ca-bundle")] = {"data": {"ca-bundle.crt": ca_pem}}
    items = certs_by_id(client, admin)
    con = items["secret:openshift-config:console-cert"]
    assert con["roles"] == ["component:console"] and con["operators"] == ["console"] and con["critical"] and not con["readonly"]
    assert items["secret:openshift-config:reg-cert"]["operators"] == ["image-registry"]
    tb = [i for i in items.values() if i["kind"] == "TrustBundle"]
    assert len(tb) == 1 and tb[0]["readonly"] and not tb[0]["rotatable"] and tb[0]["days_left"] > 3000


def test_dashboard_numbers(client, admin):
    certs_by_id(client, admin)
    d = client.get("/api/dashboard", headers=admin).json()
    assert d["total"] == 4 and d["status"] == {"ok": 1, "expiring": 2, "critical": 1, "expired": 0, "invalid": 0}
    assert d["critical_targets"] == 1 and d["ignored"] == 1 and sum(b["count"] for b in d["buckets"]) == 4
    assert d["by_cluster"] == {"default": 4} and len(d["timeline"]) == 12 and len(d["activity"]["per_day"]) == 30
    assert client.get("/api/dashboard?cluster=nope", headers=admin).json()["total"] == 0


def test_role_matrix(client, settings):
    certs_by_id(client, token_for(settings, "a", ["admin"]))
    H = {r: token_for(settings, r, [r]) for r in ("viewer", "operator", "approver", "admin")}
    body = {"cluster": "default", "certificate_id": CID, "issuer_id": "manual"}
    cases = [("get", "/api/dashboard", None, {"viewer", "operator", "approver", "admin"}),
             ("post", "/api/requests", body, {"operator", "admin"}),
             ("get", "/api/settings/ldap", None, {"admin"}), ("get", "/api/notifications/channels", None, {"admin"}),
             ("post", "/api/policies", {"name": "x"}, {"admin"}), ("get", "/api/issuers", None, {"viewer", "operator", "approver", "admin"}),
             ("post", "/api/discovery/run", None, {"operator", "admin"}), ("get", "/api/audit/verify", None, {"viewer", "operator", "approver", "admin"})]
    for method, path, payload, allowed in cases:
        for role, h in H.items():
            if method == "post" and path == "/api/requests" and role in allowed:
                continue
            r = getattr(client, method)(path, headers=h, **({"json": payload} if payload is not None else {}))
            assert (r.status_code != 403) == (role in allowed), (path, role, r.status_code)


def test_viewer_does_not_see_issuer_secrets(client, ctx, settings):
    ctx.repo.entity_save("issuer", {"id": "adcs", "name": "AD CS", "type": "adcs", "url": "https://pki/certsrv", "password": "hunter2"})
    v = client.get("/api/issuers", headers=token_for(settings, "v", ["viewer"])).json()
    assert all(set(i) <= {"id", "name", "type"} for i in v)
    a = client.get("/api/issuers", headers=token_for(settings, "a", ["admin"])).json()
    assert "hunter2" not in str(a) and next(i for i in a if i["id"] == "adcs")["has_password"] is True


def test_request_flow_over_http(client, admin, settings, kube, served):
    certs_by_id(client, admin)
    op = token_for(settings, "ayse", ["operator"])
    r = client.post("/api/requests", headers=op, json={"cluster": "default", "certificate_id": CID, "issuer_id": "manual"})
    assert r.status_code == 200 and r.json()["status"] == "PendingCA"
    rid = r.json()["id"]
    assert client.post("/api/requests", headers=op, json={"cluster": "default", "certificate_id": CID}).status_code == 409
    csr = client.get(f"/api/requests/{rid}/csr", headers=op).json()["csr"]
    leaf = sign(csr, CA_KEY, CA_CERT)
    bad = client.post(f"/api/requests/{rid}/import", headers=op, json={"certificate": certs.pem(CA_CERT)})
    assert bad.status_code == 422
    ok = client.post(f"/api/requests/{rid}/import", headers=op, json={"certificate": certs.pem(leaf), "chain": certs.pem(CA_CERT)})
    assert ok.json()["status"] == "Waiting" and ok.json()["can_decide"] is False
    assert client.post(f"/api/requests/{rid}/apply", headers=op, json={"override_window": True}).status_code == 403
    done = client.post(f"/api/requests/{rid}/apply", headers=op, json={})
    assert done.json()["status"] == "Active" and done.json()["verified"] is True
    assert [t["phase"] for t in done.json()["timeline"]][-1] == "Active"
    assert "chain_pem" not in done.json()
    lst = client.get("/api/requests?status=Active", headers=op).json()
    assert len(lst) == 1 and lst[0]["uid"] == UID


def test_approvals_over_http(client, settings, admin):
    certs_by_id(client, admin)
    op, ap = token_for(settings, "ayse", ["operator"]), token_for(settings, "mehmet", ["approver"])
    r = client.post("/api/requests", headers=op, json={"cluster": "default", "certificate_id": "secret:openshift-ingress:custom-default", "issuer_id": "ca"})
    assert r.json()["status"] == "AwaitingApproval"
    pend = client.get("/api/approvals", headers=ap).json()
    assert len(pend) == 1 and pend[0]["can_decide"] is True
    assert client.get("/api/approvals", headers=op).json()[0]["can_decide"] is False
    assert client.post(f"/api/requests/{r.json()['id']}/approve", headers=op, json={}).status_code == 403
    res = client.post(f"/api/requests/{r.json()['id']}/reject", headers=ap, json={"comment": "freeze week"})
    assert res.json()["status"] == "Cancelled"
    assert client.post(f"/api/requests/{r.json()['id']}/approve", headers=ap, json={}).status_code == 409


def test_policy_crud_preview_windows_schedule(client, admin):
    certs_by_id(client, admin)
    body = {"name": "Prod routes", "mode": "Auto", "issuer_id": "ca", "renew_before_days": 30, "selector": {"kinds": ["Route"], "namespaces": ["pay*"]},
            "window": {"enabled": True, "cron": "0 2 * * 2,4", "duration_minutes": 180, "timezone": "Europe/Istanbul"}}
    assert client.post("/api/policies", headers=admin, json={**body, "issuer_id": "nope"}).status_code == 422
    assert client.post("/api/policies", headers=admin, json={**body, "window": {"enabled": True, "cron": "bad"}}).status_code == 422
    assert client.post("/api/policies", headers=admin, json={**body, "issuer_id": ""}).status_code == 422
    pol = client.post("/api/policies", headers=admin, json=body).json()
    lst = client.get("/api/policies", headers=admin).json()
    assert lst[0]["covered"] == 1 and len(lst[0]["next_windows"]) == 3
    prev = client.post("/api/policies/preview", headers=admin, json=body).json()
    assert prev["count"] == 1 and prev["due"] == 1 and prev["items"][0]["name"] == "payments-api"
    w = client.post("/api/policies/windows", headers=admin, json=body["window"]).json()
    assert len(w["windows"]) == 6 and "open_now" in w
    sched = client.get("/api/schedule?days=90", headers=admin).json()
    r = next(s for s in sched if s["name"] == "payments-api")
    assert r["policy"] == "Prod routes" and r["overdue"] is True and r["next_window"]
    up = client.put(f"/api/policies/{pol['id']}", headers=admin, json={**body, "renew_before_days": 14}).json()
    assert up["renew_before_days"] == 14
    assert client.delete(f"/api/policies/{pol['id']}", headers=admin).status_code == 200
    assert client.delete(f"/api/policies/{pol['id']}", headers=admin).status_code == 404


def test_cluster_settings_masked_and_multicluster(client, admin, ctx):
    other = FakeKube()
    c, k = old_cert("x.other.test", 12)
    other.add_route("shop", "x", "x.other.test", c, k)
    ctx.manager.kube_factory = lambda spec: other
    body = {"name": "Prod DR", "mode": "token", "api_server": "https://10.0.0.1:6443", "token": "s3cr3t-token-value", "ca_pem": "PEM"}
    assert client.post("/api/settings/clusters/test", json=body, headers=admin).json()["ok"] is True
    r = client.post("/api/settings/clusters", json=body, headers=admin)
    assert r.json()["id"] == "prod-dr" and r.json()["has_token"] is True and "token" not in r.json()
    listed = client.get("/api/settings/clusters", headers=admin).json()
    assert {c["id"] for c in listed} == {"default", "prod-dr"} and "s3cr3t-token-value" not in str(listed)
    assert {c["cluster"] for c in client.get("/api/certificates?refresh=true", headers=admin).json()} == {"default", "prod-dr"}
    assert client.get("/api/dashboard?cluster=prod-dr", headers=admin).json()["total"] == 1
    assert client.delete("/api/settings/clusters/prod-dr", headers=admin).status_code == 200
    assert client.delete("/api/settings/clusters/prod-dr", headers=admin).status_code == 404


@pytest.mark.parametrize("body", [{"name": "a", "mode": "token", "api_server": "http://x", "token": "t"}, {"name": "a", "mode": "token", "api_server": "https://x"},
                                  {"name": "a", "mode": "kubeconfig"}, {"name": "a", "mode": "bogus"}, {"name": " ", "mode": "incluster"}])
def test_cluster_validation(client, admin, body):
    assert client.post("/api/settings/clusters", json=body, headers=admin).status_code == 422


def test_unreachable_cluster_reported_not_fatal(client, admin, ctx):
    def boom(spec):
        raise RuntimeError("unreachable")
    ctx.manager.kube_factory = boom
    assert client.post("/api/settings/clusters", json={"name": "Bad", "mode": "token", "api_server": "https://x", "token": "t"}, headers=admin).status_code == 200
    bad = next(c for c in client.get("/api/settings/clusters", headers=admin).json() if c["id"] == "bad")
    assert "unreachable" in bad["error"]
    assert client.get("/api/certificates", headers=admin).status_code == 200


def test_kubeconfig_mode_passes_content(client, admin, ctx):
    seen = {}
    ctx.manager.kube_factory = lambda spec: seen.update(spec) or FakeKube()
    r = client.post("/api/settings/clusters", json={"name": "KC", "mode": "kubeconfig", "kubeconfig_text": "apiVersion: v1\nkind: Config\nusers:\n- name: u\n  user:\n    token: abc\nclusters:\n- name: c\n  cluster:\n    server: https://x\n", "context": "ctx"}, headers=admin)
    assert r.status_code == 200 and seen["mode"] == "kubeconfig" and seen["kubeconfig_text"].startswith("apiVersion") and seen["context"] == "ctx"


def test_issuer_crud_validation_and_test(client, admin, fake_http):
    assert client.post("/api/issuers", headers=admin, json={"name": "x", "type": "adcs"}).status_code == 422
    assert client.post("/api/issuers", headers=admin, json={"name": "x", "type": "adcs", "url": "https://p", "verify_tls": False}).status_code == 422
    assert client.post("/api/issuers", headers=admin, json={"name": "x", "type": "nope"}).status_code == 422
    srv = fake_http(lambda m, p, h, b: (200, {}, "ok"))
    r = client.post("/api/issuers", headers=admin, json={"name": "Corp ADCS", "type": "adcs", "url": srv.base + "/certsrv", "template": "T", "username": "u", "password": "p"})
    assert r.status_code == 200 and "password" not in r.json()
    assert client.post("/api/issuers/test", headers=admin, json={"id": r.json()["id"]}).json()["ok"] is True
    assert client.post("/api/issuers/test", headers=admin, json={"type": "adcs", "url": "http://127.0.0.1:1/certsrv"}).json()["ok"] is False
    assert client.delete("/api/issuers/manual", headers=admin).status_code == 409
    client.post("/api/policies", headers=admin, json={"name": "p", "mode": "Auto", "issuer_id": r.json()["id"]})
    assert client.delete(f"/api/issuers/{r.json()['id']}", headers=admin).status_code == 409


def test_channels_rules_settings_and_history(client, admin, webhook):
    assert client.post("/api/notifications/channels", headers=admin, json={"name": "s", "type": "slack", "url": "http://insecure"}).status_code == 422
    assert client.post("/api/notifications/channels", headers=admin, json={"name": "e", "type": "email", "host": "smtp"}).status_code == 422
    ch = client.post("/api/notifications/channels", headers=admin, json={"name": "hook", "type": "webhook", "url": webhook.url}).json()
    assert "url" not in ch and ch["has_url"] is True
    assert client.post("/api/notifications/channels/test", headers=admin, json={"id": ch["id"]}).json()["ok"] is True
    assert webhook.received and "test" in webhook.received[0][1].lower()
    webhook.status = 500
    assert client.post("/api/notifications/channels/test", headers=admin, json={"id": ch["id"]}).json()["ok"] is False
    hist = client.get("/api/notifications/history", headers=admin).json()
    assert [h["result"] for h in hist[:2]] == ["failed", "sent"]
    assert client.post("/api/notifications/rules", headers=admin, json={"name": "r", "events": [], "channels": [ch["id"]]}).status_code == 422
    client.post("/api/notifications/rules", headers=admin, json={"name": "r", "events": ["expiry"], "channels": [ch["id"]]}).json()
    assert client.put("/api/notifications/settings", headers=admin, json={"lang": "xx"}).status_code == 422
    st = client.put("/api/notifications/settings", headers=admin, json={"lang": "en", "thresholds": [60, 30, 7], "owner_routes": {"team-a": ch["id"]}}).json()
    assert st["thresholds"] == [60, 30, 7] and st["owner_routes"] == {"team-a": ch["id"]}
    assert client.delete(f"/api/notifications/channels/{ch['id']}", headers=admin).status_code == 200
    assert client.get("/api/notifications/rules", headers=admin).json()[0]["channels"] == []


def test_email_channel_delivery(ctx, settings):
    sent = []

    class SMTP:
        def __init__(self, host, port):
            sent.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def starttls(self, **k):
            sent.append(("starttls",))

        def login(self, u, p):
            sent.append(("login", u))

        def send_message(self, msg):
            sent.append(("msg", msg["To"], msg["Subject"]))
    ctx.notifier.smtp_factory = SMTP
    ch = {"type": "email", "host": "mail.corp", "port": 587, "security": "starttls", "username": "u", "password": "p", "to": "a@corp.test, b@corp.test", "from": "certrotate@corp.test"}
    ctx.notifier.deliver(ch, "Subject", "Body", "https://certrotate.corp")
    assert sent[0] == ("connect", "mail.corp", 587) and ("starttls",) in sent and sent[-1][1] == "a@corp.test, b@corp.test"


def test_reports(client, admin):
    certs_by_id(client, admin)
    inv = client.get("/api/reports/inventory.csv", headers=admin)
    assert inv.headers["content-type"].startswith("text/csv") and "payments-api" in inv.text and inv.text.startswith("﻿")
    assert "request" in client.get("/api/reports/rotations.csv", headers=admin).text
    assert client.get("/api/reports/audit.csv", headers=admin).status_code == 200
    pdf = client.get("/api/reports/summary.pdf?lang=tr", headers=admin)
    assert pdf.content[:5] == b"%PDF-" and len(pdf.content) > 2000


def test_audit_endpoint_filters_and_verify(client, admin, ctx):
    ctx.repo.audit("ayse", "rotated", "default", CID, serial="1")
    rows = client.get("/api/audit?actor=ayse", headers=admin).json()
    assert rows[0]["action"] == "rotated" and client.get("/api/audit?q=nothing-here", headers=admin).json() == []
    assert client.get("/api/audit/verify", headers=admin).json()["ok"] is True
    assert client.get(f"/api/certificates/{UID}/audit", headers=admin).json()[0]["actor"] == "ayse"


def test_metrics_requires_token(client, settings, ctx, admin):
    certs_by_id(client, admin)
    assert client.get("/metrics").status_code == 404
    ctx.settings.metrics_token = "prom-token"
    assert client.get("/metrics").status_code == 401
    r = client.get("/metrics", headers={"Authorization": "Bearer prom-token"})
    assert r.status_code == 200
    assert 'certrotate_certificate_expiry_seconds{cluster="default",kind="Route",name="payments-api",namespace="payments"}' in r.text
    assert 'certrotate_certificates_total{cluster="default",status="expiring"} 2.0' in r.text
    assert 'certrotate_cluster_up{cluster="default"} 1.0' in r.text


def test_rotation_metrics_counted(client, admin, ctx):
    certs_by_id(client, admin)
    ctx.settings.metrics_token = "t"
    ctx.engine.advance(ctx.engine.create_request("default", CID, "ayse", issuer_id="ca", mode="Auto")["id"])
    text = client.get("/metrics", headers={"Authorization": "Bearer t"}).text
    assert 'certrotate_rotation_total{cluster="default",result="success"} 1.0' in text


def test_acme_challenge_endpoint(client, ctx):
    ctx.repo.kv_set("acme-token:abc", {"value": "abc.thumb"})
    assert client.get("/.well-known/acme-challenge/abc").text == "abc.thumb"
    assert client.get("/.well-known/acme-challenge/zzz").status_code == 404


def test_audit_export_to_syslog_s3_and_cursor(client, admin, ctx):
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.bind(("127.0.0.1", 0))
    srv.settimeout(3)
    port = srv.getsockname()[1]
    puts = []

    class S3:
        def put_object(self, **kw):
            puts.append(kw)
    ctx.exporter.s3_factory = lambda cfg: S3()
    cfg = {"syslog_enabled": True, "syslog_host": "127.0.0.1", "syslog_port": port, "syslog_protocol": "udp", "s3_enabled": True, "s3_bucket": "audit", "s3_prefix": "certrotate", "access_key": "AK", "secret_key": "SK"}
    r = client.put("/api/settings/audit-export", headers=admin, json=cfg).json()
    assert "secret_key" not in r and r["has_secret_key"] is True
    ctx.repo.audit("ayse", "rotated", "default", CID)
    out = client.post("/api/settings/audit-export/run", headers=admin).json()
    assert out["ok"] is True and out["sent"] >= 1
    line = srv.recvfrom(4096)[0].decode()
    assert line.startswith("<110>1 ") and "certrotate" in line
    assert puts and puts[0]["Bucket"] == "audit" and puts[0]["Key"].startswith("certrotate/") and b"rotated" in puts[0]["Body"]
    assert client.post("/api/settings/audit-export/run", headers=admin).json()["sent"] == 0
    assert client.put("/api/settings/audit-export", headers=admin, json={"syslog_enabled": True, "syslog_host": ""}).status_code == 422


def test_audit_export_failure_keeps_cursor(client, admin, ctx):
    client.put("/api/settings/audit-export", headers=admin, json={"webhook_enabled": True, "webhook_url": "http://127.0.0.1:1/x"})
    ctx.repo.audit("a", "x")
    out = client.post("/api/settings/audit-export/run", headers=admin).json()
    assert out["ok"] is False and out["sent"] == 0 and ctx.repo.kv_get("audit_export_cursor", 0) == 0


def test_scheduler_and_system_endpoints(client, admin, ctx):
    jobs = {j["name"] for j in client.get("/api/scheduler", headers=admin).json()["jobs"]}
    assert jobs == {"discovery", "engine", "expiry-notifications", "audit-export", "audit-retention", "monthly-report", "directory-resync"}
    assert client.post("/api/scheduler/nope/run", headers=admin).status_code == 404
    assert client.get("/api/system", headers=admin).json()["secret_storage"] == "encrypted"
    assert client.get("/api/ready").json()["status"] == "ready"


def test_user_prefs_language(client, settings):
    h = token_for(settings, "ayse", ["viewer"])
    assert client.put("/api/auth/prefs", headers=h, json={"language": "en", "junk": 1}).json() == {"language": "en"}
    assert client.put("/api/auth/prefs", headers=h, json={"language": "de"}).status_code == 422
    assert client.get("/api/auth/me", headers=h).json()["prefs"]["language"] == "en"


def test_security_headers(client):
    r = client.get("/api/health")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY" and "frame-ancestors" in r.headers["content-security-policy"]


@pytest.mark.parametrize("snippet,word", [
    ("users:\n- name: u\n  user:\n    exec:\n      command: /bin/sh\n", "exec"),
    ("users:\n- name: u\n  user:\n    auth-provider:\n      name: oidc\n", "auth-provider"),
    ("users:\n- name: u\n  user:\n    tokenFile: /var/run/secrets/token\n", "tokenFile"),
    ("users:\n- name: u\n  user:\n    client-key: /etc/key\n", "client-key"),
])
def test_kubeconfig_with_command_or_file_references_is_rejected(client, admin, snippet, word):
    kc = "apiVersion: v1\nkind: Config\nclusters:\n- name: c\n  cluster:\n    server: https://x\n" + snippet
    r = client.post("/api/settings/clusters", json={"name": "bad", "mode": "kubeconfig", "kubeconfig_text": kc}, headers=admin)
    assert r.status_code == 422 and word in r.text
    assert client.post("/api/settings/clusters/test", json={"name": "bad", "mode": "kubeconfig", "kubeconfig_text": kc}, headers=admin).status_code == 422


def test_kubeconfig_insecure_and_ca_path_rejected(client, admin):
    base = "apiVersion: v1\nkind: Config\nusers:\n- name: u\n  user:\n    token: abc\nclusters:\n- name: c\n  cluster:\n    server: https://x\n"
    for extra in ("    insecure-skip-tls-verify: true\n", "    certificate-authority: /etc/ca.pem\n"):
        r = client.post("/api/settings/clusters", json={"name": "k", "mode": "kubeconfig", "kubeconfig_text": base + extra}, headers=admin)
        assert r.status_code == 422


def test_valid_embedded_kubeconfig_accepted(client, admin, ctx):
    ctx.manager.kube_factory = lambda spec: FakeKube()
    kc = "apiVersion: v1\nkind: Config\nusers:\n- name: u\n  user:\n    token: abc\nclusters:\n- name: c\n  cluster:\n    server: https://x\n    certificate-authority-data: QQ==\n"
    assert client.post("/api/settings/clusters", json={"name": "ok", "mode": "kubeconfig", "kubeconfig_text": kc}, headers=admin).status_code == 200


def test_api_docs_disabled_by_default(client):
    assert client.get("/api/docs").status_code in (404, 405) or client.get("/api/docs").headers["content-type"].startswith("text/html") is False
    assert client.get("/api/openapi.json").status_code == 404


@pytest.mark.parametrize("label,expected", [("env=prod", {"route:payments:payments-api"}), ("env", {"route:payments:payments-api"}), ("env=dev", set()), ("", None)])
def test_cluster_namespace_scope_label(client, admin, ctx, kube, label, expected):
    ctx.manager.kube_factory = lambda spec: kube
    client.post("/api/settings/clusters", json={"name": "Scoped", "mode": "token", "api_server": "https://x", "token": "t", "scope_label": label}, headers=admin)
    items = client.get("/api/certificates?refresh=true&cluster=scoped", headers=admin).json()
    routes = {i["id"] for i in items if i["kind"] == "Route"}
    if expected is None:
        assert routes == {"route:payments:payments-api"}
    else:
        assert routes == expected
        if label:
            assert not any(i["namespace"] == "shop" for i in items)


def test_policy_get_by_id_and_certificate_filters(client, admin, refresh):
    r = client.get("/api/policies/nope", headers=admin)
    assert r.status_code == 404
    full = client.get("/api/certificates", headers=admin)
    assert full.status_code == 200
    page = client.get("/api/certificates", params={"limit": 1}, headers=admin)
    assert page.headers["X-Total-Count"] == str(len(full.json()))
    assert len(page.json()) <= 1
    none = client.get("/api/certificates", params={"q": "zz-no-such-thing"}, headers=admin)
    assert none.json() == [] and none.headers["X-Total-Count"] == "0"
