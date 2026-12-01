import uuid

from .base import IssuerError, PollResult


class ManualIssuer:
    type = "manual"

    def __init__(self, entity, ctx):
        self.entity, self.ctx = entity, ctx

    def ping(self):
        return {"ok": True, "detail": "manual issuer needs no connection"}

    def submit(self, csr_pem, hint):
        return "manual-" + uuid.uuid4().hex[:12]

    def poll(self, request_id):
        data = self.ctx.repo.kv_get(f"manual-import:{request_id}")
        if not data:
            return PollResult("pending", detail="waiting for the certificate to be imported")
        return PollResult("issued", chain_pem=data["pem"])

    def provide(self, request_id, pem):
        self.ctx.repo.kv_set(f"manual-import:{request_id}", {"pem": pem})

    def revoke(self, serial):
        raise IssuerError("the manual issuer cannot revoke; use the CA portal")
