"""F09: the background reading of old sessions and the training (`fotolote.learner`)."""

import json
import shutil
import sqlite3
import threading
import time
from contextlib import closing

import pytest
from test_library import NoFaces, folder, ids, open_one, query

from fotolote import features, learner, learning, learnstore, session

BASES = "SELECT source_id, sha256, engine, measures_json, base_json FROM learning_bases ORDER BY 1"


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


@pytest.fixture
def workers():
    made = []

    def make(db):
        made.append(learner.Learner(db, detector=NoFaces()))
        return made[-1]

    yield make
    for worker in made:
        worker.shutdown()


def forget(db):
    """An old session: created before the program kept anything to learn from."""
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("DELETE FROM learning_bases")


def old_session(tmp_path, count=6, name="fotos", db=None):
    rev = open_one(tmp_path, folder(tmp_path, name, count=count), db=db)
    db = rev.db_path
    rev.close()
    created = query(db, BASES)
    forget(db)
    return db, created


def count_reads(monkeypatch):
    read = []
    real = features.linear_thumbnail

    def thumbnail(path, kind, size=256):
        read.append(1)
        return real(path, kind, size)

    monkeypatch.setattr(features, "linear_thumbnail", thumbnail)
    return read


def test_an_old_session_gets_the_same_base_the_creation_would_have_kept(tmp_path, workers):
    db, created = old_session(tmp_path)
    worker = workers(db)
    assert worker.wait(30) is True
    assert query(db, BASES) == created


def test_nothing_is_read_twice(tmp_path, workers, monkeypatch):
    db, _ = old_session(tmp_path)
    read = count_reads(monkeypatch)
    worker = workers(db)
    assert worker.wait(30)
    assert len(read) == 6
    assert worker.wait(30)
    assert len(read) == 6


def test_a_missing_folder_and_a_changed_file_are_skipped_without_looping(
    tmp_path, workers, monkeypatch
):
    db, _ = old_session(tmp_path, name="some")
    db, _ = old_session(tmp_path, name="muda", db=db)
    shutil.rmtree(tmp_path / "some")
    changed = min((tmp_path / "muda").iterdir())
    changed.write_bytes(changed.read_bytes() + b"x")
    read = count_reads(monkeypatch)
    worker = workers(db)
    assert worker.wait(30)
    assert len(read) == 5
    assert len(query(db, BASES)) == 5
    assert worker.wait(30)
    assert len(read) == 5


def test_cancelled_reading_is_resumed_where_it_stopped(tmp_path, workers, monkeypatch):
    db, _ = old_session(tmp_path, name="a", count=4)
    db, _ = old_session(tmp_path, name="b", count=4, db=db)
    forget(db)
    first = workers(db)
    real = session._automatic_proposals
    groups_done = []

    def stop_after_one(*args, **kwargs):
        groups_done.append(1)
        out = real(*args, **kwargs)
        first.cancel()
        return out

    monkeypatch.setattr(session, "_automatic_proposals", stop_after_one)
    first.request()
    assert first.join(30)
    done = len(query(db, BASES))
    assert 0 < done < 8
    monkeypatch.setattr(session, "_automatic_proposals", real)
    read = count_reads(monkeypatch)
    assert workers(db).wait(30)
    assert len(query(db, BASES)) == 8
    assert len(read) == 8 - done


def test_a_missing_database_is_not_created(tmp_path, workers):
    worker = workers(tmp_path / "nada" / "s.sqlite")
    assert worker.wait(5) is True
    assert not (tmp_path / "nada").exists()


def test_a_damaged_database_never_raises(tmp_path, workers):
    db = tmp_path / "s.sqlite"
    db.write_bytes(b"isto nao e um banco" * 100)
    assert workers(db).wait(5) is True


def test_training_runs_only_when_something_changed(tmp_path, workers, monkeypatch):
    rev = open_one(tmp_path, folder(tmp_path))
    trained = []
    monkeypatch.setattr(learnstore, "train", lambda connect, cancel=None: trained.append(1))
    worker = workers(rev.db_path)
    assert worker.wait(30)
    assert worker.wait(30)
    assert len(trained) == 1
    rev.apply_individual_controls(ids(rev)[0], {"exposure_ev": 0.4})
    assert worker.wait(30)
    assert len(trained) == 2
    rev.undo()  # no new row anywhere: still a change
    assert worker.wait(30)
    assert len(trained) == 3


def test_the_stamp_ignores_what_the_training_itself_writes(tmp_path):
    rev = open_one(tmp_path, folder(tmp_path))
    rev.apply_individual_controls(ids(rev)[0], {"exposure_ev": 0.4})
    engine = learning.engine_id()
    before = learnstore.stamp(rev._conn, engine)
    assert learnstore.train(lambda: session._open_db(rev.db_path))["treinado"]
    assert learnstore.stamp(rev._conn, engine) == before
    rev.mark_seen(ids(rev)[1], rev.get_state()["photos"][1]["recipe_revision_id"])
    assert learnstore.stamp(rev._conn, engine) != before


def blocked_training(monkeypatch):
    started, release = threading.Event(), threading.Event()

    def train(connect, cancel=None):
        started.set()
        release.wait(20)
        if cancel():
            raise learning.Cancelled()

    monkeypatch.setattr(learnstore, "train", train)
    return started, release


def test_closing_does_not_wait_for_the_training(tmp_path, workers, monkeypatch):
    rev = open_one(tmp_path, folder(tmp_path))
    started, release = blocked_training(monkeypatch)
    worker = workers(rev.db_path)
    worker.request()
    assert started.wait(10)
    began = time.monotonic()
    worker.shutdown()
    elapsed = time.monotonic() - began
    print(f"shutdown with training running: {elapsed:.3f} s")
    assert elapsed < 0.5
    assert worker._thread.daemon
    release.set()
    assert worker.join(10)
    worker.request()  # after shutdown nothing starts again
    assert worker.join(1)


def test_waiting_gives_up_after_the_deadline_or_the_cancel(tmp_path, workers, monkeypatch):
    rev = open_one(tmp_path, folder(tmp_path))
    _, release = blocked_training(monkeypatch)
    worker = workers(rev.db_path)
    began = time.monotonic()
    assert worker.wait(0.2) is False
    assert time.monotonic() - began < 2
    cancelled = threading.Event()
    cancelled.set()
    began = time.monotonic()
    assert worker.wait(20, cancel=cancelled) is False
    assert time.monotonic() - began < 2
    release.set()
    assert worker.wait(20) is True


def test_measures_and_base_are_numbers_only(tmp_path, workers):
    db, _ = old_session(tmp_path)
    assert workers(db).wait(30)
    for row in query(db, BASES):
        assert all(isinstance(v, int | float) for v in json.loads(row[3]).values())


# F09-REPARO-BEGIN: findings of the independent review of the session side


def slow_reading(monkeypatch, seconds, events=None):
    real = learner.Learner._read_photo

    def slow(self, path, row):
        if events is not None:
            events.append("foto")
        time.sleep(seconds)
        return real(self, path, row)

    monkeypatch.setattr(learner.Learner, "_read_photo", slow)


def test_the_opening_waits_for_the_training_and_never_for_the_old_photos(
    tmp_path, workers, monkeypatch
):
    db, _ = old_session(tmp_path, count=8)
    events = []
    slow_reading(monkeypatch, 0.4, events)
    monkeypatch.setattr(learnstore, "train", lambda connect, cancel=None: events.append("treino"))
    worker = workers(db)
    for _ in range(2):
        began = time.monotonic()
        assert worker.wait(5, trained_only=True) is True
        assert time.monotonic() - began < 2
    assert events[0] == "treino"
    assert worker.wait(30) is True
    assert events[-1] == "treino"  # and once more with what was read
    assert events.count("foto") == 8


def test_the_training_runs_now_and_then_during_a_long_reading(tmp_path, workers, monkeypatch):
    db, _ = old_session(tmp_path, name="a", count=4)
    db, _ = old_session(tmp_path, name="b", count=4, db=db)
    forget(db)
    events = []
    slow_reading(monkeypatch, 0.05, events)
    monkeypatch.setattr(learnstore, "train", lambda connect, cancel=None: events.append("treino"))
    monkeypatch.setattr(learner, "RETRAIN_SECONDS", 0.0)
    assert workers(db).wait(30)
    first_end = len(events) - 1
    assert "treino" in events[2:first_end], events


def test_an_opening_holds_the_reading_but_not_the_training(tmp_path, workers, monkeypatch):
    db, _ = old_session(tmp_path)
    events = []
    slow_reading(monkeypatch, 0.0, events)
    monkeypatch.setattr(learnstore, "train", lambda connect, cancel=None: events.append("treino"))
    worker = workers(db)
    with worker.hold():
        assert worker.wait(5, trained_only=True)
        time.sleep(0.3)
        assert "foto" not in events
    assert worker.wait(30)
    assert events.count("foto") == 6


def test_one_failing_group_never_stops_the_others_nor_the_training(tmp_path, workers, monkeypatch):
    db, _ = old_session(tmp_path, name="boa", count=4)
    db, _ = old_session(tmp_path, name="ruim", count=4, db=db)  # newest: read first
    forget(db)
    real = session._automatic_proposals
    calls, trained, logged = [], [], []

    def first_fails(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("C:/segredo/foto.jpg")
        return real(*args, **kwargs)

    monkeypatch.setattr(session, "_automatic_proposals", first_fails)
    monkeypatch.setattr(learnstore, "train", lambda connect, cancel=None: trained.append(1))
    monkeypatch.setattr(learner.applog, "log_event", lambda *a, **k: logged.append((a, k)))
    assert workers(db).wait(30)
    assert len(query(db, BASES)) >= 4
    assert trained
    assert logged and "segredo" not in repr(logged)


def test_the_training_runs_even_when_the_reading_fails(tmp_path, workers, monkeypatch):
    db, _ = old_session(tmp_path)
    trained = []

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(learnstore, "pending_sessions", broken)
    monkeypatch.setattr(learnstore, "train", lambda connect, cancel=None: trained.append(1))
    assert workers(db).wait(30)
    assert trained


def test_the_learning_never_upgrades_the_database(tmp_path, workers):
    db, _ = old_session(tmp_path)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA user_version = 11")
    before = sorted(p.name for p in db.parent.iterdir())
    worker = workers(db)
    assert worker.wait(10)
    assert query(db, "PRAGMA user_version") == [(11,)]
    assert sorted(p.name for p in db.parent.iterdir()) == before  # no safety copy either


# F09-REPARO-END
