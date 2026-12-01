"""Audit retention: old rows are archived (hashed + signed JSONL) and pruned without breaking the chain."""
import json
import os
from datetime import datetime, timedelta, UTC

import pytest

from app.config import Settings
from app.infra.repo import Repo
from app.services import audit_retention as AR

PG_URL = os.environ.get("DATABASE_URL_TEST", "")
pg = pytest.mark.skipif(not PG_URL, reason="DATABASE_URL_TEST not set")


def aged(repo, n_old, n_new, days_old=40):
    """n_old rows dated `days_old` days ago followed by n_new current rows, written through the real chain."""
    for i in range(n_old):
        repo.audit("old", "x.old", "c", str(i), n=i)
    # re-date the old rows; `at` is part of the hash body, so rebuild the chain properly
    rows = repo.db.all("SELECT * FROM audit ORDER BY seq")
    prev, base = "0" * 64, datetime.now(UTC) - timedelta(days=days_old)
    import hashlib
    from app.infra.db import dumps
    for i, r in enumerate(rows):
        at = (base + timedelta(minutes=i)).isoformat()
        body = dumps({"at": at, "actor": r["actor"], "action": r["action"], "cluster": r["cluster"], "cert": r["cert"], "details": json.loads(r["details"])})
        h = hashlib.sha256((prev + body).encode()).hexdigest()
        repo.db.run("UPDATE audit SET at=?, prev_hash=?, hash=? WHERE seq=?", (at, prev, h, r["seq"]))
        prev = h
    for i in range(n_new):
        repo.audit("new", "x.new", "c", str(i))


@pytest.fixture
def setup(tmp_path):
    repo = Repo(str(tmp_path / "db"))
    st = Settings(data_dir=str(tmp_path / "db"), audit_retention_days=30, audit_archive_dir=str(tmp_path / "arch"))
    return repo, st, tmp_path


def test_disabled_by_default_keeps_everything(tmp_path):
    repo = Repo(str(tmp_path))
    st = Settings(data_dir=str(tmp_path))
    assert st.audit_retention_days == 0
    aged(repo, 5, 2)
    assert AR.prune(repo, st)["archived"] == 0
    assert repo.audit_verify()["records"] == 7


def test_prune_archives_old_rows_and_chain_still_verifies(setup):
    repo, st, tmp = setup
    aged(repo, 6, 3)
    before = repo.audit_verify()
    assert before["ok"] and before["records"] == 9
    res = AR.prune(repo, st)
    assert res["archived"] == 6
    v = repo.audit_verify()
    assert v["ok"] is True
    assert v["archived"]["records"] == 6 and v["archived"]["through_seq"] == res["through_seq"]
    # 3 current rows + the audit.archived event written after pruning
    assert v["records"] == 4
    assert [r["action"] for r in repo.audit_read(10)][0] == "audit.archived"
    assert repo.audit_read(10, action="x.old") == []
    # new rows keep chaining
    repo.audit("a", "later")
    assert repo.audit_verify()["ok"]
    # the archive proves the pruned rows and matches the checkpoint
    path = os.path.join(st.audit_archive_dir, res["archive"])
    trailer = AR.verify_archive(repo, path)
    assert trailer["count"] == 6 and trailer["last_hash"] == repo.audit_anchor()["hash"]
    assert oct(os.stat(path).st_mode & 0o777) == "0o600"
    # second run: nothing left to do, idempotent
    assert AR.prune(repo, st)["archived"] == 0


def test_second_prune_chains_from_first_checkpoint(setup):
    repo, st, _ = setup
    aged(repo, 4, 2)
    AR.prune(repo, st)
    # age the remaining rows so they fall out of the retention window too
    first = AR.prune(repo, st, at=datetime.now(UTC) + timedelta(days=100))
    assert first["archived"] >= 2
    v = repo.audit_verify()
    assert v["ok"] and v["archived"]["records"] == 4 + first["archived"]
    assert len(repo.db.all("SELECT * FROM audit_checkpoint")) == 2
    repo.audit("a", "after")
    assert repo.audit_verify()["ok"]


def test_newest_row_survives_even_when_everything_is_old(setup):
    repo, st, _ = setup
    aged(repo, 3, 0)
    res = AR.prune(repo, st)
    assert res["archived"] == 2
    assert repo.db.one("SELECT COUNT(*) AS n FROM audit")["n"] >= 1
    assert repo.audit_verify()["ok"]


def test_tampered_archive_and_tampered_chain_are_detected(setup):
    repo, st, _ = setup
    aged(repo, 4, 1)
    res = AR.prune(repo, st)
    path = os.path.join(st.audit_archive_dir, res["archive"])
    text = open(path).read()
    open(path, "w").write(text.replace('"old"', '"mallory"', 1))
    with pytest.raises(AR.ArchiveError):
        AR.verify_archive(repo, path)
    # deleting a remaining row breaks verification
    repo.db.run("DELETE FROM audit WHERE seq=(SELECT MIN(seq) FROM audit)")
    assert repo.audit_verify()["ok"] is False


def test_checkpoint_hash_tampering_is_detected(setup):
    repo, st, _ = setup
    aged(repo, 4, 1)
    AR.prune(repo, st)
    assert repo.audit_verify()["ok"]
    repo.db.run("UPDATE audit_checkpoint SET hash=?", ("f" * 64,))
    assert repo.audit_verify()["ok"] is False


def test_broken_chain_refuses_to_archive(setup):
    repo, st, _ = setup
    aged(repo, 4, 1)
    repo.db.run("UPDATE audit SET actor='evil' WHERE seq=2")
    with pytest.raises(AR.ArchiveError):
        AR.prune(repo, st)
    assert repo.db.one("SELECT COUNT(*) AS n FROM audit")["n"] == 5 and not repo.db.all("SELECT * FROM audit_checkpoint")


def test_unwritable_archive_dir_deletes_nothing(setup, tmp_path):
    repo, st, _ = setup
    aged(repo, 4, 1)
    blocker = tmp_path / "file"
    blocker.write_text("x")
    st.audit_archive_dir = str(blocker / "sub")
    with pytest.raises(OSError):
        AR.prune(repo, st)
    assert repo.db.one("SELECT COUNT(*) AS n FROM audit")["n"] == 5


def test_rows_not_yet_exported_are_kept(setup):
    repo, st, _ = setup
    aged(repo, 6, 1)
    repo.kv_set("audit_export", {"webhook_enabled": True, "webhook_url": "http://x"}, kind="audit_export")
    repo.kv_set("audit_export_cursor", 2)
    res = AR.prune(repo, st)
    assert res["archived"] == 2 and res["through_seq"] == 2
    assert repo.audit_verify()["ok"]


def test_api_retention_state_and_verify_after_pruning(app, ctx, client, admin):
    ctx.settings.audit_retention_days = 30
    ctx.settings.audit_archive_dir = os.path.join(ctx.settings.data_dir, "arch")
    r = client.get("/api/audit/retention", headers=admin).json()
    assert r["enabled"] is True and r["retention_days"] == 30 and r["archived_records"] == 0 and r["job"]["name"] == "audit-retention"
    aged(ctx.repo, 5, 2)
    ctx.scheduler.jobs["audit-retention"].run(force=True)
    r = client.get("/api/audit/retention", headers=admin).json()
    assert r["archived_records"] >= 5 and r["last_archive"] and r["job"]["last_error"] is None
    v = client.get("/api/audit/verify", headers=admin).json()
    assert v["ok"] is True and v["archived"]["records"] >= 5
    assert client.get("/api/audit/retention").status_code in (401, 403)


@pg
def test_pg_prune_and_verify(tmp_path):
    import psycopg
    with psycopg.connect(PG_URL, autocommit=True) as c:
        c.execute("DROP SCHEMA public CASCADE")
        c.execute("CREATE SCHEMA public")
    os.makedirs(tmp_path / "d")
    repo = Repo(str(tmp_path / "d"), database_url=PG_URL)
    st = Settings(data_dir=str(tmp_path / "d"), audit_retention_days=30, audit_archive_dir=str(tmp_path / "arch"))
    aged(repo, 6, 3)
    assert AR.prune(repo, st)["archived"] == 6
    v = repo.audit_verify()
    assert v["ok"] and v["archived"]["records"] == 6
    repo.audit("a", "x")
    assert repo.audit_verify()["ok"]
