"""Database dialect tests.

The lease and migration tests run on SQLite. Tests marked `pg` need a real server and are skipped unless
DATABASE_URL_TEST is set, e.g.
  docker run -d --rm -p 127.0.0.1:55432:5432 -e POSTGRES_PASSWORD=pw -e POSTGRES_DB=certrotate postgres:16-alpine
  DATABASE_URL_TEST=postgresql://postgres:pw@127.0.0.1:55432/certrotate make test
The target database is wiped (DROP SCHEMA public CASCADE) before every pg test: use a throwaway database.
"""
import os
import threading
import time

import pytest

from app.infra.db import MIGRATIONS, is_postgres_url
from app.infra.repo import Repo
from app.services.scheduler import Scheduler

PG_URL = os.environ.get("DATABASE_URL_TEST", "")
pg = pytest.mark.skipif(not PG_URL, reason="DATABASE_URL_TEST not set")


@pytest.fixture
def pgurl():
    import psycopg
    with psycopg.connect(PG_URL, autocommit=True) as c:
        c.execute("DROP SCHEMA public CASCADE")
        c.execute("CREATE SCHEMA public")
    return PG_URL


def test_url_detection():
    assert is_postgres_url("postgresql://u@h/db") and is_postgres_url("postgres://u@h/db")
    assert not is_postgres_url("") and not is_postgres_url("sqlite:///x")


def test_sqlite_records_migrations_and_leases(tmp_path):
    repo = Repo(str(tmp_path))
    db = repo.db
    assert db.dialect == "sqlite" and db.shared is False
    assert db.schema_version() == MIGRATIONS[-1][0]
    Repo(str(tmp_path))  # re-open is idempotent
    assert len(db.all("SELECT * FROM schema_migrations")) == len(MIGRATIONS)
    assert db.lease_acquire("x", "a", 30) is True
    assert db.lease_acquire("x", "b", 30) is False
    assert db.lease_acquire("x", "a", 30) is True  # renew
    db.lease_release("x", "b")  # not the holder: no effect
    assert db.lease_acquire("x", "b", 30) is False
    db.lease_release("x", "a")
    assert db.lease_acquire("x", "b", 30) is True
    assert db.lease_acquire("y", "a", -1) is True and db.lease_acquire("y", "b", 30) is True  # expired lease is taken over


def test_sqlite_scheduler_is_always_leader(tmp_path):
    s = Scheduler(Repo(str(tmp_path)).db)
    assert s.leader is True and s.db is None


@pg
def test_pg_repo_roundtrip_and_secrets(pgurl, tmp_path):
    repo = Repo(str(tmp_path), secret_key="x" * 43 + "=", database_url=pgurl)
    assert repo.db.dialect == "postgres" and repo.db.shared
    saved = repo.entity_save("cluster", {"name": "Prod", "token": "tok"})
    raw = repo.db.one("SELECT data FROM entities")["data"]
    assert "tok" not in raw.replace("token", "") and "enc:" in raw
    assert repo.entity_get("cluster", saved["id"])["token"] == "tok"
    assert repo.entity_delete("cluster", saved["id"]) is True and repo.entity_delete("cluster", saved["id"]) is False
    repo.kv_set("k", {"a": 1})
    repo.kv_set("k", {"a": 2})
    assert repo.kv_get("k") == {"a": 2}
    repo.notif_mark("n1")
    repo.notif_mark("n1")
    assert repo.notif_seen("n1") and not repo.notif_seen("n2")
    repo.notif_log("ev", "ch", "slack", "subj", "ok")
    assert repo.notif_history()[0]["event"] == "ev"
    assert not os.path.exists(os.path.join(tmp_path, "certrotate.db"))


@pg
def test_pg_requests_state_and_audit(pgurl, tmp_path):
    repo = Repo(str(tmp_path), database_url=pgurl)
    rq = repo.req_create("c1", "cert1", "Requested", note="hi", foo=1)
    assert rq["timeline"][0]["note"] == "hi"
    up = repo.req_update(rq["id"], status="Issued", note="done", bar=2)
    assert up["status"] == "Issued" and up["bar"] == 2 and len(up["timeline"]) == 2
    assert [r["id"] for r in repo.req_list(cluster="c1", statuses=["Issued", "Failed"])] == [rq["id"]]
    assert repo.state_update("c1", "cert1", a=1)["a"] == 1
    assert repo.state_update("c1", "cert1", b=2)["a"] == 1
    assert repo.state_all("c1")["cert1"]["b"] == 2
    repo.audit("alice", "cert.rotate", "c1", "cert1", why="Test")
    repo.audit("bob", "cert.view", "c1", "cert2")
    assert repo.audit_verify()["ok"] and repo.audit_verify()["records"] == 2
    assert [a["actor"] for a in repo.audit_read(action="cert.*")] == ["bob", "alice"]
    assert len(repo.audit_read(text="TEST")) == 1  # case-insensitive like SQLite
    assert repo.audit_after(1)[0]["actor"] == "bob"


@pg
def test_pg_concurrent_writers_from_two_replicas(pgurl, tmp_path):
    a, b = Repo(str(tmp_path), database_url=pgurl), Repo(str(tmp_path), database_url=pgurl)
    errors = []

    def work(repo, tag):
        try:
            for i in range(15):
                repo.audit(tag, "x", "c", str(i))
                repo.state_update("c", "shared", **{f"{tag}{i}": i})
        except Exception as e:  # pragma: no cover
            errors.append(e)

    ts = [threading.Thread(target=work, args=(r, t)) for r, t in ((a, "a"), (b, "b"))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors
    assert a.audit_verify() == {"ok": True, "records": 30, "head": a.audit_verify()["head"]}  # hash chain unbroken across replicas
    assert len(b.state_get("c", "shared")) == 30 + 1  # 30 fields + updated_at: no lost updates


@pg
def test_pg_migrations_are_idempotent_and_concurrent(pgurl, tmp_path):
    out = []
    ts = [threading.Thread(target=lambda: out.append(Repo(str(tmp_path), database_url=pgurl))) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(out) == 4
    assert len(out[0].db.all("SELECT * FROM schema_migrations")) == len(MIGRATIONS)


@pg
def test_pg_leases_and_cross_lock(pgurl, tmp_path):
    a, b = Repo(str(tmp_path), database_url=pgurl).db, Repo(str(tmp_path), database_url=pgurl).db
    assert a.lease_acquire("l", "A", 30) and not b.lease_acquire("l", "B", 30)
    a.lease_release("l", "A")
    assert b.lease_acquire("l", "B", 30)
    order = []
    with a.cross_lock("m"):
        t = threading.Thread(target=lambda: (b.cross_lock("m").__enter__(), order.append("b")))
        t.start()
        time.sleep(0.4)
        assert order == []  # blocked while a holds it
        order.append("a")
    t.join(5)
    assert order == ["a", "b"]


@pg
def test_pg_scheduler_single_leader_and_failover(pgurl, tmp_path):
    ra, rb = Repo(str(tmp_path), database_url=pgurl), Repo(str(tmp_path), database_url=pgurl)
    s1, s2 = Scheduler(ra.db, lease_ttl=1), Scheduler(rb.db, lease_ttl=1)
    ran = []
    s1.add("j", 3600, lambda: ran.append(1))
    s2.add("j", 3600, lambda: ran.append(2))
    s2.add("everywhere", 3600, lambda: ran.append("e"), everywhere=True)
    s1._heartbeat_once()
    s2._heartbeat_once()
    assert (s1.leader, s2.leader) == (True, False)
    s1.jobs["j"].run()
    s2.jobs["j"].run()
    s2.jobs["everywhere"].run()
    assert ran == [1, "e"]
    time.sleep(1.2)  # leader "dies" (no renewal): lease expires
    s2._heartbeat_once()
    assert s2.leader
    s2.jobs["j"].run()
    assert ran == [1, "e", 2]
    s2.leader = True
    s2.shutdown()
    s1._heartbeat_once()
    assert s1.leader


@pg
def test_pg_app_boots_and_reports_database(pgurl, tmp_path):
    from fastapi.testclient import TestClient
    from app.config import Settings
    from app.main import create_app
    st = Settings(auth_mode="local", local_admin_password="s3cret", jwt_secret="x" * 32, data_dir=str(tmp_path), database_url=pgurl, kube_mode="none")
    with TestClient(create_app(st, background=False)) as c:
        assert c.get("/api/ready").json() == {"status": "ready"}


@pg
def test_literal_percent_in_statement_text_is_not_a_placeholder(pgurl, tmp_path):
    repo = Repo(str(tmp_path), database_url=pgurl)
    repo.db.run("INSERT INTO leases(name,holder,expires_at) VALUES('request:a','h',1)")
    assert repo.db.run("UPDATE leases SET holder='z' WHERE name LIKE 'request:%'").rowcount == 1
    assert repo.db.one("SELECT holder FROM leases WHERE name LIKE ?", ("request:%",))["holder"] == "z"
