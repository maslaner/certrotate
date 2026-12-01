from datetime import datetime, timedelta, UTC

from fastapi import APIRouter, Depends, Query, Request

from .errors import ApiError
from ..domain import classify, policy as P
from . import deps
from .inventory_routes import all_records

router = APIRouter(prefix="/api", tags=["policies"])


def _policies(ctx):
    return [P.normalize(p) for p in ctx.repo.entity_list("policy")]


@router.get("/policies")
def list_policies(request: Request, scope: str = Query("all", pattern=classify.SCOPE_PATTERN), p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    records = all_records(ctx, scope=scope)
    out = []
    for pol in _policies(ctx):
        covered = [r for r in records if not r.get("readonly") and P.matches(pol, r, r["cluster"]) and P.best_policy(_policies(ctx), r, r["cluster"])["id"] == pol["id"]]
        reqs = ctx.repo.req_list(limit=1000)
        last = next((r for r in reqs if r.get("policy_id") == pol["id"]), None)
        out.append({**pol, "covered": len(covered), "covered_system": sum(1 for r in covered if r.get("system")), "window_open": P.window_open(pol["window"]), "next_windows": P.next_windows(pol["window"], 3),
                    "last_request": {"id": last["id"], "status": last["status"], "at": last["updated_at"]} if last else None})
    return out


@router.get("/policies/{pid}")
def get_policy(pid: str, request: Request, p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    pol = ctx.repo.entity_get("policy", pid)
    if not pol:
        raise ApiError(404, "policy.not_found", "policy not found")
    return P.normalize(pol)


def _save(ctx, body, pid, actor):
    try:
        data = P.normalize({**body, "id": pid})
    except (P.PolicyError, ValueError, TypeError) as e:
        raise ApiError(422, "policy.invalid", str(e))
    if data["issuer_id"] and not ctx.repo.entity_get("issuer", data["issuer_id"]):
        raise ApiError(422, "issuer.not_found", "issuer not found")
    if data["mode"] in ("Auto", "DryRun") and not data["issuer_id"]:
        raise ApiError(422, "policy.issuer_required", "an issuer is required for Auto and DryRun policies")
    saved = ctx.repo.entity_save("policy", data, pid)
    ctx.repo.audit(actor, "policy.saved", cert=saved["id"], name=saved["name"], mode=saved["mode"])
    return P.normalize(saved)


@router.post("/policies")
def create_policy(body: dict, request: Request, p=Depends(deps.admin)):
    return _save(deps.ctx_of(request), body, None, p.username)


@router.put("/policies/{pid}")
def update_policy(pid: str, body: dict, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    if not ctx.repo.entity_get("policy", pid):
        raise ApiError(404, "policy.not_found", "policy not found")
    return _save(ctx, body, pid, p.username)


@router.delete("/policies/{pid}")
def delete_policy(pid: str, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    if not ctx.repo.entity_delete("policy", pid):
        raise ApiError(404, "policy.not_found", "policy not found")
    ctx.repo.audit(p.username, "policy.deleted", cert=pid)
    return {"deleted": pid}


@router.post("/policies/preview")
def preview(body: dict, request: Request, scope: str = Query("all", pattern=classify.SCOPE_PATTERN), p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    try:
        pol = P.normalize({**body, "name": body.get("name") or "preview"})
    except (P.PolicyError, ValueError, TypeError) as e:
        raise ApiError(422, "policy.invalid", str(e))
    every = [r for r in all_records(ctx) if not r.get("readonly") and not r.get("ignored") and P.matches(pol, r, r["cluster"])]
    hits = [r for r in every if classify.in_scope(r, scope)]
    return {"count": len(hits), "scope_counts": classify.split_counts(every), "due": sum(1 for r in hits if P.due(r, pol)), "items": [{k: r.get(k) for k in ("uid", "kind", "namespace", "name", "cluster_name", "days_left", "status", "owner", "system", "system_reason")} for r in hits[:200]]}


@router.post("/policies/windows")
def windows(body: dict, p=Depends(deps.read)):
    try:
        pol = P.normalize({"name": "w", "window": body})
    except (P.PolicyError, ValueError, TypeError) as e:
        raise ApiError(422, "policy.invalid", str(e))
    w = pol["window"]
    nxt = P.next_open(w)
    return {"open_now": P.window_open(w), "next_open": nxt.isoformat() if nxt else None, "windows": P.next_windows(w, 6)}


@router.get("/schedule")
def schedule(request: Request, days: int = 90, scope: str = Query("all", pattern=classify.SCOPE_PATTERN), p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    now = datetime.now(UTC)
    horizon = now + timedelta(days=min(days, 365))
    pols = _policies(ctx)
    open_reqs = {(r["cluster"], r["cid"]): r for r in ctx.repo.req_list(statuses=("Requested", "PendingCA", "Issued", "AwaitingApproval", "Waiting", "Applying", "Verifying"), limit=1000)}
    items = []
    for r in all_records(ctx, scope=scope):
        if r.get("readonly") or r.get("ignored") or not r.get("not_after"):
            continue
        pol = P.best_policy(pols, r, r["cluster"])
        renew = pol["renew_before_days"] if pol else ctx.settings.renew_before_days
        planned = P.planned_at(r["not_after"], renew)
        req = open_reqs.get((r["cluster"], r["id"]))
        if planned > horizon and not req:
            continue
        nxt = P.next_open(pol["window"], max(now, planned)) if pol else None
        items.append({"system": r.get("system", False), "uid": r["uid"], "kind": r["kind"], "namespace": r["namespace"], "name": r["name"], "cluster_name": r["cluster_name"], "not_after": r["not_after"], "days_left": r["days_left"],
                      "planned_at": planned.isoformat(), "overdue": planned < now, "policy": pol["name"] if pol else None, "mode": pol["mode"] if pol else None,
                      "next_window": nxt.isoformat() if nxt else None, "request": {"id": req["id"], "status": req["status"], "scheduled_for": req.get("scheduled_for")} if req else None})
    return sorted(items, key=lambda i: i["planned_at"])


@router.get("/scheduler")
def scheduler_status(request: Request, p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    return {"leader": ctx.scheduler.leader, "jobs": ctx.scheduler.status(), "engine": {"last_tick": ctx.engine.last_tick, "last_error": ctx.engine.last_error, "inflight": len(ctx.engine.inflight)}}


@router.post("/scheduler/{job}/run")
def run_job(job: str, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    if not ctx.scheduler.run_now(job):
        raise ApiError(404, "scheduler.job_not_found", "job not found")
    return {"started": job}


@router.post("/policies/simulate")
def simulate(body: dict, request: Request, p=Depends(deps.read)):
    """What would happen in the next N days. Read-only: nothing is created, no cluster is contacted."""
    from ..domain import simulate as S
    ctx = deps.ctx_of(request)
    days = body.get("days", 30)
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 365:
        raise ApiError(422, "policy.simulate_days", "days must be between 1 and 365")
    saved = _policies(ctx)
    draft = None
    target = body.get("policy_id") or None
    if body.get("policy") is not None:
        try:
            draft = P.normalize({**body["policy"], "name": (body["policy"] or {}).get("name") or "draft"})
        except (P.PolicyError, ValueError, TypeError, AttributeError) as e:
            raise ApiError(422, "policy.invalid", str(e))
        draft["id"] = draft.get("id") or S.DRAFT_ID
        target = draft["id"]
    elif target and not any(x["id"] == target for x in saved):
        raise ApiError(404, "policy.not_found", "policy not found")
    open_reqs = {f"{r['cluster']}/{r['cid']}": {"id": r["id"], "status": r["status"]}
                 for r in ctx.repo.req_list(statuses=("Requested", "PendingCA", "Issued", "AwaitingApproval", "Waiting", "Applying", "Verifying"), limit=1000)}
    return S.simulate(saved, all_records(ctx), days=days, draft=draft, target_id=target, open_requests=open_reqs, default_renew_days=ctx.settings.renew_before_days)
