"""Hard wall-clock deadlines on outbound calls: a peer that trickles bytes (slow-loris) must not hold a worker thread."""
import socket
import threading
import time

import pytest
import requests

from app.infra import http as H
from app.infra.http import Deadline, RetrySession, hard_deadline


class Trickle:
    """TCP server: accepts, then sends the answer one byte at a time, forever (never idle long enough for a read timeout)."""

    def __init__(self, mode="body", gap=0.2):
        self.mode, self.gap = mode, gap
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(8)
        self.port = self.srv.getsockname()[1]
        self.stop = threading.Event()
        self.conns = 0
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while not self.stop.is_set():
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            self.conns += 1
            threading.Thread(target=self.handle, args=(c,), daemon=True).start()

    def handle(self, c):
        try:
            c.recv(65536)
            if self.mode == "body":
                c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n")
                payload = b"x" * 100000
            else:   # even the header block arrives a byte at a time
                payload = b"HTTP/1.1 200 OK\r\nX-Slow: " + b"a" * 100000
            for i in range(len(payload)):
                c.sendall(payload[i:i + 1])
                if self.stop.wait(self.gap):
                    return
        except OSError:
            pass
        finally:
            c.close()

    def close(self):
        self.stop.set()
        self.srv.close()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/x"


@pytest.fixture
def trickle():
    made = []

    def make(**kw):
        t = Trickle(**kw)
        made.append(t)
        return t
    yield make
    for t in made:
        t.close()


def test_hard_deadline_value():
    assert hard_deadline(30) == 60 and hard_deadline((5, 20)) == 25 and hard_deadline(0.2) == 1.0 and hard_deadline(None) == 1.0


@pytest.mark.parametrize("mode", ["body", "headers"])
def test_trickling_response_is_cut_at_the_deadline(trickle, mode):
    srv = trickle(mode=mode, gap=0.2)
    s = RetrySession(requests.Session(), retries=0, default_timeout=(0.5, 0.5))   # per-read timeout 0.5 s: never trips, a byte arrives every 0.2 s
    t0 = time.time()
    with pytest.raises(requests.exceptions.ReadTimeout) as ei:
        s.get(srv.url)
    took = time.time() - t0
    assert "hard deadline" in str(ei.value)
    assert 0.9 < took < 3.5, took


def test_post_is_not_replayed_after_the_deadline(trickle):
    srv = trickle(gap=0.2)
    s = RetrySession(requests.Session(), retries=2, backoff=0, default_timeout=(0.3, 0.5), sleep=lambda _: None)
    with pytest.raises(requests.exceptions.ReadTimeout):
        s.post(srv.url, data=b"csr")
    assert srv.conns == 1   # the CA may have processed it: no second POST


def test_get_is_retried_but_total_time_stays_bounded(trickle):
    srv = trickle(gap=0.2)
    s = RetrySession(requests.Session(), retries=1, backoff=0, default_timeout=(0.3, 0.5), sleep=lambda _: None)
    t0 = time.time()
    with pytest.raises(requests.exceptions.ReadTimeout):
        s.get(srv.url)
    assert srv.conns == 2 and time.time() - t0 < 5


def test_normal_fast_answer_is_untouched():
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Ok(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), Ok)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        s = RetrySession(requests.Session(), retries=0, default_timeout=5)
        for _ in range(3):   # keep-alive reuse registers the connection each time
            assert s.get(f"http://127.0.0.1:{srv.server_port}/").text == "ok"
        assert getattr(H._local, "deadline", None) is None
    finally:
        srv.shutdown()


def test_deadline_timer_is_cancelled_on_exit():
    with Deadline(0.3) as d:
        pass
    time.sleep(0.5)
    assert not d.fired.is_set()


def test_call_with_deadline_releases_the_caller():
    t0 = time.time()
    with pytest.raises(TimeoutError):
        H.call_with_deadline(lambda: time.sleep(5), 0.3)
    assert time.time() - t0 < 2
    assert H.call_with_deadline(lambda: 7, 1) == 7
    with pytest.raises(ValueError):
        H.call_with_deadline(lambda: (_ for _ in ()).throw(ValueError("x")), 1)


def test_tls_handshake_trickle_is_cut(trickle):
    from app.infra import verify
    srv = trickle(gap=0.2)   # accepts TCP, then answers the ClientHello one byte at a time
    t0 = time.time()
    with pytest.raises(Exception) as ei:
        verify.served_leaf("127.0.0.1", srv.port, "x", 0.5)
    assert time.time() - t0 < 3.5
    assert isinstance(ei.value, (TimeoutError, OSError))


def test_oidc_discovery_from_a_trickling_provider_gives_up(trickle, monkeypatch):
    from app.services import oidc
    monkeypatch.setattr(oidc, "HARD_DEADLINE", 0.6)
    srv = trickle(gap=0.2)
    prov = oidc.Provider({"issuer": f"http://127.0.0.1:{srv.port}", "client_id": "c", "verify": True})
    t0 = time.time()
    with pytest.raises(oidc.OidcError) as ei:
        prov.discovery(fresh=True)
    assert ei.value.code == "idp_unreachable" and time.time() - t0 < 3
