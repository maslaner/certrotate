import os
import time
from dataclasses import dataclass, field
from typing import Callable

from .config import Settings
from .infra.repo import Repo
from .services import audit_export, auth, clusters, engine as engine_mod, metrics, notifier, scheduler

LDAP_DEFAULTS = {"enabled": False, "url": "", "start_tls": False, "verify": True, "ca_pem": "", "bind_dn": "", "bind_password": "", "user_base": "",
                 "user_filter": "(&(objectClass=person)(sAMAccountName={username}))", "group_attr": "memberOf", "display_attr": "displayName",
                 "nested_groups": False, "group_base": "",
                 "admin_groups": [], "approver_groups": [], "operator_groups": [], "viewer_groups": []}


@dataclass
class AppContext:
    settings: Settings
    repo: Repo
    manager: clusters.ClusterManager
    engine: engine_mod.Engine
    notifier: notifier.Notifier
    counters: metrics.Counters
    exporter: audit_export.AuditExporter
    scheduler: scheduler.Scheduler
    throttle: auth.Throttle
    ldap_factory: Callable
    started_at: float = field(default_factory=time.time)

    def ldap_cfg(self):
        stored = self.repo.kv_get("ldap", None, kind="ldap")
        s = self.settings
        if stored is None:
            cfg = {**LDAP_DEFAULTS, "enabled": s.auth_mode == "ldap" and bool(s.ldap_url), "url": s.ldap_url, "start_tls": s.ldap_start_tls, "verify": s.ldap_verify, "bind_dn": s.ldap_bind_dn,
                   "bind_password": s.ldap_bind_password, "user_base": s.ldap_user_base, "user_filter": s.ldap_user_filter, "group_attr": s.ldap_group_attr, "display_attr": s.ldap_display_attr,
                   "admin_groups": s.ldap_admin_groups, "approver_groups": s.ldap_approver_groups, "operator_groups": s.ldap_operator_groups, "viewer_groups": s.ldap_viewer_groups, "from_env": True}
        else:
            cfg = {**LDAP_DEFAULTS, **stored}
        cfg["ca_file"] = self._ldap_ca(cfg)
        return cfg

    def _ldap_ca(self, cfg):
        if not cfg.get("ca_pem"):
            return self.settings.ldap_ca_file
        d = os.path.join(self.settings.data_dir, "ca")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "ldap.pem")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(cfg["ca_pem"])
        return path

    def auth_mode(self):
        return "ldap" if self.ldap_cfg().get("enabled") else "local"
