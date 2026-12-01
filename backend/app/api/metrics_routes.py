from fastapi import APIRouter, Depends, Request

from ..services import renewal_metrics
from . import deps

router = APIRouter(prefix="/api", tags=["metrics"])


def renewal_report(ctx, cluster=None):
    reqs = ctx.repo.req_list(cluster=cluster, limit=5000)
    audit = ctx.repo.audit_read(5000, cluster=cluster, action="rolled_back.manual")
    issuers = {i["id"]: i["name"] for i in ctx.repo.entity_list("issuer")}
    clusters = {c.id: c.name for c in ctx.manager.items.values()}
    return renewal_metrics.compute(reqs, audit, issuer_names=issuers, cluster_names=clusters)


@router.get("/metrics/renewals")
def renewals(request: Request, cluster: str | None = None, p=Depends(deps.read)):
    from datetime import datetime, UTC
    return {"generated_at": datetime.now(UTC).isoformat(), "windows": renewal_report(deps.ctx_of(request), cluster)}
