from fastapi import APIRouter, Depends, Request

from .errors import ApiError
from ..domain import classify
from . import deps
from .inventory_routes import all_records

router = APIRouter(prefix="/api", tags=["settings"])
KV_KEY = "classification"


def load_stored(repo, settings):
    """Apply the administrator's stored patterns over the environment default (called at start-up)."""
    stored = repo.kv_get(KV_KEY)
    if isinstance(stored, dict) and isinstance(stored.get("system_namespace_prefixes"), list):
        settings.system_namespace_prefixes = list(stored["system_namespace_prefixes"])


def _cfg(ctx):
    stored = ctx.repo.kv_get(KV_KEY)
    return {"system_namespace_prefixes": list(ctx.settings.system_namespace_prefixes), "defaults": classify.DEFAULT_PREFIXES,
            "source": "stored" if isinstance(stored, dict) and "system_namespace_prefixes" in stored else "env"}


def _parse(body):
    try:
        return classify.parse_patterns(body.get("system_namespace_prefixes", []))
    except classify.ClassifyError as e:
        raise ApiError(422, "classification.invalid", str(e))


@router.get("/settings/classification")
def get_classification(request: Request, p=Depends(deps.admin)):
    return _cfg(deps.ctx_of(request))


@router.put("/settings/classification")
def put_classification(body: dict, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    patterns = _parse(body)
    ctx.repo.kv_set(KV_KEY, {"system_namespace_prefixes": patterns})
    ctx.settings.system_namespace_prefixes = patterns
    ctx.repo.audit(p.username, "settings.classification.updated", patterns=",".join(patterns))
    return _cfg(ctx)


@router.post("/settings/classification/preview")
def preview_classification(body: dict, request: Request, p=Depends(deps.admin)):
    """How many certificates would be system / user with the given (unsaved) patterns."""
    ctx = deps.ctx_of(request)
    patterns = _parse(body)
    records = all_records(ctx)
    system = [r for r in records if classify.classify(r, patterns)[0]]
    namespaces = sorted({r["namespace"] for r in system})
    return {"total": len(records), "system": len(system), "user": len(records) - len(system), "system_namespaces": namespaces[:50]}
