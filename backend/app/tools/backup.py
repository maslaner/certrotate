"""Online backup and restore of the SQLite database.

    python -m app.tools.backup create  [--dir DIR] [--keep N]
    python -m app.tools.backup verify  FILE
    python -m app.tools.backup restore FILE [--force]

The copy is taken with SQLite's backup API, so it is consistent while the
service is running. The Fernet key (CERTROTATE_SECRET_KEY or data/secret.key)
is NOT part of the backup; without it the encrypted fields are unreadable.
PostgreSQL deployments use pg_dump instead.
"""
import argparse
import glob
import os
import shutil
import sqlite3
import sys
from datetime import datetime, UTC

PREFIX = "certrotate-"


def _db_path(data_dir):
    return os.path.join(data_dir, "certrotate.db")


def check(path):
    """Raises ValueError unless the file is an intact CertRotate database."""
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("integrity check failed")
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            con.close()
    except sqlite3.DatabaseError as e:
        raise ValueError(f"not a readable SQLite database: {e}")
    if not {"audit", "requests"} <= tables:
        raise ValueError("file does not look like a CertRotate database")


def create(data_dir, out_dir, keep=14):
    src_path = _db_path(data_dir)
    if not os.path.exists(src_path):
        raise FileNotFoundError(src_path)
    os.makedirs(out_dir, exist_ok=True)
    stamp = f"{datetime.now(UTC):%Y%m%d-%H%M%S}"
    dest, n = os.path.join(out_dir, f"{PREFIX}{stamp}.db"), 1
    while os.path.exists(dest):
        n += 1
        dest = os.path.join(out_dir, f"{PREFIX}{stamp}-{n}.db")
    src, dst = sqlite3.connect(src_path), sqlite3.connect(dest)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    os.chmod(dest, 0o600)
    try:
        check(dest)
    except ValueError:
        os.remove(dest)
        raise
    if keep:
        for old in sorted(glob.glob(os.path.join(out_dir, PREFIX + "*.db")), key=os.path.getmtime)[:-keep]:
            os.remove(old)
    return dest


def restore(data_dir, backup, force=False):
    check(backup)
    target = _db_path(data_dir)
    if os.path.exists(target) and not force:
        raise FileExistsError(f"{target} exists; stop the service and pass --force to replace it")
    os.makedirs(data_dir, exist_ok=True)
    if os.path.exists(target):
        shutil.copy2(target, target + ".before-restore")
    for ext in ("-wal", "-shm"):
        if os.path.exists(target + ext):
            os.remove(target + ext)
    shutil.copy2(backup, target)
    os.chmod(target, 0o600)
    return target


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m app.tools.backup")
    ap.add_argument("--data-dir", default=os.environ.get("DATA_DIR", "./data"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create")
    c.add_argument("--dir", default=os.environ.get("BACKUP_DIR") or None)
    c.add_argument("--keep", type=int, default=int(os.environ.get("BACKUP_KEEP", "14")))
    v = sub.add_parser("verify")
    v.add_argument("file")
    r = sub.add_parser("restore")
    r.add_argument("file")
    r.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "create":
            print(create(a.data_dir, a.dir or os.path.join(a.data_dir, "backups"), a.keep))
        elif a.cmd == "verify":
            check(a.file)
            print("ok")
        else:
            print(restore(a.data_dir, a.file, a.force))
    except (ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
