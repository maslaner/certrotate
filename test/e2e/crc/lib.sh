#!/usr/bin/env bash
# Shared helpers. Source this file; do not execute it.
set -euo pipefail

: "${E2E_NS:=certrotate-e2e}"
: "${E2E_ROUTE_NAME:=e2e-cert}"
: "${CERTROTATE_URL:?set CERTROTATE_URL, for example https://certrotate.apps-crc.testing}"
: "${CERTROTATE_USER:=admin}"
: "${CERTROTATE_PASSWORD:?set CERTROTATE_PASSWORD}"
: "${CERTROTATE_CLUSTER_NAME:=crc-e2e}"
: "${CERTROTATE_APP_NAMESPACE:=certrotate-system}"
: "${DISCOVERY_ROLE:=certrotate-discovery}"
: "${ROTATE_ROLE:=certrotate-rotate}"
# host:port to open the TCP connection to when the route host does not resolve from this machine
: "${ROUTE_CONNECT:=}"
: "${CURL_OPTS:=}"
: "${WAIT_SECONDS:=300}"

E2E_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
: "${E2E_WORKDIR:=$E2E_DIR/.state}"
mkdir -p "$E2E_WORKDIR"
chmod 700 "$E2E_WORKDIR"
COOKIES="$E2E_WORKDIR/cookies.txt"
STATE="$E2E_WORKDIR/state.env"
[ -f "$STATE" ] && . "$STATE"

log()  { printf '[%s] %s\n' "$(date +%H:%M:%S)" "$*"; }
die()  { printf 'FAIL: %s\n' "$*" >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || die "missing required command: $1"; }
save() { printf '%s=%q\n' "$1" "$2" >> "$STATE"; export "$1=$2"; }

check_tools() { for t in oc curl openssl jq base64; do need "$t"; done; oc whoami >/dev/null 2>&1 || die "oc is not logged in"; }

# api METHOD PATH [JSON_BODY] -> body on stdout; fails on HTTP >= 400
api() {
  local method=$1 path=$2 body=${3:-} out code hdr=()
  hdr+=(-H "X-CertRotate-CSRF: 1")
  out="$E2E_WORKDIR/last-response.json"
  # shellcheck disable=SC2086
  code=$(curl -sS $CURL_OPTS -o "$out" -w '%{http_code}' -X "$method" \
    -b "$COOKIES" -c "$COOKIES" -H 'Content-Type: application/json' -H 'Accept: application/json' \
    "${hdr[@]}" ${body:+--data "$body"} "$CERTROTATE_URL$path") || die "curl failed for $method $path"
  if [ "$code" -ge 400 ]; then
    echo "HTTP $code for $method $path" >&2; sed 's/"token":"[^"]*"/"token":"***"/' "$out" >&2; echo >&2; exit 1
  fi
  cat "$out"
}

login() {
  rm -f "$COOKIES"
  api POST /api/auth/login "$(jq -nc --arg u "$CERTROTATE_USER" --arg p "$CERTROTATE_PASSWORD" '{username:$u,password:$p}')" >/dev/null
}

# s_client_cert HOST -> PEM leaf certificate served for SNI HOST
s_client_cert() {
  local host=$1 target=${ROUTE_CONNECT:-$1:443}
  openssl s_client -connect "$target" -servername "$host" </dev/null 2>/dev/null | openssl x509
}

# normalise a serial: upper case, no leading zeros
norm_serial() { sed -e 's/^serial=//' | tr 'a-f' 'A-F' | sed -e 's/^0*//'; }
