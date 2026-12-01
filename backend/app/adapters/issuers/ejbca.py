import base64

from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding

from .base import IssuerError, PollResult, verify_arg


def der_b64_to_pem(b64):
    return x509.load_der_x509_certificate(base64.b64decode(b64)).public_bytes(Encoding.PEM).decode()


class EjbcaIssuer:
    type = "ejbca"

    def __init__(self, entity, ctx):
        self.cfg, self.ctx = entity, ctx
        self.base = entity["url"].rstrip("/")
        self.verify = verify_arg(entity, ctx, f"issuer-{entity.get('id', 'ejbca')}")
        self.cert = None
        if entity.get("client_cert_pem") and entity.get("client_key_pem"):
            n = entity.get("id", "ejbca")
            self.cert = (ctx.write_pem(f"{n}-client.crt", entity["client_cert_pem"]), ctx.write_pem(f"{n}-client.key", entity["client_key_pem"]))

    def _session(self):
        s = self.ctx.session()
        if self.cfg.get("api_key"):
            s.headers["Authorization"] = "Bearer " + self.cfg["api_key"]
        return s

    def _kw(self):
        kw = {"verify": self.verify, "timeout": 30}
        if self.cert:
            kw["cert"] = self.cert
        return kw

    def ping(self):
        r = self._session().get(f"{self.base}/v1/certificate/status", **self._kw())
        if r.status_code >= 400:
            raise IssuerError(f"EJBCA returned HTTP {r.status_code}")
        return {"ok": True, "detail": r.json().get("status", "OK") if r.headers.get("content-type", "").startswith("application/json") else "OK"}

    def submit(self, csr_pem, hint):
        body = {"certificate_request": csr_pem, "certificate_profile_name": self.cfg["certificate_profile"], "end_entity_profile_name": self.cfg["end_entity_profile"],
                "certificate_authority_name": self.cfg["ca_name"], "username": hint.get("username") or self.cfg.get("username") or hint["common_name"], "password": self.cfg.get("password", ""),
                "include_chain": True}
        r = self._session().post(f"{self.base}/v1/certificate/pkcs10enroll", json=body, **self._kw())
        self.ctx.check(r, "EJBCA")
        if r.status_code >= 400:
            raise IssuerError(f"EJBCA rejected the request (HTTP {r.status_code}): {r.text[:200]}")
        data = r.json()
        pems = [der_b64_to_pem(data["certificate"])] + [der_b64_to_pem(c) for c in data.get("certificate_chain", [])]
        rid = "ejbca-" + str(x509.load_pem_x509_certificate(pems[0].encode()).serial_number)
        self.ctx.repo.kv_set(f"issued:{rid}", {"pem": "".join(pems)})
        return rid

    def poll(self, request_id):
        data = self.ctx.repo.kv_get(f"issued:{request_id}")
        return PollResult("issued", chain_pem=data["pem"]) if data else PollResult("rejected", detail="issued certificate was lost; submit again")

    def revoke(self, serial):
        issuer = self.cfg.get("issuer_dn")
        if not issuer:
            raise IssuerError("issuer_dn is required to revoke")
        r = self._session().put(f"{self.base}/v1/certificate/{issuer}/{serial.replace(':', '')}/revoke", params={"reason": "CESSATION_OF_OPERATION"}, **self._kw())
        if r.status_code >= 400:
            raise IssuerError(f"revoke failed (HTTP {r.status_code})")
