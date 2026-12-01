"""Policy simulation: windows, freeze periods, time zones, priority shadowing, conflicts. No cluster involved."""
from datetime import datetime, timedelta, UTC

from app.domain import policy as P
from app.domain import simulate as S

# Wednesday 2026-07-01 10:00 UTC
NOW = datetime(2026, 7, 1, 10, 0, tzinfo=UTC)


def pol(name, **kw):
    sel = kw.pop("selector", {})
    return P.normalize({"id": kw.pop("id", name), "name": name, "mode": kw.pop("mode", "Auto"), "issuer_id": kw.pop("issuer_id", "ca"), "selector": sel, **kw})


def rec(name, days_left, ns="shop", kind="Route", **kw):
    na = NOW + timedelta(days=days_left)
    return {"uid": f"c1/{kind.lower()}:{ns}:{name}", "id": f"{kind.lower()}:{ns}:{name}", "cluster": "c1", "cluster_name": "Prod", "kind": kind, "namespace": ns, "name": name,
            "not_after": na.isoformat(), "days_left": days_left, "status": "ok", "issuer": "CN=Corp CA", **kw}


def run(policies, records, days=30, **kw):
    return S.simulate(policies, records, now=NOW, days=days, **kw)


def only(res):
    assert len(res["items"]) == 1, res["items"]
    return res["items"][0]


def test_due_now_without_window_is_picked_up_immediately():
    r = run([pol("all", renew_before_days=30)], [rec("a", 10)])
    i = only(r)
    assert i["state"] == "auto" and i["request_at"] == NOW.isoformat() and i["apply_at"] == NOW.isoformat() and i["delayed_by"] is None


def test_future_pickup_at_renew_before_and_horizon():
    p = pol("all", renew_before_days=20)
    i = only(run([p], [rec("a", 25)], days=30))
    assert i["request_at"][:10] == (NOW + timedelta(days=5)).date().isoformat()
    assert run([p], [rec("a", 25)], days=3)["items"] == [] and run([p], [rec("a", 25)], days=3)["summary"]["beyond_horizon"] == 1


def test_maintenance_window_and_timezone():
    # Saturdays 02:00 Istanbul (UTC+3) = Friday 23:00 UTC; the window is 3 hours
    p = pol("win", renew_before_days=60, window={"enabled": True, "cron": "0 2 * * 6", "duration_minutes": 180, "timezone": "Europe/Istanbul"})
    i = only(run([p], [rec("a", 10)]))
    assert i["apply_at"] == "2026-07-03T23:00:00+00:00" and i["delayed_by"] == "window" and i["request_at"] == NOW.isoformat()
    # inside the window the request applies at once
    inside = S.simulate([p], [rec("a", 10)], now=datetime(2026, 7, 3, 23, 30, tzinfo=UTC), days=7)
    assert only(inside)["apply_at"] == "2026-07-03T23:30:00+00:00" and only(inside)["delayed_by"] is None


def test_freeze_pushes_to_next_window_or_freeze_end():
    window = {"enabled": True, "cron": "0 2 * * 6", "duration_minutes": 180, "timezone": "Europe/Istanbul",
              "freeze": [{"from": "2026-07-03T00:00:00+00:00", "to": "2026-07-05T00:00:00+00:00"}]}
    i = only(run([pol("frz", renew_before_days=60, window=window)], [rec("a", 10)]))
    assert i["apply_at"] == "2026-07-10T23:00:00+00:00" and i["delayed_by"] == "freeze"
    # freeze without a maintenance window: apply right after it ends
    j = only(run([pol("frz2", renew_before_days=60, window={"enabled": False, "freeze": [{"from": "2026-07-01T00:00:00+00:00", "to": "2026-07-02T12:00:00+00:00"}]})], [rec("a", 10)]))
    assert j["apply_at"] == "2026-07-02T12:00:01+00:00" and j["delayed_by"] == "freeze"
    # a freeze that ends mid-window leaves the rest of that window usable
    w2 = {"enabled": True, "cron": "0 2 * * 6", "duration_minutes": 180, "timezone": "UTC", "freeze": [{"from": "2026-07-04T00:00:00+00:00", "to": "2026-07-04T03:00:00+00:00"}]}
    k = only(run([pol("frz3", renew_before_days=60, window=w2)], [rec("a", 10)]))
    assert k["apply_at"] == "2026-07-04T03:00:01+00:00"


def test_certificate_that_expires_before_its_window_is_flagged():
    w = {"enabled": True, "cron": "0 2 * * 6", "duration_minutes": 60, "timezone": "UTC"}
    i = only(run([pol("tight", renew_before_days=30, window=w)], [rec("a", 2)]))  # next Saturday is July 4, expiry July 3
    assert i["expires_before_apply"] is True
    assert run([pol("tight", renew_before_days=30, window=w)], [rec("a", 2)])["summary"]["expire_before_apply"] == 1


def test_modes_and_approval():
    recs = [rec("a", 5)]
    assert only(run([pol("m", mode="Manual", issuer_id="")], recs))["state"] == "manual"
    d = only(run([pol("d", mode="DryRun")], recs))
    assert d["state"] == "dry_run" and d["apply_at"] is None and d["request_at"]
    ap = only(run([pol("ap", approval={"required": True, "min_approvals": 2})], recs))
    assert ap["needs_approval"] is True
    crit = only(run([pol("plain")], [rec("c", 5, critical=True)]))
    assert crit["needs_approval"] is True and run([pol("plain")], recs)["items"][0]["needs_approval"] is False


def test_priority_shadowing_and_ties():
    hi = pol("hi", priority=200, selector={"namespaces": ["shop"]})
    lo = pol("lo", priority=100)
    i = only(run([hi, lo], [rec("a", 5)]))
    assert i["policy"]["name"] == "hi" and [a["name"] for a in i["also_matches"]] == ["lo"] and i["also_matches"][0]["reason"] == "shadowed"
    res = run([hi, lo], [rec("a", 5)])
    assert res["summary"]["multi"] == 1
    # same priority: deterministic by name, flagged as a conflict
    t = only(run([pol("b", priority=100), pol("a", priority=100)], [rec("a", 5)]))
    assert t["policy"]["name"] == "a" and "priority_tie" in t["conflicts"]
    # a higher-priority Manual policy does not stop automation (the engine only considers Auto/DryRun)
    m = only(run([pol("man", priority=500, mode="Manual", issuer_id=""), pol("auto", priority=10)], [rec("a", 5)]))
    assert m["policy"]["name"] == "auto" and m["also_matches"][0]["reason"] == "manual_higher"
    # disabled policies never match
    assert run([pol("off", enabled=False)], [rec("a", 5)])["summary"]["uncovered"] == 1


def test_uncovered_and_skipped_records():
    p = pol("only-shop", selector={"namespaces": ["shop"]})
    recs = [rec("a", 5), rec("b", 5, ns="other"), rec("ro", 5, readonly=True), rec("ig", 5, ignored=True)]
    r = run([p], recs)
    assert [u["name"] for u in r["uncovered"]] == ["b"] and r["summary"]["skipped"] == 2 and len(r["items"]) == 1


def test_single_policy_target_and_draft():
    hi = pol("hi", priority=200, selector={"namespaces": ["shop"]})
    lo = pol("lo", priority=100)
    recs = [rec("a", 5), rec("b", 5, ns="other")]
    r = run([hi, lo], recs, target_id="lo")
    assert {i["name"]: i["role"] for i in r["items"]} == {"a": "shadowed", "b": "wins"} and r["uncovered"] == []
    # an edited draft replaces the saved policy with the same id; a draft without id is added
    draft = {**lo, "priority": 300}
    r = run([hi, lo], recs, draft=draft, target_id="lo")
    assert {i["name"]: i["role"] for i in r["items"]} == {"a": "wins", "b": "wins"}
    new = pol("new", id="", priority=999)
    r = run([hi, lo], recs, draft=new)
    assert r["target"] == S.DRAFT_ID and all(i["role"] == "wins" and i["policy"]["name"] == "new" for i in r["items"])


def test_conflict_no_issuer_open_request_and_expired():
    p = pol("noissuer", issuer_id="", mode="Manual")
    p["mode"] = "Auto"  # a hand-edited stored policy
    assert "no_issuer" in only(run([p], [rec("a", 5)]))["conflicts"]
    r = run([pol("all")], [rec("a", 5)], open_requests={"c1/route:shop:a": {"id": "rq-1", "status": "Waiting"}})
    assert only(r)["state"] == "in_progress" and only(r)["open_request"]["id"] == "rq-1"
    assert only(run([pol("all")], [rec("gone", -3)]))["state"] == "expired"


def test_timeline_counts_per_day():
    w = {"enabled": True, "cron": "0 2 * * 6", "duration_minutes": 60, "timezone": "UTC"}
    r = run([pol("w", renew_before_days=60, window=w)], [rec("a", 20), rec("b", 20)], days=14)
    tl = {d["day"]: d for d in r["timeline"]}
    assert tl["2026-07-01"]["requests"] == 2 and tl["2026-07-04"]["applies"] == 2 and "2026-07-11" not in tl


def test_no_side_effects_on_inputs():
    import copy
    ps, rs = [pol("a")], [rec("a", 5)]
    before = copy.deepcopy((ps, rs))
    run(ps, rs)
    assert (ps, rs) == before


# ------------------------------------------------------------------ endpoint
def test_simulate_endpoint(client, admin, ctx, refresh, kube):
    ctx.repo.entity_save("policy", P.normalize({"name": "payments", "mode": "Auto", "issuer_id": "ca", "priority": 200, "selector": {"namespaces": ["payments"]}}))
    ctx.repo.entity_save("policy", P.normalize({"name": "everything", "mode": "Auto", "issuer_id": "ca", "priority": 50, "renew_before_days": 365}))
    before = ctx.repo.req_list()
    written = list(kube.written)
    r = client.post("/api/policies/simulate", json={"days": 30}, headers=admin)
    assert r.status_code == 200
    body = r.json()
    names = {i["name"]: i for i in body["items"]}
    assert names["payments-api"]["policy"]["name"] == "payments" and names["payments-api"]["also_matches"][0]["name"] == "everything"
    assert body["summary"]["multi"] >= 1
    # draft in the editor: unsaved policy that grabs everything
    d = client.post("/api/policies/simulate", json={"days": 7, "policy": {"name": "draft", "mode": "Auto", "issuer_id": "ca", "priority": 900}}, headers=admin).json()
    assert d["target"] == S.DRAFT_ID and d["items"] and all(i["policy"]["name"] == "draft" for i in d["items"])
    pid = next(p["id"] for p in ctx.repo.entity_list("policy") if p["name"] == "everything")
    one = client.post("/api/policies/simulate", json={"days": 90, "policy_id": pid}, headers=admin).json()
    assert one["target"] == pid and {i["role"] for i in one["items"]} >= {"shadowed"}
    # validation and permissions
    assert client.post("/api/policies/simulate", json={"days": 0}, headers=admin).status_code == 422
    assert client.post("/api/policies/simulate", json={"policy": {"name": "x", "mode": "Bogus"}}, headers=admin).status_code == 422
    assert client.post("/api/policies/simulate", json={"policy_id": "nope"}, headers=admin).status_code == 404
    assert client.post("/api/policies/simulate", json={}).status_code == 401
    # no side effects at all
    assert ctx.repo.req_list() == before and kube.written == written
    assert not [a for a in ctx.repo.audit_read(50) if a["action"].startswith("policy.")]
