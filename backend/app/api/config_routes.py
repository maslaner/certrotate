import re

from fastapi import APIRouter, Depends, Request

from .errors import ApiError
from .. import context
from ..adapters import issuers
from ..adapters.issuers import IssuerError
from ..infra import ldap as directory
from ..services import auth
from . import deps

router = APIRouter(prefix="/api", tags=["settings"])

ISSUER_REQUIRED = {"manual": [], "adcs": ["url"], "ejbca": ["url", "certificate_profile", "end_entity_profile", "ca_name"], "vault": ["address", "role"], "acme": ["directory_url"]}
CHANNEL_REQUIRED = {"slack": ["url"], "teams": ["url"], "webhook": ["url"], "email": ["host", "to"]}


def _groups(v):
    return [x.strip() for x in (v.split(",") if isinstance(v, str) else v or []) if x and x.strip()]


@router.get("/settings/ldap")
def get_ldap(request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    cfg = ctx.ldap_cfg()
    out = ctx.repo.mask("ldap", {k: v for k, v in cfg.items() if k != "ca_file"})
    out["has_ca_pem"] = bool(cfg.get("ca_pem"))
    out.pop("ca_pem", None)
    return out


@router.put("/settings/ldap")
def put_ldap(body: dict, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    cur = ctx.repo.kv_get("ldap", None, kind="ldap") or {}
    data = {**context.LDAP_DEFAULTS, **{k: v for k, v in cur.items()}, **{k: v for k, v in body.items() if k in context.LDAP_DEFAULTS}}
    if not body.get("bind_password"):
        data["bind_password"] = cur.get("bind_password") or ctx.ldap_cfg().get("bind_password", "")
    if not body.get("ca_pem") and cur.get("ca_pem"):
        data["ca_pem"] = cur["ca_pem"]
    for g in ("admin_groups", "approver_groups", "operator_groups", "viewer_groups"):
        data[g] = _groups(data.get(g))
    if data["enabled"] and (not data["url"] or not data["user_base"]):
        raise ApiError(422, "ldap.url_required", "LDAP URL and user base are required to enable LDAP")
    if data["enabled"] and "{username}" not in data["user_filter"]:
        raise ApiError(422, "ldap.filter_invalid", "user filter must contain {username}")
    ctx.repo.kv_set("ldap", data, kind="ldap")
    ctx.repo.audit(p.username, "settings.ldap.updated", enabled=data["enabled"], url=data["url"])
    return get_ldap(request, p)


@router.post("/settings/ldap/test")
def test_ldap(body: dict, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    stored = ctx.ldap_cfg()
    cfg = {**stored, **{k: v for k, v in body.items() if k in context.LDAP_DEFAULTS}}
    if not body.get("bind_password"):
        cfg["bind_password"] = stored.get("bind_password", "")
    if not body.get("ca_pem"):
        cfg["ca_pem"] = stored.get("ca_pem", "")
    cfg["ca_file"] = ctx._ldap_ca(cfg)
    for g in ("admin_groups", "approver_groups", "operator_groups", "viewer_groups"):
        cfg[g] = _groups(cfg.get(g))
    steps = []
    try:
        ok = directory.probe(cfg, ctx.ldap_factory)
        steps.append({"step": "bind", "ok": True})
        mode = directory.transport(cfg)
        steps.append({"step": "transport", "ok": True, "detail": mode + ("" if mode != "plain" else " (unencrypted: the bind password travels in clear text)") + ("" if cfg.get("verify", True) or mode == "plain" else " (certificate NOT verified)")})
        steps.append({"step": "user_base", "ok": ok})
    except Exception as e:
        return {"ok": False, "steps": [{"step": "bind", "ok": False, "detail": str(e)[:300]}]}
    if body.get("test_username"):
        try:
            pr = auth.ldap_login(cfg, body["test_username"], body.get("test_password", ""), ctx.ldap_factory)
            steps.append({"step": "user", "ok": True, "detail": f"roles: {', '.join(pr.roles)}; groups: {len(pr.groups)}"})
        except auth.AuthError as e:
            steps.append({"step": "user", "ok": False, "detail": str(e)})
    return {"ok": all(s["ok"] for s in steps), "steps": steps}


def _cluster_input(body):
    mode = body.get("mode", "token")
    if mode not in ("token", "kubeconfig", "incluster"):
        raise ApiError(422, "cluster.mode_invalid", "mode must be token, kubeconfig or incluster")
    if mode == "token" and not str(body.get("api_server", "")).startswith("https://"):
        raise ApiError(422, "cluster.url_https", "API server URL must start with https://")
    return {k: body.get(k, "") for k in ("name", "mode", "api_server", "token", "ca_pem", "kubeconfig_text", "context", "scope_label")}


def _check_kubeconfig(data):
    if data["mode"] == "kubeconfig" and data.get("kubeconfig_text"):
        from ..infra.kube import KubeError, validate_kubeconfig
        try:
            validate_kubeconfig(data["kubeconfig_text"])
        except KubeError as e:
            raise ApiError(422, "cluster.kubeconfig_invalid", str(e))


@router.get("/settings/clusters")
def list_clusters(request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    stored = {c["id"]: ctx.repo.mask("cluster", c) for c in ctx.repo.entity_list("cluster")}
    return [{**d, **{k: v for k, v in stored.get(d["id"], {}).items() if k not in d}, "editable": d["id"] in stored} for d in ctx.manager.describe()]


@router.post("/settings/clusters")
def add_cluster(body: dict, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    data = _cluster_input(body)
    if data["mode"] == "token" and not data["token"]:
        raise ApiError(422, "cluster.token_required", "token is required")
    if data["mode"] == "kubeconfig" and not data["kubeconfig_text"]:
        raise ApiError(422, "cluster.kubeconfig_required", "kubeconfig content is required")
    if not data["name"].strip():
        raise ApiError(422, "common.name_required", "name is required")
    _check_kubeconfig(data)
    entry = ctx.repo.entity_save("cluster", data)
    ctx.manager.reload()
    ctx.repo.audit(p.username, "settings.cluster.added", entry["id"], name=entry["name"], mode=entry["mode"])
    return ctx.repo.mask("cluster", entry)


@router.put("/settings/clusters/{cid}")
def update_cluster(cid: str, body: dict, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    if not ctx.repo.entity_get("cluster", cid):
        raise ApiError(404, "cluster.not_found", "cluster not found")
    data = _cluster_input(body)
    _check_kubeconfig(data)
    entry = ctx.repo.entity_save("cluster", data, cid)
    ctx.manager.reload()
    ctx.repo.audit(p.username, "settings.cluster.updated", cid)
    return ctx.repo.mask("cluster", entry)


@router.delete("/settings/clusters/{cid}")
def delete_cluster(cid: str, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    if not ctx.repo.entity_delete("cluster", cid):
        raise ApiError(404, "cluster.not_found", "cluster not found")
    ctx.manager.reload()
    ctx.repo.audit(p.username, "settings.cluster.deleted", cid)
    return {"deleted": cid}


def _probe(ctx, spec=None, kube=None):
    try:
        kb = kube or ctx.manager.kube_factory(spec)
        return {"ok": True, "server": kb.server(), **kb.ping()}
    except Exception as e:
        return {"ok": False, "error": str(e)[:400]}


@router.post("/settings/clusters/test")
def test_cluster_inline(body: dict, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    data = _cluster_input(body)
    _check_kubeconfig(data)
    data["id"] = "probe"
    return _probe(ctx, ctx.manager.spec_for(data))


@router.post("/settings/clusters/{cid}/test")
def test_cluster(cid: str, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    c = ctx.manager.get(cid)
    if not c:
        raise ApiError(404, "cluster.not_found", "cluster not found")
    return {"ok": False, "error": c.error} if c.kube is None else _probe(ctx, None, c.kube)


def _issuer_data(body):
    t = body.get("type")
    if t not in issuers.REGISTRY:
        raise ApiError(422, "issuer.type_invalid", f"type must be one of {', '.join(issuers.REGISTRY)}", types=', '.join(issuers.REGISTRY))
    missing = [f for f in ISSUER_REQUIRED[t] if not body.get(f)]
    if missing:
        raise ApiError(422, "common.missing_fields", f"missing fields: {', '.join(missing)}", fields=', '.join(missing))
    if body.get("verify_tls") is False:
        raise ApiError(422, "issuer.tls_required", "TLS verification cannot be disabled")
    return {k: v for k, v in body.items() if k not in ("has_password", "has_token", "has_secret_id", "has_client_key_pem", "has_account_key_pem", "has_api_key")}


@router.get("/issuers")
def list_issuers(request: Request, p=Depends(deps.read)):
    ctx = deps.ctx_of(request)
    items = [ctx.repo.mask("issuer", i) for i in ctx.repo.entity_list("issuer")]
    return items if p.can("admin") else [{k: i[k] for k in ("id", "name", "type") if k in i} for i in items]


@router.post("/issuers")
def create_issuer(body: dict, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    data = _issuer_data(body)
    if not data.get("name"):
        raise ApiError(422, "common.name_required", "name is required")
    saved = ctx.repo.entity_save("issuer", data)
    ctx.repo.audit(p.username, "issuer.created", cert=saved["id"], type=saved["type"])
    return ctx.repo.mask("issuer", saved)


@router.put("/issuers/{iid}")
def update_issuer(iid: str, body: dict, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    if not ctx.repo.entity_get("issuer", iid):
        raise ApiError(404, "issuer.not_found", "issuer not found")
    saved = ctx.repo.entity_save("issuer", _issuer_data({**ctx.repo.entity_get("issuer", iid), **body}), iid)
    ctx.repo.audit(p.username, "issuer.updated", cert=iid)
    return ctx.repo.mask("issuer", saved)


@router.delete("/issuers/{iid}")
def delete_issuer(iid: str, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    if iid == "manual":
        raise ApiError(409, "issuer.manual_protected", "the manual issuer cannot be removed")
    if any(pol.get("issuer_id") == iid for pol in ctx.repo.entity_list("policy")):
        raise ApiError(409, "issuer.in_use", "the issuer is used by a policy")
    if not ctx.repo.entity_delete("issuer", iid):
        raise ApiError(404, "issuer.not_found", "issuer not found")
    ctx.repo.audit(p.username, "issuer.deleted", cert=iid)
    return {"deleted": iid}


@router.post("/issuers/test")
def test_issuer(body: dict, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    if body.get("id") and ctx.repo.entity_get("issuer", body["id"]):
        body = {**ctx.repo.entity_get("issuer", body["id"]), **{k: v for k, v in body.items() if v}}
    data = _issuer_data(body)
    try:
        adapter = issuers.build(data, issuers.Context(ctx.repo, ctx.settings.data_dir, ctx.engine.http))
        return adapter.ping()
    except (IssuerError, KeyError) as e:
        return {"ok": False, "error": str(e)[:300]}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:300]}"}


def _channel_data(body):
    t = body.get("type")
    if t not in CHANNEL_REQUIRED:
        raise ApiError(422, "channel.type_invalid", "type must be slack, teams, webhook or email")
    missing = [f for f in CHANNEL_REQUIRED[t] if not body.get(f)]
    if missing:
        raise ApiError(422, "common.missing_fields", f"missing fields: {', '.join(missing)}", fields=', '.join(missing))
    if t in ("slack", "teams") and not str(body["url"]).startswith("https://"):
        raise ApiError(422, "channel.webhook_https", "the webhook URL must use https")
    if t == "webhook" and not re.match(r"^https?://", str(body["url"])):
        raise ApiError(422, "channel.webhook_scheme", "the webhook URL must start with http:// or https://")
    return {k: v for k, v in body.items() if not k.startswith("has_")}


@router.get("/notifications/channels")
def list_channels(request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    return [ctx.repo.mask("channel", c) for c in ctx.repo.entity_list("channel")]


@router.post("/notifications/channels")
def create_channel(body: dict, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    data = _channel_data(body)
    if not data.get("name"):
        raise ApiError(422, "common.name_required", "name is required")
    saved = ctx.repo.entity_save("channel", {"enabled": True, **data})
    ctx.repo.audit(p.username, "notification.channel.created", cert=saved["id"], type=saved["type"])
    return ctx.repo.mask("channel", saved)


@router.put("/notifications/channels/{chid}")
def update_channel(chid: str, body: dict, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    cur = ctx.repo.entity_get("channel", chid)
    if not cur:
        raise ApiError(404, "channel.not_found", "channel not found")
    saved = ctx.repo.entity_save("channel", _channel_data({**cur, **{k: v for k, v in body.items() if v not in (None, "")}}), chid)
    return ctx.repo.mask("channel", saved)


@router.delete("/notifications/channels/{chid}")
def delete_channel(chid: str, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    if not ctx.repo.entity_delete("channel", chid):
        raise ApiError(404, "channel.not_found", "channel not found")
    for r in ctx.repo.entity_list("rule"):
        if chid in r.get("channels", []):
            ctx.repo.entity_save("rule", {"channels": [c for c in r["channels"] if c != chid]}, r["id"])
    return {"deleted": chid}


@router.post("/notifications/channels/test")
def test_channel(body: dict, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    if body.get("id") and ctx.repo.entity_get("channel", body["id"]):
        body = {**ctx.repo.entity_get("channel", body["id"]), **{k: v for k, v in body.items() if v}}
    data = _channel_data(body)
    try:
        ctx.notifier.test_channel(data, body.get("lang", "tr"))
        ctx.repo.notif_log("test", data.get("name", "test"), data["type"], "test", "sent")
        return {"ok": True}
    except Exception as e:
        ctx.repo.notif_log("test", data.get("name", "test"), data["type"], "test", "failed", str(e))
        return {"ok": False, "error": str(e)[:300]}


@router.get("/notifications/rules")
def list_rules(request: Request, p=Depends(deps.admin)):
    return deps.ctx_of(request).repo.entity_list("rule")


def _rule_data(body):
    from ..services.notifier import EVENTS
    events = [e for e in body.get("events", []) if e in EVENTS]
    if not events:
        raise ApiError(422, "rule.events_required", "select at least one event")
    return {"name": body.get("name") or "rule", "enabled": bool(body.get("enabled", True)), "events": events, "channels": body.get("channels", []), "scope": body.get("scope") or {},
            "quiet_hours": body.get("quiet_hours") or None, "lang": body.get("lang") or ""}


@router.post("/notifications/rules")
def create_rule(body: dict, request: Request, p=Depends(deps.admin)):
    return deps.ctx_of(request).repo.entity_save("rule", _rule_data(body))


@router.put("/notifications/rules/{rid}")
def update_rule(rid: str, body: dict, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    if not ctx.repo.entity_get("rule", rid):
        raise ApiError(404, "rule.not_found", "rule not found")
    return ctx.repo.entity_save("rule", _rule_data(body), rid)


@router.delete("/notifications/rules/{rid}")
def delete_rule(rid: str, request: Request, p=Depends(deps.admin)):
    if not deps.ctx_of(request).repo.entity_delete("rule", rid):
        raise ApiError(404, "rule.not_found", "rule not found")
    return {"deleted": rid}


@router.get("/notifications/settings")
def get_notify_settings(request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    return {**ctx.notifier.settings(), "owner_routes": ctx.repo.kv_get("owner_routes", {}) or {}, "team_routes": ctx.repo.kv_get("team_routes", {}) or {}}


def _team_routes(raw, channel_ids):
    from ..domain import owners
    if not isinstance(raw, dict) or len(raw) > 200:
        raise ApiError(422, "settings.team_routes_invalid", "team_routes must be an object")
    out = {}
    for team, v in raw.items():
        if not owners.clean_team(team) or owners.clean_team(team) != team:
            raise ApiError(422, "settings.team_invalid", f"invalid team name: {str(team)[:40]}", team=str(team)[:40])
        v = v if isinstance(v, dict) else {}
        emails = [e for e in (v.get("emails") or []) if isinstance(e, str)]
        bad = [e for e in emails if not owners.valid_email(e)]
        if bad:
            raise ApiError(422, "settings.email_invalid", f"invalid e-mail address: {bad[0][:60]}", email=bad[0][:60])
        ch = v.get("channel") or ""
        if ch and ch not in channel_ids:
            raise ApiError(422, "settings.channel_unknown", "unknown channel", channel=str(ch)[:40])
        if ch or emails:
            out[team] = {"channel": ch, "emails": emails[:owners.MAX_OWNERS]}
    return out


@router.put("/notifications/settings")
def put_notify_settings(body: dict, request: Request, p=Depends(deps.admin)):
    from ..services import templating
    ctx = deps.ctx_of(request)
    lang = body.get("lang", "tr")
    if lang not in ("tr", "en"):
        raise ApiError(422, "settings.lang_invalid", "lang must be tr or en")
    if body.get("owner_lang") not in (None, "", "tr", "en"):
        raise ApiError(422, "settings.lang_invalid", "lang must be tr or en")
    th = sorted({int(x) for x in body.get("thresholds", [30, 14, 7, 1]) if 0 < int(x) <= 365}, reverse=True)
    try:
        tpl = templating.validate(body.get("templates"))
    except templating.TemplateError as e:
        raise ApiError(422, e.code, str(e), **{k: str(v) for k, v in e.params.items()})
    channels = {c["id"]: c for c in ctx.repo.entity_list("channel")}
    oc = body.get("owner_email_channel") or ""
    if oc and (oc not in channels or channels[oc]["type"] != "email"):
        raise ApiError(422, "settings.owner_channel_invalid", "the owner e-mail channel must be an existing e-mail channel")
    teams = _team_routes(body.get("team_routes") or {}, set(channels)) if "team_routes" in body else ctx.repo.kv_get("team_routes", {}) or {}
    ctx.repo.kv_set("notify_settings", {"lang": lang, "thresholds": th, "templates": tpl, "notify_owners": bool(body.get("notify_owners", False)),
                                        "owner_lang": body.get("owner_lang") or "", "owner_email_channel": oc})
    ctx.repo.kv_set("owner_routes", body.get("owner_routes") or {})
    ctx.repo.kv_set("team_routes", teams)
    ctx.repo.audit(p.username, "notification.settings.updated", notify_owners=bool(body.get("notify_owners", False)))
    return get_notify_settings(request, p)


@router.get("/notifications/templates/defaults")
def template_defaults(p=Depends(deps.admin)):
    from ..services import templating as T
    return {"placeholders": list(T.PLACEHOLDERS), "events": list(T.EVENTS), "channel_types": list(T.CHANNEL_TYPES), "limits": {"subject": T.SUBJECT_MAX, "body": T.BODY_MAX},
            "defaults": {lang: {ev: {"subject": T.SUBJECT[lang][ev], "body": T.BODY[lang][ev]} for ev in T.EVENTS} for lang in T.LANGS}, "sample": T.SAMPLE}


@router.post("/notifications/templates/preview")
def template_preview(body: dict, p=Depends(deps.admin)):
    """Validate and render a template with sample data. Nothing is stored or sent."""
    from ..services import templating as T
    ch, lang, ev = body.get("channel_type", "default"), body.get("lang", "tr"), body.get("event", "expiry")
    if ch not in T.CHANNEL_TYPES or lang not in T.LANGS or ev not in T.EVENTS:
        raise ApiError(422, "template.bad_target", "unknown channel type, language or event")
    subj = body.get("subject") or T.SUBJECT[lang][ev]
    text = body.get("body") or T.BODY[lang][ev]
    try:
        T.check(subj, T.SUBJECT_MAX)
        T.check(text, T.BODY_MAX)
    except T.TemplateError as e:
        raise ApiError(422, e.code, str(e), **{k: str(v) for k, v in e.params.items()})
    vals = {**T.SAMPLE, "event": ev}
    rs, rb = T.one_line(T.render(subj, vals)), T.render(text, vals)
    return {"subject": rs, "body": rb, "html": T.html_part(rb, T.SAMPLE["link"]) if ch == "email" else None}


@router.get("/notifications/history")
def history(request: Request, limit: int = 200, p=Depends(deps.admin)):
    return deps.ctx_of(request).repo.notif_history(min(limit, 1000))


@router.post("/notifications/scan")
def scan(request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    return {"sent": ctx.notifier.scan_expiry(ctx.manager)}


@router.get("/settings/audit-export")
def get_export(request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    cfg = ctx.repo.kv_get("audit_export", {}, kind="audit_export") or {}
    return {**ctx.repo.mask("audit_export", cfg), "status": ctx.exporter.status()}


@router.put("/settings/audit-export")
def put_export(body: dict, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    cur = ctx.repo.kv_get("audit_export", {}, kind="audit_export") or {}
    data = {**cur, **{k: v for k, v in body.items() if not k.startswith("has_") and k != "status"}}
    for k in ("access_key", "secret_key", "webhook_url"):
        if not body.get(k):
            data[k] = cur.get(k, "")
    if data.get("syslog_enabled") and not data.get("syslog_host"):
        raise ApiError(422, "export.syslog_host_required", "syslog host is required")
    if data.get("s3_enabled") and not data.get("s3_bucket"):
        raise ApiError(422, "export.s3_bucket_required", "S3 bucket is required")
    if data.get("webhook_enabled") and not data.get("webhook_url"):
        raise ApiError(422, "export.webhook_required", "webhook URL is required")
    ctx.repo.kv_set("audit_export", data, kind="audit_export")
    ctx.repo.audit(p.username, "settings.audit_export.updated")
    return get_export(request, p)


@router.post("/settings/audit-export/test")
def test_export(body: dict, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    cur = ctx.repo.kv_get("audit_export", {}, kind="audit_export") or {}
    cfg = {**cur, **{k: v for k, v in body.items() if v not in (None, "")}}
    return ctx.exporter.test(cfg)


@router.post("/settings/audit-export/run")
def run_export(request: Request, p=Depends(deps.admin)):
    return deps.ctx_of(request).exporter.export_pending()


@router.get("/settings/report-schedule")
def get_report_schedule(request: Request, p=Depends(deps.admin)):
    return deps.ctx_of(request).repo.kv_get("report_schedule", {"enabled": False, "recipients": "", "channel_id": "", "day_of_month": 1, "hour": 7, "lang": "tr"})


@router.put("/settings/report-schedule")
def put_report_schedule(body: dict, request: Request, p=Depends(deps.admin)):
    ctx = deps.ctx_of(request)
    data = {"enabled": bool(body.get("enabled")), "recipients": body.get("recipients", ""), "channel_id": body.get("channel_id", ""), "day_of_month": max(1, min(28, int(body.get("day_of_month", 1)))),
            "hour": max(0, min(23, int(body.get("hour", 7)))), "lang": body.get("lang", "tr")}
    if data["enabled"] and (not data["channel_id"] or not data["recipients"]):
        raise ApiError(422, "digest.email_required", "an email channel and recipients are required")
    ctx.repo.kv_set("report_schedule", data)
    return data


@router.get("/system")
def system(request: Request, p=Depends(deps.read)):
    import time
    ctx = deps.ctx_of(request)
    return {"version": request.app.version, "uptime_seconds": int(time.time() - ctx.started_at), "database": ctx.repo.db.dialect, "replicas_supported": ctx.repo.db.shared, "auth_mode": ctx.auth_mode(),
            "secret_storage": "encrypted", "clusters": len(ctx.manager.items)}
