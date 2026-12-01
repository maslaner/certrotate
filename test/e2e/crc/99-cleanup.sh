#!/usr/bin/env bash
# Removes everything created by the other scripts. Safe to run repeatedly.
. "$(dirname "$0")/lib.sh"
need oc; need curl; need jq

if [ -f "$COOKIES" ] || [ -n "${CERTROTATE_PASSWORD:-}" ]; then
  if (login) 2>/dev/null; then
    if [ -n "${CLUSTER_ID:-}" ]; then
      (api DELETE "/api/settings/clusters/$CLUSTER_ID") >/dev/null 2>&1 \
        && log "cluster $CLUSTER_ID removed from CertRotate" \
        || log "could not remove cluster $CLUSTER_ID from CertRotate (remove it in Settings)"
    fi
  fi
fi

SA="system:serviceaccount:$E2E_NS:certrotate-e2e"
oc adm policy remove-cluster-role-from-user "$DISCOVERY_ROLE" "$SA" >/dev/null 2>&1 || true
oc adm policy remove-cluster-role-from-user "$ROTATE_ROLE" "$SA" >/dev/null 2>&1 || true
oc -n "$CERTROTATE_APP_NAMESPACE" delete rolebinding,role certrotate-e2e-own --ignore-not-found >/dev/null 2>&1 || true
# Secrets left by the rotation (certrotate-pending-*, certrotate-prev-*) hold private keys of the test route
oc -n "$CERTROTATE_APP_NAMESPACE" get secret -l app=certrotate -o json 2>/dev/null \
  | jq -r --arg n ":$E2E_NS:" '.items[] | select((.metadata.annotations["certrotate.io/certificate"] // "") | contains($n)) | "secret/" + .metadata.name' \
  | xargs -r oc -n "$CERTROTATE_APP_NAMESPACE" delete >/dev/null 2>&1 || true
oc delete namespace "$E2E_NS" --ignore-not-found --wait=false >/dev/null
rm -rf "$E2E_WORKDIR"
log "cleanup done"
