import logging
import threading
from urllib.parse import urlparse
from datetime import datetime, UTC

from ..domain import certs, classify, findings as findings_mod, owners as owners_mod

log = logging.getLogger("certrotate.discovery")

IGNORE = "certrotate.io/ignore"
OWNER = "certrotate.io/owner"
CRITICAL_NS = {"openshift-config", "openshift-ingress", "openshift-image-registry", "openshift-kube-apiserver", "openshift-authentication"}
TRANSIENT = {"PendingCA", "Issued", "AwaitingApproval", "Applying", "Verifying", "Failed", "RolledBack", "Waiting"}


def cert_id(kind, ns, name):
    return f"{kind.lower()}:{ns}:{name}"


def status_of(days_left, warn_days):
    if days_left < 0:
        return "expired"
    if days_left <= 7:
        return "critical"
    if days_left <= warn_days:
        return "expiring"
    return "ok"


def pick_host(hosts, sans):
    for h in hosts:
        if h and not h.startswith("*"):
            return h
    for s in sans:
        if s.startswith("DNS:") and not s.startswith("DNS:*"):
            return s[4:]
    return None


class Discovery:
    def __init__(self, kube, store, settings):
        self.kube = kube
        self.store = store
        self.settings = settings
        self.items = {}
        self.last_run = None
        self.last_error = None
        self.lock = threading.RLock()
        self._roots = None

    def roots(self):
        if self._roots is None:
            path = self.settings.ca_bundle_file
            try:
                self._roots = certs.load_chain(open(path, "rb").read()) if path else []
            except OSError:
                self._roots = []
        return self._roots

    def owner(self, annotations, ns_meta, extra=None):
        if annotations.get(OWNER):
            return annotations[OWNER]
        labels, ns_ann = ns_meta
        if labels.get("owner"):
            return labels["owner"]
        if extra:
            return extra
        return "unknown"

    def build(self, kind, ns, name, cert_pem, key_present, chain_pem, annotations, ns_meta, hosts, used_by, extra_owner=None, critical=False, readonly=False, verify=None, labels=None, owner_extra=(), **extra):
        cid = cert_id(kind, ns, name)
        owner_emails, owner_team = owners_mod.from_meta((annotations, labels), *owner_extra)
        owner = str(self.owner(annotations, ns_meta, extra_owner))[:200]
        if owner == "unknown" and (labels or {}).get(OWNER):
            owner = str(labels[OWNER])[:200]
        if owner == "unknown" and (owner_emails or owner_team):
            owner = ", ".join(owner_emails) or owner_team
        base = {
            "id": cid, "kind": kind, "namespace": ns, "name": name, "hosts": sorted(set(h for h in hosts if h)),
            "used_by": sorted(set(used_by)), "owner": owner, "owner_emails": owner_emails, "owner_team": owner_team,
            "ignored": annotations.get(IGNORE) == "true", "system_override": classify.override_of(annotations, labels, ns_meta[0], ns_meta[1]), "critical": critical, "readonly": readonly,
            "has_key": key_present, "verify": verify, **extra,
        }
        try:
            leaf, rest, info = certs.parse_bundle(cert_pem, chain_pem, self.roots())
        except certs.CertError as e:
            return {**base, "parse_error": str(e), "status": "invalid", "phase": "Failed", "days_left": None, "sans": [], "subject": "", "issuer": "", "serial": "", "not_after": None, "findings": []}
        if base["verify"] is None:
            host = pick_host(base["hosts"], info["sans"])
            base["verify"] = {"host": host, "port": 443, "server_name": host} if host else None
        info["status"] = status_of(info["days_left"], self.settings.warn_days)
        info["findings"] = self.findings_for(leaf, rest, base["hosts"])
        info["rotatable"] = not readonly and not base["ignored"] and key_present is not None
        return {**base, **info}

    def findings_for(self, leaf, rest, hosts, kind="leaf"):
        try:
            return findings_mod.compact(findings_mod.analyze(leaf, rest, hosts, self.roots(), kind=kind))
        except Exception:  # an odd certificate must never break discovery
            log.warning("finding analysis failed", exc_info=True)
            return []

    def phase_for(self, rec):
        st = self.store.get(rec["id"])
        phase = st.get("phase")
        if phase in TRANSIENT:
            return phase
        if phase == "Active" and st.get("serial") == rec.get("serial"):
            return "Active"
        if rec.get("days_left") is not None and rec["days_left"] <= self.settings.renew_before_days:
            return "Scheduled"
        return "Discovered"

    def scan(self):
        k = self.kube
        ns_map = k.namespace_labels_map()
        self.ns_labels = {n: dict(labels) for n, (labels, _) in ns_map.items()}
        allowed = None
        if self.settings.managed_label:
            lk, _, lv = self.settings.managed_label.partition("=")
            lk, lv = lk.strip(), lv.strip()
            allowed = {n for n, (labels, _) in ns_map.items() if lk in labels and (not lv or labels[lk] == lv)}

        def meta(ns):
            return ns_map.get(ns, ({}, {}))

        def in_scope(ns):
            return allowed is None or ns in allowed

        used = {}
        ing_meta = {}
        host_hints = {}
        ic_domains = {}
        roles = {}
        operators = {}

        def mark(key, role, ops, hosts=()):
            roles.setdefault(key, []).append(role)
            operators.setdefault(key, set()).update(ops)
            host_hints.setdefault(key, []).extend(h for h in hosts if h)

        api_cr = k.get_cluster_cr("config.openshift.io", "v1", "apiservers", "cluster") or {}
        for nc in (api_cr.get("spec", {}).get("servingCerts", {}) or {}).get("namedCertificates", []) or []:
            name = (nc.get("servingCertificate") or {}).get("name")
            if name:
                used.setdefault(("openshift-config", name), []).append("APIServer cluster")
                mark(("openshift-config", name), "apiserver", {"kube-apiserver"}, nc.get("names", []))
        ing_cr = k.get_cluster_cr("config.openshift.io", "v1", "ingresses", "cluster") or {}
        comp_ops = {"oauth-openshift": {"authentication"}, "console": {"console"}, "downloads": {"console"}}
        for cr in ing_cr.get("spec", {}).get("componentRoutes", []) or []:
            name = (cr.get("servingCertKeyPairSecret") or {}).get("name")
            if name:
                used.setdefault(("openshift-config", name), []).append(f"Component route {cr.get('name')}")
                mark(("openshift-config", name), f"component:{cr.get('name')}", comp_ops.get(cr.get("name"), set()), [cr.get("hostname")])
        reg_cr = k.get_cluster_cr("imageregistry.operator.openshift.io", "v1", "configs", "cluster") or {}
        for rr in reg_cr.get("spec", {}).get("routes", []) or []:
            if rr.get("secretName"):
                used.setdefault(("openshift-config", rr["secretName"]), []).append(f"Image registry route {rr.get('name')}")
                mark(("openshift-config", rr["secretName"]), "registry", {"image-registry"}, [rr.get("hostname")])
        for ing in k.list_ingresses():
            ns = ing["metadata"]["namespace"]
            if not in_scope(ns):
                continue
            for t in ing.get("spec", {}).get("tls") or []:
                if t.get("secretName"):
                    key = (ns, t["secretName"])
                    ing_meta.setdefault(key, []).append((ing["metadata"].get("annotations"), ing["metadata"].get("labels")))
                    used.setdefault(key, []).append(f"Ingress {ns}/{ing['metadata']['name']}")
                    host_hints.setdefault(key, []).extend(t.get("hosts") or [])
        for ic in k.list_ingresscontrollers():
            dc = (ic.get("spec", {}).get("defaultCertificate") or {}).get("name")
            if dc:
                key = ("openshift-ingress", dc)
                used.setdefault(key, []).append(f"IngressController {ic['metadata']['name']}")
                mark(key, "ingress", {"ingress"})
                dom = ic.get("status", {}).get("domain") or ic.get("spec", {}).get("domain")
                if dom:
                    ic_domains[key] = dom
                    host_hints.setdefault(key, []).append(f"canary-openshift-ingress-canary.{dom}")
        results = {}
        routes = k.list_routes()
        for r in routes:
            ns, name = r["metadata"]["namespace"], r["metadata"]["name"]
            if not in_scope(ns):
                continue
            tls = r.get("spec", {}).get("tls") or {}
            ext = (tls.get("externalCertificate") or {}).get("name")
            if ext:
                key = (ns, ext)
                used.setdefault(key, []).append(f"Route {ns}/{name}")
                host_hints.setdefault(key, []).append(r["spec"].get("host"))
        for r in routes:
            ns, name = r["metadata"]["namespace"], r["metadata"]["name"]
            if not in_scope(ns):
                continue
            tls = r.get("spec", {}).get("tls") or {}
            if not tls.get("certificate"):
                continue
            ann = r["metadata"].get("annotations") or {}
            host = r["spec"].get("host")
            rec = self.build("Route", ns, name, tls["certificate"], bool(tls.get("key")), tls.get("caCertificate"), ann, meta(ns), [host], [],
                             extra_owner=ann.get("openshift.io/requester"), verify={"host": host, "port": 443, "server_name": host} if host else None,
                             termination=tls.get("termination"), readonly=not tls.get("key"), labels=r["metadata"].get("labels"))
            results[rec["id"]] = rec
        for s in k.list_tls_secrets():
            ns, name = s["metadata"]["namespace"], s["metadata"]["name"]
            if not in_scope(ns) and (ns, name) not in used:
                continue
            data = s.get("data") or {}
            crt = certs.b64d(data.get("tls.crt"))
            if not crt:
                continue
            ann = s["metadata"].get("annotations") or {}
            key = (ns, name)
            owned = bool(s["metadata"].get("ownerReferences")) or any(a.startswith("service.beta.openshift.io/") or a.startswith("auth.openshift.io/") for a in ann)
            platform = (ns.startswith("openshift-") or ns.startswith("kube-")) and not any(u.startswith("IngressController") for u in used.get(key, []))
            critical = ns in CRITICAL_NS or any(u.startswith("IngressController") for u in used.get(key, [])) or key in roles
            platform = platform and key not in roles
            owned = owned and key not in roles
            verify = None
            if key in ic_domains:
                h = f"canary-openshift-ingress-canary.{ic_domains[key]}"
                verify = {"host": h, "port": 443, "server_name": h}
            if key in roles and verify is None:
                hosts = [h for h in host_hints.get(key, []) if h and not h.startswith("*")]
                host = hosts[0] if hosts else urlparse(k.server()).hostname
                verify = {"host": host, "port": 443 if "apiserver" not in roles[key] else (urlparse(k.server()).port or 6443), "server_name": host}
            rec = self.build("Secret", ns, name, crt, bool(data.get("tls.key")), None, ann, meta(ns), host_hints.get(key, []), used.get(key, []),
                             critical=critical, readonly=owned or platform, verify=verify, labels=s["metadata"].get("labels"), owner_extra=ing_meta.get(key, ()), roles=sorted(set(roles.get(key, []))), operators=sorted(operators.get(key, set())))
            results[rec["id"]] = rec
        proxy = k.get_cluster_cr("config.openshift.io", "v1", "proxies", "cluster") or {}
        cm_name = (proxy.get("spec", {}).get("trustedCA") or {}).get("name")
        for cm_ns, cm in ((("openshift-config", cm_name),) if cm_name else ()) + (("openshift-config", "user-ca-bundle"),):
            obj = k.get_configmap(cm_ns, cm)
            bundle = (obj or {}).get("data", {}).get("ca-bundle.crt")
            if not bundle:
                continue
            try:
                items = certs.load_chain(bundle)
            except certs.CertError:
                continue
            for idx, c in enumerate(items):
                info = certs.describe(c, (), None)
                info["status"] = status_of(info["days_left"], self.settings.warn_days)
                rid = cert_id("TrustBundle", cm_ns, f"{cm}#{idx}")
                results[rid] = {"id": rid, "kind": "TrustBundle", "namespace": cm_ns, "name": f"{cm} [{idx}]", "hosts": [], "used_by": ["Proxy cluster trustedCA"], "owner": "platform", "owner_emails": [], "owner_team": "", "ignored": False,
                                "critical": True, "readonly": True, "has_key": False, "verify": None, "roles": ["trust-bundle"], "operators": [], "rotatable": False,
                                "findings": self.findings_for(c, (), (), "ca"), **info}
        for rec in results.values():
            rec["phase"] = self.phase_for(rec) if rec.get("status") != "invalid" else "Failed"
        return results

    def refresh(self):
        try:
            results = self.scan()
            with self.lock:
                self.items = results
                self.last_run = datetime.now(UTC).isoformat()
                self.last_error = None
        except Exception as e:
            self.last_error = str(e)
            raise
        return self.items

    def _classified(self, rec):
        # Classified on read so that changing the system namespace setting takes effect without a rescan.
        if rec is None:
            return None
        out = classify.apply(rec, self.settings.system_namespace_prefixes)
        # policy selectors match on namespace labels; carry them on the record so every caller sees them
        out["namespace_labels"] = getattr(self, "ns_labels", {}).get(rec.get("namespace"), {})
        return out

    def list(self):
        with self.lock:
            return [self._classified(r) for r in self.items.values()]

    def get(self, cid):
        with self.lock:
            return self._classified(self.items.get(cid))

    def summary(self):
        items = self.list()
        counts = {"total": len(items), "system": sum(1 for i in items if i["system"]), "ok": 0, "expiring": 0, "critical": 0, "expired": 0, "invalid": 0}
        for i in items:
            counts[i["status"]] = counts.get(i["status"], 0) + 1
        by_kind = {}
        for i in items:
            by_kind[i["kind"]] = by_kind.get(i["kind"], 0) + 1
        return {**counts, "by_kind": by_kind, "unknown_owner": sum(1 for i in items if i["owner"] == "unknown"),
                "last_run": self.last_run, "last_error": self.last_error}
