from .base import IssuerError, PollResult, verify_arg


class VaultIssuer:
    type = "vault"

    def __init__(self, entity, ctx):
        self.cfg, self.ctx = entity, ctx
        self.addr = entity["address"].rstrip("/")
        self.mount = entity.get("mount", "pki").strip("/")
        self.verify = verify_arg(entity, ctx, f"issuer-{entity.get('id', 'vault')}")

    def _login(self, s):
        headers = {"X-Vault-Namespace": self.cfg["namespace"]} if self.cfg.get("namespace") else {}
        method = self.cfg.get("auth_method", "token")
        if method == "token":
            token = self.cfg.get("token")
        elif method == "approle":
            r = s.post(f"{self.addr}/v1/auth/approle/login", json={"role_id": self.cfg["role_id"], "secret_id": self.cfg.get("secret_id", "")}, headers=headers, verify=self.verify, timeout=15)
            self.ctx.check(r, "Vault")
            if r.status_code >= 400:
                raise IssuerError(f"AppRole login failed (HTTP {r.status_code})")
            token = r.json()["auth"]["client_token"]
        else:
            raise IssuerError(f"unsupported Vault auth method {method}")
        if not token:
            raise IssuerError("no Vault token available")
        return {**headers, "X-Vault-Token": token}

    def ping(self):
        s = self.ctx.session()
        h = self._login(s)
        r = s.get(f"{self.addr}/v1/auth/token/lookup-self", headers=h, verify=self.verify, timeout=15)
        if r.status_code >= 400:
            raise IssuerError(f"token lookup failed (HTTP {r.status_code})")
        return {"ok": True, "detail": "authenticated"}

    def submit(self, csr_pem, hint):
        s = self.ctx.session()
        h = self._login(s)
        body = {"csr": csr_pem, "common_name": hint["common_name"], "format": "pem"}
        alt = [x[4:] for x in hint.get("sans", []) if x.startswith("DNS:") and x[4:] != hint["common_name"]]
        if alt:
            body["alt_names"] = ",".join(alt)
        if self.cfg.get("ttl"):
            body["ttl"] = self.cfg["ttl"]
        r = s.post(f"{self.addr}/v1/{self.mount}/sign/{self.cfg['role']}", json=body, headers=h, verify=self.verify, timeout=30)
        self.ctx.check(r, "Vault")
        if r.status_code >= 400:
            raise IssuerError(f"Vault refused to sign (HTTP {r.status_code}): {r.text[:200]}")
        d = r.json()["data"]
        chain = d.get("ca_chain") or ([d["issuing_ca"]] if d.get("issuing_ca") else [])
        rid = "vault-" + d["serial_number"].replace(":", "")
        self.ctx.repo.kv_set(f"issued:{rid}", {"pem": d["certificate"].strip() + "\n" + "\n".join(c.strip() for c in chain) + "\n"})
        return rid

    def poll(self, request_id):
        data = self.ctx.repo.kv_get(f"issued:{request_id}")
        return PollResult("issued", chain_pem=data["pem"]) if data else PollResult("rejected", detail="issued certificate was lost; submit again")

    def revoke(self, serial):
        s = self.ctx.session()
        r = s.post(f"{self.addr}/v1/{self.mount}/revoke", json={"serial_number": serial}, headers=self._login(s), verify=self.verify, timeout=15)
        if r.status_code >= 400:
            raise IssuerError(f"revoke failed (HTTP {r.status_code})")
