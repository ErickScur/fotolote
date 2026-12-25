"""F48: the database goes from 12 to 13 with a checked copy, all or nothing."""

import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest

from fotolote import session

PHOTOS = 2000


def old_database(tmp_path, photos=PHOTOS):
    """A version 12 database: today's without the new table, with one big session."""
    db = tmp_path / "local" / "fotolote.db"
    session._open_db(db).close()
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("DROP TABLE IF EXISTS entry_notices")
        conn.execute("PRAGMA user_version = 12")
        conn.execute(
            "INSERT INTO sessions (id, source_dir, sample_seed, active_seconds_json, "
            "created_at) VALUES ('s_1', 'pasta', 42, '{}', '2026-01-01T00:00:00+00:00')"
        )
        conn.executemany(
            "INSERT INTO sources (id, session_id, rel_path, sha256, kind, camera, capture, "
            "readable, error_reason, group_id, position, is_exception, exception_reason, "
            "in_sample, alerts_json, detector_status, current_revision_id) VALUES "
            "(?, 's_1', ?, '', 'jpeg', '', '', 0, 'x', NULL, ?, 0, NULL, 0, '[]', 'x', NULL)",
            [(f"p{i}", f"DSC_{i:04d}.JPG", i) for i in range(photos)],
        )
    return db


def read(db):
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        rows = conn.execute("SELECT * FROM sources ORDER BY position").fetchall()
    return version, "entry_notices" in tables, rows


def test_two_thousand_photos_migrate_with_a_checked_copy(tmp_path):
    db = old_database(tmp_path)
    before = read(db)[2]
    session._open_db(db).close()
    assert read(db) == (13, True, before)
    assert len(before) == PHOTOS
    assert read(db.with_name(db.name + ".v12.bak")) == (12, False, before)


CHILD = """
import sys, time
from fotolote import session
step = session.MIGRATIONS[12]
def stuck(conn):
    step(conn)
    print("no meio", flush=True)
    time.sleep(60)
session.MIGRATIONS[12] = stuck
session._open_db(sys.argv[1])
"""


def test_a_process_killed_in_the_middle_leaves_a_usable_database(tmp_path):
    db = old_database(tmp_path, 20)
    before = read(db)[2]
    child = subprocess.Popen(
        [sys.executable, "-c", CHILD, str(db)], stdout=subprocess.PIPE, encoding="utf8"
    )
    try:
        assert child.stdout.readline().strip() == "no meio"
    finally:
        child.kill()
        child.wait()
        child.stdout.close()
    assert read(db) == (12, False, before)
    session._open_db(db).close()
    assert read(db) == (13, True, before)


def test_a_newer_database_is_refused_and_untouched(tmp_path):
    db = old_database(tmp_path, 1)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("PRAGMA user_version = 14")
    before = db.read_bytes()
    with pytest.raises(session.DatabaseTooNew, match="versão mais nova"):
        session._open_db(db)
    assert db.read_bytes() == before
