import fnmatch
import re
from datetime import datetime, timedelta, UTC
from zoneinfo import ZoneInfo

from croniter import croniter

MODES = ("Auto", "DryRun", "Manual")
ALGORITHMS = ("RSA-2048", "RSA-3072", "RSA-4096", "ECDSA-P256", "ECDSA-P384")
DEFAULT_NOTIFY = [30, 14, 7, 1]


class PolicyError(ValueError):
    pass


def normalize(data):
    sel = data.get("selector") or {}
    win = data.get("window") or {}
    appr = data.get("approval") or {}
    post = data.get("post_apply") or {}
    p = {
        "id": data.get("id"),
        "name": (data.get("name") or "").strip(),
        "description": data.get("description", ""),
        "enabled": bool(data.get("enabled", True)),
        "priority": int(data.get("priority", 100)),
        "selector": {
            "kinds": [k for k in sel.get("kinds", []) if k],
            "clusters": [c for c in sel.get("clusters", []) if c],
            "namespaces": [n for n in sel.get("namespaces", []) if n],
            "exclude_namespaces": [n for n in sel.get("exclude_namespaces", []) if n],
            "name_patterns": [n for n in sel.get("name_patterns", []) if n],
            "namespace_labels": dict(sel.get("namespace_labels") or {}),
            "issuer_cn_pattern": sel.get("issuer_cn_pattern", ""),
        },
        "issuer_id": data.get("issuer_id", ""),
        "renew_before_days": int(data.get("renew_before_days", 30)),
        "key_algorithm": data.get("key_algorithm", "RSA-3072"),
        "window": {
            "enabled": bool(win.get("enabled", False)),
            "cron": win.get("cron", ""),
            "duration_minutes": int(win.get("duration_minutes", 180)),
            "timezone": win.get("timezone", "UTC"),
            "freeze": [f for f in win.get("freeze", []) if f.get("from") and f.get("to")],
        },
        "approval": {"required": bool(appr.get("required", False)), "min_approvals": max(1, int(appr.get("min_approvals", 1))), "expires_hours": int(appr.get("expires_hours", 72))},
        "mode": data.get("mode", "Manual"),
        "post_apply": {"restart_consumers": bool(post.get("restart_consumers", True)), "verify_retries": int(post.get("verify_retries", 3)), "verify_timeout": int(post.get("verify_timeout", 10))},
        "notify_before": sorted({int(d) for d in data.get("notify_before", DEFAULT_NOTIFY)}, reverse=True),
    }
    validate(p)
    return p


def validate(p):
    if not p["name"]:
        raise PolicyError("name is required")
    if p["mode"] not in MODES:
        raise PolicyError(f"mode must be one of {', '.join(MODES)}")
    if p["key_algorithm"] not in ALGORITHMS:
        raise PolicyError(f"key_algorithm must be one of {', '.join(ALGORITHMS)}")
    if not 1 <= p["renew_before_days"] <= 365:
        raise PolicyError("renew_before_days must be between 1 and 365")
    if p["selector"]["issuer_cn_pattern"]:
        try:
            re.compile(p["selector"]["issuer_cn_pattern"])
        except re.error as e:
            raise PolicyError(f"issuer_cn_pattern is not a valid regular expression: {e}")
    w = p["window"]
    if w["enabled"]:
        if not w["cron"] or not croniter.is_valid(w["cron"]):
            raise PolicyError("window.cron is not a valid cron expression")
        try:
            ZoneInfo(w["timezone"])
        except Exception:
            raise PolicyError("window.timezone is not a valid time zone")
        if not 1 <= w["duration_minutes"] <= 24 * 60 * 7:
            raise PolicyError("window.duration_minutes is out of range")
    for f in w["freeze"]:
        try:
            datetime.fromisoformat(f["from"]); datetime.fromisoformat(f["to"])
        except ValueError:
            raise PolicyError("freeze dates must be ISO 8601")


def matches(policy, rec, cluster_id, ns_labels=None):
    if not policy.get("enabled", True):
        return False
    s = policy["selector"]
    if s["kinds"] and rec["kind"] not in s["kinds"]:
        return False
    if s["clusters"] and cluster_id not in s["clusters"]:
        return False
    ns = rec["namespace"]
    if s["namespaces"] and not any(fnmatch.fnmatchcase(ns, g) for g in s["namespaces"]):
        return False
    if any(fnmatch.fnmatchcase(ns, g) for g in s["exclude_namespaces"]):
        return False
    if s["name_patterns"] and not any(fnmatch.fnmatchcase(rec["name"], g) for g in s["name_patterns"]):
        return False
    if s["namespace_labels"]:
        labels = ns_labels if ns_labels is not None else rec.get("namespace_labels") or {}
        if any(labels.get(k) != v for k, v in s["namespace_labels"].items()):
            return False
    if s["issuer_cn_pattern"] and not re.search(s["issuer_cn_pattern"], rec.get("issuer") or ""):
        return False
    return True


def best_policy(policies, rec, cluster_id, ns_labels=None):
    found = [p for p in policies if matches(p, rec, cluster_id, ns_labels)]
    if not found:
        return None
    return sorted(found, key=lambda p: (-p["priority"], p["name"]))[0]


def planned_at(not_after_iso, renew_before_days):
    return datetime.fromisoformat(not_after_iso) - timedelta(days=renew_before_days)


def due(rec, policy, now=None):
    now = now or datetime.now(UTC)
    return rec.get("days_left") is not None and rec["days_left"] <= policy["renew_before_days"] and datetime.fromisoformat(rec["not_after"]) > now


def _in_freeze(window, now):
    for f in window.get("freeze", []):
        start, end = datetime.fromisoformat(f["from"]), datetime.fromisoformat(f["to"])
        start = start if start.tzinfo else start.replace(tzinfo=UTC)
        end = end if end.tzinfo else end.replace(tzinfo=UTC)
        if start <= now <= end:
            return True
    return False


def window_open(window, now=None):
    now = now or datetime.now(UTC)
    if _in_freeze(window or {}, now):
        return False
    if not window or not window.get("enabled"):
        return True
    local = now.astimezone(ZoneInfo(window["timezone"]))
    prev = croniter(window["cron"], local + timedelta(seconds=1)).get_prev(datetime)
    return local - prev < timedelta(minutes=window["duration_minutes"])


def next_windows(window, count=5, now=None):
    now = now or datetime.now(UTC)
    if not window or not window.get("enabled"):
        return []
    local = now.astimezone(ZoneInfo(window["timezone"]))
    it = croniter(window["cron"], local)
    out = []
    for _ in range(count):
        start = it.get_next(datetime)
        out.append({"start": start.astimezone(UTC).isoformat(), "end": (start + timedelta(minutes=window["duration_minutes"])).astimezone(UTC).isoformat(),
                    "frozen": _in_freeze(window, start.astimezone(UTC))})
    return out


def next_open(window, now=None):
    now = now or datetime.now(UTC)
    if window_open(window, now):
        return now
    upcoming = [w for w in next_windows(window, 20, now) if not w["frozen"]]
    return datetime.fromisoformat(upcoming[0]["start"]) if upcoming else None
