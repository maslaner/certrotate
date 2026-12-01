from fastapi import APIRouter, Depends, Query, Request, Response

from .errors import ApiError
from ..services import expiry_calendar as C
from ..domain import policy as P
from . import deps
from .inventory_routes import _matches, all_records

router = APIRouter(prefix="/api", tags=["calendar"])


def _calendar(request, p, frm, to, cluster, tz, group, include, q, kind, namespace, owner, tag, scope="all"):
    ctx = deps.ctx_of(request)
    try:
        zone = C.zone(tz)
        d0, d1, today = C.parse_range(frm, to, zone)
    except C.CalendarError as e:
        raise ApiError(422, e.code, str(e))
    inc = {x for x in (include or "").split(",") if x}
    records = [r for r in all_records(ctx, cluster, scope=scope) if _matches(r, q, None, namespace, kind, owner, tag)]
    reqs = ctx.repo.req_list(cluster=cluster, statuses=C.OPEN, limit=1000) if "renewals" in inc else []
    pols = [P.normalize(x) for x in ctx.repo.entity_list("policy")] if "windows" in inc else []
    return C.build(records, reqs, pols, d0, d1, zone, today, ctx.settings.warn_days, group, tuple(inc))


@router.get("/calendar")
def calendar(request: Request, frm: str | None = Query(None, alias="from"), to: str | None = None, cluster: str | None = None, tz: str = "UTC",
             group: str = Query("day", pattern="^(day|week|month)$"), include: str = "windows,renewals", q: str | None = None, kind: str | None = None,
             namespace: str | None = None, owner: str | None = None, tag: str | None = None, scope: str = Query("all", pattern="^(all|user|system)$"), p=Depends(deps.read)):
    return _calendar(request, p, frm, to, cluster, tz, group, include, q, kind, namespace, owner, tag, scope)


@router.get("/calendar.ics")
def calendar_ics(request: Request, frm: str | None = Query(None, alias="from"), to: str | None = None, cluster: str | None = None, tz: str = "UTC",
                 include: str = "windows,renewals", q: str | None = None, kind: str | None = None, namespace: str | None = None, owner: str | None = None,
                 tag: str | None = None, scope: str = Query("all", pattern="^(all|user|system)$"), p=Depends(deps.read)):
    cal = _calendar(request, p, frm, to, cluster, tz, "day", include, q, kind, namespace, owner, tag, scope)
    body = C.to_ics(cal, deps.ctx_of(request).settings.public_url)
    return Response(body, media_type="text/calendar; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="certrotate-calendar.ics"'})
