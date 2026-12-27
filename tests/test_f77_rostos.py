"""F77: the faces of every photo are found at opening and kept; no photo changes."""

import io
import json
import shutil
import sqlite3
import threading
import time
from contextlib import closing

import numpy as np
import pytest
from PIL import Image, ImageCms, ImageDraw

from fotolote import alerts, features, geometry, opening, selftest, session

ICC = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


class NoFaces:
    available = False

    def detect(self, linear):
        return []


class Counting(alerts.YuNetFaceDetector):
    calls = 0

    def detect_rgb(self, image):
        self.calls += 1
        return super().detect_rgb(image)


def write_photo(path, *, face=None, shade=(90, 110, 130), second=0, size=(3000, 2000)):
    """A JPEG the program reads; `face` = (centre x, centre y, width), as parts of the sides."""
    picture = Image.new("RGB", size, shade)
    if face is not None:
        x, y, w = face
        selftest.draw_face(ImageDraw.Draw(picture), x * size[0], y * size[1], w * size[0])
    exif = Image.Exif()
    exif[271], exif[272] = "TESTE", "CAMERA"
    exif.get_ifd(34665).update({36867: f"2026:09:01 10:00:{second:02d}", 34855: 400})
    path.parent.mkdir(parents=True, exist_ok=True)
    picture.save(path, "JPEG", exif=exif, icc_profile=ICC, quality=92)


def folder(tmp_path, shade=(90, 110, 130)):
    source = tmp_path / "fotos"
    write_photo(source / "a.jpg", face=(0.3, 0.5, 0.02), shade=shade, second=0)
    write_photo(source / "b.jpg", shade=shade, second=1)
    write_photo(source / "c.jpg", face=(0.5, 0.5, 0.2), shade=shade, second=2)
    return source


def by_name(rev):
    return {p["filename"]: p for p in rev.get_state()["photos"]}


def rows(db, sql):
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute(sql).fetchall()


def test_open_finds_a_small_face_reading_each_photo_once(tmp_path, monkeypatch):
    source = folder(tmp_path)
    read, seen = opening.read_file, []
    monkeypatch.setattr(opening, "read_file", lambda p: seen.append(p.name) or read(p))
    with session.create_session(tmp_path / "db" / "s.sqlite", source) as rev:
        photos = by_name(rev)
        found = rev.face_boxes(photos["a.jpg"]["id"])
        assert found["estado"] == "ok"
        (box,) = found["caixas"]
        assert set(box) == {"x", "y", "w", "h", "score"}
        assert box["x"] < 0.3 < box["x"] + box["w"]
        assert box["y"] < 0.5 < box["y"] + box["h"]
        assert 0.01 < box["w"] < 0.04
        assert rev.face_boxes(photos["b.jpg"]["id"]) == {"estado": "sem_rosto", "caixas": []}
        assert rev.get_state()["rostos"] == {"estado": "ok", "feitas": 3, "total": 3}
    assert sorted(seen) == ["a.jpg", "b.jpg", "c.jpg"]


def recipes(db):
    return rows(
        db,
        "SELECT s.rel_path, r.revision_number, r.controls_json FROM recipe_revisions r "
        "JOIN sources s ON s.id = r.source_id ORDER BY s.rel_path, r.revision_number",
    )


def test_recipes_are_the_same_bytes_with_and_without_the_detector(tmp_path):
    # faces on a darker frame: light measured by the face would be another one
    source = folder(tmp_path, shade=(55, 55, 60))
    write_photo(source / "d.jpg", face=(0.6, 0.45, 0.2), shade=(55, 55, 60), second=3)
    found = []
    for name, detector in (("com", None), ("sem", NoFaces())):
        db = tmp_path / name / "s.sqlite"
        with session.create_session(db, source, detector=detector) as rev:
            photos = by_name(rev)
            if detector is None:
                assert rev.face_boxes(photos["c.jpg"]["id"])["estado"] == "ok"
            assert photos["c.jpg"]["group_id"] == photos["d.jpg"]["group_id"]
            rev.apply_group_controls(
                photos["c.jpg"]["group_id"],
                {"exposure_ev": 0.3},
                mode="adaptar",
                reference_source_id=photos["c.jpg"]["id"],
            )
            rev.redo_automatic()
        found.append(recipes(db))
    assert found[0] == found[1]


def test_the_search_is_not_repeated_and_a_stale_row_is_searched_again(tmp_path):
    source = folder(tmp_path)
    db = tmp_path / "db" / "s.sqlite"
    detector = Counting()
    with session.create_session(db, source, detector=detector) as rev:
        assert detector.calls == 3
        photos = by_name(rev)
        rev.redo_automatic()
        rev.apply_group_controls(
            photos["a.jpg"]["group_id"],
            {"exposure_ev": 0.2},
            mode="adaptar",
            reference_source_id=photos["a.jpg"]["id"],
        )
        manager = session.StackManager()
        manager.build(rev)
        for run in list(manager._runs.values()):
            run.thread.join(30)
        manager.shutdown()
    with session.load_session(db, detector=detector) as rev:
        rev.start_face_search()
        assert rev.wait_face_search(30)
        assert detector.calls == 3
    # the boxes kept belong to other content: they are not shown and are searched again
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("UPDATE photo_faces SET sha256 = 'outra' WHERE source_id = ?",
                     (photos["a.jpg"]["id"],))  # fmt: skip
    with session.load_session(db, detector=detector) as rev:
        assert rev.face_boxes(photos["a.jpg"]["id"]) == {"estado": "pendente", "caixas": []}
        assert rev.get_state()["rostos"] == {"estado": "procurando", "feitas": 2, "total": 3}
        rev.start_face_search()
        assert rev.wait_face_search(30)
        assert detector.calls == 4
        assert rev.face_boxes(photos["a.jpg"]["id"])["estado"] == "ok"


@pytest.mark.parametrize(
    "shape", [(600, 900), (900, 600)], ids=["deitada", "em-pe"]
)  # (height, width)
@pytest.mark.parametrize(
    "change",
    [
        {"rotate_deg": 0.0, "crop": [0.1, 0.2, 0.9, 0.95]},
        {"rotate_deg": 7.0, "crop": None},
        {"rotate_deg": -12.0, "crop": [0.2, 0.2, 0.85, 0.8]},
    ],
    ids=["corte", "giro", "giro-e-corte"],
)
def test_a_box_follows_crop_and_turn(shape, change):
    height, width = shape
    box = {"x": 0.55, "y": 0.35, "w": 0.1, "h": 0.15, "score": 0.9}
    picture = np.zeros((height, width, 3), dtype=np.float32)
    picture[
        round(box["y"] * height) : round((box["y"] + box["h"]) * height),
        round(box["x"] * width) : round((box["x"] + box["w"]) * width),
    ] = 1.0
    shown = geometry.apply(picture, change)
    ys, xs = np.nonzero(shown[..., 0] > 0.5)
    (got,) = alerts.faces_as_shown([box], change, width, height)
    h, w = shown.shape[:2]
    expected = (xs.min() / w, ys.min() / h, (xs.max() + 1) / w, (ys.max() + 1) / h)
    found = (got["x"], got["y"], got["x"] + got["w"], got["y"] + got["h"])
    assert found == pytest.approx(expected, abs=0.008)
    assert got["score"] == 0.9


def test_a_box_cut_away_is_not_shown_and_no_geometry_changes_nothing():
    box = {"x": 0.05, "y": 0.05, "w": 0.05, "h": 0.05, "score": 0.9}
    assert alerts.faces_as_shown([box], None, 900, 600) == [box]
    away = {"rotate_deg": 0.0, "crop": [0.5, 0.5, 1.0, 1.0]}
    assert alerts.faces_as_shown([box], away, 900, 600) == []


@pytest.mark.parametrize("broken", ["ausente", "corrompido"])
def test_without_a_good_model_the_session_opens_and_says_so(tmp_path, monkeypatch, broken):
    model = tmp_path / "modelo.onnx"
    if broken == "corrompido":
        data = bytearray(alerts.MODEL_FILE.read_bytes())
        data[-1] ^= 1
        model.write_bytes(bytes(data))
    monkeypatch.delenv("FOTOLOTE_YUNET_MODEL", raising=False)
    monkeypatch.setattr(alerts, "MODEL_FILE", model)
    source = folder(tmp_path)
    db = tmp_path / "db" / "s.sqlite"
    with session.create_session(db, source) as rev:
        photo = by_name(rev)["a.jpg"]
        assert rev.face_boxes(photo["id"]) == {"estado": "indisponivel", "caixas": []}
        assert rev.get_state()["rostos"] == {"estado": "indisponivel", "feitas": 0, "total": 3}
        rev.start_face_search()
        assert rev.wait_face_search(5)
    assert rows(db, "SELECT COUNT(*) FROM photo_faces") == [(0,)]


def test_migration_13_to_14_keeps_a_copy_and_old_sessions_are_searched(tmp_path):
    source = folder(tmp_path)
    db = tmp_path / "db" / "s.sqlite"
    session.create_session(db, source).close()
    before = recipes(db)
    with closing(sqlite3.connect(db)) as conn, conn:  # the database of the version before
        conn.execute("DROP TABLE photo_faces")
        conn.execute("DROP TABLE camera_clock")
        conn.execute("PRAGMA user_version = 13")
    with session.load_session(db) as rev:
        assert rows(db, "PRAGMA user_version") == [(14,)]
        assert [r[1] for r in rows(db, "PRAGMA table_info(camera_clock)")] == [
            "session_id",
            "camera",
            "seconds",
        ]
        assert rev.get_state()["rostos"] == {"estado": "procurando", "feitas": 0, "total": 3}
        marks = (rev.saved_info(), by_name(rev)["a.jpg"]["revision_number"])
        rev.start_face_search()
        assert rev.wait_face_search(30)
        assert rev.get_state()["rostos"] == {"estado": "ok", "feitas": 3, "total": 3}
        assert (rev.saved_info(), by_name(rev)["a.jpg"]["revision_number"]) == marks
    assert recipes(db) == before
    backup = db.with_name(db.name + ".v13.bak")
    assert rows(backup, "PRAGMA user_version") == [(13,)]
    assert rows(backup, "SELECT name FROM sqlite_master WHERE name = 'photo_faces'") == []
    back = tmp_path / "volta.sqlite"  # going back: the copy is the database of before
    shutil.copyfile(backup, back)
    assert rows(back, "PRAGMA integrity_check") == [("ok",)]
    assert recipes(back) == before


def test_tiny_boxes_are_dropped_and_at_most_200_are_kept():
    class Many:
        def detect_rgb(self, image):
            tiny = {"x": 0.1, "y": 0.1, "w": 0.009, "h": 0.05, "score": 1.0}
            one = {"x": 0.2, "y": 0.2, "w": 0.02, "h": 0.03, "score": 0.7}
            return [tiny] + [dict(one) for _ in range(250)]

    found = alerts.find_faces(np.zeros((683, 1024, 3), dtype=np.uint8), Many())
    assert found["estado"] == "ok"
    assert len(found["caixas"]) == 200
    assert min(b["w"] for b in found["caixas"]) == 0.02


def test_a_detector_that_breaks_records_a_failure():
    class Broken:
        def detect_rgb(self, image):
            raise RuntimeError("x")

    found = alerts.find_faces(np.zeros((683, 1024, 3), dtype=np.uint8), Broken())
    assert found == {"estado": "falha", "caixas": []}


def test_the_thumbnail_is_the_same_and_the_picture_for_faces_has_1024(tmp_path):
    path = tmp_path / "a.jpg"
    write_photo(path, face=(0.3, 0.5, 0.1), size=(6000, 4000))
    with features.face_views() as views:
        with_view = features.linear_thumbnail(path, "jpeg")
    assert np.array_equal(with_view, features.linear_thumbnail(path, "jpeg"))
    (view,) = views
    assert view.dtype == np.uint8 and view.shape == (683, 1024, 3)


def test_a_nef_gives_both_from_the_half_size(tmp_path, monkeypatch):
    class Raw:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return None

        def postprocess(self, **params):
            assert params["half_size"]
            return np.full((2008, 3008, 3), 30000, dtype=np.uint16)

    reads = []
    monkeypatch.setattr(features.rawpy, "imread", lambda source: reads.append(1) or Raw())
    with features.face_views() as views:
        thumb = features.linear_thumbnail(io.BytesIO(b"nef"), "nef")
    assert reads == [1] and max(thumb.shape) <= 256
    (view,) = views
    assert view.dtype == np.uint8 and 768 < view.shape[1] <= 1024
    assert abs(int(view[0, 0, 0]) - 179) <= 1  # linear 0.4578 in sRGB


def test_a_photo_repaired_later_is_searched(tmp_path):
    source = folder(tmp_path)
    whole = (source / "a.jpg").read_bytes()
    (source / "a.jpg").write_bytes(b"\xff\xd8 incompleto")
    db = tmp_path / "db" / "s.sqlite"
    with session.create_session(db, source) as rev:
        photo = by_name(rev)["a.jpg"]
        assert not photo["readable"]
        (source / "a.jpg").write_bytes(whole)
        rev.retry_read()
        assert rev.face_boxes(photo["id"])["estado"] == "ok"


def test_the_server_searches_the_session_it_receives(tmp_path, monkeypatch):
    from fotolote import web

    asked = []
    monkeypatch.setattr(session.ReviewSession, "start_face_search",
                        lambda self, **kwargs: asked.append(self.session_id))  # fmt: skip
    source = folder(tmp_path)
    server = web.create_server(tmp_path / "db" / "s.sqlite", tmp_path / "cache")
    try:
        rev = server.open_new_session(source)
        assert asked == [rev.session_id]
    finally:
        server.server_close()


def test_selftest_finds_a_face_with_the_real_detector(tmp_path):
    assert selftest.run(tmp_path) == 0
    result = json.loads((tmp_path / selftest.RESULT_NAME).read_text(encoding="utf-8"))
    assert result["passos"]["rosto"] is True


def forget_faces(db):
    """A session made before the detector: nothing was searched."""
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("DELETE FROM photo_faces")


def test_photos_that_cannot_be_read_stay_pending_and_are_searched_later(tmp_path):
    source = folder(tmp_path)
    db = tmp_path / "db" / "s.sqlite"
    session.create_session(db, source).close()
    forget_faces(db)
    with session.load_session(db) as rev:
        source.rename(source.with_name("longe"))
        rev.start_face_search()
        assert rev.wait_face_search(30)
        pending = {"estado": "procurando", "feitas": 0, "total": 3}
        assert rev.get_state()["rostos"] == pending
        source.with_name("longe").rename(source)
        assert rev.get_state()["rostos"] == pending
        rev.start_face_search()
        assert rev.wait_face_search(30)
        assert rev.get_state()["rostos"] == {"estado": "ok", "feitas": 3, "total": 3}


class Failing:
    """A detector that raises, on every photo or only on the first one."""

    def __init__(self, only_first=False):
        self.only_first, self.calls = only_first, 0

    def detect_rgb(self, image):
        self.calls += 1
        if not self.only_first or self.calls == 1:
            raise RuntimeError("x")
        return []


def test_a_detector_that_fails_on_every_photo_is_unavailable(tmp_path):
    source = folder(tmp_path)
    db = tmp_path / "db" / "s.sqlite"
    down = {"estado": "indisponivel", "feitas": 0, "total": 3}
    with session.create_session(db, source, detector=Failing()) as rev:
        assert rev.get_state()["rostos"] == down
    forget_faces(db)
    with session.load_session(db, detector=Failing()) as rev:
        rev.start_face_search()
        assert rev.wait_face_search(30)
        assert rev.get_state()["rostos"] == down
    with session.load_session(db) as rev:  # a detector that works searches the failures again
        rev.start_face_search()
        assert rev.wait_face_search(30)
        assert rev.get_state()["rostos"] == {"estado": "ok", "feitas": 3, "total": 3}


def test_one_failed_photo_does_not_keep_the_session_searching(tmp_path):
    with session.create_session(
        tmp_path / "db" / "s.sqlite", folder(tmp_path), detector=Failing(only_first=True)
    ) as rev:
        assert rev.get_state()["rostos"] == {"estado": "ok", "feitas": 2, "total": 3}


def test_an_unavailable_detector_is_a_failure_not_a_photo_without_faces():
    class Gone:
        available = False

        def detect(self, linear):
            return []

    found = alerts.find_faces(np.zeros((683, 1024, 3), dtype=np.uint8), Gone())
    assert found == {"estado": "falha", "caixas": []}


class OneBox:
    """The same box on every photo."""

    def detect_rgb(self, image):
        return [{"x": 0.2, "y": 0.2, "w": 0.4, "h": 0.4, "score": 0.9}]


def burst(tmp_path):
    source = tmp_path / "rajada"
    for i in range(3):
        write_photo(source / f"r{i}.jpg", face=(0.5, 0.5, 0.2), second=i)
    db = tmp_path / "db" / "s.sqlite"
    return source, db


def watch_measures(monkeypatch):
    from fotolote import stacks

    boxes, real = [], stacks.measure
    monkeypatch.setattr(stacks, "measure", lambda t, box=None: boxes.append(box) or real(t, box))
    return boxes


def settle(manager, rev):
    for _ in range(600):
        if manager.status(rev)["estado"] != "calculando":
            return manager.status(rev)["estado"]
        time.sleep(0.05)
    raise AssertionError("a busca de parecidas não terminou")


@pytest.mark.parametrize("asked", [False, True], ids=["preparada", "pedida"])
def test_stacks_are_measured_with_the_boxes_once_the_search_ends(tmp_path, monkeypatch, asked):
    source, db = burst(tmp_path)
    session.create_session(db, source, detector=OneBox()).close()
    forget_faces(db)
    measured = watch_measures(monkeypatch)
    manager = session.StackManager()
    with session.load_session(db, detector=OneBox()) as rev:
        if asked:  # her own search, still running when the faces arrive
            held, real = threading.Event(), manager._store
            monkeypatch.setattr(manager, "_store", lambda *a: held.wait(30) and real(*a))
            manager.build(rev)
        else:
            manager.prepare(rev)
            assert settle(manager, rev) == "pronta"
        for _ in range(600):
            if len(measured) >= 3:
                break
            time.sleep(0.05)
        assert measured == [None] * 3
        (pile,) = rev.get_stacks()["pilhas"] if not asked else [None]
        if pile:
            rev.choose_in_stack(pile["id"], pile["fotos"][2]["id"])
        rev.start_face_search(after=lambda: manager.refresh(rev))
        assert rev.wait_face_search(30)
        if asked:
            held.set()
        for _ in range(600):
            if len(measured) >= 6 and manager.status(rev)["estado"] == "pronta":
                break
            time.sleep(0.05)
        assert measured[3:] == [measured[3]] * 3
        assert measured[3]["w"] == 0.4
        assert not rev.stack_outdated()
        if pile:
            (after,) = rev.get_stacks()["pilhas"]
            assert [f["id"] for f in after["fotos"] if f["confirmada"]] == [pile["fotos"][2]["id"]]
        manager.shutdown()


def test_stacks_measured_before_the_boxes_are_redone_in_the_next_opening(tmp_path):
    source, db = burst(tmp_path)
    session.create_session(db, source, detector=OneBox()).close()
    forget_faces(db)
    manager = session.StackManager()
    with session.load_session(db, detector=OneBox()) as rev:
        manager.prepare(rev)
        assert settle(manager, rev) == "pronta"
        assert not rev.stack_outdated()
        rev.start_face_search()  # closed before anyone measured again
        assert rev.wait_face_search(30)
        assert rev.stack_outdated()
    manager.shutdown()


def test_the_server_measures_again_when_the_search_ends(tmp_path, monkeypatch):
    from fotolote import web

    source, db = burst(tmp_path)
    session.create_session(db, source, detector=OneBox()).close()
    forget_faces(db)
    server = web.create_server(db, tmp_path / "cache", detector=OneBox())
    refreshed = []
    try:
        monkeypatch.setattr(server.stacks, "refresh", lambda rev: refreshed.append(rev.session_id))
        rev = server.get_session(None)
        assert rev.wait_face_search(30)
        assert refreshed == [rev.session_id]
    finally:
        server.server_close()


def test_the_alert_card_never_searches_the_thumbnail_again(tmp_path):
    source = folder(tmp_path)
    detector = Counting()
    with session.create_session(tmp_path / "db" / "s.sqlite", source, detector=detector) as rev:
        photo = by_name(rev)["c.jpg"]["id"]
        with rev._conn:
            rev._conn.execute(
                "UPDATE sources SET alerts_json = ? WHERE id = ?",
                (json.dumps([alerts.ALERT_CLIPPED_WHITE, alerts.ALERT_DARK_FACE]), photo),
            )
        rev.photo_alerts(photo)
        assert detector.calls == 3


def test_the_environment_does_not_choose_the_model(tmp_path, monkeypatch):
    monkeypatch.setenv("FOTOLOTE_YUNET_MODEL", str(tmp_path / "outro.onnx"))
    detector = alerts.YuNetFaceDetector()
    assert detector.available
    assert detector._model_path == alerts.MODEL_FILE
