import os
import secrets
from dataclasses import dataclass, field


def _csv(name, default=""):
    return [v.strip() for v in os.environ.get(name, default).split(",") if v.strip()]


def _bool(name, default):
    return os.environ.get(name, str(default)).lower() in ("1", "true", "yes")


@dataclass
class Settings:
    auth_mode: str = field(default_factory=lambda: os.environ.get("AUTH_MODE", "ldap"))
    jwt_secret: str = field(default_factory=lambda: os.environ.get("SESSION_SECRET") or os.environ.get("JWT_SECRET") or secrets.token_urlsafe(48))
    jwt_ttl_seconds: int = field(default_factory=lambda: int(os.environ.get("JWT_TTL_SECONDS", "28800")))
    local_admin_user: str = field(default_factory=lambda: os.environ.get("LOCAL_ADMIN_USER", "admin"))
    local_admin_password: str = field(default_factory=lambda: os.environ.get("LOCAL_ADMIN_PASSWORD", ""))
    ldap_url: str = field(default_factory=lambda: os.environ.get("LDAP_URL", ""))
    ldap_start_tls: bool = field(default_factory=lambda: _bool("LDAP_START_TLS", False))
    ldap_ca_file: str = field(default_factory=lambda: os.environ.get("LDAP_CA_FILE", ""))
    ldap_verify: bool = field(default_factory=lambda: _bool("LDAP_VERIFY", True))
    ldap_bind_dn: str = field(default_factory=lambda: os.environ.get("LDAP_BIND_DN", ""))
    ldap_bind_password: str = field(default_factory=lambda: os.environ.get("LDAP_BIND_PASSWORD", ""))
    ldap_user_base: str = field(default_factory=lambda: os.environ.get("LDAP_USER_BASE", ""))
    ldap_user_filter: str = field(default_factory=lambda: os.environ.get("LDAP_USER_FILTER", "(&(objectClass=person)(sAMAccountName={username}))"))
    ldap_group_attr: str = field(default_factory=lambda: os.environ.get("LDAP_GROUP_ATTR", "memberOf"))
    ldap_display_attr: str = field(default_factory=lambda: os.environ.get("LDAP_DISPLAY_ATTR", "displayName"))
    ldap_admin_groups: list = field(default_factory=lambda: _csv("LDAP_ADMIN_GROUPS"))
    ldap_viewer_groups: list = field(default_factory=lambda: _csv("LDAP_VIEWER_GROUPS"))
    ldap_operator_groups: list = field(default_factory=lambda: _csv("LDAP_OPERATOR_GROUPS"))
    ldap_approver_groups: list = field(default_factory=lambda: _csv("LDAP_APPROVER_GROUPS"))
    ldap_resync_interval: int = field(default_factory=lambda: int(os.environ.get("LDAP_RESYNC_INTERVAL", "900")))  # seconds between directory role resyncs of known LDAP users; 0 = off
    kube_mode: str = field(default_factory=lambda: os.environ.get("KUBE_MODE", "auto"))
    kubeconfig: str = field(default_factory=lambda: os.environ.get("KUBECONFIG", ""))
    kube_context: str = field(default_factory=lambda: os.environ.get("KUBE_CONTEXT", ""))
    kube_api_server: str = field(default_factory=lambda: os.environ.get("KUBE_API_SERVER", ""))
    kube_token: str = field(default_factory=lambda: os.environ.get("KUBE_TOKEN", ""))
    kube_ca_file: str = field(default_factory=lambda: os.environ.get("KUBE_CA_FILE", ""))
    kube_insecure: bool = field(default_factory=lambda: _bool("KUBE_INSECURE_SKIP_TLS_VERIFY", False))
    namespace: str = field(default_factory=lambda: os.environ.get("CERTROTATE_NAMESPACE", "certrotate-system"))
    database_url: str = field(default_factory=lambda: os.environ.get("DATABASE_URL", ""))  # empty = SQLite in data_dir; postgresql://... = PostgreSQL
    data_dir: str = field(default_factory=lambda: os.environ.get("DATA_DIR", "./data"))
    backup_dir: str = field(default_factory=lambda: os.environ.get("BACKUP_DIR", ""))  # set to enable scheduled SQLite backups
    backup_interval: int = field(default_factory=lambda: int(os.environ.get("BACKUP_INTERVAL_SECONDS", "86400")))
    backup_keep: int = field(default_factory=lambda: int(os.environ.get("BACKUP_KEEP", "14")))
    discovery_interval: int = field(default_factory=lambda: int(os.environ.get("DISCOVERY_INTERVAL_SECONDS", "600")))
    renew_before_days: int = field(default_factory=lambda: int(os.environ.get("RENEW_BEFORE_DAYS", "30")))
    warn_days: int = field(default_factory=lambda: int(os.environ.get("WARN_DAYS", "30")))
    key_algorithm: str = field(default_factory=lambda: os.environ.get("KEY_ALGORITHM", "RSA-3072"))
    ca_bundle_file: str = field(default_factory=lambda: os.environ.get("CA_BUNDLE_FILE", ""))
    system_namespace_prefixes: list = field(default_factory=lambda: _csv("SYSTEM_NAMESPACE_PREFIXES", "openshift,openshift-*,kube-*"))  # namespaces (exact or glob) whose certificates are "system"
    managed_label: str = field(default_factory=lambda: os.environ.get("MANAGED_LABEL", ""))
    verify_timeout: int = field(default_factory=lambda: int(os.environ.get("VERIFY_TIMEOUT_SECONDS", "10")))
    verify_retries: int = field(default_factory=lambda: int(os.environ.get("VERIFY_RETRIES", "3")))
    verify_connect_host: str = field(default_factory=lambda: os.environ.get("VERIFY_CONNECT_HOST", ""))
    frontend_dir: str = field(default_factory=lambda: os.environ.get("FRONTEND_DIR", ""))
    cors_origins: list = field(default_factory=lambda: _csv("CORS_ORIGINS"))
    retention_days: int = 7
    issuer_timeout: int = field(default_factory=lambda: int(os.environ.get("ISSUER_TIMEOUT_SECONDS", "0")))  # 0 = adapter defaults (15-30 s per call)
    stuck_minutes: int = field(default_factory=lambda: int(os.environ.get("REQUEST_STUCK_MINUTES", "60")))  # Applying/Verifying/Requested older than this are failed
    audit_retention_days: int = field(default_factory=lambda: int(os.environ.get("AUDIT_RETENTION_DAYS", "0")))  # 0 = keep forever
    audit_archive_dir: str = field(default_factory=lambda: os.environ.get("AUDIT_ARCHIVE_DIR", ""))  # default DATA_DIR/audit-archive
    engine_interval: int = field(default_factory=lambda: int(os.environ.get("ENGINE_INTERVAL_SECONDS", "30")))
    cookie_secure: str = field(default_factory=lambda: os.environ.get("COOKIE_SECURE", "auto"))
    metrics_token: str = field(default_factory=lambda: os.environ.get("METRICS_TOKEN", ""))
    allow_self_approval: bool = field(default_factory=lambda: _bool("ALLOW_SELF_APPROVAL", False))
    log_level: str = field(default_factory=lambda: os.environ.get("LOG_LEVEL", "INFO"))
    public_url: str = field(default_factory=lambda: os.environ.get("PUBLIC_URL", ""))
