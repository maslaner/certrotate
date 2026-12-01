"""Expiry calendar: expirations per day/week/month, maintenance windows and pending renewals, plus an iCalendar rendering."""
import hashlib
import re
from datetime import date, datetime, timedelta, UTC
from zoneinfo import ZoneInfo

from croniter import croniter

from .discovery import status_of

MAX_RANGE_DAYS = 400
MAX_ITEMS = 1000
MAX_WINDOWS = 400
OPEN = ("Requested", "PendingCA", "Issued", "AwaitingApproval", "Waiting", "Applying", "Verifying")
GROUPS = ("day", "week", "month")


class CalendarError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def zone(name):
    try:
        return ZoneInfo(name or "UTC")
    except Exception:
        raise CalendarError("calendar.tz_invalid", "unknown time zone")


def parse_range(start, end, tz, today=None):
    today = today or datetime.now(tz).date()
    try:
        d0 = date.fromisoformat(start) if start else today.replace(day=1)
        d1 = date.fromisoformat(end) if end else (d0 + timedelta(days=31)).replace(day=1)
    except ValueError:
        raise CalendarError("calendar.range_invalid", "dates must look like 2026-11-30")
    if d1 < d0:
        raise CalendarError("calendar.range_invalid", "'to' is before 'from'")
    if (d1 - d0).days > MAX_RANGE_DAYS:
        raise CalendarError("calendar.range_too_long", f"the range is at most {MAX_RANGE_DAYS} days")
    return d0, d1, today


def _local_date(iso, tz):
    return datetime.fromisoformat(iso).astimezone(tz).date()


def bucket_key(d, group):
    if group == "month":
        return d.strftime("%Y-%m"), d.replace(day=1), (d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    if group == "week":
        s = d - timedelta(days=d.weekday())
        return s.isoformat(), s, s + timedelta(days=6)
    return d.isoformat(), d, d


WORST = ("expired", "critical", "expiring", "ok")


def build(records, requests, policies, d0, d1, tz, today, warn_days, group="day", include=("windows", "renewals")):
    items, buckets = [], {}
    for r in records:
        if not r.get("not_after") or r.get("ignored"):
            continue
        d = _local_date(r["not_after"], tz)
        if not d0 <= d <= d1:
            continue
        status = status_of((d - today).days, warn_days)
        key, bs, be = bucket_key(d, group)
        b = buckets.setdefault(key, {"key": key, "start": bs.isoformat(), "end": be.isoformat(), "count": 0, "counts": {k: 0 for k in WORST}})
        b["count"] += 1
        b["counts"][status] += 1
        items.append({"uid": r["uid"], "kind": r["kind"], "namespace": r["namespace"], "name": r["name"], "cluster": r["cluster"], "cluster_name": r.get("cluster_name"),
                      "not_after": r["not_after"], "date": d.isoformat(), "days_left": r.get("days_left"), "status": r.get("status"), "urgency": status,
                      "owner": r.get("owner"), "tags": r.get("tags") or [], "serial": r.get("serial"), "request": r.get("request"), "readonly": bool(r.get("readonly"))})
    for b in buckets.values():
        b["urgency"] = next(k for k in WORST if b["counts"][k])
    items.sort(key=lambda i: (i["date"], i["not_after"], i["uid"]))
    out = {"from": d0.isoformat(), "to": d1.isoformat(), "tz": tz.key, "today": today.isoformat(), "group": group, "total": len(items),
           "buckets": sorted(buckets.values(), key=lambda b: b["start"]), "items": items[:MAX_ITEMS], "truncated": len(items) > MAX_ITEMS, "windows": [], "freezes": [], "renewals": [], "unscheduled": 0}
    if "windows" in include:
        out["windows"], out["freezes"] = windows(policies, d0, d1, tz)
    if "renewals" in include:
        out["renewals"], out["unscheduled"] = renewals(requests, d0, d1, tz)
    return out


def windows(policies, d0, d1, tz):
    start = datetime.combine(d0, datetime.min.time(), tz)
    end = datetime.combine(d1 + timedelta(days=1), datetime.min.time(), tz)
    wins, freezes = [], []
    for p in policies:
        if not p.get("enabled", True):
            continue
        w = p.get("window") or {}
        for f in w.get("freeze") or []:
            a, b = _aware(f["from"]), _aware(f["to"])
            if a < end and b > start:
                freezes.append({"policy_id": p["id"], "policy_name": p["name"], "from": a.isoformat(), "to": b.isoformat()})
        if not w.get("enabled") or not w.get("cron"):
            continue
        try:
            wz = ZoneInfo(w.get("timezone") or "UTC")
            it = croniter(w["cron"], start.astimezone(wz) - timedelta(minutes=int(w.get("duration_minutes") or 0)))
        except Exception:
            continue
        n = 0
        while n < MAX_WINDOWS:
            s = it.get_next(datetime)
            if s >= end.astimezone(wz):
                break
            e = s + timedelta(minutes=int(w.get("duration_minutes") or 0))
            if e > start.astimezone(wz):
                wins.append({"policy_id": p["id"], "policy_name": p["name"], "start": s.astimezone(UTC).isoformat(), "end": e.astimezone(UTC).isoformat(), "date": s.astimezone(tz).date().isoformat(),
                             "frozen": any(_aware(f["from"]) <= s <= _aware(f["to"]) for f in w.get("freeze") or [])})
                n += 1
    wins.sort(key=lambda x: x["start"])
    return wins[:MAX_WINDOWS], freezes


def _aware(iso):
    d = datetime.fromisoformat(iso)
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def renewals(requests, d0, d1, tz):
    out, unscheduled = [], 0
    for q in requests:
        if q["status"] not in OPEN:
            continue
        at = q.get("scheduled_for") or q.get("not_before")
        if not at:
            unscheduled += 1
            continue
        d = _local_date(at, tz)
        if d0 <= d <= d1:
            out.append({"id": q["id"], "uid": f"{q['cluster']}/{q['cid']}", "namespace": q.get("namespace"), "name": q.get("cert_name"), "status": q["status"], "at": at, "date": d.isoformat()})
    out.sort(key=lambda x: x["at"])
    return out, unscheduled


# ---------------------------------------------------------------- iCalendar (RFC 5545)
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u2028\u2029]")


def ics_text(value):
    """Escape a TEXT value: backslash, semicolon, comma and newlines; drop other control characters."""
    s = _CTRL.sub("", str(value if value is not None else ""))
    s = s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return s.replace("\r\n", "\\n").replace("\r", "\\n").replace("\n", "\\n")


def fold(line):
    """Fold at 75 octets without splitting a UTF-8 sequence (continuation lines start with one space)."""
    raw = line.encode()
    if len(raw) <= 75:
        return line
    parts, cur, size, limit = [], "", 0, 75
    for ch in line:
        n = len(ch.encode())
        if size + n > limit:
            parts.append(cur)
            cur, size, limit = "", 0, 74
        cur += ch
        size += n
    parts.append(cur)
    return "\r\n ".join(parts)


def _utc(iso):
    return _aware(iso).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def to_ics(cal, base_url="", now=None):
    now = now or datetime.now(UTC)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//CertRotate//Expiry calendar//EN", "CALSCALE:GREGORIAN", "METHOD:PUBLISH", f"X-WR-CALNAME:{ics_text('CertRotate')}", f"X-WR-TIMEZONE:{ics_text(cal['tz'])}"]

    def event(uid, summary, desc, start, end=None, allday=False, url=None, cats=None):
        lines.extend(["BEGIN:VEVENT", f"UID:{uid}@certrotate", f"DTSTAMP:{stamp}"])
        if allday:
            d = date.fromisoformat(start)
            lines.extend([f"DTSTART;VALUE=DATE:{d:%Y%m%d}", f"DTEND;VALUE=DATE:{d + timedelta(days=1):%Y%m%d}", "TRANSP:TRANSPARENT"])
        else:
            lines.extend([f"DTSTART:{_utc(start)}", f"DTEND:{_utc(end)}"])
        lines.append(f"SUMMARY:{ics_text(summary)}")
        if desc:
            lines.append(f"DESCRIPTION:{ics_text(desc)}")
        if url:
            lines.append(f"URL:{ics_text(url)}")
        if cats:
            lines.append(f"CATEGORIES:{ics_text(cats)}")
        lines.append("END:VEVENT")

    base = (base_url or "").rstrip("/")
    for i in cal["items"]:
        uid = "exp-" + hashlib.sha256(f"{i['uid']}|{i.get('serial')}".encode()).hexdigest()[:24]
        desc = "\n".join(x for x in [f"{i['kind']} {i['namespace']}/{i['name']}", f"Cluster: {i.get('cluster_name') or i['cluster']}", f"Expires: {i['not_after']}", f"Owner: {i.get('owner') or '-'}",
                                     f"Serial: {i.get('serial') or '-'}"] if x)
        event(uid, f"Expires: {i['namespace']}/{i['name']} ({i.get('cluster_name') or i['cluster']})", desc, i["date"], allday=True,
              url=f"{base}/#/certificates/{i['uid']}" if base else None, cats="CertRotate,expiry")
    for w in cal["windows"]:
        uid = "win-" + hashlib.sha256(f"{w['policy_id']}|{w['start']}".encode()).hexdigest()[:24]
        event(uid, f"Maintenance window: {w['policy_name']}" + (" (frozen)" if w["frozen"] else ""), "", w["start"], w["end"], cats="CertRotate,maintenance")
    for q in cal["renewals"]:
        uid = "req-" + hashlib.sha256(q["id"].encode()).hexdigest()[:24]
        event(uid, f"Renewal {q['status']}: {q.get('namespace')}/{q.get('name')}", f"Request {q['id']}", q["at"], (_aware(q["at"]) + timedelta(minutes=30)).isoformat(),
              url=f"{base}/#/renewals/{q['id']}" if base else None, cats="CertRotate,renewal")
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(ln) for ln in lines) + "\r\n"
