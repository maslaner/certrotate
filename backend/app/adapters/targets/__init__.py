from ...domain import certs


def _chain_pem(bundle):
    return bundle["cert"] + ("\n" + bundle["ca"] if bundle.get("ca") else "")


class RouteTarget:
    kind = "Route"

    def read(self, kube, rec):
        tls = kube.get_route(rec["namespace"], rec["name"]).get("spec", {}).get("tls") or {}
        return {"cert": tls.get("certificate", ""), "key": tls.get("key", ""), "ca": tls.get("caCertificate", "")}

    def write(self, kube, rec, bundle):
        tls = dict(kube.get_route(rec["namespace"], rec["name"]).get("spec", {}).get("tls") or {})
        tls["certificate"], tls["key"] = bundle["cert"], bundle["key"]
        if bundle.get("ca"):
            tls["caCertificate"] = bundle["ca"]
        else:
            tls.pop("caCertificate", None)
        kube.patch_route_tls(rec["namespace"], rec["name"], tls)


class SecretTarget:
    kind = "Secret"

    def read(self, kube, rec):
        sec = kube.get_secret(rec["namespace"], rec["name"])
        if sec is None:
            raise LookupError("secret no longer exists")
        d = sec.get("data") or {}
        return {"cert": certs.b64d(d.get("tls.crt")).decode(), "key": certs.b64d(d.get("tls.key")).decode(), "ca": ""}

    def write(self, kube, rec, bundle):
        sec = kube.get_secret(rec["namespace"], rec["name"]) or {}
        data = dict(sec.get("data") or {})
        data["tls.crt"] = certs.b64e(_chain_pem(bundle))
        data["tls.key"] = certs.b64e(bundle["key"])
        kube.patch_secret_data(rec["namespace"], rec["name"], data)


TARGETS = {"Route": RouteTarget(), "Secret": SecretTarget()}


def target_for(rec):
    t = TARGETS.get(rec["kind"])
    if not t:
        raise LookupError(f"{rec['kind']} certificates cannot be rotated")
    return t
