"""Notes, tags and owner override: storage, permissions, precedence, notifications, XSS payloads."""
import pytest

from app.services import annotations as A
from tests.conftest import token_for

CID = "route:payments:payments-api"
UID = "default/" + CID
SHOP = "default/secret:shop:shop-tls"
XSS = '<img src=x onerror=alert(1)><script>alert(2)</script>'


@pytest.fixture
def op(settings):
    return token_for(settings, "olivia", ["operator"])


@pytest.fixture
def viewer(settings):
    return token_for(settings, "vera", ["viewer"])


@pytest.fixture
def approver(settings):
    return token_for(settings, "anna", ["approver"])


def cert(client, h, uid=UID):
    return client.get("/api/certificates/" + uid, headers=h).json()


def test_permission_matrix(client, admin, op, viewer, approver, refresh):
    url = f"/api/certificates/{UID}"
    for h in (viewer, approver):
        assert client.get(url + "/annotations", headers=h).status_code == 200
        assert client.put(url + "/tags", headers=h, json={"tags": ["x1"]}).status_code == 403
        assert client.post(url + "/notes", headers=h, json={"text": "hi"}).status_code == 403
        assert client.put(url + "/owner-override", headers=h, json={"team": "ops"}).status_code == 403
        assert client.delete(url + "/owner-override", headers=h).status_code == 403
    for h in (op, admin):
        assert client.put(url + "/tags", headers=h, json={"tags": ["x1"]}).status_code == 200
    assert client.get(url + "/annotations").status_code == 401
    assert client.put(url + "/tags", json={"tags": ["x1"]}).status_code == 401


def test_unknown_certificate_is_404(client, op, refresh):
    assert client.put("/api/certificates/default/route:nope:nope/tags", headers=op, json={"tags": []}).status_code == 404
    assert client.get("/api/certificates/default/route:nope:nope/annotations", headers=op).status_code == 404


def test_tags_validated_normalised_and_limited(client, op, refresh):
    url = f"/api/certificates/{UID}/tags"
    r = client.put(url, headers=op, json={"tags": ["Prod", " pci ", "prod", "team:payments"]})
    assert r.status_code == 200 and r.json()["tags"] == ["prod", "pci", "team:payments"]
    for bad in (["-x"], ["a b"], ["a" * 33], [XSS], ["x;y"], [""], [{"a": 1}], "prod"):
        r = client.put(url, headers=op, json={"tags": bad})
        assert r.status_code == 422, bad
        assert r.json()["code"].startswith("annotation.")
    assert client.put(url, headers=op, json={"tags": [f"t{i}" for i in range(11)]}).json()["code"] == "annotation.tags_too_many"
    assert client.put(url, headers=op, json={"tags": [f"t{i}" for i in range(10)]}).status_code == 200
    assert cert(client, op)["tags"] == [f"t{i}" for i in range(10)]


def test_notes_history_author_limits_and_plain_text(client, op, admin, viewer, refresh):
    url = f"/api/certificates/{UID}/notes"
    n = client.post(url, headers=op, json={"text": "  checked with the app team\nnext step: renew  "}).json()
    assert n["by"] == "olivia" and n["text"] == "checked with the app team\nnext step: renew" and n["at"]
    x = client.post(url, headers=admin, json={"text": XSS}).json()
    assert x["text"] == XSS  # stored verbatim as plain text; the UI uses textContent
    notes = client.get(f"/api/certificates/{UID}/annotations", headers=viewer).json()["notes"]
    assert [m["by"] for m in notes] == ["olivia", "admin"]
    assert cert(client, viewer)["notes"][1]["text"] == XSS
    assert client.post(url, headers=op, json={"text": "   "}).json()["code"] == "annotation.note_empty"
    assert client.post(url, headers=op, json={"text": "x" * 1001}).json()["code"] == "annotation.note_too_long"
    assert client.post(url, headers=op, json={"text": 5}).status_code == 422
    clean = client.post(url, headers=op, json={"text": "a\x00b\x1bc‮d"}).json()["text"]
    assert clean == "abcd"
    # only the author or an administrator deletes
    other = token_for(client.app.state.ctx.settings, "oscar", ["operator"])
    assert client.delete(f"{url}/{n['id']}", headers=other).status_code == 403
    assert client.delete(f"{url}/{n['id']}", headers=op).status_code == 200
    assert client.delete(f"{url}/{x['id']}", headers=admin).status_code == 200
    assert client.delete(f"{url}/{x['id']}", headers=admin).status_code == 404


def test_notes_are_capped(client, op, refresh, ctx):
    for i in range(A.MAX_NOTES):
        A.add_note(ctx.repo, "default", CID, f"n{i}", "olivia")
    r = client.post(f"/api/certificates/{UID}/notes", headers=op, json={"text": "one more"})
    assert r.status_code == 422 and r.json()["code"] == "annotation.notes_full"


def test_owner_override_when_nothing_found_in_the_cluster(client, op, viewer, refresh):
    assert cert(client, viewer)["owner_source"] in ("discovered", "none")
    r = client.put(f"/api/certificates/{UID}/owner-override", headers=op, json={"emails": ["alice@corp.test", "bob@corp.test"], "team": "payments"})
    assert r.status_code == 200
    c = cert(client, viewer)
    assert c["owner_emails"] == ["alice@corp.test", "bob@corp.test"] and c["owner_team"] == "payments" and c["owner_source"] == "override"
    assert c["owner_override"]["applied"] and c["owner_override"]["by"] == "olivia"
    inv = {i["uid"]: i for i in client.get("/api/certificates", headers=viewer).json()}[UID]
    assert inv["owner_emails"] == ["alice@corp.test", "bob@corp.test"]
    assert client.get("/api/certificates?owner=alice@corp.test", headers=viewer).json()[0]["uid"] == UID
    assert client.delete(f"/api/certificates/{UID}/owner-override", headers=op).status_code == 200
    assert cert(client, viewer)["owner_override"] is None


@pytest.mark.parametrize("body", [{}, {"emails": ["nope"]}, {"emails": ["a@b.cc\r\nBcc: e@x.zz"]}, {"emails": [f"u{i}@corp.test" for i in range(11)]}, {"team": "<b>x</b>"}, {"emails": "x", "team": ""}, {"emails": [5]}])
def test_owner_override_validation(client, op, refresh, body):
    r = client.put(f"/api/certificates/{UID}/owner-override", headers=op, json=body)
    assert r.status_code == 422 and r.json()["code"].startswith("annotation.owner")


def test_annotation_owner_wins_unless_forced(client, op, kube, refresh, ctx):
    kube.routes[0]["metadata"]["annotations"] = {"certrotate.io/owner": "ayse@corp.test", "certrotate.io/owner-team": "found-team"}
    refresh()
    ov = {"emails": ["override@corp.test"], "team": "override-team"}
    client.put(f"/api/certificates/{UID}/owner-override", headers=op, json=ov)
    c = cert(client, op)
    assert c["owner_emails"] == ["ayse@corp.test"] and c["owner_team"] == "found-team" and c["owner_source"] == "annotation"
    assert c["owner_override"]["applied"] is False
    client.put(f"/api/certificates/{UID}/owner-override", headers=op, json={**ov, "force": True})
    c = cert(client, op)
    assert c["owner_emails"] == ["override@corp.test"] and c["owner_team"] == "override-team" and c["owner_source"] == "override" and c["owner"] == "override@corp.test"
    # only the missing field is filled without force
    client.put(f"/api/certificates/{UID}/owner-override", headers=op, json=ov)
    kube.routes[0]["metadata"]["annotations"] = {"certrotate.io/owner": "ayse@corp.test"}
    refresh()
    c = cert(client, op)
    assert c["owner_emails"] == ["ayse@corp.test"] and c["owner_team"] == "override-team"


def test_override_feeds_notifier_and_engine(client, op, ctx, refresh):
    seen = []
    ctx.notifier.emit = lambda event, c, **kw: seen.append((event, c)) or 0
    client.put(f"/api/certificates/{UID}/owner-override", headers=op, json={"emails": ["alice@corp.test"], "team": "payments"})
    ctx.notifier.scan_expiry(ctx.manager)
    hit = next(c for e, c in seen if c["name"] == "payments-api")
    assert hit["owner_emails"] == ["alice@corp.test"] and hit["owner_team"] == "payments"
    seen.clear()
    rec = ctx.manager.get("default").discovery.get(CID)
    ctx.engine._emit("rotation_failed", {"cluster": "default", "cid": CID, "id": "rq-1"}, rec, detail="x")
    assert seen and seen[0][1]["owner_emails"] == ["alice@corp.test"]
    # the cluster is never written
    assert ctx.manager.get("default").kube.written == []


def test_tag_filter_search_export_and_tag_list(client, op, viewer, refresh):
    client.put(f"/api/certificates/{UID}/tags", headers=op, json={"tags": ["pci", "prod"]})
    client.put(f"/api/certificates/{SHOP}/tags", headers=op, json={"tags": ["prod"]})
    assert [i["uid"] for i in client.get("/api/certificates?tag=pci", headers=viewer).json()] == [UID]
    assert {i["uid"] for i in client.get("/api/certificates?tag=PROD", headers=viewer).json()} == {UID, SHOP}
    assert client.get("/api/certificates?q=pci", headers=viewer).json()[0]["uid"] == UID
    assert client.get("/api/tags", headers=viewer).json() == [{"tag": "prod", "count": 2}, {"tag": "pci", "count": 1}]
    csv = client.get("/api/reports/inventory.csv", headers=viewer).text
    assert "tags" in csv.splitlines()[0] and "pci; prod" in csv


def test_changes_are_audited(client, op, refresh, ctx):
    url = f"/api/certificates/{UID}"
    client.put(url + "/tags", headers=op, json={"tags": ["a1"]})
    n = client.post(url + "/notes", headers=op, json={"text": "secret text must stay out of the audit log"}).json()
    client.put(url + "/owner-override", headers=op, json={"team": "ops"})
    client.delete(url + f"/notes/{n['id']}", headers=op)
    client.delete(url + "/owner-override", headers=op)
    rows = ctx.repo.audit_read(50, cert=CID)
    actions = [r["action"] for r in rows]
    for a in ("annotation.tags", "annotation.note_added", "annotation.owner_set", "annotation.note_deleted", "annotation.owner_cleared"):
        assert a in actions
    assert all(r["actor"] == "olivia" for r in rows if r["action"].startswith("annotation."))
    assert "secret text" not in str(rows)
    # unchanged tags are not logged twice
    client.put(url + "/tags", headers=op, json={"tags": ["a1"]})
    assert [r["action"] for r in ctx.repo.audit_read(50, cert=CID)].count("annotation.tags") == 1
