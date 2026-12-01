"""Request-lease fencing: a replica that loses its lease stops before the next side effect.

Runs on SQLite with the database flagged as shared (the lease table and code path are the same as PostgreSQL's)."""
import os
import time

import pytest

from app.services.engine import _Lease
from tests import conftest as C

CID = "route:payments:payments-api"


@pytest.fixture
def shared(ctx):
    ctx.repo.db.shared = True
    ctx.engine.lease_ttl = 3
    return ctx


def test_lease_is_renewed_while_the_handler_runs(shared):
    db = shared.repo.db
    lease = _Lease(db, "request:r1", "A", 0.9)
    assert lease.acquire()
    first = lease.held_until
    time.sleep(1.2)  # longer than the TTL: only renewal keeps it valid
    assert lease.held() and lease.held_until > first
    assert not db.lease_acquire("request:r1", "B", 1)
    lease.release()
    assert db.lease_acquire("request:r1", "B", 1)


def test_lease_expires_locally_when_renewals_fail(shared):
    db = shared.repo.db
    lease = _Lease(db, "request:r2", "A", 0.6)
    lease.acquire()
    db.run("DROP TABLE leases")  # the database becomes unusable: renewals raise
    time.sleep(0.9)
    assert not lease.held()  # stopped trusting itself exactly when the row would have expired
    lease.stop.set()


def test_stolen_lease_stops_the_old_owner_before_it_writes(shared, kube, refresh, monkeypatch):
    eng = shared.engine
    orig = C.FakeIssuer.submit
    state = {"submits": 0}

    def submit_and_get_robbed(self, csr_pem, hint):
        state["submits"] += 1
        rid = orig(self, csr_pem, hint)
        # while the CA call is in flight another replica takes the request over (our renewals could not reach the database)
        eng.repo.db.run("UPDATE leases SET holder='replica-B', expires_at=? WHERE name LIKE 'request:%'", (time.time() + 60,))
        time.sleep(1.4)  # > ttl/3: the renewal thread notices it lost the lease
        return rid
    monkeypatch.setattr(C.FakeIssuer, "submit", submit_and_get_robbed)
    req = eng.create_request("default", CID, "ayse", issuer_id="ca", mode="Auto")
    out = eng.advance(req["id"])
    # the CA's answer was recorded (it must not be lost) but nothing further happened under the lost lease
    assert out["status"] == "PendingCA" and state["submits"] == 1
    assert not kube.written
    # the new owner finishes the request; the certificate is written exactly once
    eng.repo.db.run("DELETE FROM leases WHERE name LIKE 'request:%'")
    assert eng.advance(req["id"])["status"] == "Active"
    assert len([w for w in kube.written if w[0] == "route"]) == 1 and state["submits"] == 1


def test_state_write_after_the_ca_answer_survives_a_short_database_error(shared, refresh, monkeypatch):
    eng = shared.engine
    req = eng.create_request("default", CID, "ayse", issuer_id="ca", mode="Auto")
    real, fails = eng.repo.req_update, {"n": 0}

    def flaky(rid, *a, **k):
        if k.get("issuer_request_id") and fails["n"] < 2:
            fails["n"] += 1
            raise RuntimeError("connection lost")
        return real(rid, *a, **k)
    monkeypatch.setattr(eng.repo, "req_update", flaky)
    out = eng.advance(req["id"])
    assert fails["n"] == 2 and out["status"] == "Active"


@pytest.mark.skipif(bool(os.environ.get("CERTROTATE_TEST_DATABASE_URL")), reason="about SQLite; the suite is running against PostgreSQL")
def test_fence_is_noop_on_sqlite(ctx, refresh):
    assert ctx.repo.db.shared is False
    ctx.engine._fence()  # does not raise
    assert ctx.engine.advance(ctx.engine.create_request("default", CID, "a", issuer_id="manual")["id"])["status"] == "PendingCA"


def test_leadership_is_not_trusted_after_the_lease_ran_out(tmp_path):
    from app.infra.repo import Repo
    from app.services.scheduler import Scheduler
    repo = Repo(str(tmp_path))
    repo.db.shared = True
    s = Scheduler(repo.db, lease_ttl=1)
    ran = []
    s.add("j", 3600, lambda: ran.append(1))
    s._heartbeat_once()
    assert s.leader and s.jobs["j"].run() and ran == [1]
    time.sleep(1.2)  # the heartbeat thread is stuck on a hung database call: leader flag is stale
    assert s.leader is True and s.jobs["j"].run() is False and ran == [1]
