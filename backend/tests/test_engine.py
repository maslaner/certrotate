from datetime import UTC, datetime, timedelta

import pytest

from app.domain import certs
from app.services.engine import EngineError
from tests.conftest import CA_CERT, CA_KEY, STABLE, old_cert, sign

ROUTE = "payments-api"
CID = "route:payments:payments-api"


def policy(ctx, **over):
    base = {"name": "prod", "mode": "Auto", "issuer_id": "ca", "renew_before_days": 30, "selector": {"kinds": ["Route", "Secret"]}, "key_algorithm": "RSA-2048"}
    base.update(over)
    from app.domain import policy as P
    return ctx.repo.entity_save("policy", P.normalize(base))


def route_cert(kube):
    return certs.load_chain(kube.get_route("payments", ROUTE)["spec"]["tls"]["certificate"])[0]


def test_manual_flow_with_import_then_apply(ctx, kube, refresh):
    old_serial = route_cert(kube).serial_number
    req = ctx.engine.create_request("default", CID, "ayse", issuer_id="manual")
    req = ctx.engine.advance(req["id"])
    assert req["status"] == "PendingCA" and "BEGIN CERTIFICATE REQUEST" in req["csr"]
    leaf = sign(req["csr"], CA_KEY, CA_CERT)
    req = ctx.engine.import_certificate(req["id"], "ayse", certs.pem(leaf), certs.pem(CA_CERT))
    assert req["status"] == "Waiting" and req["approval"]["state"] == "not_required"
    assert route_cert(kube).serial_number == old_serial
    req = ctx.engine.start_apply(req["id"], "ayse")
    assert req["status"] == "Active" and req["verified"] is True
    assert route_cert(kube).serial_number == leaf.serial_number
    assert ctx.repo.state_get("default", CID)["lastRotation"]["new_serial"] == req["new_serial"]
    assert ("certrotate-system", "certrotate-pending-" + req["id"]) not in kube.secrets
    assert ctx.repo.audit_verify()["ok"] is True
    assert any(e[2] == "RotationSucceeded" for e in kube.events)


def test_import_rejects_wrong_key_and_sans_without_killing_request(ctx, kube, refresh):
    req = ctx.engine.advance(ctx.engine.create_request("default", CID, "ayse", issuer_id="manual")["id"])
    other, _ = certs.make_self_signed("api.payments.apps.test", ["evil.test"], 365)
    with pytest.raises(EngineError) as e:
        ctx.engine.import_certificate(req["id"], "ayse", certs.pem(other))
    assert e.value.code == 422 and "SAN mismatch" in str(e.value) and "private key" in str(e.value)
    assert ctx.repo.req_get(req["id"])["status"] == "PendingCA"
    leaf = sign(req["csr"], CA_KEY, CA_CERT)
    assert ctx.engine.import_certificate(req["id"], "ayse", certs.pem(leaf), certs.pem(CA_CERT))["status"] == "Waiting"


def test_only_one_open_request_per_certificate(ctx, refresh):
    ctx.engine.create_request("default", CID, "a", issuer_id="manual")
    with pytest.raises(EngineError) as e:
        ctx.engine.create_request("default", CID, "b", issuer_id="manual")
    assert e.value.code == 409


def test_guards_ignored_and_readonly(ctx, refresh):
    with pytest.raises(EngineError):
        ctx.engine.create_request("default", "secret:shop:ignored", "a", issuer_id="manual")
    with pytest.raises(EngineError) as e:
        ctx.engine.create_request("default", "route:nope:nope", "a", issuer_id="manual")
    assert e.value.code == 404


def test_auto_policy_rotates_when_window_open(ctx, kube, refresh):
    policy(ctx)
    old = route_cert(kube).serial_number
    assert ctx.engine.auto_create() == 2
    for r in ctx.repo.req_list(statuses=["Requested"]):
        ctx.engine.advance(r["id"])
    done = {r["cid"]: r for r in ctx.repo.req_list()}
    assert done[CID]["status"] == "Active" and done[CID]["source"] == "policy"
    assert route_cert(kube).serial_number != old
    assert done["secret:openshift-ingress:custom-default"]["status"] == "AwaitingApproval"
    assert ctx.engine.auto_create() == 0


def test_closed_window_waits_then_override(ctx, kube, refresh):
    policy(ctx, window={"enabled": True, "cron": "0 0 1 1 *", "duration_minutes": 5, "timezone": "UTC"})
    ctx.engine.auto_create()
    rid = ctx.repo.req_list(cid=CID)[0]["id"]
    req = ctx.engine.advance(rid)
    assert req["status"] == "Waiting" and req["scheduled_for"]
    req = ctx.engine.start_apply(rid, "admin", override_window=True)
    assert req["status"] == "Active"


def test_manual_mode_policy_does_not_auto_create(ctx, refresh):
    policy(ctx, mode="Manual")
    assert ctx.engine.auto_create() == 0


def test_dry_run_policy_changes_nothing(ctx, kube, refresh):
    policy(ctx, mode="DryRun")
    before = kube.get_route("payments", ROUTE)["spec"]["tls"]["certificate"]
    ctx.engine.auto_create()
    rid = ctx.repo.req_list(cid=CID)[0]["id"]
    req = ctx.engine.advance(rid)
    assert req["status"] == "DryRunComplete" and req["plan"]["new_serial"]
    assert kube.get_route("payments", ROUTE)["spec"]["tls"]["certificate"] == before
    assert ctx.engine.auto_create() == 0


def test_critical_needs_second_person_approval(ctx, kube, refresh):
    cid = "secret:openshift-ingress:custom-default"
    req = ctx.engine.advance(ctx.engine.create_request("default", cid, "ayse", issuer_id="ca")["id"])
    assert req["status"] == "AwaitingApproval"
    with pytest.raises(EngineError) as e:
        ctx.engine.decide(req["id"], "ayse", "approve")
    assert e.value.code == 403
    req = ctx.engine.decide(req["id"], "mehmet", "approve", "ok")
    assert req["status"] == "Waiting"
    req = ctx.engine.start_apply(req["id"], "mehmet")
    assert req["status"] == "Active" and req["result"]["approved_by"] == ["mehmet"]


def test_rejection_cancels_and_removes_key(ctx, kube, refresh):
    cid = "secret:openshift-ingress:custom-default"
    req = ctx.engine.advance(ctx.engine.create_request("default", cid, "ayse", issuer_id="ca")["id"])
    req = ctx.engine.decide(req["id"], "mehmet", "reject", "not now")
    assert req["status"] == "Cancelled"
    assert ("certrotate-system", "certrotate-pending-" + req["id"]) not in kube.secrets


def test_two_approvals_required(ctx, refresh):
    policy(ctx, mode="Manual", approval={"required": True, "min_approvals": 2})
    req = ctx.engine.create_request("default", CID, "ayse", issuer_id="ca")
    req = ctx.engine.advance(req["id"])
    assert req["status"] == "AwaitingApproval"
    assert ctx.engine.decide(req["id"], "m1", "approve")["status"] == "AwaitingApproval"
    with pytest.raises(EngineError):
        ctx.engine.decide(req["id"], "m1", "approve")
    assert ctx.engine.decide(req["id"], "m2", "approve")["status"] == "Waiting"


def test_verification_failure_rolls_back(ctx, kube, refresh, served):
    before = kube.get_route("payments", ROUTE)["spec"]["tls"]["certificate"]
    served.state.update(mode="stale", stale=certs.load_chain(before)[0])
    req = ctx.engine.advance(ctx.engine.create_request("default", CID, "ayse", issuer_id="ca", mode="Auto")["id"])
    assert req["status"] == "RolledBack"
    assert kube.get_route("payments", ROUTE)["spec"]["tls"]["certificate"] == before


def test_apply_failure_marks_failed(ctx, kube, refresh):
    kube.fail_patch = True
    req = ctx.engine.advance(ctx.engine.create_request("default", CID, "ayse", issuer_id="ca", mode="Auto")["id"])
    assert req["status"] == "Failed" and "apply failed" in req["error"]


def test_issuer_refusal_fails_request(ctx, refresh):
    ctx.repo.entity_save("issuer", {"id": "bad", "name": "Bad", "type": "fake", "fail": True})
    req = ctx.engine.advance(ctx.engine.create_request("default", CID, "ayse", issuer_id="bad")["id"])
    assert req["status"] == "Failed" and "CA says no" in req["error"]


class Crash(BaseException):
    pass


def test_resume_after_crash_between_write_and_verify(ctx, kube, refresh):
    req = ctx.engine.create_request("default", CID, "ayse", issuer_id="ca", mode="Auto")
    original = ctx.engine.applier.verify

    def die(*a, **k):
        raise Crash()
    ctx.engine.applier.verify = die
    with pytest.raises(Crash):
        ctx.engine.advance(req["id"])
    assert ctx.repo.req_get(req["id"])["status"] == "Verifying"
    writes = len(kube.written)
    ctx.engine.applier.verify = original
    done = ctx.engine.advance(req["id"])
    assert done["status"] == "Active"
    assert len(kube.written) == writes
    assert ctx.repo.state_get("default", CID)["previous"]["serial"] == done["old_serial"]


def test_platform_secret_waits_for_operator_and_rolls_back_on_degraded(ctx, kube, refresh):
    c, key = old_cert("api.fake.test", 15)
    kube.add_tls_secret("openshift-config", "api-cert", c, key)
    kube.crs["apiservers"] = {"spec": {"servingCerts": {"namedCertificates": [{"names": ["api.fake.test"], "servingCertificate": {"name": "api-cert"}}]}}}
    ctx.manager.refresh_all()
    cid = "secret:openshift-config:api-cert"
    rec = ctx.manager.get("default").discovery.get(cid)
    assert rec["operators"] == ["kube-apiserver"] and rec["roles"] == ["apiserver"] and rec["critical"] and not rec["readonly"]
    kube.operators["kube-apiserver"] = [{**STABLE, "Progressing": True}, {**STABLE, "Progressing": True}, STABLE]
    req = ctx.engine.advance(ctx.engine.create_request("default", cid, "ayse", issuer_id="ca", mode="Auto")["id"])
    req = ctx.engine.decide(req["id"], "mehmet", "approve")
    assert req["status"] == "Active"
    before = kube.secrets[("openshift-config", "api-cert")]["data"]["tls.crt"]
    kube.secrets[("openshift-config", "api-cert")]["data"]["tls.crt"] = before
    ctx.manager.refresh_all()
    kube.operators["kube-apiserver"] = [{**STABLE, "Degraded": True}]
    req2 = ctx.engine.advance(ctx.engine.create_request("default", cid, "ayse", issuer_id="ca", mode="Auto", key_algorithm="RSA-2048")["id"])
    req2 = ctx.engine.decide(req2["id"], "mehmet", "approve")
    assert req2["status"] == "RolledBack" and "degraded" in req2["error"]
    assert kube.secrets[("openshift-config", "api-cert")]["data"]["tls.crt"] == before


def test_secret_rotation_restarts_consumers(ctx, kube, refresh):
    kube.workloads.append(("Deployment", "shop", "web", ("shop", "shop-tls")))
    req = ctx.engine.advance(ctx.engine.create_request("default", "secret:shop:shop-tls", "ayse", issuer_id="ca", mode="Auto")["id"])
    assert req["status"] == "Active" and req["restarted"] == ["Deployment/web"]
    assert kube.restarted == [("Deployment", "shop", "web")]


def test_cancel_postpone_retry(ctx, refresh):
    req = ctx.engine.create_request("default", CID, "ayse", issuer_id="ca", mode="Manual")
    req = ctx.engine.advance(req["id"])
    assert req["status"] == "Waiting"
    until = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    assert ctx.engine.postpone(req["id"], "ayse", until)["not_before"] == until
    assert ctx.engine.cancel(req["id"], "ayse")["status"] == "Cancelled"
    again = ctx.engine.retry(req["id"], "ayse")
    assert again["status"] == "Requested" and again["id"] != req["id"]


def test_manual_rollback_restores_previous(ctx, kube, refresh):
    original = kube.get_route("payments", ROUTE)["spec"]["tls"]["certificate"]
    ctx.engine.advance(ctx.engine.create_request("default", CID, "ayse", issuer_id="ca", mode="Auto")["id"])
    assert kube.get_route("payments", ROUTE)["spec"]["tls"]["certificate"] != original
    ctx.engine.rollback("default", CID, "ayse")
    assert kube.get_route("payments", ROUTE)["spec"]["tls"]["certificate"] == original


def test_cleanup_removes_expired_previous(ctx, kube, refresh):
    ctx.engine.advance(ctx.engine.create_request("default", CID, "ayse", issuer_id="ca", mode="Auto")["id"])
    prev = ctx.repo.state_get("default", CID)["previous"]
    assert ("certrotate-system", prev["secret"]) in kube.secrets
    ctx.repo.state_update("default", CID, previous={**prev, "keep_until": (datetime.now(UTC) - timedelta(hours=1)).isoformat()})
    ctx.engine.cleanup_previous()
    assert ("certrotate-system", prev["secret"]) not in kube.secrets


def test_notifications_on_success_and_expiry_deduplicated(ctx, kube, refresh, webhook):
    ch = ctx.repo.entity_save("channel", {"name": "hook", "type": "webhook", "url": webhook.url, "enabled": True})
    ctx.repo.entity_save("rule", {"name": "all", "events": ["rotation_succeeded", "expiry"], "channels": [ch["id"]], "enabled": True})
    assert ctx.notifier.scan_expiry(ctx.manager) >= 1
    first = len(webhook.received)
    assert ctx.notifier.scan_expiry(ctx.manager) == 0
    assert len(webhook.received) == first
    ctx.engine.advance(ctx.engine.create_request("default", CID, "ayse", issuer_id="ca", mode="Auto")["id"])
    assert any("renewed" in body or "yenilendi" in body for _, body in webhook.received)
    assert ctx.repo.notif_history()[0]["result"] == "sent"


def test_concurrent_advance_does_not_apply_twice(ctx, kube, refresh):
    import threading
    req = ctx.engine.create_request("default", CID, "ayse", issuer_id="ca", mode="Auto")
    results = []

    def go():
        results.append(ctx.engine.advance(req["id"])["status"])
    threads = [threading.Thread(target=go) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert ctx.repo.req_get(req["id"])["status"] == "Active"
    assert len([w for w in kube.written if w[0] == "route"]) == 1


def test_concurrent_create_yields_single_request(ctx, refresh):
    import threading
    outcomes = []

    def go(n):
        try:
            ctx.engine.create_request("default", CID, f"u{n}", issuer_id="manual")
            outcomes.append("ok")
        except EngineError as e:
            outcomes.append(e.code)
    threads = [threading.Thread(target=go, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert outcomes.count("ok") == 1 and outcomes.count(409) == 5


def test_manual_issuer_waits_long_before_timeout(ctx, refresh):
    req = ctx.engine.advance(ctx.engine.create_request("default", CID, "ayse", issuer_id="manual")["id"])
    left = datetime.fromisoformat(req["deadline"]) - datetime.now(UTC)
    assert left > timedelta(days=13)


def test_timeline_notes_carry_translatable_codes(ctx, kube, refresh):
    req = ctx.engine.create_request("default", CID, "ayse", issuer_id="ca", mode="Auto")
    req = ctx.engine.advance(req["id"])
    assert req["status"] == "Active"
    codes = [(e["phase"], e.get("code"), e.get("params")) for e in req["timeline"]]
    assert ("PendingCA", "timeline.submitted", {"issuer": "Fake CA"}) in codes
    assert any(c[1] == "timeline.issued" and c[2]["serial"] for c in codes)
    assert ("Applying", "timeline.apply_start", None) in codes and ("Verifying", "timeline.verifying", None) in codes
    assert ("Active", "timeline.verified", None) in codes
    assert all(e["note"] for e in req["timeline"][1:])  # the English text stays for old clients and exports
    rows = ctx.repo.audit_read(50, action="request.pendingca")
    assert rows[0]["code"] == "timeline.submitted" and rows[0]["params"] == {"issuer": "Fake CA"}


def test_rolled_back_and_failure_notes_use_error_codes(ctx, kube, refresh, served):
    served.state.update(mode="stale", stale=route_cert(kube))
    req = ctx.engine.advance(ctx.engine.create_request("default", CID, "ayse", issuer_id="ca", mode="Auto")["id"])
    assert req["status"] == "RolledBack"
    last = req["timeline"][-1]
    assert last["code"] == "request.rolled_back" and last["params"]["reason"]


def test_old_timeline_rows_without_codes_stay_readable(ctx, refresh):
    req = ctx.repo.req_create("default", CID, "Requested", note="legacy note")
    ctx.repo.db.run("UPDATE requests SET data=? WHERE id=?", ('{"timeline":[{"at":"2025-01-01T00:00:00+00:00","phase":"Requested","note":"legacy note"}]}', req["id"]))
    got = ctx.repo.req_get(req["id"])
    assert got["timeline"] == [{"at": "2025-01-01T00:00:00+00:00", "phase": "Requested", "note": "legacy note"}]
    ctx.repo.req_update(req["id"], status="Cancelled", note="new", note_code="timeline.cancelled", note_params={"actor": "x"})
    assert ctx.repo.req_get(req["id"])["timeline"][1]["code"] == "timeline.cancelled"
