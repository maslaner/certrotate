from datetime import datetime, timedelta, UTC

import pytest
from cryptography import x509

from app.domain import certs
from app.domain import policy as P


def test_parse_and_describe():
    cert, key = certs.make_self_signed("a.test", ["a.test", "b.test"], 40)
    leaf, rest, info = certs.parse_bundle(certs.pem(cert))
    assert info["sans"] == ["DNS:a.test", "DNS:b.test"] and info["key_algorithm"] == "RSA-2048"
    assert 38 <= info["days_left"] <= 40 and info["chain_valid"] is True


@pytest.mark.parametrize("algo", certs.ALGORITHMS)
def test_csr_for_each_algorithm_uses_new_key(algo):
    cert, old_key = certs.make_self_signed("a.test", ["a.test", "b.test"], 40)
    new_key = certs.generate_key(algo)
    csr = certs.build_csr(new_key, cert.subject.rfc4514_string(), certs.sans(cert))
    parsed = x509.load_pem_x509_csr(csr.encode())
    assert certs.public_der(parsed.public_key()) == certs.public_der(new_key) != certs.public_der(old_key)
    assert parsed.is_signature_valid
    assert certs.key_info(new_key.public_key())[0] == algo


def test_chain_detects_wrong_parent():
    a, _ = certs.make_self_signed("a", ["a"], 10)
    b, _ = certs.make_self_signed("b", ["b"], 10)
    assert certs.chain_ok(a, [b]) is False
    assert certs.chain_ok(a, [], roots=[b]) is False


def rec(**over):
    r = {"kind": "Route", "namespace": "payments-prod", "name": "api", "issuer": "CN=Corp Issuing CA 02,O=Corp", "days_left": 20, "not_after": (datetime.now(UTC) + timedelta(days=20)).isoformat()}
    r.update(over)
    return r


def pol(**over):
    base = {"name": "p", "selector": {}, "issuer_id": "ca", "mode": "Auto"}
    base.update(over)
    return P.normalize(base)


@pytest.mark.parametrize("selector,expected", [
    ({}, True),
    ({"kinds": ["Secret"]}, False),
    ({"kinds": ["Route", "Secret"]}, True),
    ({"clusters": ["other"]}, False),
    ({"namespaces": ["payments-*"]}, True),
    ({"namespaces": ["shop"]}, False),
    ({"exclude_namespaces": ["payments-*"]}, False),
    ({"name_patterns": ["api*"]}, True),
    ({"name_patterns": ["web*"]}, False),
    ({"issuer_cn_pattern": "^CN=Corp Issuing CA"}, True),
    ({"issuer_cn_pattern": "^CN=Other"}, False),
    ({"namespace_labels": {"env": "prod"}}, True),
    ({"namespace_labels": {"env": "dev"}}, False),
])
def test_selector_matching(selector, expected):
    assert P.matches(pol(selector=selector), rec(), "c1", {"env": "prod"}) is expected


def test_disabled_never_matches_and_priority_wins():
    assert not P.matches(pol(enabled=False), rec(), "c1")
    low, high = pol(name="a", priority=10), pol(name="b", priority=200)
    assert P.best_policy([low, high], rec(), "c1")["name"] == "b"
    tie = [pol(name="z", priority=5), pol(name="m", priority=5)]
    assert P.best_policy(tie, rec(), "c1")["name"] == "m"
    assert P.best_policy([], rec(), "c1") is None


def test_due_and_planned_at():
    p = pol(renew_before_days=30)
    assert P.due(rec(), p) and not P.due(rec(days_left=60), p)
    expired = rec(days_left=-1, not_after=(datetime.now(UTC) - timedelta(days=1)).isoformat())
    assert not P.due(expired, p)
    na = "2027-01-31T00:00:00+00:00"
    assert P.planned_at(na, 30).date().isoformat() == "2027-01-01"


@pytest.mark.parametrize("bad,msg", [
    ({"name": ""}, "name"), ({"mode": "Yolo"}, "mode"), ({"key_algorithm": "RSA-1"}, "key_algorithm"), ({"renew_before_days": 0}, "renew_before_days"),
    ({"selector": {"issuer_cn_pattern": "("}}, "regular"), ({"window": {"enabled": True, "cron": "nope"}}, "cron"),
    ({"window": {"enabled": True, "cron": "0 2 * * *", "timezone": "Mars/Base"}}, "time zone"),
])
def test_policy_validation(bad, msg):
    with pytest.raises(P.PolicyError, match=msg):
        pol(**bad)


W = {"enabled": True, "cron": "0 2 * * 2,4", "duration_minutes": 180, "timezone": "Europe/Istanbul", "freeze": []}


@pytest.mark.parametrize("utc,expected", [
    (datetime(2026, 10, 26, 22, 59, tzinfo=UTC), False),
    (datetime(2026, 10, 26, 23, 0, tzinfo=UTC), True),
    (datetime(2026, 10, 27, 1, 59, tzinfo=UTC), True),
    (datetime(2026, 10, 27, 2, 1, tzinfo=UTC), False),
    (datetime(2026, 10, 28, 23, 30, tzinfo=UTC), True),
    (datetime(2026, 10, 29, 23, 30, tzinfo=UTC), False),
])
def test_window_with_timezone(utc, expected):
    assert P.window_open(W, utc) is expected


def test_no_window_is_always_open_and_freeze_closes():
    assert P.window_open({"enabled": False})
    w = {**W, "freeze": [{"from": "2026-10-26T00:00:00+00:00", "to": "2026-10-28T00:00:00+00:00"}]}
    assert not P.window_open(w, datetime(2026, 10, 26, 23, 30, tzinfo=UTC))
    assert P.next_windows(w, 3, datetime(2026, 10, 26, 12, tzinfo=UTC))[0]["frozen"]
    nxt = P.next_open(w, datetime(2026, 10, 26, 12, tzinfo=UTC))
    assert nxt > datetime(2026, 10, 28, tzinfo=UTC)


def test_next_windows_are_ordered():
    ws = P.next_windows(W, 4, datetime(2026, 10, 26, 12, tzinfo=UTC))
    assert [w["start"] for w in ws] == sorted(w["start"] for w in ws) and len(ws) == 4


def test_csr_survives_subject_longer_than_64_chars():
    cn = "openshift-service-" + "x" * 60 + ".svc"
    cert, _ = certs.make_self_signed("a.test", ["a.test"], 10)
    csr = certs.build_csr(certs.generate_key("ECDSA-P256"), f"CN={cn}", ["DNS:a.test"])
    parsed = x509.load_pem_x509_csr(csr.encode())
    assert parsed.is_signature_valid and certs.sans(cert) == ["DNS:a.test"]


def test_policy_namespace_labels_selector_uses_record_labels():
    from app.domain import policy as P
    pol = P.normalize({"name": "prod", "selector": {"namespace_labels": {"env": "prod"}}, "mode": "Manual"})
    rec = {"kind": "Route", "namespace": "shop", "name": "web", "namespace_labels": {"env": "prod"}}
    assert P.matches(pol, rec, "c1")
    assert not P.matches(pol, {**rec, "namespace_labels": {"env": "dev"}}, "c1")
    assert not P.matches(pol, {k: v for k, v in rec.items() if k != "namespace_labels"}, "c1")
