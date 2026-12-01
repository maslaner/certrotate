"""SQLite -> PostgreSQL migration tool. The copy tests need DATABASE_URL_TEST (a throwaway database)."""
import os
import subprocess
import sys

import pytest

from app.infra.repo import Repo
from app.tools import migrate as M

PG_URL = os.environ.get("DATABASE_URL_TEST", "")
pg = pytest.mark.skipif(not PG_URL, reason="DATABASE_URL_TEST not set")
KEY = "x" * 43 + "="


def seeded(path):
    repo = Repo(str(path), secret_key=KEY)
    repo.kv_set("report_last", "2026-09")
    repo.kv_set("ldap", {"url": "ldaps://x", "bind_password": "pw"}, kind="ldap")
    repo.entity_save("cluster", {"name": "Prod", "token": "tok-123"})
    repo.entity_save("issuer", {"name": "Vault", "type": "vault"})
    repo.state_update("c1", "cert1", phase="Active")
    rq = repo.req_create("c1", "cert1", "Requested", note="hi", note_code="timeline.submitted", note_params={"issuer": "Vault"})
    repo.req_update(rq["id"], status="Issued", note="x")
    for i in range(40):
        repo.audit("alice", "cert.rotate", "c1", f"cert{i}", n=i, text="ğüşiçö ünicode")
    repo.notif_mark("n1")
    repo.notif_log("expiry", "slack", "slack", "subject", "sent")
    repo.notif_log("expiry", "mail", "email", "subject", "failed", "boom")
    return repo


@pytest.fixture
def pgclean():
    import psycopg
    with psycopg.connect(PG_URL, autocommit=True) as c:
        c.execute("DROP SCHEMA public CASCADE")
        c.execute("CREATE SCHEMA public")
    return PG_URL


def test_rejects_non_postgres_target_and_missing_source(tmp_path):
    with pytest.raises(M.MigrationError):
        M.migrate(str(tmp_path), "sqlite:///x")
    with pytest.raises(M.MigrationError):
        M.migrate(str(tmp_path / "nope"), "postgresql://u@127.0.0.1:1/db")
    r = subprocess.run([sys.executable, "-m", "app.tools.migrate", "--from-sqlite", str(tmp_path), "--to", "mysql://x"], capture_output=True, text=True,
                       env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})
    assert r.returncode == 1 and "postgresql://" in r.stderr


@pg
def test_dry_run_changes_nothing(tmp_path, pgclean):
    seeded(tmp_path)
    out = []
    res = M.migrate(str(tmp_path), pgclean, dry_run=True, log=out.append)
    assert res["dry_run"] and res["source"]["audit"] == 40 and res["source_chain"]["ok"]
    assert any("dry run" in line for line in out)
    import psycopg
    with psycopg.connect(pgclean) as c:
        assert c.execute("SELECT to_regclass('kv')").fetchone()[0] is None  # not even the schema was created


@pg
def test_full_copy_keeps_audit_chain_secrets_and_sequences(tmp_path, pgclean):
    src = seeded(tmp_path)
    before = src.audit_verify()
    res = M.migrate(str(tmp_path), pgclean, log=lambda s: None)
    assert res["ok"] and res["target"]["audit"] == 40 and res["chain"]["ok"]
    os.makedirs(tmp_path / "unused")
    dst = Repo(str(tmp_path / "unused"), secret_key=KEY, database_url=pgclean)
    after = dst.audit_verify()
    assert after == before  # same record count and the same head hash
    assert dst.kv_get("report_last") == "2026-09"
    assert dst.kv_get("ldap", kind="ldap")["bind_password"] == "pw"  # still decryptable with the same key
    assert dst.entity_list("cluster")[0]["token"] == "tok-123"
    assert [e["name"] for e in dst.entity_list("issuer")] == ["Vault"]
    rq = dst.req_list()[0]
    assert rq["status"] == "Issued" and rq["timeline"][0]["code"] == "timeline.submitted"
    assert dst.state_get("c1", "cert1")["phase"] == "Active"
    assert dst.notif_seen("n1") and [n["result"] for n in dst.notif_history()] == ["failed", "sent"]
    assert dst.audit_read(1)[0]["text"] == "ğüşiçö ünicode"
    # sequences were advanced: new rows continue the chain instead of colliding on seq
    dst.audit("bob", "after.migration")
    dst.notif_log("expiry", "slack", "slack", "again", "sent")
    assert dst.audit_verify()["ok"] and dst.audit_verify()["records"] == 41


@pg
def test_non_empty_target_is_refused_unless_forced(tmp_path, pgclean):
    seeded(tmp_path)
    M.migrate(str(tmp_path), pgclean, log=lambda s: None)
    with pytest.raises(M.MigrationError, match="not empty"):
        M.migrate(str(tmp_path), pgclean, log=lambda s: None)
    with pytest.raises(M.MigrationError, match="not empty"):
        M.migrate(str(tmp_path), pgclean, dry_run=True, log=lambda s: None)  # dry run reports the same refusal
    res = M.migrate(str(tmp_path), pgclean, force=True, log=lambda s: None)
    assert res["target"]["audit"] == 40 and res["chain"]["ok"]  # replaced, not appended


@pg
def test_broken_source_chain_is_refused(tmp_path, pgclean):
    src = seeded(tmp_path)
    src.db.run("UPDATE audit SET actor='evil' WHERE seq=5")
    src.db.conn.close()
    with pytest.raises(M.MigrationError, match="broken"):
        M.migrate(str(tmp_path), pgclean, log=lambda s: None)


@pg
def test_migrates_archived_audit_with_checkpoint(tmp_path, pgclean):
    from app.config import Settings
    from app.services import audit_retention as AR
    from tests.test_audit_retention import aged
    repo = Repo(str(tmp_path), secret_key=KEY)
    aged(repo, 6, 3)
    AR.prune(repo, Settings(data_dir=str(tmp_path), audit_retention_days=30, audit_archive_dir=str(tmp_path / "arch")))
    before = repo.audit_verify()
    assert before["ok"] and "archived" in before
    M.migrate(str(tmp_path), pgclean, log=lambda s: None)
    os.makedirs(tmp_path / "u")
    dst = Repo(str(tmp_path / "u"), secret_key=KEY, database_url=pgclean)
    assert dst.audit_verify() == before


@pg
def test_cli_end_to_end(tmp_path, pgclean):
    seeded(tmp_path)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    r = subprocess.run([sys.executable, "-m", "app.tools.migrate", "--from-sqlite", str(tmp_path), "--to", pgclean], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    assert "target audit chain: ok" in r.stdout and "done" in r.stdout
    r = subprocess.run([sys.executable, "-m", "app.tools.migrate", "--from-sqlite", str(tmp_path), "--to", pgclean], capture_output=True, text=True, env=env)
    assert r.returncode == 1 and "not empty" in r.stderr
