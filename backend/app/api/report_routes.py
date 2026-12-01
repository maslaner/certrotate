from fastapi import APIRouter, Depends, Query, Request, Response

from ..services import audit_retention, dashboard, reports
from . import deps
from .inventory_routes import all_records

router = APIRouter(prefix="/api", tags=["audit"])


@router.get("/audit")
def audit(request: Request, response: Response, limit: int = 200, offset: int = Query(0, ge=0), cluster: str | None = None, action: str | None = None, actor: str | None = None, since: str | None = None, until: str | None = None,
          q: str | None = None, p=Depends(deps.read)):
    """Newest first. `X-Total-Count` is the number of entries matching the filters; page with `limit` (max 2000) and `offset`."""
    repo = deps.ctx_of(request).repo
    flt = dict(cluster=cluster, action=action, actor=actor, since=since, until=until, text=q)
    response.headers["X-Total-Count"] = str(repo.audit_count(**flt))
    return repo.audit_read(max(1, min(limit, 2000)), offset=offset, **flt)


@router.get("/audit/verify")
def verify(request: Request, p=Depends(deps.read)):
    return deps.ctx_of(request).repo.audit_verify()


@router.get("/audit/retention")
def retention(request: Request, p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    job = ctx.scheduler.jobs.get("audit-retention")
    return {**audit_retention.status(ctx.repo, ctx.settings), "job": job.info() if job else None}


def _file(content, name, mime):
    return Response(content=content, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/reports/inventory.csv")
def inventory_csv(request: Request, cluster: str | None = None, scope: str = Query("all", pattern="^(all|user|system)$"), p=Depends(deps.read)):
    return _file(reports.inventory_csv(all_records(deps.ctx_of(request), cluster, scope=scope)), "certrotate-inventory.csv", "text/csv; charset=utf-8")


@router.get("/reports/rotations.csv")
def rotations_csv(request: Request, cluster: str | None = None, p=Depends(deps.read)):
    return _file(reports.rotations_csv(deps.ctx_of(request).repo.req_list(cluster=cluster, limit=5000)), "certrotate-rotations.csv", "text/csv; charset=utf-8")


@router.get("/reports/audit.csv")
def audit_csv(request: Request, p=Depends(deps.read)):
    return _file(reports.audit_csv(deps.ctx_of(request).repo.audit_read(20000)), "certrotate-audit.csv", "text/csv; charset=utf-8")


@router.get("/reports/summary.pdf")
def summary_pdf(request: Request, lang: str = "tr", cluster: str | None = None, scope: str = Query("all", pattern="^(all|user|system)$"), p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    records = all_records(ctx, cluster, scope=scope)
    stats = dashboard.compute(records, ctx.repo.audit_read(2000, cluster=cluster))
    return _file(reports.summary_pdf(stats, records, lang if lang in ("tr", "en") else "en"), "certrotate-summary.pdf", "application/pdf")
