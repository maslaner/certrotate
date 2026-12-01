"""Policy simulation: what would the engine do in the next N days. Pure functions, no side effects.

Mirrors Engine.auto_create: only enabled Auto/DryRun policies pick certificates up automatically (the highest
priority one wins, ties broken by name); a Manual policy only says how an operator-started request behaves."""
from collections import Counter
from datetime import datetime, timedelta, UTC
from zoneinfo import ZoneInfo

from croniter import croniter

from . import policy as P

AUTO_MODES = ("Auto", "DryRun")
DRAFT_ID = "__draft__"
SEARCH_LIMIT = timedelta(days=400)


def _aware(s):
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _freeze_end(window, t):
    ends = []
    for f in (window or {}).get("freeze", []) or []:
        a, b = _aware(f["from"]), _aware(f["to"])
        if a <= t <= b:
            ends.append(b)
    return max(ends) if ends else None


def earliest_open(window, start, freeze=True):
    """First instant >= start at which the policy may apply: inside a maintenance window and outside every freeze period."""
    window = window or {}
    w_nofreeze = {**window, "freeze": []}
    t = start
    for _ in range(400):
        if freeze:
            end = _freeze_end(window, t)
            if end:
                t = end + timedelta(seconds=1)
                continue
        if not window.get("enabled"):
            return t
        if P.window_open(w_nofreeze, t):
            return t
        local = t.astimezone(ZoneInfo(window["timezone"]))
        t = croniter(window["cron"], local).get_next(datetime).astimezone(UTC)
        if t - start > SEARCH_LIMIT:
            return None
    return None


def _brief(p):
    return {"id": p["id"], "name": p["name"], "priority": p["priority"], "mode": p["mode"]}


def _policies_with_draft(policies, draft):
    if not draft:
        return list(policies), None
    d = dict(draft)
    d["id"] = d.get("id") or DRAFT_ID
    out = [p for p in policies if p["id"] != d["id"]]
    out.append(d)
    return out, d["id"]


def simulate(policies, records, now=None, days=30, draft=None, target_id=None, open_requests=None, default_renew_days=30):
    """policies: normalized policies. draft: an unsaved/edited policy (normalized) replacing the saved one with the same id.
    target_id: restrict to one policy (saved id or the draft). records: inventory records with `cluster` and `uid`."""
    now = now or datetime.now(UTC)
    horizon = now + timedelta(days=days)
    open_requests = open_requests or {}
    pols, draft_id = _policies_with_draft(policies, draft)
    target_id = target_id or draft_id
    live = [p for p in pols if p.get("enabled", True)]
    items, uncovered, skipped = [], [], 0
    beyond = 0
    for rec in records:
        if rec.get("readonly") or rec.get("ignored") or rec.get("status") == "invalid" or not rec.get("not_after"):
            skipped += 1
            continue
        matching = sorted((p for p in live if P.matches(p, rec, rec["cluster"])), key=lambda p: (-p["priority"], p["name"]))
        base = {k: rec.get(k) for k in ("uid", "kind", "namespace", "name", "cluster", "cluster_name", "not_after", "days_left", "status", "critical")}
        if not matching:
            uncovered.append({**base, "policy": None})
            continue
        auto = [p for p in matching if p["mode"] in AUTO_MODES]
        winner = (auto or matching)[0]
        conflicts = []
        if auto and len([p for p in auto if p["priority"] == auto[0]["priority"]]) > 1:
            conflicts.append("priority_tie")
        if winner["mode"] in AUTO_MODES and not winner.get("issuer_id"):
            conflicts.append("no_issuer")
        also = []
        for p in matching:
            if p is winner:
                continue
            reason = "manual_higher" if p["mode"] not in AUTO_MODES and auto and p["priority"] > winner["priority"] else "shadowed"
            also.append({**_brief(p), "reason": reason})
        if target_id and target_id not in {p["id"] for p in matching}:
            continue
        item = {**base, "policy": _brief(winner), "also_matches": also, "conflicts": conflicts, "role": "wins" if (not target_id or winner["id"] == target_id) else "shadowed"}
        renew = winner.get("renew_before_days", default_renew_days)
        planned = P.planned_at(rec["not_after"], renew)
        na = _aware(rec["not_after"])
        item["planned_at"] = planned.isoformat()
        req = open_requests.get(rec["uid"])
        needs_approval = bool((winner.get("approval") or {}).get("required")) or bool(rec.get("critical"))
        item["needs_approval"] = needs_approval
        item["request_at"] = item["apply_at"] = item["delayed_by"] = None
        item["expires_before_apply"] = False
        if na <= now:
            item["state"] = "expired"
        elif req:
            item["state"] = "in_progress"
            item["open_request"] = req
        elif winner["mode"] == "Manual":
            item["state"] = "manual"
            item["request_at"] = None
        else:
            t_req = max(now, planned)
            item["request_at"] = t_req.isoformat()
            item["state"] = "dry_run" if winner["mode"] == "DryRun" else "auto"
            if winner["mode"] == "Auto":
                win = winner.get("window") or {}
                t_apply = earliest_open(win, t_req)
                if t_apply is None:
                    item["state"] = "no_window"
                else:
                    item["apply_at"] = t_apply.isoformat()
                    if t_apply > t_req:
                        free = earliest_open(win, t_req, freeze=False)
                        item["delayed_by"] = "freeze" if free is not None and t_apply > free else "window"
                    item["expires_before_apply"] = t_apply >= na
        # what falls inside the horizon
        when = _aware(item["request_at"]) if item["request_at"] else (planned if item["state"] in ("manual",) else None)
        if item["state"] in ("auto", "dry_run", "no_window") and when and when > horizon:
            beyond += 1
            continue
        if item["state"] == "manual" and planned > horizon:
            beyond += 1
            continue
        items.append(item)
    items.sort(key=lambda i: (i.get("apply_at") or i.get("request_at") or i["planned_at"], i["uid"]))
    multi = [i for i in items if i["also_matches"]]
    clashes = [i for i in items if i["conflicts"]]
    timeline = {}
    for i in items:
        for kind, key in (("requests", "request_at"), ("applies", "apply_at")):
            if i.get(key) and _aware(i[key]) <= horizon:
                d = i[key][:10]
                timeline.setdefault(d, {"day": d, "requests": 0, "applies": 0})[kind] += 1
    states = Counter(i["state"] for i in items)
    return {
        "now": now.isoformat(), "days": days, "horizon": horizon.isoformat(), "target": target_id,
        "summary": {"matched": len(items), "beyond_horizon": beyond, "uncovered": len(uncovered), "multi": len(multi), "conflicts": len(clashes),
                    "auto": states.get("auto", 0), "dry_run": states.get("dry_run", 0), "manual": states.get("manual", 0), "in_progress": states.get("in_progress", 0),
                    "expired": states.get("expired", 0), "no_window": states.get("no_window", 0), "needs_approval": sum(1 for i in items if i["needs_approval"] and i["state"] in ("auto",)),
                    "delayed": sum(1 for i in items if i["delayed_by"]), "expire_before_apply": sum(1 for i in items if i["expires_before_apply"]), "skipped": skipped},
        "items": items,
        "uncovered": [] if target_id else uncovered,
        "timeline": [timeline[k] for k in sorted(timeline)],
    }
