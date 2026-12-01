"""Saved views: named filter sets for the certificates, renewals and audit pages.

Stored as `view` entities. A view is private to its owner, or shared with everybody (administrators only may share).
Only the owner or an administrator may change or delete a shared view. The per-user default lives in kv `view-default:<user>`.
"""
import re
import uuid

from fastapi import APIRouter, Depends, Query, Request

from .errors import ApiError
from . import deps

router = APIRouter(prefix="/api", tags=["views"])

PAGES = {
    "certificates": {"q", "status", "kind", "cluster", "phase", "owner", "renewable", "critical", "expiring", "scope", "sys", "tag", "sort", "dir"},
    "renewals": {"tab"},
    "audit": {"actor", "action", "cluster", "since", "until", "q"},
}
MAX_PER_USER = 50
MAX_VALUE = 200
_KEY = re.compile(r"^[a-z_]{1,24}$")


def _clean_filters(page, filters):
    if not isinstance(filters, dict):
        raise ApiError(422, "view.filters_invalid", "filters must be an object")
    out = {}
    for k, v in filters.items():
        if not isinstance(k, str) or not _KEY.match(k) or k not in PAGES[page]:
            raise ApiError(422, "view.filter_unknown", f"unknown filter '{str(k)[:30]}' for this page", filter=str(k)[:30])
        if isinstance(v, bool) or isinstance(v, (int, float)):
            v = str(int(v)) if v is not False else ""
        if not isinstance(v, str) or len(v) > MAX_VALUE or re.search(r"[\x00-\x1f\x7f]", v):
            raise ApiError(422, "view.filter_value_invalid", f"invalid value for '{k}'", filter=k)
        if v != "":
            out[k] = v
    return out


def _name(value):
    n = re.sub(r"\s+", " ", str(value or "")).strip()
    if not n or len(n) > 60 or re.search(r"[\x00-\x1f\x7f]", n):
        raise ApiError(422, "view.name_invalid", "a name of 1 to 60 characters is required")
    return n


def _visible(v, p):
    return v.get("shared") or v.get("owner") == p.username


def _out(v, p, default_id):
    return {"id": v["id"], "name": v["name"], "page": v["page"], "filters": v.get("filters") or {}, "owner": v.get("owner"), "shared": bool(v.get("shared")),
            "can_edit": v.get("owner") == p.username or p.can("admin"), "is_default": v["id"] == default_id, "updated_at": v.get("updated_at")}


def _defaults(ctx, p):
    return ctx.repo.kv_get(f"view-default:{p.username}", {}) or {}


def _load(ctx, vid, p):
    v = ctx.repo.entity_get("view", vid)
    if not v or not _visible(v, p):
        raise ApiError(404, "view.not_found", "view not found")
    return v


def _editable(v, p):
    if v.get("owner") != p.username and not p.can("admin"):
        raise ApiError(403, "view.edit_forbidden", "only the owner or an administrator can change this view")


def _unique(ctx, p, page, name, skip=None):
    for v in ctx.repo.entity_list("view"):
        if v["id"] != skip and v["page"] == page and v.get("owner") == p.username and v["name"].lower() == name.lower():
            raise ApiError(409, "view.name_taken", "you already have a view with this name")


@router.get("/views")
def list_views(request: Request, page: str | None = Query(None, pattern="^(certificates|renewals|audit)$"), p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    d = _defaults(ctx, p)
    rows = [v for v in ctx.repo.entity_list("view") if _visible(v, p) and (not page or v["page"] == page)]
    rows.sort(key=lambda v: (not v.get("shared"), v["name"].lower()))
    return [_out(v, p, d.get(v["page"])) for v in rows]


@router.post("/views")
def create_view(body: dict, request: Request, p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    page = body.get("page")
    if page not in PAGES:
        raise ApiError(422, "view.page_invalid", "unknown page")
    name = _name(body.get("name"))
    filters = _clean_filters(page, body.get("filters") or {})
    shared = bool(body.get("shared"))
    if shared and not p.can("admin"):
        raise ApiError(403, "view.share_admin_only", "only an administrator can share a view with everybody")
    if sum(1 for v in ctx.repo.entity_list("view") if v.get("owner") == p.username) >= MAX_PER_USER:
        raise ApiError(422, "view.too_many", f"at most {MAX_PER_USER} views per user", max=MAX_PER_USER)
    _unique(ctx, p, page, name)
    vid = "vw-" + uuid.uuid4().hex[:10]
    saved = ctx.repo.entity_save("view", {"id": vid, "name": name, "page": page, "filters": filters, "owner": p.username, "shared": shared})
    ctx.repo.audit(p.username, "view.created", cert=vid, name=name, page=page, shared=shared)
    return _out(saved, p, None)


@router.put("/views/{vid}")
def update_view(vid: str, body: dict, request: Request, p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    v = _load(ctx, vid, p)
    _editable(v, p)
    patch = {}
    if "name" in body:
        patch["name"] = _name(body["name"])
        if v.get("owner"):
            _unique(ctx, type("P", (), {"username": v["owner"]}), v["page"], patch["name"], skip=vid)
    if "filters" in body:
        patch["filters"] = _clean_filters(v["page"], body["filters"] or {})
    if "shared" in body:
        shared = bool(body["shared"])
        if shared and not v.get("shared") and not p.can("admin"):
            raise ApiError(403, "view.share_admin_only", "only an administrator can share a view with everybody")
        patch["shared"] = shared
    if not patch:
        raise ApiError(422, "view.nothing_to_change", "nothing to change")
    saved = ctx.repo.entity_save("view", patch, vid)
    ctx.repo.audit(p.username, "view.updated", cert=vid, name=saved["name"], page=saved["page"], shared=bool(saved.get("shared")), fields=sorted(patch))
    return _out(saved, p, _defaults(ctx, p).get(saved["page"]))


@router.delete("/views/{vid}")
def delete_view(vid: str, request: Request, p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    v = _load(ctx, vid, p)
    _editable(v, p)
    ctx.repo.entity_delete("view", vid)
    for key in [k for k in (f"view-default:{p.username}", f"view-default:{v.get('owner')}")]:
        d = ctx.repo.kv_get(key, {}) or {}
        if d.get(v["page"]) == vid:
            d.pop(v["page"])
            ctx.repo.kv_set(key, d)
    ctx.repo.audit(p.username, "view.deleted", cert=vid, name=v["name"], page=v["page"], shared=bool(v.get("shared")))
    return {"deleted": vid}


@router.post("/views-default")
def set_default(body: dict, request: Request, p=Depends(deps.read)):
    """Body: {page, view_id}; a null/empty view_id clears the default for that page."""
    ctx = deps.ctx_of(request)
    page = body.get("page")
    if page not in PAGES:
        raise ApiError(422, "view.page_invalid", "unknown page")
    d = _defaults(ctx, p)
    vid = body.get("view_id")
    if vid:
        v = _load(ctx, str(vid), p)
        if v["page"] != page:
            raise ApiError(422, "view.page_invalid", "the view belongs to another page")
        d[page] = v["id"]
    else:
        d.pop(page, None)
    ctx.repo.kv_set(f"view-default:{p.username}", d)
    return {"page": page, "view_id": d.get(page)}
