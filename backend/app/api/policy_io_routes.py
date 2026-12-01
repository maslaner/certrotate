from fastapi import APIRouter, Depends, Request, Response

from .errors import ApiError
from ..domain import policy as P
from ..services import policy_io
from . import deps

router = APIRouter(prefix="/api", tags=["policies"])


def _stored(ctx):
    return [P.normalize(p) for p in ctx.repo.entity_list("policy")]


@router.get("/policies/export")
def export_policies(request: Request, format: str = "yaml", ids: str | None = None, p=Depends(deps.read)):
    if format not in ("yaml", "json"):
        raise ApiError(422, "policy.export_format", "format must be yaml or json")
    ctx = deps.ctx_of(request)
    pols = _stored(ctx)
    if ids:
        want = [i for i in ids.split(",") if i]
        missing = [i for i in want if not any(x["id"] == i for x in pols)]
        if missing:
            raise ApiError(404, "policy.not_found", "policy not found", ids=",".join(missing[:5]))
        pols = [x for x in pols if x["id"] in want]
    doc = policy_io.build_export(pols, ctx.repo.entity_list("issuer"))
    ctx.repo.audit(p.username, "policy.exported", cert="-", count=len(pols), format=format)
    ext = "yaml" if format == "yaml" else "json"
    return Response(policy_io.dump(doc, format), media_type="application/json" if format == "json" else "application/yaml; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="certrotate-policies.{ext}"'})


@router.post("/policies/import")
def import_policies(body: dict, request: Request, p=Depends(deps.admin)):
    """Validate (and, with dry_run=false, apply) a policy export. Defaults to a dry run: nothing is written unless asked."""
    ctx = deps.ctx_of(request)
    dry = body.get("dry_run", True) is not False
    try:
        entries = policy_io.parse(body.get("content"), body.get("format", "auto"))
        results = policy_io.plan(entries, ctx.repo.entity_list("policy"), ctx.repo.entity_list("issuer"), {c.id for c in ctx.manager.items.values()}, body.get("on_conflict", "skip"))
    except policy_io.PolicyIOError as e:
        raise ApiError(422, e.code, str(e))
    summary = policy_io.summary(results)
    out = {"dry_run": dry, "applied": False, "summary": summary, "results": [{k: v for k, v in r.items() if k != "policy"} | ({"policy": r["policy"]} if r["policy"] else {}) for r in results]}
    if dry:
        return out
    if summary["invalid"]:
        raise ApiError(422, "policy.import_has_errors", f"{summary['invalid']} policies are invalid; nothing was imported", **{"invalid": summary["invalid"]})
    for r in results:
        if r["action"] not in ("create", "update"):
            continue
        saved = ctx.repo.entity_save("policy", r["policy"], r.get("target_id"))
        ctx.repo.audit(p.username, "policy.imported", cert=saved["id"], name=saved["name"], change=r["action"], mode=saved["mode"])
        r["id"] = saved["id"]
    ctx.repo.audit(p.username, "policy.import", cert="-", **summary)
    out["applied"] = True
    out["results"] = [{k: v for k, v in r.items() if k != "policy"} for r in results]
    return out
