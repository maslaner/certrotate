from datetime import datetime, UTC

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse

from .errors import ApiError
from ..domain import classify
from ..services import inventory_export as X
from . import deps
from .inventory_routes import _matches, all_records

router = APIRouter(prefix="/api", tags=["inventory"])


@router.get("/inventory/export/options")
def export_options(p=Depends(deps.read)):
    return {"formats": X.available_formats(), "xlsx_available": X.xlsx_available(), "columns": list(X.COLUMNS), "default_columns": X.DEFAULT_COLUMNS}


@router.get("/inventory/export")
def export_inventory(request: Request, format: str = "csv", columns: str | None = None, bom: bool = False, cluster: str | None = None, q: str | None = None,
                     status: str | None = None, namespace: str | None = None, kind: str | None = None, owner: str | None = None, tag: str | None = None,
                     scope: str = Query("all", pattern=classify.SCOPE_PATTERN), phase: str | None = None, renewable: bool = False, critical: bool = False,
                     expiring: int | None = Query(None, ge=1, le=3650), finding: str | None = Query(None, pattern="^(critical|high|medium|low|info)$"), subset: str | None = Query(None, pattern="^(readonly|ignored|weak|attention)$"), p=Depends(deps.read)):
    if format not in X.FORMATS:
        raise ApiError(422, "export.bad_format", "format must be csv, json or xlsx")
    if format not in X.available_formats():
        raise ApiError(422, "export.format_unavailable", "XLSX export needs the optional openpyxl package, which is not installed")
    try:
        cols = X.resolve_columns(columns)
    except X.ExportError as e:
        raise ApiError(422, e.code, str(e))
    ctx = deps.ctx_of(request)
    items = [r for r in all_records(ctx, cluster, False, scope) if _matches(r, None, status, namespace, kind, owner, tag=tag) and X.extra_filter(r, phase, renewable, critical, expiring, subset, finding, q)]
    items.sort(key=lambda i: (i["days_left"] is None, i["days_left"] if i["days_left"] is not None else 0, i["uid"]))
    ctx.repo.audit(p.username, "inventory.exported", cluster=cluster or "-", cert="-", format=format, count=len(items), columns=len(cols))
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    headers = {"Content-Disposition": f'attachment; filename="certrotate-inventory-{stamp}.{format}"', "Cache-Control": "no-store", "X-Total-Count": str(len(items))}
    if format == "xlsx":
        return Response(X.build_xlsx(items, cols), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers=headers)
    if format == "json":
        return StreamingResponse(X.stream_json(items, cols), media_type="application/json; charset=utf-8", headers=headers)
    return StreamingResponse(X.stream_csv(items, cols, bom), media_type="text/csv; charset=utf-8", headers=headers)
