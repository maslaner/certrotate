"""Owner notifications, message templates and bulk queue actions."""
from datetime import datetime, timedelta, UTC

import pytest

from app.domain import owners
from app.services import templating as T
from tests.conftest import token_for

CID = "route:payments:payments-api"


class SMTPRecorder:
    """Stand-in for smtplib.SMTP that records the messages it is asked to send."""
    sent = []

    def __init__(self, host, port):
        self.host, self.port = host, port

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def starttls(self, **k):
        pass

    def login(self, u, p):
        pass

    def send_message(self, msg):
        SMTPRecorder.sent.append(msg)


@pytest.fixture
def smtp(ctx):
    SMTPRecorder.sent = []
    ctx.notifier.smtp_factory = SMTPRecorder
    return SMTPRecorder.sent


def mail_channel(ctx, **over):
    return ctx.repo.entity_save("channel", {"name": "mail", "type": "email", "host": "mail.corp", "port": 25, "security": "none", "from": "certrotate@corp.test", "to": "ops@corp.test", "enabled": True, **over})


def enable_owner_mail(ctx, **over):
    ctx.repo.kv_set("notify_settings", {"lang": "en", "thresholds": [30, 14, 7, 1], "templates": {}, "notify_owners": True, **over})


def expiry_ctx(**over):
    return {"cluster": "Default", "cluster_id": "default", "kind": "Route", "ns": "payments", "name": "payments-api", "days": 7, "owner": "x", "serial": "AB",
            "owner_emails": ["alice@corp.test"], "owner_team": "", **over}


# ------------------------------------------------------------------ owner parsing / discovery
def test_parse_emails_sanitises():
    assert owners.parse_emails("a@corp.test, b@corp.test;c@corp.test a@CORP.test") == ["a@corp.test", "b@corp.test", "c@corp.test"]
    assert owners.parse_emails("not-an-email, <x@y.zz>, 'q'@a.bc, a@b") == []
    assert owners.parse_emails("ok@corp.test\r\nBcc: evil@corp.test") == []  # control characters invalidate the whole value
    assert owners.parse_emails("ok@corp.test\nevil@corp.test") == []
    assert owners.parse_emails("x" * 300 + "@corp.test") == []
    assert len(owners.parse_emails(",".join(f"u{i}@corp.test" for i in range(40)))) == owners.MAX_OWNERS
    assert owners.clean_team("team-pay_1") == "team-pay_1" and owners.clean_team("a\nb") == "" and owners.clean_team("<script>") == ""


def test_discovery_reads_owner_from_route_secret_and_ingress(client, admin, kube):
    kube.routes[0]["metadata"]["annotations"] = {"certrotate.io/owner": "alice@corp.test, bob@corp.test", "certrotate.io/owner-team": "payments"}
    kube.ingresses[0]["metadata"]["annotations"] = {"certrotate.io/owner": "carol@corp.test", "certrotate.io/owner-team": "shop-team"}
    kube.secrets[("shop", "ignored")]["metadata"]["labels"] = {"certrotate.io/owner-team": "label-team"}
    items = {c["id"]: c for c in client.get("/api/certificates?refresh=true", headers=admin).json()}
    r = items[CID]
    assert r["owner_emails"] == ["alice@corp.test", "bob@corp.test"] and r["owner_team"] == "payments"
    shop = items["secret:shop:shop-tls"]  # owner comes from the Ingress that uses the Secret
    assert shop["owner_emails"] == ["carol@corp.test"] and shop["owner_team"] == "shop-team"
    assert items["secret:shop:ignored"]["owner_team"] == "label-team"
    assert items["secret:openshift-ingress:custom-default"]["owner_emails"] == []
    by_mail = client.get("/api/certificates?owner=alice@corp.test", headers=admin).json()
    assert [c["id"] for c in by_mail] == [CID]
    assert [c["id"] for c in client.get("/api/certificates?owner=shop-team", headers=admin).json()] == ["secret:shop:shop-tls"]


# ------------------------------------------------------------------ owner routing in the notifier
def test_owner_mail_is_off_by_default(ctx, smtp):
    mail_channel(ctx)
    ctx.repo.entity_save("rule", {"name": "r", "enabled": True, "events": ["expiry"], "channels": [], "scope": {}})
    assert ctx.notifier.emit("expiry", expiry_ctx(), dedupe="d1") == 0
    assert smtp == []


def test_owner_mail_sent_once_per_owner_and_escaped(ctx, smtp):
    mail_channel(ctx)
    enable_owner_mail(ctx, templates={"email": {"en": {"expiry": {"subject": "Expiry {name}\r\nBcc: evil@x.zz", "body": "<b>{owner}</b> & {name}"}}}})
    c = expiry_ctx(owner_emails=["alice@corp.test", "bob@corp.test", "bad\r\nBcc: e@x.zz"], owner="<img src=x onerror=alert(1)>")
    assert ctx.notifier.emit("expiry", c, dedupe="expiry:default:x:AB:7") == 2
    assert sorted(m["To"] for m in smtp) == ["alice@corp.test", "bob@corp.test"]
    m = smtp[0]
    assert "\n" not in m["Subject"] and "Bcc" not in m.keys() and m["Subject"].startswith("Expiry payments-api")
    html_part = m.get_body(preferencelist=("html",)).get_content()
    assert "<img" not in html_part and "&lt;img" in html_part and "&lt;b&gt;" in html_part
    assert "<b>" in m.get_body(preferencelist=("plain",)).get_content()
    # same event again: nobody is mailed twice; a new owner address still gets its message
    assert ctx.notifier.emit("expiry", c, dedupe="expiry:default:x:AB:7") == 0
    assert ctx.notifier.emit("expiry", expiry_ctx(owner_emails=["alice@corp.test", "dave@corp.test"]), dedupe="expiry:default:x:AB:7") == 1
    assert smtp[-1]["To"] == "dave@corp.test"


def test_owner_mail_respects_quiet_hours_but_not_for_failures(ctx, smtp):
    mail_channel(ctx)
    enable_owner_mail(ctx)
    ctx.repo.entity_save("rule", {"name": "q", "enabled": True, "events": ["expiry", "rotation_failed"], "channels": [], "scope": {}, "quiet_hours": {"from": "00:00", "to": "23:59", "timezone": "UTC"}})
    assert ctx.notifier.emit("expiry", expiry_ctx(), dedupe="k1") == 0 and smtp == []
    assert ctx.notifier.emit("rotation_failed", expiry_ctx(request="rq-1", detail="boom")) == 1


def test_team_mapping_routes_to_channel_and_extra_mail(ctx, smtp, webhook):
    hook = ctx.repo.entity_save("channel", {"name": "hook", "type": "webhook", "url": webhook.url, "enabled": True})
    mail_channel(ctx)
    enable_owner_mail(ctx)
    ctx.repo.kv_set("team_routes", {"payments": {"channel": hook["id"], "emails": ["team@corp.test"]}})
    c = expiry_ctx(owner_emails=[], owner_team="payments")
    assert ctx.notifier.emit("expiry", c, dedupe="e1") == 2
    assert smtp[0]["To"] == "team@corp.test" and len(webhook.received) == 1
    assert ctx.notifier.emit("expiry", c, dedupe="e1") == 0 and len(webhook.received) == 1
    assert ctx.notifier.emit("approval_requested", c) == 0  # only expiry and renewal results go to owners


def test_owner_settings_api_validation(client, admin, ctx):
    ch = mail_channel(ctx)
    hook = ctx.repo.entity_save("channel", {"name": "hook", "type": "webhook", "url": "http://x", "enabled": True})
    base = {"lang": "en", "thresholds": [7]}
    ok = client.put("/api/notifications/settings", headers=admin, json={**base, "notify_owners": True, "owner_email_channel": ch["id"], "team_routes": {"payments": {"channel": hook["id"], "emails": ["t@corp.test"]}}})
    assert ok.status_code == 200 and ok.json()["notify_owners"] is True and ok.json()["team_routes"]["payments"]["emails"] == ["t@corp.test"]
    for bad in ({"team_routes": {"a b\n": {"emails": ["t@corp.test"]}}}, {"team_routes": {"t": {"emails": ["x@corp.test\r\nBcc: y@z.zz"]}}}, {"team_routes": {"t": {"channel": "nope"}}}, {"owner_email_channel": hook["id"]}):
        assert client.put("/api/notifications/settings", headers=admin, json={**base, **bad}).status_code == 422
    assert client.put("/api/notifications/settings", headers=admin, json=base).json()["notify_owners"] is False


# ------------------------------------------------------------------ templates
@pytest.mark.parametrize("bad", ["{0.__class__}", "{cert.__dict__}", "{name.__class__.__mro__}", "{name!r}", "{name:>99999}", "{unknown}", "{", "}", "{name", "{}", "{ name }", "{name[0]}", "%(name)s{x}"])
def test_template_rejects_injection_and_unknown(bad):
    with pytest.raises(T.TemplateError):
        T.check(bad, 500)


def test_template_accepts_and_renders_safely():
    assert T.check("{kind} {ns}/{name} {{literal}}", 100)
    out = T.render("{{x}} {name} {owner}", {"name": "{owner}", "owner": "o" * 2000})
    assert out.startswith("{x} {owner} ") and len(out) < 600  # values are inserted once, never re-expanded, and capped


def test_templates_api_rejects_unknown_placeholders_and_long_text(client, admin):
    def put(tpl):
        return client.put("/api/notifications/settings", headers=admin, json={"lang": "en", "thresholds": [7], "templates": tpl})
    r = put({"slack": {"en": {"expiry": {"body": "hi {0.__class__}"}}}})
    assert r.status_code == 422 and r.json()["code"] == "template.unknown_placeholder"
    assert put({"default": {"tr": {"expiry": {"body": "{cert.__dict__}"}}}}).status_code == 422
    assert put({"default": {"tr": {"expiry": {"subject": "x" * (T.SUBJECT_MAX + 1)}}}}).json()["code"] == "template.too_long"
    assert put({"default": {"tr": {"expiry": {"body": "x" * (T.BODY_MAX + 1)}}}}).json()["code"] == "template.too_long"
    assert put({"fax": {"tr": {}}}).status_code == 422
    assert put({"default": {"tr": {"nope": {"body": "x"}}}}).status_code == 200  # unknown events are ignored, not stored
    ok = put({"slack": {"en": {"expiry": {"subject": "Soon {name}", "body": "{name} in {days}d"}}}})
    assert ok.status_code == 200 and ok.json()["templates"]["slack"]["en"]["expiry"]["body"] == "{name} in {days}d"
    legacy = put({"en": {"expiry": "{name} legacy"}})
    assert legacy.json()["templates"]["default"]["en"]["expiry"]["body"] == "{name} legacy"


def test_template_preview_and_defaults(client, admin):
    d = client.get("/api/notifications/templates/defaults", headers=admin).json()
    assert "name" in d["placeholders"] and d["defaults"]["tr"]["expiry"]["body"] and d["limits"]["body"] == T.BODY_MAX
    p = client.post("/api/notifications/templates/preview", headers=admin, json={"channel_type": "email", "lang": "en", "event": "expiry", "subject": "S {name}\nX", "body": "<i>{ns}</i>"}).json()
    assert p["subject"] == "S payments-api X" and p["body"] == "<i>payments</i>" and "&lt;i&gt;" in p["html"] and "<i>" not in p["html"]
    dflt = client.post("/api/notifications/templates/preview", headers=admin, json={"channel_type": "slack", "lang": "tr", "event": "expiry"}).json()
    assert "payments-api" in dflt["body"] and dflt["html"] is None
    for body in ({"body": "{0.__class__}"}, {"subject": "{cert.__dict__}"}, {"body": "{x}"}):
        assert client.post("/api/notifications/templates/preview", headers=admin, json={"event": "expiry", **body}).status_code == 422
    assert client.post("/api/notifications/templates/preview", headers=admin, json={"event": "bogus"}).status_code == 422
    assert client.post("/api/notifications/templates/preview", headers=token_for(client.app.state.ctx.settings, "v", ["viewer"]), json={}).status_code == 403


def test_custom_template_used_per_channel_and_language(ctx, webhook):
    hook = ctx.repo.entity_save("channel", {"name": "hook", "type": "webhook", "url": webhook.url, "enabled": True})
    ctx.repo.entity_save("rule", {"name": "r", "enabled": True, "events": ["expiry"], "channels": [hook["id"]], "scope": {}, "lang": "tr"})
    ctx.repo.kv_set("notify_settings", {"lang": "en", "thresholds": [7], "templates": {"webhook": {"tr": {"expiry": {"subject": "ALARM {name}", "body": "{name}: {days} gun"}}}}})
    ctx.notifier.emit("expiry", expiry_ctx(), dedupe="t1")
    import json
    payload = json.loads(webhook.received[0][1])
    assert payload["subject"] == "ALARM payments-api" and payload["text"] == "payments-api: 7 gun"
    ctx.repo.kv_set("notify_settings", {"lang": "en", "thresholds": [7], "templates": {}})
    ctx.repo.entity_save("rule", {"lang": "en"}, ctx.repo.entity_list("rule")[0]["id"])
    ctx.notifier.emit("expiry", expiry_ctx(), dedupe="t2")
    assert "expires in 7 days" in json.loads(webhook.received[1][1])["text"]


def test_legacy_format_string_attack_in_stored_template_is_inert(ctx, webhook):
    hook = ctx.repo.entity_save("channel", {"name": "hook", "type": "webhook", "url": webhook.url, "enabled": True})
    ctx.repo.entity_save("rule", {"name": "r", "enabled": True, "events": ["expiry"], "channels": [hook["id"]], "scope": {}})
    ctx.repo.kv_set("notify_settings", {"lang": "en", "thresholds": [7], "templates": {"en": {"expiry": "{name.__class__} {0.__init__}"}}})
    ctx.notifier.emit("expiry", expiry_ctx(), dedupe="a1")
    import json
    text = json.loads(webhook.received[0][1])["text"]
    assert "class" not in text and "init" not in text


# ------------------------------------------------------------------ bulk actions
@pytest.fixture
def awaiting(ctx, client, admin, refresh):
    from app.domain import policy as P
    ctx.repo.entity_save("policy", P.normalize({"name": "needs-approval", "mode": "Manual", "issuer_id": "ca", "renew_before_days": 30, "selector": {"kinds": ["Route", "Secret"]}, "approval": {"required": True}, "key_algorithm": "RSA-2048"}))
    ids = []
    for cid, who in ((CID, "ayse"), ("secret:shop:shop-tls", "ayse"), ("secret:openshift-ingress:custom-default", "mehmet")):
        r = ctx.engine.advance(ctx.engine.create_request("default", cid, who, issuer_id="ca")["id"])
        assert r["status"] == "AwaitingApproval", (cid, r["status"])
        ids.append(r["id"])
    return ids


def test_bulk_approve_per_item_separation_of_duties(client, settings, ctx, awaiting):
    ap = token_for(settings, "mehmet", ["approver"])
    res = client.post("/api/bulk/requests/approve", headers=ap, json={"ids": awaiting + [awaiting[0], "rq-missing"], "comment": "ok"}).json()
    assert res["total"] == 4 and res["ok"] == 2 and res["failed"] == 2  # duplicates collapsed
    by = {r["id"]: r for r in res["results"]}
    assert by[awaiting[0]]["ok"] and by[awaiting[1]]["ok"]
    assert by[awaiting[2]]["ok"] is False and by[awaiting[2]]["code"] == "request.self_approval"  # mehmet requested it
    assert by["rq-missing"]["code"] == "request.not_found"
    assert ctx.repo.req_get(awaiting[0])["status"] == "Waiting" and ctx.repo.req_get(awaiting[2])["status"] == "AwaitingApproval"
    # a second pass is refused item by item, never silently repeated
    again = client.post("/api/bulk/requests/approve", headers=ap, json={"ids": awaiting[:2]}).json()
    assert again["ok"] == 0 and {r["code"] for r in again["results"]} == {"request.not_awaiting_approval"}
    log = ctx.repo.audit_read(200)
    bulk = [a for a in log if a["action"] == "bulk.approve"]
    assert len(bulk) == 6  # 4 items in the first call, 2 in the second: one audit record each, including refusals
    assert sum(1 for a in log if a["action"] == "approval.approve") == 2
    assert {a["result"] for a in bulk} == {"ok", "refused"}
    assert ctx.repo.audit_verify()["ok"]


def test_requester_cannot_self_approve_in_bulk_even_as_approver(client, settings, ctx, awaiting):
    ap = token_for(settings, "ayse", ["approver"])
    res = client.post("/api/bulk/requests/approve", headers=ap, json={"ids": awaiting[:2]}).json()
    assert res["ok"] == 0 and {r["code"] for r in res["results"]} == {"request.self_approval"}
    assert all(ctx.repo.req_get(i)["status"] == "AwaitingApproval" for i in awaiting)


def test_bulk_roles(client, settings, awaiting):
    for role, code in (("viewer", 403), ("operator", 403)):
        assert client.post("/api/bulk/requests/approve", headers=token_for(settings, "u", [role]), json={"ids": awaiting}).status_code == code
    assert client.post("/api/bulk/requests/postpone", headers=token_for(settings, "u", ["viewer"]), json={"ids": awaiting, "until": "2099-01-01T00:00:00Z", "reason": "x"}).status_code == 403
    ap = token_for(settings, "mehmet", ["approver"])
    assert client.post("/api/bulk/requests/approve", headers=ap, json={"ids": []}).json()["code"] == "bulk.empty"
    assert client.post("/api/bulk/requests/approve", headers=ap, json={"ids": [f"r{i}" for i in range(101)]}).json()["code"] == "bulk.too_many"


def test_bulk_postpone_and_cancel(client, settings, ctx, awaiting):
    op = token_for(settings, "ayse", ["operator"])
    until = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    url = "/api/bulk/requests/postpone"
    assert client.post(url, headers=op, json={"ids": awaiting, "until": "garbage", "reason": "r"}).json()["code"] == "bulk.until_invalid"
    assert client.post(url, headers=op, json={"ids": awaiting, "until": (datetime.now(UTC) - timedelta(hours=1)).isoformat(), "reason": "r"}).json()["code"] == "bulk.until_past"
    assert client.post(url, headers=op, json={"ids": awaiting, "until": until, "reason": "  "}).json()["code"] == "bulk.reason_required"
    res = client.post(url, headers=op, json={"ids": awaiting + ["rq-nope"], "until": until, "reason": "change freeze"}).json()
    assert res["ok"] == 3 and res["failed"] == 1
    assert ctx.repo.req_get(awaiting[0])["not_before"].startswith(until[:16])
    acts = [a["action"] for a in ctx.repo.audit_read(300)]
    assert acts.count("request.postpone_reason") == 3 and acts.count("request.postponed") == 3
    assert any(a.get("reason") == "change freeze" for a in ctx.repo.audit_read(300) if a["action"] == "request.postpone_reason")
    c = client.post("/api/bulk/requests/cancel", headers=op, json={"ids": awaiting[:2]}).json()
    assert c["ok"] == 2
    again = client.post("/api/bulk/requests/cancel", headers=op, json={"ids": awaiting[:1]}).json()
    assert again["failed"] == 1 and again["results"][0]["code"] == "request.not_cancellable"
