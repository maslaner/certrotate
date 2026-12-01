from fastapi import APIRouter, Depends, Query, Request, Response

from .errors import ApiError
from ..domain import findings as F
from . import deps
from .inventory_routes import all_records

router = APIRouter(prefix="/api", tags=["findings"])

CERT_KEYS = ("uid", "kind", "namespace", "name", "cluster", "cluster_name", "owner", "days_left", "status", "ignored", "readonly")


def rows_for(rec):
    return [{**{k: rec.get(k) for k in CERT_KEYS}, **F.expand(f)} for f in rec.get("findings") or []]


@router.get("/findings")
def list_findings(request: Request, response: Response, severity: str | None = None, code: str | None = None, cluster: str | None = None, namespace: str | None = None,
                  kind: str | None = None, q: str | None = None, include_ignored: bool = True,
                  limit: int | None = Query(None, ge=1, le=5000), offset: int = Query(0, ge=0),
                  scope: str = Query("all", pattern="^(all|user|system)$"), p=Depends(deps.read)):
    wanted = {s.strip() for s in severity.split(",") if s.strip()} if severity else set()
    bad = wanted - set(F.SEVERITIES)
    if bad:
        raise ApiError(422, "findings.bad_severity", f"unknown severity: {', '.join(sorted(bad))}")
    ctx = deps.ctx_of(request)
    records = all_records(ctx, cluster, scope=scope)
    needle = (q or "").lower()
    items, affected = [], set()
    for rec in records:
        if namespace and rec.get("namespace") != namespace:
            continue
        if kind and rec.get("kind") != kind:
            continue
        if not include_ignored and rec.get("ignored"):
            continue
        if needle and needle not in " ".join(str(rec.get(k) or "") for k in ("name", "namespace", "cluster_name", "owner")).lower() + " " + " ".join(rec.get("hosts") or []).lower():
            continue
        for row in rows_for(rec):
            if wanted and row["severity"] not in wanted:
                continue
            if code and row["code"] != code:
                continue
            items.append(row)
            affected.add(rec["uid"])
    items.sort(key=lambda r: (F.RANK[r["severity"]], r["code"], r["days_left"] if r["days_left"] is not None else 10 ** 9, r["uid"]))
    summary = F.summarize(items)
    summary["certificates"] = len(affected)
    summary["scanned"] = len(records)
    response.headers["X-Total-Count"] = str(len(items))
    page = items[offset:offset + limit] if limit else items
    return {"summary": summary, "items": page}


@router.get("/certificates/{uid:path}/findings")
def cert_findings(uid: str, request: Request, p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    cluster, _, cid = uid.partition("/")
    c = ctx.manager.get(cluster)
    rec = c.discovery.get(cid) if c and c.discovery else None
    if not rec:
        raise ApiError(404, "certificate.not_found", "certificate not found")
    return [F.expand(f) for f in rec.get("findings") or []]
