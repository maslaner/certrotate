import ipaddress
import re
import ssl

from ldap3 import Connection, Server, Tls
from ldap3.core import tls as _ldap3_tls
from ldap3.core.exceptions import LDAPException
from ldap3.utils.conv import escape_filter_chars

# Matching-rule-in-chain (Active Directory): transitive membership resolved by the server.
IN_CHAIN = "1.2.840.113556.1.4.1941"
PAGE_SIZE = 500


class DirectoryError(Exception):
    pass


_orig_match_hostname = _ldap3_tls.match_hostname


def _match_hostname(cert, hostname):
    """ldap3 falls back to a Python 3.4 copy of match_hostname on current Pythons, and that copy rejects every
    IP-address host. Accept an IP only when it equals an iPAddress SAN; names keep ldap3's DNS/wildcard rules."""
    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        return _orig_match_hostname(cert, hostname)
    for kind, value in (cert or {}).get("subjectAltName", ()):
        if kind == "IP Address":
            try:
                if ipaddress.ip_address(value) == ip:
                    return
            except ValueError:
                continue
    raise _ldap3_tls.CertificateError(f"hostname {hostname!r} doesn't match any iPAddress in the certificate")


_ldap3_tls.match_hostname = _match_hostname


def default_factory(cfg, user=None, password=None):
    # Certificate and host name are always checked unless the admin turned `verify` off explicitly.
    tls = Tls(validate=ssl.CERT_REQUIRED if cfg.get("verify", True) else ssl.CERT_NONE, ca_certs_file=cfg.get("ca_file") or None)
    server = Server(cfg["url"], tls=tls, connect_timeout=5, get_info="NO_INFO")
    # auto_referrals=False: never follow a referral (it could send the bind password to another host).
    return Connection(server, user=user, password=password, receive_timeout=10, raise_exceptions=False, auto_referrals=False)


def open_bound(conn, cfg):
    conn.open()
    if cfg.get("start_tls") and not str(cfg.get("url", "")).lower().startswith("ldaps://"):
        # start_tls() reports failure through its return value when exceptions are off; a failed upgrade
        # must never fall through to a plaintext bind.
        if not conn.start_tls():
            raise DirectoryError("StartTLS failed: " + str((conn.result or {}).get("description") or "certificate or host name not accepted"))
    return conn.bind()


def split_login(username):
    """('local', 'domain') from `user`, `user@domain` (UPN) or `DOMAIN\\user`."""
    if "\\" in username:
        dom, _, local = username.partition("\\")
        return local, dom
    if "@" in username:
        local, _, dom = username.rpartition("@")
        return local, dom
    return username, ""


def build_user_filter(template, username):
    """{username} is the text as typed, {local} the part before @ (or after DOMAIN\\), {domain} the rest.
    All values are escaped, so no input can change the shape of the filter."""
    local, dom = split_login(username)
    return (template.replace("{username}", escape_filter_chars(username)).replace("{local}", escape_filter_chars(local)).replace("{domain}", escape_filter_chars(dom)))


def search_paged(conn, base, flt, attributes, page=PAGE_SIZE, limit=5000, info=None):
    """RFC 2696 paged search so directories with a search size limit still return every entry.
    Returns a list of (dn, attributes dict). Falls back to one request when the server ignores paging."""
    out, cookie = [], None
    info = info if info is not None else {}
    while True:
        ok = conn.search(base, flt, attributes=attributes, paged_size=page, paged_cookie=cookie)
        if not ok and (conn.result or {}).get("result") not in (0, 4):  # 4 = sizeLimitExceeded (partial page is still returned)
            if (conn.result or {}).get("result") == 32:  # noSuchObject
                return out
            raise DirectoryError("directory search failed: " + str((conn.result or {}).get("description")))
        if (conn.result or {}).get("result") == 4:
            info["size_limit"] = True   # the server cut the answer short (its own limit)
        for e in conn.entries:
            out.append((e.entry_dn, e.entry_attributes_as_dict))
        if len(out) >= limit:
            break
        cookie = ((conn.result or {}).get("controls") or {}).get("1.2.840.113556.1.4.319", {}).get("value", {}).get("cookie")
        if not cookie:
            break
    return out


def nested_groups(svc, cfg, user_dn):
    """Every group the user belongs to, directly or through nesting, using the AD matching rule
    (member:1.2.840.113556.1.4.1941:=<userDN>). NOT verified against a real Active Directory; see docs/security.md."""
    base = cfg.get("group_base") or cfg["user_base"]
    flt = f"(&(objectClass=group)(member:{IN_CHAIN}:={escape_filter_chars(user_dn)}))"
    return [dn for dn, _ in search_paged(svc, base, flt, ["cn"])]


def lookup_and_bind(cfg, username, password, factory=default_factory):
    if not username or not password:
        raise DirectoryError("invalid credentials")
    svc = factory(cfg, cfg.get("bind_dn") or None, cfg.get("bind_password") or None)
    try:
        if not open_bound(svc, cfg):
            raise DirectoryError("directory service bind failed")
        flt = build_user_filter(cfg["user_filter"], username)
        attrs = [cfg["group_attr"], cfg["display_attr"], "cn", "mail"]
        if not svc.search(cfg["user_base"], flt, attributes=attrs, size_limit=2) or len(svc.entries) != 1:
            raise DirectoryError("invalid credentials")
        entry = svc.entries[0]
        raw = entry.entry_attributes_as_dict
        dn = entry.entry_dn
        groups = [str(g) for g in (raw.get(cfg["group_attr"]) or [])]
        display = next(iter(raw.get(cfg["display_attr"]) or raw.get("cn") or [username]), username)
        if cfg.get("nested_groups"):
            seen = {g.lower() for g in groups}
            groups += [g for g in nested_groups(svc, cfg, dn) if g.lower() not in seen]
    except LDAPException as e:
        raise DirectoryError(f"directory error: {e}")
    finally:
        try:
            svc.unbind()
        except Exception:
            pass
    user = factory(cfg, dn, password)
    try:
        if not open_bound(user, cfg):
            raise DirectoryError("invalid credentials")
    except LDAPException:
        raise DirectoryError("invalid credentials")
    finally:
        try:
            user.unbind()
        except Exception:
            pass
    mail = next(iter(raw.get("mail") or []), "")
    return {"dn": dn, "groups": groups, "display": str(display), "mail": str(mail)}


def lookup_users(cfg, usernames, factory=default_factory):
    """Current directory data for known login names, with the service account and the same user filter, base and group
    handling as a sign-in (so the result is what a login would see now), but without a password.
    Returns {username: {"dn","groups","display","mail"}, None when the filter matches nothing, False when it matches several}.
    Raises DirectoryError when the directory cannot be used at all (nothing is returned then: the caller changes nothing)."""
    svc = factory(cfg, cfg.get("bind_dn") or None, cfg.get("bind_password") or None)
    out = {}
    try:
        if not open_bound(svc, cfg):
            raise DirectoryError("directory service bind failed")
        attrs = [cfg["group_attr"], cfg["display_attr"], "cn", "mail"]
        for username in usernames:
            flt = build_user_filter(cfg["user_filter"], username)
            found = svc.search(cfg["user_base"], flt, attributes=attrs, size_limit=2)
            res = (svc.result or {}).get("result")
            if res not in (0, 4, 32) and not found:   # 32 = noSuchObject (base vanished): the user is simply not there
                raise DirectoryError("directory search failed: " + str((svc.result or {}).get("description")))
            if not found or not svc.entries:
                out[username] = None
                continue
            if len(svc.entries) != 1:
                out[username] = False   # ambiguous: the filter matches several entries; nobody is changed on that basis
                continue
            entry = svc.entries[0]
            raw = entry.entry_attributes_as_dict
            groups = [str(g) for g in (raw.get(cfg["group_attr"]) or [])]
            if cfg.get("nested_groups"):
                seen = {g.lower() for g in groups}
                groups += [g for g in nested_groups(svc, cfg, entry.entry_dn) if g.lower() not in seen]
            display = next(iter(raw.get(cfg["display_attr"]) or raw.get("cn") or [username]), username)
            out[username] = {"dn": entry.entry_dn, "groups": groups, "display": str(display), "mail": str(next(iter(raw.get("mail") or []), ""))}
    except LDAPException as e:
        raise DirectoryError(f"directory error: {e}")
    finally:
        try:
            svc.unbind()
        except Exception:
            pass
    return out


def transport(cfg):
    url = str(cfg.get("url", "")).lower()
    if url.startswith("ldaps://"):
        return "ldaps"
    return "starttls" if cfg.get("start_tls") else "plain"


def probe(cfg, factory=default_factory):
    svc = factory(cfg, cfg.get("bind_dn") or None, cfg.get("bind_password") or None)
    try:
        if not open_bound(svc, cfg):
            raise DirectoryError("service account bind failed")
        found = svc.search(cfg["user_base"], "(objectClass=*)", size_limit=1)
    except LDAPException as e:
        raise DirectoryError(f"directory error: {e}")
    finally:
        try:
            svc.unbind()
        except Exception:
            pass
    return bool(found)




# ---- directory browsing (Users > Directory) ---------------------------------------------------------------------------
BROWSE_CAP = 2000
_LOGIN_ATTR = re.compile(r"\(\s*([A-Za-z][\w.-]*)\s*=\s*\{(?:username|local)\}")
SEARCH_ATTRS = ("uid", "sAMAccountName", "userPrincipalName", "mail", "cn", "displayName")


def login_attr(cfg):
    """The attribute the configured user filter matches the typed login name against (uid, sAMAccountName, ...)."""
    m = _LOGIN_ATTR.search(cfg.get("user_filter", ""))
    return m.group(1) if m else "uid"


def list_filter(cfg, q=""):
    """Filter that selects every user the login filter could ever find (its {username} parts become `*`), optionally
    narrowed by a free-text term. The term is escaped as a whole, so it can only ever be literal text."""
    base = cfg["user_filter"]
    for ph in ("{username}", "{local}", "{domain}"):
        base = base.replace(ph, "*")
    q = "".join(c for c in (q or "") if ord(c) >= 32 and ord(c) != 127).strip()[:100]
    if not q:
        return base
    esc = escape_filter_chars(q)
    attrs = []
    for a in (login_attr(cfg), cfg.get("display_attr") or "displayName", *SEARCH_ATTRS):
        if a not in attrs:
            attrs.append(a)
    return f"(&{base}(|" + "".join(f"({a}=*{esc}*)" for a in attrs) + "))"


def _first(v, default=""):
    if isinstance(v, (list, tuple)):
        v = v[0] if v else default
    return str(v) if v not in (None, "") else default


def browse_users(cfg, q="", offset=0, size=50, factory=default_factory, cap=BROWSE_CAP):
    """Users under user_base. The whole (capped) match set is read with RFC 2696 paging and sorted by login name; `offset`/`size`
    slice it, because a paged-results cookie is bound to one connection and cannot be handed back to the browser.
    Returns {"entries": [...], "total": <matches read>, "truncated": <there are more than `cap` / the server stopped early>}."""
    svc = factory(cfg, cfg.get("bind_dn") or None, cfg.get("bind_password") or None)
    la, disp, gattr = login_attr(cfg), cfg.get("display_attr") or "displayName", cfg.get("group_attr") or "memberOf"
    attrs = list(dict.fromkeys([la, disp, gattr, *SEARCH_ATTRS]))
    try:
        if not open_bound(svc, cfg):
            raise DirectoryError("directory service bind failed")
        info = {}
        rows = search_paged(svc, cfg["user_base"], list_filter(cfg, q), attrs, page=min(PAGE_SIZE, cap + 1), limit=cap + 1, info=info)
        truncated = len(rows) > cap or bool(info.get("size_limit"))
        rows = sorted(rows[:cap], key=lambda r: (_first(r[1].get(la)) or r[0]).lower())
        chunk = rows[max(0, offset): max(0, offset) + size]
        entries = []
        for dn, a in chunk:
            groups = [str(g) for g in (a.get(gattr) or [])]
            if cfg.get("nested_groups"):
                seen = {g.lower() for g in groups}
                groups += [g for g in nested_groups(svc, cfg, dn) if g.lower() not in seen]
            name = _first(a.get(la)) or _first(a.get("uid")) or _first(a.get("sAMAccountName")) or _first(a.get("cn"))
            entries.append({"dn": dn, "username": name, "display": _first(a.get(disp)) or _first(a.get("cn")) or name, "email": _first(a.get("mail")), "groups": groups})
    except LDAPException as e:
        raise DirectoryError(f"directory error: {e}")
    finally:
        try:
            svc.unbind()
        except Exception:
            pass
    return {"entries": entries, "total": len(rows), "truncated": truncated}
