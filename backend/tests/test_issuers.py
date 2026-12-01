import base64
import json
from urllib.parse import parse_qs

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from app.adapters import issuers
from app.adapters.issuers import IssuerError
from app.domain import certs
from tests.conftest import CA_CERT, CA_KEY, sign


@pytest.fixture
def csr_pem():
    key = certs.generate_key("RSA-2048")
    return certs.build_csr(key, "CN=svc.corp.test", ["DNS:svc.corp.test", "DNS:alt.corp.test"]), key


def ictx(ctx):
    return issuers.Context(ctx.repo, ctx.settings.data_dir)


def test_manual_issuer_waits_then_returns_import(ctx):
    ad = issuers.build({"id": "m", "type": "manual"}, ictx(ctx))
    rid = ad.submit("csr", {})
    assert ad.poll(rid).status == "pending"
    ad.provide(rid, "PEM")
    assert ad.poll(rid).chain_pem == "PEM"


def test_tls_verification_cannot_be_disabled(ctx):
    with pytest.raises(IssuerError):
        issuers.build({"id": "x", "type": "adcs", "url": "https://pki/certsrv", "verify_tls": False}, ictx(ctx))


def test_adcs_issued_immediately(ctx, fake_http, csr_pem):
    csr, key = csr_pem
    issued = {}

    def handler(method, path, headers, body):
        if method == "POST" and path.endswith("certfnsh.asp"):
            form = parse_qs(body.decode())
            assert form["CertAttrib"] == ["CertificateTemplate:WebServer2Y"] and form["Mode"] == ["newreq"]
            issued["7"] = sign(form["CertRequest"][0], CA_KEY, CA_CERT)
            return 200, {}, '<html><a href="certnew.cer?ReqID=7&amp;Enc=b64">Download</a></html>'
        if "certnew.cer" in path:
            return 200, {}, certs.pem(issued["7"])
        if "certnew.p7b" in path:
            from cryptography.hazmat.primitives.serialization import pkcs7
            return 200, {}, pkcs7.serialize_certificates([issued["7"], CA_CERT], serialization.Encoding.PEM)
        return 200, {}, "ok"
    srv = fake_http(handler)
    ad = issuers.build({"id": "adcs1", "type": "adcs", "url": srv.base + "/certsrv", "template": "WebServer2Y", "username": "CORP\\svc", "password": "pw"}, ictx(ctx))
    assert ad.ping()["ok"]
    rid = ad.submit(csr, {})
    res = ad.poll(rid)
    leaf, rest, info = certs.parse_bundle(res.chain_pem)
    assert res.status == "issued" and len(rest) == 1 and certs.public_der(leaf) == certs.public_der(key)


def test_adcs_pending_then_denied_and_rejection(ctx, fake_http, csr_pem):
    csr, _ = csr_pem
    state = {"poll": 0}

    def handler(method, path, headers, body):
        if method == "POST":
            return 200, {}, "<html>Certificate Pending. Your Request Id is 12.</html>"
        state["poll"] += 1
        return 200, {}, "<html>Certificate Pending</html>" if state["poll"] == 1 else "<html>Taken Under Submission. Denied by Policy Module</html>"
    srv = fake_http(handler)
    ad = issuers.build({"id": "adcs2", "type": "adcs", "url": srv.base + "/certsrv"}, ictx(ctx))
    rid = ad.submit(csr, {})
    assert rid == "12"
    assert ad.poll(rid).status == "pending"
    assert ad.poll(rid).status == "rejected"


def test_adcs_submit_error_message(ctx, fake_http, csr_pem):
    srv = fake_http(lambda m, p, h, b: (200, {}, "<html><b>Disposition message:</b> The request subject is not allowed</html>") if m == "POST" else (200, {}, ""))
    ad = issuers.build({"id": "adcs3", "type": "adcs", "url": srv.base + "/certsrv"}, ictx(ctx))
    with pytest.raises(IssuerError, match="not allowed"):
        ad.submit(csr_pem[0], {})


def test_adcs_auth_failure(ctx, fake_http, csr_pem):
    srv = fake_http(lambda m, p, h, b: (401, {}, "no"))
    ad = issuers.build({"id": "adcs4", "type": "adcs", "url": srv.base + "/certsrv"}, ictx(ctx))
    with pytest.raises(IssuerError, match="401"):
        ad.submit(csr_pem[0], {})


def test_ejbca_enroll_returns_chain(ctx, fake_http, csr_pem):
    csr, key = csr_pem

    def handler(method, path, headers, body):
        assert path.endswith("/v1/certificate/pkcs10enroll")
        req = json.loads(body)
        assert req["certificate_profile_name"] == "SERVER" and req["certificate_authority_name"] == "CorpCA" and headers["Authorization"] == "Bearer tok"
        leaf = sign(req["certificate_request"], CA_KEY, CA_CERT)
        b = lambda c: base64.b64encode(c.public_bytes(serialization.Encoding.DER)).decode()
        return 200, {"Content-Type": "application/json"}, json.dumps({"certificate": b(leaf), "certificate_chain": [b(CA_CERT)], "response_format": "DER"})
    srv = fake_http(handler)
    ad = issuers.build({"id": "ej", "type": "ejbca", "url": srv.base + "/ejbca-rest-api", "certificate_profile": "SERVER", "end_entity_profile": "EE", "ca_name": "CorpCA", "api_key": "tok"}, ictx(ctx))
    res = ad.poll(ad.submit(csr, {"common_name": "svc.corp.test"}))
    leaf, rest, _ = certs.parse_bundle(res.chain_pem)
    assert res.status == "issued" and certs.public_der(leaf) == certs.public_der(key) and len(rest) == 1


def test_ejbca_rejection(ctx, fake_http, csr_pem):
    srv = fake_http(lambda m, p, h, b: (400, {}, '{"error_message":"bad profile"}'))
    ad = issuers.build({"id": "ej2", "type": "ejbca", "url": srv.base + "/ejbca-rest-api", "certificate_profile": "S", "end_entity_profile": "E", "ca_name": "C"}, ictx(ctx))
    with pytest.raises(IssuerError, match="bad profile"):
        ad.submit(csr_pem[0], {"common_name": "x"})


def test_vault_sign_with_approle(ctx, fake_http, csr_pem):
    csr, key = csr_pem

    def handler(method, path, headers, body):
        if path == "/v1/auth/approle/login":
            assert json.loads(body) == {"role_id": "r", "secret_id": "s"}
            return 200, {}, json.dumps({"auth": {"client_token": "tkn"}})
        if path == "/v1/pki/sign/web":
            assert headers["X-Vault-Token"] == "tkn"
            req = json.loads(body)
            assert req["common_name"] == "svc.corp.test" and req["alt_names"] == "alt.corp.test"
            leaf = sign(req["csr"], CA_KEY, CA_CERT)
            return 200, {}, json.dumps({"data": {"certificate": certs.pem(leaf), "ca_chain": [certs.pem(CA_CERT)], "serial_number": "aa:bb"}})
        return 404, {}, "{}"
    srv = fake_http(handler)
    ad = issuers.build({"id": "v", "type": "vault", "address": srv.base, "role": "web", "auth_method": "approle", "role_id": "r", "secret_id": "s"}, ictx(ctx))
    res = ad.poll(ad.submit(csr, {"common_name": "svc.corp.test", "sans": ["DNS:svc.corp.test", "DNS:alt.corp.test"]}))
    leaf, rest, _ = certs.parse_bundle(res.chain_pem)
    assert certs.public_der(leaf) == certs.public_der(key) and len(rest) == 1


def test_vault_denied(ctx, fake_http, csr_pem):
    srv = fake_http(lambda m, p, h, b: (403, {}, '{"errors":["permission denied"]}'))
    ad = issuers.build({"id": "v2", "type": "vault", "address": srv.base, "role": "web", "token": "t"}, ictx(ctx))
    with pytest.raises(IssuerError, match="403"):
        ad.submit(csr_pem[0], {"common_name": "x"})


def b64d(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class AcmeServer:
    def __init__(self, repo, fake_http):
        self.repo, self.keys, self.nonce, self.authz_valid, self.finalized, self.token_seen = repo, {}, 0, False, False, None
        self.srv = fake_http(self.handle)
        self.cert = None
        self.reject_nonces = 0  # reject this many signed requests with badNonce, as Pebble does randomly

    def url(self, p):
        return self.srv.base + p

    def verify(self, body, url):
        j = json.loads(body)
        prot = json.loads(b64d(j["protected"]))
        assert prot["url"] == url and prot["alg"] == "ES256"
        if "jwk" in prot:
            k = prot["jwk"]
            pub = ec.EllipticCurvePublicNumbers(int.from_bytes(b64d(k["x"]), "big"), int.from_bytes(b64d(k["y"]), "big"), ec.SECP256R1()).public_key()
        else:
            pub = self.keys[prot["kid"]]
        raw = b64d(j["signature"])
        pub.verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")), f"{j['protected']}.{j['payload']}".encode(), ec.ECDSA(hashes.SHA256()))
        if "jwk" in prot:
            self.keys[self.url("/acct/1")] = pub
        return json.loads(b64d(j["payload"])) if j["payload"] else None

    def handle(self, method, path, headers, body):
        self.nonce += 1
        h = {"Replay-Nonce": f"n{self.nonce}", "Content-Type": "application/json"}
        if path == "/dir":
            return 200, h, json.dumps({"newNonce": self.url("/nonce"), "newAccount": self.url("/acct"), "newOrder": self.url("/order")})
        if path == "/nonce":
            return 200, h, ""
        if self.reject_nonces:
            self.reject_nonces -= 1
            return 400, h, json.dumps({"type": "urn:ietf:params:acme:error:badNonce", "detail": "JWS has an invalid anti-replay nonce"})
        payload = self.verify(body, self.url(path))
        if path == "/acct":
            return 201, {**h, "Location": self.url("/acct/1")}, "{}"
        if path == "/order":
            assert payload["identifiers"] == [{"type": "dns", "value": "svc.corp.test"}]
            return 201, {**h, "Location": self.url("/order/1")}, json.dumps({"status": "pending", "authorizations": [self.url("/authz/1")], "finalize": self.url("/fin/1")})
        if path == "/authz/1":
            return 200, h, json.dumps({"status": "valid" if self.authz_valid else "pending", "identifier": {"type": "dns", "value": "svc.corp.test"},
                                        "challenges": [{"type": "dns-01", "url": self.url("/chal/2"), "token": "d"}, {"type": "http-01", "url": self.url("/chal/1"), "token": "tok123"}]})
        if path == "/chal/1":
            self.token_seen = self.repo.kv_get("acme-token:tok123")
            self.authz_valid = True
            return 200, h, json.dumps({"status": "processing"})
        if path == "/fin/1":
            self.csr = x509.load_der_x509_csr(b64d(payload["csr"]))
            self.cert = certs.pem(sign(self.csr.public_bytes(serialization.Encoding.PEM), CA_KEY, CA_CERT)) + certs.pem(CA_CERT)
            self.finalized = True
            return 200, h, json.dumps({"status": "processing"})
        if path == "/order/1":
            return 200, h, json.dumps({"status": "valid" if self.finalized else "ready", "certificate": self.url("/cert/1")})
        if path == "/cert/1":
            return 200, {**h, "Content-Type": "application/pem-certificate-chain"}, self.cert
        return 404, h, "{}"


def test_acme_http01_full_order(ctx, fake_http):
    srv = AcmeServer(ctx.repo, fake_http)
    key = certs.generate_key("RSA-2048")
    csr = certs.build_csr(key, "CN=svc.corp.test", ["DNS:svc.corp.test"])
    ctx.repo.entity_save("issuer", {"id": "le", "name": "ACME", "type": "acme", "directory_url": srv.url("/dir"), "email": "pki@corp.test"})
    ad = issuers.build(ctx.repo.entity_get("issuer", "le"), ictx(ctx))
    rid = ad.submit(csr, {"sans": ["DNS:svc.corp.test"]})
    res = ad.poll(rid)
    leaf, rest, _ = certs.parse_bundle(res.chain_pem)
    assert certs.public_der(leaf) == certs.public_der(key) and res.status == "issued"
    assert srv.token_seen and srv.token_seen["value"].startswith("tok123.")
    assert ctx.repo.kv_get("acme-token:tok123") is None
    assert "BEGIN PRIVATE KEY" in ctx.repo.entity_get("issuer", "le")["account_key_pem"]


def test_acme_wildcard_requires_dns01(ctx, fake_http):
    srv = AcmeServer(ctx.repo, fake_http)
    ad = issuers.build({"id": "le2", "type": "acme", "directory_url": srv.url("/dir")}, ictx(ctx))
    with pytest.raises(IssuerError, match="dns-01"):
        ad.submit("csr", {"sans": ["DNS:*.corp.test"]})


def test_acme_retries_bad_nonce(ctx, fake_http):
    srv = AcmeServer(ctx.repo, fake_http)
    srv.reject_nonces = 3
    ad = issuers.build({"id": "le3", "type": "acme", "directory_url": srv.url("/dir")}, ictx(ctx))
    assert ad.ping()["ok"]
    srv.reject_nonces = 4
    ad2 = issuers.build({"id": "le4", "type": "acme", "directory_url": srv.url("/dir")}, ictx(ctx))
    with pytest.raises(IssuerError, match="invalid anti-replay nonce"):
        ad2.ping()
