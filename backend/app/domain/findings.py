"""Static health analysis of one certificate (pure functions, no I/O, no cluster access).

A finding is {code, severity, params}. Codes are stable identifiers; the UI translates them
(`finding.<code>.msg` / `finding.<code>.fix`). English texts here are for API consumers and logs."""
from datetime import datetime, UTC

from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from . import certs

SEVERITIES = ("critical", "high", "medium", "low", "info")
RANK = {s: i for i, s in enumerate(SEVERITIES)}
LONG_VALIDITY_DAYS = 398
WEAK_EC_BITS = 256
# Issuer organisations that are publicly trusted CAs; used only for the informational 398-day finding.
PUBLIC_CA_HINTS = ("let's encrypt", "isrg", "digicert", "sectigo", "comodo", "globalsign", "godaddy", "starfield", "entrust", "zerossl", "google trust", "amazon", "microsoft azure",
                   "buypass", "identrust", "actalis", "ssl.com", "certum", "geotrust", "thawte", "rapidssl", "gts ")

TEXT = {
    "key.weak_rsa": ("RSA key is only {bits} bits", "Re-issue the certificate with an RSA key of at least 2048 bits (3072 recommended) or an ECDSA P-256 key."),
    "key.weak_ec": ("Elliptic-curve key is weak ({curve}, {bits} bits)", "Re-issue the certificate with ECDSA P-256 or stronger, or RSA 2048 or larger."),
    "sig.weak": ("Signed with a weak hash ({algorithm})", "Ask the issuing CA for a SHA-256 (or stronger) signature and renew the certificate."),
    "eku.missing_server_auth": ("Extended key usage does not include serverAuth", "Request a certificate whose extended key usage contains TLS Web Server Authentication (serverAuth); clients reject it otherwise."),
    "name.wildcard": ("Wildcard certificate ({names})", "A leaked wildcard key impersonates every host in the domain. Prefer per-host certificates for sensitive services and keep the key's reach small."),
    "trust.self_signed": ("Self-signed certificate", "Replace it with a certificate issued by a CA your clients trust, or distribute this certificate as an explicit trust anchor."),
    "name.no_san": ("No Subject Alternative Name (host is in the common name only)", "Modern clients ignore the common name. Re-issue the certificate with the host names in the SAN extension."),
    "name.host_mismatch": ("Certificate does not cover the host(s): {hosts}", "Re-issue the certificate with these host names in its SAN list, or fix the Route/Ingress host."),
    "chain.unordered": ("Certificates in the secret are not in leaf-to-root order", "Put the leaf first, then each issuing intermediate in order. Some clients fail to build the chain otherwise."),
    "chain.incomplete": ("The intermediate certificate is missing from the chain", "Append the issuing intermediate CA certificate after the leaf (tls.crt, or the Route's caCertificate)."),
    "validity.long": ("Validity of {days} days exceeds 398 days for a publicly trusted issuer", "Publicly trusted CAs may not issue certificates valid for more than 398 days. Check the issuer; shorter lifetimes are better."),
    "expiry.expired": ("Certificate expired {days} days ago", "Renew it now."),
    "expiry.critical": ("Certificate expires in {days} days", "Renew it immediately."),
    "expiry.soon": ("Certificate expires in {days} days", "Schedule the renewal; a policy with a maintenance window can do this automatically."),
    "validity.not_yet_valid": ("Certificate is not valid yet (starts in {days} days)", "Check the clocks of the issuer and the cluster, or the requested start date."),
    "ku.no_digital_signature": ("Key usage lacks digitalSignature", "Request a TLS server certificate profile (digitalSignature, plus keyEncipherment for RSA)."),
    "ku.ca_leaf": ("A server certificate is marked as a CA (basicConstraints CA:TRUE)", "Use a certificate with CA:FALSE for servers; a CA flag on a leaf is a privilege escalation risk."),
}
CODES = tuple(TEXT)


def _f(code, severity, **params):
    msg, fix = TEXT[code]
    try:
        text = msg.format(**params)
    except (KeyError, IndexError):
        text = msg
    return {"code": code, "severity": severity, "params": params, "message": text, "remediation": fix}


def _ext(cert, cls):
    try:
        return cert.extensions.get_extension_for_class(cls).value
    except x509.ExtensionNotFound:
        return None


def host_covered(host, patterns):
    host = host.lower().rstrip(".")
    for p in patterns:
        p = p.lower().rstrip(".")
        if p == host:
            return True
        # RFC 6125: the wildcard covers exactly the left-most label
        if p.startswith("*.") and host.split(".", 1)[-1] == p[2:] and "." in host and not host.startswith("*"):
            return True
    return False


def _issued_by(child, parent):
    try:
        child.verify_directly_issued_by(parent)
        return True
    except Exception:
        return False


def _chain_findings(leaf, rest, roots):
    out = []
    self_signed = leaf.issuer == leaf.subject
    chain = [leaf, *rest]
    pairs_ok = all(_issued_by(a, b) for a, b in zip(chain, chain[1:], strict=False))
    if len(chain) > 1 and not pairs_ok:
        # something in the chain issues something else, but not in leaf-to-root order
        linked = any(_issued_by(a, b) for a in chain for b in chain if a is not b)
        if linked:
            out.append(_f("chain.unordered", "medium"))
    if not self_signed:
        present = any(_issued_by(leaf, c) for c in rest)
        known_root = any(_issued_by(leaf, r) or certs.fingerprint(r) == certs.fingerprint(leaf) for r in roots or [])
        if not present and not known_root:
            # a leaf issued by something we cannot see: the intermediate is missing (or the server sends it itself)
            out.append(_f("chain.incomplete", "low" if len(chain) == 1 else "medium"))
    return out


def analyze(leaf, rest=(), hosts=(), roots=None, now=None, kind="leaf"):
    """Findings for `leaf`. kind='ca' is used for trust-bundle entries (self-signed roots, no hostnames)."""
    now = now or datetime.now(UTC)
    out = []
    is_ca = kind == "ca"
    pub = leaf.public_key()
    # --- key strength
    if isinstance(pub, rsa.RSAPublicKey) and pub.key_size < 2048:
        out.append(_f("key.weak_rsa", "critical" if pub.key_size <= 1024 else "high", bits=pub.key_size))
    elif isinstance(pub, ec.EllipticCurvePublicKey) and pub.key_size < WEAK_EC_BITS:
        out.append(_f("key.weak_ec", "high", curve=pub.curve.name, bits=pub.key_size))
    # --- signature
    sig = leaf.signature_hash_algorithm.name.lower() if leaf.signature_hash_algorithm else ""
    if sig in ("sha1", "md5", "md2", "md4") and not (is_ca and leaf.issuer == leaf.subject):
        out.append(_f("sig.weak", "critical" if sig.startswith("md") else "high", algorithm=sig.upper()))
    # --- validity
    na, nb = certs.not_after(leaf), certs.not_before(leaf)
    days = (na - now).days
    if na < now:
        out.append(_f("expiry.expired", "critical", days=-days if days < 0 else 0))
    elif days <= 7:
        out.append(_f("expiry.critical", "high", days=days))
    elif days <= 30:
        out.append(_f("expiry.soon", "medium", days=days))
    if nb > now:
        out.append(_f("validity.not_yet_valid", "medium", days=(nb - now).days))
    if kind == "leaf":
        total = (na - nb).days
        issuer = leaf.issuer.rfc4514_string().lower()
        if total > LONG_VALIDITY_DAYS and leaf.issuer != leaf.subject and any(h in issuer for h in PUBLIC_CA_HINTS):
            out.append(_f("validity.long", "info", days=total))
    if is_ca:
        return sorted(out, key=lambda x: RANK[x["severity"]])
    # --- usage
    eku = _ext(leaf, x509.ExtendedKeyUsage)
    if eku is not None and ExtendedKeyUsageOID.SERVER_AUTH not in eku and ExtendedKeyUsageOID.ANY_EXTENDED_KEY_USAGE not in eku:
        out.append(_f("eku.missing_server_auth", "high"))
    ku = _ext(leaf, x509.KeyUsage)
    if ku is not None and not ku.digital_signature:
        out.append(_f("ku.no_digital_signature", "medium"))
    bc = _ext(leaf, x509.BasicConstraints)
    if bc is not None and bc.ca and leaf.issuer != leaf.subject:
        out.append(_f("ku.ca_leaf", "medium"))
    # --- names
    san = _ext(leaf, x509.SubjectAlternativeName)
    dns = san.get_values_for_type(x509.DNSName) if san else []
    cn = leaf.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
    if san is None or (not dns and not san.get_values_for_type(x509.IPAddress)):
        if cn:
            out.append(_f("name.no_san", "high"))
    names = dns or ([cn[0].value] if cn else [])
    wild = [n for n in names if n.startswith("*")]
    if wild:
        out.append(_f("name.wildcard", "info", names=", ".join(sorted(wild)[:3])))
    missing = sorted({h for h in hosts if h and not host_covered(h, names)})
    if missing:
        out.append(_f("name.host_mismatch", "high", hosts=", ".join(missing[:5])))
    # --- trust
    if leaf.issuer == leaf.subject:
        out.append(_f("trust.self_signed", "medium"))
    out += _chain_findings(leaf, rest, roots)
    return sorted(out, key=lambda x: (RANK[x["severity"]], x["code"]))


def compact(findings):
    """What is stored on the inventory record (texts are resolved from the code when needed)."""
    return [{"code": f["code"], "severity": f["severity"], "params": f["params"]} for f in findings]


def expand(stored):
    """Stored finding -> full finding with English message and remediation."""
    code = stored["code"]
    if code not in TEXT:
        return {**stored, "message": code, "remediation": ""}
    return _f(code, stored["severity"], **(stored.get("params") or {}))


def summarize(items):
    """items: iterable of stored findings -> {by_severity, by_code, total}"""
    sev = {s: 0 for s in SEVERITIES}
    codes = {}
    n = 0
    for f in items:
        sev[f["severity"]] = sev.get(f["severity"], 0) + 1
        codes[f["code"]] = codes.get(f["code"], 0) + 1
        n += 1
    return {"total": n, "by_severity": sev, "by_code": codes}


def worst(findings):
    return min((f["severity"] for f in findings), key=lambda s: RANK.get(s, 99), default=None)


__all__ = ["analyze", "compact", "expand", "summarize", "worst", "SEVERITIES", "CODES", "host_covered"]
