"""F09: the learned style in use: new sessions, redo, the offer in the open session, routes.

Synthetic photos only. The "photographer" is a program that corrects every photo the same way
through the same autosave the screen uses.
"""

import itertools
import json
import shutil
import sqlite3
import threading
import time
import zipfile
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from test_library import NoFaces, ids
from test_web import FORBIDDEN_JARGON, call, make_photo

from fotolote import (
    archive,
    diagnostics,
    export,
    features,
    learning,
    learnstore,
    session,
    tone,
    web,
)

EXPOSURE, WARMTH = 0.35, 0.12
SESSIONS = 7
PHOTOS = 10


@pytest.fixture(autouse=True)
def _one_session_per_day(monkeypatch):
    """`created_at` has seconds only: tests make several sessions per second."""
    days = itertools.count()
    start = datetime(2026, 1, 1, 12, 0, 0)

    def now():
        return (start + timedelta(minutes=next(days))).isoformat() + "+00:00"

    monkeypatch.setattr(session, "_now_iso", now)


@pytest.fixture(autouse=True)
def _close_sessions(monkeypatch):
    opened = []
    real = session.create_session

    def create(*args, **kwargs):
        opened.append(real(*args, **kwargs))
        return opened[-1]

    monkeypatch.setattr(session, "create_session", create)
    yield
    for rev in opened:
        try:
            rev.close()
        except sqlite3.Error:
            pass


def shoot(root, number, count=PHOTOS):
    """One synthetic shoot: its own content, one minute between photos (no bursts)."""
    source = root / f"ensaio{number}"
    source.mkdir(parents=True)
    for i in range(count):
        shade = 92 + 4 * i + number % 5
        make_photo(
            source / f"f{i:02d}.jpg",
            "NIKON D750",
            f"2026:07:{1 + number % 27:02d} 10:{i:02d}:00",
            rgb=(shade, shade - 6 - number % 3, shade - 12),
        )
    return source


def open_shoot(db, root, number, count=PHOTOS, **kwargs):
    source = root / f"ensaio{number}"
    if not source.exists():
        source = shoot(root, number, count)
    return session.create_session(db, source, detector=NoFaces(), **kwargs)


def current(rev):
    return {
        p["id"]: json.loads(
            rev._conn.execute(
                "SELECT controls_json FROM recipe_revisions WHERE id = ?",
                (p["recipe_revision_id"],),
            ).fetchone()[0]
        )
        for p in rev.get_state()["photos"]
    }


def revision(rev, pid):
    return rev._conn.execute(
        "SELECT current_revision_id FROM sources WHERE id = ?", (pid,)
    ).fetchone()[0]


def correct(rev, photos=None):
    """She brightens and warms every photo (or `photos`) by the same amount."""
    for pid, controls in current(rev).items():
        if photos is not None and pid not in photos:
            continue
        rev.autosave_controls(
            pid,
            {
                "exposure_ev": round(controls["exposure_ev"] + EXPOSURE, 4),
                "temperature": round(controls["temperature"] + WARMTH, 4),
            },
        )


def connect(db):
    return lambda: session._open_db(db)


def train(db):
    return learnstore.train(connect(db))


def bases(rev):
    found = rev._conn.execute(
        "SELECT source_id, base_json FROM learning_bases WHERE session_id = ?", (rev.session_id,)
    ).fetchall()
    return {row[0]: json.loads(row[1]) for row in found}


def added(rev, key="exposure_ev"):
    """Mean of current minus pure automatic over the session."""
    now, pure = current(rev), bases(rev)
    return sum(now[pid][key] - pure[pid][key] for pid in now) / len(now)


@pytest.fixture(scope="module")
def taught_db(tmp_path_factory):
    """A database after SESSIONS shoots she corrected the same way, with a promoted profile."""
    root = tmp_path_factory.mktemp("ensinado")
    db = root / "db" / "s.sqlite"
    history = []
    start = datetime(2025, 1, 1)
    days = itertools.count()
    original = session._now_iso
    session._now_iso = lambda: (start + timedelta(days=next(days))).isoformat() + "+00:00"
    try:
        for number in range(SESSIONS):
            with open_shoot(db, root, number) as rev:
                history.append(round(added(rev), 3))
                correct(rev)
            train(db)
    finally:
        session._now_iso = original
    print("exposure added at opening, by session:", history)
    return db, history


@pytest.fixture
def taught(taught_db, tmp_path):
    db = tmp_path / "db" / "s.sqlite"
    db.parent.mkdir()
    shutil.copy(taught_db[0], db)
    return db


# ------------------------------------------------------------------ new sessions


def test_correcting_the_same_way_makes_the_next_first_edit_move_that_way(taught_db, tmp_path):
    history = taught_db[1]
    assert history[:3] == [0.0, 0.0, 0.0]  # no proof yet: the pure automatic
    assert history[-1] > 0.15, history
    db = tmp_path / "s.sqlite"
    shutil.copy(taught_db[0], db)
    with open_shoot(db, tmp_path, 20) as rev:
        print("next session: exposure", added(rev), "warmth", added(rev, "temperature"))
        assert 0.15 < added(rev) <= learning.LIMITS[0] + 0.05
        assert 0.04 < added(rev, "temperature") <= learning.LIMITS[5]
        deltas = learnstore.applied_for(rev._conn, rev.session_id)
        assert len(deltas) == PHOTOS
        now, pure = current(rev), bases(rev)
        for pid in ids(rev):
            delta = deltas[revision(rev, pid)]
            assert set(delta) == set(learning.CONTROLS)
            for key in learning.CONTROLS:  # base stays pure; applied is what was really added
                assert now[pid][key] - pure[pid][key] == pytest.approx(delta[key], abs=2e-4)
        kinds = rev._conn.execute(
            "SELECT DISTINCT kind, version FROM learning_applied WHERE session_id = ?",
            (rev.session_id,),
        ).fetchall()
        assert [k[0] for k in kinds] == ["perfil"]
        assert kinds[0][1] == learnstore.active_profile(rev._conn, learning.engine_id())[0]


def test_accepting_everything_for_several_sessions_does_not_grow(taught, tmp_path):
    seen = []
    for number in range(30, 36):
        with open_shoot(taught, tmp_path, number) as rev:
            seen.append(added(rev))
            for pid in ids(rev):
                rev.mark_seen(pid, revision(rev, pid))
        train(taught)
    print("accepting all, exposure added:", [round(v, 3) for v in seen])
    assert max(seen) <= seen[0] + 0.02, seen


def test_correcting_and_undoing_teaches_nothing(tmp_path):
    db = tmp_path / "db" / "s.sqlite"
    for number in range(SESSIONS):
        with open_shoot(db, tmp_path, number) as rev:
            assert added(rev) == 0
            for pid in ids(rev):
                correct(rev, {pid})
                rev.undo()
        train(db)
    with closing(connect(db)()) as conn:
        assert learnstore.load_records(conn, learning.engine_id()) == []
        assert learnstore.active_profile(conn, learning.engine_id()) is None


def test_learn_false_keeps_the_pure_automatic(taught, tmp_path):
    with open_shoot(taught, tmp_path, 20, learn=False) as rev:
        assert added(rev) == 0
        assert learnstore.applied_for(rev._conn, rev.session_id) == {}


def test_the_restore_of_a_copy_never_personalizes(taught, tmp_path):
    server = web.create_server(taught, tmp_path / "cache", detector=NoFaces())
    try:
        rev = server.create_hidden_session(shoot(tmp_path, 20), incomplete=True)
        assert added(rev) == 0
        assert learnstore.applied_for(rev._conn, rev.session_id) == {}
    finally:
        server.server_close()


@pytest.mark.parametrize(
    "damage", ["model_json = '{}'", "model_json = 'x'", "format = 99", "engine = 'outro'"]
)
def test_a_damaged_profile_means_the_pure_automatic(taught, tmp_path, damage):
    with closing(sqlite3.connect(taught)) as conn, conn:
        conn.execute(f"UPDATE learning_profiles SET {damage} WHERE state = 'ativo'")
    with open_shoot(taught, tmp_path, 20) as rev:
        assert added(rev) == 0
        assert rev.redo_automatic()["mudadas"] == 0


def test_a_failure_while_applying_never_stops_the_opening(taught, tmp_path, monkeypatch):
    logged = []
    monkeypatch.setattr(session.applog, "log_event", lambda name, **kw: logged.append((name, kw)))

    def boom(*args, **kwargs):
        raise RuntimeError("C:/segredo/foto.jpg")

    monkeypatch.setattr(learning, "personalize", boom)
    with open_shoot(taught, tmp_path, 20) as rev:
        assert added(rev) == 0
        assert len(ids(rev)) == PHOTOS
    assert logged == [("aprendizado_falhou", {"erro": "RuntimeError"})]


def test_opening_never_creates_a_database_to_look_for_a_profile(tmp_path):
    assert session._learned_model(tmp_path / "nada" / "s.sqlite") is None
    assert not (tmp_path / "nada").exists()


# ------------------------------------------------------------------ redo


def test_redo_uses_the_profile_in_one_undo_step_and_leaves_her_photos(taught, tmp_path):
    with open_shoot(taught, tmp_path, 20, learn=False) as rev:
        mine, approved, *rest = ids(rev)
        correct(rev, {mine})
        rev.set_approval(approved, "approved")
        before = current(rev)
        result = rev.redo_automatic()
        after = current(rev)
        assert result["mudadas"] == len(rest)
        assert after[mine] == before[mine]
        assert after[approved] == before[approved]
        assert all(after[p]["exposure_ev"] > before[p]["exposure_ev"] + 0.1 for p in rest)
        assert set(learnstore.applied_for(rev._conn, rev.session_id)) == {
            revision(rev, p) for p in rest
        }
        assert rev.redo_automatic()["mudadas"] == 0  # compared with what is on the photo
        rev.undo()
        assert current(rev) == before


# ------------------------------------------------------------------ the open session


def offered(tmp_path, count=PHOTOS):
    """A first session with four corrections, two opened photos and one approved."""
    db = tmp_path / "db" / "s.sqlite"
    rev = open_shoot(db, tmp_path, 1, count)
    photos = ids(rev)
    correct(rev, set(photos[:5]))
    return rev, photos


def test_the_offer_touches_only_photos_she_neither_opened_nor_decided(tmp_path):
    rev, photos = offered(tmp_path)
    opened, approved, left, *rest = photos[5:]
    rev.mark_seen(opened, revision(rev, opened))
    rev.set_approval(approved, "approved")
    rev.set_left_out(left, True)
    before = current(rev)
    status = rev.adaptation_status()
    assert status["disponivel"] is True
    assert status["correcoes"] == 5
    preview = rev.adaptation_preview()
    assert preview["fotos"] == len(rest) == 2
    assert [e["id"] for e in preview["exemplos"]] == rest
    assert current(rev) == before  # nothing changes without the apply
    result = rev.adaptation_apply(preview["plano"])
    after = current(rev)
    assert result["mudadas"] == 2
    assert {p for p in photos if after[p] != before[p]} == set(rest)
    for pid in rest:
        assert after[pid]["exposure_ev"] > before[pid]["exposure_ev"] + 0.1
        assert after[pid] == preview["exemplos"][rest.index(pid)]["controls"]
    kinds = rev._conn.execute(
        "SELECT a.kind, r.author FROM learning_applied a "
        "JOIN recipe_revisions r ON r.id = a.revision_id WHERE a.session_id = ?",
        (rev.session_id,),
    ).fetchall()
    assert [tuple(k) for k in kinds] == [("ensaio", "automática")] * 2
    assert rev.adaptation_status()["disponivel"] is False  # offering again would add nothing
    assert rev.adaptation_preview()["fotos"] == 0
    rev.undo()
    assert current(rev) == before


def test_the_offer_needs_four_decisions(tmp_path):
    db = tmp_path / "db" / "s.sqlite"
    rev = open_shoot(db, tmp_path, 1)
    correct(rev, set(ids(rev)[:3]))
    status = rev.adaptation_status()
    assert (status["disponivel"], status["correcoes"]) == (False, 3)


def test_more_corrections_after_an_adaptation_do_not_add_up(tmp_path):
    rev, photos = offered(tmp_path, 12)
    rev.adaptation_apply(rev.adaptation_preview()["plano"])
    first = current(rev)
    correct_again = photos[5:7]  # she is happy with them: opens and keeps
    for pid in correct_again:
        rev.mark_seen(pid, revision(rev, pid))
    rev.apply_individual_controls(photos[0], {"exposure_ev": first[photos[0]]["exposure_ev"]})
    preview = rev.adaptation_preview()
    if preview["fotos"]:
        rev.adaptation_apply(preview["plano"])
    for pid in photos[7:]:
        assert current(rev)[pid]["exposure_ev"] == pytest.approx(
            first[pid]["exposure_ev"], abs=0.05
        )


def test_an_old_plan_is_refused(tmp_path):
    rev, photos = offered(tmp_path)
    with pytest.raises(session.RevisionConflict):
        rev.adaptation_apply("inventado")
    token = rev.adaptation_preview()["plano"]
    rev.mark_seen(photos[-1], revision(rev, photos[-1]))  # she opened one meanwhile
    before = current(rev)
    with pytest.raises(session.RevisionConflict):
        rev.adaptation_apply(token)
    assert current(rev) == before
    token = rev.adaptation_preview()["plano"]
    rev.adaptation_apply(token)
    with pytest.raises(session.RevisionConflict):
        rev.adaptation_apply(token)


def test_marking_as_seen_keeps_the_built_state(tmp_path, monkeypatch):
    rev, photos = offered(tmp_path)
    rev.get_state()
    built = []
    real = rev._build_state
    monkeypatch.setattr(rev, "_build_state", lambda: built.append(1) or real())
    rev.mark_seen(photos[-1], revision(rev, photos[-1]))
    rev.get_state()
    assert built == []


# ------------------------------------------------------------------ routes


@pytest.fixture
def serving():
    running = []

    def start(db, cache):
        server = web.create_server(db, cache, detector=NoFaces())
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        running.append((server, thread))
        return server

    yield start
    for server, thread in running:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def plain(body):
    for word in FORBIDDEN_JARGON:
        assert word.lower() not in body.lower().split(), word


def test_without_a_database_the_learning_route_is_zeros_and_creates_nothing(tmp_path, serving):
    db = tmp_path / "db" / "s.sqlite"
    server = serving(db, tmp_path / "cache")
    code, body = call(server, "/api/learning")
    assert code == 200
    assert (body["ensaios"], body["usando"]) == (0, False)
    assert set(body) == {"ensaios", "usando", "texto", "correcoes"}
    assert "Ainda não dá para saber" in body["correcoes"]
    assert not db.exists()


def test_the_learning_route_says_what_was_learned(taught, tmp_path, serving):
    server = serving(taught, tmp_path / "cache")
    code, body = call(server, "/api/learning")
    assert code == 200
    assert body["usando"] is True
    assert body["ensaios"] >= 4
    assert str(body["ensaios"]) in body["texto"]
    plain(body["texto"] + " " + body["correcoes"])
    assert "melhor" not in (body["texto"] + body["correcoes"]).lower()


@pytest.mark.parametrize(
    ("before", "after", "words"),
    [
        (80.0, 40.0, "corrigido menos"),
        (40.0, 80.0, "corrigido mais"),
        (50.0, 50.5, "mesma quantidade"),
        (None, None, "Ainda não dá para saber"),
    ],
)
def test_the_sentence_about_corrections(before, after, words):
    assert words in web.learning_corrections_text(before, after)


def test_opening_a_new_folder_trains_first_and_uses_it(taught_db, tmp_path, serving):
    db = tmp_path / "s.sqlite"
    shutil.copy(taught_db[0], db)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("DELETE FROM learning_profiles")
    server = serving(db, tmp_path / "cache")
    code, state = call(
        server,
        "/api/sessions",
        "POST",
        {"source_dir": str(shoot(tmp_path, 20)), "esperar": True},
    )
    assert code == 201
    rev = server.loaded_session(state["session_id"])
    assert added(rev) > 0.15


def test_the_seen_and_offer_routes(tmp_path, serving):
    db = tmp_path / "db" / "s.sqlite"
    server = serving(db, tmp_path / "cache")
    code, state = call(
        server, "/api/sessions", "POST", {"source_dir": str(shoot(tmp_path, 1)), "esperar": True}
    )
    assert code == 201
    sid = state["session_id"]
    rev = server.loaded_session(sid)
    photos = ids(rev)
    base = f"/api/sessions/{sid}"
    saved = rev.saved_info()
    seen = f"{base}/photos/{photos[-1]}/seen"
    assert call(server, seen, "POST", {"revision": revision(rev, photos[-1])}) == (
        200,
        {"ok": True},
    )
    assert rev.saved_info() == saved
    assert call(server, seen, "POST", {"revision": 999999})[0] == 409
    assert call(server, f"{base}/photos/nada/seen", "POST", {"revision": 1})[0] == 404
    assert call(server, "/api/sessions/s_nada/learning/offer")[0] == 404
    code, offer = call(server, f"{base}/learning/offer")
    assert (code, offer) == (200, {"disponivel": False, "correcoes": 0, "texto": ""})
    correct(rev, set(photos[:5]))
    code, offer = call(server, f"{base}/learning/offer")
    assert offer["disponivel"] is True
    plain(offer["texto"])
    code, preview = call(server, f"{base}/learning/offer/preview", "POST", {})
    assert code == 200
    assert set(preview) == {"plano", "fotos", "texto", "exemplos"}
    assert preview["fotos"] == 4
    assert len(preview["exemplos"]) == 4
    assert call(server, f"{base}/learning/offer/apply", "POST", {"plano": "x"})[0] == 409
    assert call(server, f"{base}/learning/offer/apply", "POST", {})[0] == 400
    code, done = call(server, f"{base}/learning/offer/apply", "POST", {"plano": preview["plano"]})
    assert code == 200
    assert done["mudadas"] == 4
    assert done["state"]["session_id"] == sid
    plain(done["texto"])


def test_a_failed_write_of_the_offer_is_told_as_not_saved(tmp_path, serving, monkeypatch):
    db = tmp_path / "db" / "s.sqlite"
    server = serving(db, tmp_path / "cache")
    _, state = call(
        server, "/api/sessions", "POST", {"source_dir": str(shoot(tmp_path, 1)), "esperar": True}
    )
    rev = server.loaded_session(state["session_id"])
    correct(rev, set(ids(rev)[:5]))
    base = f"/api/sessions/{rev.session_id}/learning/offer"
    _, preview = call(server, f"{base}/preview", "POST", {})

    def locked(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    real = learnstore.record_applied
    monkeypatch.setattr(learnstore, "record_applied", locked)
    code, body = call(server, f"{base}/apply", "POST", {"plano": preview["plano"]})
    assert (code, body["nao_salvo"]) == (503, True)
    monkeypatch.setattr(learnstore, "record_applied", real)
    code, body = call(server, f"{base}/apply", "POST", {"plano": preview["plano"]})
    assert (code, body["mudadas"]) == (200, 5)  # "Tentar novamente" uses the same plan


def test_a_finished_recording_asks_for_training(tmp_path, serving, monkeypatch):
    db = tmp_path / "db" / "s.sqlite"
    server = serving(db, tmp_path / "cache")
    asked, real = [], server.learner.request
    monkeypatch.setattr(server.learner, "request", lambda: (asked.append(1), real())[1])
    _, state = call(
        server, "/api/sessions", "POST", {"source_dir": str(shoot(tmp_path, 1)), "esperar": True}
    )
    asked.clear()
    out = tmp_path / "saida"
    out.mkdir()
    sid = state["session_id"]
    code, body = call(
        server,
        f"/api/sessions/{sid}/export",
        "POST",
        {"destino": str(out), "perfil": "pen_drive", "impressao": False},
    )
    assert code in (200, 202), body
    deadline = time.monotonic() + 30
    while not asked and time.monotonic() < deadline:
        time.sleep(0.05)
    assert asked == [1]


# ------------------------------------------------------------------ diagnostics and copy


def test_the_diagnostic_has_only_numbers_about_learning(taught, tmp_path):
    package = diagnostics.build_package(
        db_path=taught, cache_dir=tmp_path / "cache", log_dir=None, out_dir=tmp_path / "diag"
    )
    with zipfile.ZipFile(package) as bundle:
        text = bundle.read("resumo.json").decode("utf-8")
        leia = bundle.read("LEIA.txt").decode("utf-8")
    block = json.loads(text)["aprendizado"]
    assert block["exemplos"] == SESSIONS * PHOTOS
    assert block["estados"]["ativo"] == 1
    assert block["versoes"] >= 1
    assert block["ultima_prova"]["ensaios"] >= 4
    assert "aprend" in leia.lower()
    for needle in ("learning_", "regressao", "habito", "q50", learning.engine_id(), "ensaio0"):
        assert needle not in text, needle
    with closing(sqlite3.connect(taught)) as conn:
        secrets = [r[0] for r in conn.execute("SELECT id FROM sources")]
        secrets += [r[0] for r in conn.execute("SELECT sha256 FROM sources")]
    assert not [s for s in secrets if s in text]


def test_the_copy_of_the_adjustments_carries_nothing_learned(taught, tmp_path):
    with open_shoot(taught, tmp_path, 20) as rev:
        dest = tmp_path / "copias"
        dest.mkdir()
        text = archive.export_archive(rev, dest).read_text(encoding="utf-8")
    for needle in ("learning_", "photo_views", 'perfil":', "regressao"):
        assert needle not in text, needle
    assert Path(dest).is_dir()


def test_a_recording_of_the_queue_asks_for_training_too(tmp_path, monkeypatch):
    calls, asked = [], []
    monkeypatch.setattr(export, "run_export_multi", lambda *a, **k: calls.append(1) or "feito")
    server = web.create_server(tmp_path / "s.sqlite", tmp_path / "cache", detector=NoFaces())
    try:
        monkeypatch.setattr(server.learner, "request", lambda: asked.append(1))
        assert server.queue._export_fn(None, []) == "feito"
        assert (calls, asked) == ([1], [1])
    finally:
        server.server_close()


def test_the_change_is_the_one_judged_against_the_highlight_reason_of_the_pure_proposal():
    """`_with_change` asks for that reason only when needed: same answer as always asking."""
    thumbs = learning._probe_thumbs()
    deltas = [
        [0.5, 0.0, 0.0, 0.2, 0.0, 0.1],
        [-0.3, 0.1, 0.0, 0.0, 0.0, 0.0],
        [0.75, 0, 0, 0.3, 0, 0],
    ]
    for thumb in thumbs:
        stats = {**features.frame_stats(thumb), "iso": 100, "time": 0.005, "aperture": 2.8}
        pure = tone.fit(thumb, tone.propose(stats), 100)
        controls = tone.normalize_controls(pure["controls"])
        for delta in deltas:
            review = tone.fit(thumb, {"controls": controls, "review": []}, 100)["review"]
            expected, added = learning.personalize(thumb, controls, delta, 100, review)
            assert session._with_change(thumb, controls, delta, 100) == (
                tone.normalize_controls(expected),
                added,
            )


# F09-REPARO-BEGIN: findings of the independent review of the session side


def test_the_offer_never_changes_a_photo_already_recorded(tmp_path):
    rev, photos = offered(tmp_path)
    export.run_export(rev, tmp_path / "saida")
    recorded = {
        row[0]
        for row in rev._conn.execute(
            "SELECT source_id FROM export_items WHERE state = 'exportada'"
        ).fetchall()
    }
    assert recorded == set(photos)
    assert rev.adaptation_status()["disponivel"] is False
    assert rev.adaptation_preview()["fotos"] == 0


def test_a_recording_after_the_preview_refuses_the_plan(tmp_path):
    rev, _ = offered(tmp_path)
    token = rev.adaptation_preview()["plano"]
    export.run_export(rev, tmp_path / "saida")
    before = current(rev)
    with pytest.raises(session.RevisionConflict):
        rev.adaptation_apply(token)
    assert current(rev) == before


def test_few_decisions_answer_without_loading_the_examples(tmp_path, monkeypatch):
    db = tmp_path / "db" / "s.sqlite"
    rev = open_shoot(db, tmp_path, 1)
    correct(rev, set(ids(rev)[:3]))

    def loaded(*args, **kwargs):
        raise AssertionError("examples were loaded")

    monkeypatch.setattr(learnstore, "load_records", loaded)
    status = rev.adaptation_status()
    assert (status["disponivel"], status["correcoes"]) == (False, 3)


def test_the_offer_reads_only_the_open_session(tmp_path):
    rev, _ = offered(tmp_path)
    seen = []
    rev._conn.set_trace_callback(seen.append)
    rev.adaptation_status()
    rev._conn.set_trace_callback(None)
    tables = ("photo_views", "learning_applied", "approvals", "preset_applications")
    tables += ("export_items", "recipe_revisions", "learning_bases")
    wide = [
        sql
        for sql in seen
        if sql.lstrip().upper().startswith("SELECT")
        and any(name in sql for name in tables)
        and rev.session_id not in sql
        and "source_id = s.id" not in sql  # correlated to the photos of the session
    ]
    assert wide == []


def test_a_copy_to_the_group_counts_as_one_correction(tmp_path):
    db = tmp_path / "db" / "s.sqlite"
    rev = open_shoot(db, tmp_path, 1)
    groups = {}
    for photo in rev.get_state()["photos"]:
        groups.setdefault(photo["group_id"], []).append(photo["id"])
    target, members = max(groups.items(), key=lambda g: len(g[1]))
    assert len(members) >= 8, groups
    rev.apply_group_controls(target, {"exposure_ev": 0.6, "temperature": 0.2})
    # one decision, however many photos it reached
    assert rev.adaptation_status()["correcoes"] == 1
    correct(rev, set(members[:4]))  # four of her own on top: four more
    assert rev.adaptation_status()["correcoes"] == 5


def test_the_offer_undone_is_not_what_she_corrected_over(tmp_path):
    rev, _ = offered(tmp_path)
    plan = rev.adaptation_preview()
    victim = plan["exemplos"][0]["id"]
    rev.adaptation_apply(plan["plano"])
    rev.undo()
    pure = current(rev)[victim]
    rev.autosave_controls(victim, {"exposure_ev": round(pure["exposure_ev"] + 0.2, 4)})
    records = learnstore.load_records(rev._conn, learning.engine_id(), rev.session_id)
    assert {r.source: r.applied for r in records}[victim] is None
    assert learnstore.baseline_for(rev._conn, rev.session_id)[victim] is None


def test_the_examples_are_read_one_session_at_a_time(tmp_path):
    db = tmp_path / "db" / "s.sqlite"
    for number in (1, 2, 3):
        rev = open_shoot(db, tmp_path, number, 4)
        correct(rev)
    engine = learning.engine_id()
    pauses = []
    found = learnstore.load_records(rev._conn, engine, pause=lambda: pauses.append(1))
    assert len(pauses) >= 2
    assert len(found) == 12
    assert [r.order for r in found] == sorted(r.order for r in found)


# F09-REPARO-END


# F09-REPARO2-BEGIN


def test_the_offer_never_changes_a_black_and_white_photo(tmp_path):
    rev, photos = offered(tmp_path)
    bw = photos[7]
    controls = {**current(rev)[bw], "bw": True}
    with rev._conn:  # written by the program, so only the black and white keeps it out
        number = rev._insert_revision(bw, controls, "automática")
        rev._conn.execute("UPDATE sources SET current_revision_id = ? WHERE id = ?", (number, bw))
    preview = rev.adaptation_preview()
    rev.adaptation_apply(preview["plano"])
    assert current(rev)[bw] == controls
    assert preview["fotos"] == 4


def test_the_opening_keeps_a_group_together(taught, tmp_path, monkeypatch):
    def uneven(self, measures, cameras):
        out = np.zeros((len(measures), 6))
        out[:, 0] = 0.1
        out[0, 0] = 0.6
        out[1, 0] = 0.0
        return out

    monkeypatch.setattr(learning.Model, "predict", uneven)
    with open_shoot(taught, tmp_path, 20) as rev:
        groups = {}
        for photo in rev.get_state()["photos"]:
            groups.setdefault(photo["group_id"], []).append(photo["id"])
        now, pure = current(rev), bases(rev)
        for members in groups.values():
            change = [now[p]["exposure_ev"] - pure[p]["exposure_ev"] for p in members]
            assert max(change) <= 0.1 + learning.GROUP_SPREAD + 1e-3


def test_one_action_over_several_groups_is_one_correction():
    records = [
        learning.Record(
            "s", "2026", f"p{i}", f"h{i}", f"g{i % 4}", "c", None, {},
            dict.fromkeys(learning.CONTROLS, 0.0),
            {**dict.fromkeys(learning.CONTROLS, 0.0), "exposure_ev": 0.4},
            None, "copia",
        )
        for i in range(12)
    ]  # fmt: skip
    assert session._decisions(records) == 1


# F09-REPARO2-END
