"""Fixtures: a demo server on a free port with a temp data dir, and a headless Chromium."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"


SERVER_DB_DIR = {}  # filled by the server fixture: data dir of the demo server (tests may tamper with the SQLite file)


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get(url, timeout=3):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read()


@pytest.fixture(scope="session")
def server():
    port = _free_port()
    data = tempfile.mkdtemp(prefix="certrotate-ui-test-")
    env = dict(os.environ, PYTHONPATH=f"{ROOT}/.deps:{ROOT}/backend")
    log = open(os.path.join(data, "server.log"), "w")
    proc = subprocess.Popen([sys.executable, str(ROOT / "backend/demo/server.py"), "--port", str(port), "--frontend", str(FRONTEND), "--data", os.path.join(data, "db")],
                            env=env, stdout=log, stderr=subprocess.STDOUT, cwd=str(ROOT))
    base = f"http://127.0.0.1:{port}"
    SERVER_DB_DIR["path"] = os.path.join(data, "db")
    try:
        deadline = time.time() + 240
        while time.time() < deadline:
            if proc.poll() is not None:
                raise RuntimeError("demo server exited early:\n" + open(os.path.join(data, "server.log")).read())
            try:
                if json.loads(_get(base + "/api/health")).get("status") == "ok":
                    break
            except Exception:
                time.sleep(0.5)
        else:
            raise RuntimeError("demo server did not become healthy")
        # seeding runs before the listener starts; verify data is present anyway
        import http.cookiejar
        jar = http.cookiejar.CookieJar()
        op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        req = urllib.request.Request(base + "/api/auth/login", data=json.dumps({"username": "admin", "password": "admin123"}).encode(), headers={"Content-Type": "application/json", "X-CertRotate-CSRF": "1"})
        op.open(req, timeout=10)
        while time.time() < deadline:
            certs = json.loads(op.open(base + "/api/certificates", timeout=60).read())
            if certs:
                break
            time.sleep(1)
        yield base
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()


@pytest.fixture(scope="session")
def browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        yield b
        b.close()


class Session:
    """A logged-in browser context with console / network problem collection."""

    def __init__(self, browser, base, user, password=None, viewport=(1440, 900), locale="en-US", login=True):
        self.base = base
        self.ctx = browser.new_context(viewport={"width": viewport[0], "height": viewport[1]}, locale=locale, color_scheme="light", timezone_id="UTC")
        self.problems = []
        self.page = self.ctx.new_page()
        self.page.on("console", lambda m: self.problems.append(f"console {m.type}: {m.text}") if m.type == "error" else None)
        self.page.on("pageerror", lambda e: self.problems.append(f"pageerror: {e}"))
        self.page.on("requestfailed", lambda r: self.problems.append(f"requestfailed: {r.url}"))
        self.page.on("response", lambda r: self.problems.append(f"http {r.status}: {r.url}") if r.status >= 400 else None)
        if login:
            r = self.ctx.request.post(base + "/api/auth/login", data={"username": user, "password": password or ("admin123" if user == "admin" else "demo")}, headers={"X-CertRotate-CSRF": "1"})
            assert r.ok, r.text()

    def api(self, method, path, data=None):
        fn = getattr(self.ctx.request, method)
        kw = {"headers": {"X-CertRotate-CSRF": "1"}}
        if data is not None:
            kw["data"] = data
        r = fn(self.base + path, **kw)
        return r.status, (r.json() if r.body() else None)

    def goto(self, route, wait=True):
        self.page.goto(f"{self.base}/#/{route}")
        if wait:
            self.ready()

    def ready(self):
        self.page.wait_for_function("""() => { const m = document.querySelector('#main'); return m && m.querySelector('h1') && !m.querySelector('.skel, .skel-table, .boot'); }""", timeout=20000)
        self.page.wait_for_timeout(150)

    def close(self):
        self.ctx.close()


@pytest.fixture
def make_session(browser, server):
    sessions = []

    def make(user="admin", **kw):
        s = Session(browser, server, user, **kw)
        sessions.append(s)
        return s
    yield make
    for s in sessions:
        s.close()


def choose(page, aria_label, option_text):
    """Pick an option in a custom select by its accessible name."""
    page.click(f'button[role=combobox][aria-label="{aria_label}"]')
    page.click(f'.select-opt:has-text("{option_text}")')
