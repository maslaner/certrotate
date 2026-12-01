# ruff: noqa: S608  (table and column names come from the fixed TABLES list / the SQLite schema, never from input)
"""Copy a CertRotate SQLite database into PostgreSQL.

    python -m app.tools.migrate --from-sqlite DATA_DIR --to postgresql://user:pw@host/db [--dry-run] [--force]

Copies kv, entities, state, requests, audit (sequence numbers and hashes unchanged), audit_checkpoint,
notif_sent and notif_log in one transaction, advances the PostgreSQL sequences, then verifies the audit
hash chain on the target and compares row counts and the chain head. Leases and login failures are
runtime state and are not copied.

- The source is never modified: it is snapshotted with SQLite's backup API into a temporary directory.
- A target that already holds data is refused unless --force (which empties those tables first).
- --dry-run reads the source, verifies its audit chain, reports what would be copied and what the target
  holds, and changes nothing.
- Stop the application (all replicas) before migrating; start it afterwards with DATABASE_URL set.
- Secrets in the data stay encrypted with CERTROTATE_SECRET_KEY: give the PostgreSQL deployment the same
  key (the source DATA_DIR/secret.key when the key was generated there).
"""
import argparse
import os
import shutil
import sqlite3
import sys
import tempfile

TABLES = ["kv", "entities", "state", "requests", "audit", "audit_checkpoint", "notif_sent", "notif_log"]
SEQUENCES = {"audit": "seq", "notif_log": "id"}
BATCH = 1000


class MigrationError(Exception):
    pass


def _snapshot(data_dir, tmp):
    path = os.path.join(data_dir, "certrotate.db")
    if not os.path.exists(path):
        raise MigrationError(f"{path} does not exist")
    os.makedirs(tmp, exist_ok=True)
    src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    dst = sqlite3.connect(os.path.join(tmp, "certrotate.db"))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    from ..infra.db import Database
    return Database(tmp)


def _counts(db):
    out = {}
    for t in TABLES:
        out[t] = db.one(f"SELECT COUNT(*) AS n FROM {t}")["n"]
    return out


def _target_counts(url):
    """Row counts of an existing target without creating anything (empty dict entries for missing tables)."""
    import psycopg
    out = {}
    with psycopg.connect(url, autocommit=True) as c:
        for t in TABLES:
            if c.execute("SELECT to_regclass(%s)", (t,)).fetchone()[0]:
                out[t] = c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            else:
                out[t] = 0
    return out


def migrate(data_dir, url, dry_run=False, force=False, log=print):
    from ..infra.db import PostgresDatabase, is_postgres_url
    from ..infra.repo import verify_chain
    if not is_postgres_url(url):
        raise MigrationError("--to must be a postgresql:// URL")
    tmp = tempfile.mkdtemp(prefix="certrotate-migrate-")
    try:
        src = _snapshot(data_dir, tmp)
        src_counts = _counts(src)
        src_chain = verify_chain(src)
        log(f"source {data_dir}: " + ", ".join(f"{t}={n}" for t, n in src_counts.items()))
        log(f"source audit chain: {'ok' if src_chain['ok'] else 'BROKEN at ' + str(src_chain.get('broken_at'))} ({src_chain['records']} records)")
        if not src_chain["ok"] and not force:
            raise MigrationError("the source audit chain is broken; fix it or pass --force to copy it as it is")
        have = _target_counts(url)
        nonempty = {t: n for t, n in have.items() if n}
        log("target: " + (", ".join(f"{t}={n}" for t, n in nonempty.items()) if nonempty else "empty"))
        if nonempty and not force:
            raise MigrationError("the target database is not empty (" + ", ".join(nonempty) + "); use --force to replace its contents")
        if dry_run:
            log("dry run: nothing was written" + (f"; --force would first empty {', '.join(nonempty)}" if nonempty else ""))
            return {"ok": True, "dry_run": True, "source": src_counts, "target": have, "source_chain": src_chain}
        dst = PostgresDatabase(url)
        try:
            with dst.tx("migrate-import"):
                cur = dst.conn.cursor()
                if nonempty:
                    for t in reversed(TABLES):
                        cur.execute(f"DELETE FROM {t}")
                for t in TABLES:
                    cols = [r[1] for r in src.conn.execute(f"PRAGMA table_info({t})").fetchall()]
                    sql = f"INSERT INTO {t}({','.join(cols)}) VALUES({','.join(['%s'] * len(cols))})"
                    rows = src.conn.execute(f"SELECT {','.join(cols)} FROM {t}" + (f" ORDER BY {SEQUENCES[t]}" if t in SEQUENCES else ""))
                    while True:
                        batch = [tuple(r) for r in rows.fetchmany(BATCH)]
                        if not batch:
                            break
                        cur.executemany(sql, batch)
                for t, col in SEQUENCES.items():
                    cur.execute(f"SELECT setval(pg_get_serial_sequence('{t}','{col}'), COALESCE((SELECT MAX({col}) FROM {t}), 1), (SELECT MAX({col}) FROM {t}) IS NOT NULL)")
            got = _counts(dst)
            chain = verify_chain(dst)
            head_src = (src.one("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1") or {}).get("hash")
            head_dst = (dst.one("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1") or {}).get("hash")
        finally:
            dst.close()
        problems = [f"{t}: source {src_counts[t]} rows, target {got[t]}" for t in TABLES if src_counts[t] != got[t]]
        if head_src != head_dst:
            problems.append("audit head hash differs")
        if src_chain["ok"] and not chain["ok"]:
            problems.append(f"audit chain does not verify on the target (broken at {chain.get('broken_at')})")
        log("copied: " + ", ".join(f"{t}={n}" for t, n in got.items()))
        log(f"target audit chain: {'ok' if chain['ok'] else 'BROKEN'} ({chain['records']} records)")
        if problems:
            raise MigrationError("verification failed: " + "; ".join(problems))
        if os.path.exists(os.path.join(data_dir, "secret.key")):
            log("note: the encryption key is in " + os.path.join(data_dir, "secret.key") + "; provide the same value as CERTROTATE_SECRET_KEY to every replica")
        log("done")
        return {"ok": True, "dry_run": False, "source": src_counts, "target": got, "chain": chain}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m app.tools.migrate", description="Copy a CertRotate SQLite database into PostgreSQL")
    ap.add_argument("--from-sqlite", required=True, metavar="DATA_DIR", help="directory that contains certrotate.db")
    ap.add_argument("--to", required=True, metavar="DATABASE_URL", help="postgresql://user:password@host:5432/dbname")
    ap.add_argument("--dry-run", action="store_true", help="report only, change nothing")
    ap.add_argument("--force", action="store_true", help="replace the contents of a non-empty target")
    a = ap.parse_args(argv)
    try:
        migrate(a.from_sqlite, a.to, a.dry_run, a.force)
    except MigrationError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
