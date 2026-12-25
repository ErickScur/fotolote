"""F50: damaged files in a row never stop the look-alike search; only a missing folder does."""

from test_export import _close_sessions, build  # noqa: F401  (autouse: closes what build opens)

from fotolote import features, session

NAMES = tuple(f"{letter}.jpg" for letter in "abcdefgh")


def search(rev, bad):
    seen = []

    def reader(path, kind, size):
        seen.append(path.name)
        if path.name in bad:
            raise OSError("estragado")
        return features.linear_thumbnail(path, kind, size)

    manager = session.StackManager(reader=reader)
    manager.build(rev)
    manager._runs[rev.session_id].thread.join(30)
    return manager, seen


def test_three_damaged_files_in_a_row_do_not_stop_the_search(tmp_path):
    rev, _source, _dest = build(tmp_path, names=NAMES, approve=False)
    manager, seen = search(rev, {"b.jpg", "c.jpg", "d.jpg"})
    body = manager.body(rev)
    assert body["estado"] == "pronta"
    assert set(seen) == set(NAMES)  # every photo was tried


def test_a_shoot_that_does_not_open_does_not_blame_the_folder(tmp_path):
    rev, _source, _dest = build(tmp_path, names=NAMES, approve=False)
    manager, seen = search(rev, set(NAMES))
    body = manager.body(rev)
    assert (body["estado"], body["texto"]) == ("falhou", session.STACKS_FAILED_TEXT)
    assert set(seen) == set(NAMES)


def test_a_pair_that_never_reads_the_second_time_does_not_fail_the_search(tmp_path, monkeypatch):
    rev, _source, _dest = build(tmp_path, names=NAMES, approve=False)
    manager = session.StackManager()
    monkeypatch.setattr(manager, "_closer", lambda *args: False)
    monkeypatch.setattr(session.stacks, "sequences", lambda photos: [list(map(_id, photos))[:2]])
    manager.build(rev)
    manager._runs[rev.session_id].thread.join(30)
    assert manager.body(rev)["estado"] == "pronta"


def test_two_photos_that_never_read_the_second_time(tmp_path, monkeypatch):
    rev, _source, _dest = build(tmp_path, names=NAMES[:2], approve=False)
    manager = session.StackManager()
    monkeypatch.setattr(manager, "_closer", lambda *args: False)
    monkeypatch.setattr(session.stacks, "sequences", lambda photos: [list(map(_id, photos))])
    manager.build(rev)
    manager._runs[rev.session_id].thread.join(30)
    assert manager.body(rev)["estado"] == "pronta"


def _id(photo):
    return photo["id"]
