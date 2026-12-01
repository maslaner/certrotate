from collections import Counter
from datetime import datetime, timedelta, UTC

from ..domain import findings as findings_mod

BUCKETS = [("expired", None, -1), ("0-7", 0, 7), ("8-14", 8, 14), ("15-30", 15, 30), ("31-60", 31, 60), ("61-90", 61, 90), ("90+", 91, None)]


def bucket_of(days):
    for name, lo, hi in BUCKETS:
        if name == "expired" and days < 0:
            return name
        if name != "expired" and days >= lo and (hi is None or days <= hi):
            return name
    return "90+"


def compute(records, audit_rows, now=None):
    now = now or datetime.now(UTC)
    valid = [r for r in records if r.get("days_left") is not None]
    status = Counter(r["status"] for r in records)
    buckets = Counter(bucket_of(r["days_left"]) for r in valid)
    months = []
    y, m = now.year, now.month
    for _ in range(12):
        months.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    per_month = Counter()
    for r in valid:
        if r["days_left"] >= 0:
            per_month[r["not_after"][:7]] += 1
    cutoff = (now - timedelta(days=30)).isoformat()
    recent = [a for a in audit_rows if a["at"] >= cutoff]
    days = [(now - timedelta(days=i)).date().isoformat() for i in range(29, -1, -1)]
    per_day = Counter(a["at"][:10] for a in recent if a["action"] == "rotated")
    soonest = sorted(valid, key=lambda r: r["days_left"])
    owners = Counter(r["owner"] for r in records)
    weak = [r for r in records if r.get("key_algorithm", "").startswith("RSA-") and r.get("key_size", 4096) < 2048 or "sha1" in (r.get("signature_algorithm") or "").lower() or "md5" in (r.get("signature_algorithm") or "").lower()]
    return {
        "total": len(records),
        "status": {k: status.get(k, 0) for k in ("ok", "expiring", "critical", "expired", "invalid")},
        "managed": sum(1 for r in records if r.get("rotatable")),
        "monitored_only": sum(1 for r in records if r.get("readonly")),
        "ignored": sum(1 for r in records if r.get("ignored")),
        "critical_targets": sum(1 for r in records if r.get("critical")),
        "unknown_owner": sum(1 for r in records if r["owner"] == "unknown"),
        "needs_attention": sum(1 for r in records if r["status"] in ("expired", "critical") or r["phase"] in ("Failed", "RolledBack")),
        "buckets": [{"label": n, "count": buckets.get(n, 0)} for n, _, _ in BUCKETS],
        "by_kind": dict(Counter(r["kind"] for r in records)),
        "by_phase": dict(Counter(r["phase"] for r in records)),
        "by_cluster": dict(Counter(r["cluster_name"] for r in records)),
        "by_key": dict(Counter(r.get("key_algorithm") or "?" for r in valid)),
        "top_owners": [{"owner": o, "count": c} for o, c in owners.most_common(8)],
        "timeline": [{"month": mo, "count": per_month.get(mo, 0)} for mo in months],
        "soonest": [{k: r.get(k) for k in ("uid", "kind", "namespace", "name", "days_left", "status", "owner", "cluster_name", "readonly", "phase")} for r in soonest[:10]],
        "weak_crypto": len(weak),
        "findings": _findings_summary(records),
        "activity": {
            "rotated": sum(1 for a in recent if a["action"] == "rotated"),
            "rolled_back": sum(1 for a in recent if a["action"].startswith("rolled_back")),
            "failed": sum(1 for a in recent if a["action"] in ("apply.failed", "import.rejected")),
            "per_day": [{"day": d, "count": per_day.get(d, 0)} for d in days],
        },
        "recent": audit_rows[:8],
    }


def _findings_summary(records):
    stored = [f for r in records for f in r.get("findings") or []]
    out = findings_mod.summarize(stored)
    out["certificates"] = sum(1 for r in records if r.get("findings"))
    out["top"] = [{"code": c, "count": n} for c, n in sorted(out["by_code"].items(), key=lambda kv: (-kv[1], kv[0]))[:5]]
    return out
