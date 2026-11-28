import os
import sqlite3
import stat

import pytest

from app import backup as backup_module
from app.config import get_settings


def _mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


@pytest.fixture
def db_file(tmp_path, settings_env):
    path = tmp_path / "data" / "gamestack.db"
    path.parent.mkdir()
    conn = sqlite3.connect(path)
    conn.execute("create table t (x)")
    conn.execute("insert into t values (1)")
    conn.commit()
    conn.close()
    settings_env(database_url=f"sqlite:///{path}")
    return path


def test_backup_is_private_and_checked(db_file):
    target = backup_module.backup()
    assert target.parent == db_file.parent / "backups"
    assert _mode(target) == 0o600
    assert _mode(target.parent) == 0o700
    assert sqlite3.connect(target).execute("select x from t").fetchone() == (1,)


def test_backup_keeps_only_the_newest(db_file, settings_env):
    settings_env(database_url=f"sqlite:///{db_file}", backup_keep="3")
    folder = db_file.parent / "backups"
    folder.mkdir()
    for i in range(5):
        old = folder / f"gamestack-2020010{i}-000000.db"
        old.write_bytes(b"x")
        os.utime(old, (1_000_000 + i, 1_000_000 + i))
    (folder / "notes.txt").write_text("not a backup")
    new = backup_module.backup()
    names = sorted(p.name for p in folder.iterdir())
    assert names == sorted(["notes.txt", "gamestack-20200104-000000.db", "gamestack-20200103-000000.db", new.name])
    assert get_settings().backup_keep == 3


def test_failed_integrity_check_deletes_the_copy_and_fails(tmp_path):
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"this is not a database" * 100)
    with pytest.raises(SystemExit, match="integrity_check"):
        backup_module.finish_copy(bad)
    assert not bad.exists()


def test_pre_upgrade_copy_is_private_and_pruned(tmp_path):
    from alembic.config import Config
    from sqlalchemy import create_engine

    from app.migrate import BACKEND, backup_before_upgrade

    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.execute("create table alembic_version (version_num varchar(32))")
    conn.execute("insert into alembic_version values ('0017_drop_steam_schema_failures')")
    conn.commit()
    conn.close()
    for i in range(4):
        stale = tmp_path / f"old.db.bak-000{i}"
        stale.write_bytes(b"x")
        os.utime(stale, (1_000_000 + i, 1_000_000 + i))
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    engine = create_engine(f"sqlite:///{db}")
    made = backup_before_upgrade(cfg, engine)
    assert _mode(made) == 0o600
    left = sorted(p.name for p in tmp_path.glob("old.db.bak-*"))
    assert len(left) == 3 and made.name in left and "old.db.bak-0000" not in left and "old.db.bak-0001" not in left


def test_process_umask_is_private():
    cur = os.umask(0)
    os.umask(cur)
    assert cur == 0o077
