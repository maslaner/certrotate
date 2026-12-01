"""Periodic directory resync: keeps the roles of known LDAP users in step with the directory between sign-ins.

Roles used to be frozen in the session JWT and the `users` row at sign-in, so someone removed from an admin group in LDAP kept
their rights until they signed in again. This job (leader replica, `LDAP_RESYNC_INTERVAL`, default 900 s, 0 = off; also
`POST /api/admin/users/resync`) re-reads, for every enabled LDAP-source user in the `users` table, the groups with the same
service account, user filter and group handling as a sign-in, and:
- updates the row (roles, groups, display name, e-mail, DN);
- when roles shrank, the live sessions lose the removed rights at once (api/deps.py intersects the JWT roles with the row) and
  sessions that carry no server-side id are ended through the user's `tokens_valid_after` stamp;
- when the user no longer maps to any allowed role, or is gone from the directory, the row's roles become empty, every session is
  revoked and API tokens stop working (tokens.authenticate compares the token role with the row);
- directory unreachable / bind failed: nothing is changed, the outage is logged and audited once (not on every run);
- every change is audited. Users added to groups (roles grew) are updated too; they get the new rights at their next sign-in.
OIDC users are not resynced (there is no directory to ask): their roles refresh only at sign-in.
"""
import json
import logging
import threading

from . import auth, tokens, users
from ..infra import ldap as directory

log = logging.getLogger("certrotate.directory")
_lock = threading.Lock()
ABORT_MIN_USERS = 5   # with at least this many users, "nobody was found" means the filter/base is wrong, not that everyone left


def _roles(row):
    return sorted(json.loads(row["roles_json"] or "[]"))


def _short(groups):
    return [str(g)[:120] for g in groups[:10]]


def resync(ctx, actor="system", manual=False):
    """Run one pass. Returns a counts dict; `status` is ok, disabled, unreachable, aborted or busy."""
    cfg = ctx.ldap_cfg()
    base = {"status": "ok", "checked": 0, "unchanged": 0, "updated": 0, "roles_changed": 0, "roles_shrunk": 0, "denied": 0, "not_found": 0, "ambiguous": 0,
            "sessions_revoked": 0, "tokens_stopped": 0, "skipped_disabled": 0, "skipped_other_source": 0}
    if not cfg.get("enabled"):
        return {**base, "status": "disabled"}
    if not _lock.acquire(blocking=False):
        return {**base, "status": "busy"}
    try:
        return _run(ctx, cfg, actor, manual, base)
    finally:
        _lock.release()


def _run(ctx, cfg, actor, manual, out):
    store = users.of(ctx)
    rows = store.all()
    out["skipped_other_source"] = sum(1 for r in rows if r["source"] != "ldap")
    out["skipped_disabled"] = sum(1 for r in rows if r["source"] == "ldap" and r["disabled"])
    todo = [r for r in rows if r["source"] == "ldap" and not r["disabled"]]
    out["checked"] = len(todo)
    if not todo:
        _recovered(ctx)
        return out
    names = list(dict.fromkeys(r["username"] for r in todo))
    try:
        found = directory.lookup_users(cfg, names, ctx.ldap_factory)
    except directory.DirectoryError as e:
        # One line in the log and one audit entry per outage, not one per run.
        if not getattr(ctx, "_resync_down", False):
            ctx._resync_down = True
            log.warning("directory resync: directory unreachable, no role was changed: %s", e)
            ctx.repo.audit(actor, "users.resync_failed", reason=str(e)[:300], users=len(todo))
        return {**out, "status": "unreachable", "error": str(e)[:300]}
    _recovered(ctx)
    missing = [n for n in names if found.get(n) is None]
    if len(names) >= ABORT_MIN_USERS and len(missing) == len(names):
        log.warning("directory resync: none of %d known users was found; the user filter or base is probably wrong, nothing changed", len(names))
        ctx.repo.audit(actor, "users.resync_aborted", reason="no known user found in the directory", users=len(names))
        return {**out, "status": "aborted", "not_found": len(missing), "unchanged": 0}
    for row in todo:
        info = found.get(row["username"])
        if info is False:
            out["ambiguous"] += 1
            continue
        _apply(ctx, cfg, store, row, info, actor, out)
    summary = {k: out[k] for k in ("checked", "updated", "roles_changed", "roles_shrunk", "denied", "not_found", "sessions_revoked")}
    if manual or out["updated"] or out["denied"]:
        ctx.repo.audit(actor, "users.resync", **summary)
    return out


def _recovered(ctx):
    if getattr(ctx, "_resync_down", False):
        ctx._resync_down = False
        log.info("directory resync: directory reachable again")


def _apply(ctx, cfg, store, row, info, actor, out):
    old_roles, old_groups = _roles(row), json.loads(row["groups_json"] or "[]")
    if info is None:
        new_roles, groups, reason = [], old_groups, "not_found"
        out["not_found"] += 1
    else:
        groups = info["groups"]
        new_roles = sorted(auth.roles_for(groups, cfg))
        reason = "no_role" if not new_roles else ""
    caps_old, caps_new = tokens.caps_of(old_roles), tokens.caps_of(new_roles)
    shrunk = not caps_old <= caps_new or any(r not in new_roles for r in old_roles)
    changed_roles = new_roles != old_roles
    changed_groups = info is not None and sorted(map(str, groups)) != sorted(map(str, old_groups))
    fields = {"roles_json": json.dumps(new_roles), "groups_json": json.dumps([str(g) for g in groups][:300])}
    if info is not None:
        fields.update(display=(info["display"] or row["username"])[:200], dn=(info["dn"] or row["dn"])[:500])
        if info["mail"]:
            fields["email"] = info["mail"][:200]
    differs = changed_roles or changed_groups or (info is not None and (fields["display"] != row["display"] or fields["dn"] != row["dn"] or (info["mail"] and fields["email"] != row["email"])))
    if not differs:
        out["unchanged"] += 1
        return
    sets = ", ".join(f"{k}=?" for k in fields)
    store.db.run(f"UPDATE users SET {sets} WHERE uid=?", (*fields.values(), row["uid"]))  # noqa: S608 - column names are constants above
    out["updated"] += 1
    detail = {"target": row["username"], "source": "ldap", "reason": reason, "roles_before": old_roles, "roles_after": new_roles}
    if changed_roles:
        out["roles_changed"] += 1
    if shrunk and old_roles:
        out["roles_shrunk"] += 1
        store.stamp_tokens("ldap", row["username"])     # JWTs without a session id cannot be intersected with the row
    if not new_roles and old_roles:
        out["denied"] += 1
        n = store.revoke_sessions([row])
        out["sessions_revoked"] += n
        live_tokens = tokens.of(ctx).list_owner("ldap", row["username"])
        stopped = sum(1 for t in live_tokens if tokens.status_of(t) == "active")
        out["tokens_stopped"] += stopped
        ctx.repo.audit(actor, "users.resync_denied", **detail, sessions_revoked=n, tokens_stopped=stopped)
    elif changed_roles or changed_groups:
        if changed_groups:
            detail.update(groups_added=_short([g for g in groups if g not in old_groups]), groups_removed=_short([g for g in old_groups if g not in groups]))
        ctx.repo.audit(actor, "users.resync_changed", **detail, shrunk=bool(shrunk and old_roles))
