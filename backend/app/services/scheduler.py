import logging
import threading
import time
import uuid
from datetime import datetime, timedelta, UTC

log = logging.getLogger("certrotate.scheduler")


class Job:
    def __init__(self, name, interval, fn, gate=None):
        self.name, self.interval, self.fn, self.gate = name, interval, fn, gate
        self.last_run = self.last_ok = self.last_error = self.next_run = None
        self.runs = self.failures = 0
        self.running = False
        self.lock = threading.Lock()

    def run(self, force=False):
        if not force and self.gate and not self.gate():
            return False  # another replica is the scheduler leader
        if not self.lock.acquire(blocking=False):
            return False
        self.running = True
        self.last_run = datetime.now(UTC).isoformat()
        try:
            self.fn()
            self.last_ok, self.last_error = self.last_run, None
        except Exception as e:
            self.failures += 1
            self.last_error = str(e)[:300]
            log.exception("job %s failed", self.name)
        finally:
            self.runs += 1
            self.running = False
            self.lock.release()
        return True

    def info(self):
        return {"name": self.name, "interval_seconds": self.interval, "last_run": self.last_run, "last_ok": self.last_ok, "last_error": self.last_error,
                "next_run": self.next_run, "runs": self.runs, "failures": self.failures, "running": self.running}


LEADER_LEASE = "scheduler-leader"


class Scheduler:
    """Runs periodic jobs. With a shared database (PostgreSQL) only the replica holding the
    `scheduler-leader` lease runs jobs; the lease is renewed by a heartbeat thread and expires
    after `lease_ttl` seconds if the leader dies, so another replica takes over."""

    def __init__(self, db=None, lease_ttl=30):
        self.jobs = {}
        self.stop = threading.Event()
        self.threads = []
        self.db = db if db is not None and getattr(db, "shared", False) else None
        self.lease_ttl = lease_ttl
        self.instance = uuid.uuid4().hex[:12]
        self.leader = self.db is None  # single-process: always the leader
        self.leader_until = float("inf") if self.db is None else 0.0  # leadership is only trusted until the lease it rests on may have run out

    def is_leader(self):
        return self.leader and time.time() < self.leader_until

    def add(self, name, interval, fn, everywhere=False):
        """everywhere=True runs on every replica (per-process in-memory refresh); otherwise leader only."""
        self.jobs[name] = Job(name, interval, fn, gate=None if everywhere else self.is_leader)

    def _heartbeat_once(self):
        try:
            t0 = time.time()
            self.leader = self.db.lease_acquire(LEADER_LEASE, self.instance, self.lease_ttl)
            self.leader_until = t0 + self.lease_ttl if self.leader else 0.0
        except Exception:
            log.exception("leader lease renewal failed")
            self.leader = False  # cannot prove leadership: do not run jobs

    def _heartbeat(self):
        while not self.stop.is_set():
            self._heartbeat_once()
            if self.stop.wait(self.lease_ttl / 3):
                return

    def _loop(self, job):
        first = True
        while not self.stop.is_set():
            if not first:
                job.next_run = (datetime.now(UTC) + timedelta(seconds=job.interval)).isoformat()
                if self.stop.wait(job.interval):
                    return
            first = False
            job.run()

    def start(self):
        if self.db:
            self._heartbeat_once()
            t = threading.Thread(target=self._heartbeat, name="scheduler-leader", daemon=True)
            t.start()
            self.threads.append(t)
        for job in self.jobs.values():
            t = threading.Thread(target=self._loop, args=(job,), name=f"job-{job.name}", daemon=True)
            t.start()
            self.threads.append(t)

    def shutdown(self):
        self.stop.set()
        if self.db and self.leader:
            try:
                self.db.lease_release(LEADER_LEASE, self.instance)
            except Exception:
                pass
            self.leader = False

    def run_now(self, name):
        job = self.jobs.get(name)
        if not job:
            return None
        threading.Thread(target=lambda: job.run(force=True), daemon=True).start()
        return True

    def status(self):
        return [j.info() for j in self.jobs.values()]
