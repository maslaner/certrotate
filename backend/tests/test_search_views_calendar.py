"""Global search, saved views and the expiry calendar (+ iCalendar export)."""
from datetime import datetime, timedelta, UTC

import pytest

from app.services import expiry_calendar as C
from tests.conftest import token_for

CID = "route:payments:payments-api"
UID = "default/" + CID


@pytest.fixture
def op(settings):
    return token_for(settings, "olivia", ["operator"])


@pytest.fixture
def viewer(settings):
    return token_for(settings, "vera", ["viewer"])


# ------------------------------------------------------------------ search
def test_search_requires_login_and_min_length(client, viewer, refresh):
    assert client.get("/api/search?q=pay").status_code == 401
    r = client.get("/api/search?q=p", headers=viewer).json()
    assert all(g["total"] == 0 for g in r["groups"].values())
    assert client.get("/api/search?q=" + "x" * 101, headers=viewer).status_code == 422
    assert client.get("/api/search?q=pay&limit=11", headers=viewer).status_code == 422


def test_search_groups_cover_every_entity(client, admin, viewer, ctx, refresh):
    ctx.repo.entity_save("policy", {"id": "pay-pol", "name": "Payments policy", "mode": "Manual", "enabled": True})
    r = client.post("/api/requests", headers=admin, json={"cluster": "default", "certificate_id": CID, "issuer_id": "ca"})
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    g = client.get("/api/search?q=payments", headers=viewer).json()["groups"]
    assert UID in [i["uid"] for i in g["certificates"]["items"]]
    assert g["policies"]["items"][0]["id"] == "pay-pol"
    assert rid in [i["id"] for i in client.get(f"/api/search?q={rid}", headers=viewer).json()["groups"]["requests"]["items"]]
    assert g["requests"]["total"] >= 1
    assert client.get("/api/search?q=fake ca", headers=viewer).json()["groups"]["issuers"]["items"][0]["id"] == "ca"
    assert client.get("/api/search?q=default", headers=viewer).json()["groups"]["clusters"]["items"][0]["id"] == "default"


def test_search_matches_host_serial_owner_tag_and_ranks_exact_first(client, op, viewer, kube, refresh):
    rec = client.get("/api/certificates/" + UID, headers=viewer).json()
    by_host = client.get("/api/search?q=api.payments.apps", headers=viewer).json()["groups"]["certificates"]["items"]
    assert by_host and by_host[0]["uid"] == UID
    serial = rec["serial"]
    assert UID in [i["uid"] for i in client.get(f"/api/search?q={serial[:10].lower()}", headers=viewer).json()["groups"]["certificates"]["items"]]
    assert UID in [i["uid"] for i in client.get(f"/api/search?q={serial[:10].upper()}", headers=viewer).json()["groups"]["certificates"]["items"]]
    client.put(f"/api/certificates/{UID}/tags", headers=op, json={"tags": ["zebra-tag"]})
    client.put(f"/api/certificates/{UID}/owner-override", headers=op, json={"emails": ["zoe@corp.test"]})
    for needle in ("zebra-tag", "zoe@corp"):
        assert [i["uid"] for i in client.get("/api/search?q=" + needle, headers=viewer).json()["groups"]["certificates"]["items"]] == [UID]
    assert client.get("/api/search?q=payments-api", headers=viewer).json()["groups"]["certificates"]["items"][0]["name"] == "payments-api"


def test_search_caps_groups_and_exposes_no_secrets(client, admin, viewer, ctx, refresh):
    for i in range(12):
        ctx.repo.entity_save("policy", {"id": f"p{i}", "name": f"bulk policy {i}", "mode": "Manual"})
    ctx.repo.entity_save("issuer", {"id": "vault", "name": "Vault bulk", "type": "fake", "token": "SUPERSECRET"})
    r = client.get("/api/search?q=bulk&limit=3", headers=viewer)
    g = r.json()["groups"]
    assert g["policies"]["total"] == 12 and len(g["policies"]["items"]) == 3
    assert "SUPERSECRET" not in r.text and "token" not in str(g["issuers"])


# ------------------------------------------------------------------ views
FILT = {"status": "critical", "q": "pay"}


def make_view(client, h, **over):
    body = {"page": "certificates", "name": "Critical", "filters": FILT, **over}
    return client.post("/api/views", headers=h, json=body)


def test_view_crud_default_and_private_by_default(client, op, viewer, admin):
    r = make_view(client, op)
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["owner"] == "olivia" and v["shared"] is False and v["can_edit"] and v["filters"] == FILT
    assert client.get("/api/views?page=certificates", headers=op).json()[0]["id"] == v["id"]
    assert client.get("/api/views", headers=viewer).json() == []  # private to the owner
    assert client.get("/api/views", headers=admin).json() == []
    assert client.put(f"/api/views/{v['id']}", headers=viewer, json={"name": "x"}).status_code == 404
    assert client.put(f"/api/views/{v['id']}", headers=op, json={"name": "Renamed", "filters": {"kind": "Route"}}).json()["name"] == "Renamed"
    assert client.post("/api/views-default", headers=op, json={"page": "certificates", "view_id": v["id"]}).json()["view_id"] == v["id"]
    assert client.get("/api/views", headers=op).json()[0]["is_default"] is True
    assert client.post("/api/views-default", headers=op, json={"page": "audit", "view_id": v["id"]}).status_code == 422
    assert client.post("/api/views-default", headers=viewer, json={"page": "certificates", "view_id": v["id"]}).status_code == 404
    assert client.delete(f"/api/views/{v['id']}", headers=op).status_code == 200
    assert client.get("/api/views", headers=op).json() == []
    assert client.post("/api/views-default", headers=op, json={"page": "certificates", "view_id": None}).json()["view_id"] is None


def test_view_validation(client, op):
    assert make_view(client, op, name="  ").json()["code"] == "view.name_invalid"
    assert make_view(client, op, name="x" * 61).json()["code"] == "view.name_invalid"
    assert make_view(client, op, page="nope").json()["code"] == "view.page_invalid"
    assert make_view(client, op, filters={"bogus": "1"}).json()["code"] == "view.filter_unknown"
    assert make_view(client, op, filters={"tab": "needs"}).json()["code"] == "view.filter_unknown"  # belongs to another page
    assert make_view(client, op, filters={"q": "x" * 201}).json()["code"] == "view.filter_value_invalid"
    assert make_view(client, op, filters={"q": ["a"]}).json()["code"] == "view.filter_value_invalid"
    assert make_view(client, op, filters="x").json()["code"] == "view.filters_invalid"
    assert make_view(client, op, page="renewals", filters={"tab": "problems"}).status_code == 200
    assert make_view(client, op).status_code == 200
    assert make_view(client, op, name="critical").json()["code"] == "view.name_taken"  # case-insensitive per owner and page


def test_shared_views_permissions(client, admin, op, viewer, settings):
    assert make_view(client, op, name="Mine", shared=True).json()["code"] == "view.share_admin_only"
    mine = make_view(client, op, name="Mine").json()
    assert client.put(f"/api/views/{mine['id']}", headers=op, json={"shared": True}).status_code == 403
    sh = make_view(client, admin, name="Team view", shared=True).json()
    assert sh["shared"] is True
    for h in (op, viewer):
        listed = client.get("/api/views?page=certificates", headers=h).json()
        row = next(v for v in listed if v["id"] == sh["id"])
        assert row["can_edit"] is False and row["owner"] == "admin"
        assert client.put(f"/api/views/{sh['id']}", headers=h, json={"name": "hijack"}).status_code == 403
        assert client.delete(f"/api/views/{sh['id']}", headers=h).status_code == 403
        assert client.put(f"/api/views/{sh['id']}", headers=h, json={"shared": False}).status_code == 403
    # everybody can make a shared view their own default
    assert client.post("/api/views-default", headers=viewer, json={"page": "certificates", "view_id": sh["id"]}).status_code == 200
    # another administrator may edit and delete it; the owner too
    other_admin = token_for(settings, "root2", ["admin"])
    assert client.put(f"/api/views/{sh['id']}", headers=other_admin, json={"name": "Team view 2"}).status_code == 200
    assert client.put(f"/api/views/{sh['id']}", headers=admin, json={"shared": False}).status_code == 200
    assert client.get("/api/views", headers=viewer).json() == []
    assert client.delete(f"/api/views/{sh['id']}", headers=admin).status_code == 200
    assert client.get("/api/views", headers=op).json()[0]["id"] == mine["id"]


def test_views_need_login_and_are_audited(client, op, ctx):
    assert client.get("/api/views").status_code == 401
    assert client.post("/api/views", json={"page": "audit", "name": "x"}).status_code == 401
    v = make_view(client, op).json()
    client.delete(f"/api/views/{v['id']}", headers=op)
    acts = [r["action"] for r in ctx.repo.audit_read(20)]
    assert "view.created" in acts and "view.deleted" in acts


# ------------------------------------------------------------------ calendar
def day(offset):
    return (datetime.now(UTC) + timedelta(days=offset)).date().isoformat()


def test_calendar_buckets_urgency_and_filters(client, viewer, refresh):
    r = client.get(f"/api/calendar?from={day(-1)}&to={day(260)}&include=", headers=viewer)
    assert r.status_code == 200, r.text
    cal = r.json()
    names = {i["name"]: i for i in cal["items"]}
    assert {"payments-api", "shop-tls", "custom-default"} <= set(names)
    assert names["payments-api"]["urgency"] == "expiring" and names["payments-api"]["days_left"] in (9, 10)
    assert names["shop-tls"]["urgency"] == "ok"
    assert sum(b["count"] for b in cal["buckets"]) == cal["total"] == len(cal["items"])
    assert all(b["start"] == b["end"] for b in cal["buckets"])
    month = client.get(f"/api/calendar?from={day(0)}&to={day(260)}&group=month&include=", headers=viewer).json()
    assert sum(b["count"] for b in month["buckets"]) == month["total"]
    assert all(len(b["key"]) == 7 for b in month["buckets"])
    week = client.get(f"/api/calendar?from={day(0)}&to={day(30)}&group=week&include=", headers=viewer).json()
    assert all(datetime.fromisoformat(b["start"]).weekday() == 0 for b in week["buckets"])
    only = client.get(f"/api/calendar?from={day(0)}&to={day(260)}&q=shop-tls&include=", headers=viewer).json()
    assert [i["name"] for i in only["items"]] == ["shop-tls"]
    short = client.get(f"/api/calendar?from={day(0)}&to={day(5)}&include=", headers=viewer).json()
    assert short["total"] == 0


def test_calendar_urgency_follows_distance_from_today():
    today = datetime(2026, 11, 10).date()
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("UTC")
    recs = [{"uid": f"c/{i}", "kind": "Secret", "namespace": "n", "name": f"x{i}", "cluster": "c", "not_after": (datetime(2026, 11, 10, 12, tzinfo=tz) + timedelta(days=d)).isoformat(),
             "days_left": d, "status": "ok"} for i, d in enumerate((-2, 3, 20, 90))]
    cal = C.build(recs, [], [], today - timedelta(days=5), today + timedelta(days=100), tz, today, 30, "day", ())
    assert [i["urgency"] for i in cal["items"]] == ["expired", "critical", "expiring", "ok"]


def test_calendar_range_and_timezone_validation(client, viewer, refresh):
    for q in ("from=2026-13-01", "from=2026-05-02&to=2026-05-01", "from=2026-01-01&to=2028-01-01", "tz=Mars/Base", "group=year"):
        r = client.get("/api/calendar?" + q, headers=viewer)
        assert r.status_code == 422, q
    assert client.get("/api/calendar?from=2026-13-01", headers=viewer).json()["code"] == "calendar.range_invalid"
    assert client.get("/api/calendar").status_code == 401
    assert client.get("/api/calendar.ics").status_code == 401


def test_calendar_timezone_moves_the_day(ctx):
    from zoneinfo import ZoneInfo
    rec = {"uid": "c/1", "kind": "Secret", "namespace": "n", "name": "x", "cluster": "c", "not_after": "2026-11-20T22:30:00+00:00", "days_left": 10, "status": "ok"}
    for tzname, expected in (("UTC", "2026-11-20"), ("Europe/Istanbul", "2026-11-21")):
        tz = ZoneInfo(tzname)
        cal = C.build([rec], [], [], datetime(2026, 11, 1).date(), datetime(2026, 11, 30).date(), tz, datetime(2026, 11, 10).date(), 30, "day", ())
        assert cal["items"][0]["date"] == expected


def test_calendar_overlays_windows_freezes_and_pending_renewals(client, admin, viewer, ctx, refresh):
    start, end = day(0), day(30)
    ctx.repo.entity_save("policy", {"id": "win", "name": "Weekly window", "enabled": True, "mode": "Manual",
                                    "window": {"enabled": True, "cron": "0 2 * * 2", "duration_minutes": 120, "timezone": "UTC",
                                               "freeze": [{"from": f"{day(10)}T00:00:00+00:00", "to": f"{day(12)}T00:00:00+00:00"}]}})
    ctx.repo.entity_save("policy", {"id": "off", "name": "Disabled", "enabled": False, "mode": "Manual", "window": {"enabled": True, "cron": "0 3 * * *", "duration_minutes": 60, "timezone": "UTC"}})
    q = client.post("/api/requests", headers=admin, json={"cluster": "default", "certificate_id": CID, "issuer_id": "ca"}).json()
    ctx.repo.req_update(q["id"], status="Waiting", scheduled_for=f"{day(3)}T02:00:00+00:00")
    cal = client.get(f"/api/calendar?from={start}&to={end}&tz=UTC", headers=viewer).json()
    assert 3 <= len(cal["windows"]) <= 6 and {w["policy_id"] for w in cal["windows"]} == {"win"}
    assert all(datetime.fromisoformat(w["start"]).weekday() == 1 for w in cal["windows"])
    assert cal["freezes"] and cal["freezes"][0]["policy_id"] == "win"
    assert cal["renewals"][0]["id"] == q["id"] and cal["renewals"][0]["date"] == day(3)
    assert cal["renewals"][0]["name"] == "payments-api"
    bare = client.get(f"/api/calendar?from={start}&to={end}&include=", headers=viewer).json()
    assert bare["windows"] == [] and bare["renewals"] == []


# ------------------------------------------------------------------ iCalendar
def test_ics_text_escaping():
    assert C.ics_text("a;b,c\\d") == "a\\;b\\,c\\\\d"
    assert C.ics_text("line1\r\nline2\nline3\rx") == "line1\\nline2\\nline3\\nx"
    assert C.ics_text("x\x00y\x1bz w") == "xyzw"


def test_ics_folding_keeps_utf8_and_length():
    line = "SUMMARY:" + "ğüşiöç" * 30
    folded = C.fold(line)
    parts = folded.split("\r\n")
    assert all(len(p.encode()) <= 75 for p in parts)
    assert all(p.startswith(" ") for p in parts[1:])
    assert "".join([parts[0]] + [p[1:] for p in parts[1:]]) == line


def unfold(text):
    return text.replace("\r\n ", "")


def test_ics_export_is_valid_and_escaped(client, op, viewer, kube, refresh, ctx):
    ctx.repo.entity_save("policy", {"id": "win", "name": "Win; one, two", "enabled": True, "mode": "Manual", "window": {"enabled": True, "cron": "0 2 * * 2", "duration_minutes": 60, "timezone": "UTC"}})
    kube.routes[0]["metadata"]["annotations"] = {"certrotate.io/owner": "a@corp.test"}
    refresh()
    r = client.get(f"/api/calendar.ics?from={day(0)}&to={day(30)}", headers=viewer)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/calendar")
    assert "attachment" in r.headers["content-disposition"]
    body = r.content.decode()
    assert body.startswith("BEGIN:VCALENDAR\r\n") and body.endswith("END:VCALENDAR\r\n")
    assert "\n" not in body.replace("\r\n", "")
    assert all(len(line.encode()) <= 75 for line in body.split("\r\n"))
    text = unfold(body)
    assert text.count("BEGIN:VEVENT") == text.count("END:VEVENT") > 0
    assert "SUMMARY:Expires: payments/payments-api (Default)" in text or "SUMMARY:Expires: payments/payments-api" in text
    assert "DTSTART;VALUE=DATE:" in text and "Maintenance window: Win\\; one\\, two" in text
    assert "UID:exp-" in text and "DTSTAMP:" in text
    # stable UIDs
    again = unfold(client.get(f"/api/calendar.ics?from={day(0)}&to={day(30)}", headers=viewer).content.decode())
    assert sorted(x for x in text.split("\r\n") if x.startswith("UID:")) == sorted(x for x in again.split("\r\n") if x.startswith("UID:"))


def test_ics_cannot_be_injected_through_names(settings):
    from zoneinfo import ZoneInfo
    evil = "x\r\nEND:VEVENT\r\nBEGIN:VEVENT\r\nSUMMARY:pwned"
    rec = {"uid": "c/1", "kind": "Secret", "namespace": "ns", "name": evil, "cluster": "c", "cluster_name": "C;1", "not_after": "2026-11-20T10:00:00+00:00", "days_left": 5, "status": "critical", "owner": "o\r\nX-EVIL:1"}
    tz = ZoneInfo("UTC")
    cal = C.build([rec], [], [], datetime(2026, 11, 1).date(), datetime(2026, 11, 30).date(), tz, datetime(2026, 11, 10).date(), 30, "day", ())
    body = C.to_ics(cal)
    lines = unfold(body).split("\r\n")
    assert lines.count("BEGIN:VEVENT") == 1 and lines.count("END:VEVENT") == 1
    assert not any(ln.startswith(("SUMMARY:pwned", "X-EVIL")) for ln in lines)
