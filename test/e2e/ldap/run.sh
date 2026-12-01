#!/usr/bin/env bash
# Real-directory check: starts a throw-away OpenLDAP (slapd with the memberOf overlay, plain + LDAPS + StartTLS with a throw-away CA)
# and walks CertRotate's login matrix through the API. Needs slapd, ldap-utils, openssl, curl, python3.
# usage: CERTROTATE_URL=http://127.0.0.1:8080 CERTROTATE_PASSWORD=... ./run.sh
# The login throttle counts failures per user for 5 minutes: restart CertRotate (or wait) between two runs.
# Not covered (no Active Directory here): nested_groups via the matching rule, see docs/security.md.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
: "${CERTROTATE_URL:?}"; : "${CERTROTATE_PASSWORD:?}"; : "${CERTROTATE_USER:=admin}"
: "${LDAP_PORT:=3890}"; : "${LDAPS_PORT:=6360}"
work="$(mktemp -d)"; trap 'kill "$(cat "$work/slapd.pid" 2>/dev/null)" 2>/dev/null || true; rm -rf "$work"' EXIT
mkdir "$work/db" "$work/pki"

# --- throw-away PKI: a trusted CA, an unrelated CA, and a server certificate that names only 127.0.0.1 / localhost
pki="$work/pki"
mkca() { # name
  openssl req -x509 -newkey rsa:2048 -nodes -keyout "$pki/$1.key" -out "$pki/$1.pem" -days 2 -subj "/CN=$1" \
    -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign" -addext "subjectKeyIdentifier=hash" 2>/dev/null
}
mkca test-ldap-ca; mkca other-ca
openssl req -newkey rsa:2048 -nodes -keyout "$pki/server.key" -out "$pki/server.csr" -subj "/CN=ldap.corp.test" 2>/dev/null
printf 'subjectAltName=DNS:localhost,IP:127.0.0.1\nauthorityKeyIdentifier=keyid\nbasicConstraints=CA:FALSE\n' > "$pki/ext.cnf"
openssl x509 -req -in "$pki/server.csr" -CA "$pki/test-ldap-ca.pem" -CAkey "$pki/test-ldap-ca.key" -CAcreateserial -out "$pki/server.pem" -days 2 -extfile "$pki/ext.cnf" 2>/dev/null

cat > "$work/slapd.conf" <<CONF
include /etc/ldap/schema/core.schema
include /etc/ldap/schema/cosine.schema
include /etc/ldap/schema/inetorgperson.schema
pidfile $work/slapd.pid
modulepath /usr/lib/ldap
moduleload back_mdb
moduleload memberof
moduleload refint
TLSCACertificateFile $pki/test-ldap-ca.pem
TLSCertificateFile $pki/server.pem
TLSCertificateKeyFile $pki/server.key
database mdb
suffix "dc=corp,dc=test"
rootdn "cn=admin,dc=corp,dc=test"
rootpw svcpass
directory $work/db
overlay memberof
overlay refint
refint_attributes member
CONF
slapd -f "$work/slapd.conf" -h "ldap://127.0.0.1:$LDAP_PORT ldap://127.0.0.2:$LDAP_PORT ldaps://127.0.0.1:$LDAPS_PORT ldaps://127.0.0.2:$LDAPS_PORT"; sleep 1
ldapadd -x -H "ldap://127.0.0.1:$LDAP_PORT" -D cn=admin,dc=corp,dc=test -w svcpass -f "$here/seed.ldif" >/dev/null

H='Content-Type: application/json'; C='X-CertRotate-CSRF: 1'; jar="$work/jar"
curl -fs -c "$jar" -H "$H" -H "$C" -d "{\"username\":\"$CERTROTATE_USER\",\"password\":\"$CERTROTATE_PASSWORD\"}" "$CERTROTATE_URL/api/auth/login" >/dev/null

# configure(url, start_tls, verify, ca_file|"", extra-json)  -> PUT /api/settings/ldap
configure() {
  python3 - "$1" "$2" "$3" "$4" "${5:-}" > "$work/cfg.json" <<'PY'
import json, sys
url, start_tls, verify, ca, extra = sys.argv[1], sys.argv[2] == "true", sys.argv[3] == "true", sys.argv[4], json.loads(sys.argv[5] or "{}")
cfg = {"enabled": True, "url": url, "start_tls": start_tls, "verify": verify, "ca_pem": open(ca).read() if ca else "", "bind_dn": "cn=admin,dc=corp,dc=test", "bind_password": "svcpass",
       "user_base": "ou=people,dc=corp,dc=test", "user_filter": "(&(objectClass=inetOrgPerson)(uid={username}))", "group_attr": "memberOf", "display_attr": "displayName",
       "admin_groups": ["cert-admins"], "viewer_groups": ["cert-viewers"]}
cfg.update(extra)
print(json.dumps(cfg))
PY
  curl -fs -b "$jar" -H "$H" -H "$C" -X PUT "$CERTROTATE_URL/api/settings/ldap" --data-binary "@$work/cfg.json" >/dev/null
}
fail=0
check() { # user pass expected-http expected-substring [label]
  u=${1//\\/\\\\}   # JSON-escape backslashes (DOMAIN\\user)
  out=$(curl -s -w '\n%{http_code}' -H "$H" -H "$C" -d "{\"username\":\"$u\",\"password\":\"$2\"}" "$CERTROTATE_URL/api/auth/login")
  code=${out##*$'\n'}; body=${out%$'\n'*}
  if [ "$code" = "$3" ] && grep -q -- "$4" <<<"$body"; then echo "ok   ${5:-$1} -> $code"; else echo "FAIL ${5:-$1} -> $code (wanted $3 $4) $body"; fail=1; fi
}
ca_ok="$pki/test-ldap-ca.pem"; ca_other="$pki/other-ca.pem"

echo "== plain ldap:// (bind password travels in clear; only for the matrix)"
configure "ldap://127.0.0.1:$LDAP_PORT" false false ""
check ayse ayse-pass 200 '"roles":\["admin"\]'
check mehmet mehmet-pass 200 '"roles":\["viewer"\]'
check nobody nobody-pass 401 'allowed group'
check ayse wrong-pass 401 'invalid credentials'
check ghost x 401 'invalid credentials'
check 'ayse*' ayse-pass 401 'invalid credentials'
check ')(uid=*' x 401 'invalid credentials'
check "$CERTROTATE_USER" "$CERTROTATE_PASSWORD" 200 '"roles"' "break-glass $CERTROTATE_USER"

echo "== UPN / DOMAIN\\user logins through {local} and {username} in the filter"
configure "ldap://127.0.0.1:$LDAP_PORT" false false "" '{"user_filter":"(&(objectClass=inetOrgPerson)(|(uid={local})(mail={username})))"}'
check ayse ayse-pass 200 '"roles":\["admin"\]' 'ayse (uid form)'
check ayse@corp.test ayse-pass 200 '"roles":\["admin"\]' 'ayse@corp.test (mail/UPN form)'
check 'CORP\ayse' ayse-pass 200 '"roles":\["admin"\]' 'CORP\ayse (domain form)'
check '*)(uid=*@corp.test' ayse-pass 401 'invalid credentials' 'filter injection through the local part of a UPN'

echo "== LDAPS with the right CA (certificate verified, host name 127.0.0.1 is in the SAN)"
configure "ldaps://127.0.0.1:$LDAPS_PORT" false true "$ca_ok"
check ayse ayse-pass 200 '"roles":\["admin"\]' 'ldaps + trusted CA'
configure "ldaps://localhost:$LDAPS_PORT" false true "$ca_ok"
check ayse ayse-pass 200 '"roles":\["admin"\]' 'ldaps by name (localhost SAN)'
echo "== LDAPS must be refused when it cannot be trusted"
configure "ldaps://127.0.0.1:$LDAPS_PORT" false true "$ca_other"
check ayse ayse-pass 401 'auth.directory_unavailable' 'ldaps + wrong CA is rejected'
configure "ldaps://127.0.0.2:$LDAPS_PORT" false true "$ca_ok"
check ayse ayse-pass 401 'auth.directory_unavailable' 'ldaps + host name mismatch (127.0.0.2 not in SAN) is rejected'
configure "ldaps://127.0.0.2:$LDAPS_PORT" false false ""
check ayse ayse-pass 200 '"roles":\["admin"\]' 'same address with verify=false works (proves the name check was the reason)'

echo "== StartTLS"
configure "ldap://127.0.0.1:$LDAP_PORT" true true "$ca_ok"
check ayse ayse-pass 200 '"roles":\["admin"\]' 'starttls + trusted CA'
configure "ldap://127.0.0.1:$LDAP_PORT" true true "$ca_other"
check ayse ayse-pass 401 'auth.directory_unavailable' 'starttls + wrong CA is rejected (no fallback to plaintext)'
configure "ldap://127.0.0.2:$LDAP_PORT" true true "$ca_ok"
check ayse ayse-pass 401 'auth.directory_unavailable' 'starttls + host name mismatch is rejected'

echo "== Test button reports the transport"
configure "ldaps://127.0.0.1:$LDAPS_PORT" false true "$ca_ok"
t=$(curl -s -b "$jar" -H "$H" -H "$C" -d '{}' "$CERTROTATE_URL/api/settings/ldap/test")
if grep -q '"step":"transport","ok":true,"detail":"ldaps"' <<<"$t"; then echo "ok   test endpoint transport step"; else echo "FAIL test endpoint: $t"; fail=1; fi
check "$CERTROTATE_USER" "$CERTROTATE_PASSWORD" 200 '"roles"' "break-glass $CERTROTATE_USER with LDAPS configured"
exit $fail
