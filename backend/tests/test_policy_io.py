"""Policy export / import: round trip, dry-run diff, conflicts by name, validation, permissions, audit."""
import json

import yaml

from tests.conftest import token_for

WINDOW = {"enabled": True, "cron": "0 2 * * 6", "duration_minutes": 120, "timezone": "Europe/Istanbul", "freeze": [{"from": "2026-12-20T00:00:00+00:00", "to": "2027-01-03T00:00:00+00:00"}]}


def mk(ctx, name, **kw):
    body = {"name": name, "mode": "Auto", "issuer_id": "ca", "priority": 150, "renew_before_days": 21, "selector": {"namespaces": ["pay*"], "kinds": ["Route"]},
            "window": WINDOW, "approval": {"required": True, "min_approvals": 2, "expires_hours": 24}, "description": "Türkçe açıklama: ğüşiöç", **kw}
    from app.domain import policy as P
    return ctx.repo.entity_save("policy", P.normalize(body))


def stripped(p):
    return {k: v for k, v in p.items() if k not in ("id",)}


def test_round_trip_yaml_and_json(client, admin, ctx):
    a, b = mk(ctx, "Prod payments"), mk(ctx, "Dev shop", mode="Manual", issuer_id="", priority=10)
    original = {p["name"]: stripped(p) for p in client.get("/api/policies", headers=admin).json() if p["name"] in ("Prod payments", "Dev shop")}
    for fmt in ("yaml", "json"):
        r = client.get("/api/policies/export", params={"format": fmt}, headers=admin)
        assert r.status_code == 200 and f"certrotate-policies.{fmt}" in r.headers["content-disposition"]
        text = r.text
        doc = yaml.safe_load(text)
        assert doc["format"] == "certrotate-policies" and doc["version"] == 1
        assert {p["name"] for p in doc["policies"]} == {"Prod payments", "Dev shop"}
        prod = next(p for p in doc["policies"] if p["name"] == "Prod payments")
        assert prod["issuer"] == {"name": "Fake CA", "type": "fake"} and "issuer_id" not in prod and "id" not in prod
        assert doc["issuers"] == [{"name": "Fake CA", "type": "fake"}]
        assert "ğüşiöç" in text or fmt == "json" and "ğüşiöç" in text  # unicode survives
        # wipe and re-import: identical policies come back
        for p in (a, b):
            assert client.delete(f"/api/policies/{p['id']}", headers=admin).status_code == 200
        dry = client.post("/api/policies/import", json={"content": text, "dry_run": True}, headers=admin).json()
        assert dry["dry_run"] and not dry["applied"] and dry["summary"]["create"] == 2
        assert client.get("/api/policies", headers=admin).json() == []
        done = client.post("/api/policies/import", json={"content": text, "dry_run": False}, headers=admin).json()
        assert done["applied"] and done["summary"]["create"] == 2
        back = {p["name"]: stripped(p) for p in client.get("/api/policies", headers=admin).json()}
        for name, pol in original.items():
            for k in ("covered", "window_open", "next_windows", "last_request"):
                pol.pop(k, None); back[name].pop(k, None)
            assert back[name] == pol, (fmt, name)
        a, b = [next(p for p in ctx.repo.entity_list("policy") if p["name"] == n) for n in ("Prod payments", "Dev shop")]


def test_export_selected_and_no_secrets(client, admin, ctx):
    ctx.repo.entity_save("issuer", {"id": "acme", "name": "ACME", "type": "acme", "directory_url": "https://x", "account_key": "SUPER-SECRET-KEY", "eab_hmac": "HMAC-SECRET"})
    a = mk(ctx, "one", issuer_id="acme")
    mk(ctx, "two")
    r = client.get("/api/policies/export", params={"ids": a["id"]}, headers=admin)
    doc = yaml.safe_load(r.text)
    assert [p["name"] for p in doc["policies"]] == ["one"] and doc["issuers"] == [{"name": "ACME", "type": "acme"}]
    everything = client.get("/api/policies/export", params={"format": "json"}, headers=admin).text
    assert "SUPER-SECRET-KEY" not in everything and "HMAC-SECRET" not in everything and "\"id\"" not in everything
    assert client.get("/api/policies/export", params={"ids": "nope"}, headers=admin).status_code == 404
    assert client.get("/api/policies/export", params={"format": "xml"}, headers=admin).status_code == 422
    assert client.get("/api/policies/export").status_code == 401
    assert [x for x in ctx.repo.audit_read(20) if x["action"] == "policy.exported"]


def _doc(*policies):
    return json.dumps({"format": "certrotate-policies", "version": 1, "policies": list(policies)})


def pdoc(name, **kw):
    return {"name": name, "mode": "Manual", "issuer": None, **kw}


def imp(client, admin, content, **kw):
    return client.post("/api/policies/import", json={"content": content, **kw}, headers=admin)


def test_conflict_modes_and_diff_preview(client, admin, ctx):
    mk(ctx, "same-name", renew_before_days=21)
    doc = _doc(pdoc("same-name", renew_before_days=45, priority=7, window={"enabled": False}), pdoc("brand-new"))
    skip = imp(client, admin, doc).json()
    assert [r["action"] for r in skip["results"]] == ["skip", "create"]
    upd = imp(client, admin, doc, on_conflict="update").json()
    assert [r["action"] for r in upd["results"]] == ["update", "create"]
    fields = {d["field"]: d for d in upd["results"][0]["diff"]}
    assert fields["renew_before_days"] == {"field": "renew_before_days", "from": 21, "to": 45} and fields["priority"]["to"] == 7 and "window.enabled" in fields
    # dry run wrote nothing
    assert {p["name"] for p in ctx.repo.entity_list("policy")} == {"same-name"}
    ren = imp(client, admin, doc, on_conflict="rename", dry_run=False).json()
    assert [r["name"] for r in ren["results"]] == ["same-name (imported)", "brand-new"]
    assert {p["name"] for p in ctx.repo.entity_list("policy")} == {"same-name", "same-name (imported)", "brand-new"}
    # update applies in place (same id) and an identical re-import is 'unchanged'
    before = next(p for p in ctx.repo.entity_list("policy") if p["name"] == "same-name")["id"]
    r = imp(client, admin, doc, on_conflict="update", dry_run=False).json()
    assert r["summary"]["update"] == 1 and r["summary"]["unchanged"] == 1
    after = next(p for p in ctx.repo.entity_list("policy") if p["name"] == "same-name")
    assert after["id"] == before and after["renew_before_days"] == 45
    assert imp(client, admin, doc, on_conflict="update").json()["summary"]["unchanged"] == 2
    assert imp(client, admin, doc, on_conflict="bogus").status_code == 422


def test_validation_blocks_everything(client, admin, ctx):
    bad = _doc(pdoc("ok-one"), pdoc("bad-mode", mode="Sometimes"), pdoc("auto-no-issuer", mode="Auto"), pdoc("ok-one"),
               pdoc("bad-cron", window={"enabled": True, "cron": "not a cron"}), pdoc("bad-type", selector={"namespaces": "payments"}), {"nope": 1})
    dry = imp(client, admin, bad).json()
    acts = [r["action"] for r in dry["results"]]
    assert acts == ["create", "invalid", "invalid", "invalid", "invalid", "invalid", "invalid"]
    assert any("twice" in e for e in dry["results"][3]["errors"]) and any("issuer is required" in e for e in dry["results"][2]["errors"])
    r = imp(client, admin, bad, dry_run=False)
    assert r.status_code == 422 and r.json()["code"] == "policy.import_has_errors"
    assert ctx.repo.entity_list("policy") == []  # all or nothing


def test_issuer_resolution_and_warnings(client, admin, ctx):
    doc = _doc(pdoc("by-name", mode="Auto", issuer={"name": "Fake CA", "type": "fake"}), pdoc("wrong-type", mode="Auto", issuer={"name": "Fake CA", "type": "acme"}),
               pdoc("manual-missing", issuer={"name": "Gone CA", "type": "acme"}), pdoc("auto-missing", mode="Auto", issuer={"name": "Gone CA"}),
               pdoc("odd", selector={"clusters": ["nonexistent"]}, bonus_field=1))
    res = imp(client, admin, doc).json()["results"]
    assert [r["action"] for r in res] == ["create", "create", "create", "invalid", "create"]
    assert res[0]["policy"]["issuer_id"] == "ca"
    assert res[1]["warnings"][0]["code"] == "policy.import_issuer_type"
    assert res[2]["warnings"][0]["code"] == "policy.import_issuer_missing" and res[2]["policy"]["issuer_id"] == ""
    codes = {w["code"] for w in res[4]["warnings"]}
    assert codes == {"policy.import_cluster_unknown", "policy.import_unknown_field"}


def test_bad_files(client, admin):
    assert imp(client, admin, "").status_code == 422
    r = imp(client, admin, "{not json"); assert r.status_code == 422 and r.json()["code"] == "policy.import_parse"
    r = imp(client, admin, "a: [unclosed"); assert r.json()["code"] == "policy.import_parse"
    r = imp(client, admin, json.dumps({"policies": []})); assert r.json()["code"] == "policy.import_format"
    r = imp(client, admin, json.dumps({"format": "certrotate-policies", "version": 9, "policies": [{}]})); assert r.json()["code"] == "policy.import_version"
    r = imp(client, admin, json.dumps({"format": "certrotate-policies", "version": 1, "policies": []})); assert r.json()["code"] == "policy.import_empty"
    r = imp(client, admin, "x" * 1_100_000); assert r.json()["code"] == "policy.import_too_large"
    # YAML cannot construct arbitrary objects
    r = imp(client, admin, "format: certrotate-policies\nversion: 1\npolicies:\n  - !!python/object/apply:os.system ['true']\n")
    assert r.status_code == 422 and r.json()["code"] == "policy.import_parse"
    # a billion-laughs style alias chain is rejected by shape checks rather than expanded
    bomb = "a: &a [x,x,x,x,x,x,x,x,x,x]\nb: &b [*a,*a,*a,*a,*a,*a,*a,*a,*a,*a]\nformat: certrotate-policies\nversion: 1\npolicies:\n  - {name: p, mode: Manual, selector: {namespaces: *b}}\n"
    res = imp(client, admin, bomb).json()["results"]
    assert res[0]["action"] == "invalid"


def test_yaml_input_with_bom_and_unicode(client, admin):
    text = "﻿format: certrotate-policies\nversion: 1\npolicies:\n  - name: Üretim ağ geçidi\n    mode: Manual\n    description: 'şğıİ öç'\n"
    r = imp(client, admin, text, dry_run=False).json()
    assert r["summary"]["create"] == 1 and r["results"][0]["name"] == "Üretim ağ geçidi"


def test_admin_only_and_audited(client, admin, ctx, settings):
    doc = _doc(pdoc("audited"))
    for role in ("viewer", "operator", "approver"):
        h = token_for(settings, "u-" + role, [role])
        assert client.post("/api/policies/import", json={"content": doc, "dry_run": False}, headers=h).status_code == 403
    assert client.post("/api/policies/import", json={"content": doc}).status_code == 401
    assert ctx.repo.entity_list("policy") == []
    # omitted dry_run means dry run
    assert imp(client, admin, doc).json()["dry_run"] is True and ctx.repo.entity_list("policy") == []
    imp(client, admin, doc, dry_run=False)
    actions = [a["action"] for a in ctx.repo.audit_read(30)]
    assert "policy.imported" in actions and "policy.import" in actions
    # a viewer may export (read access to policies) but it is recorded
    v = token_for(settings, "vi", ["viewer"])
    assert client.get("/api/policies/export", headers=v).status_code == 200
