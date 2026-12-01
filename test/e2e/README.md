# End-to-end test (OpenShift Local / CRC)

Status: these scripts have NOT been run. There is no CRC or OpenShift cluster in the environment where they were written. They passed `bash -n`, and the openssl parts (self-signed certificate, CSR signing with an explicit serial, `s_client` serial comparison) were exercised locally against `openssl s_server`. Everything that talks to `oc` or to the CertRotate API is unverified.

## What it does

1. `01-setup.sh`: creates namespace `certrotate-e2e`, a Route `e2e-cert` serving a 20-day self-signed certificate (the Route has a Service without pods; the router still completes the TLS handshake), a ServiceAccount `certrotate-e2e` bound to the discovery and rotate ClusterRoles, and a Role for secrets in `certrotate-system`.
2. `02-register.sh`: logs in (`POST /api/auth/login`), registers the cluster in token mode (`POST /api/settings/clusters`), runs discovery (`POST /api/discovery/run`) and waits until the Route is in the inventory.
3. `03-rotate.sh`: creates a manual-issuer request (`POST /api/requests`), signs the returned CSR with a throwaway local CA, imports it (`POST /api/requests/{id}/import`) and polls `openssl s_client` until the Route serves the new serial.
4. `99-cleanup.sh`: removes the cluster from CertRotate, RBAC, namespace and local state.
5. `run.sh`: runs 1 to 3 and always cleans up on exit (`E2E_KEEP=1` to keep resources).

## Prerequisites

- `oc` logged in to the CRC cluster as a cluster-admin (`oc login -u kubeadmin ...`), plus `curl`, `openssl`, `jq`, `base64`, bash 4.4+.
- A running CertRotate that can reach the CRC API server and, if it is the verifier, the router. For CertRotate on the same CRC cluster use `helm install` from `charts/certrotate` or `deploy/openshift.yaml`; the ClusterRoles named by `DISCOVERY_ROLE` (default `certrotate-discovery`) and `ROTATE_ROLE` (default `certrotate-rotate`) must exist on the target cluster. With the Helm chart they are named `<release>-certrotate-discovery` and `<release>-certrotate-rotate` (`<release>-certrotate` when the release name does not contain `certrotate`); set the variables accordingly.
- A CertRotate admin account (`AUTH_MODE=local` is simplest for tests).
- The machine running the scripts must resolve `*.apps-crc.testing` (CRC does this by default on the host) or you set `ROUTE_CONNECT=<router-ip>:443`.

## Variables

| Variable | Default | Meaning |
|---|---|---|
| `CERTROTATE_URL` | required | Base URL, for example `https://certrotate-certrotate-system.apps-crc.testing` |
| `CERTROTATE_USER` / `CERTROTATE_PASSWORD` | `admin` / required | Login |
| `CERTROTATE_CLUSTER_NAME` | `crc-e2e` | Name used when registering the cluster |
| `CURL_OPTS` | empty | For example `-k` when the CertRotate route uses the CRC self-signed ingress CA (test only) |
| `CA_PEM_FILE` | from kubeconfig | API server CA to register |
| `ROUTE_CONNECT` | empty | host:port for `s_client` when DNS does not resolve |
| `WAIT_SECONDS` | 300 | Timeout for discovery and for the rotation to land |
| `E2E_KEEP` | 0 | 1 to skip cleanup in `run.sh` |

## API usage

The scripts use the documented endpoints: cookie login, `X-CertRotate-CSRF: 1` on every write, `POST /api/settings/clusters` (the response `id` is the cluster id used afterwards), `POST /api/discovery/run`, `GET /api/certificates?cluster=<id>`, `POST /api/requests`, `GET /api/requests/{id}/csr`, `POST /api/requests/{id}/import`, `POST /api/requests/{id}/apply` and `DELETE /api/settings/clusters/{id}`.

A policy that requires approval stops the apply until a different user approves; the test waits for `WAIT_SECONDS` but does not approve. Routes are not critical, so the default setup needs no approval.

Run: `CERTROTATE_URL=... CERTROTATE_PASSWORD=... ./test/e2e/crc/run.sh`

## LDAP and OIDC (local, no cluster)

Both run against a throw-away real service and a CertRotate you started yourself (for example `make demo`, which serves `admin` / `admin123` on port 8099).

- `test/e2e/ldap/run.sh`: OpenLDAP (slapd) with a generated CA. Login matrix on plain LDAP, UPN / `DOMAIN\user` forms, LDAPS with the right CA, wrong CA, host name mismatch, `verify=false`, StartTLS (right CA, wrong CA, mismatch). Needs `slapd`, `ldap-utils`, `openssl`. The login throttle counts failures for five minutes, so restart CertRotate between two runs. Verified here; nested groups (Active Directory matching rule) are NOT covered because OpenLDAP does not implement it.
- `test/e2e/oidc/run.sh`: Keycloak 26 in Docker (realm import in `realm.json.tpl`: client `certrotate` with PKCE, group membership mapper, users ayse/mehmet/can/nobody). `check.py` drives the real Keycloak login form over HTTP and asserts roles, the Test button, denied users, tampered `state`, break-glass login and disabling SSO. Usage: `CERTROTATE_URL=http://127.0.0.1:8099 CERTROTATE_PASSWORD=admin123 test/e2e/oidc/run.sh` (the URL is also registered as the redirect URI, so use the address a browser would use).
