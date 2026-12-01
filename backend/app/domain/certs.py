import base64
import warnings
import hashlib
import re
from datetime import datetime, timedelta, UTC

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID

warnings.filterwarnings("ignore", message="Attribute's length must be")
PEM_RE = re.compile(rb"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", re.S)
ALGORITHMS = ("RSA-2048", "RSA-3072", "RSA-4096", "ECDSA-P256", "ECDSA-P384")


class CertError(ValueError):
    pass


def split_pem(data):
    if isinstance(data, str):
        data = data.encode()
    return [m.group(0) for m in PEM_RE.finditer(data)]


def load_chain(data):
    out = []
    for block in split_pem(data):
        try:
            out.append(x509.load_pem_x509_certificate(block))
        except ValueError as e:
            raise CertError(f"invalid certificate PEM: {e}")
    return out


def pem(cert):
    return cert.public_bytes(serialization.Encoding.PEM).decode()


def serial_hex(cert):
    h = f"{cert.serial_number:X}"
    if len(h) % 2:
        h = "0" + h
    return ":".join(h[i:i + 2] for i in range(0, len(h), 2))


def fingerprint(cert):
    return hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()


def key_info(public_key):
    if isinstance(public_key, rsa.RSAPublicKey):
        return f"RSA-{public_key.key_size}", public_key.key_size
    if isinstance(public_key, ec.EllipticCurvePublicKey):
        return f"ECDSA-{public_key.curve.name.replace('secp', 'P').replace('r1', '')}", public_key.key_size
    return type(public_key).__name__, 0


def sans(cert):
    try:
        ext = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return []
    out = [f"DNS:{n}" for n in ext.get_values_for_type(x509.DNSName)]
    out += [f"IP:{n}" for n in ext.get_values_for_type(x509.IPAddress)]
    return sorted(set(out))


def dns_names(cert):
    names = [s[4:] for s in sans(cert) if s.startswith("DNS:")]
    if not names:
        cn = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
        if cn:
            names = [cn[0].value]
    return names


def utc(dt_attr):
    return dt_attr.replace(tzinfo=UTC) if dt_attr.tzinfo is None else dt_attr


def not_after(cert):
    try:
        return cert.not_valid_after_utc
    except AttributeError:
        return utc(cert.not_valid_after)


def not_before(cert):
    try:
        return cert.not_valid_before_utc
    except AttributeError:
        return utc(cert.not_valid_before)


def chain_ok(leaf, rest, roots=None):
    chain = [leaf] + list(rest)
    for child, parent in zip(chain, chain[1:], strict=False):
        try:
            child.verify_directly_issued_by(parent)
        except Exception:
            return False
    top = chain[-1]
    if roots:
        for r in roots:
            if fingerprint(r) == fingerprint(top):
                return True
            try:
                top.verify_directly_issued_by(r)
                return True
            except Exception:
                continue
        return False
    if len(chain) == 1:
        return top.issuer == top.subject
    return True


def describe(leaf, rest=(), roots=None, now=None):
    now = now or datetime.now(UTC)
    algo, size = key_info(leaf.public_key())
    na = not_after(leaf)
    return {
        "subject": leaf.subject.rfc4514_string(),
        "sans": sans(leaf),
        "issuer": leaf.issuer.rfc4514_string(),
        "serial": serial_hex(leaf),
        "fingerprint": fingerprint(leaf),
        "not_before": not_before(leaf).isoformat(),
        "not_after": na.isoformat(),
        "days_left": (na - now).days,
        "key_algorithm": algo,
        "key_size": size,
        "signature_algorithm": leaf.signature_algorithm_oid._name,
        "chain_valid": chain_ok(leaf, rest, roots),
        "self_signed": leaf.issuer == leaf.subject,
    }


def parse_bundle(cert_pem, extra_chain_pem=None, roots=None):
    certs = load_chain(cert_pem)
    if not certs:
        raise CertError("no certificate found")
    rest = certs[1:] + (load_chain(extra_chain_pem) if extra_chain_pem else [])
    return certs[0], rest, describe(certs[0], rest, roots)


def generate_key(algorithm):
    if algorithm not in ALGORITHMS:
        raise CertError(f"unsupported key algorithm {algorithm}")
    if algorithm.startswith("RSA-"):
        return rsa.generate_private_key(public_exponent=65537, key_size=int(algorithm[4:]))
    return ec.generate_private_key(ec.SECP256R1() if algorithm == "ECDSA-P256" else ec.SECP384R1())


def key_pem(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()


def load_key(pem_text):
    return serialization.load_pem_private_key(pem_text.encode() if isinstance(pem_text, str) else pem_text, password=None)


def public_der(key_or_pub):
    pub = key_or_pub.public_key() if hasattr(key_or_pub, "public_key") else key_or_pub
    return pub.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


def build_csr(key, subject_rfc4514, san_list):
    try:
        name = x509.Name.from_rfc4514_string(subject_rfc4514)
    except ValueError:
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject_rfc4514[:64])])
    entries = []
    for s in san_list:
        kind, _, value = s.partition(":")
        if kind == "DNS":
            entries.append(x509.DNSName(value))
        elif kind == "IP":
            import ipaddress
            entries.append(x509.IPAddress(ipaddress.ip_address(value)))
    builder = x509.CertificateSigningRequestBuilder().subject_name(name)
    if entries:
        builder = builder.add_extension(x509.SubjectAlternativeName(entries), critical=False)
    algo_hash = hashes.SHA256() if not isinstance(key, ec.EllipticCurvePrivateKey) or key.curve.name != "secp384r1" else hashes.SHA384()
    return builder.sign(key, algo_hash).public_bytes(serialization.Encoding.PEM).decode()


def b64d(value):
    return base64.b64decode(value) if value else b""


def b64e(data):
    return base64.b64encode(data if isinstance(data, bytes) else data.encode()).decode()


def make_self_signed(cn, sans_list, days, key=None, issuer_key=None, issuer_cn=None):
    key = key or generate_key("RSA-2048")
    now = datetime.now(UTC)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer_cn or cn)])
    entries = [x509.DNSName(s) for s in sans_list]
    builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer).public_key(key.public_key())
               .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
               .not_valid_after(now + timedelta(days=days)))
    if entries:
        builder = builder.add_extension(x509.SubjectAlternativeName(entries), critical=False)
    return builder.sign(issuer_key or key, hashes.SHA256()), key
