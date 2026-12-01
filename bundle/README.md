# OLM bundle (skeleton)

Status: skeleton. It has not been built into an index, loaded into a catalog, or installed through OLM, and it has not been checked with `operator-sdk bundle validate`. Treat it as a starting point.

CertRotate defines no CustomResourceDefinitions and has no operator. `spec.customresourcedefinitions` is empty and the CSV only wraps the application Deployment and its permissions. OLM therefore gives lifecycle and RBAC installation, not reconciliation. The Helm chart in `charts/certrotate` is the supported installation path.

Known gaps:

- Secret `certrotate-config` (keys `SESSION_SECRET`, `CERTROTATE_SECRET_KEY`, `METRICS_TOKEN`) and PVC `certrotate-data` must be created by hand before installing; the bundle does not ship them.
- The ConfigMap read in `openshift-config` cannot be expressed in a CSV (permissions are scoped to the install namespace). Apply the `certrotate-openshift-config` Role and RoleBinding from `deploy/openshift.yaml` separately.
- `clusterPermissions` merges the read and write roles. There is no read-only variant in the bundle; remove `patch` and `events` rules to get one.
- Image tag, maintainer contact, links and `placeholder` namespace are placeholders. No icon is set.
- `installModes` were chosen without testing against an OperatorGroup.

Build (untested):

    docker build -f bundle/bundle.Dockerfile -t ghcr.io/example/certrotate-bundle:0.6.1 bundle/
    operator-sdk bundle validate ghcr.io/example/certrotate-bundle:0.6.1
