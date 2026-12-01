"""Renewal SLA metrics from seeded requests."""
import json
from datetime import datetime, timedelta, UTC

from app.services import renewal_metrics as M

NOW = datetime(2026, 6, 30, 12, 0, tzinfo=UTC)


def req(status, ago_days, *, issue_s=60, active_s=600, issuer="ca1", cluster="c1", cid="route:a:b", policy=("p1", "Prod")):
    created = NOW - timedelta(days=ago_days)
    tl = [{"at": created.isoformat(), "phase": "Requested"}]
    if issue_s is not None:
        tl.append({"at": (created + timedelta(seconds=issue_s)).isoformat(), "phase": "Issued"})
    end = created + timedelta(seconds=active_s)
    if status == "Active":
        tl.append({"at": end.isoformat(), "phase": "Active"})
    return {"id": f"r{ago_days}{status}{cid}{issuer}", "status": status, "cluster": cluster, "cid": cid, "issuer_id": issuer, "policy_id": policy[0], "policy": {"id": policy[0], "name": policy[1]},
            "created_at": created.isoformat(), "updated_at": end.isoformat(), "timeline": tl}


def test_percentiles():
    assert M.percentile([1, 2, 3, 4], 95) == 4 and M.percentile([5], 50) == 5 and M.percentile([], 50) is None
    assert M.percentile(list(range(1, 101)), 95) == 95
    assert M.median([1, 3]) == 2 and M.median([3, 1, 2]) == 2 and M.median([]) is None


def test_rates_and_times_per_window():
    reqs = [req("Active", 2, issue_s=10, active_s=100), req("Active", 3, issue_s=30, active_s=300), req("Active", 4, issue_s=50, active_s=900),
            req("Failed", 5, issue_s=None, cid="route:a:c"), req("RolledBack", 6, issue_s=20, active_s=400, cid="route:a:d"),
            req("Active", 60, issue_s=5, active_s=50),  # only in the 90 day window
            req("Cancelled", 1), req("Requested", 1), req("DryRunComplete", 1)]  # never counted
    out = M.compute(reqs, [], NOW)
    o = out["30"]["overall"]
    assert (o["completed"], o["succeeded"], o["failed"], o["rolled_back"]) == (5, 3, 1, 1)
    assert o["success_rate"] == 0.6 and o["rollback_rate"] == 0.2
    assert o["time_to_issue"]["median"] == 25.0 and o["time_to_issue"]["count"] == 4  # the failed one never issued
    assert o["time_to_active"] == {"count": 3, "median": 300, "p95": 900}
    o90 = out["90"]["overall"]
    assert o90["completed"] == 6 and o90["succeeded"] == 4
    assert out["30"]["per_day"][-1]["day"] == "2026-06-30" and len(out["30"]["per_day"]) == 30
    assert sum(d["succeeded"] + d["failed"] for d in out["30"]["per_day"]) == 5


def test_grouping_by_issuer_cluster_policy():
    reqs = [req("Active", 1, issuer="ca1"), req("Failed", 2, issuer="ca2", cluster="c2", policy=("p2", "Dev"), cid="x"), req("Active", 3, issuer="ca2", cluster="c2", policy=("p2", "Dev"), cid="y")]
    out = M.compute(reqs, [], NOW, issuer_names={"ca1": "Corp CA", "ca2": "ACME"}, cluster_names={"c1": "prod", "c2": "dev"})["30"]
    by = {r["name"]: r for r in out["by_issuer"]}
    assert by["ACME"]["success_rate"] == 0.5 and by["Corp CA"]["success_rate"] == 1.0
    assert {r["name"] for r in out["by_cluster"]} == {"prod", "dev"}
    assert {r["name"]: r["completed"] for r in out["by_policy"]} == {"Prod": 1, "Dev": 2}


def test_mttr_recovered_and_open():
    f1 = req("Failed", 10, cid="a", issue_s=None, active_s=100)
    ok1 = req("Active", 9, cid="a")  # recovers a day after the failure
    f2 = req("RolledBack", 3, cid="b", issue_s=5, active_s=100)  # never recovers
    f3 = req("Failed", 40, cid="z", issue_s=None)  # outside 30 days, ignored
    m = M.compute([f1, ok1, f2, f3], [], NOW)["30"]["mttr"]
    assert m["recovered"] == 1 and m["unrecovered"] == 1
    assert 80000 < m["mean"] < 90000  # roughly one day
    assert M.compute([], [], NOW)["30"]["mttr"] == {"recovered": 0, "unrecovered": 0, "mean": None, "median": None}


def test_empty_and_manual_rollbacks():
    out = M.compute([], [{"action": "rolled_back.manual", "at": (NOW - timedelta(days=2)).isoformat()}, {"action": "rolled_back.manual", "at": (NOW - timedelta(days=50)).isoformat()}], NOW)
    assert out["30"]["overall"]["success_rate"] is None and out["30"]["overall"]["time_to_issue"]["median"] is None
    assert out["30"]["manual_rollbacks"] == 1 and out["90"]["manual_rollbacks"] == 2


def _seed(ctx, status, ago_days, issue_s=30, active_s=300, cid="route:payments:payments-api", issuer="ca"):
    r = ctx.repo.req_create("default", cid, "Requested", source="manual", requested_by="u", issuer_id=issuer, policy_id=None)
    created = datetime.now(UTC) - timedelta(days=ago_days)
    tl = [{"at": created.isoformat(), "phase": "Requested", "note": ""}, {"at": (created + timedelta(seconds=issue_s)).isoformat(), "phase": "Issued", "note": ""}]
    if status == "Active":
        tl.append({"at": (created + timedelta(seconds=active_s)).isoformat(), "phase": "Active", "note": ""})
    data = {k: v for k, v in r.items() if k not in ("id", "cluster", "cid", "status", "created_at", "updated_at")}
    data["timeline"] = tl
    ctx.repo.db.run("UPDATE requests SET status=?, created_at=?, updated_at=?, data=? WHERE id=?", (status, created.isoformat(), (created + timedelta(seconds=active_s)).isoformat(), json.dumps(data), r["id"]))


def test_api_and_prometheus(client, admin, ctx, settings):
    _seed(ctx, "Active", 2)
    _seed(ctx, "Active", 5, issue_s=90, active_s=900, cid="route:a:b")
    _seed(ctx, "Failed", 4, cid="route:a:c")
    body = client.get("/api/metrics/renewals", headers=admin).json()
    o = body["windows"]["30"]["overall"]
    assert o["completed"] == 3 and abs(o["success_rate"] - 0.6667) < 0.001
    assert o["time_to_issue"]["p95"] == 90
    assert body["windows"]["30"]["by_issuer"][0]["name"] == "Fake CA"
    assert client.get("/api/metrics/renewals").status_code == 401
    assert client.get("/api/metrics/renewals", params={"cluster": "nope"}, headers=admin).json()["windows"]["30"]["overall"]["completed"] == 0
    from app.services import metrics
    from prometheus_client import generate_latest
    text = generate_latest(metrics.registry_for(ctx.manager, ctx.repo, ctx.counters)).decode()
    assert 'certrotate_renewal_success_ratio{cluster="all",window="30d"} 0.6667' in text
    assert 'certrotate_renewal_time_to_issue_seconds{cluster="all",quantile="0.95",window="30d"} 90.0' in text
    assert "certrotate_renewal_mttr_seconds" in text or "certrotate_renewals_finished" in text
