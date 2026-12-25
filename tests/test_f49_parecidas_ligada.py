"""F49: the new suggestion wired into the programme: what is read, when, and what survives."""

import json
import sqlite3
import threading
import time
from contextlib import closing

import pytest
from test_archive import restore_with
from test_session import open_burst_session as _open
from test_session import wait_stack_state, wait_until

from fotolote import archive, features, session, stacks, web

OPENED = []


def open_burst_session(*args):
    rev, source = _open(*args)
    OPENED.append(rev)
    return rev, source


@pytest.fixture(autouse=True)
def closed():
    yield
    while OPENED:
        OPENED.pop().close()


@pytest.fixture
def manager():
    created = []

    def make(**kwargs):
        created.append(session.StackManager(**kwargs))
        return created[-1]

    yield make
    for m in created:
        m.shutdown(timeout=5)


class Reader:
    """Counts the reads by size and how many run at once."""

    def __init__(self, broken=()):
        self.calls, self.now, self.most, self.broken = [], 0, 0, set(broken)
        self._lock = threading.Lock()

    def __call__(self, path, kind, size):
        with self._lock:
            self.calls.append((path.name, size))
            self.now += 1
            self.most = max(self.most, self.now)
        try:
            time.sleep(0.01)
            if path.name in self.broken:
                raise OSError("sumiu")
            return features.linear_thumbnail(path, kind, size)
        finally:
            with self._lock:
                self.now -= 1

    def large(self):
        return sorted(name for name, size in self.calls if size != session.STACK_THUMB)


BURSTS = sorted([f"R1_{i}.jpg" for i in range(4)] + [f"R2_{i}.jpg" for i in range(3)])


@pytest.fixture(autouse=True)
def large_header(monkeypatch):
    """The synthetic photos are tiny: the header says 1200 px, so half size is 600."""
    monkeypatch.setattr(session.inventory, "dimensions", lambda path: (1200, 900))


def build(mgr, rev, criteria=None):
    mgr.build(rev, criteria)
    return wait_stack_state(mgr, rev, "pronta", "falhou")


def prepare(mgr, rev):
    mgr.prepare(rev)
    return wait_stack_state(mgr, rev, "pronta", "falhou")


def names(rev):
    return {p["id"]: p["filename"] for p in rev.get_state()["photos"]}


def ids(rev):
    return {name: pid for pid, name in names(rev).items()}


def photos_of(rev, stack):
    known = names(rev)
    return {known[f["id"]]: f for f in stack["fotos"]}


def chosen(rev):
    out = []
    for stack in rev.get_stacks()["pilhas"]:
        out.append(sorted(n for n, f in photos_of(rev, stack).items() if f["escolhida"]))
    return out


def fake(rev, groups, suggested=()):
    """A search result made by hand; `groups` are lists of file names."""
    known = ids(rev)
    return [
        {
            "group_id": None,
            "members": [
                {"id": known[n], "sugerida": n in suggested, "nitidez": 50, "exposicao": "boa"}
                for n in group
            ],
        }
        for group in groups
    ]


def forget_measure(rev):
    """The database as the programme of before this change left it."""
    with closing(sqlite3.connect(rev.db_path)) as conn, conn:
        conn.execute(
            "UPDATE stack_state SET criteria_json = ?",
            (json.dumps(session.DEFAULT_STACK_CRITERIA),),
        )


def test_only_sequence_photos_are_read_in_half_size_and_never_twice(tmp_path, manager):
    rev, _ = open_burst_session(tmp_path)
    reader = Reader()
    mgr = manager(reader=reader)
    done = prepare(mgr, rev)
    assert done["feitas"] == done["total"] == 9
    assert reader.large() == BURSTS
    small = sorted(name for name, size in reader.calls if size == session.STACK_THUMB)
    assert small == sorted(names(rev).values())  # the thumbnail, once each
    assert {s for _, s in reader.calls} == {session.STACK_THUMB, 600}
    assert reader.most == 1  # one photo at a time (F49: memory)
    before = len(reader.calls)
    build(mgr, rev, {"nitidez": False})
    build(mgr, rev, {"exposicao": False})
    assert len(reader.calls) == before


def test_the_large_reading_is_the_one_that_counts(tmp_path, manager, monkeypatch):
    rev, _ = open_burst_session(tmp_path)
    seen = []
    real = stacks.build

    def spy(photos, criteria):
        seen.extend(photos)
        return real(photos, criteria)

    monkeypatch.setattr(session.stacks, "build", spy)

    def reader(path, kind, size):
        thumb = features.linear_thumbnail(path, kind, size)
        flat = size == 600 and path.name == "R1_1.jpg"  # only the closer look is blurred
        return thumb * 0 + 0.2 if flat else thumb

    prepare(manager(reader=reader), rev)
    by_id = {p["id"]: p for p in seen}
    assert by_id[ids(rev)["R1_1.jpg"]]["sharpness"] < 1e-6
    assert by_id[ids(rev)["R1_0.jpg"]]["sharpness"] > 1e-4


def test_automatic_search_waits_while_recording(tmp_path, manager):
    rev, _ = open_burst_session(tmp_path)
    reader = Reader()
    recording = threading.Event()
    recording.set()
    mgr = manager(reader=reader, busy=recording.is_set)
    mgr.prepare(rev)
    time.sleep(0.4)
    assert reader.calls == [] and mgr.status(rev)["estado"] == "calculando"
    recording.clear()
    assert wait_stack_state(mgr, rev, "pronta", "falhou")["estado"] == "pronta"


def test_her_search_takes_the_place_of_the_automatic_one(tmp_path, manager):
    rev, _ = open_burst_session(tmp_path)
    mgr = manager(busy=lambda: True)  # the automatic one would wait for the recording
    mgr.prepare(rev)
    assert build(mgr, rev, {"exposicao": False})["estado"] == "pronta"
    assert rev.get_stacks()["criterios"]["exposicao"] is False


def test_opening_another_session_stops_the_automatic_search(tmp_path, manager):
    first, _ = open_burst_session(tmp_path)
    second, _ = open_burst_session(tmp_path, "outras")
    mgr = manager(busy=lambda: True)
    mgr.prepare(first)
    thread = mgr._runs[first.session_id].thread
    mgr.prepare(second)
    thread.join(5)
    assert not thread.is_alive()
    assert mgr.status(first)["estado"] == "nenhuma"


def test_prepare_does_nothing_when_already_searched_by_this_measure(tmp_path, manager):
    rev, _ = open_burst_session(tmp_path)
    prepare(manager(), rev)
    reader = Reader()
    other = manager(reader=reader)
    other.prepare(rev)
    assert other.status(rev)["estado"] == "pronta" and reader.calls == []


def test_an_old_search_is_redone_keeping_every_choice(tmp_path, manager):
    """Old programme: the suggestion was chosen with 1, and clicking was only in the undo."""
    rev, _ = open_burst_session(tmp_path)
    old = fake(rev, [["R1_0.jpg", "R1_1.jpg", "R1_2.jpg", "R1_3.jpg"]], suggested={"R1_0.jpg"})
    old += fake(rev, [["R2_0.jpg", "R2_1.jpg", "R2_2.jpg"]], suggested={"R2_0.jpg"})
    rev.replace_stacks(old, None)
    first, second = (s["id"] for s in rev.get_stacks()["pilhas"])
    rev.choose_in_stack(first, ids(rev)["R1_2.jpg"])
    rev.choose_in_stack(first, ids(rev)["R1_0.jpg"])  # back to the old suggestion, by hand
    rev.set_stack_keep_all(second, True)
    with closing(sqlite3.connect(rev.db_path)) as conn, conn:
        conn.execute("UPDATE stack_members SET chosen = 1 WHERE chosen = 2")
    forget_measure(rev)
    reader = Reader()
    prepare(manager(reader=reader), rev)
    assert reader.calls  # the old search was not trusted
    assert chosen(rev)[0] == ["R1_0.jpg"]
    assert rev.get_stacks()["pilhas"][1]["manter_todas"] is True


def test_an_untouched_old_suggestion_gives_way_to_the_new_one(tmp_path, manager):
    rev, _ = open_burst_session(tmp_path)
    old = fake(rev, [["R1_0.jpg", "R1_1.jpg", "R1_2.jpg", "R1_3.jpg"]], suggested={"R1_0.jpg"})
    rev.replace_stacks(old, None)
    forget_measure(rev)
    prepare(manager(), rev)
    assert chosen(rev)[0] == ["R1_1.jpg"]


def test_confirmed_suggestion_survives_becoming_a_tie(tmp_path):
    rev, _ = open_burst_session(tmp_path)
    group = [["R1_0.jpg", "R1_1.jpg"]]
    rev.replace_stacks(fake(rev, group, suggested={"R1_0.jpg"}), None)
    (stack,) = rev.get_stacks()["pilhas"]
    assert photos_of(rev, stack)["R1_0.jpg"]["confirmada"] is False
    body = rev.choose_in_stack(stack["id"], ids(rev)["R1_0.jpg"])
    assert photos_of(rev, body["pilhas"][0])["R1_0.jpg"]["confirmada"] is True
    rev.replace_stacks(fake(rev, group), None)  # now a tie
    assert chosen(rev) == [["R1_0.jpg"]]
    rev.replace_stacks(fake(rev, group, suggested={"R1_1.jpg"}), None)
    assert chosen(rev) == [["R1_0.jpg"]]


def test_undo_of_a_confirmation_returns_it_to_a_mere_suggestion(tmp_path):
    rev, _ = open_burst_session(tmp_path)
    group = [["R1_0.jpg", "R1_1.jpg"]]
    rev.replace_stacks(fake(rev, group, suggested={"R1_0.jpg"}), None)
    stack_id = rev.get_stacks()["pilhas"][0]["id"]
    rev.choose_in_stack(stack_id, ids(rev)["R1_0.jpg"])
    rev.set_stack_keep_all(stack_id, True)
    rev.undo()
    assert photos_of(rev, rev.get_stacks()["pilhas"][0])["R1_0.jpg"]["confirmada"] is True
    rev.undo()
    photo = photos_of(rev, rev.get_stacks()["pilhas"][0])["R1_0.jpg"]
    assert photo["escolhida"] is True and photo["confirmada"] is False


@pytest.mark.parametrize("keep", [False, True])
def test_choices_follow_the_photos_when_the_stack_changes(tmp_path, keep):
    rev, _ = open_burst_session(tmp_path)
    old = [["R1_0.jpg", "R1_1.jpg", "R1_2.jpg", "R1_3.jpg"]]
    rev.replace_stacks(fake(rev, old, suggested={"R1_1.jpg"}), None)
    stack_id = rev.get_stacks()["pilhas"][0]["id"]
    if keep:
        rev.set_stack_keep_all(stack_id, True)
    else:
        rev.choose_in_stack(stack_id, ids(rev)["R1_2.jpg"])
    new = [["R1_0.jpg", "R1_1.jpg"], ["R1_2.jpg", "R1_3.jpg"]]
    rev.replace_stacks(fake(rev, new, suggested={"R1_1.jpg", "R1_3.jpg"}), None)
    if keep:
        assert [s["manter_todas"] for s in rev.get_stacks()["pilhas"]] == [True, True]
    else:
        assert chosen(rev) == [["R1_1.jpg"], ["R1_2.jpg"]]


def test_a_photo_that_does_not_open_only_leaves_its_burst_without_suggestion(tmp_path, manager):
    rev, _ = open_burst_session(tmp_path)
    old = [
        ["R1_0.jpg", "R1_1.jpg", "R1_2.jpg", "R1_3.jpg"],
        ["R2_0.jpg", "R2_1.jpg", "R2_2.jpg"],
    ]
    rev.replace_stacks(fake(rev, old, suggested={"R1_0.jpg", "R2_0.jpg"}), None)
    second = rev.get_stacks()["pilhas"][1]["id"]
    rev.choose_in_stack(second, ids(rev)["R2_2.jpg"])
    assert build(manager(reader=Reader(broken={"R2_0.jpg"})), rev)["estado"] == "pronta"
    one, two = rev.get_stacks()["pilhas"]
    assert [f["sugerida"] for f in one["fotos"]].count(True) == 1  # searched again
    assert len(two["fotos"]) == 3 and not any(f["sugerida"] for f in two["fotos"])
    assert {f["motivo"] for f in two["fotos"]} == {stacks.REASON_TIE}
    assert chosen(rev)[1] == ["R2_2.jpg"]


@pytest.mark.parametrize("broken", ["R1_1.jpg", "R1_3.jpg"])
def test_a_burst_with_a_photo_not_read_again_gets_no_suggestion(tmp_path, manager, broken):
    rev, _ = open_burst_session(tmp_path)

    def reader(path, kind, size):
        if size != session.STACK_THUMB and path.name == broken:
            raise OSError("sumiu")
        return features.linear_thumbnail(path, kind, size)

    assert prepare(manager(reader=reader), rev)["estado"] == "pronta"
    one, two = rev.get_stacks()["pilhas"]
    assert len(one["fotos"]) == 4 and not any(f["sugerida"] for f in one["fotos"])
    assert {f["motivo"] for f in one["fotos"]} == {stacks.REASON_TIE}
    assert [f["sugerida"] for f in two["fotos"]].count(True) == 1


@pytest.mark.parametrize("moment", ["small", "large"])
@pytest.mark.parametrize("how", ["folder gone", "reads failing"])
def test_a_search_that_loses_the_photos_stores_nothing_and_is_redone(
    tmp_path, manager, moment, how
):
    rev, source = open_burst_session(tmp_path)
    away = tmp_path / "saiu"
    lost = []

    def reader(path, kind, size):
        if (size != session.STACK_THUMB) == (moment == "large") and not lost:
            lost.append(path)
            if how == "folder gone":
                source.rename(away)
        if lost and how == "reads failing":
            raise OSError("sumiu")
        return features.linear_thumbnail(path, kind, size)

    mgr = manager(reader=reader)
    if how == "reads failing" and moment == "large":  # F50: the folder is there: no stop
        assert prepare(mgr, rev)["estado"] == "pronta"
        assert not any(f["sugerida"] for s in rev.get_stacks()["pilhas"] for f in s["fotos"])
        return
    assert prepare(mgr, rev)["estado"] == "falhou"
    # F50: only a folder that left is called missing
    text = session.STACKS_FOLDER_TEXT if how == "folder gone" else session.STACKS_FAILED_TEXT
    assert mgr.body(rev)["texto"] == text
    assert rev.stack_outdated() and rev.get_stacks()["pilhas"] == []
    if how == "folder gone":
        away.rename(source)
    other = manager()
    assert prepare(other, rev)["estado"] == "pronta"  # opened again with the folder back
    assert len(rev.get_stacks()["pilhas"]) == 2


def test_nothing_is_stored_when_no_photo_opens(tmp_path, manager):
    rev, _ = open_burst_session(tmp_path)
    mgr = manager(reader=Reader(broken=names(rev).values()))
    assert build(mgr, rev)["estado"] == "falhou"
    assert rev.stack_outdated()


@pytest.mark.parametrize("keep", [False, True])
def test_the_automatic_redo_never_drops_a_choice_after_groups_changed(tmp_path, manager, keep):
    rev, _ = open_burst_session(tmp_path)
    old = [["R1_0.jpg", "R1_1.jpg", "R1_2.jpg", "R1_3.jpg"]]
    rev.replace_stacks(fake(rev, old, suggested={"R1_0.jpg"}), None)
    stack_id = rev.get_stacks()["pilhas"][0]["id"]
    if keep:
        rev.set_stack_keep_all(stack_id, True)
    else:
        rev.choose_in_stack(stack_id, ids(rev)["R1_2.jpg"])
    forget_measure(rev)
    with closing(sqlite3.connect(rev.db_path)) as conn, conn:  # she moved it to another group
        conn.execute("UPDATE sources SET group_id = 'outro' WHERE id = ?", (ids(rev)["R1_2.jpg"],))
    assert prepare(manager(), rev)["estado"] == "pronta"
    body = rev.get_stacks()["pilhas"]
    assert len(body) == 2  # the other burst is there, the old one is kept as it was
    mine = next(s for s in body if "R1_2.jpg" in photos_of(rev, s))
    assert len(mine["fotos"]) == 4
    if keep:
        assert mine["manter_todas"] is True
    else:
        assert photos_of(rev, mine)["R1_2.jpg"]["escolhida"] is True


def test_server_prepares_on_opening_and_knows_when_it_records(tmp_path):
    _, source = open_burst_session(tmp_path)
    server = web.create_server(
        tmp_path / "servidor.sqlite", tmp_path / "cache", host="127.0.0.1", port=0
    )
    try:
        assert server.recording() is False
        server.queue.store.all_entries = lambda: [{"state": "gravando", "session_id": "x"}]
        assert server.recording() is True
        server.queue.store.all_entries = lambda: [{"state": "aguardando", "session_id": "x"}]
        assert server.recording() is False
        rev = server.open_new_session(source)
        wait_until(lambda: rev.get_stacks()["construida"], timeout=30)
        assert server.stacks.status(rev)["estado"] == "pronta"
    finally:
        server.server_close()


@pytest.mark.parametrize("when", ["antes", "depois"])
def test_a_copy_made_around_a_confirmation_restores(tmp_path, when):
    rev, source = open_burst_session(tmp_path)
    rev.replace_stacks(fake(rev, [["R1_0.jpg", "R1_1.jpg"]], suggested={"R1_0.jpg"}), None)
    stack_id = rev.get_stacks()["pilhas"][0]["id"]
    dest = tmp_path / "copias"
    dest.mkdir()
    if when == "depois":
        rev.choose_in_stack(stack_id, ids(rev)["R1_0.jpg"])
    path = archive.create_copy(rev, dest)[0]
    _, done, created = restore_with(tmp_path, path, source)
    assert done["estado"] == "aplicada", done
    for restored in created:
        restored.close()


def test_a_database_held_elsewhere_never_makes_the_session_wait_for_the_preparation(
    tmp_path, manager
):
    rev, _ = open_burst_session(tmp_path)
    mgr = manager()
    with closing(sqlite3.connect(rev.db_path)) as other:
        other.execute("BEGIN IMMEDIATE")  # reading works, writing does not
        mgr.prepare(rev)
        wait_until(lambda: mgr._runs[rev.session_id].done == 9)
        time.sleep(0.3)  # the preparation is now trying to store
        started = time.monotonic()
        assert mgr.body(rev)["estado"] == "calculando" and rev.photo_count() == 9
        assert time.monotonic() - started < 1
        other.rollback()
    assert wait_stack_state(mgr, rev, "pronta", "falhou")["estado"] == "pronta"


def test_opening_an_already_loaded_session_prepares_it(tmp_path):
    _, source = open_burst_session(tmp_path)
    server = web.create_server(
        tmp_path / "servidor.sqlite", tmp_path / "cache", host="127.0.0.1", port=0
    )
    try:
        rev = server.create_hidden_session(source)
        assert server.register_session(rev, current=False)
        assert rev.stack_outdated()
        status, _view = server.open_jobs.start_library(rev.session_id)
        assert status == 200
        wait_until(lambda: not rev.stack_outdated(), timeout=30)
    finally:
        server.server_close()
