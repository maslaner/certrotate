#!/usr/bin/env python3
"""Drives CertRotate's SSO against a real Keycloak: configures it through the admin API, signs in as several users
through Keycloak's real login form, and asserts roles / failures. Uses only the HTTP interfaces (no browser).
env: CERTROTATE_URL CERTROTATE_USER CERTROTATE_PASSWORD KEYCLOAK_URL CLIENT_SECRET"""
import os
import re
import sys
from html import unescape
from urllib.parse import urljoin, urlparse, parse_qs

import httpx

CR = os.environ["CERTROTATE_URL"].rstrip("/")
KC = os.environ.get("KEYCLOAK_URL", "http://127.0.0.1:8180").rstrip("/")
ISSUER = KC + "/realms/corp"
SECRET = os.environ.get("CLIENT_SECRET", "e2e-client-secret")
H = {"X-CertRotate-CSRF": "1"}
fails = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(name)


def admin_client():
    c = httpx.Client(base_url=CR, follow_redirects=False, timeout=20)
    r = c.post("/api/auth/login", json={"username": os.environ.get("CERTROTATE_USER", "admin"), "password": os.environ["CERTROTATE_PASSWORD"]})
    r.raise_for_status()
    return c


def configure(adm, **over):
    body = {"enabled": True, "issuer": ISSUER, "client_id": "certrotate", "client_secret": SECRET, "scopes": "openid profile email", "groups_claim": "groups", "label": "Keycloak",
            "admin_groups": ["cert-admins"], "approver_groups": ["cert-approvers"], "viewer_groups": ["cert-viewers"]}
    body.update(over)
    r = adm.put("/api/settings/oidc", json=body, headers=H)
    r.raise_for_status()
    return r.json()


def _insecure_ok(client):
    """Keycloak marks its cookies Secure; browsers still send them to http://127.0.0.1 (a secure context), Python's cookie jar does not."""
    def hook(response):
        for c in client.cookies.jar:
            c.secure = False
    client.event_hooks["response"].append(hook)
    return client


def sso_flow(username, password, tamper_state=False):
    """Returns (certrotate client, final location from CertRotate or None, keycloak response text when the login form was re-shown)."""
    cr = httpx.Client(base_url=CR, follow_redirects=False, timeout=20)
    kc = _insecure_ok(httpx.Client(follow_redirects=False, timeout=20))
    r = cr.get("/api/auth/oidc/login")
    assert r.status_code == 303, r.text
    url = r.headers["location"]
    r = kc.get(url)
    for _ in range(5):
        if r.status_code in (301, 302, 303):
            r = kc.get(urljoin(url, r.headers["location"]))
        else:
            break
    m = re.search(r'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"', r.text)
    assert m, "Keycloak login form not found: " + r.text[:300]
    r = kc.post(unescape(m.group(1)), data={"username": username, "password": password, "credentialId": ""})
    if r.status_code not in (302, 303):
        return cr, None, r.text
    loc = r.headers["location"]
    assert loc.startswith(CR), loc
    if tamper_state:
        q = parse_qs(urlparse(loc).query)
        loc = loc.replace(q["state"][0], "forged-state")
    path = loc[len(CR):]
    r = cr.get(path)
    return cr, r.headers.get("location"), None


def main():
    adm = admin_client()
    cfg = configure(adm)
    check("settings saved, secret masked", cfg["has_client_secret"] and "client_secret" not in cfg)
    t = adm.post("/api/settings/oidc/test", json={"test_groups": ["cert-admins"]}, headers=H).json()
    check("test button: all steps ok against real Keycloak", t["ok"], str(t))
    print("     steps:", [(s["step"], s.get("detail", "")) for s in t["steps"]])
    bad = adm.post("/api/settings/oidc/test", json={"client_secret": "wrong"}, headers=H).json()
    check("test button: wrong client secret detected", not bad["ok"] and any(s["step"] == "client" and not s["ok"] for s in bad["steps"]), str(bad))
    bad = adm.post("/api/settings/oidc/test", json={"issuer": KC + "/realms/nope"}, headers=H).json()
    check("test button: unknown realm detected", not bad["ok"])
    check("login page config advertises SSO", httpx.get(CR + "/api/auth/config").json()["sso"] == {"enabled": True, "label": "Keycloak"})

    for user, pw, role in (("ayse", "ayse-pass", "admin"), ("mehmet", "mehmet-pass", "viewer"), ("can", "can-pass", "approver")):
        cr, loc, _ = sso_flow(user, pw)
        check(f"{user}: callback redirects home", loc == "/", str(loc))
        me = cr.get("/api/auth/me")
        j = me.json() if me.status_code == 200 else {}
        check(f"{user}: role {role}, source oidc", j.get("roles") == [role] and j.get("source") == "oidc" and j.get("username") == user, str(j))
        if role == "admin":
            check("admin via SSO can open admin settings", cr.get("/api/settings/oidc").status_code == 200)
        if role == "viewer":
            check("viewer via SSO cannot open admin settings", cr.get("/api/settings/oidc").status_code == 403)
        s = cr.get("/api/auth/sessions").json()
        check(f"{user}: server-side session listed", len(s) == 1 and s[0]["current"] and s[0]["source"] == "oidc")
        cr.post("/api/auth/logout")
        check(f"{user}: logout ends the session", cr.get("/api/auth/me").status_code == 401)

    cr, loc, _ = sso_flow("nobody", "nobody-pass")
    check("user outside every mapped group is denied", loc == "/?sso_error=denied" and cr.get("/api/auth/me").status_code == 401, str(loc))
    cr, loc, page = sso_flow("ayse", "wrong")
    check("wrong password stays on Keycloak", loc is None and "Invalid username or password" in (page or ""))
    cr, loc, _ = sso_flow("ayse", "ayse-pass", tamper_state=True)
    check("tampered state is rejected", loc == "/?sso_error=state", str(loc))

    configure(adm, admin_groups=[], approver_groups=[], viewer_groups=[])
    cr, loc, _ = sso_flow("nobody", "nobody-pass")
    check("no mapping configured: everyone signs in as viewer", loc == "/" and cr.get("/api/auth/me").json()["roles"] == ["viewer"])
    configure(adm, groups_claim="no.such.claim", admin_groups=["cert-admins"])
    cr, loc, _ = sso_flow("ayse", "ayse-pass")
    check("missing groups claim with mapping configured is denied", loc == "/?sso_error=denied", str(loc))
    configure(adm)
    check("break-glass local admin still signs in", httpx.post(CR + "/api/auth/login", json={"username": os.environ.get("CERTROTATE_USER", "admin"), "password": os.environ["CERTROTATE_PASSWORD"]}).status_code == 200)
    configure(adm, enabled=False)
    check("SSO disabled: login endpoint 404", httpx.get(CR + "/api/auth/oidc/login").status_code == 404)
    print("FAILED: " + ", ".join(fails) if fails else "all checks passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
