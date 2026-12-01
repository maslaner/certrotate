"""LDAPS / StartTLS against a real OpenLDAP (slapd) with a throw-away CA. Skipped when slapd is not installed."""
import ipaddress
import os
import shutil
import socket
import subprocess
import time
from datetime import datetime, timedelta, UTC
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from app.infra import ldap as directory

SLAPD = shutil.which("slapd") or ("/usr/sbin/slapd" if os.path.exists("/usr/sbin/slapd") else None)
LDIF = Path(__file__).resolve().parents[2] / "test/e2e/ldap/seed.ldif"
pytestmark = pytest.mark.skipif(not SLAPD or not shutil.which("ldapadd") or not LDIF.exists(), reason="slapd / ldap-utils not installed")


def _key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _pem(cert):
    return cert.public_bytes(serialization.Encoding.PEM)


def make_ca(cn):
    key, name, now = _key(), x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)]), datetime.now(UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=30)).add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.KeyUsage(True, False, False, False, False, True, True, False, False), critical=True).sign(key, hashes.SHA256()))
    return key, cert


def make_server_cert(ca_key, ca_cert, ips=("127.0.0.1",), dns=("localhost",)):
    key, now = _key(), datetime.now(UTC)
    sans = [x509.DNSName(d) for d in dns] + [x509.IPAddress(ipaddress.ip_address(i)) for i in ips]
    cert = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "ldap.corp.test")])).issuer_name(ca_cert.subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=30))
            .add_extension(x509.SubjectAlternativeName(sans), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False).sign(ca_key, hashes.SHA256()))
    return key, cert


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def pki(tmp_path_factory):
    d = tmp_path_factory.mktemp("pki")
    ca_key, ca = make_ca("Test LDAP CA")
    other_key, other = make_ca("Some Other CA")
    k, c = make_server_cert(ca_key, ca)
    (d / "ca.pem").write_bytes(_pem(ca))
    (d / "other.pem").write_bytes(_pem(other))
    (d / "server.pem").write_bytes(_pem(c))
    (d / "server.key").write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))
    return d


@pytest.fixture(scope="module")
def slapd(pki, tmp_path_factory):
    w = tmp_path_factory.mktemp("slapd")
    (w / "db").mkdir()
    plain, tls = free_port(), free_port()
    (w / "slapd.conf").write_text(f"""include /etc/ldap/schema/core.schema
include /etc/ldap/schema/cosine.schema
include /etc/ldap/schema/inetorgperson.schema
pidfile {w}/slapd.pid
modulepath /usr/lib/ldap
moduleload back_mdb
moduleload memberof
moduleload refint
TLSCACertificateFile {pki}/ca.pem
TLSCertificateFile {pki}/server.pem
TLSCertificateKeyFile {pki}/server.key
database mdb
suffix "dc=corp,dc=test"
rootdn "cn=admin,dc=corp,dc=test"
rootpw svcpass
directory {w}/db
overlay memberof
overlay refint
refint_attributes member
""")
    proc = subprocess.Popen([SLAPD, "-d", "0", "-f", str(w / "slapd.conf"), "-h", f"ldap://127.0.0.1:{plain} ldap://127.0.0.2:{plain} ldaps://127.0.0.1:{tls} ldaps://127.0.0.2:{tls}"], stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", plain), 0.2).close()
                break
            except OSError:
                time.sleep(0.1)
        subprocess.run(["ldapadd", "-x", "-H", f"ldap://127.0.0.1:{plain}", "-D", "cn=admin,dc=corp,dc=test", "-w", "svcpass", "-f", str(LDIF)], check=True, capture_output=True)
        yield {"plain": plain, "tls": tls}
    finally:
        proc.terminate()
        proc.wait(10)


def cfg_for(slapd, pki, **kw):
    base = {"url": f"ldaps://127.0.0.1:{slapd['tls']}", "start_tls": False, "verify": True, "ca_file": str(pki / "ca.pem"), "bind_dn": "cn=admin,dc=corp,dc=test", "bind_password": "svcpass",
            "user_base": "ou=people,dc=corp,dc=test", "user_filter": "(&(objectClass=inetOrgPerson)(uid={username}))", "group_attr": "memberOf", "display_attr": "displayName"}
    base.update(kw)
    return base


def test_plain_login_and_groups(slapd, pki):
    r = directory.lookup_and_bind(cfg_for(slapd, pki, url=f"ldap://127.0.0.1:{slapd['plain']}"), "ayse", "ayse-pass")
    assert r["groups"] == ["cn=cert-admins,ou=groups,dc=corp,dc=test"] and r["display"] == "Ayşe Yılmaz"


def test_ldaps_with_trusted_ca(slapd, pki):
    assert directory.lookup_and_bind(cfg_for(slapd, pki), "ayse", "ayse-pass")["dn"].startswith("uid=ayse")


def test_ldaps_hostname_form_localhost(slapd, pki):
    assert directory.lookup_and_bind(cfg_for(slapd, pki, url=f"ldaps://localhost:{slapd['tls']}"), "ayse", "ayse-pass")


def test_ldaps_wrong_ca_rejected(slapd, pki):
    with pytest.raises(directory.DirectoryError):
        directory.lookup_and_bind(cfg_for(slapd, pki, ca_file=str(pki / "other.pem")), "ayse", "ayse-pass")


def test_ldaps_hostname_mismatch_rejected(slapd, pki):
    # the certificate is valid and trusted but only names 127.0.0.1 / localhost; this listener answers on 127.0.0.2
    with pytest.raises(directory.DirectoryError):
        directory.lookup_and_bind(cfg_for(slapd, pki, url=f"ldaps://127.0.0.2:{slapd['tls']}"), "ayse", "ayse-pass")


def test_ldaps_unknown_ca_without_ca_file_rejected(slapd, pki):
    # no CA configured -> system store, which does not contain the throw-away CA
    with pytest.raises(directory.DirectoryError):
        directory.lookup_and_bind(cfg_for(slapd, pki, ca_file=""), "ayse", "ayse-pass")


def test_verify_false_accepts_anything(slapd, pki):
    assert directory.lookup_and_bind(cfg_for(slapd, pki, verify=False, ca_file="", url=f"ldaps://127.0.0.2:{slapd['tls']}"), "ayse", "ayse-pass")


def test_starttls_trusted(slapd, pki):
    assert directory.lookup_and_bind(cfg_for(slapd, pki, url=f"ldap://127.0.0.1:{slapd['plain']}", start_tls=True), "ayse", "ayse-pass")


def test_starttls_wrong_ca_never_downgrades(slapd, pki):
    with pytest.raises(directory.DirectoryError):
        directory.lookup_and_bind(cfg_for(slapd, pki, url=f"ldap://127.0.0.1:{slapd['plain']}", start_tls=True, ca_file=str(pki / "other.pem")), "ayse", "ayse-pass")


def test_starttls_hostname_mismatch_rejected(slapd, pki):
    # trusted CA, valid certificate, but it names only 127.0.0.1 / localhost and we connect to 127.0.0.2
    c = cfg_for(slapd, pki, url=f"ldap://127.0.0.2:{slapd['plain']}", start_tls=True)
    with pytest.raises(directory.DirectoryError):
        directory.lookup_and_bind(c, "ayse", "ayse-pass")
    assert directory.lookup_and_bind({**c, "verify": False}, "ayse", "ayse-pass")  # same address works once verification is off: the name check was the reason


def test_probe_and_bad_password_over_tls(slapd, pki):
    assert directory.probe(cfg_for(slapd, pki))
    with pytest.raises(directory.DirectoryError):
        directory.lookup_and_bind(cfg_for(slapd, pki), "ayse", "wrong")


def test_paged_search_returns_everything(slapd, pki):
    c = directory.default_factory(cfg_for(slapd, pki))
    assert directory.open_bound(c, cfg_for(slapd, pki))
    rows = directory.search_paged(c, "ou=people,dc=corp,dc=test", "(objectClass=inetOrgPerson)", ["uid"], page=1)
    c.unbind()
    assert sorted(a["uid"][0] for _, a in rows) == ["ayse", "mehmet", "nobody"]
