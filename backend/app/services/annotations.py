"""Notes, tags and an owner override for certificates, kept in CertRotate's own database (never written to the cluster).

Storage: `state` rows with scope `annot:<cluster id>` and cid = the certificate id, so they follow the certificate across
rescans. Owner precedence is documented in docs/kullanici-kilavuzu.md: a value found in the cluster (the
`certrotate.io/owner` / `certrotate.io/owner-team` annotation or label) wins; the override fills the gaps, unless its
`force` flag is set, in which case it replaces what was found.
"""
import json
import re
import uuid
from datetime import datetime, UTC

from ..domain import owners
from ..infra.db import dumps

MAX_TAGS = 10
MAX_NOTES = 200
MAX_NOTE_LEN = 1000
_TAG = re.compile(r"^[a-z0-9][a-z0-9._:\-]{0,31}$")
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f  ‪-‮⁦-⁩]")


class AnnotationError(ValueError):
    def __init__(self, code, message, **params):
        super().__init__(message)
        self.code, self.params = code, params


def scope(cluster):
    return f"annot:{cluster}"


def clean_tags(values):
    if not isinstance(values, list):
        raise AnnotationError("annotation.tags_invalid", "tags must be a list")
    out = []
    for v in values:
        tag = str(v).strip().lower() if isinstance(v, (str, int)) else ""
        if not _TAG.match(tag):
            raise AnnotationError("annotation.tag_invalid", f"invalid tag: {str(v)[:40]!r}", tag=str(v)[:40])
        if tag not in out:
            out.append(tag)
    if len(out) > MAX_TAGS:
        raise AnnotationError("annotation.tags_too_many", f"at most {MAX_TAGS} tags", max=MAX_TAGS)
    return out


def clean_note(text):
    if not isinstance(text, str):
        raise AnnotationError("annotation.note_invalid", "note text is required")
    s = _CTRL.sub("", text.replace("\r\n", "\n").replace("\r", "\n")).strip()
    if not s:
        raise AnnotationError("annotation.note_empty", "note text is required")
    if len(s) > MAX_NOTE_LEN:
        raise AnnotationError("annotation.note_too_long", f"a note is at most {MAX_NOTE_LEN} characters", max=MAX_NOTE_LEN)
    return s


def clean_owner(body):
    raw = body.get("emails", [])
    if isinstance(raw, str):
        raw = [x for x in re.split(r"[,;\s]+", raw) if x]
    if not isinstance(raw, list) or any(not isinstance(x, str) for x in raw):
        raise AnnotationError("annotation.owner_invalid", "emails must be a list of addresses")
    if re.search(r"[\x00-\x1f\x7f]", "".join(raw)):
        raise AnnotationError("annotation.owner_email_invalid", "invalid e-mail address")
    emails = []
    for e in raw:
        if not owners.valid_email(e.strip()):
            raise AnnotationError("annotation.owner_email_invalid", f"invalid e-mail address: {e[:60]!r}", email=e[:60])
        if e.strip().lower() not in (x.lower() for x in emails):
            emails.append(e.strip())
    if len(emails) > owners.MAX_OWNERS:
        raise AnnotationError("annotation.owner_too_many", f"at most {owners.MAX_OWNERS} addresses", max=owners.MAX_OWNERS)
    team_raw = str(body.get("team") or "").strip()
    team = owners.clean_team(team_raw)
    if team_raw and not team:
        raise AnnotationError("annotation.owner_team_invalid", "invalid team name")
    return {"emails": emails, "team": team, "force": bool(body.get("force"))}


def get(repo, cluster, cid):
    d = repo.state_get(scope(cluster), cid)
    return {"tags": d.get("tags") or [], "notes": d.get("notes") or [], "owner": d.get("owner") or None}


def all_for(repo, cluster):
    return repo.state_all(scope(cluster))


def _mutate(repo, cluster, cid, fn):
    sc = scope(cluster)
    with repo.db.tx(f"annot:{cluster}:{cid}"):
        row = repo.db.one("SELECT data FROM state WHERE scope=? AND cid=?", (sc, cid))
        cur = json.loads(row["data"]) if row else {}
        result = fn(cur)
        cur["updated_at"] = datetime.now(UTC).isoformat()
        repo.db.run("INSERT INTO state(scope,cid,data,updated_at) VALUES(?,?,?,?) ON CONFLICT(scope,cid) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at", (sc, cid, dumps(cur), cur["updated_at"]))
    return result


def set_tags(repo, cluster, cid, tags):
    tags = clean_tags(tags)

    def go(d):
        before = d.get("tags") or []
        d["tags"] = tags
        return before
    before = _mutate(repo, cluster, cid, go)
    return tags, before


def add_note(repo, cluster, cid, text, author):
    text = clean_note(text)
    note = {"id": uuid.uuid4().hex[:10], "at": datetime.now(UTC).isoformat(), "by": author, "text": text}

    def go(d):
        notes = d.setdefault("notes", [])
        if len(notes) >= MAX_NOTES:
            raise AnnotationError("annotation.notes_full", f"at most {MAX_NOTES} notes per certificate", max=MAX_NOTES)
        notes.append(note)
    _mutate(repo, cluster, cid, go)
    return note


def delete_note(repo, cluster, cid, note_id, actor, is_admin):
    def go(d):
        notes = d.get("notes") or []
        n = next((x for x in notes if x["id"] == note_id), None)
        if not n:
            raise AnnotationError("annotation.note_not_found", "note not found")
        if n["by"] != actor and not is_admin:
            raise AnnotationError("annotation.note_forbidden", "only the author or an administrator can delete a note")
        d["notes"] = [x for x in notes if x["id"] != note_id]
        return n
    return _mutate(repo, cluster, cid, go)


def set_owner(repo, cluster, cid, body, actor):
    data = clean_owner(body)
    if not data["emails"] and not data["team"]:
        raise AnnotationError("annotation.owner_empty", "give at least one e-mail address or a team")
    data.update(by=actor, at=datetime.now(UTC).isoformat())

    def go(d):
        d["owner"] = data
    _mutate(repo, cluster, cid, go)
    return data


def clear_owner(repo, cluster, cid):
    def go(d):
        had = d.pop("owner", None)
        return had
    return _mutate(repo, cluster, cid, go)


def overlay(rec, annot):
    """Return `rec` with tags, note count and the effective owner applied (never mutates `rec`)."""
    annot = annot or {}
    out = dict(rec)
    out["tags"] = list(annot.get("tags") or [])
    out["notes_count"] = len(annot.get("notes") or [])
    ov = annot.get("owner")
    out["owner_override"] = None
    out["owner_source"] = "annotation" if (rec.get("owner_emails") or rec.get("owner_team")) else ("discovered" if rec.get("owner") not in (None, "", "unknown") else "none")
    if not ov:
        return out
    force = bool(ov.get("force"))
    found_owner = rec.get("owner") not in (None, "", "unknown")
    applied = False
    if ov.get("emails") and (force or not rec.get("owner_emails")):
        out["owner_emails"] = list(ov["emails"])
        applied = True
    if ov.get("team") and (force or not rec.get("owner_team")):
        out["owner_team"] = ov["team"]
        applied = True
    if applied and (force or not found_owner):
        out["owner"] = ", ".join(out["owner_emails"]) or out["owner_team"]
    if applied:
        out["owner_source"] = "override"
    out["owner_override"] = {"emails": list(ov.get("emails") or []), "team": ov.get("team") or "", "force": force, "applied": applied, "by": ov.get("by"), "at": ov.get("at")}
    return out


def known_tags(repo, clusters):
    counts = {}
    for c in clusters:
        for d in all_for(repo, c).values():
            for t in d.get("tags") or []:
                counts[t] = counts.get(t, 0) + 1
    return sorted(({"tag": t, "count": n} for t, n in counts.items()), key=lambda x: (-x["count"], x["tag"]))
