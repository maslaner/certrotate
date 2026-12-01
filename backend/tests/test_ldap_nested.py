"""Nested groups and UPN / DOMAIN\\user logins against ldap3's MOCK directory.

The Active Directory matching rule (member:1.2.840.113556.1.4.1941:=<dn>) is NOT implemented by the mock; the
connection class below emulates it (transitive closure over `member`). This proves CertRotate builds the right
query and consumes the answer, not that a real Active Directory evaluates it that way. It was never run against AD."""
import re

import pytest
from ldap3 import MOCK_SYNC, Connection, Server
from ldap3.utils.conv import escape_filter_chars

from app.infra import ldap as directory
from app.services import auth

RULE = re.compile(r"\(member:1\.2\.840\.113556\.1\.4\.1941:=(.+)\)\)$")
USER_DN = "cn=Ayse Y,ou=users,dc=corp"
GROUPS = {  # dn -> members (users or groups)
    "cn=helpdesk,ou=groups,dc=corp": [USER_DN],
    "cn=it-staff,ou=groups,dc=corp": ["cn=helpdesk,ou=groups,dc=corp"],
    "cn=cert-admins,ou=groups,dc=corp": ["cn=it-staff,ou=groups,dc=corp"],       # admin only through two levels of nesting
    "cn=cert-viewers,ou=groups,dc=corp": ["cn=someone-else,ou=users,dc=corp"],
    "cn=loop-a,ou=groups,dc=corp": ["cn=loop-b,ou=groups,dc=corp", USER_DN],     # cycles must terminate
    "cn=loop-b,ou=groups,dc=corp": ["cn=loop-a,ou=groups,dc=corp"],
}


def closure(user_dn):
    found, todo = set(), [user_dn.lower()]
    while todo:
        cur = todo.pop()
        for g, members in GROUPS.items():
            if g not in found and cur in [m.lower() for m in members]:
                found.add(g)
                todo.append(g)
    return found


class EmulatedAd(Connection):
    seen_filters = []

    def search(self, search_base, search_filter, **kw):
        self.seen_filters.append(search_filter)
        m = RULE.search(search_filter)
        if m:
            dn = re.sub(r"\\([0-9a-f]{2})", lambda x: chr(int(x.group(1), 16)), m.group(1))
            names = sorted(closure(dn))
            if not names:
                return super().search(search_base, "(cn=__none__)", **kw)
            return super().search(search_base, "(&(objectClass=group)(|" + "".join(f"(cn={n.split(',')[0][3:]})" for n in names) + "))", **kw)
        return super().search(search_base, search_filter, **kw)


@pytest.fixture
def factory():
    server = Server("fake")
    seed = Connection(server, user="cn=svc,dc=corp", password="svcpw", client_strategy=MOCK_SYNC)
    seed.strategy.add_entry("cn=svc,dc=corp", {"userPassword": "svcpw", "objectClass": "person"})
    seed.strategy.add_entry(USER_DN, {"userPassword": "pw", "objectClass": "person", "sAMAccountName": "ayse", "userPrincipalName": "ayse@corp.test", "displayName": "Ayşe", "memberOf": ["cn=helpdesk,ou=groups,dc=corp"]})
    seed.strategy.add_entry("cn=Eve,ou=users,dc=corp", {"userPassword": "pw", "objectClass": "person", "sAMAccountName": "eve", "userPrincipalName": "eve@other.test", "displayName": "Eve"})
    for g, members in GROUPS.items():
        seed.strategy.add_entry(g, {"objectClass": "group", "member": members})
    return lambda cfg, user=None, password=None: EmulatedAd(server, user=user, password=password, client_strategy=MOCK_SYNC)


CFG = {"url": "ldaps://fake", "bind_dn": "cn=svc,dc=corp", "bind_password": "svcpw", "user_base": "ou=users,dc=corp", "group_base": "ou=groups,dc=corp",
       "user_filter": "(&(objectClass=person)(|(sAMAccountName={local})(userPrincipalName={username})))", "group_attr": "memberOf", "display_attr": "displayName",
       "admin_groups": ["cert-admins"], "viewer_groups": ["cert-viewers"]}


def test_without_nested_only_direct_groups(factory):
    with pytest.raises(auth.AuthError, match="allowed group"):
        auth.ldap_login(CFG, "ayse", "pw", factory)


def test_nested_resolves_transitive_admin(factory):
    p = auth.ldap_login({**CFG, "nested_groups": True}, "ayse", "pw", factory)
    assert p.roles == ["admin"]
    assert "cn=it-staff,ou=groups,dc=corp" in p.groups and "cn=cert-admins,ou=groups,dc=corp" in p.groups
    assert len([g for g in p.groups if g.lower().startswith("cn=helpdesk")]) == 1  # direct + nested duplicate is folded


def test_nested_query_uses_the_chain_rule_and_escapes_the_dn(factory):
    EmulatedAd.seen_filters.clear()
    directory.lookup_and_bind({**CFG, "nested_groups": True}, "ayse", "pw", factory)
    flt = next(f for f in EmulatedAd.seen_filters if "1.2.840.113556.1.4.1941" in f)
    assert flt == f"(&(objectClass=group)(member:1.2.840.113556.1.4.1941:={escape_filter_chars(USER_DN)}))"


def test_nested_cycle_terminates(factory):
    r = directory.lookup_and_bind({**CFG, "nested_groups": True}, "ayse", "pw", factory)
    assert "cn=loop-a,ou=groups,dc=corp" in r["groups"] and "cn=loop-b,ou=groups,dc=corp" in r["groups"]


def test_nested_user_without_groups_gets_no_extra(factory):
    r = directory.lookup_and_bind({**CFG, "nested_groups": True}, "eve", "pw", factory)
    assert r["groups"] == []


@pytest.mark.parametrize("login", ["ayse", "AYSE", "ayse@corp.test", "CORP\\ayse"])
def test_login_forms(factory, login):
    assert auth.ldap_login({**CFG, "nested_groups": True}, login, "pw", factory).roles == ["admin"]


def test_local_part_filter_ignores_the_domain():
    # documented behaviour: a filter built on {local} accepts any domain suffix, so pin the UPN with {username} when that matters
    assert directory.build_user_filter("(sAMAccountName={local})", "ayse@evil.test") == "(sAMAccountName=ayse)"


def test_upn_only_filter_pins_the_domain(factory):
    strict = {**CFG, "user_filter": "(&(objectClass=person)(userPrincipalName={username}))", "nested_groups": True}
    assert auth.ldap_login(strict, "ayse@corp.test", "pw", factory).roles == ["admin"]
    with pytest.raises(auth.AuthError):
        auth.ldap_login(strict, "ayse@evil.test", "pw", factory)
    with pytest.raises(auth.AuthError):
        auth.ldap_login(strict, "ayse", "pw", factory)


@pytest.mark.parametrize("login", ["ayse)(objectClass=*", "*)(sAMAccountName=*", "a*@x", "CORP\\*", "x@*)(cn=*"])
def test_filter_injection_in_every_form(factory, login):
    with pytest.raises(auth.AuthError):
        auth.ldap_login({**CFG, "nested_groups": True}, login, "pw", factory)


def test_split_login():
    assert directory.split_login("ayse") == ("ayse", "")
    assert directory.split_login("ayse@corp.test") == ("ayse", "corp.test")
    assert directory.split_login("CORP\\ayse") == ("ayse", "CORP")
    assert directory.build_user_filter("(u={local})(d={domain})", "a)(b@c*") == "(u=a\\29\\28b)(d=c\\2a)"


def test_paged_search_helper_on_mock(factory):
    c = factory(CFG, "cn=svc,dc=corp", "svcpw")
    assert c.bind()
    rows = directory.search_paged(c, "ou=groups,dc=corp", "(objectClass=group)", ["cn"], page=2)
    assert len(rows) == len(GROUPS)
