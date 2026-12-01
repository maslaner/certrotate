#!/usr/bin/env bash
# Registers the cluster you are logged in to (oc) in a running CertRotate using the
# ServiceAccount from deploy/openshift-rbac.yaml. Apply that file first.
#   CERTROTATE_URL=https://certrotate.example CERTROTATE_PASSWORD=... deploy/register-cluster.sh [name]
# The token comes from a service-account-token Secret, so it does not expire;
# delete the Secret to revoke it.
set -euo pipefail
: "${CERTROTATE_URL:?}"; : "${CERTROTATE_PASSWORD:?}"; : "${CERTROTATE_USER:=admin}"
NAME=${1:-$(oc whoami --show-server | sed -E 's#https?://##; s#[:/].*##')}
NS=${CERTROTATE_APP_NAMESPACE:-certrotate-system}
SA=${CERTROTATE_SA:-certrotate}
oc -n "$NS" get sa "$SA" >/dev/null || { echo "ServiceAccount $NS/$SA missing: oc apply -f deploy/openshift-rbac.yaml" >&2; exit 1; }
oc -n "$NS" apply -f - >/dev/null <<YAML
apiVersion: v1
kind: Secret
metadata:
  name: $SA-api-token
  annotations: {kubernetes.io/service-account.name: $SA}
type: kubernetes.io/service-account-token
YAML
for _ in $(seq 1 20); do TOKEN=$(oc -n "$NS" get secret "$SA-api-token" -o jsonpath='{.data.token}' | base64 -d); [ -n "$TOKEN" ] && break; sleep 1; done
[ -n "${TOKEN:-}" ] || { echo "token was not populated" >&2; exit 1; }
CA=$(oc config view --raw --minify -o jsonpath='{.clusters[0].cluster.certificate-authority-data}' | base64 -d)
J=(-H 'Content-Type: application/json' -H 'X-CertRotate-CSRF: 1')
jar=$(mktemp); trap 'rm -f "$jar"' EXIT
curl -fsS -c "$jar" "${J[@]}" -d "$(jq -nc --arg u "$CERTROTATE_USER" --arg p "$CERTROTATE_PASSWORD" '{username:$u,password:$p}')" "$CERTROTATE_URL/api/auth/login" >/dev/null
curl -fsS -b "$jar" "${J[@]}" -d "$(jq -nc --arg n "$NAME" --arg s "$(oc whoami --show-server)" --arg t "$TOKEN" --arg ca "$CA" '{name:$n,mode:"token",api_server:$s,token:$t,ca_pem:$ca}')" "$CERTROTATE_URL/api/settings/clusters" | jq -c '{id,name,status}'
