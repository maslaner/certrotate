#!/usr/bin/env bash
# Registers the cluster in a running CertRotate with a ServiceAccount token and runs discovery.
. "$(dirname "$0")/lib.sh"
check_tools
[ -n "${E2E_HOST:-}" ] || die "run 01-setup.sh first"

API_SERVER=$(oc whoami --show-server)
TOKEN=$(oc -n "$E2E_NS" create token certrotate-e2e --duration=2h)
CA_PEM=""
CA_B64=$(oc config view --raw --minify -o jsonpath='{.clusters[0].cluster.certificate-authority-data}' 2>/dev/null || true)
if [ -n "$CA_B64" ]; then
  CA_PEM=$(printf '%s' "$CA_B64" | base64 -d)
else
  CA_FILE=$(oc config view --raw --minify -o jsonpath='{.clusters[0].cluster.certificate-authority}' 2>/dev/null || true)
  [ -n "$CA_FILE" ] && [ -f "$CA_FILE" ] && CA_PEM=$(cat "$CA_FILE")
fi
[ -z "${CA_PEM_FILE:-}" ] || CA_PEM=$(cat "$CA_PEM_FILE")
[ -n "$CA_PEM" ] || die "no API server CA in the kubeconfig; export it and set CA_PEM_FILE"

log "login to $CERTROTATE_URL as $CERTROTATE_USER"
login

log "register cluster $CERTROTATE_CLUSTER_NAME ($API_SERVER)"
CLUSTER_ID=$(api POST /api/settings/clusters "$(jq -nc --arg n "$CERTROTATE_CLUSTER_NAME" --arg s "$API_SERVER" --arg t "$TOKEN" --arg ca "$CA_PEM" \
  '{name:$n,mode:"token",api_server:$s,token:$t,ca_pem:$ca}')" | jq -r '.id')
[ -n "$CLUSTER_ID" ] || die "cluster registration returned no id"
save CLUSTER_ID "$CLUSTER_ID"

log "trigger discovery"
api POST /api/discovery/run '{}' >/dev/null

log "waiting for the test Route to appear in the inventory"
end=$((SECONDS + WAIT_SECONDS))
CERT_ID=""
while [ $SECONDS -lt $end ]; do
  CERT_ID=$(api GET "/api/certificates?cluster=$CLUSTER_ID" | jq -r --arg ns "$E2E_NS" --arg n "$E2E_ROUTE_NAME" \
    '.[] | select(.namespace==$ns and .name==$n) | .id' | head -n1)
  [ -n "$CERT_ID" ] && break
  api POST /api/discovery/run '{}' >/dev/null || true
  sleep 10
done
[ -n "$CERT_ID" ] || die "Route $E2E_NS/$E2E_ROUTE_NAME was not discovered within ${WAIT_SECONDS}s"
save CERT_ID "$CERT_ID"
log "discovered certificate id $CERT_ID"
