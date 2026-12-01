import os

from kubernetes import client, config
from kubernetes.client.rest import ApiException
from datetime import UTC

SA_TOKEN = "/var/run/secrets/kubernetes.io/serviceaccount/token"


class KubeError(RuntimeError):
    pass


FORBIDDEN_USER_KEYS = ("exec", "auth-provider", "tokenFile", "client-certificate", "client-key")
FORBIDDEN_CLUSTER_KEYS = ("certificate-authority", "proxy-url")


def validate_kubeconfig(text):
    import yaml
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise KubeError(f"kubeconfig is not valid YAML: {e}")
    if not isinstance(doc, dict) or not doc.get("clusters") or not doc.get("users"):
        raise KubeError("kubeconfig must contain clusters and users")
    for u in doc["users"]:
        bad = [k for k in FORBIDDEN_USER_KEYS if k in (u.get("user") or {})]
        if bad:
            raise KubeError(f"kubeconfig user '{u.get('name')}' uses {', '.join(bad)}, which is not allowed; embed token or client-certificate-data instead")
    for c in doc["clusters"]:
        bad = [k for k in FORBIDDEN_CLUSTER_KEYS if k in (c.get("cluster") or {})]
        if bad:
            raise KubeError(f"kubeconfig cluster '{c.get('name')}' uses {', '.join(bad)}, which is not allowed; embed certificate-authority-data instead")
        if (c.get("cluster") or {}).get("insecure-skip-tls-verify"):
            raise KubeError("insecure-skip-tls-verify is not allowed")
    return doc


def spec_from_settings(settings):
    return {"mode": settings.kube_mode, "kubeconfig_path": settings.kubeconfig, "context": settings.kube_context, "api_server": settings.kube_api_server,
            "token": settings.kube_token, "ca_file": settings.kube_ca_file, "insecure": settings.kube_insecure}


def _harden(api):
    try:
        import urllib3
        api.rest_client.pool_manager.connection_pool_kw["timeout"] = urllib3.Timeout(connect=5, read=60)
    except Exception:
        pass
    api.configuration.retries = 1
    return api


def load_configuration(spec):
    mode = spec.get("mode", "auto")
    if mode == "token" or (mode == "auto" and spec.get("api_server") and spec.get("token")):
        if not spec.get("api_server") or not spec.get("token"):
            raise KubeError("API server URL and token are required")
        cfg = client.Configuration()
        cfg.host = spec["api_server"]
        cfg.api_key = {"authorization": spec["token"]}
        cfg.api_key_prefix = {"authorization": "Bearer"}
        if spec.get("insecure"):
            cfg.verify_ssl = False
        elif spec.get("ca_file"):
            cfg.ssl_ca_cert = spec["ca_file"]
        return _harden(client.ApiClient(cfg)), "token"
    if mode == "incluster" or (mode == "auto" and os.path.exists(SA_TOKEN)):
        config.load_incluster_config()
        return _harden(client.ApiClient()), "incluster"
    cfg = client.Configuration()
    if spec.get("kubeconfig_text"):
        config.load_kube_config_from_dict(validate_kubeconfig(spec["kubeconfig_text"]), context=spec.get("context") or None, client_configuration=cfg)
    else:
        config.load_kube_config(config_file=spec.get("kubeconfig_path") or None, context=spec.get("context") or None, client_configuration=cfg)
    return _harden(client.ApiClient(cfg)), "kubeconfig"


class KubeClient:
    def __init__(self, spec):
        self.api, self.mode = load_configuration(spec)
        self.core = client.CoreV1Api(self.api)
        self.custom = client.CustomObjectsApi(self.api)
        self.net = client.NetworkingV1Api(self.api)
        self.apps = client.AppsV1Api(self.api)

    def ping(self):
        version = client.VersionApi(self.api).get_code(_request_timeout=8)
        checks = {}
        authz = client.AuthorizationV1Api(self.api)
        wanted = [("list", "", "secrets", "list TLS secrets"), ("patch", "", "secrets", "update secrets"), ("list", "route.openshift.io", "routes", "list routes"),
                  ("patch", "route.openshift.io", "routes", "patch routes"), ("create", "route.openshift.io", "routes/custom-host", "set route certificates"), ("list", "networking.k8s.io", "ingresses", "list ingresses"),
                  ("list", "operator.openshift.io", "ingresscontrollers", "list ingresscontrollers"), ("patch", "apps", "deployments", "restart deployments")]
        for verb, group, resource, label in wanted:
            body = client.V1SelfSubjectAccessReview(spec=client.V1SelfSubjectAccessReviewSpec(
                resource_attributes=client.V1ResourceAttributes(verb=verb, group=group, resource=resource.split('/')[0], subresource=(resource.split('/') + [None])[1])))
            try:
                checks[label] = bool(authz.create_self_subject_access_review(body, _request_timeout=8).status.allowed)
            except Exception:
                checks[label] = None
        return {"version": version.git_version, "platform": version.platform, "permissions": checks}

    def _clean(self, obj):
        return self.api.sanitize_for_serialization(obj)

    def server(self):
        return self.api.configuration.host

    def list_routes(self):
        res = self.custom.list_cluster_custom_object("route.openshift.io", "v1", "routes")
        return res.get("items", [])

    def get_route(self, ns, name):
        return self.custom.get_namespaced_custom_object("route.openshift.io", "v1", ns, "routes", name)

    def patch_route_tls(self, ns, name, tls):
        body = [{"op": "add", "path": "/spec/tls", "value": tls}]
        return self.custom.patch_namespaced_custom_object("route.openshift.io", "v1", ns, "routes", name, body, _content_type="application/json-patch+json")

    def get_cluster_cr(self, group, version, plural, name):
        try:
            return self.custom.get_cluster_custom_object(group, version, plural, name)
        except ApiException as e:
            if e.status in (403, 404):
                return None
            raise

    def get_configmap(self, ns, name):
        try:
            return self._clean(self.core.read_namespaced_config_map(name, ns))
        except ApiException as e:
            if e.status in (403, 404):
                return None
            raise

    def cluster_operator(self, name):
        co = self.get_cluster_cr("config.openshift.io", "v1", "clusteroperators", name)
        if not co:
            return None
        return {c["type"]: c["status"] == "True" for c in co.get("status", {}).get("conditions", [])}

    def create_event(self, ns, involved, reason, message, etype="Normal"):
        from datetime import datetime
        import uuid
        ts = datetime.now(UTC)
        body = client.CoreV1Event(
            metadata=client.V1ObjectMeta(name=f"certrotate.{uuid.uuid4().hex[:12]}", namespace=ns),
            involved_object=client.V1ObjectReference(**involved), reason=reason, message=message[:1000], type=etype,
            first_timestamp=ts, last_timestamp=ts, count=1, source=client.V1EventSource(component="certrotate"))
        self.core.create_namespaced_event(ns, body)

    def list_ingresses(self):
        return [self._clean(i) for i in self.net.list_ingress_for_all_namespaces().items]

    def list_ingresscontrollers(self):
        try:
            res = self.custom.list_cluster_custom_object("operator.openshift.io", "v1", "ingresscontrollers")
            return res.get("items", [])
        except ApiException as e:
            if e.status in (403, 404):
                return []
            raise

    def list_tls_secrets(self):
        res = self.core.list_secret_for_all_namespaces(field_selector="type=kubernetes.io/tls")
        return [self._clean(s) for s in res.items]

    def get_secret(self, ns, name):
        try:
            return self._clean(self.core.read_namespaced_secret(name, ns))
        except ApiException as e:
            if e.status == 404:
                return None
            raise

    def apply_secret(self, ns, name, data, secret_type="Opaque", annotations=None, labels=None):
        body = client.V1Secret(
            metadata=client.V1ObjectMeta(name=name, namespace=ns, annotations=annotations, labels=labels),
            type=secret_type, data=data)
        if self.get_secret(ns, name) is None:
            self.core.create_namespaced_secret(ns, body)
        else:
            self.core.patch_namespaced_secret(name, ns, {"data": data, "metadata": {"annotations": annotations or {}}})

    def patch_secret_data(self, ns, name, data):
        self.core.patch_namespaced_secret(name, ns, {"data": data})

    def delete_secret(self, ns, name):
        try:
            self.core.delete_namespaced_secret(name, ns)
        except ApiException as e:
            if e.status != 404:
                raise

    def ensure_namespace(self, ns):
        try:
            self.core.read_namespace(ns)
        except ApiException as e:
            if e.status == 404:
                self.core.create_namespace(client.V1Namespace(metadata=client.V1ObjectMeta(name=ns)))
            else:
                raise

    def get_namespace_labels(self, ns):
        try:
            return self.core.read_namespace(ns).metadata.labels or {}
        except ApiException:
            return {}

    def namespace_labels_map(self):
        return {n.metadata.name: (n.metadata.labels or {}, n.metadata.annotations or {}) for n in self.core.list_namespace().items}

    def consumers_of_secret(self, ns, name):
        out = []
        for kind, items in (("Deployment", self.apps.list_namespaced_deployment(ns).items),
                            ("StatefulSet", self.apps.list_namespaced_stateful_set(ns).items)):
            for it in items:
                spec = it.spec.template.spec
                used = any(v.secret and v.secret.secret_name == name for v in (spec.volumes or []))
                for c in spec.containers or []:
                    used = used or any(e.value_from and e.value_from.secret_key_ref and e.value_from.secret_key_ref.name == name for e in (c.env or []))
                    used = used or any(ef.secret_ref and ef.secret_ref.name == name for ef in (c.env_from or []))
                if used:
                    out.append((kind, it.metadata.name))
        return out

    def restart_workload(self, kind, ns, name, stamp):
        body = {"spec": {"template": {"metadata": {"annotations": {"certrotate.io/restartedAt": stamp}}}}}
        if kind == "Deployment":
            self.apps.patch_namespaced_deployment(name, ns, body)
        else:
            self.apps.patch_namespaced_stateful_set(name, ns, body)
