import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from ..infra.kube import KubeClient, spec_from_settings
from ..infra.repo import Scoped
from .discovery import Discovery

log = logging.getLogger("certrotate")


@dataclass
class Cluster:
    id: str
    name: str
    source: str
    kube: Any = None
    discovery: Any = None
    state: Any = None
    error: str = ""
    spec: dict = field(default_factory=dict)
    scope: str = ""


class ClusterManager:
    def __init__(self, settings, repo, kube_factory=None, default_kube=None, counters=None):
        self.settings, self.repo = settings, repo
        self.kube_factory = kube_factory or KubeClient
        self.default_kube = default_kube
        self.counters = counters
        self.items = {}
        self.lock = threading.RLock()

    def spec_for(self, entry):
        spec = {"mode": entry.get("mode", "token"), "api_server": entry.get("api_server", ""), "token": entry.get("token", ""), "context": entry.get("context", ""), "kubeconfig_text": entry.get("kubeconfig_text", "")}
        if entry.get("ca_pem"):
            d = os.path.join(self.settings.data_dir, "ca")
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, f"cluster-{entry['id']}.pem")
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(entry["ca_pem"])
            spec["ca_file"] = path
        return spec

    def _make(self, cid, name, source, spec=None, kube=None, scope_label=""):
        c = Cluster(cid, name, source, spec=spec or {}, scope=scope_label)
        try:
            c.kube = kube or self.kube_factory(spec)
        except Exception as e:
            c.error = str(e)
            return c
        c.state = Scoped(self.repo, cid)
        settings = self.settings
        if scope_label:
            import dataclasses
            settings = dataclasses.replace(self.settings, managed_label=scope_label)
        c.discovery = Discovery(c.kube, c.state, settings)
        return c

    def reload(self):
        with self.lock:
            fresh = {}
            s = self.settings
            if self.default_kube is not None:
                fresh["default"] = self._make("default", "default", "env", kube=self.default_kube)
            elif s.kube_mode in ("incluster", "kubeconfig") or (s.kube_mode == "token" and s.kube_token) or \
                    (s.kube_mode == "auto" and (s.kube_token or s.kubeconfig or os.path.exists("/var/run/secrets/kubernetes.io/serviceaccount/token"))):
                fresh["default"] = self._make("default", "default", "env", spec=spec_from_settings(s))
            for entry in self.repo.entity_list("cluster"):
                old = self.items.get(entry["id"])
                spec = self.spec_for(entry)
                if old and old.source == "ui" and old.spec == spec and old.kube and old.scope == entry.get("scope_label", ""):
                    old.name = entry["name"]
                    fresh[entry["id"]] = old
                else:
                    fresh[entry["id"]] = self._make(entry["id"], entry["name"], "ui", spec=spec, scope_label=entry.get("scope_label", ""))
            self.items = fresh

    def get(self, cid):
        return self.items.get(cid)

    def active(self):
        return [c for c in self.items.values() if c.discovery]

    def refresh_one(self, c):
        t0 = time.time()
        try:
            c.discovery.refresh()
            c.error = ""
            if self.counters:
                self.counters.discovered(c.id, time.time() - t0)
            return True
        except Exception as e:
            c.error = str(e)[:300]
            log.error("discovery failed for %s: %s", c.id, e)
            return False

    def refresh_all(self):
        failed = []
        for c in self.active():
            if not self.refresh_one(c):
                failed.append(c)
        return failed

    def describe(self):
        out = []
        for c in self.items.values():
            d = c.discovery
            out.append({"id": c.id, "name": c.name, "source": c.source, "server": c.kube.server() if c.kube else "", "mode": getattr(c.kube, "mode", None),
                        "error": c.error or (d.last_error if d else "") or "", "last_run": d.last_run if d else None, "certificates": len(d.items) if d else 0, "scope_label": c.scope})
        return out
