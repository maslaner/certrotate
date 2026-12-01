import json
import socket
from datetime import datetime, UTC

FACILITY = 13
SEV = 6


def rfc5424(rec, host="certrotate"):
    pri = FACILITY * 8 + SEV
    ts = rec["at"]
    sd = json.dumps({k: v for k, v in rec.items() if k not in ("at",)}, separators=(",", ":"), default=str)
    return f"<{pri}>1 {ts} {host} certrotate - {rec['action']} - {sd}"


class AuditExporter:
    def __init__(self, repo, s3_factory=None, http=None, socket_factory=None):
        self.repo, self.s3_factory, self.http, self.socket_factory = repo, s3_factory, http, socket_factory

    def config(self):
        return self.repo.kv_get("audit_export", {}, kind="audit_export") or {}

    def status(self):
        return self.repo.kv_get("audit_export_status", {"ok": None, "last_seq": 0})

    def _syslog(self, cfg, recs):
        proto = cfg.get("syslog_protocol", "udp")
        addr = (cfg["syslog_host"], int(cfg.get("syslog_port", 514)))
        mk = self.socket_factory or (lambda p: socket.socket(socket.AF_INET, socket.SOCK_DGRAM if p == "udp" else socket.SOCK_STREAM))
        s = mk(proto)
        try:
            s.settimeout(5)
            if proto == "tcp":
                s.connect(addr)
                for r in recs:
                    line = rfc5424(r)
                    s.sendall(f"{len(line.encode())} {line}".encode())
            else:
                for r in recs:
                    s.sendto(rfc5424(r).encode(), addr)
        finally:
            s.close()

    def _s3(self, cfg, recs):
        if self.s3_factory:
            cli = self.s3_factory(cfg)
        else:
            import boto3
            from botocore.config import Config
            # Bounded: boto3's default is 60 s connect/read and legacy retry mode with 5 attempts.
            bc = Config(connect_timeout=10, read_timeout=30, retries={"max_attempts": 3, "mode": "standard"})
            cli = boto3.client("s3", config=bc, endpoint_url=cfg.get("s3_endpoint") or None, region_name=cfg.get("s3_region") or None,
                               aws_access_key_id=cfg.get("access_key") or None, aws_secret_access_key=cfg.get("secret_key") or None)
        day = datetime.now(UTC).strftime("%Y/%m/%d")
        key = f"{cfg.get('s3_prefix', 'audit').strip('/')}/{day}/audit-{recs[0]['seq']}-{recs[-1]['seq']}.jsonl"
        body = "\n".join(json.dumps(r, default=str) for r in recs).encode()
        cli.put_object(Bucket=cfg["s3_bucket"], Key=key, Body=body, ContentType="application/x-ndjson")
        return key

    def _webhook(self, cfg, recs):
        from ..infra.http import RetrySession
        sess = RetrySession(self.http() if self.http else __import__("requests").Session(), retries=2, backoff=2, default_timeout=15)
        r = sess.post(cfg["webhook_url"], data=json.dumps({"records": recs}, default=str), headers={"Content-Type": "application/json"}, timeout=15)
        if r.status_code >= 300:
            raise RuntimeError(f"webhook returned HTTP {r.status_code}")

    def export_pending(self, batch=1000):
        cfg = self.config()
        sinks = [n for n in ("syslog", "s3", "webhook") if cfg.get(f"{n}_enabled")]
        if not sinks:
            return {"ok": None, "sent": 0, "detail": "no export target is enabled"}
        cursor = self.repo.kv_get("audit_export_cursor", 0)
        recs = self.repo.audit_after(cursor, batch)
        if not recs:
            return {"ok": True, "sent": 0}
        errors = []
        for n in sinks:
            try:
                getattr(self, f"_{n}")(cfg, recs)
            except Exception as e:
                errors.append(f"{n}: {e}")
        if errors:
            st = {"ok": False, "error": "; ".join(errors)[:400], "at": datetime.now(UTC).isoformat(), "last_seq": cursor}
            self.repo.kv_set("audit_export_status", st)
            return {**st, "sent": 0}
        self.repo.kv_set("audit_export_cursor", recs[-1]["seq"])
        st = {"ok": True, "at": datetime.now(UTC).isoformat(), "last_seq": recs[-1]["seq"]}
        self.repo.kv_set("audit_export_status", st)
        return {**st, "sent": len(recs)}

    def test(self, cfg):
        probe = [{"seq": 0, "at": datetime.now(UTC).isoformat(), "actor": "certrotate", "action": "export.test", "cluster": "-", "certificate": "-"}]
        results = {}
        for n in ("syslog", "s3", "webhook"):
            if not cfg.get(f"{n}_enabled"):
                continue
            try:
                if n == "s3":
                    results[n] = {"ok": True, "key": self._s3(cfg, probe)}
                else:
                    getattr(self, f"_{n}")(cfg, probe)
                    results[n] = {"ok": True}
            except Exception as e:
                results[n] = {"ok": False, "error": str(e)[:300]}
        return results
