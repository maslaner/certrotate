"""Global search for the command palette: grouped, capped, and limited to what the caller may read."""
from fastapi import APIRouter, Depends, Query, Request

from . import deps
from .inventory_routes import all_records

router = APIRouter(prefix="/api", tags=["search"])

GROUPS = ("certificates", "requests", "policies", "issuers", "clusters")
MIN_LEN = 2


def _rank(needle, *fields):
    """0 exact, 1 prefix, 2 substring, None no match (case-insensitive)."""
    best = None
    for f in fields:
        v = str(f or "").lower()
        if not v:
            continue
        if v == needle:
            return 0
        score = 1 if v.startswith(needle) else 2 if needle in v else None
        if score is not None and (best is None or score < best):
            best = score
    return best


def _take(rows, limit):
    rows.sort(key=lambda x: (x[0], x[1]))
    return {"total": len(rows), "items": [r[2] for r in rows[:limit]]}


@router.get("/search")
def search(request: Request, q: str = Query("", max_length=100), limit: int = Query(5, ge=1, le=10), scope: str = Query("all", pattern="^(all|user|system)$"), p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    needle = q.strip().lower()
    out = {"q": q.strip(), "groups": {g: {"total": 0, "items": []} for g in GROUPS}}
    if len(needle) < MIN_LEN:
        return out
    plain = needle.replace(":", "")
    certs, reqs, pols, iss, cls = [], [], [], [], []
    for r in all_records(ctx, scope=scope):
        serial = str(r.get("serial") or "").lower()
        rank = _rank(needle, r.get("name"), f"{r.get('namespace')}/{r.get('name')}", *(r.get("hosts") or []), *(r.get("sans") or []), r.get("owner"), r.get("owner_team"),
                     *(r.get("owner_emails") or []), *(r.get("tags") or []), *(r.get("used_by") or []), r.get("namespace"))
        if rank is None and len(plain) >= MIN_LEN and plain in serial.replace(":", ""):
            rank = 2
        if rank is not None:
            certs.append((rank, r.get("days_left") if r.get("days_left") is not None else 10 ** 6, {
                "uid": r["uid"], "name": r["name"], "namespace": r["namespace"], "kind": r["kind"], "cluster_name": r.get("cluster_name"), "status": r.get("status"),
                "days_left": r.get("days_left"), "host": (r.get("hosts") or [""])[0], "owner": r.get("owner"), "tags": r.get("tags") or []}))
    for rq in ctx.repo.req_list(limit=1000):
        c = ctx.manager.get(rq["cluster"])
        label = f"{rq.get('namespace', '')}/{rq.get('cert_name', '')}"
        rank = _rank(needle, rq["id"], rq.get("cert_name"), label, rq["cid"])
        if rank is not None:
            reqs.append((rank, 0, {"id": rq["id"], "status": rq["status"], "certificate": label, "cluster_name": c.name if c else rq["cluster"], "uid": f"{rq['cluster']}/{rq['cid']}"}))
    for pol in ctx.repo.entity_list("policy"):
        rank = _rank(needle, pol.get("name"), pol.get("id"), pol.get("description"))
        if rank is not None:
            pols.append((rank, pol.get("name", ""), {"id": pol["id"], "name": pol.get("name"), "mode": pol.get("mode"), "enabled": bool(pol.get("enabled", True))}))
    for i in ctx.repo.entity_list("issuer"):
        rank = _rank(needle, i.get("name"), i.get("id"), i.get("type"))
        if rank is not None:
            iss.append((rank, i.get("name", ""), {"id": i["id"], "name": i.get("name"), "type": i.get("type")}))
    for c in ctx.manager.describe():
        rank = _rank(needle, c.get("name"), c.get("id"))
        if rank is not None:
            cls.append((rank, c.get("name", ""), {"id": c["id"], "name": c.get("name")}))
    for g, rows in zip(GROUPS, (certs, reqs, pols, iss, cls), strict=True):
        out["groups"][g] = _take(rows, limit)
    return out
