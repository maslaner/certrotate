"""Runs the real KubeClient against a stubbed HTTP transport.

FakeKube in conftest replaces the whole class, so a change in the kubernetes
client's signatures (as happened with ApiClient.call_api in 37.x) would pass
every other test and fail only on a cluster. These tests keep the real client
in the loop and only fake the wire."""
import json

import pytest
from kubernetes import client

from app.infra.kube import KubeClient


class Wire:
    def __init__(self):
        self.calls = []

    def request(self, method, url, headers=None, body=None, **kw):
        self.calls.append((method, url, dict(headers or {}), body))
        payload = json.dumps({"items": [], "metadata": {}, "spec": {}}).encode()
        raw = type("R", (), {"status": 200, "reason": "OK", "data": payload, "headers": {"content-type": "application/json"},
                             "getheaders": lambda s: {}, "getheader": lambda s, n, d=None: d})()
        return client.rest.RESTResponse(raw)


@pytest.fixture
def kube(monkeypatch):
    wire = Wire()
    k = KubeClient({"mode": "token", "api_server": "https://api.example:6443", "token": "t", "insecure": True})
    monkeypatch.setattr(k.api.rest_client, "request", wire.request)
    k.wire = wire
    return k


def test_route_tls_patch_is_a_json_patch(kube):
    kube.patch_route_tls("ns", "r", {"termination": "edge", "certificate": "C", "key": "K"})
    method, url, headers, body = kube.wire.calls[-1]
    assert method == "PATCH" and url.endswith("/namespaces/ns/routes/r")
    assert headers["Content-Type"] == "application/json-patch+json"
    assert body == [{"op": "add", "path": "/spec/tls", "value": {"termination": "edge", "certificate": "C", "key": "K"}}]


def test_read_paths_use_valid_signatures(kube):
    kube.list_routes()
    kube.list_ingresscontrollers()
    kube.get_cluster_cr("config.openshift.io", "v1", "apiservers", "cluster")
    kube.patch_secret_data("ns", "s", {"tls.crt": "x"})
    assert all(c[0] in ("GET", "PATCH") for c in kube.wire.calls)
