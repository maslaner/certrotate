#!/usr/bin/env bash
# Real-provider check: starts a throw-away Keycloak (realm "corp", confidential client "certrotate" with PKCE, group membership mapper,
# users ayse/mehmet/can/nobody) and walks CertRotate's SSO through Keycloak's real login form.
# Needs docker, curl, python3 with httpx. CertRotate must already be running and reachable at CERTROTATE_URL
# (the same URL is registered as redirect URI in Keycloak, so use the address a browser would use).
# usage: CERTROTATE_URL=http://127.0.0.1:8099 CERTROTATE_PASSWORD=... ./run.sh
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
: "${CERTROTATE_URL:?}"; : "${CERTROTATE_PASSWORD:?}"
: "${KEYCLOAK_IMAGE:=quay.io/keycloak/keycloak:26.0}"; : "${KEYCLOAK_PORT:=8180}"; : "${CLIENT_SECRET:=e2e-client-secret}"
export KEYCLOAK_URL="http://127.0.0.1:$KEYCLOAK_PORT" CLIENT_SECRET CERTROTATE_URL CERTROTATE_PASSWORD
work="$(mktemp -d)"; name="certrotate-e2e-keycloak-$$"
trap 'docker rm -f "$name" >/dev/null 2>&1 || true; rm -rf "$work"' EXIT
sed -e "s|@CLIENT_SECRET@|$CLIENT_SECRET|" -e "s|@CERTROTATE_URL@|${CERTROTATE_URL%/}|" "$here/realm.json.tpl" > "$work/corp-realm.json"
chmod 644 "$work/corp-realm.json"
docker run -d --name "$name" -p "127.0.0.1:$KEYCLOAK_PORT:8080" -e KC_BOOTSTRAP_ADMIN_USERNAME=admin -e KC_BOOTSTRAP_ADMIN_PASSWORD=admin \
  -v "$work/corp-realm.json:/opt/keycloak/data/import/corp-realm.json:ro" "$KEYCLOAK_IMAGE" start-dev --import-realm >/dev/null
echo "waiting for Keycloak..."
for _ in $(seq 1 120); do
  if curl -fs "$KEYCLOAK_URL/realms/corp/.well-known/openid-configuration" >/dev/null 2>&1; then ready=1; break; fi
  sleep 2
done
[ "${ready:-0}" = 1 ] || { docker logs "$name" | tail -30; echo "Keycloak did not become ready"; exit 1; }
PYTHONPATH="${PYTHONPATH:-}:$here/../../../.deps" python3 "$here/check.py"
