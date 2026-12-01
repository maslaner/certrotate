import base64
import hashlib
import json
import time

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from .base import IssuerError, PollResult, verify_arg


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def jwk_of(key):
    n = key.public_key().public_numbers()
    return {"crv": "P-256", "kty": "EC", "x": b64(n.x.to_bytes(32, "big")), "y": b64(n.y.to_bytes(32, "big"))}


def thumbprint(jwk):
    return b64(hashlib.sha256(json.dumps(jwk, sort_keys=True, separators=(",", ":")).encode()).digest())


class AcmeIssuer:
    type = "acme"

    def __init__(self, entity, ctx, sleep=time.sleep):
        self.cfg, self.ctx, self.sleep = entity, ctx, sleep
        self.verify = verify_arg(entity, ctx, f"issuer-{entity.get('id', 'acme')}")
        self.dir = None
        self.key = None
        self.kid = None

    def _get_dir(self, s):
        if not self.dir:
            r = s.get(self.cfg["directory_url"], verify=self.verify, timeout=20)
            self.ctx.check(r, "ACME server")
            if r.status_code >= 400:
                raise IssuerError(f"cannot read ACME directory (HTTP {r.status_code})")
            self.dir = r.json()
        return self.dir

    def _account_key(self):
        if self.key is None:
            pem = self.cfg.get("account_key_pem")
            if pem:
                self.key = serialization.load_pem_private_key(pem.encode(), None)
            else:
                self.key = ec.generate_private_key(ec.SECP256R1())
                new = self.key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
                self.cfg["account_key_pem"] = new
                if self.cfg.get("id"):
                    self.ctx.repo.entity_save("issuer", {"account_key_pem": new}, self.cfg["id"])
        return self.key

    def _nonce(self, s):
        return s.head(self._get_dir(s)["newNonce"], verify=self.verify, timeout=20).headers["Replay-Nonce"]

    def _post(self, s, url, payload, use_kid=True):
        key = self._account_key()
        pl64 = "" if payload is None else b64(json.dumps(payload).encode())
        for attempt in range(4):
            protected = {"alg": "ES256", "nonce": self._nonce(s), "url": url}
            if use_kid and self.kid:
                protected["kid"] = self.kid
            else:
                protected["jwk"] = jwk_of(key)
            p64 = b64(json.dumps(protected).encode())
            r_s = decode_dss_signature(key.sign(f"{p64}.{pl64}".encode(), ec.ECDSA(hashes.SHA256())))
            sig = b64(r_s[0].to_bytes(32, "big") + r_s[1].to_bytes(32, "big"))
            r = s.post(url, data=json.dumps({"protected": p64, "payload": pl64, "signature": sig}), headers={"Content-Type": "application/jose+json"}, verify=self.verify, timeout=30)
            if r.status_code < 400:
                return r
            self.ctx.check(r, "ACME server")
            try:
                body = r.json()
            except ValueError:
                body = {}
            # RFC 8555 section 6.5: a server may reject any nonce; the client must fetch a fresh one and retry.
            if body.get("type") == "urn:ietf:params:acme:error:badNonce" and attempt < 3:
                continue
            raise IssuerError(f"ACME error (HTTP {r.status_code}): {str(body.get('detail') or r.text)[:200]}")

    def _register(self, s):
        if self.kid:
            return
        payload = {"termsOfServiceAgreed": True}
        if self.cfg.get("email"):
            payload["contact"] = [f"mailto:{self.cfg['email']}"]
        r = self._post(s, self._get_dir(s)["newAccount"], payload, use_kid=False)
        self.kid = r.headers["Location"]

    def ping(self):
        s = self.ctx.session()
        self._register(s)
        return {"ok": True, "detail": "account registered"}

    def _present(self, s, domain, chal, auth_key):
        solver = self.cfg.get("solver", "http-01")
        if solver == "http-01":
            self.ctx.repo.kv_set(f"acme-token:{chal['token']}", {"value": auth_key})
            return lambda: self.ctx.repo.kv_delete(f"acme-token:{chal['token']}")
        value = b64(hashlib.sha256(auth_key.encode()).digest())
        hook = self.cfg.get("dns_webhook_url")
        if not hook:
            raise IssuerError("dns-01 requires dns_webhook_url")
        fqdn = f"_acme-challenge.{domain}"
        s.post(hook, json={"action": "present", "fqdn": fqdn, "value": value}, timeout=20)
        self.sleep(int(self.cfg.get("dns_propagation_seconds", 30)))
        return lambda: s.post(hook, json={"action": "cleanup", "fqdn": fqdn, "value": value}, timeout=20)

    def _wait(self, s, url, ok_states, bad_state="invalid", tries=30, delay=2):
        for _ in range(tries):
            data = self._post(s, url, None).json()
            if data["status"] in ok_states:
                return data
            if data["status"] == bad_state:
                raise IssuerError(f"ACME object {url} became invalid: {json.dumps(data.get('error') or data)[:200]}")
            self.sleep(delay)
        raise IssuerError("timed out waiting for the ACME server")

    def submit(self, csr_pem, hint):
        s = self.ctx.session()
        self._register(s)
        names = [x[4:] for x in hint.get("sans", []) if x.startswith("DNS:")]
        if any(n.startswith("*") for n in names) and self.cfg.get("solver", "http-01") == "http-01":
            raise IssuerError("wildcard names require the dns-01 solver")
        order_resp = self._post(s, self._get_dir(s)["newOrder"], {"identifiers": [{"type": "dns", "value": n} for n in names]})
        order, order_url = order_resp.json(), order_resp.headers["Location"]
        cleanups = []
        try:
            tp = thumbprint(jwk_of(self._account_key()))
            for authz_url in order["authorizations"]:
                authz = self._post(s, authz_url, None).json()
                if authz["status"] == "valid":
                    continue
                want = "http-01" if self.cfg.get("solver", "http-01") == "http-01" else "dns-01"
                chal = next((c for c in authz["challenges"] if c["type"] == want), None)
                if not chal:
                    raise IssuerError(f"server offers no {want} challenge")
                cleanups.append(self._present(s, authz["identifier"]["value"], chal, f"{chal['token']}.{tp}"))
                self._post(s, chal["url"], {})
                self._wait(s, authz_url, ("valid",))
            csr = x509.load_pem_x509_csr(csr_pem.encode())
            self._post(s, order["finalize"], {"csr": b64(csr.public_bytes(serialization.Encoding.DER))})
            done = self._wait(s, order_url, ("valid",))
            cert = self._post(s, done["certificate"], None).text
        finally:
            for c in cleanups:
                try:
                    c()
                except Exception:
                    pass
        rid = "acme-" + hashlib.sha1(order_url.encode(), usedforsecurity=False).hexdigest()[:12]
        self.ctx.repo.kv_set(f"issued:{rid}", {"pem": cert})
        return rid

    def poll(self, request_id):
        data = self.ctx.repo.kv_get(f"issued:{request_id}")
        return PollResult("issued", chain_pem=data["pem"]) if data else PollResult("rejected", detail="issued certificate was lost; submit again")

    def revoke(self, serial):
        raise IssuerError("revocation through ACME needs the certificate itself; not supported")
