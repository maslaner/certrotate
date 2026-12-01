from fastapi import APIRouter, Depends, Query, Request, Response

from .errors import ApiError
from ..domain import classify
from ..services import annotations, dashboard
from . import deps

router = APIRouter(prefix="/api", tags=["inventory"])


def all_records(ctx, cluster=None, refresh=False, scope="all"):
    out = []
    for c in ctx.manager.active():
        if cluster and c.id != cluster:
            continue
        if refresh or not c.discovery.last_run:
            ctx.manager.refresh_one(c)
            if not c.discovery.last_run:
                continue
        open_reqs = {r["cid"]: r for r in ctx.repo.req_list(cluster=c.id, statuses=("Requested", "PendingCA", "Issued", "AwaitingApproval", "Waiting", "Applying", "Verifying"), limit=1000)}
        notes = annotations.all_for(ctx.repo, c.id)
        for r in c.discovery.list():
            st = c.state.get(r["id"])
            req = open_reqs.get(r["id"])
            r = annotations.overlay(r, notes.get(r["id"]))
            out.append({**r, "cluster": c.id, "cluster_name": c.name, "uid": f"{c.id}/{r['id']}", "lastRotation": st.get("lastRotation"),
                        "request": {"id": req["id"], "status": req["status"]} if req else None})
    return [r for r in out if classify.in_scope(r, scope)] if scope != "all" else out


@router.get("/clusters")
def clusters(request: Request, p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    s = ctx.settings
    return {"clusters": ctx.manager.describe(), "renew_before_days": s.renew_before_days, "key_algorithm": s.key_algorithm, "namespace": s.namespace,
            "issuers": [{"id": i["id"], "name": i["name"], "type": i["type"]} for i in ctx.repo.entity_list("issuer")]}


@router.get("/dashboard")
def get_dashboard(request: Request, cluster: str | None = None, scope: str = Query("all", pattern=classify.SCOPE_PATTERN), p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    records = all_records(ctx, cluster)
    stats = dashboard.compute([r for r in records if classify.in_scope(r, scope)], ctx.repo.audit_read(1000, cluster=cluster))
    stats["scope"] = scope
    stats["scope_counts"] = classify.split_counts(records)
    stats["requests"] = _request_counts(ctx, cluster)
    return stats


def _request_counts(ctx, cluster):
    counts = {}
    for r in ctx.repo.req_list(cluster=cluster, limit=2000):
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return counts


def _matches(rec, q, status, namespace, kind, owner=None, tag=None):
    if status and rec.get("status") != status:
        return False
    if namespace and rec.get("namespace") != namespace:
        return False
    if kind and rec.get("kind") != kind:
        return False
    if owner and owner.lower() not in [rec.get("owner", "").lower(), (rec.get("owner_team") or "").lower(), *[e.lower() for e in rec.get("owner_emails") or []]]:
        return False
    if tag and tag.strip().lower() not in (rec.get("tags") or []):
        return False
    if q:
        needle = q.lower()
        hay = " ".join(str(rec.get(k) or "") for k in ("name", "namespace", "cluster_name", "subject", "issuer", "serial", "owner", "owner_team")).lower()
        hay += " " + " ".join(rec.get("owner_emails") or []).lower() + " " + " ".join(rec.get("tags") or [])
        hay += " " + " ".join(str(h) for h in rec.get("hosts") or []).lower()
        return needle in hay
    return True


@router.get("/certificates")
def list_certificates(request: Request, response: Response, refresh: bool = False, cluster: str | None = None, q: str | None = None,
                      status: str | None = None, namespace: str | None = None, kind: str | None = None, owner: str | None = None, tag: str | None = None,
                      limit: int | None = Query(None, ge=1, le=1000), offset: int = Query(0, ge=0),
                      scope: str = Query("all", pattern=classify.SCOPE_PATTERN), p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    items = all_records(ctx, cluster, refresh, scope)
    errors = [f"{c.name}: {c.error}" for c in ctx.manager.items.values() if c.error]
    if not items and errors and not any(c.discovery.last_run for c in ctx.manager.active()):
        raise ApiError(502, "discovery.failed", "cluster discovery failed: " + "; ".join(errors), errors="; ".join(errors))
    items = [i for i in items if _matches(i, q, status, namespace, kind, owner, tag)]
    items.sort(key=lambda i: (i["days_left"] is None, i["days_left"] if i["days_left"] is not None else 0))
    response.headers["X-Total-Count"] = str(len(items))
    return items[offset:offset + limit] if limit else items


@router.get("/certificates/{uid:path}/audit")
def cert_audit(uid: str, request: Request, p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    cluster, _, cid = uid.partition("/")
    return ctx.repo.audit_read(100, cluster=cluster, cert=cid)


@router.get("/certificates/{uid:path}")
def get_certificate(uid: str, request: Request, p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    cluster, _, cid = uid.partition("/")
    c = ctx.manager.get(cluster)
    rec = c.discovery.get(cid) if c and c.discovery else None
    if not rec:
        raise ApiError(404, "certificate.not_found", "certificate not found")
    st = c.state.get(cid)
    reqs = ctx.repo.req_list(cluster=cluster, cid=cid, limit=20)
    ann = annotations.get(ctx.repo, cluster, cid)
    rec = annotations.overlay(rec, ann)
    return {**rec, "notes": ann["notes"], "cluster": c.id, "cluster_name": c.name, "uid": uid, "state": {k: v for k, v in st.items() if k != "csr"}, "requests": [_brief(r) for r in reqs]}


def _brief(r):
    return {k: r.get(k) for k in ("id", "status", "source", "requested_by", "issuer_id", "created_at", "updated_at", "error", "mode", "new_serial")}


@router.post("/certificates/{uid:path}/rollback")
def rollback(uid: str, request: Request, p=Depends(deps.operate)):
    from ..services.engine import EngineError
    ctx = deps.ctx_of(request)
    cluster, _, cid = uid.partition("/")
    try:
        return ctx.engine.rollback(cluster, cid, p.username)
    except EngineError as e:
        raise ApiError.from_engine(e)


@router.post("/discovery/run")
def run_discovery(request: Request, p=Depends(deps.operate)):
    ctx = deps.ctx_of(request)
    ctx.manager.refresh_all()
    return {"clusters": ctx.manager.describe()}
