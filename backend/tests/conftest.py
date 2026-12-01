import os
import sys
import threading
from datetime import datetime, timedelta, UTC
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.x509.oid import NameOID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.adapters import issuers
from app.adapters.issuers.base import PollResult
from app.config import Settings
from app.domain import certs
from app.main import create_app


def sign(csr_pem, ca_key, ca_cert, days=365):
    csr = x509.load_pem_x509_csr(csr_pem.encode() if isinstance(csr_pem, str) else csr_pem)
    now = datetime.now(UTC)
    b = (x509.CertificateBuilder().subject_name(csr.subject).issuer_name(ca_cert.subject).public_key(csr.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=days)))
    for ext in csr.extensions:
        b = b.add_extension(ext.value, ext.critical)
    return b.sign(ca_key, hashes.SHA256())


def make_ca():
    key = certs.generate_key("RSA-2048")
    now = datetime.now(UTC)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test Corp Root")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True).sign(key, hashes.SHA256()))
    return key, cert


CA_KEY, CA_CERT = make_ca()


@pytest.fixture(scope="session")
def ca():
    return CA_KEY, CA_CERT


class FakeIssuer:
    type = "fake"

    def __init__(self, entity, ctx):
        self.ctx, self.entity = ctx, entity

    def ping(self):
        return {"ok": True, "detail": "fake"}

    def submit(self, csr_pem, hint):
        if self.entity.get("fail"):
            raise issuers.IssuerError("CA says no")
        rid = "fake-" + str(abs(hash(csr_pem)))[:8]
        self.ctx.repo.kv_set(f"issued:{rid}", {"pem": certs.pem(sign(csr_pem, CA_KEY, CA_CERT)) + certs.pem(CA_CERT)})
        return rid

    def poll(self, request_id):
        d = self.ctx.repo.kv_get(f"issued:{request_id}")
        return PollResult("issued", chain_pem=d["pem"])

    def revoke(self, serial):
        pass


issuers.REGISTRY["fake"] = FakeIssuer


class FakeKube:
    mode = "fake"

    def __init__(self):
        self.routes, self.ingresses, self.ingresscontrollers, self.secrets = [], [], [], {}
        self.namespaces = {"payments": ({"owner": "team-payments", "env": "prod"}, {}), "shop": ({}, {}), "openshift-ingress": ({}, {}), "openshift-config": ({}, {}), "certrotate-system": ({}, {})}
        self.workloads, self.restarted, self.fail_patch, self.events = [], [], False, []
        self.crs, self.configmaps, self.operators = {}, {}, {}
        self.written = []

    def server(self):
        return "https://api.fake.test:6443"

    def ping(self):
        return {"version": "v1.29.0", "platform": "linux/amd64", "permissions": {"list TLS secrets": True}}

    def namespace_labels_map(self):
        return self.namespaces

    def list_routes(self):
        return self.routes

    def get_route(self, ns, name):
        return next(r for r in self.routes if r["metadata"]["namespace"] == ns and r["metadata"]["name"] == name)

    def patch_route_tls(self, ns, name, tls):
        if self.fail_patch:
            raise RuntimeError("forbidden")
        self.written.append(("route", ns, name))
        self.get_route(ns, name)["spec"]["tls"] = tls

    def list_ingresses(self):
        return self.ingresses

    def list_ingresscontrollers(self):
        return self.ingresscontrollers

    def list_tls_secrets(self):
        return [s for s in self.secrets.values() if s.get("type") == "kubernetes.io/tls"]

    def get_secret(self, ns, name):
        return self.secrets.get((ns, name))

    def apply_secret(self, ns, name, data, secret_type="Opaque", annotations=None, labels=None):
        self.secrets[(ns, name)] = {"metadata": {"namespace": ns, "name": name, "annotations": annotations or {}}, "type": secret_type, "data": data}

    def patch_secret_data(self, ns, name, data):
        if self.fail_patch:
            raise RuntimeError("forbidden")
        self.written.append(("secret", ns, name))
        self.secrets[(ns, name)]["data"] = data

    def delete_secret(self, ns, name):
        self.secrets.pop((ns, name), None)

    def ensure_namespace(self, ns):
        self.namespaces.setdefault(ns, ({}, {}))

    def consumers_of_secret(self, ns, name):
        return [(k, n) for k, _, n, s in self.workloads if s == (ns, name)]

    def restart_workload(self, kind, ns, name, stamp):
        self.restarted.append((kind, ns, name))

    def get_cluster_cr(self, group, version, plural, name):
        return self.crs.get(plural)

    def get_configmap(self, ns, name):
        return self.configmaps.get((ns, name))

    def cluster_operator(self, name):
        seq = self.operators.get(name)
        if not seq:
            return None
        return seq.pop(0) if len(seq) > 1 else seq[0]

    def create_event(self, ns, involved, reason, message, etype="Normal"):
        self.events.append((ns, involved["name"], reason, etype))

    def add_route(self, ns, name, host, cert_pem, key_pem, ann=None):
        self.routes.append({"metadata": {"namespace": ns, "name": name, "annotations": ann or {}}, "spec": {"host": host, "tls": {"termination": "edge", "certificate": cert_pem, "key": key_pem}}})

    def add_tls_secret(self, ns, name, cert_pem, key_pem, ann=None):
        self.secrets[(ns, name)] = {"metadata": {"namespace": ns, "name": name, "annotations": ann or {}}, "type": "kubernetes.io/tls",
                                    "data": {"tls.crt": certs.b64e(cert_pem), "tls.key": certs.b64e(key_pem)}}


def old_cert(host, days):
    cert, key = certs.make_self_signed(host, [host], days)
    return certs.pem(cert), certs.key_pem(key)


STABLE = {"Available": True, "Progressing": False, "Degraded": False}


@pytest.fixture
def kube():
    k = FakeKube()
    c, key = old_cert("api.payments.apps.test", 10)
    k.add_route("payments", "payments-api", "api.payments.apps.test", c, key)
    c, key = old_cert("shop.test", 200)
    k.add_tls_secret("shop", "shop-tls", c, key)
    k.ingresses.append({"metadata": {"namespace": "shop", "name": "shop"}, "spec": {"tls": [{"secretName": "shop-tls", "hosts": ["shop.test"]}]}})
    c, key = old_cert("*.apps.test", 20)
    k.add_tls_secret("openshift-ingress", "custom-default", c, key)
    k.ingresscontrollers.append({"metadata": {"name": "default"}, "spec": {"defaultCertificate": {"name": "custom-default"}}, "status": {"domain": "apps.test"}})
    c, key = old_cert("ignored.test", 5)
    k.add_tls_secret("shop", "ignored", c, key, {"certrotate.io/ignore": "true"})
    k.operators["ingress"] = [STABLE]
    return k


def _wipe_postgres(url):
    import psycopg
    with psycopg.connect(url, autocommit=True) as c:
        c.execute("DROP SCHEMA public CASCADE")
        c.execute("CREATE SCHEMA public")


@pytest.fixture
def settings(tmp_path):
    """SQLite in a temp dir. With CERTROTATE_TEST_DATABASE_URL set (a throwaway PostgreSQL database, wiped before every test) the whole
    application suite runs against PostgreSQL instead; tests that are about SQLite files (backup, migration source) are skipped there."""
    url = os.environ.get("CERTROTATE_TEST_DATABASE_URL", "")
    if url:
        _wipe_postgres(url)
    return Settings(auth_mode="local", local_admin_password="s3cret", jwt_secret="x" * 32, data_dir=str(tmp_path), namespace="certrotate-system", key_algorithm="RSA-2048", verify_retries=2, database_url=url)


@pytest.fixture
def served(kube):
    state = {"mode": "follow"}

    def matches(name, pattern):
        if pattern.startswith("*."):
            return "." in name and name.split(".", 1)[1] == pattern[2:]
        return name == pattern

    def fetch(host, port, sni, timeout, connect_host):
        if state["mode"] == "stale":
            return state["stale"]
        for r in kube.routes:
            if r["spec"]["host"] == host:
                return certs.load_chain(r["spec"]["tls"]["certificate"])[0]
        for (ns, name), s in kube.secrets.items():
            if s.get("type") != "kubernetes.io/tls":
                continue
            try:
                leaf = certs.load_chain(certs.b64d(s["data"]["tls.crt"]).decode())[0]
            except Exception:
                continue
            if any(matches(host, d) for d in certs.dns_names(leaf)):
                return leaf
        raise ConnectionError("no such host")
    fetch.state = state
    return fetch


@pytest.fixture
def app(settings, kube, served):
    a = create_app(settings, kube, background=False, sleep=lambda s: None, fetch=served)
    a.state.ctx.engine.applier.operator_settle = 0
    a.state.ctx.engine.applier.operator_poll = 0
    a.state.ctx.repo.entity_save("issuer", {"id": "ca", "name": "Fake CA", "type": "fake"})
    yield a
    a.state.ctx.repo.db.close()   # PostgreSQL runs would otherwise exhaust max_connections


@pytest.fixture
def ctx(app):
    return app.state.ctx


@pytest.fixture
def client(app):
    from fastapi.testclient import TestClient
    return TestClient(app)


def token_for(settings, username, roles):
    from app.services import auth
    return {"Authorization": "Bearer " + auth.issue_token(settings, auth.Principal(username, username, roles))}


@pytest.fixture
def admin(settings):
    return token_for(settings, "admin", ["admin"])


@pytest.fixture
def refresh(ctx):
    def go():
        ctx.manager.refresh_all()
    go()
    return go


class Recorder(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("content-length", 0))
        self.server.received.append((self.path, self.rfile.read(n).decode()))
        self.send_response(self.server.status)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *a):
        pass


@pytest.fixture
def webhook():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
    srv.received, srv.status = [], 200
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    srv.url = f"http://127.0.0.1:{srv.server_address[1]}/hook"
    yield srv
    srv.shutdown()


class FakeHTTP:
    def __init__(self, handler):
        self.handler, self.calls = handler, []
        outer = self

        class H(BaseHTTPRequestHandler):
            def _do(self):
                n = int(self.headers.get("content-length", 0))
                body = self.rfile.read(n) if n else b""
                outer.calls.append((self.command, self.path, dict(self.headers), body))
                status, headers, payload = outer.handler(self.command, self.path, dict(self.headers), body)
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                data = payload if isinstance(payload, bytes) else payload.encode()
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_HEAD = _do

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def close(self):
        self.srv.shutdown()


@pytest.fixture
def fake_http():
    made = []

    def make(handler):
        s = FakeHTTP(handler)
        made.append(s)
        return s
    yield make
    for s in made:
        s.close()
