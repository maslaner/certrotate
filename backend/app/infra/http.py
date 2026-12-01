"""Outbound HTTP with an explicit timeout on every call and bounded retries for transient failures.

`RetrySession` wraps a requests-style session (issuer adapters, notification webhooks, audit export):
- a timeout is always set (the caller's, or `default_timeout`); `override_timeout` replaces both so an
  operator can tune slow CAs (ISSUER_TIMEOUT_SECONDS);
- connection errors, timeouts and HTTP 429/502/503/504 are retried `retries` times with exponential
  backoff (`backoff`, 2x each time). Requests that may already have been processed by the server are not
  repeated blindly: POST/PUT are retried only when the server demonstrably did not process them
  (connect failure/connect timeout, 429, 503), GET/HEAD on every transient failure.
Every attempt also has a hard wall-clock deadline (connect + read timeout, so 2 x a scalar timeout): `requests` timeouts
apply to each socket read, so a server that sends one byte every few seconds never trips them. A watchdog timer shuts
the connection's socket down at the deadline, the blocked read fails, and the call raises `ReadTimeout` (never retried
for POST/PUT: the request may have been processed).
The total time is bounded: (retries + 1) x deadline + the backoff sum.
"""
import http.client
import socket
import threading
import time

TRANSIENT_STATUS = (429, 502, 503, 504)
SAFE_POST_STATUS = (429, 503)


_local = threading.local()
_patched = False
_patch_lock = threading.Lock()


class Deadline:
    """Wall-clock watchdog for blocking socket calls. Inside `with Deadline(seconds) as d:` every HTTP response read
    started by this thread (see `_install_hook`) and every socket passed to `d.register()` is shut down when the time
    is up; the blocked call then fails and `d.fired` is set so the caller can tell a deadline from other errors."""

    def __init__(self, seconds):
        self.seconds = seconds
        self.fired = threading.Event()
        self._socks = []
        self._lock = threading.Lock()
        self._timer = threading.Timer(seconds, self._fire)
        self._timer.daemon = True
        self._prev = None

    def register(self, sock):
        with self._lock:
            if sock is not None and sock not in self._socks:
                self._socks.append(sock)
            late = self.fired.is_set()
        if late:
            self._kill(sock)

    @staticmethod
    def _kill(sock):
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            try:
                sock.close()
            except Exception:
                pass

    def _fire(self):
        self.fired.set()
        with self._lock:
            socks = list(self._socks)
        for s in socks:
            self._kill(s)

    def __enter__(self):
        self._prev = getattr(_local, "deadline", None)
        _local.deadline = self
        self._timer.start()
        return self

    def __exit__(self, *exc):
        self._timer.cancel()
        _local.deadline = self._prev
        return False


def _install_hook():
    """Make connections used under a `Deadline` known to it. http.client calls getresponse() before it reads the status
    line, headers and (through the response object) the body, and by then the connection has a socket."""
    global _patched
    with _patch_lock:
        if _patched:
            return
        orig = http.client.HTTPConnection.getresponse

        def getresponse(self, *a, **kw):
            d = getattr(_local, "deadline", None)
            if d is not None:
                d.register(getattr(self, "sock", None))
            return orig(self, *a, **kw)
        http.client.HTTPConnection.getresponse = getresponse
        _patched = True


def hard_deadline(timeout):
    """Seconds one attempt may take: connect + read timeout."""
    if isinstance(timeout, (tuple, list)):
        t = sum(float(x) for x in timeout if x)
    else:
        t = 2 * float(timeout or 0)
    return max(1.0, t)


def call_with_deadline(fn, seconds, exc=TimeoutError):
    """Run fn() and give up after `seconds` of wall-clock time. For clients whose sockets cannot be reached (httpx): the
    caller is released at the deadline, the helper thread is abandoned (daemon) and ends when its own timeouts fire."""
    box = {}

    def run():
        try:
            box["v"] = fn()
        except BaseException as e:
            box["e"] = e
    t = threading.Thread(target=run, daemon=True, name="deadline-call")
    t.start()
    t.join(seconds)
    if t.is_alive():
        raise exc(f"no complete answer within {seconds:g} s (hard deadline)")
    if "e" in box:
        raise box["e"]
    return box["v"]


def is_connect_failure(exc):
    """The request certainly did not reach the server (refused / unreachable / connect timeout)."""
    import requests
    return isinstance(exc, (requests.exceptions.ConnectTimeout,)) or (
        isinstance(exc, requests.exceptions.ConnectionError) and not isinstance(exc, requests.exceptions.ReadTimeout)
        and "Connection aborted" not in str(exc) and "RemoteDisconnected" not in str(exc))


class RetrySession:
    def __init__(self, session, retries=2, backoff=1.0, default_timeout=30, override_timeout=None, sleep=time.sleep):
        object.__setattr__(self, "_s", session)
        object.__setattr__(self, "_opts", (retries, backoff, default_timeout, override_timeout, sleep))
        import requests
        real = isinstance(session, requests.Session)   # fakes in tests have no sockets to watch
        object.__setattr__(self, "_real", real)
        if real:
            _install_hook()

    def __getattr__(self, name):
        return getattr(self._s, name)

    def __setattr__(self, name, value):
        setattr(self._s, name, value)

    def request(self, method, url, **kw):
        import requests
        retries, backoff, default_timeout, override, sleep = self._opts
        kw["timeout"] = override or kw.get("timeout") or default_timeout
        idempotent = method.upper() in ("GET", "HEAD", "OPTIONS")
        delay = backoff
        for attempt in range(retries + 1):
            last = attempt == retries
            limit = hard_deadline(kw["timeout"])
            wd = Deadline(limit) if self._real else None
            try:
                if wd is None:
                    r = self._s.request(method, url, **kw)
                else:
                    with wd:
                        r = self._s.request(method, url, **kw)
            except Exception as exc:
                if wd is not None and wd.fired.is_set():
                    err = requests.exceptions.ReadTimeout(f"{method.upper()} {_where(url)}: no complete answer within {limit:g} s (hard deadline)")
                elif isinstance(exc, requests.exceptions.RequestException):
                    err = exc
                else:
                    raise
                retryable = idempotent or is_connect_failure(err)
                if last or not retryable:
                    raise err
            else:
                if r.status_code not in (TRANSIENT_STATUS if idempotent else SAFE_POST_STATUS) or last:
                    return r
            sleep(delay)
            delay *= 2

    def get(self, url, **kw):
        return self.request("GET", url, **kw)

    def head(self, url, **kw):
        return self.request("HEAD", url, **kw)

    def post(self, url, **kw):
        return self.request("POST", url, **kw)

    def put(self, url, **kw):
        return self.request("PUT", url, **kw)


def _where(url):
    from urllib.parse import urlsplit
    u = urlsplit(url)
    return f"{u.scheme}://{u.netloc}{u.path}"[:200]


def is_transient_error(exc):
    """True for failures that say 'the other side is down or slow' rather than 'the request is wrong'."""
    try:
        import requests
        if isinstance(exc, requests.exceptions.RequestException):
            return True
    except ImportError:  # pragma: no cover
        pass
    return isinstance(exc, (TimeoutError, ConnectionError, OSError))
