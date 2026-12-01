"""System vs. user certificate classification.

A record is "system" when it belongs to OpenShift/Kubernetes itself: its namespace matches one of the configured
patterns, it is a platform record (APIServer, Ingress componentRoutes, registry, IngressController default certificate,
trust bundle), or it carries the `certrotate.io/system: "true"` label/annotation. `certrotate.io/system: "false"`
forces a record to be a user certificate. The object's own label/annotation wins over the namespace's.
"""
import fnmatch
import re

SYSTEM_KEY = "certrotate.io/system"
DEFAULT_PREFIXES = ["openshift", "openshift-*", "kube-*"]
SCOPES = ("all", "user", "system")
SCOPE_PATTERN = "^(all|user|system)$"
MAX_PATTERNS = 50
_PATTERN_RE = re.compile(r"^[a-z0-9*?][a-z0-9\-*?.]{0,62}$")


class ClassifyError(ValueError):
    pass


def parse_patterns(value):
    """Accept a list or a comma/newline separated string; return a cleaned list or raise ClassifyError."""
    raw = re.split(r"[,\n]", value) if isinstance(value, str) else list(value or [])
    out = []
    for item in raw:
        if not isinstance(item, str):
            raise ClassifyError("each entry must be text")
        item = item.strip().lower()
        if not item:
            continue
        if not _PATTERN_RE.match(item):
            raise ClassifyError(f"'{item}' is not a valid namespace name or pattern (lowercase letters, digits, '-', '*', '?')")
        if item not in out:
            out.append(item)
    if len(out) > MAX_PATTERNS:
        raise ClassifyError(f"at most {MAX_PATTERNS} entries are allowed")
    return out


def override_of(*metas):
    """First explicit `certrotate.io/system` value among the given label/annotation dicts: True, False or None."""
    for m in metas:
        v = str((m or {}).get(SYSTEM_KEY, "")).strip().lower()
        if v == "true":
            return True
        if v == "false":
            return False
    return None


def classify(rec, patterns):
    """Return (system: bool, reason: str). Reasons: override, override_user, platform, namespace, '' (plain user)."""
    ov = rec.get("system_override")
    if ov is True:
        return True, "override"
    if ov is False:
        return False, "override_user"
    if rec.get("kind") == "TrustBundle" or rec.get("roles"):
        return True, "platform"
    ns = rec.get("namespace") or ""
    if any(fnmatch.fnmatchcase(ns, p) for p in patterns):
        return True, "namespace"
    return False, ""


def apply(rec, patterns):
    rec["system"], rec["system_reason"] = classify(rec, patterns)
    return rec


def in_scope(rec, scope):
    if scope == "user":
        return not rec.get("system")
    if scope == "system":
        return bool(rec.get("system"))
    return True


def split_counts(records):
    system = sum(1 for r in records if r.get("system"))
    return {"user": len(records) - system, "system": system, "all": len(records)}
