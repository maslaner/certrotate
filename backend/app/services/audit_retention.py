"""Audit retention by archiving.

Deleting audit rows would break the hash chain, so rows older than AUDIT_RETENTION_DAYS are first
written to a hashed, HMAC-signed JSONL archive and then removed together with a checkpoint row
(`audit_checkpoint`) that carries the hash of the last archived row. Chain verification starts at the
newest checkpoint's hash, so it still passes after pruning, and `verify_archive` proves the archive
file matches that checkpoint.

Archive file layout (one JSON object per line):
  records ...  {"seq","at","actor","action","cluster","cert","details","prev_hash","hash"}
  trailer      {"trailer": {version, from_seq, to_seq, count, first_prev_hash, last_hash, records_sha256, created_at}, "hmac": ...}
`records_sha256` is the SHA-256 of the record lines (with their newlines); `hmac` signs the trailer
with a key derived from CERTROTATE_SECRET_KEY. The newest row is never pruned, and rows not yet shipped by
the audit export (when enabled) are kept until they are.
"""
import hashlib
import hmac
import json
import logging
import os
from datetime import datetime, timedelta, UTC

from ..infra.db import dumps
from ..infra.repo import GENESIS, now

log = logging.getLogger("certrotate.audit")
MAC_PURPOSE = "audit-archive"
BATCH = 20000


class ArchiveError(Exception):
    pass


def archive_dir(settings):
    return settings.audit_archive_dir or os.path.join(settings.data_dir, "audit-archive")


def _body(r):
    return dumps({"at": r["at"], "actor": r["actor"], "action": r["action"], "cluster": r["cluster"], "cert": r["cert"], "details": json.loads(r["details"])})


def _sign(repo, trailer):
    return hmac.new(repo.box.mac_key(MAC_PURPOSE), dumps(trailer).encode(), hashlib.sha256).hexdigest()


def _check_prefix(rows, anchor_hash):
    prev = anchor_hash
    for r in rows:
        if r["prev_hash"] != prev or hashlib.sha256((prev + _body(r)).encode()).hexdigest() != r["hash"]:
            raise ArchiveError(f"audit chain is broken at record {r['seq']}; nothing was archived")
        prev = r["hash"]


def write_archive(repo, rows, directory):
    os.makedirs(directory, exist_ok=True)
    lines = [json.dumps({"seq": r["seq"], "at": r["at"], "actor": r["actor"], "action": r["action"], "cluster": r["cluster"], "cert": r["cert"],
                         "details": json.loads(r["details"]), "prev_hash": r["prev_hash"], "hash": r["hash"]}, sort_keys=True, separators=(",", ":")) + "\n" for r in rows]
    payload = "".join(lines)
    trailer = {"version": 1, "from_seq": rows[0]["seq"], "to_seq": rows[-1]["seq"], "count": len(rows), "first_prev_hash": rows[0]["prev_hash"], "last_hash": rows[-1]["hash"],
               "records_sha256": hashlib.sha256(payload.encode()).hexdigest(), "created_at": now()}
    data = payload + json.dumps({"trailer": trailer, "hmac": _sign(repo, trailer)}, sort_keys=True, separators=(",", ":")) + "\n"
    name = f"audit-{rows[0]['seq']:012d}-{rows[-1]['seq']:012d}.jsonl"
    path = os.path.join(directory, name)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return name, hashlib.sha256(data.encode()).hexdigest()


def verify_archive(repo, path):
    """Check one archive file: signature, record hash, and the internal chain. Returns the trailer."""
    with open(path) as f:
        lines = f.read().splitlines(keepends=True)
    if len(lines) < 2:
        raise ArchiveError("archive is empty")
    tr = json.loads(lines[-1])
    trailer = tr["trailer"]
    if not hmac.compare_digest(tr["hmac"], _sign(repo, trailer)):
        raise ArchiveError("archive signature does not match")
    payload = "".join(lines[:-1])
    if hashlib.sha256(payload.encode()).hexdigest() != trailer["records_sha256"]:
        raise ArchiveError("archive content was modified")
    prev = trailer["first_prev_hash"]
    for line in lines[:-1]:
        r = json.loads(line)
        body = dumps({"at": r["at"], "actor": r["actor"], "action": r["action"], "cluster": r["cluster"], "cert": r["cert"], "details": r["details"]})
        if r["prev_hash"] != prev or hashlib.sha256((prev + body).encode()).hexdigest() != r["hash"]:
            raise ArchiveError(f"archive chain breaks at record {r['seq']}")
        prev = r["hash"]
    if prev != trailer["last_hash"]:
        raise ArchiveError("archive does not end at the recorded hash")
    return trailer


def prune(repo, settings, exporter_cursor=None, at=None):
    """Archive and remove audit rows older than the retention. Returns a result dict; never raises on 'nothing to do'."""
    days = settings.audit_retention_days
    if days <= 0:
        return {"ok": True, "archived": 0, "detail": "retention is disabled (keep forever)"}
    cutoff = ((at or datetime.now(UTC)) - timedelta(days=days)).isoformat()
    directory = archive_dir(settings)
    with repo.db.cross_lock("audit-prune"):
        anchor = repo.audit_anchor()
        last_seq = (repo.db.one("SELECT MAX(seq) AS s FROM audit") or {}).get("s")
        limit = last_seq - 1 if last_seq else 0  # the newest row stays: the chain continues from it
        cfg = repo.kv_get("audit_export", {}, kind="audit_export") or {}
        if any(cfg.get(f"{n}_enabled") for n in ("syslog", "s3", "webhook")):
            limit = min(limit, int(repo.kv_get("audit_export_cursor", 0) or 0))
        # Only a contiguous prefix is removed: stop before the first row that is newer than the cutoff.
        newer = (repo.db.one("SELECT MIN(seq) AS s FROM audit WHERE at>=?", (cutoff,)) or {}).get("s")
        if newer is not None:
            limit = min(limit, newer - 1)
        rows = repo.db.all("SELECT * FROM audit WHERE seq<=? ORDER BY seq LIMIT ?", (limit, BATCH))
        if not rows:
            return {"ok": True, "archived": 0, "detail": "nothing older than the retention"}
        _check_prefix(rows, anchor["hash"] if anchor else GENESIS)
        name, sha = write_archive(repo, rows, directory)
        # Read the file back: refuse to delete anything unless the archive verifies on disk.
        verify_archive(repo, os.path.join(directory, name))
        total = (anchor["total_archived"] if anchor else 0) + len(rows)
        with repo.db.tx("audit"):
            repo.db.run("INSERT INTO audit_checkpoint(seq,hash,archived,total_archived,archive,archive_sha256,at) VALUES(?,?,?,?,?,?,?)",
                        (rows[-1]["seq"], rows[-1]["hash"], len(rows), total, name, sha, now()))
            repo.db.run("DELETE FROM audit WHERE seq<=?", (rows[-1]["seq"],))
    repo.audit("system", "audit.archived", count=len(rows), through_seq=rows[-1]["seq"], last_hash=rows[-1]["hash"], archive=name, archive_sha256=sha, retention_days=days)
    log.info("archived %d audit records up to seq %d into %s", len(rows), rows[-1]["seq"], name)
    return {"ok": True, "archived": len(rows), "through_seq": rows[-1]["seq"], "archive": name}


def status(repo, settings):
    """Read-only retention state for the API/Settings page."""
    anchor = repo.audit_anchor()
    cnt = repo.db.one("SELECT COUNT(*) AS n, MIN(at) AS oldest FROM audit") or {}
    return {"retention_days": settings.audit_retention_days, "enabled": settings.audit_retention_days > 0, "archive_dir": archive_dir(settings),
            "records": cnt.get("n", 0), "oldest": cnt.get("oldest"), "archived_records": anchor["total_archived"] if anchor else 0,
            "last_archive": anchor["archive"] if anchor else None, "last_archived_at": anchor["at"] if anchor else None, "through_seq": anchor["seq"] if anchor else None}
