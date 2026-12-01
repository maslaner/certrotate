import argparse
import random
import sys
import tempfile
from datetime import datetime, timedelta, UTC
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import uvicorn

from app.config import Settings
from app.domain import certs
from app.domain import policy as P
from app.main import create_app
from app.services import auth
from tests.conftest import CA_CERT, CA_KEY, FakeKube, FakeIssuer, STABLE

USERS = {"admin": ["admin"], "operator": ["operator"], "approver": ["approver"], "viewer": ["viewer"], "ayse": ["operator", "approver"]}
NAMESPACES = {"payments": "team-payments", "cards": "team-cards", "shop": "team-shop", "crm": "team-crm", "hr": "", "reporting": "team-data", "mobile-api": "team-mobile", "partners": "team-integration"}
DAYS = [-3, 2, 4, 6, 9, 12, 15, 19, 24, 28, 33, 41, 55, 70, 90, 120, 180, 250, 330, 540, 700]


def leaf(host, days, sans=None):
    key = certs.generate_key("RSA-2048")
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    from cryptography.hazmat.primitives import hashes
    now = datetime.now(UTC)
    b = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)])).issuer_name(CA_CERT.subject).public_key(key.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=max(1, 365 - days) if days < 365 else 5)).not_valid_after(now + timedelta(days=days))
         .add_extension(x509.SubjectAlternativeName([x509.DNSName(s) for s in (sans or [host])]), critical=False))
    return certs.pem(b.sign(CA_KEY, hashes.SHA256())) + certs.pem(CA_CERT), certs.key_pem(key)


def build_cluster(seed, domain, name_prefix):
    rnd = random.Random(seed)
    k = FakeKube()
    k.server = lambda: f"https://api.{domain}:6443"
    for ns, owner in NAMESPACES.items():
        k.namespaces[ns] = ({"owner": owner} if owner else {}, {})
    k.namespaces.update({"openshift-ingress": ({}, {}), "openshift-config": ({}, {}), "certrotate-system": ({}, {})})
    apps = ["api", "portal", "gateway", "admin", "web", "auth", "files", "notify", "report", "batch", "search", "pay", "limits", "kyc", "ledger"]
    idx = 0
    for ns in NAMESPACES:
        for _ in range(rnd.randint(2, 4)):
            app = rnd.choice(apps)
            host = f"{app}-{ns}.apps.{domain}"
            days = DAYS[idx % len(DAYS)]
            idx += 1
            c, key = leaf(host, days)
            if rnd.random() < 0.65:
                k.add_route(ns, f"{app}-{idx}", host, c, key)
            else:
                k.add_tls_secret(ns, f"{app}-{idx}-tls", c, key)
                k.ingresses.append({"metadata": {"namespace": ns, "name": f"{app}-{idx}"}, "spec": {"tls": [{"secretName": f"{app}-{idx}-tls", "hosts": [host]}]}})
    c, key = leaf(f"*.apps.{domain}", 21, [f"*.apps.{domain}"])
    k.add_tls_secret("openshift-ingress", "router-default-cert", c, key)
    k.ingresscontrollers.append({"metadata": {"name": "default"}, "spec": {"defaultCertificate": {"name": "router-default-cert"}}, "status": {"domain": f"apps.{domain}"}})
    if k.routes:  # demo owners: the first Route names people and a team, the first Ingress only a team
        k.routes[0]["metadata"]["annotations"] = {"certrotate.io/owner": "ayse@corp.test, payments-oncall@corp.test", "certrotate.io/owner-team": "payments"}
    if k.ingresses:
        k.ingresses[0]["metadata"]["annotations"] = {"certrotate.io/owner-team": "platform"}
    # system namespaces: monitored only, hidden by the "Non-system" filter; one openshift-* object is forced to "user" by annotation
    c, key = leaf("prometheus-k8s.openshift-monitoring.svc", 62)
    k.add_tls_secret("openshift-monitoring", "prometheus-k8s-tls", c, key, {"service.beta.openshift.io/expiry": "1"})
    c, key = leaf("kube-scheduler.kube-system.svc", 45)
    k.add_tls_secret("kube-system", "kube-scheduler-serving", c, key)
    c, key = leaf(f"argocd.apps.{domain}", 120)
    k.add_tls_secret("openshift-gitops", "argocd-server-tls", c, key, {"certrotate.io/system": "false", "certrotate.io/owner-team": "platform"})
    c, key = leaf(f"api.{domain}", 38)
    k.add_tls_secret("openshift-config", "api-serving-cert", c, key)
    k.crs["apiservers"] = {"spec": {"servingCerts": {"namedCertificates": [{"names": [f"api.{domain}"], "servingCertificate": {"name": "api-serving-cert"}}]}}}
    c2, key2 = leaf(f"console-openshift-console.apps.{domain}", 160)
    k.add_tls_secret("openshift-config", "console-cert", c2, key2)
    k.crs["ingresses"] = {"spec": {"componentRoutes": [{"name": "console", "namespace": "openshift-console", "hostname": f"console-openshift-console.apps.{domain}", "servingCertKeyPairSecret": {"name": "console-cert"}}]}}
    c3, key3 = leaf(f"registry.apps.{domain}", 300)
    k.add_tls_secret("openshift-config", "registry-cert", c3, key3)
    k.crs["configs"] = {"spec": {"routes": [{"name": "public", "hostname": f"registry.apps.{domain}", "secretName": "registry-cert"}]}}
    k.crs["proxies"] = {"spec": {"trustedCA": {"name": "user-ca-bundle"}}}
    k.configmaps[("openshift-config", "user-ca-bundle")] = {"data": {"ca-bundle.crt": certs.pem(CA_CERT)}}
    odd_certificates(k, domain)
    k.operators.update({"ingress": [STABLE], "kube-apiserver": [STABLE], "console": [STABLE], "image-registry": [STABLE]})
    return k


def odd_certificates(k, domain):
    """Deliberately flawed certificates so the Health page has something to show: weak key, CN-only, wrong host, missing chain, self-signed."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    def build(cn, sans, key, days=200, chain=True):
        now = datetime.now(UTC)
        b = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])).issuer_name(CA_CERT.subject).public_key(key.public_key())
             .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=30)).not_valid_after(now + timedelta(days=days)))
        if sans:
            b = b.add_extension(x509.SubjectAlternativeName([x509.DNSName(s) for s in sans]), critical=False)
        pem = certs.pem(b.sign(CA_KEY, hashes.SHA256()))
        return (pem + certs.pem(CA_CERT) if chain else pem), certs.key_pem(key)
    host = lambda n: f"{n}-partners.apps.{domain}"  # noqa: E731
    c, key = build(host("legacy"), [host("legacy")], rsa.generate_private_key(65537, 1024))
    k.add_route("partners", "legacy-weak", host("legacy"), c, key)
    c, key = build(host("cnonly"), [], certs.generate_key("RSA-2048"))
    k.add_route("partners", "cn-only", host("cnonly"), c, key)
    c, key = build(host("other"), [host("other")], certs.generate_key("RSA-2048"))
    k.add_route("partners", "wrong-host", host("wronghost"), c, key)
    c, key = build(host("nochain"), [host("nochain")], certs.generate_key("RSA-2048"), chain=False)
    k.add_tls_secret("partners", "no-chain-tls", c, key)
    k.ingresses.append({"metadata": {"namespace": "partners", "name": "no-chain"}, "spec": {"tls": [{"secretName": "no-chain-tls", "hosts": [host("nochain")]}]}})
    cert, key = certs.make_self_signed(host("selfsigned"), [host("selfsigned")], 400)
    k.add_route("partners", "self-signed-demo", host("selfsigned"), certs.pem(cert), certs.key_pem(key))


STALE = {}


def make_fetch(kubes):
    def matches(name, pattern):
        return name == pattern or (pattern.startswith("*.") and "." in name and name.split(".", 1)[1] == pattern[2:])

    def fetch(host, port, sni, timeout, connect_host):
        if host in STALE:
            return STALE[host]
        for k in kubes:
            for r in k.routes:
                if r["spec"]["host"] == host:
                    return certs.load_chain(r["spec"]["tls"]["certificate"])[0]
            for s in k.secrets.values():
                if s.get("type") == "kubernetes.io/tls":
                    try:
                        c = certs.load_chain(certs.b64d(s["data"]["tls.crt"]).decode())[0]
                    except Exception:
                        continue
                    if any(matches(host, d) for d in certs.dns_names(c)):
                        return c
        raise ConnectionError("no route to host")
    return fetch


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8099)
    ap.add_argument("--frontend", default=str(ROOT.parent / "frontend"))
    ap.add_argument("--data", default=tempfile.mkdtemp(prefix="certrotate-demo-"))
    ap.add_argument("--no-seed", action="store_true")
    a = ap.parse_args()

    prod, dr = build_cluster(1, "prod.corp.test", "prod"), build_cluster(7, "dr.corp.test", "dr")
    by_server = {"https://api.prod.corp.test:6443": prod, "https://api.dr.corp.test:6443": dr}
    from app.adapters import issuers
    issuers.REGISTRY["fake"] = FakeIssuer
    settings = Settings(auth_mode="local", local_admin_password="admin123", jwt_secret="d" * 40, data_dir=a.data, key_algorithm="RSA-2048", cookie_secure="false", frontend_dir=a.frontend)
    app = create_app(settings, kube_factory=lambda spec: by_server[spec["api_server"]], background=False, sleep=lambda s: None, fetch=make_fetch([prod, dr]))
    ctx = app.state.ctx
    ctx.engine.applier.operator_settle = 0
    ctx.engine.applier.operator_poll = 0
    orig = auth.local_login

    def multi(settings, username, password):
        if username in USERS and password == "demo":
            return auth.Principal(username, username.title(), USERS[username], source="local")
        return orig(settings, username, password)
    auth.local_login = multi

    if not a.no_seed:
        seed(ctx)
    print(f"demo on http://127.0.0.1:{a.port}  logins: admin/admin123, or operator|approver|viewer|ayse with password demo", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=a.port, log_level="warning")


def seed(ctx):
    r = ctx.repo
    r.entity_save("cluster", {"name": "Prod OCP Istanbul", "mode": "token", "api_server": "https://api.prod.corp.test:6443", "token": "x", "ca_pem": ""})
    r.entity_save("cluster", {"name": "DR OCP Ankara", "mode": "token", "api_server": "https://api.dr.corp.test:6443", "token": "x"})
    ctx.manager.reload()
    r.entity_save("issuer", {"id": "corp-adcs", "name": "Corp AD CS", "type": "fake", "url": "https://pki.corp.local/certsrv", "template": "WebServer2Y"})
    r.entity_save("issuer", {"id": "vault-pki", "name": "Vault PKI", "type": "vault", "address": "https://vault.corp.local:8200", "role": "web", "token": "x"})
    r.entity_save("issuer", {"id": "ejbca", "name": "EJBCA", "type": "ejbca", "url": "https://ejbca.corp.local/ejbca-rest-api", "certificate_profile": "SERVER", "end_entity_profile": "EE", "ca_name": "CorpCA"})
    r.entity_save("issuer", {"id": "le", "name": "ACME (external routes)", "type": "acme", "directory_url": "https://acme.example/dir", "email": "pki@corp.test"})
    ctx.engine.ensure_manual_issuer()
    pols = [
        {"name": "Production routes", "description": "Public and partner-facing routes", "mode": "Auto", "issuer_id": "corp-adcs", "priority": 100, "renew_before_days": 30, "selector": {"kinds": ["Route", "Secret"], "namespaces": ["payments", "cards", "shop", "mobile-api"]},
         "window": {"enabled": True, "cron": "0 2 * * 2,4", "duration_minutes": 180, "timezone": "Europe/Istanbul"}, "approval": {"required": False}},
        {"name": "Platform and critical", "description": "API server, ingress, registry and console", "mode": "Manual", "issuer_id": "corp-adcs", "priority": 200, "renew_before_days": 45, "key_algorithm": "RSA-4096",
         "selector": {"kinds": ["Secret"], "namespaces": ["openshift-*"]}, "window": {"enabled": True, "cron": "0 1 * * 6", "duration_minutes": 240, "timezone": "Europe/Istanbul"}, "approval": {"required": True, "min_approvals": 2}},
        {"name": "Internal tools (dry run)", "description": "Observe only before enabling", "mode": "DryRun", "issuer_id": "corp-adcs", "priority": 50, "renew_before_days": 30, "selector": {"namespaces": ["hr", "crm", "reporting", "partners"]}},
    ]
    for p in pols:
        r.entity_save("policy", P.normalize(p))
    ctx.manager.refresh_all()
    ctx.engine.auto_create(limit=6)
    for q in r.req_list(statuses=["Requested"]):
        ctx.engine.advance(q["id"])
    soon = sorted([(c.discovery.get(i["id"]) , c.id) for c in ctx.manager.active() for i in c.discovery.list() if i["kind"] == "Route" and not i["readonly"] and 0 < i["days_left"] < 60], key=lambda t: t[0]["days_left"])
    made = 0
    for rec, cl in soon:
        if made >= 5:
            break
        try:
            q = ctx.engine.create_request(cl, rec["id"], "ayse", issuer_id="manual")
            ctx.engine.advance(q["id"])
            made += 1
        except Exception:
            pass
    routes = [(c.discovery.get(i["id"]), c.id) for c in ctx.manager.active() for i in c.discovery.list()
              if i["kind"] == "Route" and not i["readonly"] and not ctx.repo.req_list(cluster=c.id, cid=i["id"], statuses=list(__import__("app.services.engine", fromlist=["OPEN"]).OPEN), limit=1)]
    done = 0
    for rec, cl in routes:
        if done >= 4:
            break
        q = ctx.engine.advance(ctx.engine.create_request(cl, rec["id"], "ayse" if done % 2 else "operator", issuer_id="corp-adcs", mode="Manual")["id"])
        ctx.engine.start_apply(q["id"], "ayse", override_window=True)
        done += 1
    for rec, cl in routes[done:done + 1]:
        STALE[rec["hosts"][0]] = certs.load_chain(ctx.manager.get(cl).kube.get_route(rec["namespace"], rec["name"])["spec"]["tls"]["certificate"])[0]
        q = ctx.engine.advance(ctx.engine.create_request(cl, rec["id"], "operator", issuer_id="corp-adcs", mode="Manual")["id"])
        ctx.engine.start_apply(q["id"], "operator", override_window=True)
    for c in ctx.manager.active():
        crit = c.discovery.get("secret:openshift-ingress:router-default-cert")
        if crit:
            ctx.engine.advance(ctx.engine.create_request(c.id, crit["id"], "operator", issuer_id="corp-adcs", mode="Manual")["id"])
            break
    ctx.manager.refresh_all()
    r.entity_save("issuer", {"id": "broken", "name": "Broken CA", "type": "fake", "fail": True})
    for rec, cl in soon[8:10]:
        try:
            q = ctx.engine.create_request(cl, rec["id"], "ayse", issuer_id="broken")
            ctx.engine.advance(q["id"])
        except Exception:
            pass
    r.entity_delete("issuer", "broken")
    ch1 = r.entity_save("channel", {"name": "Slack #cert-ops", "type": "slack", "url": "https://hooks.slack.com/services/T000/B000/XXXX", "enabled": False})
    r.entity_save("channel", {"name": "Teams platform", "type": "teams", "url": "https://corp.webhook.office.com/webhookb2/xxx", "enabled": False})
    r.entity_save("channel", {"name": "Security mailbox", "type": "email", "host": "smtp.corp.local", "port": 587, "security": "starttls", "to": "pki@corp.test", "from": "certrotate@corp.test", "enabled": False})
    r.entity_save("rule", {"name": "Expiry warnings", "events": ["expiry"], "channels": [ch1["id"]], "enabled": True, "scope": {}})
    r.entity_save("rule", {"name": "Failures and rollbacks", "events": ["rotation_failed", "rotation_rolled_back", "approval_requested"], "channels": [ch1["id"]], "enabled": True, "scope": {}})
    for ev, ch, t, sub, res, det in [("expiry", "Slack #cert-ops", "slack", "Route payments/api-3 expires in 14 days", "sent", ""), ("approval_requested", "Slack #cert-ops", "slack", "Approval is needed for ingress certificate", "sent", ""),
                                     ("rotation_failed", "Teams platform", "teams", "Renewal failed: CA says no", "failed", "HTTP 400"), ("expiry", "Security mailbox", "email", "3 certificates expire within 7 days", "sent", "")]:
        r.notif_log(ev, ch, t, sub, res, det)
    for u, act in [("admin", "login"), ("ayse", "login"), ("admin", "settings.ldap.updated"), ("admin", "policy.saved")]:
        r.audit(u, act)


if __name__ == "__main__":
    main()
