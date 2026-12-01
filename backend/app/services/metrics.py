import threading
import time
from collections import Counter

from prometheus_client.core import CollectorRegistry, CounterMetricFamily, GaugeMetricFamily


class Counters:
    def __init__(self):
        self.lock = threading.Lock()
        self.rotations = Counter()
        self.notifications = Counter()
        self.discovery_seconds = {}
        self.discovery_success = {}

    def rotation(self, cluster, result):
        with self.lock:
            self.rotations[(cluster, result)] += 1

    def notification(self, channel_type, result):
        with self.lock:
            self.notifications[(channel_type, result)] += 1

    def discovered(self, cluster, seconds):
        with self.lock:
            self.discovery_seconds[cluster] = seconds
            self.discovery_success[cluster] = time.time()


class Collector:
    def __init__(self, manager, repo, counters):
        self.manager, self.repo, self.counters = manager, repo, counters

    def renewal_families(self):
        return _renewal_families_for(self)

    def collect(self):
        expiry = GaugeMetricFamily("certrotate_certificate_expiry_seconds", "Seconds until the certificate expires", labels=["cluster", "namespace", "name", "kind"])
        totals = GaugeMetricFamily("certrotate_certificates_total", "Certificates by health status", labels=["cluster", "status"])
        up = GaugeMetricFamily("certrotate_cluster_up", "1 when the last discovery of the cluster succeeded", labels=["cluster"])
        phases = GaugeMetricFamily("certrotate_rotation_requests", "Rotation requests by phase", labels=["cluster", "phase"])
        dur = GaugeMetricFamily("certrotate_discovery_duration_seconds", "Duration of the last discovery", labels=["cluster"])
        last = GaugeMetricFamily("certrotate_discovery_last_success_timestamp_seconds", "Unix time of the last successful discovery", labels=["cluster"])
        now = time.time()
        for c in self.manager.items.values():
            up.add_metric([c.id], 1 if c.discovery and not c.error and c.discovery.last_run else 0)
            if not c.discovery:
                continue
            counts = Counter()
            for r in c.discovery.list():
                counts[r["status"]] += 1
                if r.get("not_after"):
                    from datetime import datetime
                    secs = datetime.fromisoformat(r["not_after"]).timestamp() - now
                    expiry.add_metric([c.id, r["namespace"], r["name"], r["kind"]], secs)
            for status in ("ok", "expiring", "critical", "expired", "invalid"):
                totals.add_metric([c.id, status], counts.get(status, 0))
            by_phase = Counter(r["status"] for r in self.repo.req_list(cluster=c.id, limit=1000))
            for ph, n in by_phase.items():
                phases.add_metric([c.id, ph], n)
            if c.id in self.counters.discovery_seconds:
                dur.add_metric([c.id], self.counters.discovery_seconds[c.id])
                last.add_metric([c.id], self.counters.discovery_success[c.id])
        yield from (expiry, totals, up, phases, dur, last)
        yield from self.renewal_families()
        rot = CounterMetricFamily("certrotate_rotation", "Rotation outcomes", labels=["cluster", "result"])
        for (cl, res), n in list(self.counters.rotations.items()):
            rot.add_metric([cl, res], n)
        yield rot
        notif = CounterMetricFamily("certrotate_notifications", "Notification deliveries", labels=["channel_type", "result"])
        for (ct, res), n in list(self.counters.notifications.items()):
            notif.add_metric([ct, res], n)
        yield notif


def _renewal_families_for(collector):
    from . import renewal_metrics
    ratio = GaugeMetricFamily("certrotate_renewal_success_ratio", "Share of finished renewals that ended Active in the window", labels=["window", "cluster"])
    rb = GaugeMetricFamily("certrotate_renewal_rollback_ratio", "Share of finished renewals that were rolled back in the window", labels=["window", "cluster"])
    done = GaugeMetricFamily("certrotate_renewals_finished", "Finished renewals in the window by result", labels=["window", "cluster", "result"])
    tti = GaugeMetricFamily("certrotate_renewal_time_to_issue_seconds", "Time from request to issued certificate", labels=["window", "cluster", "quantile"])
    tta = GaugeMetricFamily("certrotate_renewal_time_to_active_seconds", "Time from request to active (applied and verified) certificate", labels=["window", "cluster", "quantile"])
    mttr = GaugeMetricFamily("certrotate_renewal_mttr_seconds", "Mean time from a failed renewal to the next successful one", labels=["window"])
    try:
        reqs = collector.repo.req_list(limit=5000)
    except Exception:
        return []
    names = {c.id for c in collector.manager.items.values()}
    report = renewal_metrics.compute(reqs, ())
    for w, data in report.items():
        w_label = f"{w}d"
        groups = [("all", data["overall"])] + [(row["key"], row) for row in data["by_cluster"] if row["key"] in names]
        for cluster, g in groups:
            if g["success_rate"] is None:
                continue
            ratio.add_metric([w_label, cluster], g["success_rate"])
            rb.add_metric([w_label, cluster], g["rollback_rate"])
            for result, key in (("succeeded", "succeeded"), ("failed", "failed"), ("rolled_back", "rolled_back")):
                done.add_metric([w_label, cluster, result], g[key])
            for fam, key in ((tti, "time_to_issue"), (tta, "time_to_active")):
                for qn, qk in (("0.5", "median"), ("0.95", "p95")):
                    if g[key][qk] is not None:
                        fam.add_metric([w_label, cluster, qn], g[key][qk])
        if data["mttr"]["mean"] is not None:
            mttr.add_metric([w_label], data["mttr"]["mean"])
    return [ratio, rb, done, tti, tta, mttr]


def registry_for(manager, repo, counters):
    reg = CollectorRegistry()
    reg.register(Collector(manager, repo, counters))
    return reg
