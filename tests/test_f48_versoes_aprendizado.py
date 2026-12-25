"""F48: a NEF measured with another development is never learned from; JPEG bases stay."""

import pytest
from test_archive import NoFaces, make_photo
from test_f48_revelacao_nef import write_nef

from fotolote import color, learner, learning, learnstore, session


@pytest.fixture
def rev(tmp_path):
    source = tmp_path / "ensaio"
    make_photo(source / "B_01.jpg", "NIKON D7000", "2026:07:01 10:00:00", 3)
    make_photo(source / "B_02.jpg", "NIKON D7000", "2026:07:01 11:00:00", 9)
    write_nef(source / "A_01.NEF")
    found = session.create_session(tmp_path / "db" / "s.sqlite", source, detector=NoFaces())
    yield found
    found.close()


def engines(rev):
    return {
        row[0]: row[1]
        for row in rev._conn.execute(
            "SELECT s.rel_path, b.engine FROM learning_bases b JOIN sources s ON s.id = b.source_id"
        )
    }


def as_measured_before(rev):
    """Every base as a program before F48 left it: the engine alone, for both kinds."""
    with rev._conn:
        rev._conn.execute("UPDATE learning_bases SET engine = ?", (learning.engine_id(),))


def see_all(rev):
    for photo in rev.get_state()["photos"]:
        rev.mark_seen(photo["id"], photo["recipe_revision_id"])


def learned(rev):
    records = learnstore.load_records(rev._conn, learning.engine_id())
    names = dict(rev._conn.execute("SELECT id, rel_path FROM sources").fetchall())
    return sorted(names[r.source] for r in records)


def test_the_base_of_a_nef_names_its_development(rev):
    engine = learning.engine_id()
    assert engines(rev) == {
        "A_01.NEF": f"{engine}+{color.NEF_VERSION}",
        "B_01.jpg": engine,
        "B_02.jpg": engine,
    }


def test_a_nef_base_measured_before_stays_out_of_the_training(rev):
    see_all(rev)
    assert learned(rev) == ["A_01.NEF", "B_01.jpg", "B_02.jpg"]
    assert learnstore.pending_sessions(rev._conn, learning.engine_id()) == []
    as_measured_before(rev)
    assert learned(rev) == ["B_01.jpg", "B_02.jpg"]
    assert learnstore.pending_sessions(rev._conn, learning.engine_id()) == [rev.session_id]


def test_redoing_the_automatic_edit_renews_the_nef_base(rev):
    wanted = engines(rev)
    as_measured_before(rev)
    rev.redo_automatic()
    assert engines(rev) == wanted


@pytest.mark.parametrize("old,count", [(False, 2), (True, 1)])
def test_the_offer_of_the_open_session_leaves_the_old_nef_base_out(rev, monkeypatch, old, count):
    first = next(p for p in rev.get_state()["photos"] if p["filename"] == "B_01.jpg")
    rev.apply_individual_controls(first["id"], {"exposure_ev": 0.4})
    if old:
        as_measured_before(rev)
    offered = []
    monkeypatch.setattr(learning, "DECISIONS", 1)
    monkeypatch.setattr(learning, "session_adaptation", lambda _r, m, *a: offered.append(len(m)))
    rev.adaptation_status()
    assert offered == [count]


@pytest.mark.parametrize(
    "old,wanted",
    [(False, ["B_01.jpg", "B_02.jpg"]), (True, ["A_01.NEF", "B_01.jpg", "B_02.jpg"])],
)
def test_the_background_reading_measures_only_what_has_no_current_base(
    rev, monkeypatch, old, wanted
):
    before = engines(rev)
    with rev._conn:
        rev._conn.execute("DELETE FROM learning_bases WHERE engine = ?", (learning.engine_id(),))
        if old:
            rev._conn.execute("UPDATE learning_bases SET engine = ?", (learning.engine_id(),))
    read = []
    real = learner.Learner._read_photo

    def spy(self, path, row):
        read.append(row["rel_path"])
        return real(self, path, row)

    monkeypatch.setattr(learner.Learner, "_read_photo", spy)
    worker = learner.Learner(rev.db_path, detector=NoFaces())
    try:
        assert worker.wait(30)
    finally:
        worker.shutdown()
    assert sorted(read) == wanted
    assert engines(rev) == before
