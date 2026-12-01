import hashlib
import json
import uuid
from datetime import datetime, UTC

from .crypto import SecretBox
from .db import dumps, open_database

SECRET_FIELDS = {
    "cluster": ("token", "kubeconfig_text", "ca_pem"),
    "issuer": ("password", "token", "secret_id", "client_key_pem", "account_key_pem", "api_key"),
    "channel": ("url", "password"),
    "ldap": ("bind_password",),
    "audit_export": ("secret_key", "access_key", "webhook_url"),
}
GENESIS = "0" * 64


def now():
    return datetime.now(UTC).isoformat()


class Repo:
    def __init__(self, data_dir, secret_key=None, database_url=""):
        self.db = open_database(data_dir, database_url)
        self.box = SecretBox(data_dir, secret_key)

    def _seal(self, kind, data):
        out = dict(data)
        for f in SECRET_FIELDS.get(kind, ()):
            if out.get(f):
                out[f] = self.box.seal(out[f])
        return out

    def _open(self, kind, data):
        out = dict(data)
        for f in SECRET_FIELDS.get(kind, ()):
            if out.get(f):
                out[f] = self.box.open(out[f])
        return out

    def mask(self, kind, data):
        out = {k: v for k, v in data.items() if k not in SECRET_FIELDS.get(kind, ())}
        for f in SECRET_FIELDS.get(kind, ()):
            out[f"has_{f}"] = bool(data.get(f))
        return out

    def kv_get(self, key, default=None, kind=None):
        row = self.db.one("SELECT value FROM kv WHERE key=?", (key,))
        if not row:
            return default
        data = json.loads(row["value"])
        return self._open(kind, data) if kind and isinstance(data, dict) else data

    def kv_set(self, key, value, kind=None):
        if kind and isinstance(value, dict):
            value = self._seal(kind, value)
        self.db.run("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, dumps(value)))

    def kv_delete(self, key):
        self.db.run("DELETE FROM kv WHERE key=?", (key,))

    def entity_save(self, kind, data, entity_id=None, keep_secrets=True):
        existing = self.entity_get(kind, entity_id) if entity_id else None
        merged = dict(existing or {})
        for k, v in data.items():
            if k in SECRET_FIELDS.get(kind, ()) and not v and keep_secrets:
                continue
            merged[k] = v
        name = merged.get("name") or merged.get("id") or entity_id
        if not name:
            raise ValueError("name is required")
        merged["name"] = name
        ts = now()
        if existing:
            merged["id"] = entity_id
            self.db.run("UPDATE entities SET name=?, data=?, updated_at=? WHERE kind=? AND id=?", (name, dumps(self._seal(kind, merged)), ts, kind, entity_id))
        else:
            new_id = merged.get("id") or _slug(name, {e["id"] for e in self.entity_list(kind)})
            merged["id"] = new_id
            self.db.run("INSERT INTO entities(kind,id,name,data,created_at,updated_at) VALUES(?,?,?,?,?,?)", (kind, new_id, name, dumps(self._seal(kind, merged)), ts, ts))
        return merged

    def entity_get(self, kind, entity_id):
        row = self.db.one("SELECT data FROM entities WHERE kind=? AND id=?", (kind, entity_id))
        return self._open(kind, json.loads(row["data"])) if row else None

    def entity_list(self, kind):
        return [self._open(kind, json.loads(r["data"])) for r in self.db.all("SELECT data FROM entities WHERE kind=? ORDER BY created_at, id", (kind,))]

    def entity_delete(self, kind, entity_id):
        cur = self.db.run("DELETE FROM entities WHERE kind=? AND id=?", (kind, entity_id))
        return cur.rowcount > 0

    def state_get(self, scope, cid):
        row = self.db.one("SELECT data FROM state WHERE scope=? AND cid=?", (scope, cid))
        return json.loads(row["data"]) if row else {}

    def state_all(self, scope):
        return {r["cid"]: json.loads(r["data"]) for r in self.db.all("SELECT cid,data FROM state WHERE scope=?", (scope,))}

    def state_update(self, scope, cid, **fields):
        with self.db.tx(f"state:{scope}:{cid}"):
            cur = self.state_get(scope, cid)
            cur.update(fields)
            cur["updated_at"] = now()
            self.db.run("INSERT INTO state(scope,cid,data,updated_at) VALUES(?,?,?,?) ON CONFLICT(scope,cid) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at", (scope, cid, dumps(cur), cur["updated_at"]))
        return cur

    def req_create(self, cluster, cid, status, **data):
        rid = "rq-" + uuid.uuid4().hex[:10]
        ts = now()
        data.setdefault("timeline", [])
        data["timeline"].append(_tl_entry(ts, status, data.pop("note", ""), data.pop("note_code", None), data.pop("note_params", None)))
        self.db.run("INSERT INTO requests(id,cluster,cid,status,created_at,updated_at,data) VALUES(?,?,?,?,?,?,?)", (rid, cluster, cid, status, ts, ts, dumps(data)))
        return self.req_get(rid)

    def req_get(self, rid):
        r = self.db.one("SELECT * FROM requests WHERE id=?", (rid,))
        return self._req(r) if r else None

    @staticmethod
    def _req(r):
        d = json.loads(r["data"])
        return {**d, "id": r["id"], "cluster": r["cluster"], "cid": r["cid"], "status": r["status"], "created_at": r["created_at"], "updated_at": r["updated_at"]}

    def req_update(self, rid, status=None, note="", note_code=None, note_params=None, **fields):
        with self.db.tx(f"req:{rid}"):
            r = self.db.one("SELECT * FROM requests WHERE id=?", (rid,))
            if not r:
                raise KeyError(rid)
            d = json.loads(r["data"])
            d.update(fields)
            new_status = status or r["status"]
            if status and status != r["status"] or note:
                d.setdefault("timeline", []).append(_tl_entry(now(), new_status, note, note_code, note_params))
            self.db.run("UPDATE requests SET status=?, updated_at=?, data=? WHERE id=?", (new_status, now(), dumps(d), rid))
        return self.req_get(rid)

    @staticmethod
    def _req_where(cluster, cid, statuses):
        sql, params = " WHERE 1=1", []
        if cluster:
            sql += " AND cluster=?"; params.append(cluster)
        if cid:
            sql += " AND cid=?"; params.append(cid)
        if statuses:
            sql += f" AND status IN ({','.join('?' * len(statuses))})"; params += list(statuses)
        return sql, params

    def req_list(self, cluster=None, cid=None, statuses=None, limit=500, offset=0):
        where, params = self._req_where(cluster, cid, statuses)
        sql = "SELECT * FROM requests" + where + " ORDER BY created_at DESC, id LIMIT ? OFFSET ?"  # noqa: S608 - `where` is built from constant fragments with ? placeholders
        return [self._req(r) for r in self.db.all(sql, [*params, int(limit), max(0, int(offset))])]

    def req_count(self, cluster=None, cid=None, statuses=None):
        where, params = self._req_where(cluster, cid, statuses)
        return self.db.one("SELECT COUNT(*) AS n FROM requests" + where, params)["n"]  # noqa: S608 - `where` is built from constant fragments with ? placeholders

    def audit(self, actor, action, cluster="-", cert="-", **details):
        with self.db.tx("audit"):
            last = self.db.one("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1")
            prev = last["hash"] if last else (self.audit_anchor() or {}).get("hash", GENESIS)
            at = now()
            body = dumps({"at": at, "actor": actor, "action": action, "cluster": cluster, "cert": cert, "details": details})
            h = hashlib.sha256((prev + body).encode()).hexdigest()
            self.db.run("INSERT INTO audit(at,actor,action,cluster,cert,details,prev_hash,hash) VALUES(?,?,?,?,?,?,?,?)", (at, actor, action, cluster, cert, dumps(details), prev, h))
        return {"at": at, "actor": actor, "action": action, "cluster": cluster, "certificate": cert, **details}

    @staticmethod
    def _audit_row(r):
        return {"seq": r["seq"], "at": r["at"], "actor": r["actor"], "action": r["action"], "cluster": r["cluster"], "certificate": r["cert"], **json.loads(r["details"])}

    def _audit_where(self, cluster, cert, action, actor, since, until, text):
        sql, params = " WHERE 1=1", []
        for col, val in (("cluster", cluster), ("cert", cert), ("actor", actor)):
            if val:
                sql += f" AND {col}=?"; params.append(val)
        if action:
            sql += f" AND action {self.db.like} ?"; params.append(action.replace("*", "%"))
        if since:
            sql += " AND at>=?"; params.append(since)
        if until:
            sql += " AND at<=?"; params.append(until)
        if text:
            L = self.db.like
            sql += f" AND (details {L} ? OR cert {L} ? OR actor {L} ?)"; params += [f"%{text}%"] * 3
        return sql, params

    def audit_read(self, limit=200, cluster=None, cert=None, action=None, actor=None, since=None, until=None, text=None, offset=0):
        where, params = self._audit_where(cluster, cert, action, actor, since, until, text)
        sql = "SELECT * FROM audit" + where + " ORDER BY seq DESC LIMIT ? OFFSET ?"  # noqa: S608 - `where` is built from constant fragments with ? placeholders
        return [self._audit_row(r) for r in self.db.all(sql, [*params, int(limit), max(0, int(offset))])]

    def audit_count(self, cluster=None, cert=None, action=None, actor=None, since=None, until=None, text=None):
        where, params = self._audit_where(cluster, cert, action, actor, since, until, text)
        return self.db.one("SELECT COUNT(*) AS n FROM audit" + where, params)["n"]  # noqa: S608 - `where` is built from constant fragments with ? placeholders

    def audit_after(self, seq, limit=1000):
        return [self._audit_row(r) for r in self.db.all("SELECT * FROM audit WHERE seq>? ORDER BY seq LIMIT ?", (seq, limit))]

    def audit_anchor(self):
        """Newest archive checkpoint: the chain continues from its `hash` (None when nothing was archived)."""
        return self.db.one("SELECT * FROM audit_checkpoint ORDER BY seq DESC LIMIT 1")

    def audit_verify(self):
        return verify_chain(self.db)

    def notif_seen(self, key):
        return self.db.one("SELECT 1 AS x FROM notif_sent WHERE key=?", (key,)) is not None

    def notif_mark(self, key):
        self.db.run("INSERT INTO notif_sent(key,at) VALUES(?,?) ON CONFLICT(key) DO NOTHING", (key, now()))

    def notif_log(self, event, channel, channel_type, subject, result, detail=""):
        self.db.run("INSERT INTO notif_log(at,event,channel,channel_type,subject,result,detail) VALUES(?,?,?,?,?,?,?)", (now(), event, channel, channel_type, subject[:300], result, detail[:500]))

    def notif_history(self, limit=200):
        return self.db.all("SELECT * FROM notif_log ORDER BY id DESC LIMIT ?", (limit,))


def verify_chain(db):
    """Verify the audit hash chain. After archiving it starts at the newest checkpoint's hash instead of the genesis."""
    cps = db.all("SELECT * FROM audit_checkpoint ORDER BY seq")
    anchor = cps[-1] if cps else None
    prev, count = (anchor["hash"] if anchor else GENESIS), 0
    for r in db.all("SELECT * FROM audit ORDER BY seq"):
        if anchor and count == 0 and r["seq"] <= anchor["seq"]:
            return {"ok": False, "records": count, "broken_at": r["seq"], "reason": "rows older than the checkpoint are still present"}
        body = dumps({"at": r["at"], "actor": r["actor"], "action": r["action"], "cluster": r["cluster"], "cert": r["cert"], "details": json.loads(r["details"])})
        if r["prev_hash"] != prev or hashlib.sha256((prev + body).encode()).hexdigest() != r["hash"]:
            return {"ok": False, "records": count, "broken_at": r["seq"]}
        if r["action"] == "audit.archived":
            d = json.loads(r["details"])
            cp = next((c for c in cps if c["seq"] == d.get("through_seq")), None)
            if cp and cp["hash"] != d.get("last_hash"):
                return {"ok": False, "records": count, "broken_at": r["seq"], "reason": "checkpoint does not match the signed archive record"}
        prev, count = r["hash"], count + 1
    out = {"ok": True, "records": count, "head": prev}
    if anchor:
        out["archived"] = {"records": anchor["total_archived"], "through_seq": anchor["seq"], "checkpoint_hash": anchor["hash"], "archive": anchor["archive"], "at": anchor["at"]}
    return out


def _tl_entry(at, phase, note, code=None, params=None):
    """Timeline entry. `note` stays the English text (old rows have only that); `code`/`params` let the UI translate it."""
    e = {"at": at, "phase": phase, "note": note}
    if code:
        e["code"] = code
        if params:
            e["params"] = params
    return e


def _slug(name, taken):
    import re
    base = (re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "item")[:32]
    if base not in taken:
        return base
    return f"{base}-{uuid.uuid4().hex[:4]}"


class Scoped:
    def __init__(self, repo, scope):
        self.repo, self.scope = repo, scope

    def get(self, cid):
        return self.repo.state_get(self.scope, cid)

    def all(self):
        return self.repo.state_all(self.scope)

    def update(self, cid, **fields):
        return self.repo.state_update(self.scope, cid, **fields)

    def audit(self, actor, action, cid="-", **details):
        return self.repo.audit(actor, action, self.scope, cid, **details)
