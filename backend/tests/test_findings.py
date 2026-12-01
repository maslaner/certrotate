"""Certificate health findings: pure analysis on hand-built odd certificates, then the inventory and API."""
from datetime import datetime, timedelta, UTC

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from app.domain import certs
from app.domain import findings as F
from tests.conftest import CA_CERT, CA_KEY

NOW = datetime.now(UTC)


def build(cn="app.example.test", sans=("app.example.test",), key=None, days=90, start=-1, signer=None, issuer_cn=None, sig=hashes.SHA256(), eku="server", ku=None, ca=None, ca_cert=None):
    key = key or rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)]) if cn else x509.Name([])
    issuer = ca_cert.subject if ca_cert else x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer_cn or cn)])
    b = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer).public_key(key.public_key()).serial_number(x509.random_serial_number())
         .not_valid_before(NOW + timedelta(days=start)).not_valid_after(NOW + timedelta(days=start + days)))
    if sans:
        b = b.add_extension(x509.SubjectAlternativeName([x509.DNSName(s) for s in sans]), critical=False)
    if eku == "server":
        b = b.add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
    elif eku == "client":
        b = b.add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
    if ku:
        b = b.add_extension(x509.KeyUsage(**{**dict(digital_signature=False, content_commitment=False, key_encipherment=False, data_encipherment=False, key_agreement=False,
                                                    key_cert_sign=False, crl_sign=False, encipher_only=False, decipher_only=False), **ku}), critical=True)
    if ca is not None:
        b = b.add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
    return b.sign(signer or key, sig)


def codes(cert, rest=(), hosts=(), roots=None, **kw):
    return {f["code"]: f for f in F.analyze(cert, rest, hosts, roots, now=NOW, **kw)}


def test_clean_certificate_has_no_findings_except_self_signed():
    c = build(cn="x.test", sans=("x.test",), ca_cert=CA_CERT, signer=CA_KEY)
    assert codes(c, [CA_CERT], ["x.test"], [CA_CERT]) == {}


def test_weak_rsa_and_boundaries():
    weak = build(key=rsa.generate_private_key(65537, 1024))
    f = codes(weak)
    assert f["key.weak_rsa"]["severity"] == "critical" and f["key.weak_rsa"]["params"]["bits"] == 1024
    assert "key.weak_rsa" not in codes(build(key=rsa.generate_private_key(65537, 2048)))
    mid = build(key=rsa.generate_private_key(65537, 1536))
    assert codes(mid)["key.weak_rsa"]["severity"] == "high"


def test_weak_and_ok_ec():
    assert "key.weak_ec" in codes(build(key=ec.generate_private_key(ec.SECP224R1())))
    assert "key.weak_ec" not in codes(build(key=ec.generate_private_key(ec.SECP256R1())))
    assert "key.weak_ec" not in codes(build(key=ec.generate_private_key(ec.SECP384R1())))


class _Sha1:
    """This cryptography build refuses to sign with SHA-1, so present a real certificate as SHA-1 signed."""

    def __init__(self, cert, hash_name):
        self._c, self._h = cert, hash_name

    def __getattr__(self, name):
        return getattr(self._c, name)

    @property
    def signature_hash_algorithm(self):
        return type("H", (), {"name": self._h})()


def test_sha1_signature():
    assert codes(_Sha1(build(), "sha1"))["sig.weak"]["severity"] == "high"
    assert codes(_Sha1(build(), "md5"))["sig.weak"]["severity"] == "critical"
    assert "sig.weak" not in codes(build())


def test_real_sha1_certificate_from_openssl(tmp_path):
    import shutil
    import subprocess
    if not shutil.which("openssl"):
        import pytest
        pytest.skip("no openssl")
    key, crt = tmp_path / "k.pem", tmp_path / "c.pem"
    r = subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha1", "-keyout", str(key), "-out", str(crt), "-subj", "/CN=sha1.test", "-days", "90",
                        "-addext", "subjectAltName=DNS:sha1.test"], capture_output=True)
    if r.returncode != 0:
        import pytest
        pytest.skip("openssl refuses SHA-1 here")
    cert = x509.load_pem_x509_certificate(crt.read_bytes())
    if not cert.signature_hash_algorithm or cert.signature_hash_algorithm.name != "sha1":
        import pytest
        pytest.skip("openssl signed with another hash")
    assert "sig.weak" in codes(cert)


def test_eku_and_key_usage():
    assert "eku.missing_server_auth" in codes(build(eku="client"))
    assert "eku.missing_server_auth" not in codes(build(eku="none"))  # no EKU = unrestricted
    assert "ku.no_digital_signature" in codes(build(ku={"key_encipherment": True}))
    assert "ku.no_digital_signature" not in codes(build(ku={"digital_signature": True}))
    assert "ku.ca_leaf" in codes(build(ca=True, signer=CA_KEY, ca_cert=CA_CERT))


def test_wildcard_self_signed_and_no_san():
    f = codes(build(cn="*.apps.test", sans=("*.apps.test",)))
    assert f["name.wildcard"]["severity"] == "info" and "trust.self_signed" in f
    g = codes(build(cn="legacy.test", sans=()))
    assert g["name.no_san"]["severity"] == "high"
    assert "name.no_san" not in codes(build(cn="legacy.test", sans=("legacy.test",)))


def test_host_mismatch_and_wildcard_matching():
    c = build(cn="a.example.test", sans=("a.example.test", "*.apps.example.test"))
    assert "name.host_mismatch" not in codes(c, hosts=["a.example.test", "x.apps.example.test"])
    f = codes(c, hosts=["b.example.test", "x.y.apps.example.test", "apps.example.test"])
    assert f["name.host_mismatch"]["severity"] == "high"
    assert all(h in f["name.host_mismatch"]["params"]["hosts"] for h in ("b.example.test", "x.y.apps.example.test", "apps.example.test"))
    assert F.host_covered("A.Example.Test.", ["a.example.test"])


def test_chain_incomplete_unordered_and_ok():
    inter_key = rsa.generate_private_key(65537, 2048)
    inter = build(cn="Test Intermediate", sans=(), eku="none", ca=True, signer=CA_KEY, ca_cert=CA_CERT, key=inter_key)
    leaf = build(cn="l.test", sans=("l.test",), signer=inter_key, ca_cert=inter)
    assert "chain.incomplete" in codes(leaf, [], ["l.test"])
    assert "chain.incomplete" not in codes(leaf, [inter, CA_CERT], ["l.test"])
    assert "chain.incomplete" not in codes(leaf, [], ["l.test"], roots=[inter])
    f = codes(leaf, [CA_CERT, inter], ["l.test"])
    assert f["chain.unordered"]["severity"] == "medium"
    assert "chain.unordered" not in codes(leaf, [inter, CA_CERT], ["l.test"])


def test_long_validity_only_for_public_looking_issuers():
    private = build(cn="p.test", sans=("p.test",), days=800, ca_cert=CA_CERT, signer=CA_KEY)
    assert "validity.long" not in codes(private, [CA_CERT])
    key = rsa.generate_private_key(65537, 2048)
    pub_issuer = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "DigiCert Inc"), x509.NameAttribute(NameOID.COMMON_NAME, "DigiCert TLS RSA SHA256 2020 CA1")])
    c = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "p.test")])).issuer_name(pub_issuer).public_key(key.public_key())
         .serial_number(1).not_valid_before(NOW - timedelta(days=1)).not_valid_after(NOW + timedelta(days=500)).sign(CA_KEY, hashes.SHA256()))
    f = codes(c)
    assert f["validity.long"]["severity"] == "info" and f["validity.long"]["params"]["days"] >= 500


def test_expiry_levels_and_not_yet_valid():
    assert codes(build(days=-0 + 1, start=-10))["expiry.expired"]["severity"] == "critical"
    assert codes(build(days=5))["expiry.critical"]["severity"] == "high"
    assert codes(build(days=20))["expiry.soon"]["severity"] == "medium"
    assert not [k for k in codes(build(days=90)) if k.startswith("expiry.")]
    assert "validity.not_yet_valid" in codes(build(start=5, days=90))


def test_ca_mode_skips_hostnames_and_self_signed():
    root = build(cn="Root", sans=(), eku="none", ca=True)
    assert codes(root, kind="ca") == {}
    weak = build(cn="Weak Root", sans=(), eku="none", ca=True, key=rsa.generate_private_key(65537, 1024))
    assert "key.weak_rsa" in codes(weak, kind="ca")


def test_every_code_has_text_and_severity_order():
    assert set(F.CODES) == set(F.TEXT)
    assert F.summarize([{"code": "a", "severity": "high"}, {"code": "a", "severity": "info"}])["by_severity"]["high"] == 1
    assert F.worst([{"severity": "low"}, {"severity": "critical"}]) == "critical" and F.worst([]) is None
    out = F.expand({"code": "key.weak_rsa", "severity": "high", "params": {"bits": 512}})
    assert "512" in out["message"] and out["remediation"]
    assert F.expand({"code": "zzz", "severity": "low"})["message"] == "zzz"


# ------------------------------------------------------------------ inventory + API
def test_inventory_findings_and_api(client, admin, kube, ctx, refresh):
    weak = build(cn="weak.test", sans=("weak.test",), key=rsa.generate_private_key(65537, 1024), days=200)
    kube.add_route("shop", "weak-route", "other.test", certs.pem(weak), "KEY")
    kube.routes[-1]["spec"]["tls"]["key"] = "KEY"
    refresh()
    r = client.get("/api/findings", headers=admin)
    assert r.status_code == 200
    body = r.json()
    assert body["summary"]["by_severity"]["critical"] >= 1
    mine = [i for i in body["items"] if i["name"] == "weak-route"]
    assert {i["code"] for i in mine} >= {"key.weak_rsa", "name.host_mismatch", "trust.self_signed"}
    assert all(i["remediation"] and i["message"] for i in mine)
    assert body["items"][0]["severity"] == "critical"  # sorted worst first
    # filters
    only = client.get("/api/findings", params={"severity": "critical"}, headers=admin).json()
    assert only["items"] and {i["severity"] for i in only["items"]} == {"critical"}
    assert {i["code"] for i in client.get("/api/findings", params={"code": "name.host_mismatch"}, headers=admin).json()["items"]} == {"name.host_mismatch"}
    assert client.get("/api/findings", params={"severity": "bogus"}, headers=admin).status_code == 422
    assert client.get("/api/findings", params={"namespace": "payments"}, headers=admin).json()["summary"]["certificates"] >= 1
    assert all(i["namespace"] == "payments" for i in client.get("/api/findings", params={"namespace": "payments"}, headers=admin).json()["items"])
    # per certificate + the record itself
    uid = next(i["uid"] for i in mine)
    per = client.get(f"/api/certificates/{uid}/findings", headers=admin).json()
    assert {f["code"] for f in per} == {i["code"] for i in mine}
    rec = client.get(f"/api/certificates/{uid}", headers=admin).json()
    assert {f["code"] for f in rec["findings"]} == {f["code"] for f in per}
    assert client.get("/api/certificates/nope/none/findings", headers=admin).status_code == 404
    # dashboard
    d = client.get("/api/dashboard", headers=admin).json()
    assert d["findings"]["by_severity"]["critical"] >= 1 and d["findings"]["top"]
    # needs a login
    assert client.get("/api/findings").status_code == 401
