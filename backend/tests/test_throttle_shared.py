"""Login throttle: in-memory on SQLite, persisted in the database when it is shared between replicas."""
import os
import time

import pytest

from app.infra.repo import Repo
from app.services.auth import Throttle

PG_URL = os.environ.get("DATABASE_URL_TEST", "")
pg = pytest.mark.skipif(not PG_URL, reason="DATABASE_URL_TEST not set")


def test_sqlite_throttle_stays_in_memory(tmp_path):
    repo = Repo(str(tmp_path))
    t = Throttle(db=repo.db)
    assert t.db is None
    for _ in range(5):
        t.fail("1.2.3.4|bob")
    assert t.blocked("1.2.3.4|bob") and t.retry_after("1.2.3.4|bob") > 0
    assert repo.db.one("SELECT COUNT(*) AS n FROM login_failures")["n"] == 0
    t.reset("1.2.3.4|bob")
    assert not t.blocked("1.2.3.4|bob")


def test_failures_are_shared_between_two_throttles_on_a_shared_db(tmp_path):
    # Exercise the shared code path on SQLite by flagging the database as shared (what PostgreSQL reports).
    repo = Repo(str(tmp_path))
    repo.db.shared = True
    a, b = Throttle(db=repo.db), Throttle(db=repo.db)
    assert a.db is repo.db
    for _ in range(5):
        a.fail("ip|u")
    assert not b.blocked("user|bob")
    assert b.blocked("ip|u") is False  # the ip| ceiling is 30, not 5
    for _ in range(5):
        a.fail("9.9.9.9|bob")
    assert b.blocked("9.9.9.9|bob") and b.retry_after("9.9.9.9|bob") > 0  # b never saw a failure itself
    b.reset("9.9.9.9|bob")
    assert not a.blocked("9.9.9.9|bob")


def test_window_expiry_and_prefix_limits_on_shared_db(tmp_path):
    repo = Repo(str(tmp_path))
    repo.db.shared = True
    a, b = Throttle(window=1, db=repo.db), Throttle(window=1, db=repo.db)
    for _ in range(10):
        a.fail("user|bob")
    assert b.blocked("user|bob")
    time.sleep(1.1)
    assert not b.blocked("user|bob")


def test_database_outage_falls_back_to_memory(tmp_path):
    repo = Repo(str(tmp_path))
    repo.db.shared = True
    t = Throttle(db=repo.db)
    repo.db.run("DROP TABLE login_failures")  # every shared query now fails
    for _ in range(5):
        t.fail("1.1.1.1|x")
    assert t.blocked("1.1.1.1|x")  # still enforced per replica, never open


@pg
def test_pg_throttle_holds_across_replicas(tmp_path):
    import psycopg
    with psycopg.connect(PG_URL, autocommit=True) as c:
        c.execute("DROP SCHEMA public CASCADE")
        c.execute("CREATE SCHEMA public")
    ra, rb = Repo(str(tmp_path), database_url=PG_URL), Repo(str(tmp_path), database_url=PG_URL)
    a, b = Throttle(db=ra.db), Throttle(db=rb.db)
    assert a.db is not None
    for _ in range(3):
        a.fail("1.2.3.4|eve")
    for _ in range(2):
        b.fail("1.2.3.4|eve")
    # 3 failures on replica A plus 2 on B reach the limit of 5 on both
    assert a.blocked("1.2.3.4|eve") and b.blocked("1.2.3.4|eve")
    assert Throttle(db=rb.db).blocked("1.2.3.4|eve")  # a replica that restarted still sees them
    a.reset("1.2.3.4|eve")
    assert not b.blocked("1.2.3.4|eve")
