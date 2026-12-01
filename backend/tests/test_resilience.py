"""Outbound-call resilience: timeouts, bounded retries and stuck-state recovery.

Uses the fake HTTP servers from conftest: a slow CA (answers after the timeout) and a flapping 503 CA."""
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import pytest
import requests

from app.adapters import issuers
from app.adapters.issuers import IssuerError
from app.domain import certs
from app.infra.http import RetrySession
from app.main import create_app
from tests.conftest import CA_CERT, CA_KEY, sign

CID = "route:payments:payments-api"


# --- RetrySession ---------------------------------------------------------------------------------

class Scripted:
    """Stands in for requests.Session: replays a list of outcomes (status code or exception)."""

    def __init__(self, *outcomes):
        self.outcomes, self.calls = list(outcomes), []
        self.auth = None

    def request(self, method, url, **kw):
        self.calls.append((method, kw.get("timeout")))
        o = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(o, Exception):
            raise o
        r = requests.Response()
        r.status_code = o
        return r


def test_every_call_gets_a_timeout_and_overrides_apply():
    s = Scripted(200)
    RetrySession(s).get("http://x")
    RetrySession(s, default_timeout=7).post("http://x", timeout=None)
    RetrySession(s, override_timeout=3).put("http://x", timeout=30)
    assert [t for _, t in s.calls] == [30, 7, 3]


def test_503_is_retried_with_backoff_then_returned():
    s, slept = Scripted(503, 503, 200), []
    r = RetrySession(s, retries=2, backoff=1, sleep=slept.append).get("http://x")
    assert r.status_code == 200 and len(s.calls) == 3 and slept == [1, 2]
    s2 = Scripted(503)
    r = RetrySession(s2, retries=2, sleep=lambda x: None).get("http://x")
    assert r.status_code == 503 and len(s2.calls) == 3  # bounded: returns the last answer


def test_post_is_not_repeated_after_a_read_timeout_or_500():
    s = Scripted(requests.exceptions.ReadTimeout("slow"))
    with pytest.raises(requests.exceptions.ReadTimeout):
        RetrySession(s, sleep=lambda x: None).post("http://x")
    assert len(s.calls) == 1  # the CA may have processed it
    s = Scripted(500)
    assert RetrySession(s, sleep=lambda x: None).post("http://x").status_code == 500 and len(s.calls) == 1
    s = Scripted(requests.exceptions.ConnectTimeout("no route"), 200)
    assert RetrySession(s, sleep=lambda x: None).post("http://x").status_code == 200 and len(s.calls) == 2
    s = Scripted(503, 200)
    assert RetrySession(s, sleep=lambda x: None).post("http://x").status_code == 200  # 503 = not processed


def test_get_retries_read_timeouts_but_gives_up():
    s = Scripted(requests.exceptions.ReadTimeout("slow"))
    with pytest.raises(requests.exceptions.ReadTimeout):
        RetrySession(s, retries=2, sleep=lambda x: None).get("http://x")
    assert len(s.calls) == 3


def test_session_attributes_pass_through():
    s = Scripted(200)
    rs = RetrySession(s)
    rs.auth = ("u", "p")
    assert s.auth == ("u", "p")


# --- Engine against a slow / flapping CA -------------------------------------------------------------

@pytest.fixture
def web_app(settings, kube, served):
    settings.issuer_timeout = 1  # every CA call is capped at 1 s so the slow-server tests stay quick
    a = create_app(settings, kube, background=False, sleep=lambda s: None, fetch=served, http=requests.Session)
    a.state.ctx.engine.applier.operator_settle = 0
    a.state.ctx.engine.applier.operator_poll = 0
    return a


@pytest.fixture
def wctx(web_app):
    c = web_app.state.ctx
    c.manager.refresh_all()
    return c


def adcs_handler(state):
    issued = {}

    def handler(method, path, headers, body):
        state["calls"] = state.get("calls", 0) + 1
        mode = state["mode"]() if callable(state["mode"]) else state["mode"]
        if mode == "slow":
            time.sleep(2.5)
        if mode == "503":
            return 503, {}, "service unavailable"
        if method == "POST" and path.endswith("certfnsh.asp"):
            form = parse_qs(body.decode())
            issued["1"] = sign(form["CertRequest"][0], CA_KEY, CA_CERT)
            return 200, {}, '<a href="certnew.cer?ReqID=1&Enc=b64">x</a>'
        if "certnew.p7b" in path:
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.serialization import pkcs7
            return 200, {}, pkcs7.serialize_certificates([issued["1"], CA_CERT], serialization.Encoding.PEM)
        if "certnew.cer" in path:
            if mode == "pending":
                return 200, {}, "Taken under submission"
            return 200, {}, certs.pem(issued["1"])
        return 200, {}, ""
    return handler


def make_adcs(wctx, fake_http, state, **extra):
    srv = fake_http(adcs_handler(state))
    wctx.repo.entity_save("issuer", {"id": "adcs", "name": "AD CS", "type": "adcs", "url": srv.base + "/certsrv", **extra})
    return srv


def test_slow_ca_ends_in_failed_with_coded_error_in_bounded_time(wctx, fake_http):
    state = {"mode": "slow"}
    srv = make_adcs(wctx, fake_http, state)
    req = wctx.engine.create_request("default", CID, "ayse", issuer_id="adcs")
    t0 = time.monotonic()
    done = wctx.engine.advance(req["id"])
    # one read timeout (1 s): the CA may have the request, so it is NOT sent again; the request fails with a clear code
    assert done["status"] == "Failed" and done["error_code"] == "issuer.no_answer"
    assert done["timeline"][-1]["code"] == "issuer.no_answer"
    assert time.monotonic() - t0 < 3
    assert len([c for c in srv.calls if c[0] == "POST"]) == 1
    assert ("certrotate-system", "certrotate-pending-" + req["id"]) not in wctx.manager.get("default").kube.secrets
    assert wctx.repo.state_get("default", CID)["phase"] == "Failed"


def test_ca_down_connection_refused_is_retried_then_fails_unreachable(wctx, fake_http):
    srv = make_adcs(wctx, fake_http, {"mode": "ok"})
    srv.close()
    srv.srv.server_close()  # nothing listens any more: connection refused, the request certainly never reached the CA
    req = wctx.engine.create_request("default", CID, "ayse", issuer_id="adcs")
    statuses = [wctx.engine.advance(req["id"])["status"] for _ in range(3)]
    done = wctx.repo.req_get(req["id"])
    assert statuses == ["Requested", "Requested", "Failed"] and done["error_code"] == "issuer.unreachable"


def test_interrupted_submit_is_not_repeated_blindly(wctx, fake_http):
    state = {"mode": "ok"}
    srv = make_adcs(wctx, fake_http, state)
    req = wctx.engine.create_request("default", CID, "ayse", issuer_id="adcs")
    wctx.repo.req_update(req["id"], submit_started=datetime.now(UTC).isoformat())  # the process died inside the CA call
    done = wctx.engine.advance(req["id"])
    assert done["status"] == "Failed" and done["error_code"] == "issuer.submit_unknown"
    assert not [c for c in srv.calls if c[0] == "POST"]


def test_503_submit_is_retried_then_succeeds_when_ca_recovers(wctx, fake_http):
    n = {"i": 0}

    def mode():
        n["i"] += 1
        return "503" if n["i"] <= 2 else "ok"  # two 503s inside one call's retries, then healthy
    state = {"mode": mode}
    make_adcs(wctx, fake_http, state)
    req = wctx.engine.advance(wctx.engine.create_request("default", CID, "ayse", issuer_id="adcs", mode="Auto")["id"])
    assert req["status"] == "Active", req.get("error")


def test_ca_down_for_a_while_keeps_request_alive_then_recovers(wctx, fake_http):
    state = {"mode": "503"}
    make_adcs(wctx, fake_http, state)
    req = wctx.engine.create_request("default", CID, "ayse", issuer_id="adcs", mode="Auto")
    assert wctx.engine.advance(req["id"])["status"] == "Requested"  # attempt 1 failed, retried on the next tick
    assert wctx.repo.req_get(req["id"])["submit_errors"] == 1
    state["mode"] = "ok"
    assert wctx.engine.advance(req["id"])["status"] == "Active"


def test_persistent_503_fails_with_clear_code(wctx, fake_http):
    state = {"mode": "503"}
    srv = make_adcs(wctx, fake_http, state)
    req = wctx.engine.create_request("default", CID, "ayse", issuer_id="adcs")
    for _ in range(4):
        wctx.engine.advance(req["id"])
    done = wctx.repo.req_get(req["id"])
    assert done["status"] == "Failed" and done["error_code"] == "issuer.unreachable" and "503" in done["error"]
    assert len(srv.calls) == 3 * 3  # 3 ticks x (1 try + 2 retries): bounded


def test_flapping_ca_during_polling_does_not_accumulate_errors(wctx, fake_http):
    state = {"mode": "pending"}
    make_adcs(wctx, fake_http, state)
    req = wctx.engine.advance(wctx.engine.create_request("default", CID, "ayse", issuer_id="adcs", mode="Auto")["id"])
    assert req["status"] == "PendingCA"
    for _ in range(12):  # alternate 503 and pending far more often than the 5-error limit
        state["mode"] = "503"
        assert wctx.engine.advance(req["id"])["status"] == "PendingCA"
        state["mode"] = "pending"
        assert wctx.engine.advance(req["id"])["status"] == "PendingCA"
    assert wctx.repo.req_get(req["id"]).get("poll_errors", 0) == 0
    state["mode"] = "503"
    for _ in range(6):
        wctx.engine.advance(req["id"])
    done = wctx.repo.req_get(req["id"])
    assert done["status"] == "Failed" and done["error_code"] == "issuer.poll_failed"  # consecutive failures are bounded


def test_ca_deadline_fails_pending_request(wctx, fake_http):
    make_adcs(wctx, fake_http, {"mode": "pending"}, timeout_minutes=1)
    req = wctx.engine.advance(wctx.engine.create_request("default", CID, "ayse", issuer_id="adcs", mode="Auto")["id"])
    wctx.repo.req_update(req["id"], deadline=(datetime.now(UTC) - timedelta(minutes=1)).isoformat())
    done = wctx.engine.advance(req["id"])
    assert done["status"] == "Failed" and done["error_code"] == "issuer.timeout"


# --- stuck-state recovery ---------------------------------------------------------------------------

def age(ctx, rid, minutes):
    """Pretend the request entered its current state `minutes` ago."""
    req = ctx.repo.req_get(rid)
    ago = (datetime.now(UTC) - timedelta(minutes=minutes)).isoformat()
    tl = req["timeline"]
    for e in tl:
        e["at"] = ago
    ctx.repo.db.run("UPDATE requests SET updated_at=? WHERE id=?", (ago, rid))
    ctx.repo.req_update(rid, timeline=tl)
    ctx.repo.db.run("UPDATE requests SET updated_at=? WHERE id=?", (ago, rid))


@pytest.mark.parametrize("status", ["Requested", "Applying", "Verifying", "Issued"])
def test_reaper_fails_requests_that_make_no_progress(ctx, refresh, status):
    req = ctx.engine.create_request("default", CID, "ayse", issuer_id="manual")
    ctx.repo.req_update(req["id"], status=status)
    age(ctx, req["id"], ctx.settings.stuck_minutes + 5)
    assert ctx.engine.reap_stuck() == 1
    done = ctx.repo.req_get(req["id"])
    assert done["status"] == "Failed" and done["error_code"] == "request.stuck" and done["timeline"][-1]["code"] == "request.stuck"
    assert ctx.repo.state_get("default", CID)["phase"] == "Failed"


def test_reaper_leaves_recent_and_waiting_requests_alone(ctx, refresh):
    a = ctx.engine.create_request("default", CID, "ayse", issuer_id="manual")
    ctx.repo.req_update(a["id"], status="Applying")
    assert ctx.engine.reap_stuck() == 0
    ctx.repo.req_update(a["id"], status="Waiting")  # may legitimately wait days for a window
    age(ctx, a["id"], 60 * 24 * 5)
    assert ctx.engine.reap_stuck() == 0


def test_pendingca_backstop_when_polling_never_returns(ctx, refresh):
    req = ctx.engine.advance(ctx.engine.create_request("default", CID, "ayse", issuer_id="manual")["id"])
    assert req["status"] == "PendingCA"
    ctx.repo.req_update(req["id"], deadline=(datetime.now(UTC) - timedelta(minutes=ctx.settings.stuck_minutes + 1)).isoformat())
    assert ctx.engine.reap_stuck() == 1
    assert ctx.repo.req_get(req["id"])["error_code"] == "issuer.timeout"


def test_tick_resumes_request_left_in_applying_after_a_crash(ctx, kube, refresh):
    req = ctx.engine.create_request("default", CID, "ayse", issuer_id="ca", mode="Manual")
    req = ctx.engine.advance(req["id"])
    assert req["status"] == "Waiting"
    ctx.repo.req_update(req["id"], status="Applying", note="starting apply")  # the process died right here
    ctx.engine.tick()
    for _ in range(100):
        if ctx.repo.req_get(req["id"])["status"] == "Active":
            break
        time.sleep(0.05)
    assert ctx.repo.req_get(req["id"])["status"] == "Active"
    assert len([w for w in kube.written if w[0] == "route"]) == 1


def test_hung_worker_does_not_block_the_reaper(ctx, refresh):
    req = ctx.engine.create_request("default", CID, "ayse", issuer_id="manual")
    ctx.repo.req_update(req["id"], status="Applying")
    ctx.engine.inflight.add(req["id"])  # a worker is stuck inside a call and never returns
    age(ctx, req["id"], ctx.settings.stuck_minutes + 1)
    ctx.engine.tick()
    assert ctx.repo.req_get(req["id"])["status"] == "Failed"


# --- notifier / audit export ------------------------------------------------------------------------

def test_webhook_notification_retries_once_on_503_and_records_failure(ctx, webhook):
    webhook.status = 503
    ch = ctx.repo.entity_save("channel", {"name": "hook", "type": "webhook", "url": webhook.url})
    ctx.repo.entity_save("rule", {"name": "r", "events": ["rotation_failed"], "channels": [ch["id"]], "enabled": True})
    t0 = time.monotonic()
    assert ctx.notifier.emit("rotation_failed", {"kind": "Route", "ns": "a", "name": "b", "cluster": "c", "detail": "x"}) == 0
    assert len(webhook.received) == 2 and time.monotonic() - t0 < 5  # 1 try + 1 retry
    assert ctx.repo.notif_history()[0]["result"] == "failed"


def test_audit_export_webhook_uses_timeout_and_retries(ctx, webhook):
    webhook.status = 503
    err = None
    try:
        ctx.exporter._webhook({"webhook_url": webhook.url}, [{"seq": 1}])
    except RuntimeError as e:
        err = str(e)
    assert err == "webhook returned HTTP 503" and len(webhook.received) == 3


def test_issuer_error_marks_transient_flag():
    assert IssuerError("x").transient is False and IssuerError("x", transient=True).transient is True
    assert issuers.Context(None, "/tmp").session().__class__ is RetrySession
