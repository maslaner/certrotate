#!/usr/bin/env bash
# Creates the test namespace, a Route serving a 20-day self-signed certificate,
# and a ServiceAccount whose token is later registered in CertRotate.
. "$(dirname "$0")/lib.sh"
check_tools
: > "$STATE"

log "namespace $E2E_NS"
oc get ns "$E2E_NS" >/dev/null 2>&1 || oc create namespace "$E2E_NS"
oc label ns "$E2E_NS" owner=e2e --overwrite >/dev/null

DOMAIN=$(oc get ingresses.config.openshift.io cluster -o jsonpath='{.spec.domain}')
[ -n "$DOMAIN" ] || die "cannot determine ingress domain"
HOST="$E2E_ROUTE_NAME-$E2E_NS.$DOMAIN"
save E2E_HOST "$HOST"

log "self-signed certificate for $HOST, valid 20 days"
openssl req -x509 -newkey rsa:2048 -nodes -days 20 -sha256 \
  -subj "/CN=$HOST" -addext "subjectAltName=DNS:$HOST" \
  -keyout "$E2E_WORKDIR/old.key" -out "$E2E_WORKDIR/old.crt" 2>/dev/null
OLD_SERIAL=$(openssl x509 -in "$E2E_WORKDIR/old.crt" -noout -serial | norm_serial)
save OLD_SERIAL "$OLD_SERIAL"

# The route has a Service but no pods. The router completes the TLS handshake
# with the route certificate and answers 503 afterwards, which is enough here.
oc -n "$E2E_NS" apply -f - <<YAML >/dev/null
apiVersion: v1
kind: Service
metadata: {name: e2e-backend}
spec:
  selector: {app: e2e-backend}
  ports: [{port: 8080, targetPort: 8080}]
YAML
oc -n "$E2E_NS" delete route "$E2E_ROUTE_NAME" --ignore-not-found >/dev/null
oc -n "$E2E_NS" create route edge "$E2E_ROUTE_NAME" --service=e2e-backend --hostname="$HOST" \
  --cert="$E2E_WORKDIR/old.crt" --key="$E2E_WORKDIR/old.key" >/dev/null

log "waiting for the router to serve serial $OLD_SERIAL"
end=$((SECONDS + 120))
until [ "$(s_client_cert "$HOST" 2>/dev/null | openssl x509 -noout -serial 2>/dev/null | norm_serial)" = "$OLD_SERIAL" ]; do
  [ $SECONDS -lt $end ] || die "router did not serve the test certificate (set ROUTE_CONNECT if $HOST does not resolve)"
  sleep 3
done

log "ServiceAccount and RBAC for the registration token"
oc get clusterrole "$DISCOVERY_ROLE" >/dev/null 2>&1 || die "ClusterRole $DISCOVERY_ROLE not found; apply the RBAC from deploy/openshift.yaml on this cluster or set DISCOVERY_ROLE"
oc get clusterrole "$ROTATE_ROLE" >/dev/null 2>&1 || die "ClusterRole $ROTATE_ROLE not found; set ROTATE_ROLE"
oc get ns "$CERTROTATE_APP_NAMESPACE" >/dev/null 2>&1 || oc create namespace "$CERTROTATE_APP_NAMESPACE"
oc -n "$E2E_NS" create serviceaccount certrotate-e2e --dry-run=client -o yaml | oc apply -f - >/dev/null
SA="system:serviceaccount:$E2E_NS:certrotate-e2e"
oc adm policy add-cluster-role-to-user "$DISCOVERY_ROLE" "$SA" >/dev/null
oc adm policy add-cluster-role-to-user "$ROTATE_ROLE" "$SA" >/dev/null
oc apply -f - <<YAML >/dev/null
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata: {name: certrotate-e2e-own, namespace: $CERTROTATE_APP_NAMESPACE}
rules:
  - {apiGroups: [""], resources: [secrets], verbs: [create, get, update, patch, delete]}
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata: {name: certrotate-e2e-own, namespace: $CERTROTATE_APP_NAMESPACE}
roleRef: {apiGroup: rbac.authorization.k8s.io, kind: Role, name: certrotate-e2e-own}
subjects: [{kind: ServiceAccount, name: certrotate-e2e, namespace: $E2E_NS}]
YAML
log "setup complete: host=$HOST old serial=$OLD_SERIAL"
