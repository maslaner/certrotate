from .acme import AcmeIssuer
from .adcs import AdcsIssuer
from .base import Context, IssuerAdapter, IssuerError, PollResult
from .ejbca import EjbcaIssuer
from .manual import ManualIssuer
from .vault import VaultIssuer

__all__ = ["build", "Context", "IssuerAdapter", "IssuerError", "PollResult", "REGISTRY"]
REGISTRY = {"manual": ManualIssuer, "adcs": AdcsIssuer, "ejbca": EjbcaIssuer, "vault": VaultIssuer, "acme": AcmeIssuer}


def build(entity, ctx):
    cls = REGISTRY.get(entity.get("type"))
    if not cls:
        raise IssuerError(f"unknown issuer type {entity.get('type')}")
    return cls(entity, ctx)
