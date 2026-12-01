from datetime import datetime, UTC

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel

from .errors import ApiError
from ..services.engine import OPEN, EngineError
from . import deps

router = APIRouter(prefix="/api", tags=["requests"])


class CreateBody(BaseModel):
    cluster: str
    certificate_id: str
    issuer_id: str | None = None
    policy_id: str | None = None
    key_algorithm: str | None = None
    mode: str | None = None
    dry_run: bool = False


class ImportBody(BaseModel):
    certificate: str
    chain: str | None = None


class DecisionBody(BaseModel):
    comment: str = ""


class ApplyBody(BaseModel):
    override_window: bool = False


class PostponeBody(BaseModel):
    until: str


def guard(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except EngineError as e:
        raise ApiError.from_engine(e)
    except ValueError as e:
        raise ApiError(422, "request.invalid", str(e))


def view(ctx, req, p=None, include_secret=False):
    out = {k: v for k, v in req.items() if k not in ("chain_pem", "policy")}
    out["policy_name"] = (req.get("policy") or {}).get("name")
    out["window"] = (req.get("policy") or {}).get("window")
    c = ctx.manager.get(req["cluster"])
    out["cluster_name"] = c.name if c else req["cluster"]
    out["uid"] = f"{req['cluster']}/{req['cid']}"
    ap = req.get("approval") or {}
    out["can_decide"] = bool(p and req["status"] == "AwaitingApproval" and p.can("approve") and (ctx.settings.allow_self_approval or req.get("requested_by") != p.username)
                             and not any(d["by"] == p.username for d in ap.get("decisions", [])))
    return out


@router.get("/requests")
def list_requests(request: Request, response: Response, cluster: str | None = None, status: str | None = None, cid: str | None = None, limit: int = 200, offset: int = Query(0, ge=0), p=Depends(deps.read)):
    """Newest first. `X-Total-Count` is the number of requests matching the filters; page with `limit` (max 1000) and `offset`."""
    ctx = deps.ctx_of(request)
    statuses = [s for s in (status or "").split(",") if s] or None
    response.headers["X-Total-Count"] = str(ctx.repo.req_count(cluster=cluster, cid=cid, statuses=statuses))
    return [view(ctx, r, p) for r in ctx.repo.req_list(cluster=cluster, cid=cid, statuses=statuses, limit=max(1, min(limit, 1000)), offset=offset)]


@router.get("/requests/{rid}")
def get_request(rid: str, request: Request, p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    r = ctx.repo.req_get(rid)
    if not r:
        raise ApiError(404, "request.not_found", "request not found")
    return view(ctx, r, p)


@router.post("/requests")
def create(body: CreateBody, request: Request, p=Depends(deps.operate)):
    ctx = deps.ctx_of(request)
    req = guard(ctx.engine.create_request, body.cluster, body.certificate_id, p.username, body.issuer_id, body.policy_id, "manual", body.key_algorithm, "DryRun" if body.dry_run else body.mode)
    req = ctx.engine.advance(req["id"])
    return view(ctx, req, p)


@router.get("/requests/{rid}/csr")
def get_csr(rid: str, request: Request, p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    r = ctx.repo.req_get(rid)
    if not r or not r.get("csr"):
        raise ApiError(404, "request.no_csr", "no CSR for this request")
    return {"csr": r["csr"]}


@router.post("/requests/{rid}/import")
def import_cert(rid: str, body: ImportBody, request: Request, p=Depends(deps.operate)):
    ctx = deps.ctx_of(request)
    return view(ctx, guard(ctx.engine.import_certificate, rid, p.username, body.certificate, body.chain), p)


@router.post("/requests/{rid}/approve")
def approve(rid: str, body: DecisionBody, request: Request, p=Depends(deps.approve)):
    ctx = deps.ctx_of(request)
    return view(ctx, guard(ctx.engine.decide, rid, p.username, "approve", body.comment), p)


@router.post("/requests/{rid}/reject")
def reject(rid: str, body: DecisionBody, request: Request, p=Depends(deps.approve)):
    ctx = deps.ctx_of(request)
    return view(ctx, guard(ctx.engine.decide, rid, p.username, "reject", body.comment), p)


@router.post("/requests/{rid}/apply")
def apply_now(rid: str, body: ApplyBody, request: Request, p=Depends(deps.operate)):
    ctx = deps.ctx_of(request)
    if body.override_window and not p.can("admin"):
        raise ApiError(403, "request.override_admin_only", "only an administrator can override the maintenance window")
    return view(ctx, guard(ctx.engine.start_apply, rid, p.username, body.override_window), p)


@router.post("/requests/{rid}/cancel")
def cancel(rid: str, request: Request, p=Depends(deps.operate)):
    ctx = deps.ctx_of(request)
    return view(ctx, guard(ctx.engine.cancel, rid, p.username), p)


@router.post("/requests/{rid}/postpone")
def postpone(rid: str, body: PostponeBody, request: Request, p=Depends(deps.operate)):
    ctx = deps.ctx_of(request)
    return view(ctx, guard(ctx.engine.postpone, rid, p.username, body.until), p)


@router.post("/requests/{rid}/retry")
def retry(rid: str, request: Request, p=Depends(deps.operate)):
    ctx = deps.ctx_of(request)
    new = guard(ctx.engine.retry, rid, p.username)
    return view(ctx, ctx.engine.advance(new["id"]), p)


@router.get("/approvals")
def approvals(request: Request, p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    return [view(ctx, r, p) for r in ctx.repo.req_list(statuses=("AwaitingApproval",), limit=500)]


@router.get("/queue/summary")
def queue_summary(request: Request, p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    counts = {}
    for r in ctx.repo.req_list(limit=2000):
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return {"counts": counts, "open": sum(counts.get(s, 0) for s in OPEN)}


# ---------- bulk actions: every item is checked on its own, nothing is all-or-nothing ----------
BULK_MAX = 100


class BulkBody(BaseModel):
    ids: list[str]
    comment: str = ""
    until: str | None = None
    reason: str = ""


def _bulk(ctx, p, action, body, fn):
    ids = list(dict.fromkeys(i for i in body.ids if isinstance(i, str) and i))
    if not ids:
        raise ApiError(422, "bulk.empty", "select at least one request")
    if len(ids) > BULK_MAX:
        raise ApiError(422, "bulk.too_many", f"at most {BULK_MAX} requests per call", max=BULK_MAX)
    results = []
    for rid in ids:
        req = ctx.repo.req_get(rid)
        cluster, cid = (req["cluster"], req["cid"]) if req else ("-", "-")
        try:
            if not req:
                raise ApiError(404, "request.not_found", "request not found")
            out = guard(fn, rid)
            results.append({"id": rid, "ok": True, "status": out["status"], "name": f"{out['namespace']}/{out['cert_name']}" if out.get("cert_name") else rid})
            ctx.repo.audit(p.username, f"bulk.{action}", cluster, cid, request=rid, result="ok")
        except ApiError as e:
            name = f"{req['namespace']}/{req['cert_name']}" if req and req.get("cert_name") else rid
            results.append({"id": rid, "ok": False, "status": req["status"] if req else None, "name": name, "code": e.code, "message": str(e.detail), "params": e.params})
            ctx.repo.audit(p.username, f"bulk.{action}", cluster, cid, request=rid, result="refused", code=e.code)
    ok = sum(1 for r in results if r["ok"])
    return {"action": action, "total": len(results), "ok": ok, "failed": len(results) - ok, "results": results}


@router.post("/bulk/requests/approve")
def bulk_approve(body: BulkBody, request: Request, p=Depends(deps.approve)):
    ctx = deps.ctx_of(request)
    return _bulk(ctx, p, "approve", body, lambda rid: ctx.engine.decide(rid, p.username, "approve", body.comment[:300]))


@router.post("/bulk/requests/postpone")
def bulk_postpone(body: BulkBody, request: Request, p=Depends(deps.operate)):
    ctx = deps.ctx_of(request)
    try:
        until = datetime.fromisoformat((body.until or "").replace("Z", "+00:00"))
    except ValueError:
        raise ApiError(422, "bulk.until_invalid", "a valid date and time is required")
    if until.tzinfo is None:
        until = until.replace(tzinfo=UTC)
    if until <= datetime.now(UTC):
        raise ApiError(422, "bulk.until_past", "the new time must be in the future")
    reason = body.reason.strip()
    if not reason:
        raise ApiError(422, "bulk.reason_required", "a reason is required")
    stamp = until.isoformat()

    def one(rid):
        r = guard(ctx.engine.postpone, rid, p.username, stamp)
        ctx.repo.audit(p.username, "request.postpone_reason", r["cluster"], r["cid"], request=rid, until=stamp, reason=reason[:300])
        return r
    return _bulk(ctx, p, "postpone", body, one)


@router.post("/bulk/requests/cancel")
def bulk_cancel(body: BulkBody, request: Request, p=Depends(deps.operate)):
    ctx = deps.ctx_of(request)
    return _bulk(ctx, p, "cancel", body, lambda rid: ctx.engine.cancel(rid, p.username))
