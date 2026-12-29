"""F84: the screen goes first, opening does not wait for the thumbnails of the choice, and
reopening does not read again what did not change. Synthetic photos only."""

import os
import threading
import time
from contextlib import closing

import pytest
from test_web import make_photo

from fotolote import archive, learner, opening, selection, session, vez

WAIT = 5.0


class NoFaces:
    available = True

    def detect(self, linear):
        return []


@pytest.fixture(autouse=True)
def _screen_quiet(monkeypatch):
    monkeypatch.setattr(vez, "_last", None)


def folder(tmp_path, count=3):
    source = tmp_path / "fotos"
    source.mkdir(parents=True)
    for i in range(count):
        make_photo(
            source / f"f{i}.jpg",
            "NIKON D750",
            f"2026:07:01 10:0{i}:00",
            rgb=(110 + i, 110, 105),
        )
    return source


def open_one(tmp_path, source):
    return session.create_session(tmp_path / "db" / "s.sqlite", source, detector=NoFaces())


def busy_screen(monkeypatch):
    """The screen never stops asking until the returned event is set."""
    quiet = threading.Event()
    monkeypatch.setattr(vez, "ativa", lambda segundos=1.0: not quiet.is_set())
    return quiet


def later(function, *args):
    """(thread, box) of `function` run aside: box gets ("ok", value) or ("erro", exception)."""
    box = []

    def run():
        try:
            box.append(("ok", function(*args)))
        except Exception as exc:  # noqa: BLE001
            box.append(("erro", exc))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, box


def until(check):
    end = time.monotonic() + WAIT
    while not check():
        assert time.monotonic() < end, "did not happen in time"
        time.sleep(0.005)


# ---------------------------------------------------------------- vez (C8)


def test_the_screen_is_active_only_for_a_moment_after_it_asks(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(vez.time, "monotonic", lambda: now[0])
    assert not vez.ativa()
    vez.marcar()
    now[0] += 0.9
    assert vez.ativa()
    assert not vez.ativa(0.5)
    now[0] += 0.2
    assert not vez.ativa()


def test_waiting_ends_when_the_screen_settles():
    vez.marcar()
    start = time.monotonic()
    vez.esperar(lambda: False, segundos=0.3)
    assert 0.25 <= time.monotonic() - start < 2


def test_waiting_ends_when_told_to_stop():
    vez.marcar()
    stop = threading.Event()
    thread, _ = later(vez.esperar, stop.is_set, 60)
    time.sleep(0.05)
    assert thread.is_alive()
    stop.set()
    thread.join(1)
    assert not thread.is_alive()


def test_waiting_ends_at_the_ceiling():
    vez.marcar()
    start = time.monotonic()
    vez.esperar(lambda: False, segundos=60, teto=0.2)
    assert 0.15 <= time.monotonic() - start < 2


def test_nobody_waits_while_the_screen_never_asked():
    start = time.monotonic()
    vez.esperar(lambda: False, segundos=60)
    assert time.monotonic() - start < 1


# ---------------------------------------------------------------- thumbnails of the choice


class Slow:
    """Every reading of a chosen photo stands still, before the file is read, until `go`."""

    def __init__(self, monkeypatch):
        self.go, self.lock = threading.Event(), threading.Lock()
        self.inside = self.most = self.reads = 0
        real = selection.cached_read

        def read(path, **kwargs):
            with self.lock:
                self.reads += 1
                self.inside += 1
                self.most = max(self.most, self.inside)
            try:
                self.go.wait(WAIT)
                return real(path, **kwargs)  # read only now, after what happened meanwhile
            finally:
                with self.lock:
                    self.inside -= 1

        monkeypatch.setattr(selection, "cached_read", read)


def chosen(tmp_path, count=3):
    manager = selection.SelectionManager()
    source = folder(tmp_path, count)
    view = manager.start(source)
    return manager, source, view["token"], [item["id"] for item in view["itens"]]


def done_soon(thread, box):
    thread.join(1)
    assert not thread.is_alive(), "waited for the thumbnail"
    return box[0]


def test_opening_the_choice_does_not_wait_for_a_thumbnail(tmp_path, monkeypatch):
    manager, _, token, ids = chosen(tmp_path)
    slow = Slow(monkeypatch)
    thumb, got = later(manager.thumbnail, token, ids[0])
    until(lambda: slow.inside == 1)
    kind, value = done_soon(*later(manager.take, token))
    assert kind == "ok" and len(value[2]) == 3
    slow.go.set()
    thumb.join(WAIT)
    assert isinstance(got[0][1], selection.SelectionRefused)


def test_three_thumbnails_are_made_at_a_time(tmp_path, monkeypatch):
    manager, _, token, ids = chosen(tmp_path, 6)
    slow = Slow(monkeypatch)
    asked = [later(manager.thumbnail, token, i) for i in ids]
    until(lambda: slow.inside >= 3)
    time.sleep(0.2)
    assert slow.most == 3
    slow.go.set()
    for thread, box in asked:
        thread.join(WAIT)
        assert box[0][0] == "ok" and box[0][1][:2] == b"\xff\xd8"


def test_two_people_asking_the_same_thumbnail_get_the_same_picture(tmp_path, monkeypatch):
    manager, _, token, ids = chosen(tmp_path)
    slow = Slow(monkeypatch)
    asked = [later(manager.thumbnail, token, ids[0]) for _ in range(2)]
    until(lambda: slow.inside == 2)
    slow.go.set()
    for thread, _ in asked:
        thread.join(WAIT)
    assert asked[0][1][0][1] == asked[1][1][0][1] is not None


@pytest.mark.parametrize("how", ["cancel", "start"])
def test_a_choice_that_ended_keeps_nothing_and_shows_nothing(tmp_path, monkeypatch, how):
    manager, source, token, ids = chosen(tmp_path)
    slow = Slow(monkeypatch)
    thumb, got = later(manager.thumbnail, token, ids[0])
    until(lambda: slow.inside == 1)
    if how == "cancel":
        kind, _ = done_soon(*later(manager.cancel, token))
    else:
        kind, _ = done_soon(*later(manager.start, source))
    assert kind == "ok"
    slow.go.set()
    thumb.join(WAIT)
    assert isinstance(got[0][1], selection.SelectionRefused)
    assert not selection._READS


def test_what_waits_for_a_turn_is_not_read_once_the_choice_ended(tmp_path, monkeypatch):
    manager, _, token, ids = chosen(tmp_path, 6)
    slow = Slow(monkeypatch)
    asked = [later(manager.thumbnail, token, i) for i in ids]
    until(lambda: slow.inside == 3)
    done_soon(*later(manager.cancel, token))
    slow.go.set()
    for thread, box in asked:
        thread.join(WAIT)
        assert isinstance(box[0][1], selection.SelectionRefused)
    assert slow.reads == 3


def test_a_photo_that_left_has_no_thumbnail(tmp_path):
    manager, source, token, ids = chosen(tmp_path)
    (source / "f0.jpg").unlink()
    assert manager.thumbnail(token, ids[0]) is None


# ---------------------------------------------------------------- the check of the originals


def stamps(rev):
    with rev._lock:
        rows = rev._conn.execute(
            "SELECT rel_path, check_size, check_mtime_ns FROM sources ORDER BY rel_path"
        ).fetchall()
    return {r[0]: (r[1], r[2]) for r in rows}


def digests(monkeypatch):
    seen = []
    real = archive._file_digest
    monkeypatch.setattr(archive, "_file_digest", lambda p: (seen.append(p.name), real(p))[1])
    return seen


def test_the_check_made_at_creation_is_kept_and_reopening_reads_nothing(tmp_path, monkeypatch):
    source = folder(tmp_path)
    with closing(open_one(tmp_path, source)) as rev:
        db, sid = rev.db_path, rev.session_id
        kept = stamps(rev)
    assert kept == {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in source.glob("*.jpg")}
    seen = digests(monkeypatch)
    session.load_session(db, sid, detector=NoFaces()).close()
    assert seen == []


def test_a_file_that_changed_while_it_was_read_is_checked_again(tmp_path, monkeypatch):
    source = folder(tmp_path)
    real = opening.read_file

    def touch_after_reading(path):
        data = real(path)
        if path.name == "f1.jpg":
            found = path.stat()
            os.utime(path, ns=(found.st_atime_ns, found.st_mtime_ns + 5_000_000_000))
        return data

    monkeypatch.setattr(opening, "read_file", touch_after_reading)
    with closing(open_one(tmp_path, source)) as rev:
        kept = stamps(rev)
    assert kept["f1.jpg"] == (None, None)
    assert None not in kept["f0.jpg"] + kept["f2.jpg"]


def test_an_original_replaced_after_creation_is_refused_as_today(tmp_path):
    source = folder(tmp_path)
    with closing(open_one(tmp_path, source)) as rev:
        db, sid = rev.db_path, rev.session_id
    make_photo(source / "f1.jpg", "NIKON D750", "2026:07:01 10:01:00", rgb=(10, 200, 10))
    os.utime(source / "f1.jpg", ns=(1, 1))
    with closing(session.load_session(db, sid, detector=NoFaces())) as rev:
        marked = [
            p["filename"] for p in rev.get_state()["photos"] if "Falha de leitura" in p["alerts"]
        ]
    assert marked == ["f1.jpg"]


# ---------------------------------------------------------------- background work yields


def test_the_preparation_of_look_alikes_waits_for_the_screen(tmp_path, monkeypatch):
    with closing(open_one(tmp_path, folder(tmp_path))) as rev:
        manager = session.StackManager()
        quiet = busy_screen(monkeypatch)
        manager.prepare(rev)
        time.sleep(0.3)
        assert manager.status(rev) == {"estado": "calculando", "feitas": 0, "total": 3}
        quiet.set()
        until(lambda: manager.status(rev)["estado"] == "pronta")
        manager.shutdown()


def test_the_search_she_asked_for_does_not_wait(tmp_path, monkeypatch):
    with closing(open_one(tmp_path, folder(tmp_path))) as rev:
        manager = session.StackManager()
        busy_screen(monkeypatch)
        manager.build(rev)
        until(lambda: manager.status(rev)["estado"] == "pronta")
        manager.shutdown()


def test_closing_does_not_wait_for_the_screen(tmp_path):
    with closing(open_one(tmp_path, folder(tmp_path))) as rev:
        manager = session.StackManager()
        vez.marcar()
        manager.prepare(rev)
        time.sleep(0.05)
        start = time.monotonic()
        manager.shutdown()
        assert time.monotonic() - start < 0.5


class Finds:
    available = True

    def __init__(self):
        self.asked = 0

    def detect(self, linear):
        self.asked += 1
        return []


@pytest.mark.parametrize("ending", ["quiet", "stop"])
def test_the_face_search_waits_for_the_screen(tmp_path, monkeypatch, ending):
    with closing(open_one(tmp_path, folder(tmp_path))) as rev:
        with rev._lock, rev._conn:
            rev._conn.execute("DELETE FROM photo_faces")
        rev._detector = finds = Finds()
        quiet = busy_screen(monkeypatch)
        rev.start_face_search()
        time.sleep(0.3)
        assert finds.asked == 0 and not rev.wait_face_search(0)
        if ending == "quiet":
            quiet.set()
            assert rev.wait_face_search(WAIT)
            assert finds.asked >= 3
        else:
            start = time.monotonic()
            rev.stop_face_search()
            assert time.monotonic() - start < 0.5 and finds.asked == 0


def waiting_learner(tmp_path, monkeypatch):
    one = learner.Learner(tmp_path / "s.sqlite")
    trained = []
    monkeypatch.setattr(
        one, "_train", lambda engine: (trained.append(1), setattr(one, "_trained", one._asked))
    )
    quiet = busy_screen(monkeypatch)
    thread, box = later(one._between_photos, "e")
    return one, trained, quiet, thread, box


def test_the_old_photos_are_read_only_when_the_screen_settles(tmp_path, monkeypatch):
    one, trained, quiet, thread, box = waiting_learner(tmp_path, monkeypatch)
    time.sleep(0.2)
    assert thread.is_alive()
    one._asked = 1  # an opening waits for the training: it does not wait for the screen
    until(lambda: trained == [1])
    assert thread.is_alive()
    quiet.set()
    thread.join(1)
    assert box == [("ok", None)]


def test_cancelling_the_learning_does_not_wait_for_the_screen(tmp_path, monkeypatch):
    one, _, _, thread, box = waiting_learner(tmp_path, monkeypatch)
    time.sleep(0.05)
    one.cancel()
    thread.join(1)
    assert not thread.is_alive() and box[0][0] == "erro"
