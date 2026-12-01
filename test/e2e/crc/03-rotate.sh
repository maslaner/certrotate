#!/usr/bin/env bash
# Manual-issuer rotation: request, sign the CSR with a local CA, import, assert the new serial is served.
. "$(dirname "$0")/lib.sh"
check_tools
[ -n "${CERT_ID:-}" ] || die "run 02-register.sh first"
login

log "create rotation request"
REQ=$(api POST /api/requests "$(jq -nc --arg c "$CLUSTER_ID" --arg id "$CERT_ID" '{cluster:$c,certificate_id:$id,issuer_id:"manual"}')")
REQ_ID=$(jq -r '.id // empty' <<<"$REQ")
CSR=$(jq -r '.csr // empty' <<<"$REQ")
[ -n "$REQ_ID" ] || die "no request id in response"
save REQ_ID "$REQ_ID"
if [ -z "$CSR" ]; then
  end=$((SECONDS + 60))
  while [ -z "$CSR" ] && [ $SECONDS -lt $end ]; do
    sleep 3
    CSR=$(api GET "/api/requests/$REQ_ID/csr" | jq -r '.csr // empty')
  done
fi
[ -n "$CSR" ] || die "request $REQ_ID has no CSR"
printf '%s\n' "$CSR" > "$E2E_WORKDIR/new.csr"
openssl req -in "$E2E_WORKDIR/new.csr" -noout -verify 2>&1 | grep -q 'verify OK' || die "CSR signature invalid"

log "sign CSR with a local CA"
openssl req -x509 -newkey rsa:2048 -nodes -days 30 -sha256 -subj "/CN=CertRotate E2E CA" \
  -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign" \
  -keyout "$E2E_WORKDIR/ca.key" -out "$E2E_WORKDIR/ca.crt" 2>/dev/null
cat > "$E2E_WORKDIR/ext.cnf" <<EXT
basicConstraints=CA:FALSE
keyUsage=digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:$E2E_HOST
EXT
NEW_SERIAL_HEX=$(openssl rand -hex 8 | sed 's/^0*//')
openssl x509 -req -in "$E2E_WORKDIR/new.csr" -CA "$E2E_WORKDIR/ca.crt" -CAkey "$E2E_WORKDIR/ca.key" \
  -set_serial "0x$NEW_SERIAL_HEX" -days 90 -sha256 -extfile "$E2E_WORKDIR/ext.cnf" \
  -out "$E2E_WORKDIR/new.crt" 2>/dev/null
NEW_SERIAL=$(openssl x509 -in "$E2E_WORKDIR/new.crt" -noout -serial | norm_serial)
save NEW_SERIAL "$NEW_SERIAL"
[ "$NEW_SERIAL" != "$OLD_SERIAL" ] || die "new serial equals old serial"

log "import certificate for request $REQ_ID (serial $NEW_SERIAL)"
api POST "/api/requests/$REQ_ID/import" "$(jq -nc --rawfile c "$E2E_WORKDIR/new.crt" --rawfile ch "$E2E_WORKDIR/ca.crt" '{certificate:$c,chain:$ch}')" | jq -c '.'

# A manual-mode request waits for an explicit apply. An administrator may override the maintenance window.
log "apply the request"
APPLY=$(api POST "/api/requests/$REQ_ID/apply" '{"override_window":true}' | jq -c '{status,verified,error}')
echo "$APPLY"
# The router may serve the new certificate briefly before a failed verification rolls it back,
# so the served serial alone is not proof of success.
if [ "$(jq -r '.status' <<<"$APPLY")" != "Active" ] && [ "${E2E_EXPECT_ROLLBACK:-0}" != 1 ]; then die "apply ended as $(jq -r '.status' <<<"$APPLY"): $(jq -r '.error' <<<"$APPLY")"; fi
if [ "${E2E_EXPECT_ROLLBACK:-0}" = 1 ]; then
  [ "$(jq -r '.status' <<<"$APPLY")" = "RolledBack" ] || die "expected RolledBack, got $APPLY"
  sleep 5
  [ "$(s_client_cert "$E2E_HOST" | openssl x509 -noout -serial | norm_serial)" = "$OLD_SERIAL" ] || die "route does not serve the original certificate after rollback"
  log "PASS: verification failed and the original serial $OLD_SERIAL was restored"
  exit 0
fi
# If the policy requires approval, another user must approve it in the UI before the wait below succeeds.
log "waiting up to ${WAIT_SECONDS}s for the Route to serve serial $NEW_SERIAL"
end=$((SECONDS + WAIT_SECONDS))
SERVED=""
while [ $SECONDS -lt $end ]; do
  SERVED=$(s_client_cert "$E2E_HOST" 2>/dev/null | openssl x509 -noout -serial 2>/dev/null | norm_serial || true)
  [ "$SERVED" = "$NEW_SERIAL" ] && break
  sleep 5
done
[ "$SERVED" = "$NEW_SERIAL" ] || die "Route serves serial '${SERVED:-none}', expected $NEW_SERIAL"

ISSUER=$(s_client_cert "$E2E_HOST" | openssl x509 -noout -issuer)
log "PASS: Route $E2E_NS/$E2E_ROUTE_NAME serves new serial $NEW_SERIAL ($ISSUER), previous was $OLD_SERIAL"
