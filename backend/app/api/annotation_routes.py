"""Notes, tags and owner override for certificates (stored in CertRotate's database, never in the cluster)."""
from fastapi import APIRouter, Depends, Request

from .errors import ApiError
from ..services import annotations as A
from . import deps

router = APIRouter(prefix="/api", tags=["annotations"])


def _target(ctx, uid):
    cluster, _, cid = uid.partition("/")
    c = ctx.manager.get(cluster)
    rec = c.discovery.get(cid) if c and c.discovery else None
    if not rec:
        raise ApiError(404, "certificate.not_found", "certificate not found")
    return cluster, cid


def _guard(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except A.AnnotationError as e:
        status = 404 if e.code.endswith("not_found") else 403 if e.code.endswith("forbidden") else 422
        raise ApiError(status, e.code, str(e), **e.params)


def _view(ctx, cluster, cid):
    return A.get(ctx.repo, cluster, cid)


# Registered before inventory_routes: `/certificates/{uid:path}` there would otherwise swallow these paths.
@router.get("/certificates/{uid:path}/annotations")
def get_annotations(uid: str, request: Request, p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    cluster, cid = _target(ctx, uid)
    return {**_view(ctx, cluster, cid), "limits": {"tags": A.MAX_TAGS, "note_length": A.MAX_NOTE_LEN}}


@router.put("/certificates/{uid:path}/tags")
def put_tags(uid: str, body: dict, request: Request, p=Depends(deps.operate)):
    ctx = deps.ctx_of(request)
    cluster, cid = _target(ctx, uid)
    tags, before = _guard(A.set_tags, ctx.repo, cluster, cid, body.get("tags"))
    if tags != before:
        ctx.repo.audit(p.username, "annotation.tags", cluster, cid, tags=tags, before=before)
    return {"tags": tags}


@router.post("/certificates/{uid:path}/notes")
def post_note(uid: str, body: dict, request: Request, p=Depends(deps.operate)):
    ctx = deps.ctx_of(request)
    cluster, cid = _target(ctx, uid)
    note = _guard(A.add_note, ctx.repo, cluster, cid, body.get("text"), p.username)
    ctx.repo.audit(p.username, "annotation.note_added", cluster, cid, note=note["id"], length=len(note["text"]))
    return note


@router.delete("/certificates/{uid:path}/notes/{note_id}")
def remove_note(uid: str, note_id: str, request: Request, p=Depends(deps.operate)):
    ctx = deps.ctx_of(request)
    cluster, cid = _target(ctx, uid)
    _guard(A.delete_note, ctx.repo, cluster, cid, note_id, p.username, p.can("admin"))
    ctx.repo.audit(p.username, "annotation.note_deleted", cluster, cid, note=note_id)
    return {"deleted": note_id}


@router.put("/certificates/{uid:path}/owner-override")
def put_owner(uid: str, body: dict, request: Request, p=Depends(deps.operate)):
    ctx = deps.ctx_of(request)
    cluster, cid = _target(ctx, uid)
    data = _guard(A.set_owner, ctx.repo, cluster, cid, body, p.username)
    ctx.repo.audit(p.username, "annotation.owner_set", cluster, cid, emails=data["emails"], team=data["team"], force=data["force"])
    return data


@router.delete("/certificates/{uid:path}/owner-override")
def delete_owner(uid: str, request: Request, p=Depends(deps.operate)):
    ctx = deps.ctx_of(request)
    cluster, cid = _target(ctx, uid)
    if A.clear_owner(ctx.repo, cluster, cid):
        ctx.repo.audit(p.username, "annotation.owner_cleared", cluster, cid)
    return {"cleared": True}


@router.get("/tags")
def list_tags(request: Request, p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    return A.known_tags(ctx.repo, [c.id for c in ctx.manager.active()])
