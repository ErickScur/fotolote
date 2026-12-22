"""F09: what the database keeps to learn from (schema 12, `fotolote.learnstore`)."""

import dataclasses
import hashlib
import json
import sqlite3
import zipfile
from contextlib import closing

import learning_sequences
import pytest
from test_library import (
    KILL_IN_MIGRATION,
    NoFaces,
    assert_kept,
    child,
    downgrade,
    folder,
    ids,
    open_one,
    query,
    snapshot,
)

from fotolote import archive, diagnostics, learning, learnstore, session, web

TABLES = ("learning_bases", "learning_applied", "photo_views", "learning_profiles")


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
        try:
            rev.close()
        except sqlite3.Error:
            pass


def as_version(db, version):
    """The same file as a program of `version` (1 to 11) left it."""
    downgrade(db, version)


def old_db(tmp_path, version):
    rev = open_one(tmp_path, folder(tmp_path))
    rev.apply_individual_controls(ids(rev)[0], {"exposure_ev": 0.4})
    rev.set_approval(ids(rev)[1], "approved")
    db, sid = rev.db_path, rev.session_id
    rev.close()
    as_version(db, version)
    return db, sid


def table_set(db):
    return {r[0] for r in query(db, "SELECT name FROM sqlite_master WHERE type='table'")}


# ------------------------------------------------------------------ migration


def test_a_new_database_is_schema_12_with_the_learning_tables(tmp_path):
    rev = open_one(tmp_path, folder(tmp_path))
    assert session.SCHEMA_VERSION == 12
    assert query(rev.db_path, "PRAGMA user_version") == [(12,)]
    assert set(TABLES) <= table_set(rev.db_path)
    for table in TABLES:
        assert query(rev.db_path, f"PRAGMA foreign_key_list({table})") == [], table
    for table in TABLES[:3]:
        plan = query(
            rev.db_path, f"EXPLAIN QUERY PLAN SELECT * FROM {table} WHERE session_id = 'x'"
        )
        assert "USING INDEX" in plan[0][3], table


@pytest.mark.parametrize("version", range(1, 12))
def test_every_version_migrates_to_12_keeping_every_row(tmp_path, version):
    db, sid = old_db(tmp_path, version)
    before = snapshot(db)
    assert [i["id"] for i in session.list_library(db)] == [sid]
    assert query(db, "PRAGMA user_version") == [(12,)]
    assert set(TABLES) <= table_set(db)
    assert_kept(db, before)
    backup = db.with_name(f"{db.name}.v{version}.bak")
    assert session._integrity_ok(backup)
    assert query(backup, "PRAGMA user_version") == [(version,)]
    assert not set(TABLES) & table_set(backup)


def test_a_failure_in_the_step_to_12_keeps_version_11_and_no_copy(tmp_path, monkeypatch):
    db, _ = old_db(tmp_path, 11)
    before = snapshot(db)
    step = session.MIGRATIONS[11]

    def broken(conn):
        step(conn)
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setitem(session.MIGRATIONS, 11, broken)
    with pytest.raises(sqlite3.OperationalError):
        session.list_library(db)
    assert query(db, "PRAGMA user_version") == [(11,)]
    assert snapshot(db) == before and not list(db.parent.glob("*.bak"))


def test_a_process_killed_inside_the_step_to_12_leaves_a_database_that_migrates(tmp_path):
    db, sid = old_db(tmp_path, 11)
    before = snapshot(db)
    code = KILL_IN_MIGRATION.replace("_step_v10_to_v11", "_step_v11_to_v12").replace(
        "MIGRATIONS[10]", "MIGRATIONS[11]"
    )
    assert child(code, db).returncode == 9
    assert [i["id"] for i in session.list_library(db)] == [sid]
    assert query(db, "PRAGMA user_version") == [(12,)]
    assert_kept(db, before)


def test_a_newer_database_and_an_older_program_leave_the_file_as_it_is(tmp_path, monkeypatch):
    rev = open_one(tmp_path, folder(tmp_path))
    db = rev.db_path
    rev.close()
    digest = hashlib.sha256(db.read_bytes()).hexdigest()
    monkeypatch.setattr(session, "SCHEMA_VERSION", 11)  # the program before F09
    with pytest.raises(session.DatabaseTooNew):
        session.load_session(db, detector=NoFaces())
    monkeypatch.undo()
    assert hashlib.sha256(db.read_bytes()).hexdigest() == digest
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA user_version = 13")
        conn.commit()
    digest = hashlib.sha256(db.read_bytes()).hexdigest()
    with pytest.raises(session.DatabaseTooNew):
        session.list_library(db)
    assert hashlib.sha256(db.read_bytes()).hexdigest() == digest
    assert not list(db.parent.glob("*.bak"))


# ------------------------------------------------- what she saw, and what is dropped


def rows(db, table):
    return query(db, f"SELECT * FROM {table}")


def test_mark_seen_keeps_the_revision_she_saw_without_undo_or_a_new_save(tmp_path):
    rev = open_one(tmp_path, folder(tmp_path))
    first = ids(rev)[0]
    revision = {p["id"]: p["recipe_revision_id"] for p in rev.get_state()["photos"]}[first]
    saved = rev.saved_info()
    rev.mark_seen(first, revision)
    rev.mark_seen(first, revision)  # seen twice is still one mark
    assert query(rev.db_path, "SELECT source_id, session_id, revision_id FROM photo_views") == [
        (first, rev.session_id, revision)
    ]
    assert rev.saved_info() == saved
    assert query(rev.db_path, "SELECT COUNT(*) FROM undo_entries") == [(0,)]
    rev.apply_individual_controls(first, {"exposure_ev": 0.3})
    newer = {p["id"]: p["recipe_revision_id"] for p in rev.get_state()["photos"]}[first]
    rev.mark_seen(first, newer)
    assert query(rev.db_path, "SELECT revision_id FROM photo_views") == [(newer,)]


def test_mark_seen_refuses_a_foreign_photo_and_an_old_revision(tmp_path):
    rev = open_one(tmp_path, folder(tmp_path))
    other = open_one(tmp_path, folder(tmp_path, "outra", shade=90))
    first = ids(rev)[0]
    revision = {p["id"]: p["recipe_revision_id"] for p in rev.get_state()["photos"]}[first]
    with pytest.raises(session.PhotoNotFound):
        other.mark_seen(first, revision)
    with pytest.raises(session.RevisionConflict):
        rev.mark_seen(first, revision + 999)
    for wrong in (None, "1", True):
        with pytest.raises(session.RevisionConflict):
            rev.mark_seen(first, wrong)
    assert rows(rev.db_path, "photo_views") == []


def test_dropping_the_decisions_of_a_photo_also_drops_what_was_learned_from_it(tmp_path):
    rev = open_one(tmp_path, folder(tmp_path))
    first, second = ids(rev)[:2]
    for pid in (first, second):
        revision = {p["id"]: p["recipe_revision_id"] for p in rev.get_state()["photos"]}[pid]
        rev.mark_seen(pid, revision)
        with rev._conn:
            learnstore.record_applied(
                rev._conn, revision, pid, rev.session_id, {"exposure_ev": 0.2}, 3, "perfil"
            )
    with rev._conn:
        rev._drop_decisions_of(first)
    for table in ("learning_bases", "learning_applied", "photo_views"):
        found = query(rev.db_path, f"SELECT source_id FROM {table}")
        assert (first,) not in found, table
    assert query(rev.db_path, "SELECT source_id FROM learning_applied") == [(second,)]


def test_applied_for_gives_each_revision_of_the_session_its_delta(tmp_path):
    rev = open_one(tmp_path, folder(tmp_path))
    with rev._conn:
        learnstore.record_applied(
            rev._conn, 7, "a", rev.session_id, {"blacks": 0.1}, None, "ensaio"
        )
        learnstore.record_applied(rev._conn, 8, "b", "s_outra", {"blacks": 0.2}, 1, "perfil")
    assert learnstore.applied_for(rev._conn, rev.session_id) == {7: {"blacks": 0.1}}


# ------------------------------------------------------- bases: the pure proposal


def current_controls(rev):
    return {p["id"]: p["controls"] for p in rev.get_state()["photos"] if p["readable"]}


def bases(db):
    return {
        r[0]: r[1:]
        for r in query(
            db,
            "SELECT source_id, session_id, sha256, engine, measures_json, base_json "
            "FROM learning_bases",
        )
    }


def test_a_new_session_keeps_the_measures_and_pure_proposal_of_every_readable_photo(tmp_path):
    source = folder(tmp_path)
    (source / "quebrada.jpg").write_bytes(b"not a photo")
    rev = open_one(tmp_path, source)
    stored = bases(rev.db_path)
    controls = current_controls(rev)
    assert set(stored) == set(controls) and len(stored) == 3
    shas = dict(query(rev.db_path, "SELECT id, sha256 FROM sources WHERE readable = 1"))
    for pid, (sid, sha, engine, measures, base) in stored.items():
        assert (sid, sha, engine) == (rev.session_id, shas[pid], learning.engine_id())
        measures, base = json.loads(measures), json.loads(base)
        assert measures == learning.clean_measures(measures) and {"q50", "iso"} <= set(measures)
        assert base == learning.controls6(controls[pid])


def test_a_failed_creation_leaves_no_base_behind(tmp_path, monkeypatch):
    open_one(tmp_path, folder(tmp_path)).close()
    db = tmp_path / "db" / "s.sqlite"
    before = bases(db)

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(session.ReviewSession, "_refresh_group_sample", broken)
    with pytest.raises(sqlite3.OperationalError):
        open_one(tmp_path, folder(tmp_path, "outra"))
    assert bases(db) == before


def test_redoing_the_automatic_edit_renews_the_base_of_the_photos_it_measures(tmp_path):
    rev = open_one(tmp_path, folder(tmp_path))
    wanted = bases(rev.db_path)
    first = ids(rev)[0]
    rev.apply_individual_controls(first, {"exposure_ev": 0.4})
    with rev._conn:
        rev._conn.execute("UPDATE learning_bases SET engine = 'velho', base_json = '{}'")
    rev.redo_automatic()
    assert bases(rev.db_path) == wanted  # the touched one is measured with its group too


def test_redo_does_not_keep_a_base_for_a_photo_it_could_not_read(tmp_path):
    source = folder(tmp_path)
    rev = open_one(tmp_path, source)
    name = rev.get_state()["photos"][0]["rel_path"]
    (source / name).write_bytes(b"changed on disk")
    with rev._conn:
        rev._conn.execute("DELETE FROM learning_bases")
    rev.redo_automatic()
    assert len(bases(rev.db_path)) == 2


# ------------------------------------------------------ examples read from the database


def open_photos(tmp_path, count=12, name="fotos", db=None):
    return open_one(tmp_path, folder(tmp_path, name, count=count), db=db)


def revise(rev, pid, author, **changes):
    """A revision by `author`, made the current one; returns its id."""
    controls = {**current_controls(rev)[pid], **changes}
    with rev._conn:
        number = rev._insert_revision(pid, controls, author)
        rev._conn.execute("UPDATE sources SET current_revision_id = ? WHERE id = ?", (number, pid))
    return number


def record_of(rev, engine=None):
    found = learnstore.load_records(rev._conn, engine or learning.engine_id())
    return {r.source: r for r in found}


def revision_of(rev, pid):
    return {p["id"]: p["recipe_revision_id"] for p in rev.get_state()["photos"]}[pid]


def deliver(rev, pid, state="exportada"):
    job = rev.export_create_job("C:/entrega", "alta", "sRGB", None, None)
    item = rev.export_ensure_item(job, pid, revision_of(rev, pid), "k" + pid, pid + ".jpg")
    rev.export_update_item(item["id"], state, size=1, sha256="0" * 64)


@pytest.mark.parametrize(
    ("author", "origin"),
    [
        ("individual", "individual"),
        ("individual-auto", "individual"),
        ("grupo", "copia"),
        ("grupo-adaptado", "copia"),
        ("selecao", "copia"),
        ("correcao-aviso", "correcao"),
        ("restaurada", "restaurada"),
    ],
)
def test_the_author_of_the_current_revision_says_where_the_decision_came_from(
    tmp_path, author, origin
):
    rev = open_photos(tmp_path, 3)
    pid = ids(rev)[0]
    base = current_controls(rev)[pid]
    revise(rev, pid, author, exposure_ev=0.5)
    record = record_of(rev)[pid]
    assert (record.origin, record.applied) == (origin, None)
    assert record.base == learning.controls6(base)
    assert record.final == {**record.base, "exposure_ev": 0.5}


def test_the_record_carries_the_session_and_the_photo_it_came_from(tmp_path):
    rev = open_photos(tmp_path, 3)
    pid = ids(rev)[1]
    rev.apply_individual_controls(pid, {"exposure_ev": 0.5})
    record = record_of(rev)[pid]
    row = query(
        rev.db_path, f"SELECT sha256, group_id, camera, capture FROM sources WHERE id = '{pid}'"
    )[0]
    created = query(rev.db_path, "SELECT created_at FROM sessions")[0][0]
    assert (record.session, record.order) == (rev.session_id, created)
    assert (record.sha, record.group, record.camera) == row[:3]
    assert record.capture == session._capture_epoch(row[3]) is not None
    assert record.measures == learning.clean_measures(record.measures) != {}


def test_a_photo_she_never_touched_teaches_only_if_seen_or_delivered(tmp_path):
    rev = open_photos(tmp_path, 5)
    seen, delivered, _, not_verified, stale = ids(rev)
    rev.mark_seen(seen, revision_of(rev, seen))
    deliver(rev, delivered)
    deliver(rev, not_verified, state="falhou")
    rev.mark_seen(stale, revision_of(rev, stale))
    revise(rev, stale, "automática", exposure_ev=0.4)  # redone after she saw it
    found = record_of(rev)
    assert {pid: r.origin for pid, r in found.items()} == {seen: "vista", delivered: "entregue"}
    assert found[seen].applied is None


def test_seen_wins_over_delivered_and_the_delta_the_program_added_is_carried(tmp_path):
    rev = open_photos(tmp_path, 3)
    pid = ids(rev)[0]
    number = revise(rev, pid, "automática", exposure_ev=0.4)
    with rev._conn:
        learnstore.record_applied(
            rev._conn, number, pid, rev.session_id, {"exposure_ev": 0.4}, 1, "perfil"
        )
    deliver(rev, pid)
    rev.mark_seen(pid, number)
    record = record_of(rev)[pid]
    assert (record.origin, record.applied) == ("vista", {"exposure_ev": 0.4})


def test_a_crop_alone_keeps_the_origin_of_the_tone_it_was_cut_from(tmp_path):
    rev = open_photos(tmp_path, 4)
    mine, auto, seen_before, nothing = ids(rev)
    rev.apply_individual_controls(mine, {"exposure_ev": 0.5})
    number = revise(rev, auto, "automática", exposure_ev=0.3)
    with rev._conn:
        learnstore.record_applied(
            rev._conn, number, auto, rev.session_id, {"exposure_ev": 0.3}, 1, "perfil"
        )
    deliver(rev, auto)
    rev.mark_seen(seen_before, revision_of(rev, seen_before))
    crop = [0.1, 0.1, 0.9, 0.9]
    for pid in (mine, auto, seen_before, nothing):
        rev.set_geometry(pid, crop=crop, rotate_deg=0.0)
    found = record_of(rev)
    assert {pid: r.origin for pid, r in found.items()} == {
        mine: "individual",
        auto: "entregue",
        seen_before: "vista",
    }
    assert found[auto].applied == {"exposure_ev": 0.3}
    assert found[mine].final["exposure_ev"] == 0.5


def test_the_reference_of_a_copy_keeps_its_individual_weight(tmp_path):
    rev = open_photos(tmp_path, 3)
    ref, other = ids(rev)[:2]
    rev.apply_individual_controls(ref, {"exposure_ev": 0.5})
    revise(rev, ref, "grupo", exposure_ev=0.5)
    revise(rev, other, "grupo", exposure_ev=0.5)
    found = record_of(rev)
    assert (found[ref].origin, found[other].origin) == ("individual", "copia")


def test_undone_work_teaches_nothing(tmp_path):
    rev = open_photos(tmp_path, 3)
    pid = ids(rev)[0]
    rev.apply_individual_controls(pid, {"exposure_ev": 0.5})
    rev.undo()
    assert pid not in record_of(rev)
    rev.mark_seen(pid, revision_of(rev, pid))
    assert record_of(rev)[pid].origin == "vista"


def test_models_black_and_white_and_left_out_photos_are_not_examples(tmp_path):
    rev = open_photos(tmp_path, 6)
    modeled, was_modeled, bw, left, cut_bw, kept = ids(rev)
    model = rev.list_presets()["modelos"][0]["id"]
    for pid in (modeled, was_modeled):
        rev.apply_preset_to_photo(model, pid)
    rev.apply_individual_controls(was_modeled, {"exposure_ev": 0.5})  # the model is in the past
    for pid in (bw, left, cut_bw, kept):
        rev.apply_individual_controls(pid, {"exposure_ev": 0.5})
    revise(rev, bw, "individual", bw=True)
    rev.set_left_out(left, True)
    revise(rev, cut_bw, "individual", bw=True)
    revise(rev, cut_bw, "geometria")
    assert set(record_of(rev)) == {kept}


def test_incomplete_sessions_unread_photos_other_engines_and_changed_files_are_skipped(tmp_path):
    rev = open_photos(tmp_path, 4)
    first, second, third, fourth = ids(rev)
    for pid in (first, second, third, fourth):
        rev.apply_individual_controls(pid, {"exposure_ev": 0.5})
    with rev._conn:
        rev._conn.execute("UPDATE sources SET sha256 = 'outro' WHERE id = ?", (first,))
        rev._conn.execute("UPDATE sources SET readable = 0 WHERE id = ?", (second,))
        rev._conn.execute(
            "UPDATE learning_bases SET engine = 'velho' WHERE source_id = ?", (third,)
        )
    assert set(record_of(rev)) == {fourth}
    with rev._conn:
        rev._conn.execute("UPDATE library SET incomplete = 1")
    assert record_of(rev) == {}
    assert learnstore.pending_sessions(rev._conn, learning.engine_id()) == []


def test_pending_sessions_are_those_with_a_readable_photo_without_a_current_base(tmp_path):
    first = open_photos(tmp_path, 3)
    second = open_photos(tmp_path, 3, name="outra")
    engine = learning.engine_id()
    assert learnstore.pending_sessions(first._conn, engine) == []
    with first._conn:
        first._conn.execute("DELETE FROM learning_bases WHERE source_id = ?", (ids(first)[0],))
    assert learnstore.pending_sessions(first._conn, engine) == [first.session_id]
    with first._conn:
        first._conn.execute(
            "UPDATE learning_bases SET sha256 = 'x' WHERE session_id = ?", (second.session_id,)
        )
    assert set(learnstore.pending_sessions(first._conn, engine)) == {
        first.session_id,
        second.session_id,
    }
    assert set(learnstore.pending_sessions(first._conn, "novo")) == {
        first.session_id,
        second.session_id,
    }


# ------------------------------------------------------------- training and profiles


def plant(db, sequence, first=0):
    """Write a synthetic photographer (tests/learning_sequences.py) straight into the tables."""
    engine = learning.engine_id()
    with closing(session._open_db(db)) as conn, conn:
        for number, (records, _) in enumerate(sequence, first):
            sid = records[0].session
            created = f"2026-01-01T{number // 3600:02d}:{number // 60 % 60:02d}:{number % 60:02d}"
            conn.execute(
                "INSERT INTO sessions (id, source_dir, sample_seed, active_seconds_json, "
                "created_at) VALUES (?, 'C:/x', 1, '{}', ?)",
                (sid, created),
            )
            for position, r in enumerate(records):
                plant_photo(conn, sid, position, r, engine)


def plant_photo(conn, sid, position, r, engine):
    pid = r.source
    conn.execute(
        "INSERT INTO sources (id, session_id, rel_path, sha256, kind, camera, capture, readable, "
        "group_id, position, alerts_json, detector_status) "
        "VALUES (?, ?, ?, ?, 'jpeg', ?, ?, 1, ?, ?, '[]', 'ok')",
        (pid, sid, f"{pid}.jpg", r.sha, r.camera, "", sid + r.group, position),
    )
    for number, author, controls in ((1, "automática", r.base), (2, "individual", r.final)):
        rev_id = conn.execute(
            "INSERT INTO recipe_revisions (session_id, source_id, revision_number, "
            "controls_json, author, created_at) VALUES (?, ?, ?, ?, ?, '2026-01-01')",
            (sid, pid, number, json.dumps(controls), author),
        ).lastrowid
    conn.execute("UPDATE sources SET current_revision_id = ? WHERE id = ?", (rev_id, pid))
    learnstore.save_base(conn, pid, sid, r.sha, engine, learning.clean_measures(r.measures), r.base)


def connector(db):
    return lambda: sqlite3.connect(db)


def profiles(db):
    return query(db, "SELECT version, state FROM learning_profiles ORDER BY version")


@pytest.fixture
def styled(tmp_path):
    db = tmp_path / "db" / "s.sqlite"
    plant(db, learning_sequences.sequence("style", 1, sessions=10))
    return db


def verdict(monkeypatch, decision):
    """Make the core decide `decision`: this file tests what the store does with it."""
    monkeypatch.setattr(learning, "decide", lambda metrics: decision)


def rename_sessions(sequence, tag):
    return [
        (
            [
                dataclasses.replace(
                    r, session=tag + r.session, source=tag + r.source, sha=tag + r.sha
                )
                for r in records
            ],
            names,
        )
        for records, names in sequence
    ]


def new_data(db, number):
    """One more session of the same photographer."""
    more = rename_sessions(learning_sequences.sequence("style", number, sessions=1), f"n{number}")
    plant(db, more, first=100 + number)


def test_training_on_a_clear_style_promotes_a_profile_that_can_be_loaded(styled):
    with closing(sqlite3.connect(styled)) as conn:
        assert learnstore.active_profile(conn, learning.engine_id()) is None
        assert learnstore.summary(conn) == {
            "ensaios": 0,
            "usando": False,
            "antes": None,
            "agora": None,
            "ilegivel": False,
        }
    result = learnstore.train(connector(styled))
    assert (result["treinado"], result["decisao"], result["versao"]) == (True, "promover", 1)
    assert profiles(styled) == [(1, "ativo")]
    with closing(sqlite3.connect(styled)) as conn:
        version, model = learnstore.active_profile(conn, learning.engine_id())
        records = learnstore.load_records(conn, learning.engine_id())
        found = learnstore.summary(conn)
    assert version == 1
    assert model.predict([r.measures for r in records], [r.camera for r in records]).any()
    assert found["ensaios"] == 10 and found["usando"] is True
    assert isinstance(found["antes"], float) and isinstance(found["agora"], float)
    metrics = json.loads(query(styled, "SELECT metrics_json FROM learning_profiles")[0][0])
    assert metrics["metricas"]["ensaios"] == 8 and metrics["decisao"] == "promover"
    cutoff = query(styled, "SELECT cutoff FROM learning_profiles")[0][0]
    assert cutoff == query(styled, "SELECT MAX(created_at) FROM sessions")[0][0]


def test_nothing_new_is_not_trained_again_and_a_change_is(styled):
    learnstore.train(connector(styled))
    again = learnstore.train(connector(styled))
    assert again == {"treinado": False, "decisao": None, "versao": 1, "metricas": None}
    assert len(profiles(styled)) == 1
    with closing(sqlite3.connect(styled)) as conn, conn:
        conn.execute(
            "UPDATE recipe_revisions SET controls_json = ? WHERE id = 2",
            (json.dumps({"exposure_ev": -0.5}),),
        )
    assert learnstore.train(connector(styled))["treinado"] is True
    assert len(profiles(styled)) == 2


def test_an_empty_database_is_not_trained(tmp_path):
    db = open_one(tmp_path, folder(tmp_path)).db_path
    result = learnstore.train(connector(db))
    assert result["treinado"] is False and profiles(db) == []


def test_promoting_keeps_one_active_and_the_previous_one(styled, monkeypatch):
    verdict(monkeypatch, "promover")
    for number in range(4):
        new_data(styled, number + 2) if number else None
        learnstore.train(connector(styled))
    assert [s for _, s in profiles(styled)] == ["retirado", "retirado", "anterior", "ativo"]


def test_a_rejected_candidate_keeps_its_numbers_and_leaves_the_active_one(styled, monkeypatch):
    verdict(monkeypatch, "promover")
    learnstore.train(connector(styled))
    verdict(monkeypatch, "manter")
    new_data(styled, 2)
    result = learnstore.train(connector(styled))
    assert (result["decisao"], result["versao"]) == ("manter", 1)
    assert profiles(styled) == [(1, "ativo"), (2, "reprovado")]
    row = query(styled, "SELECT metrics_json, model_json FROM learning_profiles WHERE version = 2")
    assert json.loads(row[0][0])["metricas"]["ensaios"] > 0


def test_a_failing_active_profile_gives_way_to_the_previous_one(styled, monkeypatch):
    verdict(monkeypatch, "promover")
    learnstore.train(connector(styled))
    new_data(styled, 2)
    learnstore.train(connector(styled))
    verdict(monkeypatch, "voltar")
    new_data(styled, 3)
    assert learnstore.train(connector(styled))["versao"] == 1
    assert profiles(styled) == [(1, "ativo"), (2, "retirado"), (3, "reprovado")]
    new_data(styled, 4)
    assert learnstore.train(connector(styled))["versao"] is None  # nothing before the first one
    assert [s for _, s in profiles(styled)] == ["retirado", "retirado", "reprovado", "reprovado"]


@pytest.mark.parametrize(
    "damage",
    [
        "UPDATE learning_profiles SET model_json = '{'",
        "UPDATE learning_profiles SET model_json = '[]'",
        "UPDATE learning_profiles SET model_json = x'ff00'",
        "UPDATE learning_profiles SET format = 99",
        "UPDATE learning_profiles SET engine = 'outro'",
    ],
)
def test_a_damaged_or_foreign_profile_is_no_profile(styled, damage):
    learnstore.train(connector(styled))
    with closing(sqlite3.connect(styled)) as conn, conn:
        conn.execute(damage)
        assert learnstore.active_profile(conn, learning.engine_id()) is None
        assert learnstore.summary(conn)["usando"] is False
    new_data(styled, 2)
    assert learnstore.train(connector(styled))["treinado"] is True  # it recovers


@pytest.mark.parametrize("stop_at", [1, 3, 6])
def test_a_cancelled_training_writes_nothing(styled, stop_at):
    calls = []

    def cancel():
        calls.append(1)
        return len(calls) >= stop_at

    with pytest.raises(learning.Cancelled):
        learnstore.train(connector(styled), cancel)
    assert profiles(styled) == []


def test_the_database_is_free_while_the_numbers_are_computed(styled, monkeypatch):
    seen = []

    def free(*args, **kwargs):
        with closing(sqlite3.connect(styled, timeout=0)) as other:
            other.execute("BEGIN EXCLUSIVE")
            other.rollback()
        seen.append(1)

    for name in ("examples", "evaluate", "fit"):
        real = getattr(learning, name)

        def watched(*args, _real=real, **kwargs):
            free()
            return _real(*args, **kwargs)

        monkeypatch.setattr(learning, name, watched)
    monkeypatch.setattr(learning, "CANDIDATES", [("camadas", learning.fit)])
    learnstore.train(connector(styled))
    assert len(seen) >= 3 and profiles(styled) == [(1, "ativo")]


def test_a_profile_promoted_meanwhile_by_another_training_is_not_overwritten(styled, monkeypatch):
    real = learning.evaluate

    def meanwhile(*args, **kwargs):
        monkeypatch.setattr(learning, "evaluate", real)
        learnstore.train(connector(styled))
        return real(*args, **kwargs)

    monkeypatch.setattr(learning, "evaluate", meanwhile)
    result = learnstore.train(connector(styled))
    assert result["treinado"] is False and profiles(styled) == [(1, "ativo")]


def test_a_photographer_without_a_pattern_gets_no_active_profile(tmp_path):
    db = tmp_path / "db" / "s.sqlite"
    plant(db, learning_sequences.sequence("none", 1, sessions=10))
    assert learnstore.train(connector(db))["versao"] is None
    assert [s for _, s in profiles(db)] == ["reprovado"]


# -------------------------------------------------------------------------- privacy


def test_nothing_learned_holds_a_name_a_path_or_camera_text(tmp_path, styled):
    source = folder(tmp_path, "Casamento_Joana", count=3)
    for path in sorted(source.iterdir()):
        path.rename(path.with_name("Retrato_da_Noiva_" + path.name))
    rev = open_one(tmp_path, source, db=styled)
    pid = ids(rev)[0]
    rev.apply_individual_controls(pid, {"exposure_ev": 0.5})
    rev.mark_seen(pid, revision_of(rev, pid))
    assert learnstore.train(connector(styled))["treinado"] is True
    held = ""
    for table in TABLES:
        held += repr(query(styled, f"SELECT * FROM {table}"))
    needles = ("Casamento", "Joana", "Retrato", "Noiva", ".jpg", str(tmp_path), "NIKON", "D750")
    for needle in (*needles, "camera-a", "2026:07:01"):
        assert needle not in held, needle


def test_the_copy_of_the_decisions_and_the_diagnostic_carry_nothing_learned(tmp_path, styled):
    learnstore.train(connector(styled))
    rev = open_one(tmp_path, folder(tmp_path), db=styled)
    rev.mark_seen(ids(rev)[0], revision_of(rev, ids(rev)[0]))
    dest = tmp_path / "copias"
    dest.mkdir()
    texts = [archive.export_archive(rev, dest).read_text(encoding="utf-8")]
    package = diagnostics.build_package(
        db_path=styled, cache_dir=tmp_path / "cache", log_dir=None, out_dir=tmp_path / "diag"
    )
    with zipfile.ZipFile(package) as bundle:
        texts += [bundle.read(n).decode("utf-8") for n in bundle.namelist()]
    engine = learning.engine_id()
    for text in texts:
        for needle in ("learning_", "photo_views", "regressao", "habito", "q50", engine):
            assert needle not in text, needle


def test_a_restore_that_drops_photos_leaves_nothing_learned_pointing_at_them(tmp_path):
    rev = open_photos(tmp_path, 3)
    first, second, gone = ids(rev)
    for pid in (first, second, gone):
        rev.mark_seen(pid, revision_of(rev, pid))
    kept = {pid: current_controls(rev)[pid] for pid in (first, second)}
    spec = {
        "groups": [{"label": "g", "reference": first, "members": [first, second]}],
        "photos": {
            pid: {
                "controls": controls,
                "revision": 1,
                "exception": False,
                "reason": None,
                "approval": None,
            }
            for pid, controls in kept.items()
        },
    }
    rev.restore_overlay(spec)
    for table in learnstore.PHOTO_TABLES:
        left = query(
            rev.db_path,
            f"SELECT COUNT(*) FROM {table} WHERE source_id NOT IN "
            "(SELECT id FROM sources WHERE readable = 1)",
        )
        assert left == [(0,)], table
    assert learnstore.pending_sessions(rev._conn, learning.engine_id()) == [rev.session_id]
    assert record_of(rev) == {}  # until the background reading measures them again


# F09-REPARO2-BEGIN: the target never depends on today's engine, and the profile on disk


def test_a_new_engine_never_invents_a_habit(tmp_path):
    rev = open_photos(tmp_path, 3)
    pid = ids(rev)[0]
    rev.apply_individual_controls(pid, {"exposure_ev": 0.5})
    before = record_of(rev)[pid]
    change = before.final["exposure_ev"] - before.base["exposure_ev"]
    base = {**before.base, "exposure_ev": before.base["exposure_ev"] - 0.3}
    with rev._conn:  # read again by a newer engine, whose proposal is darker
        rev._conn.execute(
            "UPDATE learning_bases SET base_json = ? WHERE source_id = ?", (json.dumps(base), pid)
        )
    after = record_of(rev)[pid]
    assert after.final["exposure_ev"] - after.base["exposure_ev"] == pytest.approx(change)


def test_the_target_is_over_the_automatic_edit_she_was_shown(tmp_path):
    rev = open_photos(tmp_path, 3)
    pid = ids(rev)[0]
    pure = current_controls(rev)[pid]["exposure_ev"]
    number = revise(rev, pid, "automática", exposure_ev=pure + 0.3)
    with rev._conn:
        learnstore.record_applied(
            rev._conn, number, pid, rev.session_id, {"exposure_ev": 0.3}, 1, "perfil"
        )
    revise(rev, pid, "individual", exposure_ev=pure + 0.4)
    record = record_of(rev)[pid]
    assert record.final["exposure_ev"] - record.base["exposure_ev"] == pytest.approx(0.4)
    assert record.applied == {"exposure_ev": 0.3}


def test_a_decision_without_the_automatic_edit_shown_is_left_out(tmp_path):
    rev = open_photos(tmp_path, 3)
    pid = ids(rev)[0]
    rev.apply_individual_controls(pid, {"exposure_ev": 0.5})
    with rev._conn:
        rev._conn.execute(
            "UPDATE recipe_revisions SET author = 'geometria' "
            "WHERE source_id = ? AND author = 'automática'",
            (pid,),
        )
    assert pid not in record_of(rev)


def test_a_change_of_detail_alone_is_not_a_decision_about_tone(tmp_path):
    rev = open_photos(tmp_path, 3)
    pid = ids(rev)[0]
    rev.apply_individual_controls(pid, {"sharpen": 0.9})
    assert record_of(rev)[pid].origin == "vista"


def test_a_photo_marked_with_a_model_teaches_nothing(tmp_path):
    rev = open_photos(tmp_path, 3)
    pid, other = ids(rev)[:2]
    for photo in (pid, other):
        rev.apply_individual_controls(photo, {"exposure_ev": 0.5})
    number = revision_of(rev, pid)
    with rev._conn:  # the mark alone, no revision written by a model
        rev._conn.execute(
            "INSERT INTO preset_applications (source_id, session_id, preset_id, "
            "preset_revision, intensity, base_revision_id, result_revision_id, updated_at) "
            "VALUES (?, ?, 'x', 1, 100, ?, ?, '2026-01-01')",
            (pid, rev.session_id, number, number),
        )
    assert set(record_of(rev)) == {other}


def test_an_unreadable_profile_is_logged_and_told(styled, monkeypatch):
    learnstore.train(connector(styled))
    logged = []
    monkeypatch.setattr(learnstore.applog, "log_event", lambda name, **kw: logged.append(kw))
    with closing(sqlite3.connect(styled)) as conn, conn:
        conn.execute("UPDATE learning_profiles SET model_json = '{'")
        assert learnstore.summary(conn)["ilegivel"] is True
    assert logged and set(logged[0]) == {"erro"}
    assert web.learning_text(3, False, unreadable=True) != web.learning_text(3, False)
    assert web.learning_status(styled)["texto"] == web.learning_text(10, False, unreadable=True)


def test_a_candidate_never_replaces_the_active_profile_without_facing_it(styled, monkeypatch):
    verdict(monkeypatch, "promover")
    learnstore.train(connector(styled))
    with closing(sqlite3.connect(styled)) as conn, conn:  # something changed, no new session
        conn.execute(
            "UPDATE recipe_revisions SET controls_json = ? WHERE id = 4",
            (json.dumps({"exposure_ev": -0.5}),),
        )
    result = learnstore.train(connector(styled))
    assert (result["decisao"], result["versao"]) == ("manter", 1)


def test_the_copies_of_one_action_carry_the_same_mark(tmp_path):
    rev = open_photos(tmp_path, 4)
    first, second = ids(rev)[:2]
    revise(rev, first, "grupo-adaptado", exposure_ev=0.4)
    revise(rev, second, "grupo-adaptado", exposure_ev=0.6)
    with rev._conn:
        rev._conn.execute(
            "UPDATE recipe_revisions SET created_at = '2026-05-05T10:00:00' "
            "WHERE author = 'grupo-adaptado'"
        )
    found = record_of(rev)
    assert found[first].operation == found[second].operation != ""


# F09-REPARO2-END
