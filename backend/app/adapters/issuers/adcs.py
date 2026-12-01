import re
from urllib.parse import quote

from cryptography.hazmat.primitives.serialization import pkcs7, Encoding

from .base import IssuerError, PollResult, pem_blocks, verify_arg


class AdcsIssuer:
    type = "adcs"

    def __init__(self, entity, ctx):
        self.cfg, self.ctx = entity, ctx
        self.base = entity["url"].rstrip("/")
        self.verify = verify_arg(entity, ctx, f"issuer-{entity.get('id', 'adcs')}")

    def _session(self):
        s = self.ctx.session()
        user, pw = self.cfg.get("username", ""), self.cfg.get("password", "")
        if user:
            if self.cfg.get("auth", "ntlm") == "basic":
                s.auth = (user, pw)
            else:
                from requests_ntlm import HttpNtlmAuth
                s.auth = HttpNtlmAuth(user, pw)
        return s

    def ping(self):
        r = self._session().get(f"{self.base}/certrqxt.asp", verify=self.verify, timeout=15)
        if r.status_code == 401:
            raise IssuerError("authentication failed (401)")
        self.ctx.check(r, "AD CS")
        if r.status_code >= 400:
            raise IssuerError(f"unexpected HTTP {r.status_code}")
        return {"ok": True, "detail": f"HTTP {r.status_code}"}

    def submit(self, csr_pem, hint):
        attrib = f"CertificateTemplate:{self.cfg.get('template', 'WebServer')}"
        r = self._session().post(f"{self.base}/certfnsh.asp", data={"Mode": "newreq", "CertRequest": csr_pem, "CertAttrib": attrib, "TargetStoreFlags": "0", "SaveCert": "yes", "ThumbPrint": ""},
                                 verify=self.verify, timeout=30)
        if r.status_code == 401:
            raise IssuerError("authentication failed (401)")
        self.ctx.check(r, "AD CS")
        text = r.text
        m = re.search(r"certnew\.cer\?ReqID=(\d+)", text)
        if m:
            return m.group(1)
        m = re.search(r"Your Request Id is (\d+)", text, re.I)
        if m:
            return m.group(1)
        reason = re.search(r"Disposition message:\s*</b>\s*([^<]+)", text, re.I) or re.search(r"Disposition message:\s*([^<\n]+)", text, re.I)
        raise IssuerError("request was not accepted: " + (reason.group(1).strip() if reason else re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text))[:200]))

    def poll(self, request_id):
        s = self._session()
        r = s.get(f"{self.base}/certnew.cer?ReqID={quote(request_id)}&Enc=b64", verify=self.verify, timeout=30)
        self.ctx.check(r, "AD CS")
        body = r.text
        leaf = pem_blocks(body)
        if leaf:
            chain = leaf[:1]
            p = s.get(f"{self.base}/certnew.p7b?ReqID={quote(request_id)}&Enc=b64", verify=self.verify, timeout=30)
            if p.status_code == 200 and "BEGIN" in p.text:
                try:
                    for c in pkcs7.load_pem_pkcs7_certificates(p.text.encode()):
                        block = c.public_bytes(Encoding.PEM).decode().strip()
                        if block not in chain:
                            chain.append(block)
                except Exception:
                    pass
            return PollResult("issued", chain_pem="\n".join(chain) + "\n")
        low = body.lower()
        if "denied" in low:
            return PollResult("rejected", detail="the CA denied the request")
        if "pending" in low or "taken under submission" in low or r.status_code in (200, 404):
            return PollResult("pending", detail="waiting for CA manager approval")
        raise IssuerError(f"unexpected response HTTP {r.status_code}")

    def revoke(self, serial):
        raise IssuerError("revocation through certsrv web enrollment is not supported")
