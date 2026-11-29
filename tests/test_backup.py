"""Backup job: consistent snapshot, gzip output, retention pruning."""

import gzip
import sqlite3

import pytest

from usciamo.services import backup as backup_mod


def _make_source_db(path):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(5)])
    conn.commit()
    conn.close()


def test_backup_creates_valid_snapshot(tmp_path, monkeypatch):
    src = tmp_path / "src.db"
    _make_source_db(src)
    monkeypatch.setattr(backup_mod, "DATABASE_URL", f"sqlite:///{src}")

    out = backup_mod.backup_database(backup_dir=tmp_path / "bk", keep=14)
    assert out is not None and out.exists()

    # The gunzipped file is a valid SQLite DB with the data
    raw = tmp_path / "restored.db"
    raw.write_bytes(gzip.decompress(out.read_bytes()))
    conn = sqlite3.connect(raw)
    assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == 5
    conn.close()


def test_backup_skips_in_memory_db(tmp_path, monkeypatch):
    monkeypatch.setattr(backup_mod, "DATABASE_URL", "sqlite://")
    assert backup_mod.backup_database(backup_dir=tmp_path) is None


def test_backup_survives_stale_tmp_from_killed_run(tmp_path, monkeypatch):
    """Regression: a leftover temp file from a killed run must not wedge backups."""
    src = tmp_path / "src.db"
    _make_source_db(src)
    monkeypatch.setattr(backup_mod, "DATABASE_URL", f"sqlite:///{src}")

    bk = tmp_path / "bk"
    bk.mkdir()
    (bk / ".backup-in-progress-999.db").write_bytes(b"this is not a sqlite database")

    out = backup_mod.backup_database(backup_dir=bk, keep=14)
    assert out is not None and out.exists()
    assert not list(bk.glob(".backup-in-progress*"))


def test_backup_rotation(tmp_path, monkeypatch):
    src = tmp_path / "src.db"
    _make_source_db(src)
    monkeypatch.setattr(backup_mod, "DATABASE_URL", f"sqlite:///{src}")

    bk = tmp_path / "bk"
    bk.mkdir()
    for day in ("2020-01-01", "2020-01-02", "2020-01-03"):
        (bk / f"usciamo-{day}.db.gz").write_bytes(b"old")

    backup_mod.backup_database(backup_dir=bk, keep=2)

    remaining = sorted(p.name for p in bk.glob("usciamo-*.db.gz"))
    assert len(remaining) == 2
    # The newest two survive: today's backup and the most recent fake
    assert remaining[0] == "usciamo-2020-01-03.db.gz"
    assert remaining[1].startswith("usciamo-2")


# --- The scheduler's start ---


def test_the_scheduler_waits_for_a_database_that_is_about_to_appear(tmp_path, monkeypatch):
    from usciamo.scheduler import runner

    db = tmp_path / "fresh.db"
    monkeypatch.setattr(backup_mod, "DATABASE_URL", f"sqlite:///{db}")
    naps = []

    def nap(seconds):
        # The web container creates the file while the scheduler is waiting.
        naps.append(seconds)
        if len(naps) == 3:
            db.touch()

    monkeypatch.setattr(runner.time, "sleep", nap)
    runner.wait_for_database()
    assert naps == [1, 1, 1]


def test_the_scheduler_gives_up_waiting_and_says_so(tmp_path, monkeypatch, caplog):
    from usciamo.scheduler import runner

    monkeypatch.setattr(backup_mod, "DATABASE_URL", f"sqlite:///{tmp_path / 'never.db'}")
    monkeypatch.setattr(runner.time, "sleep", lambda seconds: None)
    runner.wait_for_database(seconds=5)
    assert "No database at" in caplog.text


def test_the_scheduler_does_not_wait_for_a_database_that_is_not_a_file(monkeypatch):
    from usciamo.scheduler import runner

    monkeypatch.setattr(backup_mod, "DATABASE_URL", "sqlite://")
    monkeypatch.setattr(runner.time, "sleep", lambda seconds: pytest.fail("it must not wait"))
    runner.wait_for_database()
