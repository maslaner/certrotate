"""Policy export / import. Exports reference issuers by name and never contain secrets or internal ids."""
import json
from datetime import datetime, UTC

import yaml

from ..domain import policy as P

FORMAT = "certrotate-policies"
VERSION = 1
MAX_BYTES = 1_000_000
MAX_POLICIES = 500
MAX_ITEMS = 200
FIELDS = ("name", "description", "enabled", "priority", "selector", "issuer", "renew_before_days", "key_algorithm", "window", "approval", "mode", "post_apply", "notify_before")
ACTIONS = ("create", "update", "unchanged", "skip", "invalid")


class PolicyIOError(ValueError):
    def __init__(self, message, code="policy.import_invalid"):
        super().__init__(message)
        self.code = code


def export_policy(pol, issuers_by_id):
    issuer = issuers_by_id.get(pol.get("issuer_id") or "")
    out = {k: pol[k] for k in FIELDS if k in pol and k != "issuer"}
    out["issuer"] = {"name": issuer["name"], "type": issuer["type"]} if issuer else None
    ordered = {k: out[k] for k in FIELDS if k in out}
    return ordered


def build_export(policies, issuers):
    by_id = {i["id"]: i for i in issuers}
    items = [export_policy(p, by_id) for p in policies]
    used = sorted({(i["issuer"]["name"], i["issuer"]["type"]) for i in items if i["issuer"]})
    return {"format": FORMAT, "version": VERSION, "exported_at": datetime.now(UTC).isoformat(), "policies": items, "issuers": [{"name": n, "type": t} for n, t in used]}


def dump(doc, fmt):
    if fmt == "json":
        return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
    return yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, default_flow_style=False)


def parse(content, fmt="auto"):
    if not isinstance(content, str) or not content.strip():
        raise PolicyIOError("the file is empty")
    if len(content.encode("utf-8", "ignore")) > MAX_BYTES:
        raise PolicyIOError("the file is larger than 1 MB", "policy.import_too_large")
    text = content.lstrip("﻿").strip()
    use = fmt if fmt in ("json", "yaml") else ("json" if text.startswith("{") else "yaml")
    try:
        doc = json.loads(text) if use == "json" else yaml.safe_load(text)
    except (ValueError, yaml.YAMLError) as e:
        raise PolicyIOError(f"the file is not valid {use.upper()}: {str(e).splitlines()[0][:200] if str(e) else e.__class__.__name__}", "policy.import_parse")
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise PolicyIOError("this is not a CertRotate policy export (format marker missing)", "policy.import_format")
    if doc.get("version") != VERSION:
        raise PolicyIOError(f"unsupported export version {doc.get('version')!r}", "policy.import_version")
    pols = doc.get("policies")
    if not isinstance(pols, list) or not pols:
        raise PolicyIOError("the file contains no policies", "policy.import_empty")
    if len(pols) > MAX_POLICIES:
        raise PolicyIOError(f"at most {MAX_POLICIES} policies can be imported at once", "policy.import_too_large")
    return pols


def _check_shapes(entry):
    """Reject values that would make normalize() misbehave (huge lists, wrong containers) before it runs."""
    for sect in ("selector", "window", "approval", "post_apply"):
        if entry.get(sect) is not None and not isinstance(entry[sect], dict):
            raise P.PolicyError(f"{sect} must be an object")
    for key in ("kinds", "clusters", "namespaces", "exclude_namespaces", "name_patterns"):
        v = (entry.get("selector") or {}).get(key, [])
        if not isinstance(v, list) or len(v) > MAX_ITEMS or any(not isinstance(x, str) or len(x) > 253 for x in v):
            raise P.PolicyError(f"selector.{key} must be a short list of strings")
    labels = (entry.get("selector") or {}).get("namespace_labels") or {}
    if not isinstance(labels, dict) or len(labels) > MAX_ITEMS or any(not isinstance(k, str) or not isinstance(v, str) for k, v in labels.items()):
        raise P.PolicyError("selector.namespace_labels must be a map of strings")
    for key in ("freeze",):
        v = (entry.get("window") or {}).get(key, [])
        if not isinstance(v, list) or len(v) > MAX_ITEMS or any(not isinstance(x, dict) for x in v):
            raise P.PolicyError("window.freeze must be a list of {from, to}")
    nb = entry.get("notify_before", [])
    if not isinstance(nb, list) or len(nb) > 50:
        raise P.PolicyError("notify_before must be a short list")
    for key in ("name", "description", "mode", "key_algorithm"):
        if entry.get(key) is not None and not isinstance(entry[key], str):
            raise P.PolicyError(f"{key} must be text")
    if len(entry.get("name") or "") > 200 or len(entry.get("description") or "") > 2000:
        raise P.PolicyError("name or description is too long")


def _flatten(pol):
    flat = {}
    for k, v in pol.items():
        if k in ("id", "issuer_id"):
            continue
        if isinstance(v, dict) and k in ("selector", "window", "approval", "post_apply"):
            for kk, vv in v.items():
                flat[f"{k}.{kk}"] = vv
        else:
            flat[k] = v
    return flat


def diff(old, new, old_issuer, new_issuer):
    a, b = _flatten(old), _flatten(new)
    a["issuer"], b["issuer"] = old_issuer, new_issuer
    return [{"field": k, "from": a.get(k), "to": b.get(k)} for k in b if a.get(k) != b.get(k)]


def plan(entries, existing, issuers, known_clusters=None, on_conflict="skip"):
    """Dry-run: per entry {name, action, errors, warnings, diff, policy}. Nothing is written here."""
    if on_conflict not in ("skip", "update", "rename"):
        raise PolicyIOError("on_conflict must be skip, update or rename", "policy.import_conflict_mode")
    by_name = {}
    for p in existing:
        by_name.setdefault(p["name"], []).append(p)
    issuer_by_name = {i["name"]: i for i in issuers}
    issuer_name_by_id = {i["id"]: i["name"] for i in issuers}
    taken = set(by_name)
    seen = set()
    results = []
    for idx, entry in enumerate(entries):
        res = {"index": idx, "name": entry.get("name") if isinstance(entry, dict) and isinstance(entry.get("name"), str) else f"#{idx + 1}", "action": "invalid", "errors": [], "warnings": [], "diff": [], "policy": None}
        results.append(res)
        try:
            if not isinstance(entry, dict):
                raise P.PolicyError("each policy must be an object")
            _check_shapes(entry)
            for k in entry:
                if k not in FIELDS:
                    res["warnings"].append({"code": "policy.import_unknown_field", "field": str(k)[:60]})
            ref = entry.get("issuer")
            issuer_id, ref_name = "", None
            if ref is not None:
                if not isinstance(ref, dict) or not isinstance(ref.get("name"), str):
                    raise P.PolicyError("issuer must be {name, type} or null")
                ref_name = ref["name"]
                iss = issuer_by_name.get(ref_name)
                if iss and ref.get("type") and iss["type"] != ref["type"]:
                    res["warnings"].append({"code": "policy.import_issuer_type", "issuer": ref_name, "expected": str(ref["type"])[:40], "found": iss["type"]})
                if iss:
                    issuer_id = iss["id"]
                else:
                    res["warnings"].append({"code": "policy.import_issuer_missing", "issuer": ref_name[:100]})
            data = {k: v for k, v in entry.items() if k in FIELDS and k != "issuer"}
            data["issuer_id"] = issuer_id
            data.pop("id", None)
            pol = P.normalize(data)
            if pol["mode"] in ("Auto", "DryRun") and not pol["issuer_id"]:
                raise P.PolicyError("an issuer is required for Auto and DryRun policies" + (f" (issuer {ref_name!r} not found here)" if ref_name else ""))
            for c in pol["selector"]["clusters"]:
                if known_clusters is not None and c not in known_clusters:
                    res["warnings"].append({"code": "policy.import_cluster_unknown", "cluster": c[:100]})
            res["name"] = pol["name"]
            if pol["name"] in seen:
                raise P.PolicyError("the name appears twice in the file")
            seen.add(pol["name"])
            res["policy"] = pol
            clash = by_name.get(pol["name"], [])
            if len(clash) > 1:
                raise P.PolicyError("several existing policies have this name; resolve it by hand")
            if not clash:
                res["action"] = "create"
            elif on_conflict == "skip":
                res["action"] = "skip"
            elif on_conflict == "rename":
                n, new_name = 2, f"{pol['name']} (imported)"
                while new_name in taken:
                    new_name = f"{pol['name']} (imported {n})"
                    n += 1
                taken.add(new_name)
                res["policy"] = {**pol, "name": new_name}
                res["renamed_from"] = pol["name"]
                res["name"] = new_name
                res["action"] = "create"
            else:
                old = P.normalize(clash[0])
                res["diff"] = diff(old, pol, issuer_name_by_id.get(old.get("issuer_id")), ref_name)
                res["action"] = "update" if res["diff"] else "unchanged"
                res["target_id"] = clash[0]["id"]
            if res["action"] == "create":
                taken.add(res["name"])
        except (P.PolicyError, ValueError, TypeError, AttributeError) as e:
            res["action"], res["policy"] = "invalid", None
            res["errors"].append(str(e)[:300])
    return results


def summary(results):
    out = {a: 0 for a in ACTIONS}
    for r in results:
        out[r["action"]] += 1
    return out
