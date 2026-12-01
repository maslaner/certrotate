"""Renewal success rate and timing (SLA) computed from requests and audit rows. Pure functions."""
import math
from collections import defaultdict
from datetime import datetime, timedelta, UTC

SUCCESS, FAILURE, ROLLBACK = "Active", "Failed", "RolledBack"
TERMINAL = (SUCCESS, FAILURE, ROLLBACK)
WINDOWS = (30, 90)


def _dt(s):
    return datetime.fromisoformat(s) if s else None


def percentile(values, q):
    """Nearest-rank percentile (q in 0..100); None for no data."""
    if not values:
        return None
    v = sorted(values)
    return v[max(0, math.ceil(q / 100 * len(v)) - 1)]


def median(values):
    if not values:
        return None
    v = sorted(values)
    n = len(v)
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


def _phase_at(req, phase):
    for e in req.get("timeline") or []:
        if e.get("phase") == phase:
            return _dt(e["at"])
    return None


def timings(req):
    """(seconds to issue, seconds to active) for one request; None when it never got there."""
    start = _dt(req["created_at"])
    issued, active = _phase_at(req, "Issued"), None
    if req["status"] == SUCCESS:
        active = _phase_at(req, "Active") or _dt(req["updated_at"])
    return ((issued - start).total_seconds() if issued else None, (active - start).total_seconds() if active else None)


def _group(reqs, now_hint=None):
    done = [r for r in reqs if r["status"] in TERMINAL]
    ok = sum(1 for r in done if r["status"] == SUCCESS)
    failed = sum(1 for r in done if r["status"] == FAILURE)
    rolled = sum(1 for r in done if r["status"] == ROLLBACK)
    tti, tta = [], []
    for r in done:
        a, b = timings(r)
        if a is not None:
            tti.append(max(a, 0))
        if b is not None:
            tta.append(max(b, 0))
    n = len(done)
    return {
        "completed": n, "succeeded": ok, "failed": failed, "rolled_back": rolled,
        "success_rate": round(ok / n, 4) if n else None, "rollback_rate": round(rolled / n, 4) if n else None,
        "time_to_issue": {"count": len(tti), "median": median(tti), "p95": percentile(tti, 95)},
        "time_to_active": {"count": len(tta), "median": median(tta), "p95": percentile(tta, 95)},
    }


def mttr(all_requests, since):
    """Mean time to recover: from a failed/rolled-back request to the next successful one for the same certificate.

    Failures in the window that never recovered are counted separately instead of skewing the mean."""
    by_cert = defaultdict(list)
    for r in all_requests:
        by_cert[(r["cluster"], r["cid"])].append(r)
    gaps, open_ = [], 0
    for rs in by_cert.values():
        rs.sort(key=lambda r: r["created_at"])
        for i, r in enumerate(rs):
            if r["status"] not in (FAILURE, ROLLBACK) or _dt(r["updated_at"]) < since:
                continue
            failed_at = _dt(r["updated_at"])
            fix = next((x for x in rs[i + 1:] if x["status"] == SUCCESS and _dt(x["updated_at"]) >= failed_at), None)
            if fix:
                gaps.append(max((_dt(fix["updated_at"]) - failed_at).total_seconds(), 0))
            else:
                open_ += 1
    return {"recovered": len(gaps), "unrecovered": open_, "mean": round(sum(gaps) / len(gaps), 1) if gaps else None, "median": median(gaps)}


def policy_key(req):
    pol = req.get("policy") or {}
    return (req.get("policy_id") or pol.get("id") or "", pol.get("name") or "")


def compute(requests, audit_rows=(), now=None, windows=WINDOWS, issuer_names=None, cluster_names=None):
    """Return {days: {overall, by_issuer, by_cluster, by_policy, per_day, mttr, manual_rollbacks}} for each window."""
    now = now or datetime.now(UTC)
    issuer_names, cluster_names = issuer_names or {}, cluster_names or {}
    out = {}
    for days in windows:
        since = now - timedelta(days=days)
        inwin = [r for r in requests if r["status"] in TERMINAL and since <= _dt(r["updated_at"]) <= now]
        groups = {"issuer": defaultdict(list), "cluster": defaultdict(list), "policy": defaultdict(list)}
        for r in inwin:
            groups["issuer"][r.get("issuer_id") or ""].append(r)
            groups["cluster"][r["cluster"]].append(r)
            groups["policy"][policy_key(r)].append(r)

        def rows(kind, label, groups=groups):
            res = [{"key": k if isinstance(k, str) else k[0], "name": label(k), **_group(rs)} for k, rs in groups[kind].items()]
            return sorted(res, key=lambda x: (-x["completed"], x["name"]))
        per_day = defaultdict(lambda: [0, 0])
        for r in inwin:
            per_day[r["updated_at"][:10]][0 if r["status"] == SUCCESS else 1] += 1
        day_list = [(now - timedelta(days=i)).date().isoformat() for i in range(days - 1, -1, -1)]
        manual = sum(1 for a in audit_rows if a.get("action") == "rolled_back.manual" and since.isoformat() <= a["at"] <= now.isoformat())
        out[str(days)] = {
            "days": days,
            "overall": _group(inwin),
            "by_issuer": rows("issuer", lambda k: issuer_names.get(k) or k or "-"),
            "by_cluster": rows("cluster", lambda k: cluster_names.get(k) or k),
            "by_policy": rows("policy", lambda k: k[1] or k[0] or "-"),
            "per_day": [{"day": d, "succeeded": per_day[d][0], "failed": per_day[d][1]} for d in day_list],
            "mttr": mttr(requests, since),
            "manual_rollbacks": manual,
        }
    return out
