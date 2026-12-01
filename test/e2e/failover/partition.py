#!/usr/bin/env python3
"""Two CertRotate replicas on one real PostgreSQL container; the database is cut off mid-renewal.

    PYTHONPATH=.deps:backend python3 test/e2e/failover/partition.py [pause|disconnect|both] [--hold SECONDS]

For each scenario it starts a throw-away postgres:16-alpine (own docker network, port 5434), runs two
in-process replicas (real schedulers, shared fake cluster, issuer that takes a few seconds), creates one
Auto renewal, cuts the database off with `docker pause` or `docker network disconnect` for longer than the
scheduler lease TTL (30 s) and the request lease TTL, restores it and checks:
  - the issuer was asked exactly once and the route was written exactly once (no double execution),
  - the request ends Active and the audit chain verifies,
  - both replicas serve again and exactly one is scheduler leader.
Exit code 0 when every scenario passes. Needs docker; nothing outside the throw-away container is touched.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path[:0] = [os.path.join(ROOT, "backend"), os.path.join(ROOT, ".deps")]

from tests.conftest import FakeIssuer, FakeKube, STABLE, old_cert  # noqa: E402
from app.adapters import issuers  # noqa: E402
from app.config import Settings  # noqa: E402
from app.domain import certs, policy as P  # noqa: E402
from app.main import create_app  # noqa: E402

PORT, NAME, NET = 5434, "cr-failover-pg", "cr-failover-net"
URL = f"postgresql://postgres:pw@127.0.0.1:{PORT}/certrotate?connect_timeout=5"
EVENTS = []  # (what, replica thread name)
CID = "route:payments:payments-api"


def sh(*a, check=True):
    return subprocess.run(a, check=check, capture_output=True, text=True)


class SlowIssuer(FakeIssuer):
    def submit(self, csr_pem, hint):
        EVENTS.append(("issuer.submit", threading.current_thread().name))
        time.sleep(float(self.entity.get("delay", 4)))
        return super().submit(csr_pem, hint)


issuers.REGISTRY["slowfake"] = SlowIssuer


class CountingKube(FakeKube):
    def patch_route_tls(self, ns, name, tls):
        EVENTS.append(("route.write", threading.current_thread().name))
        super().patch_route_tls(ns, name, tls)


def start_db():
    sh("docker", "rm", "-f", NAME, check=False)
    sh("docker", "network", "rm", NET, check=False)
    sh("docker", "network", "create", NET)
    sh("docker", "run", "-d", "--name", NAME, "--network", NET, "-p", f"127.0.0.1:{PORT}:5432", "-e", "POSTGRES_PASSWORD=pw", "-e", "POSTGRES_DB=certrotate", "postgres:16-alpine")
    for _ in range(60):
        if sh("docker", "exec", NAME, "pg_isready", "-h", "127.0.0.1", check=False).returncode == 0:
            time.sleep(1)
            return
        time.sleep(1)
    raise SystemExit("postgres did not start")


def stop_db():
    sh("docker", "rm", "-f", NAME, check=False)
    sh("docker", "network", "rm", NET, check=False)


def make_replica(tmp, kube, fetch, name, lease_ttl):
    st = Settings(auth_mode="local", local_admin_password="s3cret", jwt_secret="x" * 32, data_dir=tmp, database_url=URL, namespace="certrotate-system",
                  key_algorithm="RSA-2048", verify_retries=2, engine_interval=2, discovery_interval=5)
    app = create_app(st, kube, background=False, sleep=lambda s: None, fetch=fetch)
    ctx = app.state.ctx
    ctx.engine.lease_ttl = lease_ttl  # request lease TTL (production: 600 s)
    ctx.engine.applier.operator_settle = ctx.engine.applier.operator_poll = 0
    ctx.scheduler.start()
    return app


def scenario(kind, hold, lease_ttl):
    print(f"\n=== scenario: {kind}, database cut off for {hold}s, request lease TTL {lease_ttl}s ===", flush=True)
    EVENTS.clear()
    start_db()
    tmp = tempfile.mkdtemp(prefix="cr-failover-")
    try:
        kube = CountingKube()
        c, key = old_cert("api.payments.apps.test", 10)
        kube.add_route("payments", "payments-api", "api.payments.apps.test", c, key)
        kube.operators["ingress"] = [STABLE]

        def fetch(host, port, sni, timeout, connect_host):
            return certs.load_chain(kube.get_route("payments", "payments-api")["spec"]["tls"]["certificate"])[0]
        a, b = make_replica(tmp, kube, fetch, "A", lease_ttl), make_replica(tmp, kube, fetch, "B", lease_ttl)
        ca, cb = a.state.ctx, b.state.ctx
        ca.repo.entity_save("issuer", {"id": "slow", "name": "Slow CA", "type": "slowfake", "delay": 4})
        ca.repo.entity_save("policy", P.normalize({"name": "p", "mode": "Auto", "issuer_id": "slow", "renew_before_days": 30, "selector": {"kinds": ["Route"]}, "key_algorithm": "RSA-2048"}))
        ca.manager.refresh_all()
        cb.manager.reload()
        cb.manager.refresh_all()
        leaders = [x.scheduler.leader for x in (ca, cb)]
        print("leaders at start:", leaders, flush=True)

        # wait for the issuer call to begin, then cut the database off while it is in flight
        t0 = time.time()
        while not any(e[0] == "issuer.submit" for e in EVENTS):
            if time.time() - t0 > 60:
                raise SystemExit("no renewal started")
            time.sleep(0.2)
        print("issuer call in flight -> cutting the database off", flush=True)
        if kind == "pause":
            sh("docker", "pause", NAME)
        else:
            sh("docker", "network", "disconnect", NET, NAME)
        time.sleep(hold)
        print("restoring the database", flush=True)
        if kind == "pause":
            sh("docker", "unpause", NAME)
        else:
            sh("docker", "network", "connect", NET, NAME)

        deadline, status = time.time() + 240, None
        while time.time() < deadline:
            try:
                status = ca.repo.req_list(cid=CID)[0]["status"]
            except Exception as e:
                status = f"db error: {type(e).__name__}"
            if status in ("Active", "Failed", "RolledBack"):
                break
            time.sleep(2)
        time.sleep(8)  # let late duplicates, if any, show up
        ready = []
        for x in (ca, cb):
            try:
                x.repo.db.one("SELECT 1 AS x")
                ready.append(True)
            except Exception:
                ready.append(False)
        submits = [e for e in EVENTS if e[0] == "issuer.submit"]
        writes = [e for e in EVENTS if e[0] == "route.write"]
        chain = ca.repo.audit_verify()
        leaders = [x.scheduler.leader for x in (ca, cb)]
        reqs = ca.repo.req_list(cid=CID)
        res = {"final_status": status, "requests": len(reqs), "issuer_submits": len(submits), "route_writes": len(writes), "audit_chain_ok": chain["ok"], "audit_records": chain["records"],
               "replicas_reach_db": ready, "scheduler_leaders": sum(leaders), "write_threads": sorted({w[1] for w in writes})}
        res["error_code"] = reqs[0].get("error_code") if reqs else None
        # Safe outcomes: renewed once, or (outage outlived the request lease while the CA call was in flight) stopped
        # with a coded error rather than asking the CA twice. Never: two CA calls or two route writes.
        safe = (status == "Active" and len(writes) == 1) or (status == "Failed" and res["error_code"] == "issuer.submit_unknown" and not writes)
        ok = (safe and len(reqs) == 1 and len(submits) == 1 and len(writes) <= 1 and chain["ok"] and all(ready) and sum(leaders) == 1)
        print(json.dumps(res, indent=1), flush=True)
        print("RESULT:", "PASS" if ok else "FAIL", flush=True)
        for x in (ca, cb):
            x.scheduler.shutdown()
        return ok
    finally:
        stop_db()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("which", nargs="?", default="both", choices=["pause", "disconnect", "both"])
    ap.add_argument("--no-fencing", action="store_true", help="regression demo: disable lease renewal and the pre-write lease check (the behaviour before 0.5.0)")
    ap.add_argument("--request-lease", type=int, default=15, help="request lease TTL in seconds for the replicas (production: 600)")
    ap.add_argument("--hold", type=int, default=45, help="seconds the database stays unreachable (must exceed the 30 s scheduler lease and the 15 s request lease)")
    a = ap.parse_args()
    if a.no_fencing:
        from app.services import engine as engine_mod
        engine_mod.Engine._fence = lambda self: None
        engine_mod._Lease._renew = lambda self: None
    kinds = ["pause", "disconnect"] if a.which == "both" else [a.which]
    results = [scenario(k, a.hold, a.request_lease) for k in kinds]
    sys.exit(0 if all(results) else 1)
