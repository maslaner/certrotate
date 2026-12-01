import hashlib
from datetime import datetime, timedelta, UTC

from ..adapters.targets import target_for
from ..adapters.targets.platform import wait_operators
from ..domain import certs
from ..infra.verify import handshake_matches, served_leaf


def prev_name(cid):
    return "certrotate-prev-" + hashlib.sha1(cid.encode(), usedforsecurity=False).hexdigest()[:12]


class ApplyOutcome:
    def __init__(self, status, verified=None, detail="", restarted=None):
        self.status, self.verified, self.detail, self.restarted = status, verified, detail, restarted or []


class Applier:
    def __init__(self, settings, sleep, fetch=None):
        self.settings = settings
        self.sleep = sleep
        self.fetch = fetch or served_leaf
        self.operator_settle = 30
        self.operator_poll = 15
        self.clock = None

    def _wait(self, kube, rec):
        ops = rec.get("operators") or []
        if not ops:
            return True, ""
        timeout = (25 if "kube-apiserver" in ops else 10) * 60
        kw = {"clock": self.clock} if self.clock else {}
        return wait_operators(kube, ops, timeout, self.operator_settle, self.operator_poll, sleep=self.sleep, **kw)

    def save_previous(self, kube, cluster, rec, current, namespace):
        keep_until = (datetime.now(UTC) + timedelta(days=self.settings.retention_days)).isoformat()
        kube.ensure_namespace(namespace)
        kube.apply_secret(namespace, prev_name(rec["id"]), {k: certs.b64e(v or "") for k, v in current.items()},
                          annotations={"certrotate.io/certificate": rec["id"], "certrotate.io/serial": rec["serial"], "certrotate.io/keep-until": keep_until}, labels={"app": "certrotate"})
        return {"serial": rec["serial"], "secret": prev_name(rec["id"]), "keep_until": keep_until}

    def restart_consumers(self, kube, rec):
        done = []
        if rec["kind"] != "Secret":
            return done
        stamp = datetime.now(UTC).isoformat()
        for kind, name in kube.consumers_of_secret(rec["namespace"], rec["name"]):
            try:
                kube.restart_workload(kind, rec["namespace"], name, stamp)
                done.append(f"{kind}/{name}")
            except Exception:
                pass
        return done

    def write(self, kube, rec, bundle):
        target_for(rec).write(kube, rec, bundle)

    def verify(self, rec, leaf_serial, retries, timeout, delay):
        endpoint = rec.get("verify")
        if not endpoint:
            return None, "no verification endpoint; skipped"
        return handshake_matches(endpoint, leaf_serial, timeout, retries, delay, self.settings.verify_connect_host or None, fetch=self.fetch, sleep=self.sleep)

    def restore(self, kube, rec, previous_bundle):
        self.write(kube, rec, previous_bundle)
        ok, detail = self._wait(kube, rec)
        return ok, detail
