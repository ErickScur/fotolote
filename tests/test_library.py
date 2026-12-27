"""F33: library of sessions, database v11 and "not saved"; synthetic photos only."""

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest
from test_web import call, make_photo, request

from fotolote import session, tone, web

SRC = Path(__file__).resolve().parents[1]
FORBIDDEN_PATHS = ("source_dir", "rel_path")


class NoFaces:
    available = True

    def detect(self, linear):
        return []


@pytest.fixture(autouse=True)
def _close_sessions(monkeypatch):
    opened = []
    real_create, real_load = session.create_session, session.load_session

    def create(*args, **kwargs):
        opened.append(real_create(*args, **kwargs))
        return opened[-1]

    def load(*args, **kwargs):
        opened.append(real_load(*args, **kwargs))
        return opened[-1]

    monkeypatch.setattr(session, "create_session", create)
    monkeypatch.setattr(session, "load_session", load)
    yield
    for rev in opened:
        rev.close()


def folder(tmp_path, *parts, shade=110, count=3):
    source = tmp_path.joinpath(*(parts or ("fotos",)))
    source.mkdir(parents=True)
    for i in range(count):
        make_photo(
            source / f"f{i}.jpg",
            "NIKON D750",
            f"2026:07:01 10:0{i}:00",
            rgb=(shade + i, shade, shade - 5),
        )
    return source


def open_one(tmp_path, source, db=None, **kwargs):
    return session.create_session(
        db or tmp_path / "db" / "s.sqlite", source, detector=NoFaces(), **kwargs
    )


def ids(rev):
    return [p["id"] for p in rev.get_state()["photos"]]


def query(db, sql, args=()):
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute(sql, args).fetchall()


def forget_checks(db):
    """An ensaio from before the check was kept at creation: it has none saved."""
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("UPDATE sources SET check_size = NULL, check_mtime_ns = NULL")


def tree(root):
    return {
        p.relative_to(root).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns, p.read_bytes())
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


# ----------------------------------------------------------------- migration

OLD_TABLES = {
    2: ("export_jobs", "export_items", "export_leases"),
    3: ("presets", "preset_applications"),
    4: ("queue_entries", "queue_state"),
    5: ("geometry_proposals",),
    6: ("auto_adjustments",),
    7: ("stacks", "stack_members", "stack_state"),
    8: ("alert_dismissals",),
    12: ("learning_bases", "learning_applied", "photo_views", "learning_profiles"),
}


def downgrade(db, version):
    """The same file as a program of `version` left it."""
    with closing(sqlite3.connect(db)) as conn:
        if version < 11:
            for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'"):
                conn.execute(f"DROP TRIGGER {name}")
            conn.execute("DROP TABLE IF EXISTS library")
            for column in ("check_size", "check_mtime_ns"):
                conn.execute(f"ALTER TABLE sources DROP COLUMN {column}")
        if version < 10:
            conn.execute("DROP TABLE session_members")
            conn.execute("ALTER TABLE sessions DROP COLUMN source_mode")
        if version < 9:
            conn.execute("DROP INDEX recipe_revisions_by_source")
        for added, tables in OLD_TABLES.items():
            if version < added:
                for table in tables:
                    conn.execute(f"DROP TABLE {table}")
        conn.execute(f"PRAGMA user_version = {version}")
        conn.commit()


def old_database(tmp_path, version):
    source = folder(tmp_path)
    rev = open_one(tmp_path, source)
    first = ids(rev)[0]
    rev.apply_individual_controls(first, {"exposure_ev": 0.4})
    rev.set_approval(ids(rev)[1], "approved")
    db, sid = rev.db_path, rev.session_id
    rev.close()
    downgrade(db, version)
    return db, sid, source


def snapshot(db):
    with closing(sqlite3.connect(db)) as conn:
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name != 'sqlite_sequence'"
            )
        ]
        result = {}
        for table in tables:
            columns = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
            result[table] = (columns, conn.execute(f"SELECT * FROM {table}").fetchall())
    return result


def assert_kept(db, before):
    with closing(sqlite3.connect(db)) as conn:
        for table, (columns, rows) in before.items():
            now = conn.execute(f"SELECT {', '.join(columns)} FROM {table}").fetchall()
            assert now == rows, table


@pytest.mark.parametrize("version", range(1, 11))
def test_every_version_migrates_to_v12_keeping_every_row(tmp_path, version):
    db, sid, _ = old_database(tmp_path, version)
    before = snapshot(db)
    items = session.list_library(db)
    assert query(db, "PRAGMA user_version") == [(14,)]
    assert_kept(db, before)
    assert [i["id"] for i in items] == [sid] and items[0]["total"] == 3
    row = query(db, "SELECT last_used_at, saved_at, changes, hidden, incomplete FROM library")[0]
    created = query(db, "SELECT created_at FROM sessions")[0][0]
    assert row[0] == created.replace("+00:00", ".000000+00:00") and row[2:] == (0, 0, 0)
    assert row[1] == query(db, "SELECT MAX(created_at) FROM recipe_revisions")[0][0]
    backup = db.with_name(f"{db.name}.v{version}.bak")
    assert backup.exists() and query(backup, "PRAGMA user_version") == [(version,)]
    with session.load_session(db, sid, detector=NoFaces()) as rev:
        rev.apply_individual_controls(ids(rev)[2], {"exposure_ev": 0.2})
        assert rev.saved_info()["mudancas"] > 0


def test_a_failure_in_the_new_step_keeps_the_old_version(tmp_path, monkeypatch):
    db, _sid, _ = old_database(tmp_path, 10)
    before = snapshot(db)

    def broken(conn):
        session._step_v10_to_v11(conn)
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setitem(session.MIGRATIONS, 10, broken)
    with pytest.raises(sqlite3.OperationalError):
        session.list_library(db)
    assert query(db, "PRAGMA user_version") == [(10,)]
    assert snapshot(db) == before and not list(db.parent.glob("*.bak"))


KILL_IN_MIGRATION = """
import os, sys
from fotolote import session
def dying(conn):
    session._step_v10_to_v11(conn)
    os._exit(9)
session.MIGRATIONS[10] = dying
session.list_library(sys.argv[1])
"""


def child(code, *args):
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    return subprocess.run(
        [sys.executable, "-c", code, *map(str, args)],
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_a_process_killed_inside_the_migration_leaves_a_database_that_migrates(tmp_path):
    db, sid, _ = old_database(tmp_path, 10)
    before = snapshot(db)
    done = child(KILL_IN_MIGRATION, db)
    assert done.returncode == 9, done.stderr
    assert [i["id"] for i in session.list_library(db)] == [sid]
    assert query(db, "PRAGMA user_version") == [(14,)]
    assert_kept(db, before)


def test_a_newer_database_is_refused_without_changing_a_byte(tmp_path):
    rev = open_one(tmp_path, folder(tmp_path))
    db = rev.db_path
    rev.close()
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA user_version = 15")
        conn.commit()
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    with pytest.raises(session.DatabaseTooNew):
        session.list_library(db)
    with pytest.raises(session.DatabaseTooNew):
        session.load_session(db, detector=NoFaces())
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before
    assert not list(db.parent.glob("*.bak"))


def test_two_openers_migrate_once(tmp_path):
    db, sid, _ = old_database(tmp_path, 10)
    results = []

    def run():
        results.append([i["id"] for i in session.list_library(db)])

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert results == [[sid], [sid]]
    assert len(list(db.parent.glob("*.bak"))) == 1


def test_no_database_gives_an_empty_list_and_creates_none(tmp_path):
    db = tmp_path / "nada" / "s.sqlite"
    assert session.list_library(db) == []
    assert session.find_same_scope(db, tmp_path, ["a.jpg"]) is None
    assert not db.parent.exists()


# ------------------------------------------------------------------- library


def test_same_folder_names_in_different_roots_stay_apart(tmp_path):
    a = open_one(tmp_path, folder(tmp_path, "um", "Ensaio João", shade=100))
    b = open_one(tmp_path, folder(tmp_path, "dois", "Ensaio João", shade=160))
    items = session.list_library(a.db_path)
    assert [i["id"] for i in items] == [b.session_id, a.session_id]
    assert [(i["nome"], i["local"]) for i in items] == [
        ("Ensaio João", "dois"),
        ("Ensaio João", "um"),
    ]
    assert str(tmp_path) not in json.dumps(items, ensure_ascii=False)
    a.touch()
    assert session.list_library(a.db_path)[0]["id"] == a.session_id
    with session.load_session(a.db_path, detector=NoFaces()) as latest:
        assert latest.session_id == a.session_id
    state = a.get_state()["biblioteca"]
    assert state["nome"] == "Ensaio João" and state["salvo_em"] and state["etapa"] is None


def test_incomplete_sessions_never_show(tmp_path):
    a = open_one(tmp_path, folder(tmp_path, "um"))
    b = open_one(tmp_path, folder(tmp_path, "dois"))
    with a._conn:
        a._conn.execute("UPDATE library SET incomplete = 1 WHERE session_id = ?", (b.session_id,))
    assert [i["id"] for i in session.list_library(a.db_path)] == [a.session_id]
    with session.load_session(a.db_path, detector=NoFaces()) as latest:
        assert latest.session_id == a.session_id
    with pytest.raises(session.SessionNotFound):
        session.check_session(a.db_path, b.session_id)


def test_hide_and_place(tmp_path):
    a = open_one(tmp_path, folder(tmp_path, "um"))
    changes = a.saved_info()["mudancas"]
    session.set_library_hidden(a.db_path, a.session_id, True)
    assert session.list_library(a.db_path)[0]["oculto"] is True
    session.set_library_hidden(a.db_path, a.session_id, False)
    photo = ids(a)[1]
    a.touch("3", photo)
    assert a.get_state()["biblioteca"]["etapa"] == "3"
    assert a.get_state()["biblioteca"]["foto"] == photo
    session.set_library_place(a.db_path, a.session_id, "4", None)
    item = session.list_library(a.db_path)[0]
    assert (item["etapa"], item["foto"], item["oculto"]) == ("4", None, False)
    for step, foreign in (("5", None), ("1", "outra")):
        with pytest.raises(session.ReviewRefused):
            a.touch(step, foreign)
    with pytest.raises(session.SessionNotFound):
        session.set_library_hidden(a.db_path, "s_nada", True)
    assert a.saved_info()["mudancas"] == changes


def test_same_scope_needs_the_same_folder_and_the_same_set(tmp_path):
    source = folder(tmp_path)
    a = open_one(tmp_path, source)
    names = ["f0.jpg", "f1.jpg", "f2.jpg"]
    assert session.find_same_scope(a.db_path, source, names[::-1])["id"] == a.session_id
    assert session.find_same_scope(a.db_path, source, names[:2]) is None
    assert session.find_same_scope(a.db_path, tmp_path, names) is None
    session.set_library_hidden(a.db_path, a.session_id, True)
    assert session.find_same_scope(a.db_path, source, names)["oculto"] is True


def test_situation_and_a_disk_that_does_not_answer(tmp_path, monkeypatch):
    a = open_one(tmp_path, folder(tmp_path, "um"))
    b = open_one(tmp_path, folder(tmp_path, "dois"))
    shutil.rmtree(tmp_path / "um")
    by_id = {i["id"]: i["situacao"] for i in session.list_library(a.db_path)}
    assert by_id == {a.session_id: "localizar", b.session_id: "disponivel"}

    release = threading.Event()
    asked = []
    real = session._folder_answer

    def slow(path, names):
        asked.append(path)
        if path.endswith("dois"):
            release.wait(30)
        return real(path, names)

    monkeypatch.setattr(session, "_folder_answer", slow)
    monkeypatch.setattr(session, "SITUATION_DEADLINE", 0.3)
    try:
        for _ in range(3):
            start = time.monotonic()
            found = {i["id"]: i["situacao"] for i in session.list_library(a.db_path)}
            assert time.monotonic() - start < 1.5
            assert found == {a.session_id: "localizar", b.session_id: "sem_resposta"}
        assert sum(path.endswith("dois") for path in asked) == 1  # one pending question
    finally:
        release.set()
    for _ in range(100):
        if not session._PROBES:
            break
        time.sleep(0.02)
    assert not session._PROBES


# ----------------------------------------------------------- checking photos


def counting(monkeypatch):
    from fotolote import archive

    read = []
    real = archive._file_digest

    def digest(path):
        read.append(Path(path).name)
        return real(path)

    monkeypatch.setattr(archive, "_file_digest", digest)
    return read


def test_checked_photos_are_not_read_again(tmp_path, monkeypatch):
    source = folder(tmp_path)
    rev = open_one(tmp_path, source)
    db, sid = rev.db_path, rev.session_id
    rev.close()
    forget_checks(db)
    read = counting(monkeypatch)
    reports = []
    with session.load_session(
        db, sid, detector=NoFaces(), progress=lambda *a: reports.append(a)
    ) as rev:
        rev.close()
    assert sorted(read) == ["f0.jpg", "f1.jpg", "f2.jpg"]
    assert reports[0][:3] == ("conferindo", 0, 3) and reports[-1][:3] == ("conferindo", 3, 3)
    read.clear()
    session.load_session(db, sid, detector=NoFaces()).close()
    assert read == []
    make_photo(source / "f1.jpg", "NIKON D750", "2026:07:01 10:01:00", rgb=(10, 200, 10))
    with session.load_session(db, sid, detector=NoFaces()) as rev:
        marked = {
            p["filename"]: "Falha de leitura" in p["alerts"] for p in rev.get_state()["photos"]
        }
    assert marked == {"f0.jpg": False, "f1.jpg": True, "f2.jpg": False}
    read.clear()
    session.load_session(db, sid, detector=NoFaces()).close()
    assert set(read) == {"f1.jpg"}  # a read failure is always checked


def test_relink_forgets_what_was_checked(tmp_path, monkeypatch):
    source = folder(tmp_path)
    rev = open_one(tmp_path, source)
    rev.verify_sources()
    assert query(rev.db_path, "SELECT COUNT(check_size) FROM sources") == [(3,)]
    moved = tmp_path / "movida"
    source.rename(moved)
    rev.relink_apply(moved, {})
    assert query(rev.db_path, "SELECT COUNT(check_size) FROM sources") == [(0,)]


def test_the_session_lock_is_free_while_files_are_read_and_cancel_closes(tmp_path, monkeypatch):
    from fotolote import archive

    rev = open_one(tmp_path, folder(tmp_path))
    free = []
    real = archive._file_digest

    def look():
        got = rev._lock.acquire(timeout=1)
        free.append(got)
        if got:
            rev._lock.release()

    def digest(path):
        worker = threading.Thread(target=look)
        worker.start()
        worker.join()
        return real(path)

    monkeypatch.setattr(archive, "_file_digest", digest)
    forget_checks(rev.db_path)
    rev.verify_sources()
    assert free == [True, True, True]

    stop = threading.Event()
    db, sid = rev.db_path, rev.session_id
    with rev._conn:
        rev._conn.execute("UPDATE sources SET check_size = NULL")
    closed = []
    real_close = session.ReviewSession.close
    monkeypatch.setattr(
        session.ReviewSession, "close", lambda self: (closed.append(1), real_close(self))
    )
    with pytest.raises(session.OpenCancelled):
        session.load_session(
            db, sid, detector=NoFaces(), cancel=stop, progress=lambda *a: a[1] and stop.set()
        )
    assert closed == [1]


def test_nothing_is_written_in_the_photo_folder(tmp_path):
    source = folder(tmp_path)
    before = tree(source)
    rev = open_one(tmp_path, source)
    rev.apply_individual_controls(ids(rev)[0], {"exposure_ev": 0.4})
    rev.touch("2", ids(rev)[0])
    db = rev.db_path
    rev.close()
    session.list_library(db)
    session.load_session(db, detector=NoFaces()).close()
    assert tree(source) == before


# ------------------------------------------------------------- killed process

SAVE_AND_DIE = """
import json, os, sys
from fotolote import session
class NoFaces:
    available = True
    def detect(self, linear):
        return []
rev = session.load_session(sys.argv[1], detector=NoFaces())
ids = [p["id"] for p in rev.get_state()["photos"]]
rev.autosave_controls(ids[0], {"exposure_ev": 0.45}, key="k")
rev.set_geometry(ids[0], rotate_deg=1.0)
groups = rev.get_state()["groups"]
rev.split_group(groups[0]["id"], groups[0]["member_ids"][1])
rev.apply_preset_to_photo("palco", ids[1])
rev.set_left_out(ids[2], True)
rev.touch("3", ids[1])
with open(sys.argv[2], "w", encoding="utf-8") as out:
    json.dump(rev.get_state(), out)
os._exit(9)
"""


def test_a_killed_process_keeps_every_confirmed_action(tmp_path):
    rev = open_one(tmp_path, folder(tmp_path))
    db = rev.db_path
    rev.close()
    done = child(SAVE_AND_DIE, db, tmp_path / "state.json")
    assert done.returncode == 9, done.stderr
    before = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    with session.load_session(db, detector=NoFaces()) as again:
        after = again.get_state()
    for key in ("photos", "groups", "biblioteca", "summary"):
        assert after[key] == before[key], key
    assert len(after["groups"]) == 2 and after["biblioteca"]["etapa"] == "3"


# --------------------------------------------------------------------- routes


@pytest.fixture
def server(tmp_path):
    made = []

    def start(db=None):
        srv = web.create_server(
            db or tmp_path / "db" / "s.sqlite", tmp_path / "cache", detector=NoFaces()
        )
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        made.append((srv, thread))
        return srv

    def stop(srv):
        srv.shutdown()
        srv.server_close()

    start.stop = stop
    yield start
    for srv, thread in made:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


def new_session(srv, source):
    code, state = call(srv, "/api/sessions", "POST", {"source_dir": str(source), "esperar": True})
    assert code == 201
    return state


def wait_job(srv, view):
    for _ in range(600):
        if view["estado"] in ("concluido", "parado", "falhou"):
            return view
        time.sleep(0.02)
        view = call(srv, f"/api/open-jobs/{view['trabalho']}")[1]
    raise AssertionError(view)


def test_library_routes_need_the_token(server):
    srv = server()
    for path, method in (
        ("/api/library", "GET"),
        ("/api/library/s_x/open", "POST"),
        ("/api/library/s_x/hide", "POST"),
        ("/api/library/s_x/place", "POST"),
    ):
        payload = {} if method == "POST" else None
        assert request(srv.base_url + path, method=method, payload=payload)[0] == 403


def test_reopen_after_the_server_is_recreated(server, tmp_path):
    first = server()
    assert call(first, "/api/library") == (200, {"aberta": None, "ensaios": []})
    source = folder(tmp_path, "Coração", "Formatura")
    state = new_session(first, source)
    sid, pid = state["session_id"], state["photos"][0]["id"]
    code, saved = call(
        first,
        f"/api/sessions/{sid}/photos/{pid}/autosave",
        "POST",
        {"controls": {"exposure_ev": 0.4}, "resposta": "curta"},
    )
    assert code == 200 and saved["salvo_em"]
    assert call(first, f"/api/library/{sid}/place", "POST", {"etapa": "3", "foto": pid}) == (
        200,
        {},
    )
    server.stop(first)

    srv = server()
    code, listed = call(srv, "/api/library")
    assert code == 200 and listed["aberta"] is None
    item = listed["ensaios"][0]
    assert item["id"] == sid and item["situacao"] == "disponivel"
    assert (item["nome"], item["local"], item["etapa"], item["foto"]) == (
        "Formatura",
        "Coração",
        "3",
        pid,
    )
    assert str(tmp_path) not in json.dumps(listed)
    assert srv._sessions == {}  # listing opens nothing
    code, view = call(srv, f"/api/library/{sid}/open", "POST", {})
    assert code == 202 and view["estado"] in ("conferindo", "concluido")
    done = wait_job(srv, view)
    assert done["estado"] == "concluido" and done["session_id"] == sid
    assert str(tmp_path) not in json.dumps(done)
    assert call(srv, "/api/library")[1]["aberta"] == sid
    code, again = call(srv, f"/api/library/{sid}/open", "POST", {})
    assert code == 200 and again["estado"] == "concluido" and again["feitas"] == 3
    photo = call(srv, f"/api/sessions/{sid}")[1]["photos"][0]
    assert photo["controls"]["exposure_ev"] == 0.4
    assert call(srv, "/api/library/s_nada/open", "POST", {})[0] == 404
    assert call(srv, "/api/library/s_nada/hide", "POST", {"oculto": True})[0] == 404
    assert call(srv, "/api/library/s_nada/place", "POST", {"etapa": "1"})[0] == 404
    assert call(srv, f"/api/library/{sid}/hide", "POST", {"oculto": "sim"})[0] == 400
    assert call(srv, f"/api/library/{sid}/place", "POST", {"etapa": "9"})[0] == 400
    assert call(srv, f"/api/library/{sid}/place", "POST", {"etapa": "1", "foto": "x"})[0] == 400
    code, hidden = call(srv, f"/api/library/{sid}/hide", "POST", {"oculto": True})
    assert code == 200 and hidden["ensaios"][0]["oculto"] is True


def test_missing_folder_opens_with_the_origin_unavailable(server, tmp_path):
    srv = server()
    sid = new_session(srv, folder(tmp_path))["session_id"]
    server.stop(srv)
    (tmp_path / "fotos").rename(tmp_path / "levada")
    srv = server()
    assert call(srv, "/api/library")[1]["ensaios"][0]["situacao"] == "localizar"
    done = wait_job(srv, call(srv, f"/api/library/{sid}/open", "POST", {})[1])
    assert done["estado"] == "concluido"
    assert call(srv, f"/api/sessions/{sid}")[1]["origem"]["disponivel"] is False


def test_checking_holds_no_server_lock_can_be_cancelled_and_loads_once(
    server, tmp_path, monkeypatch
):
    from fotolote import archive

    srv = server()
    sid = new_session(srv, folder(tmp_path, "um"))["session_id"]
    server.stop(srv)
    forget_checks(srv.db_path)
    srv = server()
    other = new_session(srv, folder(tmp_path, "dois"))["session_id"]
    entered, release = threading.Event(), threading.Event()
    real = archive._file_digest

    def digest(path):
        entered.set()
        release.wait(30)
        return real(path)

    monkeypatch.setattr(archive, "_file_digest", digest)
    code, view = call(srv, f"/api/library/{sid}/open", "POST", {})
    assert code == 202 and entered.wait(10)
    assert call(srv, f"/api/sessions/{other}")[0] == 200  # not held up
    assert call(srv, f"/api/library/{sid}/open", "POST", {})[0] == 409
    running = call(srv, f"/api/open-jobs/{view['trabalho']}")[1]
    assert running["estado"] == "conferindo" and running["texto"] == "Conferindo as fotos: 0 de 3"
    call(srv, f"/api/open-jobs/{view['trabalho']}/cancel", "POST", {})
    release.set()
    assert wait_job(srv, view)["estado"] == "parado"
    assert sid not in srv._sessions
    assert call(srv, "/api/library")[1]["aberta"] == other

    # the job and another route ask for the same session: a single one stays alive
    entered.clear()
    release.clear()
    with closing(sqlite3.connect(srv.db_path)) as conn:
        conn.execute("UPDATE sources SET check_size = NULL")
        conn.commit()
    loads = []
    real_load = session.load_session
    monkeypatch.setattr(
        session, "load_session", lambda *a, **k: (loads.append(a[1]), real_load(*a, **k))[1]
    )
    view = call(srv, f"/api/library/{sid}/open", "POST", {})[1]
    assert entered.wait(10)
    answers = []
    reader = threading.Thread(target=lambda: answers.append(call(srv, f"/api/sessions/{sid}")))
    reader.start()
    time.sleep(0.3)
    release.set()
    reader.join(10)
    assert wait_job(srv, view)["estado"] == "concluido"
    assert answers[0][0] == 200 and loads == [sid]


def test_selection_open_offers_to_continue(server, tmp_path):
    srv = server()
    source = folder(tmp_path)
    sid = new_session(srv, source)["session_id"]
    token = call(srv, "/api/selection", "POST", {"source_dir": str(source)})[1]["token"]
    code, body = call(srv, "/api/selection/open", "POST", {"token": token})
    assert code == 200 and body["ja_existe"]["id"] == sid
    assert str(tmp_path) not in json.dumps(body)
    assert call(srv, "/api/selection/open", "POST", {"token": token, "novo": "x"})[0] == 400
    code, view = call(srv, "/api/selection/open", "POST", {"token": token, "novo": True})
    assert code == 202
    done = wait_job(srv, view)
    assert done["estado"] == "concluido" and done["session_id"] != sid
    assert call(srv, "/api/library")[1]["ensaios"][0]["id"] == done["session_id"]


# --------------------------------------------------------------- "not saved"


def saved_values(db):
    return (
        query(db, "SELECT id, current_revision_id, is_exception FROM sources ORDER BY id"),
        query(db, "SELECT COUNT(*) FROM recipe_revisions"),
        query(db, "SELECT COUNT(*) FROM undo_entries"),
        query(db, "SELECT changes, saved_at FROM library"),
    )


class Failing:
    """The session's connection, with a failure in the middle of the writing or at COMMIT."""

    def __init__(self, conn, error, at):
        self.conn, self.error, self.at, self.armed = conn, error, at, True

    def __getattr__(self, name):
        return getattr(self.conn, name)

    def execute(self, sql, *args):
        if self.armed and self.at == "meio" and sql.startswith("UPDATE sources"):
            raise self.error
        return self.conn.execute(sql, *args)

    def __enter__(self):
        self.conn.__enter__()
        return self

    def __exit__(self, kind, value, trace):
        if kind is None and self.armed and self.at == "commit":
            self.conn.rollback()
            raise self.error
        return self.conn.__exit__(kind, value, trace)


@pytest.mark.parametrize("at", ["meio", "commit"])
@pytest.mark.parametrize(
    "message, expected",
    [("disk I/O error", "Feche outras janelas"), ("database or disk is full", "está cheio")],
)
def test_a_failed_write_says_not_saved_and_leaves_nothing(server, tmp_path, at, message, expected):
    srv = server()
    state = new_session(srv, folder(tmp_path))
    sid, pid = state["session_id"], state["photos"][0]["id"]
    rev = srv.get_session(sid)
    before_db, before_state = saved_values(srv.db_path), rev.get_state()
    error = sqlite3.OperationalError(message)
    if "full" in message:
        error.sqlite_errorname = "SQLITE_FULL"
    real = rev._conn
    rev._conn = broken = Failing(real, error, at)
    url = f"/api/sessions/{sid}/photos/{pid}/autosave"
    payload = {"controls": {"exposure_ev": 0.4}, "resposta": "curta"}
    code, body = call(srv, url, "POST", payload)
    assert code == 503 and body["nao_salvo"] is True
    assert body["erro"].startswith("Não foi possível salvar") and expected in body["erro"]
    broken.armed = False
    assert not real.in_transaction
    assert saved_values(srv.db_path) == before_db
    assert call(srv, f"/api/sessions/{sid}")[1] == before_state
    assert call(srv, url, "POST", payload)[0] == 200
    assert saved_values(srv.db_path) != before_db
    rev._conn = real


def test_a_locked_database_says_not_saved_in_every_kind_of_action(server, tmp_path):
    srv = server()
    state = new_session(srv, folder(tmp_path))
    sid, pid = state["session_id"], state["photos"][0]["id"]
    group = state["groups"][0]
    rev = srv.get_session(sid)
    rev._conn.execute("PRAGMA busy_timeout = 50")
    base = f"/api/sessions/{sid}"
    actions = [
        (f"{base}/photos/{pid}/autosave", {"controls": {"exposure_ev": 0.4}}),
        (f"{base}/photos/{pid}/controls", {"controls": {"exposure_ev": 0.3}}),
        (f"{base}/photos/{pid}/left-out", {"fora": True}),
        (f"{base}/left-out", {"source_ids": [pid], "fora": True}),
        (f"{base}/photos/{pid}/geometry", {"rotate_deg": 1.0}),
        (f"{base}/groups/split", {"group_id": group["id"], "at_source_id": group["member_ids"][1]}),
        (f"{base}/presets/palco/photo", {"source_id": pid}),
        (
            f"{base}/selection/apply",
            {
                "source_ids": [state["photos"][1]["id"]],
                "controls": {"exposure_ev": 0.9},
                "reference_source_id": pid,
            },
        ),
    ]
    with closing(sqlite3.connect(srv.db_path)) as other:
        other.execute("BEGIN IMMEDIATE")
        for url, payload in actions:
            code, body = call(srv, url, "POST", payload)
            assert (code, body.get("nao_salvo")) == (503, True), (url, code, body)
        other.rollback()
    before = saved_values(srv.db_path)
    for url, payload in actions[:1]:
        assert call(srv, url, "POST", payload)[0] == 200
    assert saved_values(srv.db_path) != before
    with closing(sqlite3.connect(srv.db_path)) as other:
        other.execute("BEGIN IMMEDIATE")
        code, body = call(srv, f"{base}/undo", "POST", {})
        assert (code, body.get("nao_salvo")) == (503, True)
        other.rollback()
    assert call(srv, f"{base}/undo", "POST", {})[0] == 200


def test_a_reader_blocking_the_commit_says_not_saved(server, tmp_path):
    srv = server()
    state = new_session(srv, folder(tmp_path))
    sid, pid = state["session_id"], state["photos"][0]["id"]
    rev = srv.get_session(sid)
    rev._conn.execute("PRAGMA busy_timeout = 50")
    before = saved_values(srv.db_path)
    url = f"/api/sessions/{sid}/photos/{pid}/autosave"
    with closing(sqlite3.connect(srv.db_path)) as other:
        other.execute("BEGIN")
        other.execute("SELECT COUNT(*) FROM sources").fetchall()  # holds a read lock
        code, body = call(srv, url, "POST", {"controls": {"exposure_ev": 0.4}})
        other.rollback()
    assert code == 503 and body["nao_salvo"] is True
    with rev._lock:  # F49: the search for similar photos writes on the same connection
        assert not rev._conn.in_transaction
    assert saved_values(srv.db_path) == before
    assert rev.get_state()["photos"][0]["controls"] == state["photos"][0]["controls"]


def test_a_photo_that_cannot_be_read_is_not_called_a_failed_save(server, tmp_path, monkeypatch):
    srv = server()
    state = new_session(srv, folder(tmp_path))
    sid, pid = state["session_id"], state["photos"][0]["id"]
    rev = srv.get_session(sid)

    def unreadable(*args, **kwargs):
        raise OSError("leitura")

    monkeypatch.setattr(rev, "autosave_controls", unreadable)
    code, body = call(srv, f"/api/sessions/{sid}/photos/{pid}/autosave", "POST", {"controls": {}})
    assert code == 400 and "nao_salvo" not in body


def test_apply_to_all_can_be_tried_again_after_a_failed_write(server, tmp_path):
    srv = server()
    state = new_session(srv, folder(tmp_path))
    sid = state["session_id"]
    rev = srv.get_session(sid)
    rev._conn.execute("PRAGMA busy_timeout = 50")
    code, plan = call(
        srv,
        f"/api/sessions/{sid}/all/preview-apply",
        "POST",
        {"controls": {"exposure_ev": 0.9}, "reference_source_id": state["photos"][0]["id"]},
    )
    assert code == 200, plan
    url = f"/api/sessions/{sid}/all/apply"
    with closing(sqlite3.connect(srv.db_path)) as other:
        other.execute("BEGIN IMMEDIATE")
        assert call(srv, url, "POST", {"plano": plan["plano"]})[0] == 503
        other.rollback()
    assert call(srv, url, "POST", {"plano": plan["plano"]})[0] == 200


# ------------------------------------------------------- F33-BEGIN repair cycle


def test_a1_library_queries_of_the_photos_use_an_index(tmp_path):
    rev = open_one(tmp_path, folder(tmp_path))
    plan = " ".join(
        str(r[3])
        for r in query(
            rev.db_path,
            "EXPLAIN QUERY PLAN SELECT rel_path FROM sources WHERE session_id = 'a' "
            "AND readable = 1 ORDER BY rel_path ASC LIMIT 20",
        )
    )
    assert "sources_by_session" in plan and "TEMP B-TREE" not in plan, plan


def test_a1_same_scope_reads_no_sample_of_any_session(tmp_path, monkeypatch):
    source = folder(tmp_path, "um")
    a = open_one(tmp_path, source)
    open_one(tmp_path, folder(tmp_path, "dois"))
    seen = []
    real = session._open_db

    def traced(path):
        conn = real(path)
        conn.set_trace_callback(seen.append)
        return conn

    monkeypatch.setattr(session, "_open_db", traced)
    assert session.find_same_scope(a.db_path, source, ["f0.jpg", "f1.jpg", "f2.jpg"])
    assert not [s for s in seen if "FROM sources" in s]
    assert len([s for s in seen if "SELECT rel_path FROM session_members" in s]) == 1


KILL_IN_CREATION = """
import os, sys
from fotolote import session
real = session._step_v9_to_v10
def dying(conn):
    real(conn)
    os._exit(9)
session._step_v9_to_v10 = dying
session._open_db(sys.argv[1])
"""

OPEN_AT = """
import sys, time
from fotolote import session
while time.time() < float(sys.argv[2]):
    pass
session._open_db(sys.argv[1]).close()
"""


def test_m1_a_process_killed_while_creating_leaves_a_usable_database(tmp_path):
    db = tmp_path / "db" / "s.sqlite"
    assert child(KILL_IN_CREATION, db).returncode == 9
    assert session.list_library(db) == []
    assert query(db, "PRAGMA user_version") == [(14,)]


def test_m1_two_processes_create_the_same_new_database(tmp_path):
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    for round_ in range(5):
        db = tmp_path / f"n{round_}" / "s.sqlite"
        db.parent.mkdir()
        go = str(time.time() + 2)
        running = [
            subprocess.Popen(
                [sys.executable, "-c", OPEN_AT, str(db), go],
                env=env,
                stderr=subprocess.PIPE,
                text=True,
            )
            for _ in range(3)
        ]
        errors = [p.communicate(timeout=60)[1] for p in running]
        assert [p.returncode for p in running] == [0, 0, 0], errors
        assert query(db, "PRAGMA user_version") == [(14,)]


def half_created(tmp_path):
    db = tmp_path / "db" / "s.sqlite"
    db.parent.mkdir()
    with closing(sqlite3.connect(db)) as conn:
        conn.executescript(session.SCHEMA_SQL)
        for statement in session.EXPORT_SCHEMA_SQL:
            conn.execute(statement)
        conn.commit()
    return db


def test_m1_a_half_created_database_without_sessions_is_completed(tmp_path):
    db = half_created(tmp_path)
    assert session.list_library(db) == []
    assert query(db, "PRAGMA user_version") == [(14,)]
    rev = open_one(tmp_path, folder(tmp_path), db=db)
    assert session.list_library(db)[0]["id"] == rev.session_id


def test_m1_a_version_zero_database_with_a_session_is_left_alone(tmp_path):
    db = half_created(tmp_path)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("INSERT INTO sessions VALUES ('s', 'x', 1, '{}', 'a')")
        conn.commit()
    before = db.read_bytes()
    with pytest.raises(ValueError, match="Nada foi alterado"):
        session.list_library(db)
    assert db.read_bytes() == before and not list(db.parent.glob("*.bak"))


def test_m2_reading_another_session_does_not_change_the_open_one(server, tmp_path):
    srv = server()
    b = new_session(srv, folder(tmp_path, "b"))["session_id"]
    a = new_session(srv, folder(tmp_path, "a"))["session_id"]
    server.stop(srv)
    srv = server()
    wait_job(srv, call(srv, f"/api/library/{a}/open", "POST", {})[1])
    srv.get_session(b)  # what the queue runner does
    assert call(srv, "/api/library")[1]["aberta"] == a
    assert call(srv, "/api/sessions/latest")[1]["session_id"] == a


def test_m2_latest_with_nothing_open_still_makes_it_the_open_one(server, tmp_path):
    srv = server()
    b = new_session(srv, folder(tmp_path, "b"))["session_id"]
    a = new_session(srv, folder(tmp_path, "a"))["session_id"]
    server.stop(srv)
    srv = server()
    srv.get_session(b)
    assert call(srv, "/api/library")[1]["aberta"] is None
    assert call(srv, "/api/sessions/latest")[1]["session_id"] == a
    assert call(srv, "/api/library")[1]["aberta"] == a


def undo_count(db):
    return query(db, "SELECT COUNT(*) FROM undo_entries")[0][0]


def test_b1_a_saved_action_whose_answer_fails_is_not_called_unsaved(server, tmp_path):
    srv = server()
    state = new_session(srv, folder(tmp_path))
    sid, pid = state["session_id"], state["photos"][0]["id"]
    rev = srv.get_session(sid)
    rev.apply_individual_controls(pid, {"exposure_ev": 0.1})
    rev.apply_individual_controls(pid, {"exposure_ev": 0.2})
    before = undo_count(srv.db_path)
    real = rev.get_state

    def broken():
        raise sqlite3.OperationalError("database is locked")

    rev.get_state = broken
    code, body = call(srv, f"/api/sessions/{sid}/undo", "POST", {})
    rev.get_state = real
    assert (code, body.get("ja_salvo"), body.get("nao_salvo")) == (500, True, None), body
    assert "Recarregue" in body["erro"] and undo_count(srv.db_path) == before - 1


def test_b1_a_saved_model_whose_list_fails_is_not_called_unsaved(server, tmp_path):
    srv = server()
    sid = new_session(srv, folder(tmp_path))["session_id"]
    rev = srv.get_session(sid)

    def broken():
        raise sqlite3.OperationalError("database is locked")

    rev.list_presets = broken
    code, body = call(srv, f"/api/sessions/{sid}/presets", "POST", {"nome": "Meu", "controles": {}})
    assert (code, body.get("ja_salvo")) == (500, True), body
    assert query(srv.db_path, "SELECT name FROM presets") == [("Meu",)]


def changed_photo(tmp_path):
    source = folder(tmp_path)
    rev = open_one(tmp_path, source)
    db, sid = rev.db_path, rev.session_id
    first = next(p["id"] for p in rev.get_state()["photos"] if p["filename"] == "f0.jpg")
    rev.close()
    make_photo(source / "f0.jpg", "NIKON D750", "2026:07:01 10:00:00", rgb=(20, 200, 20))
    return db, sid, first


def alerts_of(rev, pid):
    return next(p for p in rev.get_state()["photos"] if p["id"] == pid)["alerts"]


def test_b2_a_changed_photo_shows_even_when_the_mark_cannot_be_written(tmp_path):
    db, sid, pid = changed_photo(tmp_path)
    with closing(sqlite3.connect(db, isolation_level=None)) as other:

        def lock_at_the_end(stage, done, total, name):
            if done == total and not other.in_transaction:
                other.execute("BEGIN IMMEDIATE")

        with session.load_session(db, sid, detector=NoFaces(), progress=lock_at_the_end) as rev:
            other.execute("ROLLBACK")
            assert "Falha de leitura" in alerts_of(rev, pid)
            listed = rev.overview(filtro="falhas")
            assert pid in json.dumps(listed)


def test_b2_a_row_that_vanished_does_not_lose_the_other_marks(tmp_path):
    db, sid, pid = changed_photo(tmp_path)
    with session.load_session(db, sid, detector=NoFaces()) as rev:
        with rev._conn:
            rev._conn.execute("UPDATE sources SET alerts_json = '[]'")
        rev._record_checks([], ["sumida", pid])
        assert "Falha de leitura" in alerts_of(rev, pid)


def test_b3_renaming_on_relink_and_dismissing_alerts_count_as_decisions(tmp_path):
    source = folder(tmp_path)
    rev = open_one(tmp_path, source)
    pid = ids(rev)[0]
    (source / "f0.jpg").rename(source / "novo.jpg")
    before = rev.saved_info()["mudancas"]
    rows = rev.relink_rows()[1]
    rev.relink_apply(
        source, {r["id"]: "novo.jpg" if r["rel_path"] == "f0.jpg" else r["rel_path"] for r in rows}
    )
    assert rev.saved_info()["mudancas"] == before + 1
    with rev._conn:
        rev._conn.execute(
            "UPDATE sources SET alerts_json = ? WHERE id = ?",
            (json.dumps(["Branco sem detalhe"]), pid),
        )
    before = rev.saved_info()["mudancas"]
    rev.dismiss_alert(pid, "Branco sem detalhe")
    dismissed = rev.saved_info()["mudancas"]
    assert dismissed > before
    rev.restore_alert(pid, "Branco sem detalhe")
    assert rev.saved_info()["mudancas"] > dismissed


def test_b4_cancelled_after_loading_does_not_become_the_open_one(server, tmp_path):
    srv = server()
    b = new_session(srv, folder(tmp_path, "b"))["session_id"]
    server.stop(srv)
    srv = server()
    a = new_session(srv, folder(tmp_path, "a"))["session_id"]
    real = srv.get_session

    def then_cancel(*args, **kwargs):
        rev = real(*args, **kwargs)
        if "cancel" in kwargs:
            kwargs["cancel"].set()
        return rev

    srv.get_session = then_cancel
    done = wait_job(srv, call(srv, f"/api/library/{b}/open", "POST", {})[1])
    srv.get_session = real
    assert done["estado"] == "parado"
    assert call(srv, "/api/library")[1]["aberta"] == a


@pytest.mark.parametrize(
    "path, expected",
    [
        (r"\\servidor\fotos\Ana", ("Ana", "fotos")),
        (r"\\servidor\fotos\2026\Ana", ("Ana", "2026")),
        (r"\\servidor\fotos", ("fotos", "")),
    ],
)
def test_b5_a_network_folder_never_shows_the_server(path, expected):
    assert session._folder_names(path) == expected


# Every write and the commit of an action fail in turn: nothing may be left half done.


def everything(db):
    tables = [
        "sources",
        "groups",
        "approvals",
        "recipe_revisions",
        "undo_entries",
        "preset_applications",
        "stacks",
        "stack_members",
        "alert_dismissals",
        "session_members",
        "library",
    ]
    return {t: query(db, f"SELECT * FROM {t} ORDER BY 1, 2") for t in tables} | {
        "origem": query(db, "SELECT source_dir FROM sessions")
    }


class FailAt:
    def __init__(self, conn, number):
        self.conn, self.number, self.seen, self.hit = conn, number, 0, False

    def __getattr__(self, name):
        return getattr(self.conn, name)

    def _count(self, sql):
        if sql.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")):
            self.seen += 1
            if self.seen == self.number:
                self.hit = True
                raise sqlite3.OperationalError("disk I/O error")

    def execute(self, sql, *args):
        self._count(sql)
        return self.conn.execute(sql, *args)

    def executemany(self, sql, *args):
        self._count(sql)
        return self.conn.executemany(sql, *args)

    def __enter__(self):
        self.conn.__enter__()
        return self

    def __exit__(self, kind, value, trace):
        self.seen += 1
        if kind is None and self.seen == self.number:
            self.hit = True
            self.conn.rollback()
            raise sqlite3.OperationalError("disk I/O error")
        return self.conn.__exit__(kind, value, trace)


def fail_every_write(rev, action):
    db = rev.db_path
    master = db.with_name("master.sqlite")
    with closing(sqlite3.connect(db)) as source, closing(sqlite3.connect(master)) as copy:
        source.backup(copy)
    for number in range(1, 200):
        with closing(sqlite3.connect(master)) as copy, closing(sqlite3.connect(db)) as target:
            copy.backup(target)
        real = rev._conn
        rev._conn = proxy = FailAt(real, number)
        before = everything(db)
        try:
            action(rev)
            failed = False
        except sqlite3.OperationalError:
            failed = True
        finally:
            rev._conn = real
        if not proxy.hit:
            assert not failed and everything(db) != before
            return number - 1
        assert failed and not real.in_transaction, number
        assert everything(db) == before, number
    raise AssertionError("the action never stopped writing")


def two_stacks(rev):
    photos = ids(rev)
    members = [
        {"id": p, "sugerida": p == photos[0], "nitidez": 50, "exposicao": "boa", "motivo": ""}
        for p in photos
    ]
    rev.replace_stacks([{"members": members, "group_id": None}], {})
    return rev.get_stacks()["pilhas"][0]["id"]


def first_group(rev):
    return rev.get_state()["groups"][0]


def split_then(rev):
    group = first_group(rev)
    rev.split_group(group["id"], group["member_ids"][1])


UNDONE = {
    "controls": lambda r: r.apply_individual_controls(ids(r)[0], {"exposure_ev": 0.4}),
    "autosave": lambda r: r.autosave_controls(ids(r)[0], {"exposure_ev": 0.4}, key="k"),
    "approval": lambda r: r.set_approval(ids(r)[0], "approved"),
    "left_out": lambda r: r.set_left_out(ids(r)[0], True),
    "split": split_then,
    "preset": lambda r: r.apply_preset_to_photo("palco", ids(r)[0]),
    "stack": lambda r: r.choose_in_stack(two_stacks(r), ids(r)[1]),
}


@pytest.mark.parametrize("kind", sorted(UNDONE))
def test_a_failed_undo_leaves_nothing_half_done(tmp_path, kind):
    rev = open_one(tmp_path, folder(tmp_path))
    UNDONE[kind](rev)
    assert fail_every_write(rev, lambda r: r.undo()) >= 2


def redo_setup(rev):
    photos = ids(rev)
    with rev._conn:  # as if an older program had made the first edit
        rev._conn.execute(
            "UPDATE recipe_revisions SET controls_json = ? WHERE source_id = ?",
            (json.dumps(tone.normalize_controls({"exposure_ev": 1.5})), photos[0]),
        )


def merged_setup(rev):
    split_then(rev)


def merge(rev):
    first, second = rev.get_state()["groups"][:2]
    rev.merge_groups(first["id"], second["id"])


ACTIONS = {
    "merge": (merged_setup, merge),
    "choose": (
        two_stacks,
        lambda r: r.choose_in_stack(r.get_stacks()["pilhas"][0]["id"], ids(r)[1]),
    ),
    "keep_all": (
        two_stacks,
        lambda r: r.set_stack_keep_all(r.get_stacks()["pilhas"][0]["id"], True),
    ),
    "relink": (
        lambda r: None,
        lambda r: r.relink_apply(r.db_path.parent, {ids(r)[0]: "outro.jpg"}),
    ),
    "redo": (redo_setup, lambda r: r.redo_automatic()),
}


@pytest.mark.parametrize("name", sorted(ACTIONS))
def test_a_failed_action_leaves_nothing_half_done(tmp_path, name):
    setup, action = ACTIONS[name]
    rev = open_one(tmp_path, folder(tmp_path))
    setup(rev)
    assert fail_every_write(rev, action) >= 2


def test_shutdown_during_a_check_stops_it_and_closes(server, tmp_path, monkeypatch):
    from fotolote import archive

    srv = server()
    sid = new_session(srv, folder(tmp_path))["session_id"]
    server.stop(srv)
    forget_checks(srv.db_path)
    srv = server()
    entered = threading.Event()
    real = archive._file_digest

    def digest(path):
        entered.set()
        time.sleep(0.3)
        return real(path)

    monkeypatch.setattr(archive, "_file_digest", digest)
    call(srv, f"/api/library/{sid}/open", "POST", {})
    assert entered.wait(10)
    job = srv.open_jobs._current
    start = time.monotonic()
    server.stop(srv)
    assert time.monotonic() - start < 4
    assert not job.thread.is_alive() and job.state == "parado" and srv._sessions == {}


# ------------------------------------------------------- F33-END repair cycle
