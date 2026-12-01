import sqlite3

import pytest

from app.infra.repo import Repo
from app.tools import backup


@pytest.fixture
def data(tmp_path):
    repo = Repo(str(tmp_path / "data"))
    repo.audit("tester", "login")
    return tmp_path / "data"


def test_backup_roundtrip_and_retention(data, tmp_path):
    out = tmp_path / "bk"
    files = []
    for _ in range(3):
        files.append(backup.create(str(data), str(out), keep=2))
    assert len(list(out.glob("certrotate-*.db"))) == 2
    backup.check(files[-1])
    n = sqlite3.connect(files[-1]).execute("SELECT count(*) FROM audit").fetchone()[0]
    assert n >= 1


def test_restore_requires_force_and_keeps_previous(data, tmp_path):
    b = backup.create(str(data), str(tmp_path / "bk"))
    with pytest.raises(FileExistsError):
        backup.restore(str(data), b)
    backup.restore(str(data), b, force=True)
    assert (data / "certrotate.db.before-restore").exists()


def test_rejects_foreign_files(tmp_path):
    f = tmp_path / "x.db"
    f.write_bytes(b"not a database at all, just text" * 10)
    with pytest.raises(ValueError):
        backup.check(str(f))
    other = tmp_path / "o.db"
    sqlite3.connect(other).execute("CREATE TABLE t(a)").connection.commit()
    with pytest.raises(ValueError):
        backup.check(str(other))
