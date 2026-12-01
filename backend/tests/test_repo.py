import sqlite3

import pytest

from app.infra.repo import Repo


@pytest.fixture
def repo(tmp_path):
    return Repo(str(tmp_path))


def test_secrets_are_encrypted_on_disk_and_masked_in_views(repo, tmp_path):
    saved = repo.entity_save("cluster", {"name": "Prod", "mode": "token", "api_server": "https://x", "token": "super-secret-token", "ca_pem": "CA-PEM-DATA"})
    raw = sqlite3.connect(tmp_path / "certrotate.db").execute("SELECT data FROM entities").fetchone()[0]
    assert "super-secret-token" not in raw and "CA-PEM-DATA" not in raw and "enc:" in raw
    assert repo.entity_get("cluster", saved["id"])["token"] == "super-secret-token"
    masked = repo.mask("cluster", repo.entity_get("cluster", saved["id"]))
    assert "token" not in masked and masked["has_token"] is True


def test_update_keeps_secret_when_blank(repo):
    e = repo.entity_save("cluster", {"name": "A", "token": "t1"})
    repo.entity_save("cluster", {"name": "A2", "token": ""}, e["id"])
    got = repo.entity_get("cluster", e["id"])
    assert got["token"] == "t1" and got["name"] == "A2"
    repo.entity_save("cluster", {"token": "t2"}, e["id"])
    assert repo.entity_get("cluster", e["id"])["token"] == "t2"


def test_ldap_kv_sealed(repo, tmp_path):
    repo.kv_set("ldap", {"url": "ldaps://x", "bind_password": "pw-123"}, kind="ldap")
    raw = sqlite3.connect(tmp_path / "certrotate.db").execute("SELECT value FROM kv WHERE key='ldap'").fetchone()[0]
    assert "pw-123" not in raw
    assert repo.kv_get("ldap", kind="ldap")["bind_password"] == "pw-123"


def test_key_from_env_and_wrong_key_fails(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet
    k1, k2 = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    r1 = Repo(str(tmp_path), k1)
    r1.entity_save("cluster", {"name": "A", "token": "t"})
    with pytest.raises(ValueError):
        Repo(str(tmp_path), k2).entity_list("cluster")


def test_audit_chain_detects_tampering(repo, tmp_path):
    for i in range(5):
        repo.audit("ayse", "login", note=i)
    assert repo.audit_verify() == {"ok": True, "records": 5, "head": repo.audit_verify()["head"]}
    db = sqlite3.connect(tmp_path / "certrotate.db")
    db.execute("UPDATE audit SET actor='mallory' WHERE seq=3")
    db.commit()
    v = repo.audit_verify()
    assert v["ok"] is False and v["broken_at"] == 3


def test_audit_chain_detects_deletion(repo, tmp_path):
    for i in range(4):
        repo.audit("a", "x", i=i)
    db = sqlite3.connect(tmp_path / "certrotate.db")
    db.execute("DELETE FROM audit WHERE seq=2")
    db.commit()
    assert repo.audit_verify()["ok"] is False


def test_audit_filters(repo):
    repo.audit("ayse", "rotated", "c1", "route:a:b", serial="1")
    repo.audit("veli", "login")
    assert len(repo.audit_read(cluster="c1")) == 1
    assert repo.audit_read(actor="veli")[0]["action"] == "login"
    assert repo.audit_read(action="rot*")[0]["certificate"] == "route:a:b"
    assert repo.audit_read(text="serial")[0]["actor"] == "ayse"
    assert [r["seq"] for r in repo.audit_after(1)] == [2]


def test_request_lifecycle_and_timeline(repo):
    r = repo.req_create("c1", "route:a:b", "Requested", requested_by="ayse", note="start")
    r = repo.req_update(r["id"], status="PendingCA", note="sent", issuer_request_id="9")
    r = repo.req_update(r["id"], status="PendingCA", poll_errors=1)
    assert [t["phase"] for t in r["timeline"]] == ["Requested", "PendingCA"]
    assert repo.req_list(statuses=["PendingCA"])[0]["issuer_request_id"] == "9"
    assert repo.req_list(cluster="zzz") == []


def test_state_merge_and_notification_dedupe(repo):
    repo.state_update("c1", "x", phase="Active", serial="1")
    repo.state_update("c1", "x", error=None)
    assert repo.state_get("c1", "x")["serial"] == "1" and repo.state_all("c1").keys() == {"x"}
    assert not repo.notif_seen("k")
    repo.notif_mark("k")
    assert repo.notif_seen("k")
