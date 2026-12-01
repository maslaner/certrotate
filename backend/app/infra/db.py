"""Connection and dialect layer.

SQLite (default) and PostgreSQL (DATABASE_URL=postgresql://...) share one small interface:
run/all/one/tx plus lease helpers. SQL is written once with `?` placeholders and translated.
psycopg is imported lazily so SQLite-only installs do not need it.
"""
import json
import os
import sqlite3
import contextlib
import threading
import time

# One migration = (version, description, statements). `{PK}` is the auto-increment primary key type.
MIGRATIONS = [
    (1, "initial schema", [
        "CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
        """CREATE TABLE IF NOT EXISTS entities (
            kind TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL, data TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY (kind, id))""",
        """CREATE TABLE IF NOT EXISTS state (
            scope TEXT NOT NULL, cid TEXT NOT NULL, data TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY (scope, cid))""",
        """CREATE TABLE IF NOT EXISTS requests (
            id TEXT PRIMARY KEY, cluster TEXT NOT NULL, cid TEXT NOT NULL, status TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL, data TEXT NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS idx_requests_cert ON requests (cluster, cid)",
        "CREATE INDEX IF NOT EXISTS idx_requests_status ON requests (status)",
        """CREATE TABLE IF NOT EXISTS audit (
            seq {PK}, at TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
            cluster TEXT NOT NULL DEFAULT '-', cert TEXT NOT NULL DEFAULT '-', details TEXT NOT NULL,
            prev_hash TEXT NOT NULL, hash TEXT NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS idx_audit_cert ON audit (cluster, cert)",
        "CREATE TABLE IF NOT EXISTS notif_sent (key TEXT PRIMARY KEY, at TEXT NOT NULL)",
        """CREATE TABLE IF NOT EXISTS notif_log (
            id {PK}, at TEXT NOT NULL, event TEXT NOT NULL, channel TEXT NOT NULL,
            channel_type TEXT NOT NULL, subject TEXT NOT NULL, result TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '')""",
    ]),
    (2, "leases for multi-replica coordination", [
        "CREATE TABLE IF NOT EXISTS leases (name TEXT PRIMARY KEY, holder TEXT NOT NULL, expires_at DOUBLE PRECISION NOT NULL)",
    ]),
    (3, "login failures shared across replicas", [
        "CREATE TABLE IF NOT EXISTS login_failures (key TEXT NOT NULL, at DOUBLE PRECISION NOT NULL)",
        "CREATE INDEX IF NOT EXISTS idx_login_failures_key ON login_failures (key, at)",
    ]),
    (4, "audit archive checkpoints", [
        """CREATE TABLE IF NOT EXISTS audit_checkpoint (
            seq BIGINT PRIMARY KEY, hash TEXT NOT NULL, archived INTEGER NOT NULL, total_archived INTEGER NOT NULL,
            archive TEXT NOT NULL, archive_sha256 TEXT NOT NULL, at TEXT NOT NULL)""",
    ]),
]

PK = {"sqlite": "INTEGER PRIMARY KEY AUTOINCREMENT", "postgres": "BIGSERIAL PRIMARY KEY"}
MIGRATION_LOCK = "certrotate:migrate"


def is_postgres_url(url):
    return bool(url) and url.split(":", 1)[0].lower() in ("postgres", "postgresql")


def open_database(data_dir, url=""):
    return PostgresDatabase(url) if is_postgres_url(url) else Database(data_dir)


class Database:
    """SQLite backend (WAL, single writer process)."""
    dialect = "sqlite"
    like = "LIKE"
    shared = False  # False: state is private to this process, so process-local locks are sufficient

    def __init__(self, data_dir):
        os.makedirs(data_dir, exist_ok=True)
        self.path = os.path.join(data_dir, "certrotate.db")
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.migrate()
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    # -- schema -------------------------------------------------------------
    def migrate(self):
        self._exec("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, description TEXT NOT NULL, applied_at TEXT NOT NULL)")
        done = {r["version"] for r in self.all("SELECT version FROM schema_migrations")}
        for version, desc, stmts in MIGRATIONS:
            if version in done:
                continue
            with self.tx():
                for s in stmts:
                    self._exec(s.replace("{PK}", PK[self.dialect]))
                self.run("INSERT INTO schema_migrations(version,description,applied_at) VALUES(?,?,?)", (version, desc, _now()))

    def _exec(self, sql, params=()):
        return self.conn.execute(sql, params)

    def schema_version(self):
        return (self.one("SELECT MAX(version) AS v FROM schema_migrations") or {}).get("v")

    # -- queries ------------------------------------------------------------
    def run(self, sql, params=()):
        with self.lock:
            return self._exec(sql, params)

    def all(self, sql, params=()):
        with self.lock:
            return [dict(r) for r in self._exec(sql, params).fetchall()]

    def one(self, sql, params=()):
        with self.lock:
            r = self._exec(sql, params).fetchone()
            return dict(r) if r else None

    def tx(self, name=None):
        """Serialised write transaction. `name` scopes a cross-process lock on PostgreSQL;
        SQLite takes the database write lock (BEGIN IMMEDIATE) regardless."""
        return _Tx(self, name)

    def _begin(self, name):
        self.conn.execute("BEGIN IMMEDIATE")

    def _end(self, ok):
        self.conn.execute("COMMIT" if ok else "ROLLBACK")

    # -- leases (cross-replica coordination; only meaningful when shared) ----
    def lease_acquire(self, name, holder, ttl):
        """Take or renew a lease. True when `holder` owns it afterwards."""
        now = time.time()
        cur = self.run(
            "INSERT INTO leases(name,holder,expires_at) VALUES(?,?,?) ON CONFLICT(name) DO UPDATE "
            "SET holder=excluded.holder, expires_at=excluded.expires_at "
            "WHERE leases.holder=excluded.holder OR leases.expires_at < ?",
            (name, holder, now + ttl, now))
        return cur.rowcount == 1

    def lease_release(self, name, holder):
        self.run("DELETE FROM leases WHERE name=? AND holder=?", (name, holder))

    @contextlib.contextmanager
    def cross_lock(self, name):
        """Cross-replica mutex. No-op on SQLite (callers also hold a process-local lock)."""
        yield

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass


class PostgresDatabase(Database):
    dialect = "postgres"
    like = "ILIKE"  # SQLite LIKE is case-insensitive for ASCII; keep that behaviour
    shared = True

    def __init__(self, url):
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as e:  # pragma: no cover - depends on environment
            raise RuntimeError("DATABASE_URL is set but psycopg is not installed (pip install 'psycopg[binary]')") from e
        self._psycopg, self._dict_row = psycopg, dict_row
        self.url = url
        self.lock = threading.RLock()
        self.conn = None
        self._connect()
        self.migrate()

    def _connect(self):
        self.conn = self._psycopg.connect(self.url, autocommit=True, row_factory=self._dict_row)

    @staticmethod
    def _sql(sql):
        # psycopg reads % as a placeholder introducer: a literal % in the statement text (LIKE 'x:%') must be doubled
        return sql.replace("%", "%%").replace("?", "%s")

    def _exec(self, sql, params=()):
        if (self.conn is None or self.conn.closed) and not getattr(self, "_in_tx", False):
            self._connect()
        # Reconnect only between transactions; a connection lost mid-transaction fails that transaction.
        try:
            return self.conn.execute(self._sql(sql), params)
        except self._psycopg.OperationalError:
            # A server restart leaves a dead connection that only fails on first use. Reads are safe
            # to repeat on a fresh connection; writes are not (the first attempt may have committed).
            if getattr(self, "_in_tx", False) or not sql.lstrip().upper().startswith("SELECT"):
                raise
            self._connect()
            return self.conn.execute(self._sql(sql), params)

    def migrate(self):
        # Replicas may start together: serialise migrations with a session-level advisory lock.
        with self.lock:
            self._exec("SELECT pg_advisory_lock(hashtextextended(?,0))", (MIGRATION_LOCK,))
            try:
                super().migrate()
            finally:
                self._exec("SELECT pg_advisory_unlock(hashtextextended(?,0))", (MIGRATION_LOCK,))

    def all(self, sql, params=()):
        with self.lock:
            return list(self._exec(sql, params).fetchall())

    def one(self, sql, params=()):
        with self.lock:
            return self._exec(sql, params).fetchone()

    @contextlib.contextmanager
    def cross_lock(self, name):
        key = "certrotate:lock:" + name
        self.run("SELECT pg_advisory_lock(hashtextextended(?,0))", (key,))
        try:
            yield
        finally:
            self.run("SELECT pg_advisory_unlock(hashtextextended(?,0))", (key,))

    def _begin(self, name):
        if self.conn is None or self.conn.closed or self.conn.info.transaction_status == self._psycopg.pq.TransactionStatus.UNKNOWN:
            self._connect()
        self._in_tx = True
        self.conn.execute("BEGIN")
        if name:
            self.conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", ("certrotate:" + name,))

    def _end(self, ok):
        self._in_tx = False
        self.conn.execute("COMMIT" if ok else "ROLLBACK")


class _Tx:
    def __init__(self, db, name):
        self.db, self.name = db, name

    def __enter__(self):
        self.db.lock.acquire()
        try:
            self.db._begin(self.name)
        except BaseException:
            self.db.lock.release()
            raise
        return self.db

    def __exit__(self, exc_type, exc, tb):
        try:
            self.db._end(exc_type is None)
        finally:
            self.db.lock.release()


def _now():
    from datetime import datetime, UTC
    return datetime.now(UTC).isoformat()


def dumps(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)
