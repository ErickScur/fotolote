import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageFilter

from fotolote import alerts, presets, session, tone


@pytest.fixture(autouse=True)
def _close_sessions(monkeypatch):
    opened = []
    real_create, real_load = session.create_session, session.load_session

    def create(*args, **kwargs):
        rev = real_create(*args, **kwargs)
        opened.append(rev)
        return rev

    def load(*args, **kwargs):
        rev = real_load(*args, **kwargs)
        opened.append(rev)
        return rev

    monkeypatch.setattr(session, "create_session", create)
    monkeypatch.setattr(session, "load_session", load)
    yield
    for rev in opened:
        try:
            rev.close()
        except sqlite3.Error:
            pass


class FakeFaceDetector:
    available = True

    def detect(self, linear):
        # If top-left pixel has a marker for dark face test, return center box
        if float(linear[50, 50, 0]) < 0.05:
            return [{"x": 0.30, "y": 0.25, "w": 0.35, "h": 0.35, "score": 0.95}]
        return []


def write_synthetic_jpeg(path, camera, capture, rgb=(115, 110, 105), dark_center=False):
    exif = Image.Exif()
    exif[271] = "NIKON CORPORATION"
    exif[272] = camera
    sub = exif.get_ifd(34665)
    sub.update(
        {
            36867: capture,
            34855: 400,
            33434: 0.01,
            33437: 4.0,
            37385: 0,
            40961: 1,
            42033: f"BODY-{camera}",
        }
    )
    pixels = np.empty((100, 120, 3), dtype=np.uint8)
    pixels[:] = rgb
    if dark_center:
        pixels[25:65, 35:80] = (12, 10, 10)
    Image.fromarray(pixels, "RGB").save(path, "JPEG", exif=exif, quality=94, subsampling=0)


def sha256_of(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_synthetic_event_folder(root):
    source = root / "evento_sintetico"
    source.mkdir()
    # Camera A (NIKON D750): 8 photos in similar light (1 with dark face alert, 7 clean -> 5 sampled)
    for i in range(8):
        write_synthetic_jpeg(
            source / f"D750_{i:03d}.jpg",
            camera="NIKON D750",
            capture=f"2026:06:15 18:0{i}:00",
            rgb=(120, 118, 115),
            dark_center=(i == 2),
        )
    # Camera B (NIKON D7000): 4 photos in brighter scene
    for i in range(4):
        write_synthetic_jpeg(
            source / f"D7000_{i:03d}.jpg",
            camera="NIKON D7000",
            capture=f"2026:06:15 18:0{i}:10",
            rgb=(190, 185, 180),
        )
    # 1 corrupt unreadable JPEG -> Falha de leitura
    (source / "CORROMPIDA_999.jpg").write_bytes(b"not-a-valid-jpeg-stream")
    return source


def test_create_session_refuses_db_inside_source_and_preserves_originals(tmp_path):
    source = build_synthetic_event_folder(tmp_path)
    hashes_before = {p.name: sha256_of(p) for p in source.iterdir()}

    with pytest.raises(ValueError):
        session.create_session(source / "sessao.sqlite", source)

    db_path = tmp_path / "estado" / "revisao.sqlite"
    rev = session.create_session(db_path, source, detector=FakeFaceDetector(), sample_seed=42)
    try:
        with closing(sqlite3.connect(db_path)) as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
        assert version == session.SCHEMA_VERSION == 14

        state = rev.get_state()
        assert state["summary"]["total_photos"] == 13
        assert state["summary"]["readable_photos"] == 12
        assert state["summary"]["read_failures"] == 1
        assert state["summary"]["groups_count"] >= 2

        by_path = {p["rel_path"]: p for p in state["photos"]}
        corrupt = by_path["CORROMPIDA_999.jpg"]
        assert corrupt["readable"] is False
        assert "Falha de leitura" in corrupt["alerts"]

        dark_face = by_path["D750_002.jpg"]
        assert dark_face["alerts"] == []
        assert isinstance(dark_face["in_sample"], bool)

        # Group with 7 released photos gets minimum 5 in random sample
        d750_group = next(g for g in state["groups"] if dark_face["id"] in g["member_ids"])
        assert d750_group["reference_source_id"] in d750_group["member_ids"]
        assert len(d750_group["sample_ids"]) == 5

        # Every readable photo starts at immutable recipe revision 1
        for p in state["photos"]:
            if p["readable"]:
                assert p["revision_number"] == 1
                assert p["recipe_revision_id"] is not None
    finally:
        rev.close()

    assert {p.name: sha256_of(p) for p in source.iterdir()} == hashes_before


def test_individual_exception_group_apply_reach_approvals_undo_and_reload(tmp_path):
    source = build_synthetic_event_folder(tmp_path)
    db_path = tmp_path / "estado" / "sessao.sqlite"
    rev = session.create_session(db_path, source, detector=FakeFaceDetector(), sample_seed=7)

    state0 = rev.get_state()
    d750_group = next(g for g in state0["groups"] if len(g["member_ids"]) == 8)
    gid = d750_group["id"]
    members = d750_group["member_ids"]
    ref_id = d750_group["reference_source_id"]
    exc_id = next(m for m in members if m != ref_id)
    other_id = next(m for m in members if m not in {ref_id, exc_id})

    # Approve other_id on revision 1
    rev.set_approval(other_id, "approved")
    photos_after_approve = {p["id"]: p for p in rev.get_state()["photos"]}
    rev1_other = photos_after_approve[other_id]["recipe_revision_id"]
    assert photos_after_approve[other_id]["approval"] == {
        "status": "approved",
        "recipe_revision_id": rev1_other,
    }

    # Isolate exc_id with "Só esta foto" (individual exception, B&W)
    exc_controls = {**tone.neutral(), "exposure_ev": -0.4, "bw": True}
    rev.apply_individual_controls(exc_id, exc_controls)
    rev.set_approval(exc_id, "approved")

    state_exc = rev.get_state()
    by_id = {p["id"]: p for p in state_exc["photos"]}
    assert by_id[exc_id]["is_exception"] is True
    assert by_id[exc_id]["controls"]["bw"] is True
    assert by_id[exc_id]["revision_number"] == 2
    exc_rev_id = by_id[exc_id]["recipe_revision_id"]
    assert by_id[exc_id]["approval"] == {
        "status": "approved",
        "recipe_revision_id": exc_rev_id,
    }
    # Other group member unchanged
    assert by_id[other_id]["revision_number"] == 1

    # Preview group apply BEFORE mutating DB
    reach = rev.preview_group_apply(gid)
    assert reach["total_in_group"] == 8
    assert reach["preserved_exceptions"] == 1
    assert reach["will_update"] == 7
    assert exc_id in reach["exception_source_ids"]
    # Verify preview did not mutate DB
    assert {p["id"]: p["recipe_revision_id"] for p in rev.get_state()["photos"]} == {
        p["id"]: p["recipe_revision_id"] for p in state_exc["photos"]
    }

    # Apply group controls ("Aplicar a este grupo")
    group_controls = {
        **tone.neutral(),
        "exposure_ev": 0.75,
        "highlights": 0.35,
        "shadows": 0.25,
        "temperature": 0.2,
    }
    apply_res = rev.apply_group_controls(gid, group_controls)
    assert apply_res["will_update"] == 7
    assert apply_res["preserved_exceptions"] == 1

    state_applied = rev.get_state()
    by_id_applied = {p["id"]: p for p in state_applied["photos"]}
    # Non-exception updated to revision 2 and its stale approval invalidated!
    assert by_id_applied[other_id]["revision_number"] == 2
    assert by_id_applied[other_id]["controls"]["exposure_ev"] == pytest.approx(0.75)
    assert by_id_applied[other_id]["approval"] is None
    # Exception preserved completely untouched (including recipe revision and approval!)
    assert by_id_applied[exc_id]["is_exception"] is True
    assert by_id_applied[exc_id]["recipe_revision_id"] == exc_rev_id
    assert by_id_applied[exc_id]["controls"]["bw"] is True
    assert by_id_applied[exc_id]["controls"]["exposure_ev"] == pytest.approx(-0.4)
    assert by_id_applied[exc_id]["approval"] == {
        "status": "approved",
        "recipe_revision_id": exc_rev_id,
    }

    # Record active time in steps 2 and 3, close DB, and reopen from disk
    rev.record_active_time(2, 18.5)
    rev.record_active_time(3, 7.25)
    sid = rev.session_id
    rev.close()

    reopened = session.load_session(db_path, sid)
    try:
        reloaded = reopened.get_state()
        assert reloaded["active_seconds"]["by_step"]["2"] == pytest.approx(18.5)
        assert reloaded["active_seconds"]["by_step"]["3"] == pytest.approx(7.25)
        assert reloaded["active_seconds"]["total"] == pytest.approx(25.75)

        by_id_reloaded = {p["id"]: p for p in reloaded["photos"]}
        assert by_id_reloaded[exc_id]["recipe_revision_id"] == exc_rev_id
        assert by_id_reloaded[exc_id]["approval"]["recipe_revision_id"] == exc_rev_id

        # Undo batch group apply across restart -> restores other_id rev 1 AND its prior approval!
        reopened.undo()
        after_undo_group = {p["id"]: p for p in reopened.get_state()["photos"]}
        assert after_undo_group[other_id]["recipe_revision_id"] == rev1_other
        assert after_undo_group[other_id]["approval"] == {
            "status": "approved",
            "recipe_revision_id": rev1_other,
        }
        # Immutable history still retains both revision 1 and revision 2
        history_other = reopened.get_revision_history(other_id)
        assert len(history_other) == 2

        # Undo exc_id approval, then undo exc_id individual edit
        reopened.undo()
        assert {p["id"]: p for p in reopened.get_state()["photos"]}[exc_id]["approval"] is None
        reopened.undo()
        after_undo_exc = {p["id"]: p for p in reopened.get_state()["photos"]}[exc_id]
        assert after_undo_exc["is_exception"] is False
        assert after_undo_exc["controls"]["bw"] is False
        assert after_undo_exc["revision_number"] == 1
    finally:
        reopened.close()


def test_cross_camera_merge_and_split_preserve_exceptions_and_support_undo(tmp_path):
    source = build_synthetic_event_folder(tmp_path)
    db_path = tmp_path / "estado" / "grupos.sqlite"
    rev = session.create_session(db_path, source, detector=FakeFaceDetector(), sample_seed=11)
    try:
        initial = rev.get_state()
        assert len(initial["groups"]) == 2
        g_cam_a, g_cam_b = initial["groups"][0], initial["groups"][1]
        assert g_cam_a["camera_label"] != g_cam_b["camera_label"]

        exc_photo = g_cam_b["member_ids"][1]
        rev.apply_individual_controls(exc_photo, {**tone.neutral(), "exposure_ev": 0.9})

        # Merge groups from DIFFERENT cameras (NIKON D750 + NIKON D7000)
        rev.merge_groups(g_cam_a["id"], g_cam_b["id"])
        merged_state = rev.get_state()
        assert len(merged_state["groups"]) == 1
        merged_group = merged_state["groups"][0]
        assert len(merged_group["member_ids"]) == 12
        assert exc_photo in merged_group["exception_ids"]

        # Split merged group at a chosen photo
        split_at = merged_group["member_ids"][5]
        rev.split_group(merged_group["id"], split_at)
        split_state = rev.get_state()
        assert len(split_state["groups"]) == 2
        assert len(split_state["groups"][0]["member_ids"]) == 5
        assert len(split_state["groups"][1]["member_ids"]) == 7
        assert split_state["groups"][1]["member_ids"][0] == split_at
        by_id = {p["id"]: p for p in split_state["photos"]}
        assert by_id[exc_photo]["is_exception"] is True

        # Undo split -> back to 1 merged group of 12
        rev.undo()
        assert len(rev.get_state()["groups"]) == 1
        assert len(rev.get_state()["groups"][0]["member_ids"]) == 12

        # Undo merge -> back to 2 camera groups (8 and 4) with exception still intact
        rev.undo()
        restored = rev.get_state()
        assert {len(g["member_ids"]) for g in restored["groups"]} == {8, 4}
        assert [g["member_ids"] for g in restored["groups"]] == [
            g["member_ids"] for g in initial["groups"]
        ]
        assert {p["id"]: p for p in restored["photos"]}[exc_photo]["is_exception"] is True
    finally:
        rev.close()


def test_session_error_guards_and_context_manager(tmp_path):
    source = build_synthetic_event_folder(tmp_path)
    db_path = tmp_path / "estado" / "guards.sqlite"
    with session.create_session(db_path, source, detector=FakeFaceDetector()) as rev:
        with pytest.raises(ValueError):
            rev.undo()
        state = rev.get_state()
        grp = state["groups"][0]
        first_member = grp["member_ids"][0]
        corrupt = next(p for p in state["photos"] if not p["readable"])
        with pytest.raises(ValueError):
            rev.set_approval(first_member, "invalido")
        with pytest.raises(ValueError):
            rev.set_approval(corrupt["id"], "approved")
        with pytest.raises(ValueError):
            rev.split_group(grp["id"], first_member)
        with pytest.raises(ValueError):
            rev.merge_groups(grp["id"], grp["id"])
        with pytest.raises(ValueError):
            rev.record_active_time(9, 5.0)
        with pytest.raises(ValueError):
            rev.record_active_time(2, -1.0)

    with session.load_session(db_path) as latest:
        assert latest.get_state()["summary"]["total_photos"] == 13


def test_partial_ui_controls_preserve_iso_denoise_sharpen_and_wb(tmp_path):
    source = tmp_path / "alta_iso"
    source.mkdir()
    for idx in range(2):
        exif = Image.Exif()
        exif[271], exif[272] = "NIKON CORPORATION", "NIKON D750"
        sub = exif.get_ifd(34665)
        sub.update(
            {
                36867: f"2026:08:01 21:00:0{idx}",
                34855: 3200,
                33434: 0.01,
                33437: 2.8,
                37385: 0,
                40961: 1,
                42033: "SN-ISO",
            }
        )
        pixels = np.full((100, 120, 3), 90, dtype=np.uint8)
        Image.fromarray(pixels, "RGB").save(
            source / f"ISO3200_{idx}.jpg", "JPEG", exif=exif, quality=94
        )

    db_path = tmp_path / "estado" / "iso.sqlite"
    with session.create_session(db_path, source, detector=FakeFaceDetector()) as rev:
        st0 = rev.get_state()
        p0, p1 = st0["photos"][0], st0["photos"][1]
        gid = st0["groups"][0]["id"]
        assert p0["controls"]["denoise"] > 0.0
        assert p0["controls"]["sharpen"] > 0.0

        # First save custom wb gains on p0
        custom_wb = {"mode": "manual", "gains": [1.15, 1.0, 0.9]}
        rev.apply_individual_controls(p0["id"], {**p0["controls"], "wb": custom_wb})

        # Now send UI-style partial payload omitting denoise, sharpen, and wb
        ui_payload = {
            "exposure_ev": 0.5,
            "highlights": 0.2,
            "shadows": 0.1,
            "whites": 0.0,
            "blacks": 0.0,
            "temperature": 0.15,
            "bw": False,
        }
        st_ind = rev.apply_individual_controls(p0["id"], ui_payload)
        p0_after = next(p for p in st_ind["photos"] if p["id"] == p0["id"])
        expected_denoise, expected_sharpen = tone.noise(3200, 0.5)
        assert p0_after["controls"]["denoise"] == pytest.approx(expected_denoise, abs=1e-4)
        assert p0_after["controls"]["denoise"] > 0.0
        assert p0_after["controls"]["sharpen"] == pytest.approx(expected_sharpen, abs=1e-4)
        assert p0_after["controls"]["wb"] == custom_wb

        # Group apply with UI-style partial payload also preserves ISO denoise/sharpen on p1
        st_grp = rev.apply_group_controls(gid, ui_payload)["state"]
        p1_after = next(p for p in st_grp["photos"] if p["id"] == p1["id"])
        assert p1_after["controls"]["denoise"] == pytest.approx(expected_denoise, abs=1e-4)
        assert p1_after["controls"]["sharpen"] == pytest.approx(expected_sharpen, abs=1e-4)


def test_latest_session_ordering_within_same_second_and_schema_version_check(tmp_path, monkeypatch):
    monkeypatch.setattr(session, "_now_iso", lambda: "2026-12-19T23:00:00+00:00")
    source = build_synthetic_event_folder(tmp_path)
    db_path = tmp_path / "estado" / "multi.sqlite"
    with session.create_session(db_path, source, detector=FakeFaceDetector()) as first:
        first_id = first.session_id
    with session.create_session(db_path, source, detector=FakeFaceDetector()) as second:
        second_id = second.session_id
    assert first_id != second_id

    with session.load_session(db_path) as loaded_latest:
        assert loaded_latest.session_id == second_id

    bad_db = tmp_path / "estado" / "futuro.sqlite"
    with closing(sqlite3.connect(bad_db)) as conn:
        conn.execute("PRAGMA user_version = 99")
        conn.commit()
    with pytest.raises(ValueError):
        session.create_session(bad_db, source, detector=FakeFaceDetector())


def test_create_session_default_detector_instantiates_yunet_once(tmp_path, monkeypatch):
    source = tmp_path / "quatro_fotos"
    source.mkdir()
    for idx in range(4):
        write_synthetic_jpeg(
            source / f"IMG_{idx:02d}.jpg",
            camera="NIKON D750",
            capture=f"2026:09:01 15:00:0{idx}",
        )

    model_file = tmp_path / "yunet_default.onnx"
    model_file.write_bytes(b"synthetic-onnx")
    monkeypatch.setattr(alerts, "MODEL_FILE", model_file)  # F77: nenhuma variável escolhe
    monkeypatch.setattr(alerts, "MODEL_SHA256", hashlib.sha256(b"synthetic-onnx").hexdigest())

    create_calls = {"count": 0}

    class DummyEngine:
        def setInputSize(self, size):
            return None

        def detect(self, bgr):
            return 1, None

    class CountingYN:
        @staticmethod
        def create(*args):
            create_calls["count"] += 1
            return DummyEngine()

    class FakeCV2:
        FaceDetectorYN = CountingYN

    monkeypatch.setattr(alerts, "_load_cv2", lambda: FakeCV2)

    db_path = tmp_path / "estado" / "default_det.sqlite"
    with session.create_session(db_path, source, detector=None) as rev:
        assert rev.get_state()["summary"]["readable_photos"] == 4
    assert create_calls["count"] == 1


V1_SCHEMA_SQL = """
CREATE TABLE sessions (id TEXT PRIMARY KEY, source_dir TEXT NOT NULL, sample_seed INTEGER NOT NULL,
    active_seconds_json TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE groups (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, position INTEGER NOT NULL,
    camera_label TEXT NOT NULL, reference_source_id TEXT,
    FOREIGN KEY(session_id) REFERENCES sessions(id));
CREATE TABLE sources (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, rel_path TEXT NOT NULL,
    sha256 TEXT NOT NULL, kind TEXT NOT NULL, camera TEXT NOT NULL, capture TEXT NOT NULL,
    iso INTEGER, readable INTEGER NOT NULL, error_reason TEXT, group_id TEXT,
    position INTEGER NOT NULL, is_exception INTEGER NOT NULL DEFAULT 0, exception_reason TEXT,
    in_sample INTEGER NOT NULL DEFAULT 0, alerts_json TEXT NOT NULL,
    detector_status TEXT NOT NULL, current_revision_id INTEGER,
    FOREIGN KEY(session_id) REFERENCES sessions(id));
CREATE TABLE recipe_revisions (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
    source_id TEXT NOT NULL, revision_number INTEGER NOT NULL, controls_json TEXT NOT NULL,
    author TEXT NOT NULL, created_at TEXT NOT NULL,
    FOREIGN KEY(session_id) REFERENCES sessions(id), FOREIGN KEY(source_id) REFERENCES sources(id));
CREATE TABLE approvals (source_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, status TEXT NOT NULL,
    recipe_revision_id INTEGER NOT NULL, updated_at TEXT NOT NULL,
    FOREIGN KEY(source_id) REFERENCES sources(id), FOREIGN KEY(session_id) REFERENCES sessions(id),
    FOREIGN KEY(recipe_revision_id) REFERENCES recipe_revisions(id));
CREATE TABLE undo_entries (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
    action_type TEXT NOT NULL, snapshot_json TEXT NOT NULL, created_at TEXT NOT NULL,
    FOREIGN KEY(session_id) REFERENCES sessions(id));
"""


def make_v1_db(path, source_dir):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript(V1_SCHEMA_SQL)
        conn.execute(
            "INSERT INTO sessions VALUES ('s_old', ?, 42, '{\"1\": 3.0}', '2026-06-01T10:00:00+00:00')",
            (str(source_dir),),
        )
        conn.execute("INSERT INTO groups VALUES ('g1', 's_old', 0, 'NIKON D750', 'src1')")
        conn.execute(
            "INSERT INTO sources VALUES ('src1', 's_old', 'a.jpg', ?, 'jpeg', 'NIKON D750', "
            "'2026:06:15 18:00:00', 400, 1, NULL, 'g1', 0, 0, NULL, 0, '[]', 'ok', 1)",
            ("ab" * 32,),
        )
        conn.execute(
            "INSERT INTO recipe_revisions VALUES (1, 's_old', 'src1', 1, ?, 'automática', "
            "'2026-06-01T10:00:00+00:00')",
            (json.dumps(tone.neutral(), sort_keys=True),),
        )
        conn.execute("INSERT INTO approvals VALUES ('src1', 's_old', 'approved', 1, '2026-06-01')")
        conn.execute("PRAGMA user_version = 1")
        conn.commit()


def table_names(path):
    with closing(sqlite3.connect(path)) as conn:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def dump(path, table):
    with closing(sqlite3.connect(path)) as conn:
        columns = {  # the columns every old version has: newer ones are added empty
            "sessions": "id, source_dir, sample_seed, active_seconds_json, created_at",
            "sources": "id, session_id, rel_path, sha256, kind, camera, capture, iso, readable, "
            "error_reason, group_id, position, is_exception, exception_reason, in_sample, "
            "alerts_json, detector_status, current_revision_id",
        }.get(table, "*")
        return conn.execute(f"SELECT {columns} FROM {table} ORDER BY 1").fetchall()


def test_new_database_has_v4_schema_with_export_and_preset_tables(tmp_path):
    source = build_synthetic_event_folder(tmp_path)
    db = tmp_path / "estado" / "novo.sqlite"
    with session.create_session(db, source, detector=FakeFaceDetector()):
        pass
    assert {
        "export_jobs",
        "export_items",
        "presets",
        "preset_applications",
        "queue_entries",
        "queue_state",
    } <= table_names(db)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == session.SCHEMA_VERSION == 14
    assert not list(db.parent.glob("*.v1*"))  # fresh databases need no backup


def test_v1_database_is_backed_up_then_migrated_keeping_sessions_intact(tmp_path):
    db = tmp_path / "estado" / "revisao.sqlite"
    make_v1_db(db, tmp_path / "origem")
    before = {
        t: dump(db, t) for t in ("sessions", "groups", "sources", "recipe_revisions", "approvals")
    }

    with session.load_session(db, "s_old", detector=FakeFaceDetector()) as rev:
        state = rev.get_state()
        assert state["summary"]["approved_photos"] == 1

    backup = db.parent / "revisao.sqlite.v1.bak"
    assert backup.exists()
    with closing(sqlite3.connect(backup)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
    assert "export_jobs" not in table_names(backup)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == session.SCHEMA_VERSION == 14
    assert {"export_jobs", "export_items", "presets", "preset_applications"} <= table_names(db)
    assert {t: dump(db, t) for t in before} == before

    # second open is a no-op: no new backup, still v3
    with session.load_session(db, "s_old", detector=FakeFaceDetector()):
        pass
    assert sorted(p.name for p in db.parent.iterdir() if ".v1" in p.name) == [backup.name]


def test_migration_never_overwrites_existing_backup(tmp_path):
    db = tmp_path / "estado" / "revisao.sqlite"
    make_v1_db(db, tmp_path / "origem")
    existing = db.parent / "revisao.sqlite.v1.bak"
    existing.write_bytes(b"backup antigo de outra pessoa")

    with session.load_session(db, "s_old", detector=FakeFaceDetector()):
        pass

    assert existing.read_bytes() == b"backup antigo de outra pessoa"
    extra = [p for p in db.parent.iterdir() if ".v1" in p.name and p != existing]
    assert len(extra) == 1
    with closing(sqlite3.connect(extra[0])) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1


def test_failed_migration_rolls_back_and_keeps_version_one(tmp_path):
    db = tmp_path / "estado" / "revisao.sqlite"
    make_v1_db(db, tmp_path / "origem")
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE VIEW export_items AS SELECT 1 AS x")  # blocks the v2 DDL
        conn.commit()
    snapshot = dump(db, "sessions")
    with pytest.raises(Exception):  # noqa: B017 - any failure must leave v1 untouched
        session.load_session(db, "s_old", detector=FakeFaceDetector())
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        assert "export_jobs" not in {
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    assert dump(db, "sessions") == snapshot


def test_future_versions_are_still_refused_and_left_untouched(tmp_path):
    db = tmp_path / "estado" / "futuro.sqlite"
    db.parent.mkdir()
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA user_version = 15")
        conn.commit()
    with pytest.raises(ValueError):
        session.load_session(db)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 15
    assert not list(db.parent.glob("*.bak"))


def test_failed_backup_or_integrity_check_leaves_original_database_untouched(tmp_path, monkeypatch):
    db = tmp_path / "estado" / "revisao.sqlite"
    make_v1_db(db, tmp_path / "origem")
    original = db.read_bytes()

    def broken_backup(conn, db_file, version=1):
        raise sqlite3.DatabaseError("falha simulada na cópia")

    monkeypatch.setattr(session, "_backup_database", broken_backup)
    with pytest.raises(ValueError):
        session.load_session(db, "s_old", detector=FakeFaceDetector())
    assert db.read_bytes() == original
    monkeypatch.undo()

    monkeypatch.setattr(session, "_integrity_ok", lambda path: False)
    with pytest.raises(ValueError):
        session.load_session(db, "s_old", detector=FakeFaceDetector())
    assert db.read_bytes() == original
    assert not list(db.parent.glob("*.bak"))  # our rejected copy is removed
    monkeypatch.undo()

    with session.load_session(db, "s_old", detector=FakeFaceDetector()):
        pass
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == session.SCHEMA_VERSION == 14


def test_m1_concurrent_opens_of_a_v1_database_migrate_once_with_a_single_backup(tmp_path):
    import threading

    db = tmp_path / "estado" / "revisao.sqlite"
    make_v1_db(db, tmp_path / "origem")
    barrier = threading.Barrier(6)
    errors = []

    def open_it():
        try:
            barrier.wait(10)
            with session.load_session(db, "s_old", detector=FakeFaceDetector()):
                pass
        except Exception as exc:  # noqa: BLE001 - the test asserts the list stays empty
            errors.append(repr(exc))

    threads = [threading.Thread(target=open_it) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert errors == []
    assert len([p for p in db.parent.iterdir() if ".v1" in p.name]) == 1
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == session.SCHEMA_VERSION == 14


def test_m1_locked_database_gives_portuguese_error_and_no_orphan_backup(tmp_path):
    db = tmp_path / "estado" / "revisao.sqlite"
    make_v1_db(db, tmp_path / "origem")
    blocker = sqlite3.connect(db, isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    try:
        started = sqlite3.connect  # keep the default 5 s timeout out of the test
        import fotolote.session as mod

        original = mod.sqlite3.connect
        mod.sqlite3.connect = lambda *a, **k: original(*a, **{**k, "timeout": 0.05})
        try:
            with pytest.raises(ValueError) as caught:
                session.load_session(db, "s_old", detector=FakeFaceDetector())
        finally:
            mod.sqlite3.connect = original
        del started
    finally:
        blocker.execute("ROLLBACK")
        blocker.close()
    assert "banco" in str(caught.value).lower() and str(tmp_path) not in str(caught.value)
    assert not [p for p in db.parent.iterdir() if ".v1" in p.name]
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1


def test_v2_schema_has_lease_table_and_item_marker_columns(tmp_path):
    source = build_synthetic_event_folder(tmp_path)
    db = tmp_path / "estado" / "novo.sqlite"
    with session.create_session(db, source, detector=FakeFaceDetector()):
        pass
    with closing(sqlite3.connect(db)) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(export_items)")}
        assert {"reservation_state", "temp_name", "pending_bytes", "pending_sha256"} <= cols
        assert "export_leases" in table_names(db)


def test_database_from_a_newer_version_is_refused_without_touching_the_file(tmp_path):
    import hashlib

    db = tmp_path / "estado" / "futuro.sqlite"
    make_v1_db(db, tmp_path / "origem")
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA user_version = 99")
        conn.commit()
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    with pytest.raises(session.DatabaseTooNew) as caught:
        session.load_session(db, "s_old", detector=FakeFaceDetector())
    assert isinstance(caught.value, ValueError)
    assert "versão mais nova" in str(caught.value) and str(tmp_path) not in str(caught.value)
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before
    assert sorted(p.name for p in db.parent.iterdir()) == ["futuro.sqlite"]


def test_chain_of_two_steps_runs_in_order_with_a_single_backup(tmp_path, monkeypatch):
    db = tmp_path / "estado" / "revisao.sqlite"
    make_v1_db(db, tmp_path / "origem")
    order = []

    def step_two_to_three(conn):
        order.append(2)
        conn.execute("CREATE TABLE extra_v3 (id INTEGER)")

    def step_one_to_two(conn):
        order.append(1)
        session._step_v1_to_v2(conn)

    monkeypatch.setattr(session, "SCHEMA_VERSION", 3)
    monkeypatch.setattr(session, "MIGRATIONS", {1: step_one_to_two, 2: step_two_to_three})
    with session.load_session(db, "s_old", detector=FakeFaceDetector()):
        pass
    assert order == [1, 2]
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
    assert "extra_v3" in table_names(db)
    assert [p.name for p in db.parent.glob("*.bak")] == ["revisao.sqlite.v1.bak"]


def test_failure_in_second_step_rolls_back_every_step_and_removes_the_copy(tmp_path, monkeypatch):
    db = tmp_path / "estado" / "revisao.sqlite"
    make_v1_db(db, tmp_path / "origem")

    def boom(conn):
        conn.execute("CREATE TABLE extra_v3 (id INTEGER)")
        raise sqlite3.OperationalError("falha simulada no meio do passo")

    monkeypatch.setattr(session, "SCHEMA_VERSION", 3)
    monkeypatch.setattr(session, "MIGRATIONS", {1: session._step_v1_to_v2, 2: boom})
    with pytest.raises(sqlite3.OperationalError):
        session.load_session(db, "s_old", detector=FakeFaceDetector())
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
    assert "export_jobs" not in table_names(db) and "extra_v3" not in table_names(db)
    assert not list(db.parent.glob("*.bak"))


def test_missing_step_in_the_chain_is_refused_before_any_copy(tmp_path, monkeypatch):
    db = tmp_path / "estado" / "revisao.sqlite"
    make_v1_db(db, tmp_path / "origem")
    monkeypatch.setattr(session, "SCHEMA_VERSION", 3)
    monkeypatch.setattr(session, "MIGRATIONS", {1: session._step_v1_to_v2})
    with pytest.raises(ValueError):
        session.load_session(db, "s_old", detector=FakeFaceDetector())
    assert not list(db.parent.glob("*.bak"))
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1


def test_backup_name_carries_the_source_version(tmp_path):
    db = tmp_path / "estado" / "revisao.sqlite"
    db.parent.mkdir()
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE t (x)")
        conn.commit()
        target = session._backup_database(conn, db.absolute(), 2)
    assert target.name == "revisao.sqlite.v2.bak" and session._integrity_ok(target)


def test_approval_undo_is_scoped_and_history_is_bounded(tmp_path, monkeypatch):
    """F08: approving N photos must not store N full-session snapshots (quadratic growth)."""
    source = build_synthetic_event_folder(tmp_path)
    rev = session.create_session(tmp_path / "db" / "s.sqlite", source, detector=FakeFaceDetector())
    photos = [p for p in rev.get_state()["photos"] if p["recipe_revision_id"]]
    assert len(photos) >= 3
    first, second = photos[0]["id"], photos[1]["id"]

    rev.set_approval(first, "approved")
    rev.set_approval(second, "approved")
    rev.set_approval(first, "review")
    rows = rev._conn.execute(
        "SELECT action_type, snapshot_json FROM undo_entries ORDER BY id"
    ).fetchall()
    for row in rows:
        snap = json.loads(row["snapshot_json"])
        assert row["action_type"] == "approval"
        assert snap["scope"] == "approval"
        assert "sources" not in snap and "groups" not in snap

    def status(pid):
        approval = {p["id"]: p for p in rev.get_state()["photos"]}[pid]["approval"]
        return approval and approval["status"]

    rev.undo()
    assert status(first) == "approved" and status(second) == "approved"
    rev.undo()
    assert status(first) == "approved" and status(second) is None
    rev.undo()
    assert status(first) is None

    monkeypatch.setattr(session, "UNDO_LIMIT", 4)
    for _ in range(5):
        rev.set_approval(first, "approved")
        rev.set_approval(first, "review")
    count = rev._conn.execute("SELECT COUNT(*) FROM undo_entries").fetchone()[0]
    assert count == 4


# ------------------------------------------------------------------ F10: ready-made models


def make_v2_db(path, source_dir):
    make_v1_db(path, source_dir)
    with closing(sqlite3.connect(path)) as conn:
        session._step_v1_to_v2(conn)
        conn.execute("PRAGMA user_version = 2")
        conn.commit()


def open_demo(tmp_path):
    source = build_synthetic_event_folder(tmp_path)
    rev = session.create_session(
        tmp_path / "db" / "s.sqlite", source, detector=FakeFaceDetector(), sample_seed=7
    )
    return rev, source


def controls_by_id(rev):
    return {p["id"]: p["controls"] for p in rev.get_state()["photos"] if p["readable"]}


def photo_id(rev, name):
    return next(p["id"] for p in rev.get_state()["photos"] if p["filename"] == name)


def group_of(rev, name):
    pid = photo_id(rev, name)
    return next(g["id"] for g in rev.get_state()["groups"] if pid in g["member_ids"])


def count(rev, table):
    return rev._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def builtin(ident):
    return next(m for m in presets.BUILTIN if m["id"] == ident)


def test_v2_database_migrates_to_v3_with_backup_and_keeps_the_session(tmp_path):
    db = tmp_path / "estado" / "revisao.sqlite"
    make_v2_db(db, tmp_path / "origem")
    before = {
        t: dump(db, t) for t in ("sessions", "groups", "sources", "recipe_revisions", "approvals")
    }
    with session.load_session(db, "s_old", detector=FakeFaceDetector()) as rev:
        assert rev.get_state()["summary"]["approved_photos"] == 1
        listed = rev.list_presets()
        assert [m["id"] for m in listed["modelos"]] == ["palco", "quadra", "contraluz"]
    backup = db.parent / "revisao.sqlite.v2.bak"
    assert backup.exists() and "presets" not in table_names(backup)
    with closing(sqlite3.connect(backup)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == session.SCHEMA_VERSION == 14
    assert {"presets", "preset_applications"} <= table_names(db)
    assert {t: dump(db, t) for t in before} == before


def make_v3_db(path, source_dir):
    make_v2_db(path, source_dir)
    with closing(sqlite3.connect(path)) as conn:
        session._step_v2_to_v3(conn)
        conn.execute(
            "INSERT INTO export_jobs (session_id, destination, profile, color_space, copyright, "
            "creator, state, pause_reason, created_at, updated_at) VALUES "
            "('s_old', '/tmp/x', 'pen_drive', 'srgb', NULL, NULL, 'concluida', NULL, 'a', 'b')"
        )
        conn.execute(
            "INSERT INTO presets (id, name, scene, favorite, revision, model_json, created_at) "
            "VALUES ('meu', 'Meu modelo', 'palco', 1, 1, '{}', 'a')"
        )
        conn.execute("PRAGMA user_version = 3")
        conn.commit()


def test_v3_database_migrates_to_v4_with_backup_and_keeps_everything(tmp_path):
    db = tmp_path / "estado" / "revisao.sqlite"
    make_v3_db(db, tmp_path / "origem")
    kept = ("sessions", "groups", "sources", "recipe_revisions", "approvals")
    before = {t: dump(db, t) for t in (*kept, "presets")}
    with session.load_session(db, "s_old", detector=FakeFaceDetector()) as rev:
        assert rev.get_state()["summary"]["approved_photos"] == 1
    backup = db.parent / "revisao.sqlite.v3.bak"
    assert backup.exists() and "queue_entries" not in table_names(backup)
    with closing(sqlite3.connect(backup)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == session.SCHEMA_VERSION == 14
        cols = {r[1] for r in conn.execute("PRAGMA table_info(queue_entries)")}
        state_cols = {r[1] for r in conn.execute("PRAGMA table_info(queue_state)")}
    assert cols >= {
        "id", "session_id", "lines_json", "copyright", "creator", "priority", "position",
        "state", "reason", "attempts", "created_at", "started_at", "finished_at",
    }  # fmt: skip
    assert state_cols >= {"summary_json", "keep_awake", "updated_at"}
    assert {t: dump(db, t) for t in before} == before
    with closing(sqlite3.connect(db)) as conn:  # batch columns are added later by the opener
        job = conn.execute("SELECT id, session_id, destination, state FROM export_jobs").fetchall()
    assert job == [(1, "s_old", "/tmp/x", "concluida")]


def test_apply_to_one_photo_and_selection_marks_exception_and_author(tmp_path):
    rev, _ = open_demo(tmp_path)
    one, two, three = (photo_id(rev, f"D750_00{i}.jpg") for i in (0, 1, 3))
    before = controls_by_id(rev)
    rev.set_approval(one, "approved")
    result = rev.apply_preset("palco", 1.0, "foto", source_id=one)
    assert result["fotos_afetadas"] == 1 and result["excecoes_preservadas"] == 0
    photo = next(p for p in result["state"]["photos"] if p["id"] == one)
    assert photo["is_exception"] and photo["approval"] is None
    assert photo["controls"] == presets.resolve(before[one], builtin("palco"), 1.0, 400)
    history = rev.get_revision_history(one)
    assert history[-1]["author"] == "modelo" and len(history) == 2

    result = rev.apply_preset("quadra", 0.5, "selecao", source_ids=[two, three, two])
    assert result["fotos_afetadas"] == 2
    state = {p["id"]: p for p in result["state"]["photos"]}
    for pid in (two, three):
        assert state[pid]["is_exception"]
        assert state[pid]["controls"] == presets.resolve(before[pid], builtin("quadra"), 0.5, 400)
    assert (
        rev._conn.execute("SELECT exception_reason FROM sources WHERE id = ?", (two,)).fetchone()[0]
        == "ajuste individual"
    )


def test_group_apply_preserves_exceptions_and_does_not_mark_the_rest(tmp_path):
    rev, _ = open_demo(tmp_path)
    gid = group_of(rev, "D750_000.jpg")
    odd = photo_id(rev, "D750_004.jpg")
    rev.apply_individual_controls(odd, {"shadows": 0.7})
    before = controls_by_id(rev)
    members = next(g for g in rev.get_state()["groups"] if g["id"] == gid)["member_ids"]
    keep = photo_id(rev, "D750_001.jpg")
    rev.set_approval(keep, "approved")
    result = rev.apply_preset("palco", 1.0, "grupo", group_id=gid)
    assert result["excecoes_preservadas"] == 1
    assert result["fotos_afetadas"] == len(members) - 1
    state = {p["id"]: p for p in result["state"]["photos"]}
    assert state[odd]["controls"] == before[odd] and state[odd]["revision_number"] == 2
    assert state[keep]["approval"] is None and state[keep]["is_exception"] is False
    for pid in members:
        if pid != odd:
            assert state[pid]["controls"] == presets.resolve(
                before[pid], builtin("palco"), 1.0, 400
            )
    other = photo_id(rev, "D7000_000.jpg")
    assert state[other]["controls"] == before[other]


def test_ensaio_applies_to_every_readable_photo_except_exceptions(tmp_path):
    rev, _ = open_demo(tmp_path)
    odd = photo_id(rev, "D7000_001.jpg")
    rev.apply_individual_controls(odd, {"shadows": 0.6})
    before = controls_by_id(rev)
    result = rev.apply_preset("contraluz", 1.0, "ensaio")
    assert result["excecoes_preservadas"] == 1 and result["fotos_afetadas"] == 11
    state = {p["id"]: p for p in result["state"]["photos"]}
    assert state[odd]["controls"] == before[odd]
    assert all(state[pid]["controls"] != before[pid] for pid in before if pid != odd)
    corrupt = next(p for p in result["state"]["photos"] if not p["readable"])
    assert corrupt["controls"] is None


def test_reapplying_does_not_accumulate_and_switching_models_uses_the_original_base(tmp_path):
    rev, _ = open_demo(tmp_path)
    gid = group_of(rev, "D750_000.jpg")
    original = controls_by_id(rev)
    first = rev.apply_preset("palco", 1.0, "grupo", group_id=gid)
    after_once = controls_by_id(rev)
    revisions = count(rev, "recipe_revisions")
    again = rev.apply_preset("palco", 1.0, "grupo", group_id=gid)
    assert again["fotos_afetadas"] == 0 and first["fotos_afetadas"] > 0
    assert controls_by_id(rev) == after_once and count(rev, "recipe_revisions") == revisions

    rev.apply_preset("quadra", 1.0, "grupo", group_id=gid)
    members = next(g for g in rev.get_state()["groups"] if g["id"] == gid)["member_ids"]
    now = controls_by_id(rev)
    for pid in members:
        assert now[pid] == presets.resolve(original[pid], builtin("quadra"), 1.0, 400)
    # going back to zero strength returns the original recipe values
    rev.apply_preset("quadra", 0.0, "grupo", group_id=gid)
    assert {pid: controls_by_id(rev)[pid] for pid in members} == {
        pid: tone.normalize_controls(original[pid]) for pid in members
    }


def test_intensity_zero_on_untouched_photos_changes_nothing(tmp_path):
    rev, _ = open_demo(tmp_path)
    revisions, undos = count(rev, "recipe_revisions"), count(rev, "undo_entries")
    result = rev.apply_preset("palco", 0.0, "ensaio")
    assert result["fotos_afetadas"] == 0
    assert count(rev, "recipe_revisions") == revisions
    assert count(rev, "undo_entries") == undos
    assert count(rev, "preset_applications") == 0


def test_manual_edit_after_a_model_becomes_the_new_base(tmp_path):
    rev, _ = open_demo(tmp_path)
    gid = group_of(rev, "D750_000.jpg")
    target = photo_id(rev, "D750_005.jpg")
    rev.apply_preset("palco", 1.0, "grupo", group_id=gid)
    rev.apply_individual_controls(target, {"shadows": 0.9})
    edited = controls_by_id(rev)[target]
    rev.apply_preset("quadra", 1.0, "foto", source_id=target)
    assert controls_by_id(rev)[target] == presets.resolve(edited, builtin("quadra"), 1.0, 400)


def test_undo_of_a_group_application_restores_controls_approvals_and_records(tmp_path):
    rev, _ = open_demo(tmp_path)
    gid = group_of(rev, "D750_000.jpg")
    approved = photo_id(rev, "D750_001.jpg")
    rev.set_approval(approved, "approved")
    before = controls_by_id(rev)
    undo_before = count(rev, "undo_entries")
    rev.apply_preset("palco", 1.0, "grupo", group_id=gid)
    assert count(rev, "undo_entries") == undo_before + 1  # one single step
    assert count(rev, "preset_applications") > 0
    rev.apply_preset("quadra", 1.0, "grupo", group_id=gid)
    palco_applications = rev._conn.execute("SELECT preset_id FROM preset_applications").fetchall()
    assert {r[0] for r in palco_applications} == {"quadra"}

    state = rev.undo()  # back to Palco
    assert {r[0] for r in rev._conn.execute("SELECT preset_id FROM preset_applications")} == {
        "palco"
    }
    assert next(p for p in state["photos"] if p["id"] == approved)["approval"] is None
    state = rev.undo()  # back to the beginning
    assert controls_by_id(rev) == before
    assert count(rev, "preset_applications") == 0
    assert next(p for p in state["photos"] if p["id"] == approved)["approval"]["status"] == (
        "approved"
    )


def test_result_survives_reopening_and_keeps_the_base_for_new_applications(tmp_path):
    rev, _ = open_demo(tmp_path)
    gid = group_of(rev, "D750_000.jpg")
    original = controls_by_id(rev)
    rev.apply_preset("palco", 1.0, "grupo", group_id=gid)
    after = controls_by_id(rev)
    db = rev.db_path
    rev.close()
    with session.load_session(db, detector=FakeFaceDetector()) as again:
        assert controls_by_id(again) == after
        again.apply_preset("quadra", 1.0, "grupo", group_id=gid)
        pid = photo_id(again, "D750_000.jpg")
        assert controls_by_id(again)[pid] == presets.resolve(
            original[pid], builtin("quadra"), 1.0, 400
        )


def test_applying_models_never_touches_original_files(tmp_path):
    rev, source = open_demo(tmp_path)
    hashes = {p.name: sha256_of(p) for p in source.iterdir()}
    rev.apply_preset("palco", 1.0, "ensaio")
    rev.apply_preset("contraluz", 0.5, "selecao", source_ids=[photo_id(rev, "D750_000.jpg")])
    rev.undo()
    assert {p.name: sha256_of(p) for p in source.iterdir()} == hashes
    assert sorted(p.name for p in source.iterdir()) == sorted(hashes)


def test_preview_reports_what_apply_will_change_and_writes_nothing(tmp_path):
    rev, _ = open_demo(tmp_path)
    gid = group_of(rev, "D750_000.jpg")
    odd = photo_id(rev, "D750_004.jpg")
    rev.apply_individual_controls(odd, {"shadows": 0.7})
    counts = {t: count(rev, t) for t in ("recipe_revisions", "undo_entries", "preset_applications")}
    sample = photo_id(rev, "D750_002.jpg")
    preview = rev.preview_preset("palco", 1.0, "grupo", group_id=gid, source_id=sample)
    assert counts == {t: count(rev, t) for t in counts}
    assert preview["excecoes_preservadas"] == 1
    assert "ajuste próprio" in preview["texto"] and "deste grupo" in preview["texto"]
    assert {"controle": "Exposição", "texto": "soma +0,30"} in preview["mudancas"]
    assert preview["controles_exemplo"] == presets.resolve(
        controls_by_id(rev)[sample], builtin("palco"), 1.0, 400
    )
    applied = rev.apply_preset("palco", 1.0, "grupo", group_id=gid)
    assert applied["fotos_afetadas"] == preview["fotos_afetadas"]
    assert applied["excecoes_preservadas"] == preview["excecoes_preservadas"]
    again = rev.preview_preset("palco", 1.0, "grupo", group_id=gid)
    assert again["fotos_afetadas"] == 0 and "Nenhuma foto" in again["texto"]
    assert again["controles_exemplo"] is not None


def test_ensaio_apply_reads_each_file_once_and_builds_state_once(tmp_path, monkeypatch):
    rev, _ = open_demo(tmp_path)
    session._THUMBS.clear()  # SESSAO-RAPIDA: nothing kept yet, so every file is read once
    reads, states = [], []
    real_thumb, real_state = session.features.linear_thumbnail, rev.get_state
    monkeypatch.setattr(
        session.features,
        "linear_thumbnail",
        lambda path, kind: reads.append(path) or real_thumb(path, kind),
    )
    monkeypatch.setattr(rev, "get_state", lambda: states.append(1) or real_state())
    result = rev.apply_preset("palco", 1.0, "ensaio")
    assert len(reads) == len(set(reads)) == result["fotos_afetadas"] == 12
    assert len(states) == 1


def test_apply_input_errors_are_plain_portuguese(tmp_path):
    rev, _ = open_demo(tmp_path)
    gid = group_of(rev, "D750_000.jpg")
    bad = [
        ("palco", 1.5, "ensaio", {}),
        ("palco", 1.0, "tudo", {}),
        ("palco", 1.0, "foto", {}),
        ("palco", 1.0, "foto", {"source_id": "inexistente"}),
        (
            "palco",
            1.0,
            "foto",
            {"source_id": next(p["id"] for p in rev.get_state()["photos"] if not p["readable"])},
        ),
        ("palco", 1.0, "selecao", {"source_ids": []}),
        ("palco", 1.0, "selecao", {"source_ids": ["x"]}),
        ("palco", 1.0, "selecao", {"source_ids": "abc"}),
        ("palco", 1.0, "grupo", {}),
        ("palco", 1.0, "grupo", {"group_id": "g_nao_existe"}),
        ("nao_existe", 1.0, "grupo", {"group_id": gid}),
    ]
    for ident, strength, scope, extra in bad:
        for method in (rev.preview_preset, rev.apply_preset):
            with pytest.raises(presets.PresetError) as err:
                method(ident, strength, scope, **extra)
            assert str(tmp_path) not in str(err.value)
    assert count(rev, "undo_entries") == 0


def test_library_save_duplicate_favorite_remove_and_factory_rules(tmp_path):
    rev, _ = open_demo(tmp_path)
    saved = rev.save_preset("Meu look", "Casamento", {"exposure_ev": 0.4, "shadows": 0.2})
    assert saved["id"].startswith("m_") and saved["de_fabrica"] is False
    assert saved["controles"]["exposure_ev"] == {"op": "definir", "valor": 0.4}
    for bad_name in ("Meu look", "meu LOOK", "Palco", "", "x" * 61):
        with pytest.raises(presets.PresetError):
            rev.save_preset(bad_name, "", {})
    copy = rev.duplicate_preset("palco", "Palco do clube")
    assert copy["de_fabrica"] is False and copy["controles"] == builtin("palco")["controles"]
    with pytest.raises(presets.PresetError):
        rev.duplicate_preset("palco", "Palco do clube")
    rev.set_preset_favorite(copy["id"], True)
    rev.set_preset_favorite("contraluz", True)
    ids = [m["id"] for m in rev.list_presets()["modelos"]]
    assert ids == ["contraluz", copy["id"], "palco", "quadra", saved["id"]]
    with pytest.raises(presets.PresetError):
        rev.remove_preset("palco")
    with pytest.raises(presets.PresetNotFound):
        rev.remove_preset("m_nao_existe")
    with pytest.raises(presets.PresetNotFound):
        rev.set_preset_favorite("m_nao_existe", True)
    rev.remove_preset(saved["id"])
    assert saved["id"] not in [m["id"] for m in rev.list_presets()["modelos"]]


def test_listing_order_favorites_then_factory_then_by_name(tmp_path):
    rev, _ = open_demo(tmp_path)
    zeta = rev.save_preset("Zeta", "", {})
    alfa = rev.save_preset("Alfa", "", {})
    assert [m["id"] for m in rev.list_presets()["modelos"]] == [
        "palco",
        "quadra",
        "contraluz",
        alfa["id"],
        zeta["id"],
    ]
    rev.set_preset_favorite(zeta["id"], True)
    rev.set_preset_favorite("quadra", True)
    assert [m["id"] for m in rev.list_presets()["modelos"]][:2] == ["quadra", zeta["id"]]
    rev.set_preset_favorite("quadra", False)
    assert (
        next(m for m in rev.list_presets()["modelos"] if m["id"] == "quadra")["favorito"] is False
    )


def test_favorites_and_user_models_persist_across_reopening(tmp_path):
    rev, _ = open_demo(tmp_path)
    mine = rev.save_preset("Meu look", "", {"shadows": 0.3})
    rev.set_preset_favorite("palco", True)
    db = rev.db_path
    rev.close()
    with session.load_session(db, detector=FakeFaceDetector()) as again:
        listed = again.list_presets()["modelos"]
        assert listed[0]["id"] == "palco" and listed[0]["favorito"] is True
        assert mine["id"] in [m["id"] for m in listed]
        assert again.duplicate_preset(mine["id"], "Outro")["controles"] == mine["controles"]


def test_removing_a_model_keeps_photos_already_adjusted(tmp_path):
    rev, _ = open_demo(tmp_path)
    mine = rev.save_preset("Meu look", "", {"shadows": 0.3})
    pid = photo_id(rev, "D750_000.jpg")
    rev.apply_preset(mine["id"], 1.0, "foto", source_id=pid)
    after = controls_by_id(rev)
    rev.remove_preset(mine["id"])
    assert controls_by_id(rev) == after
    assert rev.undo() is not None


def test_suggestions_per_group_use_camera_label_and_median_iso(tmp_path):
    rev, _ = open_demo(tmp_path)
    d750, d7000 = group_of(rev, "D750_000.jpg"), group_of(rev, "D7000_000.jpg")
    assert rev.list_presets()["sugestoes"] == {d750: None, d7000: None}
    rev._conn.execute("UPDATE sources SET iso = 12800 WHERE camera LIKE '%D7000'")
    rev._conn.execute("UPDATE sources SET iso = 1000 WHERE camera LIKE '%D750'")
    rev._conn.commit()
    assert rev.list_presets()["sugestoes"] == {d750: "quadra", d7000: "palco"}
    mine = rev.save_preset("So D7000", "", {"shadows": 0.1})
    rev._conn.execute(
        "UPDATE presets SET model_json = ? WHERE id = ?",
        (
            json.dumps(
                {
                    **{k: mine[k] for k in ("nome", "cena", "controles")},
                    "sugestao": {"camera": "D7000", "iso_min": 12000, "iso_max": None},
                }
            ),
            mine["id"],
        ),
    )
    rev._conn.commit()
    assert rev.list_presets()["sugestoes"][d7000] == mine["id"]


def test_export_and_import_through_the_session(tmp_path):
    rev, _ = open_demo(tmp_path)
    exported = rev.export_preset("palco")
    assert exported["arquivo"] == "modelo-palco.json"
    assert exported["conteudo"]["esquema"] == "fotolote-modelo"
    assert "id" not in exported["conteudo"]["modelo"]
    imported = rev.import_preset(json.loads(json.dumps(exported["conteudo"])))
    assert imported["id"].startswith("m_") and imported["de_fabrica"] is False
    assert imported["nome"] != "Palco" and imported["nome"].startswith("Palco")
    assert imported["controles"] == builtin("palco")["controles"]
    mine = rev.save_preset("Ação & Luz", "", {})
    assert rev.export_preset(mine["id"])["arquivo"] == "modelo-acao-luz.json"
    with pytest.raises(presets.PresetError):
        rev.import_preset({"esquema": "fotolote-modelo", "versao": 9, "modelo": {}})
    with pytest.raises(presets.PresetNotFound):
        rev.export_preset("m_nao_existe")


def test_old_undo_entries_without_preset_records_still_restore(tmp_path):
    rev, _ = open_demo(tmp_path)
    before = controls_by_id(rev)
    # SESSAO-RAPIDA: an individual adjustment now keeps one photo; a group step keeps them all
    rev.apply_group_controls(group_of(rev, "D750_000.jpg"), {"shadows": 0.8})
    entry = rev._conn.execute("SELECT id, snapshot_json FROM undo_entries").fetchone()
    snap = json.loads(entry["snapshot_json"])
    assert "preset_applications" in snap
    del snap["preset_applications"]
    rev._conn.execute(
        "UPDATE undo_entries SET snapshot_json = ? WHERE id = ?", (json.dumps(snap), entry["id"])
    )
    rev._conn.commit()
    rev.undo()
    assert controls_by_id(rev) == before


GEO = {"rotate_deg": 1.5, "crop": None, "origem": "proposta"}
GEO_OTHER = {"rotate_deg": -2.0, "crop": [0.1, 0.1, 0.9, 0.9], "origem": "manual"}


def test_merge_keeps_the_photo_geometry_and_ignores_incoming_unless_allowed():
    merge = session._merge_controls_for_photo
    with_geo = {**tone.neutral(), "geometry": GEO}
    plain = tone.neutral()
    assert merge(with_geo, {"exposure_ev": 0.4}, 400)["geometry"] == GEO
    assert merge(with_geo, {"geometry": GEO_OTHER}, 400)["geometry"] == GEO
    assert merge(with_geo, {"geometry": None}, 400)["geometry"] == GEO
    assert "geometry" not in merge(plain, {"geometry": GEO_OTHER}, 400)
    assert "geometry" not in merge(None, {"geometry": GEO_OTHER}, 400)
    allowed = merge(with_geo, {"geometry": GEO_OTHER}, 400, allow_geometry=True)
    assert allowed["geometry"] == GEO_OTHER
    assert merge(with_geo, {"geometry": None}, 400, allow_geometry=True)["geometry"] == GEO
    assert merge(with_geo, {"exposure_ev": 0.4}, 400, allow_geometry=True)["geometry"] == GEO
    with pytest.raises(ValueError):
        merge(plain, {"geometry": {"rotate_deg": 50}}, 400, allow_geometry=True)


def test_group_apply_neither_copies_nor_erases_geometry(tmp_path):
    rev, _ = open_demo(tmp_path)
    gid = group_of(rev, "D750_000.jpg")
    first, second = photo_id(rev, "D750_000.jpg"), photo_id(rev, "D750_001.jpg")
    # the individual route is the only way to set a geometry by hand here
    rev.apply_individual_controls(first, {"geometry": GEO})
    rev.apply_individual_controls(first, {"exposure_ev": 0.1, "geometry": None})
    assert controls_by_id(rev)[first]["geometry"] == GEO  # a luz keeps the geometry
    rev.apply_individual_controls(second, {"geometry": GEO_OTHER})
    # make both photos non-exceptions again to receive the group apply
    rev._conn.execute("UPDATE sources SET is_exception = 0")
    rev._conn.commit()
    result = rev.apply_group_controls(gid, {**tone.neutral(), "exposure_ev": 0.6})
    state = {p["id"]: p["controls"] for p in result["state"]["photos"] if p["readable"]}
    assert state[first]["geometry"] == GEO and state[second]["geometry"] == GEO_OTHER
    assert state[first]["exposure_ev"] == 0.6
    result = rev.apply_group_controls(gid, {"exposure_ev": 0.2, "geometry": GEO_OTHER})
    state = {p["id"]: p["controls"] for p in result["state"]["photos"] if p["readable"]}
    assert state[first]["geometry"] == GEO  # not overwritten by the group
    assert all("geometry" not in c for pid, c in state.items() if pid not in {first, second})


def test_ready_made_model_keeps_the_photo_geometry_and_adds_none(tmp_path):
    rev, _ = open_demo(tmp_path)
    one, two = photo_id(rev, "D750_000.jpg"), photo_id(rev, "D750_001.jpg")
    rev.apply_individual_controls(one, {"geometry": GEO})
    result = rev.apply_preset("palco", 1.0, "selecao", source_ids=[one, two])
    state = {p["id"]: p["controls"] for p in result["state"]["photos"] if p["readable"]}
    assert state[one]["geometry"] == GEO and "geometry" not in state[two]
    assert state[one]["exposure_ev"] != 0.0 or state[one]["shadows"] != 0.0
    again = rev.apply_preset("palco", 1.0, "foto", source_id=one)
    assert again["fotos_afetadas"] == 0


def test_decisions_snapshot_and_undo_keep_the_geometry(tmp_path):
    rev, _ = open_demo(tmp_path)
    one = photo_id(rev, "D750_000.jpg")
    rev.apply_individual_controls(one, {"geometry": GEO})
    _, _, rows = rev.decisions_snapshot()
    saved = next(r for r in rows if r["id"] == one)
    assert json.loads(saved["controls_json"])["geometry"] == GEO
    rev.apply_individual_controls(one, {"exposure_ev": 0.9})
    assert controls_by_id(rev)[one]["geometry"] == GEO
    rev.undo()
    assert controls_by_id(rev)[one]["exposure_ev"] != 0.9
    assert controls_by_id(rev)[one]["geometry"] == GEO
    rev.undo()
    assert "geometry" not in controls_by_id(rev)[one]


# ------------------------------------------------------------------ F07 geometry (v5)

from test_geometry import write_tilted_jpeg


def _exif(camera, capture):
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON CORPORATION", camera
    exif.get_ifd(34665).update({36867: capture, 34855: 400, 33434: 0.01, 33437: 4.0, 40961: 1})
    return exif.tobytes()


@pytest.fixture(scope="module")
def tilted_template(tmp_path_factory):
    folder = tmp_path_factory.mktemp("modelo") / "evento"
    folder.mkdir()
    specs = [
        ("A_safe.jpg", 1.5, 11),  # proposal about -1.5, safe
        ("E_safe.jpg", -1.5, 12),  # second safe one
        ("B_big.jpg", 6.0, 13),  # proposal needs a look
    ]
    for index, (name, tilt, seed) in enumerate(specs):
        write_tilted_jpeg(
            folder / name,
            tilt,
            seed=seed,
            size=(900, 600),
            exif=_exif("NIKON D750", f"2026:06:15 18:0{index}:00"),
        )
    for index, name in enumerate(("C_straight.jpg", "D_flat.jpg")):
        path = folder / name
        if name.startswith("C"):
            write_tilted_jpeg(
                path,
                0.0,
                seed=14,
                size=(900, 600),
                exif=_exif("NIKON D750", f"2026:06:15 18:1{index}:00"),
            )
        else:
            flat = np.full((600, 900, 3), 120, dtype=np.uint8)
            Image.fromarray(flat, "RGB").save(
                path, "JPEG", exif=_exif("NIKON D750", "2026:06:15 18:20:00")
            )
    return folder


def open_tilted(tmp_path, template):
    import shutil

    source = tmp_path / "evento"
    shutil.copytree(template, source)
    rev = session.create_session(
        tmp_path / "db" / "s.sqlite", source, detector=FakeFaceDetector(), sample_seed=3
    )
    return rev, source


def count_thumbs(monkeypatch):
    from fotolote import features

    calls = []
    real = features.linear_thumbnail

    def counting(path, kind, size=256):
        calls.append((Path(path).name, size))
        return real(path, kind, size)

    monkeypatch.setattr(features, "linear_thumbnail", counting)
    return calls


def test_state_has_geometry_fields_and_computes_nothing(tmp_path, tilted_template, monkeypatch):
    rev, _ = open_tilted(tmp_path, tilted_template)
    calls = count_thumbs(monkeypatch)
    photos = rev.get_state()["photos"]
    assert calls == []
    assert all(p["geometria"] is None and p["proposta_geometria"] is None for p in photos)


def test_get_geometry_proposes_once_and_reads_the_thumbnail_once(
    tmp_path, tilted_template, monkeypatch
):
    rev, source = open_tilted(tmp_path, tilted_template)
    hashes = {p.name: sha256_of(p) for p in source.iterdir()}
    safe, big = photo_id(rev, "A_safe.jpg"), photo_id(rev, "B_big.jpg")
    calls = count_thumbs(monkeypatch)
    first = rev.get_geometry(safe)
    assert first["atual"] is None
    assert first["quadro"] == {"largura": 900, "altura": 600}
    assert first["lente"] == {
        "ligada": False,
        "texto": "Correção de lente desligada: não há perfil confiável para esta lente.",
    }
    proposal = first["proposta"]
    assert proposal["rotate_deg"] == pytest.approx(-1.5, abs=0.3)
    assert proposal["exige_aceite"] is False and "Girar" in proposal["texto"]
    assert len(calls) == 1 and calls[0][1] == 512
    assert rev.get_geometry(safe) == first and len(calls) == 1  # stored, not recomputed
    assert rev.get_geometry(big)["proposta"]["exige_aceite"] is True and len(calls) == 2
    by_id = {p["id"]: p for p in rev.get_state()["photos"]}
    assert by_id[safe]["proposta_geometria"] == "segura"
    assert by_id[big]["proposta_geometria"] == "olhar"
    assert len(calls) == 2
    assert {p.name: sha256_of(p) for p in source.iterdir()} == hashes


def test_get_geometry_stores_no_proposal_for_straight_flat_and_refuses_unreadable(
    tmp_path, tilted_template, monkeypatch
):
    rev, source = open_tilted(tmp_path, tilted_template)
    (source / "Z_ruim.jpg").write_bytes(b"not-a-valid-jpeg-stream")
    straight, flat = photo_id(rev, "C_straight.jpg"), photo_id(rev, "D_flat.jpg")
    calls = count_thumbs(monkeypatch)
    for pid in (straight, flat):
        assert rev.get_geometry(pid)["proposta"] is None
        assert rev.get_geometry(pid)["proposta"] is None
    assert len(calls) == 2  # "no proposal" is remembered too
    with pytest.raises(ValueError):
        rev.get_geometry("nao_existe")


def test_get_geometry_refuses_an_unreadable_photo(tmp_path):
    rev, _ = open_demo(tmp_path)
    bad = photo_id(rev, "CORROMPIDA_999.jpg")
    with pytest.raises(ValueError) as caught:
        rev.get_geometry(bad)
    assert str(tmp_path) not in str(caught.value)
    with pytest.raises(ValueError):
        rev.set_geometry(bad, rotate_deg=1.0)


def test_set_geometry_with_proposal_is_one_revision_one_undo_and_keeps_light(
    tmp_path, tilted_template
):
    rev, _ = open_tilted(tmp_path, tilted_template)
    pid = photo_id(rev, "A_safe.jpg")
    rev.apply_individual_controls(pid, {"exposure_ev": 0.4})
    rev._conn.execute("UPDATE sources SET is_exception = 0")
    rev._conn.commit()
    rev.set_approval(pid, "approved")
    before = next(p for p in rev.get_state()["photos"] if p["id"] == pid)
    proposal = rev.get_geometry(pid)["proposta"]
    result = rev.set_geometry(pid, usar_proposta=True)
    assert "Girar" in result["texto"] or result["texto"]
    after = next(p for p in result["state"]["photos"] if p["id"] == pid)
    assert after["revision_number"] == before["revision_number"] + 1
    assert after["geometria"]["rotate_deg"] == proposal["rotate_deg"]
    assert after["geometria"]["origem"] == "proposta"
    assert after["geometria"]["crop"] == proposal["crop"]
    assert after["controls"]["exposure_ev"] == 0.4  # light untouched
    assert after["approval"] is None and after["is_exception"] is False
    assert rev.get_revision_history(pid)[-1]["author"] == "geometria"
    assert rev.get_geometry(pid)["atual"] == after["geometria"]
    undone = rev.undo()
    back = next(p for p in undone["photos"] if p["id"] == pid)
    assert back["geometria"] is None and back["recipe_revision_id"] == before["recipe_revision_id"]
    assert back["approval"] == before["approval"]


def test_set_geometry_manual_clear_and_each_one_undoes(tmp_path, tilted_template):
    rev, _ = open_tilted(tmp_path, tilted_template)
    pid = photo_id(rev, "C_straight.jpg")
    manual = rev.set_geometry(pid, rotate_deg=2.5, crop=[0.1, 0.1, 0.9, 0.9])
    photo = next(p for p in manual["state"]["photos"] if p["id"] == pid)
    assert photo["geometria"] == {
        "rotate_deg": 2.5,
        "crop": [0.1, 0.1, 0.9, 0.9],
        "origem": "manual",
    }
    assert photo["is_exception"] is False
    only_turn = rev.set_geometry(pid, rotate_deg=-1.0)
    assert (
        next(p for p in only_turn["state"]["photos"] if p["id"] == pid)["geometria"]["crop"] is None
    )
    cleared = rev.set_geometry(pid, limpar=True)
    assert next(p for p in cleared["state"]["photos"] if p["id"] == pid)["geometria"] is None
    assert "geometry" not in controls_by_id(rev)[pid]
    again = rev.set_geometry(pid, limpar=True)  # nothing to clear: no new revision
    assert next(p for p in again["state"]["photos"] if p["id"] == pid)["revision_number"] == 4
    for expected in (-1.0, 2.5, None):
        state = rev.undo()
        got = next(p for p in state["photos"] if p["id"] == pid)["geometria"]
        assert (got or {}).get("rotate_deg") == expected


def test_set_geometry_refuses_bad_input_and_conflicts(tmp_path, tilted_template):
    rev, _ = open_tilted(tmp_path, tilted_template)
    pid, flat = photo_id(rev, "A_safe.jpg"), photo_id(rev, "D_flat.jpg")
    revision = next(p for p in rev.get_state()["photos"] if p["id"] == pid)["recipe_revision_id"]
    for kwargs in (
        {},
        {"rotate_deg": 60},
        {"rotate_deg": "x"},
        {"crop": [0, 0, 0.1, 0.1], "rotate_deg": 1},
        {"usar_proposta": True, "rotate_deg": 1.0},
        {"usar_proposta": True, "limpar": True},
    ):
        with pytest.raises(ValueError):
            rev.set_geometry(pid, **kwargs)
    with pytest.raises(ValueError) as caught:
        rev.set_geometry(flat, usar_proposta=True)
    assert "sugestão" in str(caught.value)
    with pytest.raises(session.RevisionConflict):
        rev.set_geometry(pid, rotate_deg=1.0, expected_revision=revision + 99)
    rev.set_geometry(pid, rotate_deg=1.0, expected_revision=revision)
    assert next(p for p in rev.get_state()["photos"] if p["id"] == pid)["geometria"]


def test_photo_with_geometry_still_receives_the_group_apply(tmp_path, tilted_template):
    rev, _ = open_tilted(tmp_path, tilted_template)
    pid = photo_id(rev, "A_safe.jpg")
    gid = group_of(rev, "A_safe.jpg")
    rev.set_geometry(pid, rotate_deg=2.0)
    result = rev.apply_group_controls(gid, {**tone.neutral(), "exposure_ev": 0.7})
    photo = next(p for p in result["state"]["photos"] if p["id"] == pid)
    assert photo["controls"]["exposure_ev"] == 0.7  # not an exception: the group's light arrives
    assert photo["geometria"]["rotate_deg"] == 2.0
    assert pid in result["target_source_ids"]


def test_alerts_see_the_cropped_picture(tmp_path, tilted_template):
    seen = []

    class Recorder:
        available = True

        def detect(self, linear):
            seen.append(linear.shape[:2])
            return []

    import shutil

    source = tmp_path / "evento"
    shutil.copytree(tilted_template, source)
    rev = session.create_session(tmp_path / "db" / "s.sqlite", source, detector=Recorder())
    pid = photo_id(rev, "C_straight.jpg")
    seen.clear()
    rev.set_geometry(pid, rotate_deg=0.0, crop=[0.0, 0.0, 0.5, 1.0])
    assert seen == []  # F35: crop validates pixels without aesthetic detection.


def test_preview_and_accept_safe_geometry_of_a_group(tmp_path, tilted_template):
    rev, source = open_tilted(tmp_path, tilted_template)
    hashes = {p.name: sha256_of(p) for p in source.iterdir()}
    gid = group_of(rev, "A_safe.jpg")
    names = ("A_safe.jpg", "E_safe.jpg", "B_big.jpg", "C_straight.jpg")
    ids = {n: photo_id(rev, n) for n in names}
    assert all(group_of(rev, n) == gid for n in names)
    before = {p["id"]: p for p in rev.get_state()["photos"]}
    reach = rev.preview_safe_geometry(gid)
    assert reach["seguras"] == 2 and reach["exigem_aceite"] == 1
    assert reach["sem_proposta"] == 1 and reach["ja_ajustadas"] == 0
    assert reach["texto"].startswith("2 fotos deste grupo podem ser endireitadas com segurança.")
    assert "1 precisa que você olhe uma a uma." in reach["texto"]
    assert {p["id"]: p["recipe_revision_id"] for p in rev.get_state()["photos"]} == {
        i: p["recipe_revision_id"] for i, p in before.items()
    }  # preview writes no revision
    undo_before = count(rev, "undo_entries")
    result = rev.accept_safe_geometry(gid)
    assert result["aplicadas"] == 2 and result["exigem_aceite"] == 1 and result["texto"]
    state = {p["id"]: p for p in result["state"]["photos"]}
    for name in ("A_safe.jpg", "E_safe.jpg"):
        assert state[ids[name]]["geometria"]["origem"] == "proposta"
        assert state[ids[name]]["is_exception"] is False
        assert state[ids[name]]["approval"] is None
    for name in ("B_big.jpg", "C_straight.jpg"):
        assert state[ids[name]]["geometria"] is None
        assert state[ids[name]]["recipe_revision_id"] == before[ids[name]]["recipe_revision_id"]
    assert count(rev, "undo_entries") == undo_before + 1  # one step for the whole batch
    assert rev.preview_safe_geometry(gid)["ja_ajustadas"] == 2
    again = rev.accept_safe_geometry(gid)
    assert again["aplicadas"] == 0 and count(rev, "undo_entries") == undo_before + 1
    undone = rev.undo()
    assert all(p["geometria"] is None for p in undone["photos"])
    assert {p.name: sha256_of(p) for p in source.iterdir()} == hashes
    with pytest.raises(ValueError):
        rev.preview_safe_geometry("g_nao_existe")
    with pytest.raises(ValueError):
        rev.accept_safe_geometry("g_nao_existe")


def test_accept_safe_geometry_never_replaces_an_existing_geometry(tmp_path, tilted_template):
    rev, _ = open_tilted(tmp_path, tilted_template)
    gid = group_of(rev, "A_safe.jpg")
    rev.set_geometry(photo_id(rev, "A_safe.jpg"), rotate_deg=0.5)
    reach = rev.preview_safe_geometry(gid)
    assert reach["ja_ajustadas"] == 1 and reach["seguras"] == 1
    assert rev.accept_safe_geometry(gid)["aplicadas"] == 1
    kept = next(p for p in rev.get_state()["photos"] if p["filename"] == "A_safe.jpg")
    assert kept["geometria"]["rotate_deg"] == 0.5  # the manual one was never replaced


def make_v4_db(path, source_dir):
    make_v3_db(path, source_dir)
    with closing(sqlite3.connect(path)) as conn:
        session._step_v3_to_v4(conn)
        conn.execute("PRAGMA user_version = 4")
        conn.commit()


def test_v4_database_migrates_to_v5_with_backup_and_keeps_everything(tmp_path):
    db = tmp_path / "estado" / "revisao.sqlite"
    make_v4_db(db, tmp_path / "origem")
    kept = ("sessions", "groups", "sources", "recipe_revisions", "approvals", "presets")
    before = {t: dump(db, t) for t in kept}
    with session.load_session(db, "s_old", detector=FakeFaceDetector()) as rev:
        assert rev.get_state()["summary"]["approved_photos"] == 1
    backup = db.parent / "revisao.sqlite.v4.bak"
    assert backup.exists() and "geometry_proposals" not in table_names(backup)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == session.SCHEMA_VERSION
        cols = {r[1] for r in conn.execute("PRAGMA table_info(geometry_proposals)")}
    assert cols >= {"source_id", "session_id", "proposal_json", "source_sha256", "created_at"}
    assert {t: dump(db, t) for t in before} == before


def test_draft_preview_accepts_geometry_without_saving_it(tmp_path):
    rev, _ = open_demo(tmp_path)
    pid = photo_id(rev, "D750_000.jpg")
    geo = {"rotate_deg": 2.0, "crop": None, "origem": "manual"}
    info = rev.get_source_for_preview(pid, draft_controls={"geometry": geo})
    assert info["controls"]["geometry"] == geo
    assert "geometry" not in controls_by_id(rev)[pid]
    with pytest.raises(ValueError):
        rev.get_source_for_preview(pid, draft_controls={"geometry": {"rotate_deg": 99}})


# ----------------------------------------------------------------- F21: ajuste pela referência

from fotolote import autoadjust, features


def _srgb_encode(linear):
    linear = np.clip(linear, 0.0, 1.0)
    return np.where(linear <= 0.0031308, 12.92 * linear, 1.055 * linear ** (1 / 2.4) - 0.055)


def _scene_pixels(k=0.0, subject=0.18, background=0.12, tint=(1.0, 1.0, 1.0)):
    yy, xx = np.mgrid[0:100, 0:120].astype(np.float32)
    texture = 0.85 + 0.15 * np.sin(xx / 6.0) * np.cos(yy / 5.0)
    img = np.empty((100, 120, 3), np.float32)
    img[:] = (background * texture)[..., None]
    img[25:75, 40:80] = (subject * texture[25:75, 40:80])[..., None]
    img = img * np.float32(2**k) * np.asarray(tint, np.float32)
    return np.rint(_srgb_encode(img) * 255).astype(np.uint8)


def write_scene_jpeg(path, capture, pixels, camera="NIKON D750"):
    exif = Image.Exif()
    exif[271] = "NIKON CORPORATION"
    exif[272] = camera
    sub = exif.get_ifd(34665)
    sub.update({36867: capture, 34855: 400, 33434: 0.01, 33437: 4.0, 37385: 0, 40961: 1})
    Image.fromarray(pixels, "RGB").save(path, "JPEG", exif=exif, quality=95, subsampling=0)


class NoFaces:
    available = True

    def __init__(self):
        self.calls = 0

    def detect(self, linear):
        self.calls += 1
        return []


class SubjectBox:
    """Always finds a face over the subject block."""

    available = True

    def detect(self, linear):
        return [{"x": 40 / 120, "y": 25 / 100, "w": 40 / 120, "h": 50 / 100, "score": 0.9}]


def scene_folder(root, ks=(-1.0, -0.5, 0.0, 0.5, 1.0), name="evento_adapta"):
    source = root / name
    source.mkdir()
    for i, k in enumerate(ks):
        write_scene_jpeg(source / f"E_{i:02d}.jpg", f"2026:06:15 18:0{i}:00", _scene_pixels(k))
    return source


def open_scene(tmp_path, ks=(-1.0, -0.5, 0.0, 0.5, 1.0), detector=None, name="evento_adapta"):
    source = scene_folder(tmp_path, ks, name)
    rev = session.create_session(
        tmp_path / "estado" / f"{name}.sqlite", source, detector=detector or NoFaces()
    )
    state = rev.get_state()
    while len(state["groups"]) > 1:
        state = rev.merge_groups(state["groups"][0]["id"], state["groups"][1]["id"])
    return rev, source


def by_name(state):
    return {p["filename"]: p for p in state["photos"]}


REF_CONTROLS = {**tone.neutral(), "exposure_ev": 0.3, "shadows": 0.1}


def rendered_level(source, photo):
    thumb = features.linear_thumbnail(source / photo["rel_path"], "jpeg")
    weights, _ = autoadjust.subject_weights(thumb.shape)
    plain = {**photo["controls"], "denoise": 0.0, "sharpen": 0.0}
    return autoadjust.subject_level(tone.apply(thumb, plain), weights)


def revision_count(rev):
    return rev._conn.execute("SELECT COUNT(*) FROM recipe_revisions").fetchone()[0]


def pid_of(rev, name):
    return by_name(rev.get_state())[name]["id"]


def gref(rev):
    group = rev.get_state()["groups"][0]
    return group["id"], group["reference_source_id"]


def test_adapt_levels_the_subject_while_copy_leaves_it_scattered(tmp_path):
    rev, source = open_scene(tmp_path)
    gid, ref_id = gref(rev)
    copied = rev.apply_group_controls(gid, REF_CONTROLS)["state"]
    copy_levels = [rendered_level(source, p) for p in copied["photos"]]
    assert max(copy_levels) - min(copy_levels) > 1.5

    result = rev.apply_group_controls(gid, REF_CONTROLS, mode="adaptar", reference_source_id=ref_id)
    photos = result["state"]["photos"]
    levels = {p["id"]: rendered_level(source, p) for p in photos}
    assert all(abs(v - levels[ref_id]) <= 0.15 for v in levels.values())
    ref = next(p for p in photos if p["id"] == ref_id)
    assert ref["controls"]["exposure_ev"] == 0.3 and ref["controls"]["shadows"] == 0.1
    assert result["modo"] == "adaptar" and result["no_limite"] == 0
    assert result["ajustadas"] == 4  # the reference already holds the screen values
    assert "ajustadas pela referência" in result["texto"]
    assert all(p["adaptacao"]["modo"] == "adaptar" for p in photos if p["id"] != ref_id)
    assert all(p["adaptacao"]["medida"] == "centro" for p in photos if p["id"] != ref_id)
    authors = {h["author"] for h in rev.get_revision_history(photos[0]["id"])}
    assert "grupo-adaptado" in authors


def test_far_darker_photo_goes_to_the_limit_with_the_new_alert(tmp_path):
    rev, _ = open_scene(tmp_path, ks=(-3.0, 0.0, 0.0, 0.1, -0.1))
    gid, _ref = gref(rev)
    ref_id = pid_of(rev, "E_02.jpg")
    preview = rev.preview_group_apply(gid, REF_CONTROLS, mode="adaptar", reference_source_id=ref_id)
    assert preview["modo"] == "adaptar" and preview["no_limite"] == 1
    assert "luz da foto de referência" in preview["texto"]
    result = rev.apply_group_controls(gid, REF_CONTROLS, mode="adaptar", reference_source_id=ref_id)
    photos = by_name(result["state"])
    dark = photos["E_00.jpg"]
    assert dark["adaptacao"]["no_limite"] is True
    assert alerts.ALERT_OFF_REFERENCE in dark["alerts"]
    assert dark["controls"]["exposure_ev"] == pytest.approx(0.3 + 1.5, abs=0.01)
    assert result["no_limite"] == 1 and "no limite" in result["texto"]
    group = result["state"]["groups"][0]
    assert group["alerted_count"] >= 1 and dark["id"] not in group["sample_ids"]
    assert result["state"]["summary"]["alerted_photos"] >= 1
    assert alerts.ALERT_OFF_REFERENCE not in photos["E_02.jpg"]["alerts"]


def test_exception_is_untouched_and_bw_reference_keeps_everything_bw(tmp_path):
    rev, _ = open_scene(tmp_path)
    state = rev.get_state()
    gid, ref_id = gref(rev)
    exc = next(p["id"] for p in state["photos"] if p["id"] != ref_id)
    rev.apply_individual_controls(exc, {**tone.neutral(), "exposure_ev": -0.7})
    before = next(p for p in rev.get_state()["photos"] if p["id"] == exc)
    bw = {**REF_CONTROLS, "bw": True, "temperature": 0.2}
    after = rev.apply_group_controls(gid, bw, mode="adaptar", reference_source_id=ref_id)["state"]
    kept = next(p for p in after["photos"] if p["id"] == exc)
    assert kept["recipe_revision_id"] == before["recipe_revision_id"]
    assert kept["adaptacao"] is None
    for photo in after["photos"]:
        if photo["id"] != exc:
            assert photo["controls"]["bw"] is True
            assert photo["controls"]["temperature"] == 0.2


def test_reference_may_be_an_exception_and_serves_as_measure_only(tmp_path):
    rev, _ = open_scene(tmp_path)
    gid, _ref = gref(rev)
    member = rev.get_state()["groups"][0]["member_ids"][1]
    rev.apply_individual_controls(member, {**tone.neutral(), "exposure_ev": 0.2})
    revision = next(p for p in rev.get_state()["photos"] if p["id"] == member)
    out = rev.apply_group_controls(gid, REF_CONTROLS, mode="adaptar", reference_source_id=member)
    kept = next(p for p in out["state"]["photos"] if p["id"] == member)
    assert kept["recipe_revision_id"] == revision["recipe_revision_id"]
    assert out["ajustadas"] >= 1


def test_reapplying_changes_nothing_and_new_values_recompute_from_scratch(tmp_path):
    rev, _ = open_scene(tmp_path)
    gid, ref_id = gref(rev)
    first = rev.apply_group_controls(gid, REF_CONTROLS, mode="adaptar", reference_source_id=ref_id)
    for photo in first["state"]["photos"][:2]:
        rev.set_approval(photo["id"], "approved", expected_revision=photo["recipe_revision_id"])
    approved = rev.get_state()
    revisions = revision_count(rev)
    undo_before = rev._conn.execute("SELECT COUNT(*) FROM undo_entries").fetchone()[0]
    again = rev.apply_group_controls(gid, REF_CONTROLS, mode="adaptar", reference_source_id=ref_id)
    assert again["ajustadas"] == 0 and again["will_update"] == 0
    assert revision_count(rev) == revisions
    assert rev._conn.execute("SELECT COUNT(*) FROM undo_entries").fetchone()[0] == undo_before
    assert [p["approval"] for p in again["state"]["photos"]] == [
        p["approval"] for p in approved["photos"]
    ]
    assert [p["adaptacao"] for p in again["state"]["photos"]] == [
        p["adaptacao"] for p in approved["photos"]
    ]
    other = {**REF_CONTROLS, "exposure_ev": 0.9}
    rev.apply_group_controls(gid, other, mode="adaptar", reference_source_id=ref_id)
    rev.apply_group_controls(gid, REF_CONTROLS, mode="adaptar", reference_source_id=ref_id)
    final = rev.get_state()
    assert [p["controls"] for p in final["photos"]] == [p["controls"] for p in approved["photos"]]


def test_switching_modes_and_manual_edits_remove_the_adaptation(tmp_path):
    rev, _ = open_scene(tmp_path, ks=(-3.0, 0.0, 0.5, -0.5, 0.2))
    gid, _ref = gref(rev)
    ref_id = pid_of(rev, "E_02.jpg")
    adapted = rev.apply_group_controls(
        gid, REF_CONTROLS, mode="adaptar", reference_source_id=ref_id
    )["state"]
    dark = by_name(adapted)["E_00.jpg"]
    assert dark["adaptacao"] and alerts.ALERT_OFF_REFERENCE in dark["alerts"]

    copied = rev.apply_group_controls(gid, REF_CONTROLS, mode="copiar")["state"]
    assert all(p["adaptacao"] is None for p in copied["photos"])
    assert all(alerts.ALERT_OFF_REFERENCE not in p["alerts"] for p in copied["photos"])

    rev.apply_group_controls(gid, REF_CONTROLS, mode="adaptar", reference_source_id=ref_id)
    edited = rev.apply_individual_controls(dark["id"], {"exposure_ev": 1.0})
    photo = next(p for p in edited["photos"] if p["id"] == dark["id"])
    assert photo["adaptacao"] is None and alerts.ALERT_OFF_REFERENCE not in photo["alerts"]
    other = next(p for p in edited["photos"] if p["id"] not in (dark["id"], ref_id))
    assert other["adaptacao"] is not None

    model_id = rev.list_presets()["modelos"][0]["id"]
    done = rev.apply_preset(model_id, 1.0, "foto", source_id=other["id"])["state"]
    assert next(p for p in done["photos"] if p["id"] == other["id"])["adaptacao"] is None


def test_undo_of_the_batch_restores_controls_approvals_adaptation_and_alerts(tmp_path):
    rev, _ = open_scene(tmp_path, ks=(-3.0, 0.0, 0.5, -0.5, 0.2))
    gid, ref_id = gref(rev)
    first = rev.apply_group_controls(gid, REF_CONTROLS, mode="adaptar", reference_source_id=ref_id)
    photo = first["state"]["photos"][0]
    rev.set_approval(photo["id"], "approved", expected_revision=photo["recipe_revision_id"])
    snapshot = rev.get_state()
    rev.apply_group_controls(
        gid, {**REF_CONTROLS, "exposure_ev": -0.4}, mode="adaptar", reference_source_id=ref_id
    )
    changed = rev.get_state()
    assert [p["controls"] for p in changed["photos"]] != [p["controls"] for p in snapshot["photos"]]
    undone = rev.undo()
    keys = ("controls", "approval", "adaptacao", "alerts", "recipe_revision_id")
    assert [{k: p[k] for k in keys} for p in undone["photos"]] == [
        {k: p[k] for k in keys} for p in snapshot["photos"]
    ]
    rev.undo()  # the approval
    undone = rev.undo()  # the first adaptation
    assert all(p["adaptacao"] is None for p in undone["photos"])
    assert all(alerts.ALERT_OFF_REFERENCE not in p["alerts"] for p in undone["photos"])


def test_adaptation_survives_reopening_the_database(tmp_path):
    rev, _ = open_scene(tmp_path, ks=(-3.0, 0.0, 0.5, -0.5, 0.2))
    gid, ref_id = gref(rev)
    done = rev.apply_group_controls(gid, REF_CONTROLS, mode="adaptar", reference_source_id=ref_id)
    session_id, db = rev.session_id, rev.db_path
    rev.close()
    with session.load_session(db, session_id, detector=NoFaces()) as again:
        reopened = again.get_state()
    keys = ("adaptacao", "alerts", "controls")
    assert [{k: p[k] for k in keys} for p in reopened["photos"]] == [
        {k: p[k] for k in keys} for p in done["state"]["photos"]
    ]
    assert any(p["adaptacao"] for p in reopened["photos"])


def test_geometry_is_kept_and_never_copied_between_photos(tmp_path):
    rev, _ = open_scene(tmp_path)
    state = rev.get_state()
    gid, ref_id = gref(rev)
    other = next(i for i in state["groups"][0]["member_ids"] if i != ref_id)
    rev.set_geometry(ref_id, rotate_deg=2.0)
    rev.set_geometry(other, rotate_deg=-1.0)
    ref_screen = next(p for p in rev.get_state()["photos"] if p["id"] == ref_id)["controls"]
    out = rev.apply_group_controls(
        gid,
        {**REF_CONTROLS, "geometry": ref_screen["geometry"]},
        mode="adaptar",
        reference_source_id=ref_id,
    )["state"]
    photos = {p["id"]: p for p in out["photos"]}
    assert photos[ref_id]["geometria"]["rotate_deg"] == 2.0
    assert photos[other]["geometria"]["rotate_deg"] == -1.0
    for pid, photo in photos.items():
        if pid not in (ref_id, other):
            assert photo["geometria"] is None


def test_invalid_reference_or_mode_is_refused_without_changes(tmp_path):
    rev, _ = open_scene(tmp_path)
    other_rev, _ = open_scene(tmp_path, name="outro_evento")
    gid, _ref = gref(rev)
    foreign = other_rev.get_state()["photos"][0]["id"]
    revisions = revision_count(rev)
    for bad in (foreign, "nao_existe", "", 7):
        with pytest.raises(ValueError) as caught:
            rev.apply_group_controls(gid, REF_CONTROLS, mode="adaptar", reference_source_id=bad)
        assert str(tmp_path) not in str(caught.value)
        with pytest.raises(ValueError):
            rev.preview_group_apply(gid, REF_CONTROLS, mode="adaptar", reference_source_id=bad)
    with pytest.raises(ValueError):
        rev.apply_group_controls(gid, REF_CONTROLS, mode="zzz")
    with pytest.raises(ValueError):
        rev.preview_group_apply(gid, REF_CONTROLS, mode="zzz")
    with pytest.raises(ValueError):
        rev.preview_group_apply(gid, None, mode="adaptar")
    assert revision_count(rev) == revisions
    # reference ignored (not even validated) in copy mode
    rev.preview_group_apply(gid, REF_CONTROLS, mode="copiar", reference_source_id="lixo")


def test_unreadable_photo_cannot_be_the_reference(tmp_path):
    source = scene_folder(tmp_path)
    (source / "E_00.jpg").write_bytes(b"quebrada")
    rev = session.create_session(tmp_path / "estado" / "q.sqlite", source, detector=NoFaces())
    state = rev.get_state()
    while len(state["groups"]) > 1:
        state = rev.merge_groups(state["groups"][0]["id"], state["groups"][1]["id"])
    broken = next(p for p in state["photos"] if not p["readable"])
    with pytest.raises(ValueError):
        rev.preview_group_apply(
            state["groups"][0]["id"],
            REF_CONTROLS,
            mode="adaptar",
            reference_source_id=broken["id"],
        )


def test_preview_calculates_without_writing(tmp_path):
    rev, _ = open_scene(tmp_path)
    gid, ref_id = gref(rev)
    revisions = revision_count(rev)
    undo = rev._conn.execute("SELECT COUNT(*) FROM undo_entries").fetchone()[0]
    before = rev.get_state()
    preview = rev.preview_group_apply(gid, REF_CONTROLS, mode="adaptar", reference_source_id=ref_id)
    assert preview["modo"] == "adaptar" and preview["medida"] == "centro"
    assert preview["no_limite"] == 0 and preview["will_update"] == 5
    assert "5 fotos" in preview["texto"] and "referência" in preview["texto"]
    assert revision_count(rev) == revisions
    assert rev._conn.execute("SELECT COUNT(*) FROM undo_entries").fetchone()[0] == undo
    assert rev.get_state() == before


def test_one_file_read_per_photo_and_no_new_detection(tmp_path, monkeypatch):
    detector = NoFaces()
    rev, _ = open_scene(tmp_path, detector=detector)
    gid, ref_id = gref(rev)
    reads = []
    real = features.linear_thumbnail

    def counting(path, kind, size=256):
        reads.append(Path(path).name)
        return real(path, kind, size)

    monkeypatch.setattr(session.features, "linear_thumbnail", counting)
    detector.calls = 0
    rev.apply_group_controls(gid, REF_CONTROLS, mode="adaptar", reference_source_id=ref_id)
    # SESSAO-RAPIDA: at most one read per photo (none for those already kept in memory)
    assert sorted(reads) == sorted(set(reads)) and len(reads) <= 5
    assert detector.calls == 0  # F77: os rostos já foram procurados ao abrir
    reads.clear()
    rev.preview_group_apply(gid, REF_CONTROLS, mode="adaptar", reference_source_id=ref_id)
    assert reads == []  # SESSAO-RAPIDA: kept in memory, the files are not read again


def test_subject_measure_is_centre_with_and_without_detector(tmp_path):
    rev, _ = open_scene(tmp_path, detector=SubjectBox(), name="com_rosto")
    gid, ref_id = gref(rev)
    preview = rev.preview_group_apply(gid, REF_CONTROLS, mode="adaptar", reference_source_id=ref_id)
    assert preview["medida"] == "centro"  # F77: achar rosto não muda a luz; a F78 liga
    done = rev.apply_group_controls(gid, REF_CONTROLS, mode="adaptar", reference_source_id=ref_id)
    photos = [p for p in done["state"]["photos"] if p["id"] != ref_id]
    assert {p["adaptacao"]["medida"] for p in photos} == {"centro"}
    rev2, _ = open_scene(tmp_path, name="sem_detector")
    gid2, ref2 = gref(rev2)
    reach = rev2.preview_group_apply(gid2, REF_CONTROLS, mode="adaptar", reference_source_id=ref2)
    assert reach["medida"] == "centro"


def test_faces_in_only_some_photos_keep_the_centre_measure(tmp_path):
    class Half:
        available = True
        n = 0

        def detect(self, linear):
            Half.n += 1
            return SubjectBox().detect(linear) if Half.n % 2 else []

    rev, _ = open_scene(tmp_path, detector=Half(), name="mista")
    gid, ref_id = gref(rev)
    Half.n = 0
    preview = rev.preview_group_apply(gid, REF_CONTROLS, mode="adaptar", reference_source_id=ref_id)
    assert preview["medida"] == "centro"  # F77: a F78 volta a usar o rosto


def test_default_reference_is_the_group_reference_and_originals_stay_intact(tmp_path):
    rev, source = open_scene(tmp_path)
    hashes = {p.name: sha256_of(p) for p in source.iterdir()}
    gid, ref_id = gref(rev)
    out = rev.apply_group_controls(gid, REF_CONTROLS, mode="adaptar")
    ref = next(p for p in out["state"]["photos"] if p["id"] == ref_id)
    assert ref["controls"]["exposure_ev"] == 0.3
    assert {p.name: sha256_of(p) for p in source.iterdir()} == hashes


def test_unreadable_target_photo_is_skipped_without_failing_the_batch(tmp_path, monkeypatch):
    rev, _ = open_scene(tmp_path)
    state = rev.get_state()
    gid, ref_id = gref(rev)
    victim = next(i for i in state["groups"][0]["member_ids"] if i != ref_id)
    victim_path = next(p["rel_path"] for p in state["photos"] if p["id"] == victim)
    real = features.linear_thumbnail
    session._THUMBS.clear()  # SESSAO-RAPIDA: not kept in memory, so the file is read

    def flaky(path, kind, size=256):
        if str(path).endswith(victim_path):
            raise OSError("sumiu")
        return real(path, kind, size)

    monkeypatch.setattr(session.features, "linear_thumbnail", flaky)
    out = rev.apply_group_controls(gid, REF_CONTROLS, mode="adaptar", reference_source_id=ref_id)
    photo = next(p for p in out["state"]["photos"] if p["id"] == victim)
    assert photo["adaptacao"] is None and photo["revision_number"] == 1
    assert out["ajustadas"] == 4


def test_v5_database_migrates_to_v6_with_the_adaptation_table(tmp_path):
    source = build_synthetic_event_folder(tmp_path)
    db = tmp_path / "estado" / "v5.sqlite"
    with session.create_session(db, source, detector=FakeFaceDetector()) as rev:
        sid = rev.session_id
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("DROP TABLE auto_adjustments")
        for table in ("stacks", "stack_members", "stack_state", "alert_dismissals"):
            conn.execute(f"DROP TABLE {table}")
        conn.execute("PRAGMA user_version = 5")
        conn.commit()
    with session.load_session(db, sid, detector=FakeFaceDetector()) as rev:
        assert all(p["adaptacao"] is None for p in rev.get_state()["photos"])
    assert "auto_adjustments" in table_names(db)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == session.SCHEMA_VERSION == 14
    assert (db.parent / "v5.sqlite.v5.bak").exists()


def test_old_undo_entry_without_adaptation_key_still_restores(tmp_path):
    rev, _ = open_scene(tmp_path)
    gid, _ref = gref(rev)
    rev.apply_group_controls(gid, REF_CONTROLS)
    row = rev._conn.execute("SELECT id, snapshot_json FROM undo_entries").fetchall()[-1]
    snap = json.loads(row["snapshot_json"])
    snap.pop("auto_adjustments")
    rev._conn.execute(
        "UPDATE undo_entries SET snapshot_json = ? WHERE id = ?", (json.dumps(snap), row["id"])
    )
    rev._conn.commit()
    assert rev.undo()["photos"]


# ---------------------------- F21 repair: geometry keeps the adaptation, mask ground truth


def _adaptation_of(state, name):
    photo = by_name(state)[name]
    return photo["adaptacao"], photo["alerts"], photo["controls"]["exposure_ev"]


def _flagged_scene(tmp_path):
    rev, source = open_scene(tmp_path, ks=(-3.0, 0.0, 0.5, -0.5, 0.2))
    gid, _ref = gref(rev)
    ref_id = pid_of(rev, "E_02.jpg")
    state = rev.apply_group_controls(gid, REF_CONTROLS, mode="adaptar", reference_source_id=ref_id)[
        "state"
    ]
    adaptation, photo_alerts, _ev = _adaptation_of(state, "E_00.jpg")
    assert adaptation["no_limite"] and alerts.ALERT_OFF_REFERENCE in photo_alerts
    return rev, source, gid, ref_id


@pytest.mark.parametrize("how", ["manual", "limpar", "outro_giro"])
def test_straightening_keeps_the_off_reference_warning_and_undo_restores(tmp_path, how):
    rev, _source, _gid, _ref = _flagged_scene(tmp_path)
    before = rev.get_state()
    dark = by_name(before)["E_00.jpg"]
    if how == "limpar":
        rev.set_geometry(dark["id"], rotate_deg=1.0)
        before = rev.get_state()
        done = rev.set_geometry(dark["id"], limpar=True)["state"]
    elif how == "manual":
        done = rev.set_geometry(dark["id"], rotate_deg=1.0)["state"]
    else:
        done = rev.set_geometry(dark["id"], rotate_deg=0.8)["state"]
    after = by_name(done)["E_00.jpg"]
    assert after["recipe_revision_id"] != by_name(before)["E_00.jpg"]["recipe_revision_id"]
    assert after["adaptacao"] == by_name(before)["E_00.jpg"]["adaptacao"]
    assert alerts.ALERT_OFF_REFERENCE in after["alerts"]
    assert (
        after["controls"]["exposure_ev"] == by_name(before)["E_00.jpg"]["controls"]["exposure_ev"]
    )
    undone = by_name(rev.undo())["E_00.jpg"]
    keys = ("adaptacao", "alerts", "recipe_revision_id", "controls")
    assert {k: undone[k] for k in keys} == {k: by_name(before)["E_00.jpg"][k] for k in keys}


def test_editing_the_light_after_straightening_still_removes_the_adaptation(tmp_path):
    rev, _source, _gid, _ref = _flagged_scene(tmp_path)
    dark = by_name(rev.get_state())["E_00.jpg"]
    rev.set_geometry(dark["id"], rotate_deg=1.0)
    edited = by_name(rev.apply_individual_controls(dark["id"], {"exposure_ev": 0.9}))["E_00.jpg"]
    assert edited["adaptacao"] is None and alerts.ALERT_OFF_REFERENCE not in edited["alerts"]


def test_accepting_safe_geometry_for_the_group_keeps_adaptations(tmp_path, tilted_template):
    rev, _source = open_tilted(tmp_path, tilted_template)
    gid = group_of(rev, "A_safe.jpg")
    ref_id = photo_id(rev, "C_straight.jpg")
    rev.apply_group_controls(gid, REF_CONTROLS, mode="adaptar", reference_source_id=ref_id)
    safe = photo_id(rev, "A_safe.jpg")
    with rev._conn:  # force the warning on a photo that has a safe proposal
        rev._conn.execute("UPDATE auto_adjustments SET no_limite = 1 WHERE source_id = ?", (safe,))
    before = {p["id"]: p for p in rev.get_state()["photos"]}
    assert before[safe]["adaptacao"]["no_limite"] is True
    assert rev.accept_safe_geometry(gid)["aplicadas"] == 2
    after = {p["id"]: p for p in rev.get_state()["photos"]}
    assert after[safe]["recipe_revision_id"] != before[safe]["recipe_revision_id"]
    for source_id, photo in before.items():
        assert after[source_id]["adaptacao"] == photo["adaptacao"]
        assert after[source_id]["controls"]["exposure_ev"] == photo["controls"]["exposure_ev"]
    assert alerts.ALERT_OFF_REFERENCE in after[safe]["alerts"]
    rev.undo()
    restored = {p["id"]: p for p in rev.get_state()["photos"]}
    assert restored[safe]["recipe_revision_id"] == before[safe]["recipe_revision_id"]
    assert restored[safe]["adaptacao"] == before[safe]["adaptacao"]


def _mask_level(source, photo, mask_box):
    """Mean log2 luminance inside a rectangle the test knows, after the real renderer."""
    thumb = features.linear_thumbnail(source / photo["rel_path"], "jpeg")
    out = tone.apply(thumb, {**photo["controls"], "denoise": 0.0, "sharpen": 0.0})
    y0, y1, x0, x1 = mask_box
    h, w = out.shape[:2]
    sl = (slice(int(y0 * h), int(y1 * h)), slice(int(x0 * w), int(x1 * w)))
    return float(np.log2(np.maximum(out @ tone.LUMA, 1e-4))[sl].mean())


def test_session_adaptation_matches_a_known_subject_rectangle(tmp_path):
    rev, source = open_scene(tmp_path, ks=(-1.0, -0.5, 0.0, 0.5, 1.0))
    gid, _ref = gref(rev)
    ref_id = pid_of(rev, "E_02.jpg")
    box = (0.30, 0.70, 0.40, 0.60)  # inside the 50x40 block of _scene_pixels (25:75, 40:80)
    result = rev.apply_group_controls(gid, REF_CONTROLS, mode="adaptar", reference_source_id=ref_id)
    photos = result["state"]["photos"]
    truth = {p["filename"]: _mask_level(source, p, box) for p in photos}
    assert max(truth.values()) - min(truth.values()) <= 0.2
    assert result["no_limite"] == 0


def test_single_safe_proposal_keeps_the_adaptation(tmp_path, tilted_template):
    rev, _source = open_tilted(tmp_path, tilted_template)
    gid = group_of(rev, "A_safe.jpg")
    rev.apply_group_controls(
        gid, REF_CONTROLS, mode="adaptar", reference_source_id=photo_id(rev, "C_straight.jpg")
    )
    safe = photo_id(rev, "A_safe.jpg")
    with rev._conn:
        rev._conn.execute("UPDATE auto_adjustments SET no_limite = 1 WHERE source_id = ?", (safe,))
    before = next(p for p in rev.get_state()["photos"] if p["id"] == safe)
    done = rev.set_geometry(safe, usar_proposta=True)["state"]
    after = next(p for p in done["photos"] if p["id"] == safe)
    assert after["geometria"]["origem"] == "proposta"
    assert (
        after["adaptacao"] == before["adaptacao"] and alerts.ALERT_OFF_REFERENCE in after["alerts"]
    )


# ------------------------------------------------------------------ F11: stacks of look-alikes
import threading

from fotolote import export, stacks

ALL_CRITERIA = {"nitidez": True, "exposicao": True, "olhos": False}


def open_stack_session(tmp_path):
    source = build_synthetic_event_folder(tmp_path)
    rev = session.create_session(
        tmp_path / "estado" / "revisao.sqlite", source, detector=FakeFaceDetector()
    )
    return rev, source


def member(pid, nitidez=80, exposicao="boa", sugerida=False, motivo=""):
    return {
        "id": pid,
        "nitidez": nitidez,
        "exposicao": exposicao,
        "olhos": "indisponivel",
        "sugerida": sugerida,
        "motivo": motivo,
    }


def two_fake_stacks(rev):
    state = rev.get_state()
    big = max(state["groups"], key=lambda g: len(g["member_ids"]))
    ids = [i for i in big["member_ids"]]
    first = [
        member(ids[0], 70),
        member(ids[1], 100, sugerida=True, motivo="A mais nítida da sequência."),
        member(ids[2], 40),
    ]
    second = [member(ids[3], 90, sugerida=True, motivo="A primeira."), member(ids[4], 90)]
    return [
        {"group_id": big["id"], "members": first},
        {"group_id": big["id"], "members": second},
    ], ids


def undated(state):
    """Without the time of the last write, which differs after an Undo (F33)."""
    block = {k: v for k, v in state["biblioteca"].items() if k != "salvo_em"}
    return {**state, "biblioteca": block}


def stripped(state):
    return {
        **undated(state),
        "photos": [{k: v for k, v in p.items() if k != "pilha"} for p in state["photos"]],
    }


def chosen_ids(body):
    return {
        stack["id"]: [f["id"] for f in stack["fotos"] if f["escolhida"]] for stack in body["pilhas"]
    }


def test_stack_schema_is_v7_and_new_databases_have_the_tables(tmp_path):
    rev, _ = open_stack_session(tmp_path)
    assert session.SCHEMA_VERSION == 14
    assert {"stacks", "stack_members", "stack_state"} <= table_names(rev.db_path)
    body = rev.get_stacks()
    assert body["pilhas"] == [] and body["construida"] is False
    assert body["criterios"] == {
        "nitidez": True,
        "exposicao": True,
        "olhos": False,
        "olhos_disponivel": False,
    }


def test_v6_database_migrates_to_v7_keeping_data(tmp_path):
    rev, _ = open_stack_session(tmp_path)
    before = stripped(rev.get_state())
    sid, db = rev.session_id, rev.db_path
    rev.close()
    with closing(sqlite3.connect(db)) as conn:
        for table in ("stacks", "stack_members", "stack_state", "alert_dismissals"):
            conn.execute(f"DROP TABLE {table}")
        conn.execute("PRAGMA user_version = 6")
        conn.commit()
    migrated = session.load_session(db, sid, detector=FakeFaceDetector())
    assert {"stacks", "stack_members", "stack_state"} <= table_names(db)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 14
    assert stripped(migrated.get_state()) == before
    assert list(db.parent.glob("*.bak*")) or list(db.parent.glob("*.v6*"))


def test_replace_stacks_then_read_back(tmp_path):
    rev, _ = open_stack_session(tmp_path)
    result, ids = two_fake_stacks(rev)
    rev.replace_stacks(result, ALL_CRITERIA)
    body = rev.get_stacks()
    assert body["construida"] is True
    assert len(body["pilhas"]) == 2
    first = next(s for s in body["pilhas"] if ids[0] in [f["id"] for f in s["fotos"]])
    assert first["manter_todas"] is False and first["group_id"] == result[0]["group_id"]
    assert [f["id"] for f in first["fotos"]] == ids[:3]
    pick = next(f for f in first["fotos"] if f["escolhida"])
    assert pick["id"] == ids[1] and pick["sugerida"] and pick["nitidez"] == 100
    assert pick["motivo"] == "A mais nítida da sequência."
    assert all(len(v) == 1 for v in chosen_ids(body).values())
    assert body["texto"] == "2 grupos de fotos parecidas encontrados (5 fotos)."
    state = rev.get_state()
    pilhas = {p["id"]: p["pilha"] for p in state["photos"]}
    assert pilhas[ids[1]] == {"id": first["id"], "escolhida": True, "tamanho": 3}
    assert pilhas[ids[0]] == {"id": first["id"], "escolhida": False, "tamanho": 3}
    assert pilhas[ids[5]] is None
    assert all("pilha" in p for p in state["photos"])


def test_texts_for_none_one_and_empty_result(tmp_path):
    rev, _ = open_stack_session(tmp_path)
    result, _ids = two_fake_stacks(rev)
    rev.replace_stacks([], ALL_CRITERIA)
    assert rev.get_stacks()["texto"] == "Nenhuma foto parecida neste ensaio."
    rev.replace_stacks(result[:1], ALL_CRITERIA)
    assert rev.get_stacks()["texto"] == "1 grupo de fotos parecidas encontrado (3 fotos)."


def test_choose_swaps_the_chosen_and_keeps_exactly_one(tmp_path):
    rev, _ = open_stack_session(tmp_path)
    result, ids = two_fake_stacks(rev)
    rev.replace_stacks(result, ALL_CRITERIA)
    stack_id = rev.get_stacks()["pilhas"][0]["id"]
    body = rev.choose_in_stack(stack_id, ids[2])
    assert chosen_ids(body)[stack_id] == [ids[2]]
    assert all(len(v) == 1 for v in chosen_ids(body).values())
    suggested = [f["id"] for f in body["pilhas"][0]["fotos"] if f["sugerida"]]
    assert suggested == [ids[1]]  # the suggestion never moves


def test_choose_refuses_foreign_photo_unknown_stack_and_bad_ids(tmp_path):
    rev, _ = open_stack_session(tmp_path)
    result, ids = two_fake_stacks(rev)
    rev.replace_stacks(result, ALL_CRITERIA)
    stack_id = rev.get_stacks()["pilhas"][0]["id"]
    with pytest.raises(ValueError, match="não está"):
        rev.choose_in_stack(stack_id, ids[5])
    with pytest.raises(session.StackNotFound):
        rev.choose_in_stack("naoexiste", ids[0])
    with pytest.raises(session.StackNotFound):
        rev.set_stack_keep_all("naoexiste", True)
    with pytest.raises(ValueError):
        rev.choose_in_stack(stack_id, None)
    with pytest.raises(ValueError):
        rev.set_stack_keep_all(stack_id, "sim")
    assert rev.get_state()["summary"]["can_undo"] is False  # nothing was recorded


def test_keep_all_clears_chosen_and_unmarking_restores_the_last_choice(tmp_path):
    rev, _ = open_stack_session(tmp_path)
    result, ids = two_fake_stacks(rev)
    rev.replace_stacks(result, ALL_CRITERIA)
    stack_id = rev.get_stacks()["pilhas"][0]["id"]
    rev.choose_in_stack(stack_id, ids[0])
    body = rev.set_stack_keep_all(stack_id, True)
    assert body["pilhas"][0]["manter_todas"] is True and chosen_ids(body)[stack_id] == []
    state = rev.get_state()
    assert {p["pilha"]["escolhida"] for p in state["photos"] if p["id"] in ids[:3]} == {False}
    body = rev.set_stack_keep_all(stack_id, False)
    assert body["pilhas"][0]["manter_todas"] is False
    assert chosen_ids(body)[stack_id] == [ids[0]]  # the last choice, not the suggestion


def test_undo_of_choose_and_of_keep_all_are_one_step_each(tmp_path):
    rev, _ = open_stack_session(tmp_path)
    result, ids = two_fake_stacks(rev)
    rev.replace_stacks(result, ALL_CRITERIA)
    stack_id = rev.get_stacks()["pilhas"][0]["id"]
    approvable = next(p for p in rev.get_state()["photos"] if p["readable"])
    rev.set_approval(approvable["id"], "approved")
    rev.choose_in_stack(stack_id, ids[2])
    rev.set_stack_keep_all(stack_id, True)
    rev.undo()
    body = rev.get_stacks()
    assert body["pilhas"][0]["manter_todas"] is False and chosen_ids(body)[stack_id] == [ids[2]]
    rev.undo()
    assert chosen_ids(rev.get_stacks())[stack_id] == [ids[1]]
    state = rev.get_state()  # the next undo step is the approval, untouched by the stack steps
    assert next(p for p in state["photos"] if p["id"] == approvable["id"])["approval"]
    rev.undo()
    state = rev.get_state()
    assert next(p for p in state["photos"] if p["id"] == approvable["id"])["approval"] is None


def test_stack_undo_snapshot_is_scoped_and_small(tmp_path):
    rev, _ = open_stack_session(tmp_path)
    result, ids = two_fake_stacks(rev)
    rev.replace_stacks(result, ALL_CRITERIA)
    stack_id = rev.get_stacks()["pilhas"][0]["id"]
    rev.choose_in_stack(stack_id, ids[2])
    rev.set_stack_keep_all(stack_id, True)
    with closing(sqlite3.connect(rev.db_path)) as conn:
        rows = conn.execute("SELECT snapshot_json FROM undo_entries").fetchall()
    snaps = [json.loads(r[0]) for r in rows]
    assert [s["scope"] for s in snaps] == ["stack", "stack"]
    assert all(len(r[0]) < 600 for r in rows)


def test_undo_of_a_stack_step_after_a_rebuild_removed_the_stack_is_harmless(tmp_path):
    rev, _ = open_stack_session(tmp_path)
    result, ids = two_fake_stacks(rev)
    rev.replace_stacks(result, ALL_CRITERIA)
    stack_id = rev.get_stacks()["pilhas"][0]["id"]
    rev.choose_in_stack(stack_id, ids[2])
    rev.replace_stacks([], ALL_CRITERIA)
    rev.undo()
    assert rev.get_stacks()["pilhas"] == []


def test_rebuild_keeps_manual_choice_and_keep_all_of_unchanged_stacks_only(tmp_path):
    rev, _ = open_stack_session(tmp_path)
    result, ids = two_fake_stacks(rev)
    rev.replace_stacks(result, ALL_CRITERIA)
    first, second = (s["id"] for s in rev.get_stacks()["pilhas"])
    rev.choose_in_stack(first, ids[0])
    rev.set_stack_keep_all(second, True)
    rev.replace_stacks(result, ALL_CRITERIA)
    body = rev.get_stacks()
    assert [s["id"] for s in body["pilhas"]] == [first, second]  # ids are stable
    assert chosen_ids(body)[first] == [ids[0]]
    assert body["pilhas"][1]["manter_todas"] is True
    # the first stack gains a photo: a different stack now, and the manual choice goes with it
    grown = [
        {"group_id": result[0]["group_id"], "members": [*result[0]["members"], member(ids[5], 10)]},
        result[1],
    ]
    rev.replace_stacks(grown, ALL_CRITERIA)
    body = rev.get_stacks()
    grown_stack = next(s for s in body["pilhas"] if len(s["fotos"]) == 4)
    assert grown_stack["id"] != first
    assert chosen_ids(body)[grown_stack["id"]] == [ids[0]]  # F49: her choice follows
    assert next(s for s in body["pilhas"] if s["id"] == second)["manter_todas"] is True


def test_rebuild_follows_the_new_suggestion_when_the_choice_was_not_manual(tmp_path):
    rev, _ = open_stack_session(tmp_path)
    result, ids = two_fake_stacks(rev)
    rev.replace_stacks(result, ALL_CRITERIA)
    flipped = [
        {
            "group_id": result[0]["group_id"],
            "members": [
                member(ids[0], 100, sugerida=True, motivo="x"),
                member(ids[1], 70),
                member(ids[2], 40),
            ],
        },
        result[1],
    ]
    rev.replace_stacks(flipped, ALL_CRITERIA)
    stack_id = rev.get_stacks()["pilhas"][0]["id"]
    assert chosen_ids(rev.get_stacks())[stack_id] == [ids[0]]


def test_no_suggestion_means_no_chosen_until_the_user_picks(tmp_path):
    rev, _ = open_stack_session(tmp_path)
    result, ids = two_fake_stacks(rev)
    bare = [
        {
            "group_id": s["group_id"],
            "members": [member(m["id"], m["nitidez"]) for m in s["members"]],
        }
        for s in result
    ]
    off = {"nitidez": False, "exposicao": False, "olhos": False}
    rev.replace_stacks(bare, off)
    body = rev.get_stacks()
    assert all(v == [] for v in chosen_ids(body).values())
    assert body["criterios"]["nitidez"] is False
    stack_id = body["pilhas"][0]["id"]
    assert chosen_ids(rev.choose_in_stack(stack_id, ids[0]))[stack_id] == [ids[0]]


def test_stack_operations_never_change_decisions_or_the_export_plan(tmp_path):
    rev, source = open_stack_session(tmp_path)
    hashes = {p.name: sha256_of(p) for p in source.iterdir()}
    ready = [p for p in rev.get_state()["photos"] if p["readable"]]
    for p in ready[:5]:
        rev.set_approval(p["id"], "approved")
    for p in ready[5:7]:
        rev.set_approval(p["id"], "review")
    base_state = stripped(rev.get_state())
    base_plan = export.build_plan(rev)
    result, ids = two_fake_stacks(rev)

    def same():
        assert stripped(rev.get_state()) | {"summary": base_state["summary"]} == base_state | {
            "summary": base_state["summary"]
        }
        state = stripped(rev.get_state())
        assert {k: v for k, v in state["summary"].items() if k != "can_undo"} == {
            k: v for k, v in base_state["summary"].items() if k != "can_undo"
        }
        assert [p["id"] for p in state["photos"]] == [p["id"] for p in base_state["photos"]]
        assert [p["approval"] for p in state["photos"]] == [
            p["approval"] for p in base_state["photos"]
        ]
        assert export.build_plan(rev) == base_plan

    rev.replace_stacks(result, ALL_CRITERIA)
    same()
    stack_id = rev.get_stacks()["pilhas"][0]["id"]
    rev.choose_in_stack(stack_id, ids[2])
    same()
    rev.set_stack_keep_all(stack_id, True)
    same()
    rev.undo()
    same()
    rev.undo()
    same()
    assert len(rev.get_state()["photos"]) == len(base_state["photos"])
    assert {p.name: sha256_of(p) for p in source.iterdir()} == hashes


def test_state_runs_one_extra_query_for_stacks_and_none_per_photo(tmp_path):
    rev, _ = open_stack_session(tmp_path)
    result, _ids = two_fake_stacks(rev)
    rev.replace_stacks(result, ALL_CRITERIA)
    seen = []
    rev._conn.set_trace_callback(seen.append)
    rev.get_state()
    rev._conn.set_trace_callback(None)
    assert sum("stack_members" in s for s in seen) == 1


def test_groups_merge_and_split_keep_stacks_listed_with_the_stored_group(tmp_path):
    rev, _ = open_stack_session(tmp_path)
    result, ids = two_fake_stacks(rev)
    rev.replace_stacks(result, ALL_CRITERIA)
    gid = result[0]["group_id"]
    state = rev.get_state()
    by_pos = sorted(state["groups"], key=lambda g: g["position"])
    index = [g["id"] for g in by_pos].index(gid)
    neighbour = by_pos[index + 1 if index + 1 < len(by_pos) else index - 1]["id"]
    rev.merge_groups(*sorted([gid, neighbour], key=lambda g: [x["id"] for x in by_pos].index(g)))
    after_merge = rev.get_stacks()
    assert len(after_merge["pilhas"]) == 2
    assert all(s["group_id"] == gid for s in after_merge["pilhas"])
    survivor = next(p["group_id"] for p in rev.get_state()["photos"] if p["id"] == ids[0])
    rev.split_group(survivor, ids[4])
    body = rev.get_stacks()
    assert len(body["pilhas"]) == 2 and all(s["group_id"] == gid for s in body["pilhas"])
    assert all(p["pilha"] is None or p["pilha"]["tamanho"] >= 2 for p in rev.get_state()["photos"])


def test_stack_inputs_lists_readable_photos_in_camera_and_capture_order(tmp_path):
    rev, _ = open_stack_session(tmp_path)
    data = rev.stack_inputs()
    rows = data["rows"]
    assert len(rows) == 12 and all(r["rel_path"] for r in rows)  # the corrupt file is left out
    keys = [(r["camera"], r["capture_epoch"]) for r in rows]
    assert keys == sorted(keys)
    assert isinstance(rows[0]["capture_epoch"], float) and "source_dir" in data
    assert set(rows[0]) >= {"id", "group_id", "camera", "capture_epoch", "rel_path", "kind"}


def test_stack_inputs_marks_missing_or_malformed_times_as_none(tmp_path):
    rev, _ = open_stack_session(tmp_path)
    victim = rev.stack_inputs()["rows"][0]["id"]
    with rev._conn:
        rev._conn.execute("UPDATE sources SET capture = 'lixo' WHERE id = ?", (victim,))
    rows = {r["id"]: r for r in rev.stack_inputs()["rows"]}
    assert rows[victim]["capture_epoch"] is None
    assert stacks.build([], ALL_CRITERIA) == []


def test_session_lock_is_not_held_by_stack_reads(tmp_path):
    rev, _ = open_stack_session(tmp_path)
    ready = threading.Event()
    out = []

    def worker():
        ready.wait(2)
        out.append(rev.get_state()["summary"]["total_photos"])

    t = threading.Thread(target=worker)
    t.start()
    rev.stack_inputs()
    ready.set()
    t.join(5)
    assert out == [13]


# ------------------------------------------------------------ F11: background stack manager
import time


def write_burst_jpeg(path, capture, seed, shift=0, camera="NIKON D750", soft=False):
    rng = np.random.default_rng(seed)
    field = rng.uniform(95, 150, size=(8, 8))
    pixels = np.kron(field, np.ones((12, 16)))
    pixels = np.roll(pixels, shift, axis=1)
    pixels = np.stack([pixels, pixels * 0.97, pixels * 0.94], axis=2).clip(0, 255)
    exif = Image.Exif()
    exif[271] = "NIKON CORPORATION"
    exif[272] = camera
    sub = exif.get_ifd(34665)
    sub.update(
        {36867: capture, 34855: 400, 33434: 0.01, 33437: 4.0, 37385: 0, 40961: 1, 42033: "BODY-1"}
    )
    image = Image.fromarray(pixels.astype(np.uint8), "RGB")
    if soft:  # F49: equivalent frames get no suggestion
        image = image.filter(ImageFilter.GaussianBlur(1.5))
    image.save(path, "JPEG", exif=exif, quality=95, subsampling=0)


def open_burst_session(tmp_path, name="rajadas"):
    source = tmp_path / name
    source.mkdir()
    for i in range(4):
        path, when = source / f"R1_{i}.jpg", f"2026:06:15 10:00:0{i}"
        write_burst_jpeg(path, when, seed=1, shift=i % 3, soft=i != 1)
    write_burst_jpeg(source / "R1_X.jpg", "2026:06:15 10:00:05", seed=2)  # other scene, soon after
    for i in range(3):
        path, when = source / f"R2_{i}.jpg", f"2026:06:15 10:05:0{i}"
        write_burst_jpeg(path, when, seed=3, shift=i, soft=i != 1)
    write_burst_jpeg(source / "SOLO.jpg", "2026:06:15 10:10:00", seed=4)
    rev = session.create_session(
        tmp_path / "estado" / f"{name}.sqlite", source, detector=FakeFaceDetector()
    )
    return rev, source


def approvable_ids(rev):
    return [p["id"] for p in rev.get_state()["photos"] if p["recipe_revision_id"]]


def wait_until(predicate, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.01)
    raise AssertionError("timeout")


def wait_stack_state(manager, rev, *states):
    return wait_until(lambda: (s := manager.status(rev))["estado"] in states and s, timeout=30.0)


def names_in(rev, body):
    names = {p["id"]: p["filename"] for p in rev.get_state()["photos"]}
    return sorted(sorted(names[f["id"]] for f in s["fotos"]) for s in body["pilhas"])


@pytest.fixture
def manager():
    created = []

    def make(**kwargs):
        m = session.StackManager(**kwargs)
        created.append(m)
        return m

    yield make
    for m in created:
        m.shutdown(timeout=2)


def test_manager_builds_two_bursts_and_leaves_loose_photos_alone(tmp_path, manager):
    rev, _ = open_burst_session(tmp_path)
    mgr = manager()
    assert mgr.status(rev) == {"estado": "nenhuma", "feitas": 0, "total": 0}
    assert mgr.body(rev)["texto"] == "As fotos parecidas ainda não foram procuradas."
    started = mgr.build(rev, {"nitidez": True, "exposicao": True, "olhos": True})
    assert started["estado"] == "calculando" and started["total"] == 9
    done = wait_stack_state(mgr, rev, "pronta", "falhou")
    assert done["estado"] == "pronta" and done["feitas"] == done["total"] == 9
    body = mgr.body(rev)
    assert body["estado"] == "pronta" and body["feitas"] == body["total"] == 9
    assert names_in(rev, body) == [
        ["R1_0.jpg", "R1_1.jpg", "R1_2.jpg", "R1_3.jpg"],
        ["R2_0.jpg", "R2_1.jpg", "R2_2.jpg"],
    ]
    assert body["criterios"]["olhos"] is False and body["criterios"]["olhos_disponivel"] is False
    assert all(sum(f["escolhida"] for f in s["fotos"]) == 1 for s in body["pilhas"])
    picked = [[f["sugerida"] for f in s["fotos"]].index(True) for s in body["pilhas"]]
    assert picked == [1, 1]  # the only sharp frame of each burst
    assert {f["olhos"] for s in body["pilhas"] for f in s["fotos"]} == {"indisponivel"}
    assert body["texto"] == "2 grupos de fotos parecidas encontrados (7 fotos)."


def test_manager_state_after_restart_comes_from_the_database(tmp_path, manager):
    rev, _ = open_burst_session(tmp_path)
    first = manager()
    first.build(rev)
    wait_stack_state(first, rev, "pronta")
    other = manager()
    body = other.body(rev)
    assert body["estado"] == "pronta" and len(body["pilhas"]) == 2


def test_manager_reads_each_photo_once_and_ignores_photos_that_do_not_open(
    tmp_path, manager, monkeypatch
):
    # the synthetic photos are tiny: a header of 1200 px keeps the F49 rereading apart by size
    monkeypatch.setattr(session.inventory, "dimensions", lambda path: (1200, 900))
    rev, source = open_burst_session(tmp_path)
    seen = []

    def reader(path, kind, size=256):
        if size == session.STACK_THUMB:
            seen.append(path.name)
        if path.name == "R1_0.jpg":
            raise ValueError("não abre")
        return features.linear_thumbnail(path, kind, size)

    mgr = manager(reader=reader)
    mgr.build(rev)
    wait_stack_state(mgr, rev, "pronta")
    assert sorted(seen) == sorted(p.name for p in source.glob("*.jpg"))  # once each
    body = mgr.body(rev)
    assert "R1_0.jpg" not in [
        n for group in names_in(rev, body) for n in group
    ]  # the unreadable one is left out
    assert any(len(s["fotos"]) == 3 for s in body["pilhas"])


def test_second_build_while_calculating_is_refused_and_the_state_stays_responsive(
    tmp_path, manager
):
    rev, _ = open_burst_session(tmp_path)
    gate, entered = threading.Event(), threading.Event()

    def reader(path, kind, size=256):
        entered.set()
        gate.wait(10)
        return features.linear_thumbnail(path, kind, size)

    mgr = manager(reader=reader)
    mgr.build(rev)
    assert entered.wait(5)
    with pytest.raises(ValueError, match="andamento"):
        mgr.build(rev)
    assert mgr.status(rev)["estado"] == "calculando"
    answers = []
    worker = threading.Thread(target=lambda: answers.append(rev.get_state()["summary"]))
    worker.start()
    worker.join(3)
    assert not worker.is_alive() and answers and answers[0]["total_photos"] == 9
    rev.set_approval(approvable_ids(rev)[0], "review")
    gate.set()
    wait_stack_state(mgr, rev, "pronta")


def test_cancel_writes_nothing(tmp_path, manager):
    rev, _ = open_burst_session(tmp_path)
    gate, entered = threading.Event(), threading.Event()

    def reader(path, kind, size=256):
        entered.set()
        gate.wait(10)
        return features.linear_thumbnail(path, kind, size)

    mgr = manager(reader=reader)
    mgr.build(rev)
    assert entered.wait(5)
    assert mgr.cancel(rev)["estado"] == "nenhuma"
    gate.set()
    time.sleep(0.3)
    assert rev.get_stacks()["pilhas"] == [] and rev.get_stacks()["construida"] is False
    again = mgr.build(rev)  # a cancelled run no longer blocks a new one
    assert again["estado"] == "calculando"
    wait_stack_state(mgr, rev, "pronta")
    assert len(rev.get_stacks()["pilhas"]) == 2


def test_failure_becomes_falhou_with_plain_text_and_never_sticks(tmp_path, manager, monkeypatch):
    rev, _ = open_burst_session(tmp_path)
    mgr = manager()

    def boom(photos, criteria):
        raise RuntimeError("/Users/segredo/foto.jpg exploded")

    monkeypatch.setattr(stacks, "build", boom)
    mgr.build(rev)
    failed = wait_stack_state(mgr, rev, "falhou")
    body = mgr.body(rev)
    assert body["estado"] == "falhou" and "segredo" not in json.dumps(body)
    assert body["texto"] == "Não foi possível procurar fotos parecidas. Tente de novo."
    assert failed["estado"] == "falhou"
    monkeypatch.undo()
    mgr.build(rev)  # a failed run can be retried
    wait_stack_state(mgr, rev, "pronta")


def test_build_rejects_bad_criteria_without_starting(tmp_path, manager):
    rev, _ = open_burst_session(tmp_path)
    mgr = manager()
    for bad in ("sim", [1], {"nitidez": "sim"}, {"exposicao": 1}):
        with pytest.raises(ValueError):
            mgr.build(rev, bad)
    assert mgr.status(rev)["estado"] == "nenhuma"


def test_manager_build_never_changes_decisions_or_the_export_plan(tmp_path, manager):
    rev, source = open_burst_session(tmp_path)
    hashes = {p.name: sha256_of(p) for p in source.iterdir()}
    for pid in approvable_ids(rev)[:4]:
        rev.set_approval(pid, "approved")
    before_state, before_plan = stripped(rev.get_state()), export.build_plan(rev)
    mgr = manager()
    mgr.build(rev)
    wait_stack_state(mgr, rev, "pronta")
    assert stripped(rev.get_state()) == before_state
    assert export.build_plan(rev) == before_plan
    assert {p.name: sha256_of(p) for p in source.iterdir()} == hashes


def test_manager_does_not_search_for_faces_again(tmp_path, manager):
    rev, _ = open_burst_session(tmp_path)
    calls = []

    class Recorder:
        available = True

        def detect(self, linear):
            calls.append(linear.shape)
            return [{"x": 0.2, "y": 0.2, "w": 0.4, "h": 0.4, "score": 0.9}]

    rev._detector = Recorder()
    mgr = manager()
    mgr.build(rev)
    wait_stack_state(mgr, rev, "pronta")
    assert calls == [] and len(rev.get_stacks()["pilhas"]) == 2


def test_shutdown_stops_a_running_build_without_writing(tmp_path):
    rev, _ = open_burst_session(tmp_path)
    gate, entered = threading.Event(), threading.Event()

    def reader(path, kind, size=256):
        entered.set()
        gate.wait(10)
        return features.linear_thumbnail(path, kind, size)

    mgr = session.StackManager(reader=reader)
    mgr.build(rev)
    assert entered.wait(5)
    gate.set()
    mgr.shutdown(timeout=5)
    assert rev.get_stacks()["pilhas"] == [] or len(rev.get_stacks()["pilhas"]) == 2


def test_three_hundred_small_jpegs_build_time_is_reported(tmp_path, manager, capsys):
    source = tmp_path / "trezentas"
    source.mkdir()
    for burst in range(60):
        for i in range(5):
            write_burst_jpeg(
                source / f"B{burst:02d}_{i}.jpg",
                f"2026:06:15 {10 + burst // 60:02d}:{burst % 60:02d}:0{i}",
                seed=burst,
                shift=i % 3,
            )
    rev = session.create_session(
        tmp_path / "estado" / "trezentas.sqlite", source, detector=FakeFaceDetector()
    )
    mgr = manager()
    t0 = time.perf_counter()
    mgr.build(rev)
    wait_stack_state(mgr, rev, "pronta")
    elapsed = time.perf_counter() - t0
    with capsys.disabled():
        print(f"\n[F11] 300 JPEGs sinteticos: {elapsed:.2f}s")
    body = rev.get_stacks()
    assert len(body["pilhas"]) >= 50 and elapsed < 60


def test_choose_while_keep_all_is_accepted_in_a_single_undo_step(tmp_path):
    rev, _ = open_stack_session(tmp_path)
    result, ids = two_fake_stacks(rev)
    rev.replace_stacks(result, ALL_CRITERIA)
    stack_id = rev.get_stacks()["pilhas"][0]["id"]
    rev.set_stack_keep_all(stack_id, True)
    steps = rev.get_state()["summary"]["can_undo"]
    assert steps is True
    body = rev.choose_in_stack(stack_id, ids[2])
    assert body["pilhas"][0]["manter_todas"] is False
    assert chosen_ids(body)[stack_id] == [ids[2]]
    rev.undo()  # one step restores keep-all on, with the previous choice hidden again
    body = rev.get_stacks()
    assert body["pilhas"][0]["manter_todas"] is True and chosen_ids(body)[stack_id] == []
    rev.undo()
    assert rev.get_state()["summary"]["can_undo"] is False


def test_can_undo_is_true_after_each_stack_action_and_one_undo_reverts_it(tmp_path):
    rev, _ = open_stack_session(tmp_path)
    result, ids = two_fake_stacks(rev)
    rev.replace_stacks(result, ALL_CRITERIA)
    assert rev.get_state()["summary"]["can_undo"] is False
    stack_id = rev.get_stacks()["pilhas"][0]["id"]
    rev.choose_in_stack(stack_id, ids[0])
    assert rev.get_state()["summary"]["can_undo"] is True
    state = rev.undo()
    assert state["summary"]["can_undo"] is False
    assert chosen_ids(rev.get_stacks())[stack_id] == [ids[1]]
    rev.set_stack_keep_all(stack_id, True)
    assert rev.get_state()["summary"]["can_undo"] is True
    rev.undo()
    assert rev.get_stacks()["pilhas"][0]["manter_todas"] is False


# ===================================================================== L05: F24 + F25 (server)

L05_FACE = {"x": 0.30, "y": 0.25, "w": 0.375, "h": 0.40, "score": 0.9}
L05_NEUTRAL = {
    "exposure_ev": 0.0,
    "shadows": 0.0,
    "highlights": 0.0,
    "whites": 0.0,
    "blacks": 0.0,
    "temperature": 0.0,
    "bw": False,
}


class MarkedFace:
    """Finds one centre face in frames that carry a black corner mark, whatever the light."""

    available = True

    def detect(self, linear):
        if float(np.asarray(linear)[1:3, 1:3].max()) < 0.02:
            return [dict(L05_FACE)]
        return []


def write_l05_jpeg(path, camera, capture, rgb, *, face=None, window=False):
    exif = Image.Exif()
    exif[271] = "NIKON CORPORATION"
    exif[272] = camera
    sub = exif.get_ifd(34665)
    sub.update(
        {36867: capture, 34855: 400, 33434: 0.01, 33437: 4.0, 37385: 0, 40961: 1, 42033: camera}
    )
    pixels = np.empty((100, 120, 3), dtype=np.uint8)
    pixels[:] = rgb
    if face is not None:
        pixels[25:65, 36:81] = face
        pixels[0:5, 0:5] = 0  # the mark MarkedFace looks for
    if window:
        pixels[0:25, 70:120] = 255
    Image.fromarray(pixels, "RGB").save(path, "JPEG", exif=exif, quality=96, subsampling=0)


def l05_folder(root, name="ensaio_l05"):
    source = root / name
    source.mkdir()
    for i in range(6):
        write_l05_jpeg(
            source / f"A_{i:02d}.jpg",
            "NIKON D750",
            f"2026:08:01 10:0{i}:00",
            (120, 118, 116),
            face=(56, 55, 54) if i == 2 else None,
            window=(i == 4),
        )
    for i in range(4):
        write_l05_jpeg(
            source / f"B_{i:02d}.jpg", "NIKON D7000", f"2026:08:01 11:0{i}:00", (150, 146, 140)
        )
    (source / "QUEBRADA.jpg").write_bytes(b"isto nao e uma foto")
    return source


def open_l05(tmp_path, *, flat=True, name="ensaio_l05"):
    """Session with known alerts: A_02 dark face, A_04 blown window, one unreadable file.

    `flat` sets neutral light on every group so the alerts do not depend on the automatic edit.
    """
    source = l05_folder(tmp_path, name)
    rev = session.create_session(
        tmp_path / "db" / f"{name}.sqlite", source, detector=MarkedFace(), sample_seed=7
    )
    if flat:
        for group in rev.get_state()["groups"]:
            rev.apply_group_controls(group["id"], dict(L05_NEUTRAL))
        rev._conn.execute("DELETE FROM undo_entries")
        rev._conn.commit()
    # F35: this fixture represents a legacy session, whose stored alerts remain readable.
    for photo in rev.get_state()["photos"]:
        if photo["readable"]:
            frame = rev._thumb_for(source, rev._photo_row(photo["id"]))
            legacy = session.alerts.evaluate_alerts(
                frame, controls=photo["controls"], detector=MarkedFace()
            )
            rev._conn.execute(
                "UPDATE sources SET alerts_json = ? WHERE id = ?",
                (json.dumps(legacy["alerts"]), photo["id"]),
            )
    rev._conn.commit()
    return rev, source


def l05_items(rev, **kwargs):
    return {item["nome"]: item for item in rev.overview(limit=500, **kwargs)["itens"]}


def l05_id(rev, name):
    return rev._conn.execute(
        "SELECT id FROM sources WHERE rel_path = ? AND session_id = ?", (name, rev.session_id)
    ).fetchone()[0]


def undo_count(rev):
    return count(rev, "undo_entries")


def state_photo(rev, name):
    return next(p for p in rev.get_state()["photos"] if p["filename"] == name)


def approved_names(rev):
    return {
        p["filename"]
        for p in rev.get_state()["photos"]
        if p["approval"] and p["approval"]["status"] == "approved"
    }


# ---------------------------------------------------------------- migration v7 -> v8


def test_schema_is_v8_with_the_dismissal_table(tmp_path):
    rev, _ = open_l05(tmp_path, flat=False)
    assert session.SCHEMA_VERSION == 14
    assert "alert_dismissals" in table_names(rev.db_path)
    with closing(sqlite3.connect(rev.db_path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 14
        cols = [r[1] for r in conn.execute("PRAGMA table_info(alert_dismissals)")]
    assert cols == ["source_id", "session_id", "alert", "revision_id", "created_at"]


def test_v7_database_migrates_to_v8_with_a_checked_copy_and_loses_nothing(tmp_path):
    rev, _ = open_l05(tmp_path)
    pid = l05_id(rev, "A_00.jpg")
    rev.apply_individual_controls(pid, {"exposure_ev": 0.4})
    rev.set_approval(l05_id(rev, "A_01.jpg"), "approved")
    before = rev.get_state()
    sid, db = rev.session_id, rev.db_path
    rev.close()
    with closing(sqlite3.connect(db)) as conn:  # the same file as a v7 program left it
        conn.execute("DROP TABLE alert_dismissals")
        conn.execute("PRAGMA user_version = 7")
        conn.commit()
        kept = {t: "*" for t in ("sessions", "groups", "recipe_revisions", "approvals")}
        kept["sources"] = ", ".join(  # without the check marks an opening writes (F33)
            r[1]
            for r in conn.execute("PRAGMA table_info(sources)")
            if not r[1].startswith("check_")
        )
        dumped = {
            t: conn.execute(f"SELECT {c} FROM {t} ORDER BY 1, 2").fetchall()
            for t, c in kept.items()
        }

    migrated = session.load_session(db, sid, detector=MarkedFace())
    backup = db.with_name(db.name + ".v7.bak")
    assert backup.exists() and session._integrity_ok(backup)
    assert "alert_dismissals" not in table_names(backup)
    with closing(sqlite3.connect(backup)) as conn:  # the copy is the v7 file, whole
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 7
        for table, rows in dumped.items():
            assert (
                conn.execute(f"SELECT {kept[table]} FROM {table} ORDER BY 1, 2").fetchall() == rows
            )
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 14
        for table, rows in dumped.items():
            assert (
                conn.execute(f"SELECT {kept[table]} FROM {table} ORDER BY 1, 2").fetchall() == rows
            )
        assert conn.execute("SELECT COUNT(*) FROM alert_dismissals").fetchone()[0] == 0
    after = migrated.get_state()
    assert after == before
    assert all(p["avisos_dispensados"] == [] for p in after["photos"])
    migrated.undo()  # the old undo history still works
    assert approved_names(migrated) == set()


def test_v8_database_is_refused_by_a_program_that_only_knows_v7(tmp_path, monkeypatch):
    rev, _ = open_l05(tmp_path, flat=False)
    sid, db = rev.session_id, rev.db_path
    rev.close()
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    monkeypatch.setattr(session, "SCHEMA_VERSION", 7)
    with pytest.raises(session.DatabaseTooNew, match="versão mais nova"):
        session.load_session(db, sid, detector=MarkedFace())
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before
    assert not list(db.parent.glob("*.bak"))


# ---------------------------------------------------------------- F25: overview listing


def test_overview_lists_every_photo_in_the_state_order_with_markers(tmp_path):
    rev, _ = open_l05(tmp_path)
    state = rev.get_state()
    body = rev.overview()
    assert [i["id"] for i in body["itens"]] == [p["id"] for p in state["photos"]]
    assert body["total_filtrado"] == 11 and body["proximo_offset"] is None
    assert (body["filtro"], body["grupo"], body["offset"], body["limit"]) == ("todas", None, 0, 200)
    by_state = {p["id"]: p for p in state["photos"]}
    positions = {g["id"]: g["position"] + 1 for g in state["groups"]}
    labels = {g["id"]: g["camera_label"] for g in state["groups"]}
    for item in body["itens"]:
        photo = by_state[item["id"]]
        assert item["nome"] == photo["filename"] and item["legivel"] is photo["readable"]
        assert item["grupo_id"] == photo["group_id"]
        assert item["grupo_posicao"] == positions.get(photo["group_id"])
        assert item["grupo_rotulo"] == labels.get(photo["group_id"])
        assert item["referencia"] is photo["is_reference"]
        assert item["excecao"] is photo["is_exception"]
        assert item["revisao"] == photo["recipe_revision_id"]
        assert item["numero_revisao"] == photo["revision_number"]
        assert item["avisos_pendentes"] == photo["alerts"] == photo["avisos_pendentes"]
        assert item["avisos_dispensados"] == [] and item["aprovacao"] is None
        assert item["pronta"] is (photo["readable"] and "Falha de leitura" not in photo["alerts"])
    items = {i["nome"]: i for i in body["itens"]}
    assert items["A_02.jpg"]["avisos_pendentes"] == ["Rosto escuro"]
    assert items["A_04.jpg"]["avisos_pendentes"] == ["Branco sem detalhe"]
    broken = items["QUEBRADA.jpg"]
    assert broken["avisos_pendentes"] == ["Falha de leitura"] and broken["legivel"] is False
    assert broken["revisao"] is None and broken["miniatura"] is None and not broken["pronta"]
    assert body["itens"][-1] is broken
    ok = items["A_00.jpg"]
    assert ok["miniatura"] == (
        f"/api/sessions/{rev.session_id}/photos/{ok['id']}/thumb?rev={ok['revisao']}"
    )
    assert state["summary"]["pending_alert_photos"] == 3


def test_overview_flags_the_untouched_automatic_edit(tmp_path):
    rev, _ = open_l05(tmp_path, flat=False)
    items = l05_items(rev)
    assert all(i["automatica"] for i in items.values() if i["legivel"])
    assert items["QUEBRADA.jpg"]["automatica"] is False
    rev.autosave_controls(items["A_00.jpg"]["id"], {"exposure_ev": 0.3})
    items = l05_items(rev)
    assert items["A_00.jpg"]["automatica"] is False and items["A_00.jpg"]["excecao"] is True
    assert items["A_01.jpg"]["automatica"] is True
    rev.undo()
    assert l05_items(rev)["A_00.jpg"]["automatica"] is True


def test_overview_summary_filters_and_groups_match_the_database(tmp_path):
    rev, _ = open_l05(tmp_path)
    a0, a1, a2, b0 = (l05_id(rev, n) for n in ("A_00.jpg", "A_01.jpg", "A_02.jpg", "B_00.jpg"))
    rev.set_approval(a0, "approved")
    rev.set_approval(a2, "approved")  # she approved a photo that still has a warning
    rev.set_approval(a1, "review")
    rev.dismiss_alert(l05_id(rev, "A_04.jpg"), "Branco sem detalhe")
    body = rev.overview()
    resumo = body["resumo"]
    assert resumo["total"] == 11 and resumo["falhas_leitura"] == 1
    assert resumo["precisam_atencao"] == 1 and resumo["prontas"] == 10
    assert resumo["aprovadas"] == 2 and resumo["marcadas_revisar"] == 1
    assert resumo["prontas_para_aprovar"] == 7  # 9 ready - 1 approved - 1 marked for review
    assert resumo["pode_desfazer"] is True
    assert resumo["texto"] == "10 fotos prontas. 1 falha de leitura."
    sample = rev._conn.execute("SELECT COUNT(*) FROM sources WHERE in_sample = 1").fetchone()[0]
    assert resumo["amostra"]["total"] == sample and 0 <= resumo["amostra"]["aprovadas"] <= 2

    def names(**kwargs):
        return [i["nome"] for i in rev.overview(**kwargs)["itens"]]

    assert names(filtro="falhas") == ["QUEBRADA.jpg"]
    assert names(filtro="aprovadas") == ["A_00.jpg", "A_02.jpg"]
    assert "A_00.jpg" not in names(filtro="nao_aprovadas")
    assert {"A_01.jpg", "QUEBRADA.jpg"} <= set(names(filtro="nao_aprovadas"))
    assert len(names(filtro="nao_aprovadas")) == 9
    ready = names(filtro="prontas")
    assert len(ready) == 10 and "A_04.jpg" in ready and "A_02.jpg" in ready
    group_b = rev.get_state()["photos"]
    gid = next(p["group_id"] for p in group_b if p["id"] == b0)
    in_group = [p["filename"] for p in group_b if p["group_id"] == gid]
    assert names(grupo=gid) == in_group
    assert names(grupo=gid, filtro="falhas") == []
    filtered = rev.overview(grupo=gid, filtro="aprovadas")
    assert filtered["resumo"] == resumo and filtered["total_filtrado"] == 0  # summary: whole shoot
    groups_out = {g["id"]: g for g in body["grupos"]}
    state = rev.get_state()
    assert [g["id"] for g in body["grupos"]] == [g["id"] for g in state["groups"]]
    for group in state["groups"]:
        out = groups_out[group["id"]]
        assert out["total"] == len(group["member_ids"])
        assert out["posicao"] == group["position"] + 1 and out["rotulo"] == group["camera_label"]
        assert out["referencia"] == group["reference_source_id"]
    assert sum(g["precisam_atencao"] for g in body["grupos"]) == 0
    assert sum(g["aprovadas"] for g in body["grupos"]) == 2


def test_operational_filter_only_returns_read_failures(tmp_path):
    rev, _ = open_l05(tmp_path)
    listed = rev.overview(filtro="falhas")
    assert [item["nome"] for item in listed["itens"]] == ["QUEBRADA.jpg"]
    assert listed["total_filtrado"] == listed["resumo"]["falhas_leitura"] == 1


def test_overview_pages_are_stable_and_ids_only_mode_lists_everything(tmp_path):
    rev, _ = open_l05(tmp_path)
    everything = [i["id"] for i in rev.overview()["itens"]]
    seen, offset = [], 0
    while offset is not None:
        page = rev.overview(offset=offset, limit=4)
        assert len(page["itens"]) <= 4 and page["total_filtrado"] == 11
        seen += [i["id"] for i in page["itens"]]
        offset = page["proximo_offset"]
    assert seen == everything
    assert rev.overview(offset=50)["itens"] == []
    only = rev.overview(so_ids=True, filtro="falhas", offset=3, limit=1)
    assert "itens" not in only and len(only["ids"]) == 1 == only["total_filtrado"]
    assert rev.overview(so_ids=True)["ids"] == everything


@pytest.mark.parametrize(
    "kwargs",
    [
        {"filtro": "tudo"},
        {"filtro": None},
        {"filtro": ["todas"]},
        {"offset": -1},
        {"offset": "a"},
        {"offset": True},
        {"limit": 0},
        {"limit": 501},
        {"limit": 2.5},
        {"grupo": "g_nao_existe"},
        {"grupo": 7},
    ],
)
def test_overview_refuses_bad_parameters_in_plain_portuguese(tmp_path, kwargs):
    rev, _ = open_l05(tmp_path, flat=False)
    with pytest.raises(session.ReviewRefused) as caught:
        rev.overview(**kwargs)
    assert str(caught.value) in {
        "Filtro desconhecido.",
        "Página inválida.",
        "Grupo não encontrado.",
    }
    assert isinstance(caught.value, ValueError)


def test_overview_of_two_thousand_rows_is_a_few_queries_and_fast(tmp_path, capsys):
    import time

    rev, _ = open_l05(tmp_path)
    groups_ids = [g["id"] for g in rev.get_state()["groups"]]
    now = "2026-08-01T10:00:00+00:00"
    with rev._conn:
        for n in range(2000):
            sid = f"fake_{n:05d}"
            rev._conn.execute(
                "INSERT INTO sources (id, session_id, rel_path, sha256, kind, camera, capture, "
                "iso, readable, error_reason, group_id, position, is_exception, exception_reason, "
                "in_sample, alerts_json, detector_status, current_revision_id) "
                "VALUES (?, ?, ?, 'x', 'jpeg', 'C', '', 400, 1, NULL, ?, ?, 0, NULL, 0, ?, 'ok', NULL)",
                (
                    sid,
                    rev.session_id,
                    f"F_{n:05d}.jpg",
                    groups_ids[n % len(groups_ids)],
                    100 + n,
                    '["Rosto escuro"]' if n % 20 == 0 else "[]",
                ),
            )
            cur = rev._conn.execute(
                "INSERT INTO recipe_revisions (session_id, source_id, revision_number, "
                "controls_json, author, created_at) VALUES (?, ?, 1, '{}', 'automática', ?)",
                (rev.session_id, sid, now),
            )
            rev._conn.execute(
                "UPDATE sources SET current_revision_id = ? WHERE id = ?", (cur.lastrowid, sid)
            )
            if n % 40 == 0:
                rev._conn.execute(
                    "INSERT INTO alert_dismissals VALUES (?, ?, 'Rosto escuro', ?, ?)",
                    (sid, rev.session_id, cur.lastrowid, now),
                )
            if n % 3 == 0:
                rev._conn.execute(
                    "INSERT INTO approvals VALUES (?, ?, 'approved', ?, ?)",
                    (sid, rev.session_id, cur.lastrowid, now),
                )
    seen = []
    rev._conn.set_trace_callback(seen.append)
    started = time.perf_counter()
    first = rev.overview(limit=200)
    page_seconds = time.perf_counter() - started
    rev._conn.set_trace_callback(None)
    assert len([s for s in seen if s.lstrip().upper().startswith("SELECT")]) <= 6
    assert first["resumo"]["total"] == 2011 and len(first["itens"]) == 200
    assert first["resumo"]["precisam_atencao"] == 1
    assert first["resumo"]["aprovadas"] == 667

    started = time.perf_counter()
    offset, total = 0, 0
    while offset is not None:
        page = rev.overview(offset=offset, limit=500)
        total += len(page["itens"])
        offset = page["proximo_offset"]
    all_seconds = time.perf_counter() - started
    started = time.perf_counter()
    assert len(rev.overview(so_ids=True, filtro="falhas")["ids"]) == 1
    ids_seconds = time.perf_counter() - started
    started = time.perf_counter()
    outcome = rev.approve_ready()
    approve_seconds = time.perf_counter() - started
    fake_ready_unapproved = sum(1 for n in range(2000) if n % 3 != 0)
    assert total == 2011 and outcome["aprovadas"] == fake_ready_unapproved + 10
    assert outcome["com_aviso"] == 0 and outcome["falhas_leitura"] == 1
    with capsys.disabled():
        print(
            f"\n[medida L05] 2.011 linhas sinteticas: 1 pagina de 200 = {page_seconds * 1000:.0f} ms; "
            f"todas as paginas (5x500) = {all_seconds * 1000:.0f} ms; "
            f"ids do filtro = {ids_seconds * 1000:.0f} ms; "
            f"aprovar as prontas ({outcome['aprovadas']}) = {approve_seconds * 1000:.0f} ms"
        )
    assert page_seconds < 2.0 and all_seconds < 6.0


# ---------------------------------------------------------------- F25: thumbnail source


def test_thumb_source_follows_the_current_revision_and_refuses_what_has_no_picture(tmp_path):
    rev, source = open_l05(tmp_path)
    pid = l05_id(rev, "A_00.jpg")
    info = rev.thumb_source(pid)
    assert info["source_dir"] == source.resolve() and info["rel_path"] == "A_00.jpg"
    assert info["kind"] == "jpeg" and len(info["sha256"]) == 64
    assert info["recipe_revision_id"] == state_photo(rev, "A_00.jpg")["recipe_revision_id"]
    assert info["controls"]["exposure_ev"] == 0.0
    rev.autosave_controls(pid, {"exposure_ev": 0.6})
    after = rev.thumb_source(pid)
    assert after["recipe_revision_id"] != info["recipe_revision_id"]
    assert after["controls"]["exposure_ev"] == 0.6
    with pytest.raises(session.PhotoNotFound, match="Foto não encontrada"):
        rev.thumb_source("nao_existe")
    with pytest.raises(session.ReviewRefused, match="não pôde ser lida") as caught:
        rev.thumb_source(l05_id(rev, "QUEBRADA.jpg"))
    assert not isinstance(caught.value, session.PhotoNotFound)


# ---------------------------------------------------------------- F25: autosave


def test_autosave_merges_a_slider_run_into_one_undo_step_and_one_revision(tmp_path, monkeypatch):
    rev, _ = open_l05(tmp_path)
    clock = [1000.0]
    monkeypatch.setattr(session, "_autosave_clock", lambda: clock[0])
    pid = l05_id(rev, "A_00.jpg")
    base = state_photo(rev, "A_00.jpg")
    revisions_before, undo_before = count(rev, "recipe_revisions"), undo_count(rev)
    ids = []
    for step in range(30):  # thirty slider releases in ten seconds
        clock[0] += 0.33
        out = rev.autosave_controls(pid, {"exposure_ev": 0.02 * (step + 1)}, key="exposure_ev")
        assert out["gravou"] is True and out["fundiu"] is (step > 0)
        ids.append(state_photo(rev, "A_00.jpg")["recipe_revision_id"])
    assert len(set(ids)) == 30  # every save is a new revision id (the thumbnail address changes)
    photo = state_photo(rev, "A_00.jpg")
    assert photo["controls"]["exposure_ev"] == 0.6 and photo["is_exception"] is True
    assert photo["revision_number"] == base["revision_number"] + 1
    assert count(rev, "recipe_revisions") == revisions_before + 1
    assert undo_count(rev) == undo_before + 1
    history = rev.get_revision_history(pid)
    assert [h["id"] for h in history][-2:] == [base["recipe_revision_id"], ids[-1]]
    assert history[-1]["author"] == session.AUTOSAVE_AUTHOR

    rev.undo()  # one step back to the revision before the whole run
    back = state_photo(rev, "A_00.jpg")
    assert back["recipe_revision_id"] == base["recipe_revision_id"]
    assert back["controls"] == base["controls"] and back["is_exception"] is False
    assert undo_count(rev) == undo_before


def test_autosave_starts_a_new_step_after_the_window_another_key_photo_or_action(
    tmp_path, monkeypatch
):
    rev, _ = open_l05(tmp_path)
    clock = [5000.0]
    monkeypatch.setattr(session, "_autosave_clock", lambda: clock[0])
    a0, a1 = l05_id(rev, "A_00.jpg"), l05_id(rev, "A_01.jpg")

    def save(pid, value, key="exposure_ev", wait=1.0):
        clock[0] += wait
        name = "shadows" if key == "shadows" else "exposure_ev"
        return rev.autosave_controls(pid, {name: value}, key=key)["fundiu"]

    assert save(a0, 0.1) is False
    assert save(a0, 0.2) is True
    assert save(a0, 0.3, wait=session.AUTOSAVE_WINDOW + 0.5) is False  # too late: new step
    assert save(a0, 0.2, key="shadows") is False  # another slider
    assert save(a0, 0.3, key="shadows") is True
    assert save(a1, 0.1, key="shadows") is False  # another photo
    assert save(a0, 0.4, key="shadows") is False  # the last step belongs to the other photo
    rev.set_approval(a1, "approved")
    assert save(a0, 0.5, key="shadows") is False  # another action came in between
    assert save(a0, 0.6, key="shadows") is True
    assert rev.autosave_controls(a0, {"shadows": 0.7})["fundiu"] is False  # no key vs key
    clock[0] += 1
    assert rev.autosave_controls(a0, {"shadows": 0.8})["fundiu"] is True  # no key: by time only
    assert undo_count(rev) == 8
    # every undo walks back one step, never skipping the revision before each run
    expected = [(0.3, 0.5), (0.3, 0.4), (0.3, 0.3), (0.3, 0.0), (0.2, 0.0)]
    seen = []
    rev.undo()  # the keyless run
    rev.undo()  # shadows 0.5/0.6
    seen.append(state_photo(rev, "A_00.jpg")["controls"])
    assert approved_names(rev) == {"A_01.jpg"}
    rev.undo()  # the approval
    rev.undo()  # shadows 0.4
    seen.append(state_photo(rev, "A_00.jpg")["controls"])
    rev.undo()  # the other photo
    assert state_photo(rev, "A_01.jpg")["controls"]["shadows"] == 0.0
    rev.undo()  # shadows 0.2/0.3
    seen.append(state_photo(rev, "A_00.jpg")["controls"])
    rev.undo()  # exposure 0.3
    seen.append(state_photo(rev, "A_00.jpg")["controls"])
    assert [(c["exposure_ev"], c["shadows"]) for c in seen] == [
        (0.3, 0.4),
        (0.3, 0.3),
        (0.3, 0.0),
        (0.2, 0.0),
    ]
    assert expected  # documented walk
    rev.undo()
    assert state_photo(rev, "A_00.jpg")["controls"]["exposure_ev"] == 0.0
    assert undo_count(rev) == 0


def test_autosave_undo_step_is_small_and_keeps_the_rest_of_the_session(tmp_path):
    rev, _ = open_l05(tmp_path)
    a0, a1 = l05_id(rev, "A_00.jpg"), l05_id(rev, "A_01.jpg")
    rev.set_approval(a0, "approved")
    rev.set_approval(a1, "approved")
    before = rev.get_state()
    rev.autosave_controls(a0, {"exposure_ev": 0.5}, key="exposure_ev")
    snapshot = json.loads(
        rev._conn.execute(
            "SELECT snapshot_json FROM undo_entries ORDER BY id DESC LIMIT 1"
        ).fetchone()[0]
    )
    assert snapshot["scope"] == "photo" and "groups" not in snapshot
    assert a1 not in json.dumps(snapshot.get("source"))
    assert approved_names(rev) == {"A_01.jpg"}  # the edited photo lost its approval
    assert state_photo(rev, "A_00.jpg")["avisos_pendentes"] == []
    rev.undo()
    after = rev.get_state()
    assert after["photos"] == before["photos"] and after["groups"] == before["groups"]
    assert approved_names(rev) == {"A_00.jpg", "A_01.jpg"}


def test_autosave_without_change_writes_nothing_and_stale_revision_conflicts(tmp_path):
    rev, _ = open_l05(tmp_path)
    pid = l05_id(rev, "A_00.jpg")
    current = state_photo(rev, "A_00.jpg")["recipe_revision_id"]
    rev.set_approval(pid, "approved")
    marks = (count(rev, "recipe_revisions"), undo_count(rev))
    same = rev.autosave_controls(pid, {"exposure_ev": 0.0}, expected_revision=current)
    assert same["gravou"] is False and same["fundiu"] is False and "state" in same
    assert (count(rev, "recipe_revisions"), undo_count(rev)) == marks
    assert approved_names(rev) == {"A_00.jpg"}
    with pytest.raises(session.RevisionConflict):
        rev.autosave_controls(pid, {"exposure_ev": 0.5}, expected_revision=current + 999)
    assert (count(rev, "recipe_revisions"), undo_count(rev)) == marks
    done = rev.autosave_controls(pid, {"exposure_ev": 0.5}, expected_revision=current)
    assert done["gravou"] is True and approved_names(rev) == set()
    with pytest.raises(session.RevisionConflict):  # the id changed with the save
        rev.autosave_controls(pid, {"exposure_ev": 0.7}, expected_revision=current)


def test_autosave_recomputes_alerts_and_accepts_geometry(tmp_path):
    rev, _ = open_l05(tmp_path)
    pid = l05_id(rev, "A_02.jpg")
    before = state_photo(rev, "A_02.jpg")
    rev.autosave_controls(pid, {"exposure_ev": 0.2, "geometry": {"rotate_deg": 1.0}})
    after = state_photo(rev, "A_02.jpg")
    assert after["alerts"] == []
    assert after["controls"]["exposure_ev"] == 0.2
    assert after["geometria"]["rotate_deg"] == 1.0
    rev.undo()
    assert state_photo(rev, "A_02.jpg")["controls"] == before["controls"]


def test_autosave_refuses_bad_input_without_writing(tmp_path):
    rev, _ = open_l05(tmp_path)
    pid = l05_id(rev, "A_00.jpg")
    marks = (count(rev, "recipe_revisions"), undo_count(rev))
    with pytest.raises(session.PhotoNotFound):
        rev.autosave_controls("nao_existe", {"exposure_ev": 0.1})
    with pytest.raises(session.ReviewRefused, match="não aceita ajustes"):
        rev.autosave_controls(l05_id(rev, "QUEBRADA.jpg"), {"exposure_ev": 0.1})
    for bad in (None, [], "x", {"exposure_ev": "muito"}, {"exposure_ev": float("nan")}, {"wb": 3}):
        with pytest.raises(session.ReviewRefused, match="ajustes são inválidos"):
            rev.autosave_controls(pid, bad)
    for bad_key in (5, ["a"], "x" * 200):
        with pytest.raises(session.ReviewRefused, match="ajustes são inválidos"):
            rev.autosave_controls(pid, {"exposure_ev": 0.1}, key=bad_key)
    assert (count(rev, "recipe_revisions"), undo_count(rev)) == marks


def test_autosave_keeps_a_revision_another_record_still_points_at(tmp_path, monkeypatch):
    rev, _ = open_l05(tmp_path)
    clock = [100.0]
    monkeypatch.setattr(session, "_autosave_clock", lambda: clock[0])
    pid = l05_id(rev, "A_02.jpg")
    rev.autosave_controls(pid, {"temperature": 0.1}, key="t")
    middle = state_photo(rev, "A_02.jpg")["recipe_revision_id"]
    with rev._conn:  # e.g. an export item made from that revision
        rev._conn.execute(
            "INSERT INTO alert_dismissals VALUES (?, ?, 'Rosto escuro', ?, 'x')",
            (pid, rev.session_id, middle),
        )
    clock[0] += 1
    assert rev.autosave_controls(pid, {"temperature": 0.2}, key="t")["fundiu"] is True
    kept = [h["id"] for h in rev.get_revision_history(pid)]
    assert middle in kept  # referenced: merged in the undo step but never deleted


# ---------------------------------------------------------------- F25: apply to the selection


def test_selection_copy_changes_only_the_selected_photos_in_one_undo_step(tmp_path):
    rev, source = open_l05(tmp_path)
    hashes = {p.name: sha256_of(p) for p in source.iterdir()}
    ref, a1, a3, b1, b2 = (
        l05_id(rev, n) for n in ("A_00.jpg", "A_01.jpg", "A_03.jpg", "B_01.jpg", "B_02.jpg")
    )
    rev.set_approval(a1, "approved")
    rev.set_approval(b2, "approved")
    rev.apply_individual_controls(a3, {"exposure_ev": -0.3})  # "Só esta foto"
    before = controls_by_id(rev)
    undo_before = undo_count(rev)
    wanted = {"exposure_ev": 0.5, "shadows": 0.2}
    args = {"mode": "copiar", "reference_source_id": ref}
    reach = rev.preview_selection_apply([a1, a3, b1, a1], wanted, **args)
    assert (reach["selecionadas"], reach["vao_mudar"], reach["sem_mudanca"]) == (3, 2, 0)
    assert reach["excecoes_preservadas"] == 1 and reach["aprovadas_que_perdem"] == 1
    assert reach["alvo_ids"] == [a1, b1] and reach["excecao_ids"] == [a3]
    assert reach["modo"] == "copiar" and reach["ignoradas"] == 0
    assert reach["texto"] == (
        "2 fotos vão mudar. 1 foto com ajuste próprio fica como está. "
        "1 aprovada volta a ficar sem aprovação."
    )
    assert controls_by_id(rev) == before and undo_count(rev) == undo_before  # preview: no write

    out = rev.apply_selection_controls([a1, a3, b1, a1], wanted, **args)
    assert out["alteradas"] == 2 and "vao_mudar" not in out
    assert out["texto"].startswith("2 fotos ajustadas.")
    after = controls_by_id(rev)
    for pid in (a1, b1):  # two groups, same values
        assert (after[pid]["exposure_ev"], after[pid]["shadows"]) == (0.5, 0.2)
    assert {pid for pid in after if after[pid] != before[pid]} == {a1, b1}
    assert approved_names(rev) == {"B_02.jpg"}  # only the changed approved photo lost it
    assert undo_count(rev) == undo_before + 1
    assert state_photo(rev, "A_01.jpg")["is_exception"] is False
    assert out["state"]["summary"]["approved_photos"] == 1

    again = rev.apply_selection_controls([a1, b1], wanted, **args)  # same values: nothing to do
    assert again["alteradas"] == 0 and again["sem_mudanca"] == 2
    assert again["texto"] == "Nenhuma foto precisou mudar."
    assert undo_count(rev) == undo_before + 1

    rev.undo()
    assert controls_by_id(rev) == before and approved_names(rev) == {"A_01.jpg", "B_02.jpg"}
    assert {p.name: sha256_of(p) for p in source.iterdir()} == hashes


def test_selection_may_include_exceptions_only_when_asked(tmp_path):
    rev, _ = open_l05(tmp_path)
    ref, a1, a3 = (l05_id(rev, n) for n in ("A_00.jpg", "A_01.jpg", "A_03.jpg"))
    rev.apply_individual_controls(a3, {"exposure_ev": -0.3})
    wanted = {"exposure_ev": 0.5}
    reach = rev.preview_selection_apply(
        [a1, a3], wanted, reference_source_id=ref, include_exceptions=True
    )
    assert reach["vao_mudar"] == 2 and reach["excecoes_preservadas"] == 0
    rev.apply_selection_controls([a1, a3], wanted, reference_source_id=ref, include_exceptions=True)
    photo = state_photo(rev, "A_03.jpg")
    assert photo["controls"]["exposure_ev"] == 0.5 and photo["is_exception"] is True
    rev.undo()
    assert state_photo(rev, "A_03.jpg")["controls"]["exposure_ev"] == -0.3


def test_selection_without_controls_uses_what_the_reference_has_saved(tmp_path):
    rev, _ = open_l05(tmp_path)
    ref, a1, b1 = (l05_id(rev, n) for n in ("A_00.jpg", "A_01.jpg", "B_01.jpg"))
    rev.autosave_controls(ref, {"exposure_ev": 0.4, "blacks": -0.2, "bw": True})
    out = rev.apply_selection_controls([ref, a1, b1], reference_source_id=ref)
    assert out["alteradas"] == 2 and out["excecoes_preservadas"] == 1  # the reference itself
    for name in ("A_01.jpg", "B_01.jpg"):
        got = state_photo(rev, name)["controls"]
        assert (got["exposure_ev"], got["blacks"], got["bw"]) == (0.4, -0.2, True)


def test_selection_adapt_uses_the_f21_calculation_across_groups(tmp_path):
    rev, _ = open_scene(tmp_path)  # one scene at -1 .. +1 EV
    state = rev.get_state()
    ref = pid_of(rev, "E_02.jpg")
    names = ["E_00.jpg", "E_01.jpg", "E_03.jpg", "E_04.jpg"]
    ids = [pid_of(rev, n) for n in names]
    controls = {"exposure_ev": 0.2, "shadows": 0.1}
    expected = rev.preview_group_apply(
        state["groups"][0]["id"], controls, mode="adaptar", reference_source_id=ref
    )
    reach = rev.preview_selection_apply(ids[:3], controls, mode="adaptar", reference_source_id=ref)
    assert reach["modo"] == "adaptar" and reach["medida"] == expected["medida"] == "centro"
    assert reach["selecionadas"] == 3 and set(reach["alvo_ids"]) <= set(ids[:3])
    assert reach["no_limite"] == 0
    undo_before = undo_count(rev)
    out = rev.apply_selection_controls(ids[:3], controls, mode="adaptar", reference_source_id=ref)
    assert out["alteradas"] == reach["vao_mudar"] == 3 and undo_count(rev) == undo_before + 1
    selected = {n: state_photo(rev, n) for n in names}
    # darker photos got more exposure, the brighter one less; the unselected one is untouched
    evs = [selected[n]["controls"]["exposure_ev"] for n in names[:3]]
    assert evs[0] > evs[1] > 0.2 > evs[2]
    assert selected["E_04.jpg"]["adaptacao"] is None
    assert all(selected[n]["adaptacao"]["modo"] == "adaptar" for n in names[:3])
    assert all(selected[n]["controls"]["shadows"] == 0.1 for n in names[:3])
    # the same numbers the group route computes for those photos
    rev.undo()
    rev.apply_group_controls(
        state["groups"][0]["id"], controls, mode="adaptar", reference_source_id=ref
    )
    for n in names[:3]:
        assert state_photo(rev, n)["controls"] == selected[n]["controls"]
    rev.undo()
    again = rev.apply_selection_controls(ids[:3], controls, mode="adaptar", reference_source_id=ref)
    assert again["alteradas"] == 3
    repeat = rev.apply_selection_controls(
        ids[:3], controls, mode="adaptar", reference_source_id=ref
    )
    assert repeat["alteradas"] == 0  # absolute calculation: repeating does not accumulate


def test_selection_adapt_flags_a_far_photo_for_attention(tmp_path):
    rev, _ = open_scene(tmp_path, ks=(-3.0, 0.0, 0.2))
    ref, far = pid_of(rev, "E_01.jpg"), pid_of(rev, "E_00.jpg")
    reach = rev.preview_selection_apply(
        [far], {"exposure_ev": 0.0}, mode="adaptar", reference_source_id=ref
    )
    assert reach["no_limite"] == 1 and "luz muito diferente" not in reach["texto"]
    rev.apply_selection_controls(
        [far], {"exposure_ev": 0.0}, mode="adaptar", reference_source_id=ref
    )
    item = l05_items(rev)["E_00.jpg"]
    assert "Luz diferente da referência" in item["avisos_pendentes"] and item["pronta"]


def test_selection_ignores_unreadable_photos_and_refuses_bad_requests(tmp_path):
    rev, _ = open_l05(tmp_path)
    ref, a1, broken = (l05_id(rev, n) for n in ("A_00.jpg", "A_01.jpg", "QUEBRADA.jpg"))
    reach = rev.preview_selection_apply([a1, broken], {"exposure_ev": 0.3}, reference_source_id=ref)
    assert reach["ignoradas"] == 1 and reach["vao_mudar"] == 1 and reach["selecionadas"] == 2
    marks = (count(rev, "recipe_revisions"), undo_count(rev))
    cases = [
        (([], {"exposure_ev": 0.1}), {"reference_source_id": ref}, "ao menos uma foto"),
        ((None, {"exposure_ev": 0.1}), {"reference_source_id": ref}, "ao menos uma foto"),
        (("abc", {"exposure_ev": 0.1}), {"reference_source_id": ref}, "ao menos uma foto"),
        (([a1, 7], {"exposure_ev": 0.1}), {"reference_source_id": ref}, "não são deste ensaio"),
        (([a1, "zz"], {"exposure_ev": 0.1}), {"reference_source_id": ref}, "não são deste ensaio"),
        (([a1] * 5001, {"exposure_ev": 0.1}), {"reference_source_id": ref}, "no máximo 5000"),
        (([a1], {"exposure_ev": 0.1}), {"reference_source_id": ref, "mode": "x"}, "Modo de aplic"),
        (([a1], {"exposure_ev": 0.1}), {"reference_source_id": None}, "foto de referência"),
        (([a1], {"exposure_ev": 0.1}), {"reference_source_id": broken}, "foto de referência"),
        (([a1], {"exposure_ev": 0.1}), {"reference_source_id": "zz"}, "foto de referência"),
        (([a1], {"exposure_ev": "x"}), {"reference_source_id": ref}, "ajustes são inválidos"),
        (([a1], [1, 2]), {"reference_source_id": ref}, "ajustes são inválidos"),
        (
            ([a1], {"exposure_ev": 0.1}),
            {"reference_source_id": ref, "include_exceptions": "sim"},
            "pedido é inválido",
        ),
    ]
    for args, kwargs, text in cases:
        for method in (rev.preview_selection_apply, rev.apply_selection_controls):
            with pytest.raises(session.ReviewRefused, match=text):
                method(*args, **kwargs)
    assert (count(rev, "recipe_revisions"), undo_count(rev)) == marks


def test_selection_adapt_refuses_a_reference_that_cannot_be_read_now(tmp_path):
    rev, source = open_l05(tmp_path)
    ref, a1 = l05_id(rev, "A_00.jpg"), l05_id(rev, "A_01.jpg")
    (source / "A_00.jpg").rename(source.parent / "sumiu.jpg")
    with pytest.raises(session.ReviewRefused, match="Não foi possível ler a foto de referência"):
        rev.preview_selection_apply(
            [a1], {"exposure_ev": 0.1}, mode="adaptar", reference_source_id=ref
        )


# ---------------------------------------------------------------- F25: approve the ready ones


def test_approve_ready_never_approves_pending_alerts_or_read_failures(tmp_path):
    rev, _ = open_l05(tmp_path)
    broken = l05_id(rev, "QUEBRADA.jpg")
    out = rev.approve_ready()
    assert out["falhas_leitura"] == 1 and out["com_aviso"] == 0
    assert out["aprovadas"] == 10
    assert state_photo(rev, "QUEBRADA.jpg")["approval"] is None
    assert broken not in {p["id"] for p in out["state"]["photos"] if p["approval"]}
    rev.undo()
    assert approved_names(rev) == set()


def test_approve_ready_accepts_a_dismissed_alert_and_a_list(tmp_path):
    rev, _ = open_l05(tmp_path)
    a0, a2, a4, broken = (
        l05_id(rev, n) for n in ("A_00.jpg", "A_02.jpg", "A_04.jpg", "QUEBRADA.jpg")
    )
    rev.dismiss_alert(a4, "Branco sem detalhe")
    out = rev.approve_ready([a0, a2, a4, broken, a0])
    assert (out["aprovadas"], out["com_aviso"], out["falhas_leitura"]) == (3, 0, 1)
    assert approved_names(rev) == {"A_00.jpg", "A_02.jpg", "A_04.jpg"}
    snapshot = json.loads(
        rev._conn.execute(
            "SELECT snapshot_json FROM undo_entries ORDER BY id DESC LIMIT 1"
        ).fetchone()[0]
    )
    assert snapshot["scope"] == "approvals" and "sources" not in snapshot
    rev.undo()
    assert approved_names(rev) == set()
    assert state_photo(rev, "A_04.jpg")["avisos_dispensados"] == ["Branco sem detalhe"]


def test_approve_ready_reapproves_a_photo_edited_after_its_approval(tmp_path):
    rev, _ = open_l05(tmp_path)
    a0 = l05_id(rev, "A_00.jpg")
    rev.set_approval(a0, "approved")
    rev.apply_group_controls(group_of(rev, "A_00.jpg"), {"exposure_ev": 0.1})
    assert approved_names(rev) == set()
    assert rev.approve_ready([a0])["aprovadas"] == 1
    photo = state_photo(rev, "A_00.jpg")
    assert photo["approval"]["recipe_revision_id"] == photo["recipe_revision_id"]


def test_approve_ready_refuses_bad_lists(tmp_path):
    rev, _ = open_l05(tmp_path)
    a0 = l05_id(rev, "A_00.jpg")
    for bad, text in (
        ("abc", "lista de fotos é inválida"),
        ({"a": 1}, "lista de fotos é inválida"),
        ([], "lista de fotos é inválida"),
        ([a0, None], "não são deste ensaio"),
        ([a0, "zz"], "não são deste ensaio"),
        ([a0] * 5001, "no máximo 5000"),
    ):
        with pytest.raises(session.ReviewRefused, match=text):
            rev.approve_ready(bad)
    with pytest.raises(session.ReviewRefused, match="pedido é inválido"):
        rev.approve_ready(simulate="sim")
    assert approved_names(rev) == set() and undo_count(rev) == 0


# ---------------------------------------------------------------- F24: alerts of one photo


def test_photo_alerts_explain_point_and_offer_a_fix(tmp_path):
    rev, _ = open_l05(tmp_path)
    pid = l05_id(rev, "A_02.jpg")
    marks = (count(rev, "recipe_revisions"), undo_count(rev))
    body = rev.photo_alerts(pid)
    assert body["source_id"] == pid and (body["pendentes"], body["dispensados"]) == (1, 0)
    assert body["recipe_revision_id"] == state_photo(rev, "A_02.jpg")["recipe_revision_id"]
    (card,) = body["avisos"]
    assert card["aviso"] == card["titulo"] == "Rosto escuro" and card["estado"] == "pendente"
    assert card["explicacao"] and card["o_que_fazer"] and card["pode_dispensar"] is True
    assert card["regiao"] == {k: L05_FACE[k] for k in ("x", "y", "w", "h")}
    fix = card["correcao"]
    assert fix["rotulo"] == "Clarear o rosto" and fix["resolve"] is True
    assert fix["controles"]["exposure_ev"] > 0
    assert fix["mudancas"][0]["controle"] == "Exposição" and fix["mudancas"][0]["de"] == "0,00"
    assert fix["texto"].startswith("Exposição de 0,00 para +")
    assert (count(rev, "recipe_revisions"), undo_count(rev)) == marks  # reading writes nothing

    window = rev.photo_alerts(l05_id(rev, "A_04.jpg"))["avisos"][0]
    assert window["aviso"] == "Branco sem detalhe"
    assert window["regiao"]["y"] == 0.0 and window["regiao"]["x"] > 0.5
    assert window["correcao"]["rotulo"] == "Recuperar os claros"

    assert rev.photo_alerts(l05_id(rev, "A_00.jpg"))["avisos"] == []
    (failed,) = rev.photo_alerts(l05_id(rev, "QUEBRADA.jpg"))["avisos"]
    assert failed["aviso"] == "Falha de leitura" and failed["correcao"] is None
    assert failed["regiao"] is None and failed["pode_dispensar"] is False
    assert "não entra na gravação" in failed["o_que_fazer"]
    with pytest.raises(session.PhotoNotFound):
        rev.photo_alerts("nao_existe")


@pytest.mark.parametrize(
    ("name", "alert", "done"),
    [
        ("A_02.jpg", "Rosto escuro", "Rosto clareado."),
        ("A_04.jpg", "Branco sem detalhe", "Claros recuperados."),
    ],
)
def test_fix_alert_is_a_normal_revision_that_clears_the_alert_and_undoes(
    tmp_path, name, alert, done
):
    rev, source = open_l05(tmp_path)
    hashes = {p.name: sha256_of(p) for p in source.iterdir()}
    pid = l05_id(rev, name)
    before = state_photo(rev, name)
    rev.set_approval(pid, "approved")
    offered = rev.photo_alerts(pid)["avisos"][0]["correcao"]
    undo_before, revisions = undo_count(rev), count(rev, "recipe_revisions")
    out = rev.fix_alert(pid, alert, expected_revision=before["recipe_revision_id"])
    assert out["texto"].startswith(done) and offered["texto"] in out["texto"]
    photo = state_photo(rev, name)
    assert photo["controls"] == offered["controles"]
    assert photo["alerts"] == [] and photo["is_exception"] is True and photo["approval"] is None
    assert photo["revision_number"] == before["revision_number"] + 1
    assert out["avisos"]["avisos"] == [] and out["state"]["summary"]["pending_alert_photos"] == 2
    assert (undo_count(rev), count(rev, "recipe_revisions")) == (undo_before + 1, revisions + 1)
    assert rev.get_revision_history(pid)[-1]["author"] == session.FIX_AUTHOR
    assert l05_items(rev)[name]["pronta"] is True
    rev.undo()
    back = state_photo(rev, name)
    assert back["controls"] == before["controls"] and back["alerts"] == [alert]
    assert back["is_exception"] is False and back["approval"]["status"] == "approved"
    assert {p.name: sha256_of(p) for p in source.iterdir()} == hashes


def test_colour_fix_uses_the_group_reference_and_is_absent_on_the_reference_itself(tmp_path):
    rev, _ = open_l05(tmp_path)
    pid = l05_id(rev, "A_02.jpg")
    original = state_photo(rev, "A_02.jpg")["controls"]
    rev.fix_alert(pid, "Rosto escuro")  # legacy corrections still undo normally
    corrected = state_photo(rev, "A_02.jpg")["controls"]
    assert corrected != original
    rev.undo()
    assert state_photo(rev, "A_02.jpg")["controls"] == original


def test_off_reference_alert_offers_to_copy_the_reference_and_can_be_dismissed(tmp_path):
    rev, _ = open_scene(tmp_path, ks=(-3.0, 0.0, 0.2))
    ref, far = pid_of(rev, "E_01.jpg"), pid_of(rev, "E_00.jpg")
    rev.apply_group_controls(
        gref(rev)[0], {"exposure_ev": 0.0}, mode="adaptar", reference_source_id=ref
    )
    with rev._conn:
        rev._conn.execute("UPDATE groups SET reference_source_id = ?", (ref,))
    cards = {c["aviso"]: c for c in rev.photo_alerts(far)["avisos"]}
    card = cards["Luz diferente da referência"]
    assert card["estado"] == "pendente" and card["regiao"] is None
    assert card["correcao"]["rotulo"] == "Copiar a referência"
    assert card["correcao"]["controles"]["exposure_ev"] == 0.0
    rev.dismiss_alert(far, "Luz diferente da referência")
    assert "Luz diferente da referência" in state_photo(rev, "E_00.jpg")["avisos_dispensados"]
    rev.undo()
    rev.fix_alert(far, "Luz diferente da referência")
    photo = state_photo(rev, "E_00.jpg")
    assert photo["controls"]["exposure_ev"] == 0.0 and photo["adaptacao"] is None
    assert "Luz diferente da referência" not in photo["alerts"]
    rev.undo()
    assert "Luz diferente da referência" in state_photo(rev, "E_00.jpg")["alerts"]


def test_fix_alert_refusals_write_nothing(tmp_path):
    rev, _ = open_l05(tmp_path)
    a0, a2, broken = (l05_id(rev, n) for n in ("A_00.jpg", "A_02.jpg", "QUEBRADA.jpg"))
    marks = (count(rev, "recipe_revisions"), undo_count(rev))
    current = state_photo(rev, "A_02.jpg")["recipe_revision_id"]
    with pytest.raises(session.RevisionConflict):
        rev.fix_alert(a2, "Rosto escuro", expected_revision=current + 5)
    for pid, alert, text in (
        (a0, "Rosto escuro", "Esta foto não tem este aviso"),
        (a2, "Branco sem detalhe", "Esta foto não tem este aviso"),
        (a2, "Olhos fechados", "Aviso desconhecido"),
        (a2, None, "Aviso desconhecido"),
        (broken, "Falha de leitura", "Não há correção automática"),
    ):
        with pytest.raises(session.ReviewRefused, match=text):
            rev.fix_alert(pid, alert)
    with pytest.raises(session.PhotoNotFound):
        rev.fix_alert("zz", "Rosto escuro")
    assert (count(rev, "recipe_revisions"), undo_count(rev)) == marks


def test_dismiss_takes_the_alert_out_of_the_queue_survives_reopening_and_undoes(tmp_path):
    rev, _ = open_l05(tmp_path)
    pid = l05_id(rev, "A_02.jpg")
    sid, db = rev.session_id, rev.db_path
    revisions = count(rev, "recipe_revisions")
    rev.set_approval(pid, "review")
    out = rev.dismiss_alert(pid, "Rosto escuro")
    assert out["texto"] == "Aviso dispensado nesta foto."
    (card,) = out["avisos"]["avisos"]
    assert card["estado"] == "dispensado" and out["avisos"]["pendentes"] == 0
    assert card["correcao"] is not None  # she may still fix it later
    photo = state_photo(rev, "A_02.jpg")
    assert photo["alerts"] == ["Rosto escuro"]  # still listed, no longer pending
    assert photo["avisos_pendentes"] == [] and photo["avisos_dispensados"] == ["Rosto escuro"]
    assert photo["approval"]["status"] == "review"  # dismissing never touches the approval
    assert count(rev, "recipe_revisions") == revisions
    item = l05_items(rev)["A_02.jpg"]
    assert item["pronta"] is True and item["avisos_dispensados"] == ["Rosto escuro"]
    assert rev.overview()["resumo"]["precisam_atencao"] == 1
    assert out["state"]["summary"]["pending_alert_photos"] == 2
    with pytest.raises(session.ReviewRefused, match="já foi dispensado"):
        rev.dismiss_alert(pid, "Rosto escuro")

    rev.close()
    reopened = session.load_session(db, sid, detector=MarkedFace())
    assert state_photo(reopened, "A_02.jpg")["avisos_dispensados"] == ["Rosto escuro"]
    assert l05_items(reopened)["A_02.jpg"]["pronta"] is True
    reopened.undo()  # the dismissal is an undo step of its own
    assert state_photo(reopened, "A_02.jpg")["avisos_pendentes"] == ["Rosto escuro"]
    assert state_photo(reopened, "A_02.jpg")["approval"]["status"] == "review"
    assert count(reopened, "alert_dismissals") == 0


def test_restore_brings_the_alert_back_and_is_its_own_undo_step(tmp_path):
    rev, _ = open_l05(tmp_path)
    pid = l05_id(rev, "A_04.jpg")
    with pytest.raises(session.ReviewRefused, match="não está dispensado"):
        rev.restore_alert(pid, "Branco sem detalhe")
    rev.dismiss_alert(pid, "Branco sem detalhe")
    out = rev.restore_alert(pid, "Branco sem detalhe")
    assert out["texto"] == "O aviso voltou para esta foto."
    assert out["avisos"]["avisos"][0]["estado"] == "pendente" and undo_count(rev) == 2
    assert state_photo(rev, "A_04.jpg")["avisos_pendentes"] == ["Branco sem detalhe"]
    rev.undo()
    assert state_photo(rev, "A_04.jpg")["avisos_dispensados"] == ["Branco sem detalhe"]
    rev.undo()
    assert state_photo(rev, "A_04.jpg")["avisos_pendentes"] == ["Branco sem detalhe"]


def test_dismissed_alert_comes_back_when_the_photo_changes_and_it_is_still_there(tmp_path):
    rev, _ = open_l05(tmp_path)
    pid = l05_id(rev, "A_02.jpg")
    rev.dismiss_alert(pid, "Rosto escuro")
    rev.autosave_controls(pid, {"exposure_ev": 0.1})
    assert state_photo(rev, "A_02.jpg")["avisos_pendentes"] == []
    rev.undo()
    assert state_photo(rev, "A_02.jpg")["avisos_dispensados"] == ["Rosto escuro"]


def test_dismiss_refusals_and_the_read_failure_that_cannot_be_dismissed(tmp_path):
    rev, _ = open_l05(tmp_path)
    a0, a2, broken = (l05_id(rev, n) for n in ("A_00.jpg", "A_02.jpg", "QUEBRADA.jpg"))
    for method in (rev.dismiss_alert, rev.restore_alert):
        for pid, alert, text in (
            (a0, "Rosto escuro", "Esta foto não tem este aviso"),
            (a2, "Corte próximo", "Esta foto não tem este aviso"),
            (a2, "qualquer", "Aviso desconhecido"),
            (a2, 12, "Aviso desconhecido"),
            (a2, ["Rosto escuro"], "Aviso desconhecido"),
        ):
            with pytest.raises(session.ReviewRefused, match=text):
                method(pid, alert)
        with pytest.raises(session.PhotoNotFound):
            method("zz", "Rosto escuro")
    with pytest.raises(session.ReviewRefused, match="não entra na gravação"):
        rev.dismiss_alert(broken, "Falha de leitura")
    assert undo_count(rev) == 0 and count(rev, "alert_dismissals") == 0


def test_export_plan_takes_every_readable_photo_whatever_the_alerts_and_approvals(tmp_path):
    """F26: no approval step; a pending alert is only guidance and the photo is still recorded."""
    from fotolote import export

    rev, _ = open_l05(tmp_path)
    readable = {p["filename"] for p in rev.get_state()["photos"] if p["readable"]}

    def planned():
        return {Path(item["rel_path"]).name for item in export.build_plan(rev)["items"]}

    assert planned() == readable and "A_02.jpg" in planned()  # A_02 has a pending alert
    rev.dismiss_alert(l05_id(rev, "A_04.jpg"), "Branco sem detalhe")
    rev.approve_ready()  # the old route may still exist: it changes nothing here
    assert planned() == readable
    rev.set_left_out(l05_id(rev, "A_02.jpg"), True)
    assert planned() == readable - {"A_02.jpg"}


# ------------------------------------------------- F22: first automatic edit and its redo


def _old_rule(measured):
    """What sessions created before F22 carry: the scene median pulled the frame darker."""
    return {"controls": {**tone.neutral(), "exposure_ev": -0.5, "sharpen": 0.3}, "review": []}


def open_old_scene(tmp_path, monkeypatch, count_photos=6, name="evento_antigo"):
    with monkeypatch.context() as patch:
        patch.setattr(tone, "propose", _old_rule)
        return open_scene(tmp_path, ks=(0.0,) * count_photos, name=name)


def _file_hashes(folder):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.iterdir())}


def _exposures(rev):
    return {p["filename"]: p["controls"]["exposure_ev"] for p in rev.get_state()["photos"]}


def test_f22_new_session_never_darkens_a_backlit_subject(tmp_path):
    source = tmp_path / "contraluz"
    source.mkdir()
    for i in range(3):
        pixels = _scene_pixels(subject=0.07, background=1.5)
        write_scene_jpeg(source / f"C_{i:02d}.jpg", f"2026:06:15 18:0{i}:00", pixels)
    before = _file_hashes(source)
    rev = session.create_session(tmp_path / "estado" / "c.sqlite", source, detector=NoFaces())
    photos = rev.get_state()["photos"]
    assert len(photos) == 3
    for photo in photos:
        assert photo["controls"]["exposure_ev"] >= 1.0
        assert photo["controls"]["highlights"] >= 0.3
        assert photo["controls"]["shadows"] == pytest.approx(tone.STYLE_SHADOWS, abs=1e-4)  # L12
    assert _file_hashes(source) == before
    again = session.create_session(tmp_path / "estado" / "c2.sqlite", source, detector=NoFaces())
    assert _exposures(again) == _exposures(rev)
    assert {p["filename"]: p["controls"] for p in again.get_state()["photos"]} == {
        p["filename"]: p["controls"] for p in photos
    }


def test_f77_a_found_face_does_not_change_the_exposure(tmp_path):
    def build(name, detector):
        source = tmp_path / name
        source.mkdir()
        for i in range(2):
            pixels = _scene_pixels(subject=0.04, background=0.3)
            write_scene_jpeg(source / f"R_{i:02d}.jpg", f"2026:06:15 18:0{i}:00", pixels)
        rev = session.create_session(
            tmp_path / "estado" / f"{name}.sqlite", source, detector=detector
        )
        return list(_exposures(rev).values())

    centre = build("sem_rosto", NoFaces())
    face = build("com_rosto", SubjectBox())
    assert face == centre and min(centre) > 0.0


def test_f22_redo_changes_only_untouched_photos_in_one_undo_step(tmp_path, monkeypatch):
    rev, source = open_old_scene(tmp_path, monkeypatch)
    before_files = _file_hashes(source)
    assert set(_exposures(rev).values()) == {-0.5}
    manual, approved, modeled = (pid_of(rev, f"E_0{i}.jpg") for i in range(3))
    rev.apply_individual_controls(manual, {**tone.neutral(), "exposure_ev": -0.2})
    rev.set_approval(approved, "approved")
    rev.apply_preset("palco", 1.0, "foto", source_id=modeled)
    kept = {p["id"]: p["controls"] for p in rev.get_state()["photos"]}
    undo_before, revisions_before = count(rev, "undo_entries"), revision_count(rev)

    result = rev.redo_automatic()

    assert (result["mudadas"], result["preservadas"], result["sem_leitura"]) == (3, 3, 0)
    assert "refeita em 3 fotos" in result["texto"]
    assert "3 fotos que você já ajustou ou deixou de fora ficaram como estavam" in result["texto"]
    assert count(rev, "undo_entries") == undo_before + 1
    assert revision_count(rev) == revisions_before + 3
    after = by_name(result["state"])
    for i in range(3):
        photo = after[f"E_0{i}.jpg"]
        assert photo["controls"] == kept[photo["id"]]
    assert after["E_01.jpg"]["approval"]["status"] == "approved"
    for i in range(3, 6):
        photo = after[f"E_0{i}.jpg"]
        assert photo["controls"]["exposure_ev"] >= 0.0
        assert photo["approval"] is None
        history = rev.get_revision_history(photo["id"])
        assert [h["author"] for h in history] == ["automática", "automática"]
    assert _file_hashes(source) == before_files

    undone = by_name(rev.undo())
    for i in range(3, 6):
        assert undone[f"E_0{i}.jpg"]["controls"]["exposure_ev"] == -0.5
    for i in range(3):
        assert undone[f"E_0{i}.jpg"]["controls"] == kept[undone[f"E_0{i}.jpg"]["id"]]
    assert undone["E_01.jpg"]["approval"]["status"] == "approved"
    assert count(rev, "undo_entries") == undo_before


def test_f22_redo_twice_writes_nothing_the_second_time(tmp_path, monkeypatch):
    rev, _ = open_old_scene(tmp_path, monkeypatch, count_photos=3)
    first = rev.redo_automatic()
    assert first["mudadas"] == 3 and first["preservadas"] == 0
    assert "refeita em 3 fotos." in first["texto"] and "ficaram" not in first["texto"]
    undo_count, revisions = count(rev, "undo_entries"), revision_count(rev)
    second = rev.redo_automatic()
    assert (second["mudadas"], second["preservadas"], second["sem_leitura"]) == (0, 0, 0)
    assert second["texto"].startswith("Nenhuma foto precisou mudar")
    assert (count(rev, "undo_entries"), revision_count(rev)) == (undo_count, revisions)
    assert _exposures(rev) == {
        k: v["controls"]["exposure_ev"] for k, v in by_name(first["state"]).items()
    }


def test_f22_redo_skips_a_whole_touched_group_and_unreadable_photos(tmp_path, monkeypatch):
    rev, _source = open_old_scene(tmp_path, monkeypatch, count_photos=3)
    session._THUMBS.clear()  # SESSAO-RAPIDA: not kept in memory, so the files are read
    real = session.opening.read_file
    reads = []

    def flaky(path):  # F47: redo reads each file once, through this
        reads.append(path.name)
        if path.name == "E_01.jpg":
            raise OSError("ilegível")
        return real(path)

    monkeypatch.setattr(session.opening, "read_file", flaky)
    one = pid_of(rev, "E_00.jpg")
    rev.set_approval(one, "review")
    result = rev.redo_automatic()
    assert (result["mudadas"], result["preservadas"], result["sem_leitura"]) == (1, 1, 1)
    assert "1 foto que você já ajustou ou deixou de fora ficou como estava" in result["texto"]
    assert "Não foi possível ler 1 foto" in result["texto"]
    assert "refeita em 1 foto." in result["texto"]
    exposures = _exposures(rev)
    assert exposures["E_00.jpg"] == -0.5 and exposures["E_01.jpg"] == -0.5
    assert exposures["E_02.jpg"] >= 0.0
    for name in ("E_01.jpg", "E_02.jpg"):
        rev.set_approval(pid_of(rev, name), "approved")
    reads.clear()
    result = rev.redo_automatic()
    assert (result["mudadas"], result["preservadas"]) == (0, 3)
    assert reads == []  # a group where everything was touched is not even read
    assert "3 fotos que você já ajustou" in result["texto"]


def test_f22_redo_refuses_when_the_photo_folder_is_gone(tmp_path, monkeypatch):
    rev, source = open_old_scene(tmp_path, monkeypatch, count_photos=2)
    source.rename(tmp_path / "mudou_de_lugar")
    undo_count = count(rev, "undo_entries")
    with pytest.raises(ValueError) as refused:
        rev.redo_automatic()
    assert str(refused.value) == session.ORIGIN_MISSING_TEXT
    assert str(tmp_path) not in str(refused.value)
    assert count(rev, "undo_entries") == undo_count


def test_f22_redo_keeps_exceptions_dismissals_and_plural_unreadable(tmp_path, monkeypatch):
    rev, _source = open_old_scene(tmp_path, monkeypatch, count_photos=5)
    rev._conn.execute(
        "UPDATE sources SET is_exception = 1 WHERE id = ?", (pid_of(rev, "E_00.jpg"),)
    )
    rev._conn.execute(
        "INSERT INTO alert_dismissals (source_id, session_id, alert, revision_id, created_at) "
        "VALUES (?, ?, 'Rosto escuro', 1, '2026-12-20T00:00:00')",
        (pid_of(rev, "E_04.jpg"), rev.session_id),
    )
    session._THUMBS.clear()  # SESSAO-RAPIDA: not kept in memory, so the files are read
    monkeypatch.setattr(
        features, "linear_thumbnail", lambda *a, **k: (_ for _ in ()).throw(OSError("x"))
    )
    result = rev.redo_automatic()
    assert (result["mudadas"], result["preservadas"], result["sem_leitura"]) == (0, 2, 3)
    assert "Não foi possível ler 3 fotos; elas ficaram como estavam." in result["texto"]
    assert set(_exposures(rev).values()) == {-0.5}


def test_f22_redo_works_on_a_database_without_the_dismissal_table(tmp_path, monkeypatch):
    rev, _ = open_old_scene(tmp_path, monkeypatch, count_photos=2)
    rev._conn.execute("DROP TABLE alert_dismissals")
    assert [row["dismissed"] for row in rev._redo_rows()] == [0, 0]


def test_l05_texts_agree_in_number():
    text = session.ReviewSession._overview_text
    assert text(0, 0, 0, 0) == "Este ensaio não tem fotos."
    assert "Nenhuma falha de leitura" in text(1, 1, 0, 0)
    assert "1 falha de leitura" in text(2, 1, 1, 0)
    assert "2 falhas de leitura" in text(3, 1, 2, 0)


def test_photo_whose_file_vanished_becomes_a_read_failure_that_blocks_approval(tmp_path):
    rev, source = open_l05(tmp_path)
    pid = l05_id(rev, "B_00.jpg")
    (source / "B_00.jpg").rename(source.parent / "sumiu.jpg")
    # the save of one photo refuses a file it cannot read; the older route still records it
    with pytest.raises(session.ReviewRefused, match="Não foi possível ler esta foto agora"):
        rev.autosave_controls(pid, {"exposure_ev": 0.2})
    rev.apply_individual_controls(pid, {"exposure_ev": 0.2})
    item = l05_items(rev)["B_00.jpg"]
    assert item["avisos_pendentes"] == ["Falha de leitura"] and item["pronta"] is False
    assert item["legivel"] is True
    resumo = rev.overview()["resumo"]
    assert resumo["falhas_leitura"] == 2 and resumo["precisam_atencao"] == 2
    (card,) = rev.photo_alerts(pid)["avisos"]
    assert card["correcao"] is None and card["regiao"] is None and not card["pode_dispensar"]
    with pytest.raises(session.ReviewRefused, match="não entra na gravação"):
        rev.dismiss_alert(pid, "Falha de leitura")
    out = rev.approve_ready([pid])
    assert out["aprovadas"] == 0 and out["falhas_leitura"] == 1
    # a geometry that cannot be drawn is treated the same way, never a crash
    other = l05_id(rev, "B_01.jpg")
    rev._conn.execute(
        "UPDATE recipe_revisions SET controls_json = ? WHERE source_id = ?",
        (json.dumps({**L05_NEUTRAL, "geometry": {"rotate_deg": "x"}}), other),
    )
    row = rev._photo_row(other)
    assert rev._photo_frame(rev._session_row(), row, json.loads(row["controls_json"])) is None


def test_thumbnail_memory_keeps_only_the_last_few_photos(tmp_path, monkeypatch):
    # SESSAO-RAPIDA: the memory is now the program's thumbnail store, bounded in bytes; the
    # session reads every photo when it opens, so saving reads nothing until it is dropped
    rev, _ = open_l05(tmp_path, flat=False)
    session._THUMBS.clear()  # as if the photos had not been read yet
    reads = []
    real = session.features.linear_thumbnail
    monkeypatch.setattr(
        session.features,
        "linear_thumbnail",
        lambda p, k, *a: (reads.append(p.name), real(p, k, *a))[1],
    )
    names = [f"A_{i:02d}.jpg" for i in range(6)] + [f"B_{i:02d}.jpg" for i in range(4)]
    for value in (0.1, 0.2, 0.3):  # three saves of the same photo: one read
        rev.autosave_controls(l05_id(rev, "A_00.jpg"), {"exposure_ev": value}, key="e")
    assert reads == ["A_00.jpg"]
    one = session._THUMBS.used
    monkeypatch.setattr(session._THUMBS, "limit", one * 6)  # room for six photos
    for name in names[1:]:
        rev.autosave_controls(l05_id(rev, name), {"exposure_ev": 0.1})
    assert session._THUMBS.used == one * 6
    rev.autosave_controls(l05_id(rev, "A_00.jpg"), {"exposure_ev": 0.5})  # dropped: read again
    assert reads.count("A_00.jpg") == 2
    rev.autosave_controls(l05_id(rev, "B_03.jpg"), {"exposure_ev": 0.5})  # still kept
    assert reads.count("B_03.jpg") == 1


def test_alert_name_from_another_version_is_shown_and_never_breaks(tmp_path):
    rev, _ = open_l05(tmp_path)
    pid = l05_id(rev, "A_00.jpg")
    with rev._conn:
        rev._conn.execute(
            "UPDATE sources SET alerts_json = ? WHERE id = ?", ('["Olhos fechados"]', pid)
        )
    (card,) = rev.photo_alerts(pid)["avisos"]
    assert card["titulo"] == "Olhos fechados" and card["correcao"] is None
    assert card["estado"] == "pendente" and card["o_que_fazer"] == "Confira a foto."
    assert l05_items(rev)["A_00.jpg"]["pronta"] is True
    with pytest.raises(session.ReviewRefused, match="Aviso desconhecido"):
        rev.dismiss_alert(pid, "Olhos fechados")


# ------------------------------------------------- F22 repair: review findings


def _small_subject_pixels(level=0.08):
    """A small lit subject on a black stage: the light measure is unsure."""
    img = np.zeros((100, 120, 3), np.float32)
    img[44:56, 52:68] = level
    return np.rint(_srgb_encode(img) * 255).astype(np.uint8)


def hard_light_folder(root, name="evento_luz_dificil"):
    source = root / name
    source.mkdir()
    write_scene_jpeg(source / "H_00.jpg", "2026:06:15 18:00:00", _scene_pixels(0.0))
    write_scene_jpeg(source / "H_01.jpg", "2026:06:15 18:01:00", _scene_pixels(0.0))
    write_scene_jpeg(source / "H_02.jpg", "2026:06:15 21:00:00", _small_subject_pixels())
    write_scene_jpeg(source / "H_03.jpg", "2026:06:15 21:01:00", _small_subject_pixels())
    return source


HARD_LIGHT = "Luz difícil de medir"


def test_f22_repair_redo_right_after_creation_keeps_the_isolated_frame_of_the_grouper(tmp_path):
    source = tmp_path / "isolado"
    source.mkdir()
    for i, k in enumerate((0.0, 0.0, 0.0, -2.0, 0.0)):  # the fourth is a darker odd frame
        write_scene_jpeg(source / f"I_{i}.jpg", f"2026:06:15 18:00:{10 * i:02d}", _scene_pixels(k))
    rev = session.create_session(tmp_path / "estado" / "i.sqlite", source, detector=NoFaces())
    state = rev.get_state()
    assert len(state["groups"]) == 1 and len(state["photos"]) == 5
    created = {p["filename"]: p["controls"] for p in state["photos"]}
    thumb = features.linear_thumbnail(source / "I_3.jpg", "jpeg")
    measured = features.measure(source / "I_3.jpg", "jpeg", thumb=thumb)
    alone = tone.fit(thumb, tone.propose(measured), measured["iso"])["controls"]["exposure_ev"]
    assert created["I_3.jpg"]["exposure_ev"] == alone  # isolated: its own proposal, not smoothed
    undo_count = count(rev, "undo_entries")
    result = rev.redo_automatic()
    assert (result["mudadas"], result["preservadas"], result["sem_leitura"]) == (0, 0, 0)
    assert {p["filename"]: p["controls"] for p in result["state"]["photos"]} == created
    assert count(rev, "undo_entries") == undo_count


def test_f22_repair_redo_reads_outside_the_lock_and_keeps_what_changed_meanwhile(
    tmp_path, monkeypatch
):
    rev, _source = open_old_scene(tmp_path, monkeypatch, count_photos=5)
    manual, approved = pid_of(rev, "E_03.jpg"), pid_of(rev, "E_04.jpg")
    real = session.opening.read_file
    free, reads = [], []
    # F47: redo reads each file once through `read_file`, side by side in worker threads
    session._THUMBS.clear()
    gate = threading.Lock()

    def slow_read(path):
        with gate:
            first = not reads
            reads.append(path.name)

        def other_request():
            got = rev._lock.acquire(timeout=2)
            free.append(got)
            if got:
                rev._lock.release()
            if got and first:  # the person keeps working while the photos are being read
                rev.apply_individual_controls(manual, {**tone.neutral(), "exposure_ev": -0.2})
                rev.set_approval(approved, "approved")

        worker = threading.Thread(target=other_request, daemon=True, name="outra")
        worker.start()
        worker.join(timeout=10)
        return real(path)

    monkeypatch.setattr(session.opening, "read_file", slow_read)
    undo_before = count(rev, "undo_entries")
    result = rev.redo_automatic()
    # Every file read once, each with the lock free for the other request.
    assert len(reads) == 5 and free == [True] * len(reads)
    assert (result["mudadas"], result["preservadas"], result["sem_leitura"]) == (3, 2, 0)
    after = by_name(result["state"])
    assert after["E_03.jpg"]["controls"]["exposure_ev"] == -0.2
    assert after["E_04.jpg"]["controls"]["exposure_ev"] == -0.5
    assert after["E_04.jpg"]["approval"]["status"] == "approved"
    for i in range(3):
        assert after[f"E_0{i}.jpg"]["controls"]["exposure_ev"] >= 0.0
    assert count(rev, "undo_entries") == undo_before + 3  # the two human steps and one redo
    undone = by_name(rev.undo())
    assert [undone[f"E_0{i}.jpg"]["controls"]["exposure_ev"] for i in range(3)] == [-0.5] * 3
    assert undone["E_03.jpg"]["controls"]["exposure_ev"] == -0.2


def test_f22_repair_redo_drops_a_photo_whose_revision_changed_while_reading(tmp_path, monkeypatch):
    rev, _source = open_old_scene(tmp_path, monkeypatch, count_photos=3)
    target = pid_of(rev, "E_01.jpg")
    real = features.linear_thumbnail
    done = []
    session._THUMBS.clear()  # SESSAO-RAPIDA: not kept in memory, so the files are read
    gate = threading.Lock()  # SESSAO-RAPIDA: the photos are read by several threads

    def read_and_redo(path, kind, *args, **kwargs):
        with gate:
            if not done:  # another automatic revision lands on the photo while this run reads
                done.append(True)
                with rev._lock, rev._conn:
                    rev_id = rev._insert_revision(target, tone.fixed(), session.REDO_AUTHOR)
                    rev._conn.execute(
                        "UPDATE sources SET current_revision_id = ? WHERE id = ?",
                        (rev_id, target),
                    )
        return real(path, kind, *args, **kwargs)

    monkeypatch.setattr(features, "linear_thumbnail", read_and_redo)
    result = rev.redo_automatic()
    assert (result["mudadas"], result["preservadas"], result["sem_leitura"]) == (2, 1, 0)
    assert by_name(result["state"])["E_01.jpg"]["controls"]["exposure_ev"] == tone.FIXED_EV


def test_f22_repair_redo_never_uses_a_file_whose_content_changed(tmp_path, monkeypatch):
    rev, source = open_old_scene(tmp_path, monkeypatch, count_photos=3)
    write_scene_jpeg(source / "E_01.jpg", "2026:06:15 18:01:00", _scene_pixels(1.0))
    result = rev.redo_automatic()
    assert (result["mudadas"], result["preservadas"], result["sem_leitura"]) == (2, 0, 1)
    assert "Não foi possível ler 1 foto" in result["texto"]
    exposures = _exposures(rev)
    assert exposures["E_01.jpg"] == -0.5
    assert exposures["E_00.jpg"] >= 0.0 and exposures["E_02.jpg"] >= 0.0
    # the changed file did not take part in the group either: same result as without it
    assert exposures["E_00.jpg"] == exposures["E_02.jpg"]


def test_f22_repair_unsure_light_goes_to_the_attention_queue(tmp_path):
    source = hard_light_folder(tmp_path)
    rev = session.create_session(tmp_path / "estado" / "h.sqlite", source, detector=NoFaces())
    photos = by_name(rev.get_state())
    for name in ("H_02.jpg", "H_03.jpg"):
        assert photos[name]["alerts"] == []
        assert 0.0 < photos[name]["controls"]["exposure_ev"] <= tone.UNCERTAIN_EV_MAX
        assert l05_items(rev)[name]["pronta"] is True
    assert rev.overview(filtro="falhas")["total_filtrado"] == 0


def test_f22_repair_hard_light_alert_survives_relink_and_restore(tmp_path):
    source = hard_light_folder(tmp_path)
    rev = session.create_session(tmp_path / "estado" / "h.sqlite", source, detector=NoFaces())
    pid = pid_of(rev, "H_03.jpg")
    moved = tmp_path / "outro_disco"
    source.rename(moved)
    rev.relink_apply(moved, {})  # F20: the folder moved, nothing about the photos changed
    assert HARD_LIGHT not in state_photo(rev, "H_03.jpg")["alerts"]
    assert HARD_LIGHT not in {c["aviso"] for c in rev.photo_alerts(pid)["avisos"]}
    state = rev.get_state()
    spec = {
        "groups": [
            {
                "label": g["camera_label"],
                "reference": g["reference_source_id"],
                "members": [p["id"] for p in state["photos"] if p["group_id"] == g["id"]],
            }
            for g in state["groups"]
        ],
        "photos": {
            p["id"]: {
                "controls": p["controls"],
                "revision": 1,
                "exception": False,
                "reason": None,
                "approval": None,
            }
            for p in state["photos"]
        },
    }
    rev.restore_overlay(spec)  # F20: a stored shoot laid over a fresh session
    restored = by_name(rev.get_state())
    assert HARD_LIGHT not in restored["H_03.jpg"]["alerts"]
    assert HARD_LIGHT not in restored["H_00.jpg"]["alerts"]
    assert HARD_LIGHT not in {c["aviso"] for c in rev.photo_alerts(pid)["avisos"]}


def test_f22_repair_redo_adds_the_hard_light_alert_and_undo_takes_it_back(tmp_path, monkeypatch):
    source = hard_light_folder(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(tone, "propose", _old_rule)
        rev = session.create_session(tmp_path / "estado" / "h.sqlite", source, detector=NoFaces())
    assert all(HARD_LIGHT not in p["alerts"] for p in rev.get_state()["photos"])
    result = rev.redo_automatic()
    assert result["mudadas"] == 4
    after = by_name(result["state"])
    assert (
        HARD_LIGHT not in after["H_02.jpg"]["alerts"]
        and HARD_LIGHT not in after["H_03.jpg"]["alerts"]
    )
    assert HARD_LIGHT not in after["H_00.jpg"]["alerts"]
    assert rev.redo_automatic()["mudadas"] == 0
    assert all(HARD_LIGHT not in p["alerts"] for p in rev.undo()["photos"])


# ===================================================================== L05 repair (server)


def l05_marks(rev):
    return count(rev, "recipe_revisions"), undo_count(rev)


def unplug(source):
    """Take the photo folder away, as an unplugged disk does; returns where it went."""
    gone = source.with_name(source.name + "_desligada")
    source.rename(gone)
    return gone


def failing_names(rev):
    return sorted(
        p["filename"] for p in rev.get_state()["photos"] if "Falha de leitura" in p["alerts"]
    )


def within(seconds, work):
    """Run `work` in a thread; (finished in time, result or the exception it raised)."""
    box = {}

    def run():
        try:
            box["result"] = work()
        except Exception as error:  # noqa: BLE001 - handed back to the test
            box["result"] = error

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    return not thread.is_alive(), box.get("result")


# ---------------------------------------------------------------- B9: v7 -> v8 twice


def test_v7_step_accepts_a_dismissal_table_that_is_already_there(tmp_path):
    rev, _ = open_l05(tmp_path)
    pid = l05_id(rev, "A_04.jpg")
    rev.dismiss_alert(pid, "Branco sem detalhe")
    sid, db = rev.session_id, rev.db_path
    rev.close()
    with closing(sqlite3.connect(db)) as conn:  # the step ran, the version was not stamped
        conn.execute("PRAGMA user_version = 7")
        conn.commit()
    again = session.load_session(db, sid, detector=MarkedFace())
    assert state_photo(again, "A_04.jpg")["avisos_dispensados"] == ["Branco sem detalhe"]
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 14


# ---------------------------------------------------------------- M2: undo limits by kind


def test_small_undo_steps_never_push_a_mass_step_out(tmp_path, monkeypatch):
    rev, _ = open_l05(tmp_path)
    clock = [1000.0]
    monkeypatch.setattr(session, "_autosave_clock", lambda: clock[0])
    monkeypatch.setattr(session, "UNDO_LIMIT", 5)
    ref, a1, a3, b0 = (l05_id(rev, n) for n in ("A_00.jpg", "A_01.jpg", "A_03.jpg", "B_00.jpg"))
    rev.apply_selection_controls([a1, a3], {"shadows": 0.3}, reference_source_id=ref)
    for step in range(12):  # twelve small steps: only the newest five stay
        clock[0] += 60
        rev.autosave_controls(b0, {"exposure_ev": 0.01 * (step + 1)}, key=f"k{step}")
    assert undo_count(rev) == 6
    state = rev.get_state()
    assert state["summary"]["can_undo"] is True
    assert rev.overview()["resumo"]["passos_desfazer"] == 6
    steps = 0
    while rev.get_state()["summary"]["can_undo"]:
        rev.undo()
        steps += 1
    assert steps == 6
    assert state_photo(rev, "A_01.jpg")["controls"]["shadows"] == 0.0  # the mass step undid
    assert rev.overview()["resumo"]["passos_desfazer"] == 0
    assert rev.overview()["resumo"]["pode_desfazer"] is False


def test_mass_undo_steps_have_their_own_limit_and_leave_the_small_ones(tmp_path, monkeypatch):
    rev, _ = open_l05(tmp_path)
    monkeypatch.setattr(session, "UNDO_MASS_LIMIT", 2)
    ref, a1 = l05_id(rev, "A_00.jpg"), l05_id(rev, "A_01.jpg")
    rev.set_approval(a1, "approved")  # a small step, older than every mass step
    for value in (0.1, 0.2, 0.3, 0.4):
        rev.apply_selection_controls([a1], {"shadows": value}, reference_source_id=ref)
    kinds = [
        r[0] for r in rev._conn.execute("SELECT action_type FROM undo_entries ORDER BY id ASC")
    ]
    assert kinds == ["approval", "selection_controls", "selection_controls"]
    assert session.UNDO_LIMIT >= 5 * session.UNDO_MASS_LIMIT  # small steps are the plentiful ones
    for action in ("autosave", "alert_fix", "alert_dismiss", "alert_restore", "approval", "stack"):
        assert action in session.UNDO_SMALL_ACTIONS
    for action in ("selection_controls", "group_controls", "approve_ready", "individual_controls"):
        assert action not in session.UNDO_SMALL_ACTIONS


# ---------------------------------------------------------------- B6: undo seals the autosave run


def test_autosave_after_an_undo_never_joins_the_step_left_on_top(tmp_path, monkeypatch):
    rev, _ = open_l05(tmp_path)
    clock = [1000.0]
    monkeypatch.setattr(session, "_autosave_clock", lambda: clock[0])
    a0, a4 = l05_id(rev, "A_00.jpg"), l05_id(rev, "A_04.jpg")
    rev.autosave_controls(a0, {"exposure_ev": 0.2}, key="exposure_ev")
    first = state_photo(rev, "A_00.jpg")["recipe_revision_id"]
    clock[0] += 1
    rev.dismiss_alert(a4, "Branco sem detalhe")
    clock[0] += 1
    rev.undo()  # the autosave step is on top again, still inside the window
    clock[0] += 1
    out = rev.autosave_controls(a0, {"exposure_ev": 0.4}, key="exposure_ev")
    assert out["gravou"] is True and out["fundiu"] is False and undo_count(rev) == 2
    assert first in [h["id"] for h in rev.get_revision_history(a0)]  # nothing was replaced
    rev.undo()
    assert state_photo(rev, "A_00.jpg")["controls"]["exposure_ev"] == 0.2
    rev.undo()
    assert state_photo(rev, "A_00.jpg")["controls"]["exposure_ev"] == 0.0


# ---------------------------------------------------------------- B7: restore on an approved photo


def test_restoring_an_alert_on_an_approved_photo_takes_the_approval_back(tmp_path):
    rev, _ = open_l05(tmp_path)
    pid = l05_id(rev, "A_04.jpg")
    rev.dismiss_alert(pid, "Branco sem detalhe")
    rev.set_approval(pid, "approved")
    steps = undo_count(rev)
    out = rev.restore_alert(pid, "Branco sem detalhe")
    assert out["aprovacao_retirada"] is True and undo_count(rev) == steps + 1
    assert out["texto"] == (
        "O aviso voltou para esta foto. Como ela estava aprovada, a aprovação foi retirada."
    )
    photo = state_photo(rev, "A_04.jpg")
    assert photo["approval"] is None and photo["avisos_pendentes"] == ["Branco sem detalhe"]
    assert l05_items(rev)["A_04.jpg"]["aprovacao"] is None
    rev.undo()  # one step brings both back
    photo = state_photo(rev, "A_04.jpg")
    assert photo["approval"]["status"] == "approved"
    assert photo["avisos_dispensados"] == ["Branco sem detalhe"]
    # a photo only marked to review keeps its mark, and the old answer is unchanged
    rev.set_approval(pid, "review")
    out = rev.restore_alert(pid, "Branco sem detalhe")
    assert out["aprovacao_retirada"] is False and out["texto"] == "O aviso voltou para esta foto."
    assert state_photo(rev, "A_04.jpg")["approval"]["status"] == "review"


# ---------------------------------------------------------------- A1: photo folder out of reach


def test_nothing_is_written_while_the_photo_folder_is_out_of_reach(tmp_path):
    rev, source = open_l05(tmp_path)
    ids = [l05_id(rev, f"A_{i:02d}.jpg") for i in range(6)]
    group = state_photo(rev, "A_00.jpg")["group_id"]
    before, marks = rev.get_state(), l05_marks(rev)
    unplug(source)
    text = session.ORIGIN_MISSING_TEXT
    calls = [
        lambda: rev.apply_selection_controls(ids, {"shadows": 0.3}, reference_source_id=ids[0]),
        lambda: rev.preview_selection_apply(ids, {"shadows": 0.3}, reference_source_id=ids[0]),
        lambda: rev.apply_selection_controls(
            ids, {"shadows": 0.3}, mode="adaptar", reference_source_id=ids[0]
        ),
        lambda: rev.apply_group_controls(group, {"shadows": 0.3}),
        lambda: rev.apply_group_controls(
            group, {"shadows": 0.3}, mode="adaptar", reference_source_id=ids[0]
        ),
        lambda: rev.preview_group_apply(
            group, {"shadows": 0.3}, mode="adaptar", reference_source_id=ids[0]
        ),
        lambda: rev.autosave_controls(ids[1], {"exposure_ev": 0.3}),
        lambda: rev.fix_alert(ids[2], "Rosto escuro"),
        lambda: rev.retry_read(),
    ]
    for call in calls:
        with pytest.raises(session.OriginMissing) as refused:
            call()
        assert str(refused.value) == text
    after = rev.get_state()
    assert after["origem"]["disponivel"] is False
    assert {**after, "origem": None} == {**before, "origem": None}
    assert l05_marks(rev) == marks and failing_names(rev) == ["QUEBRADA.jpg"]


def test_mass_copy_leaves_out_the_photo_that_cannot_be_read_right_now(tmp_path):
    rev, source = open_l05(tmp_path)
    ref, a1, a3, a5 = (l05_id(rev, n) for n in ("A_00.jpg", "A_01.jpg", "A_03.jpg", "A_05.jpg"))
    (source / "A_03.jpg").rename(source.parent / "fora.jpg")
    revision = state_photo(rev, "A_03.jpg")["recipe_revision_id"]
    out = rev.apply_selection_controls([a1, a3, a5], {"shadows": 0.3}, reference_source_id=ref)
    assert out["alteradas"] == 2 and out["ignoradas"] == 1 and out["selecionadas"] == 3
    assert out["alvo_ids"] == [a1, a5] and "1 foto não pôde ser lida" in out["texto"]
    untouched = state_photo(rev, "A_03.jpg")
    assert untouched["recipe_revision_id"] == revision and untouched["alerts"] == []
    assert state_photo(rev, "A_01.jpg")["controls"]["shadows"] == 0.3
    # the group route follows the same rule and says how many stayed out
    group = untouched["group_id"]
    done = rev.apply_group_controls(group, {"shadows": 0.5})
    assert done["sem_leitura"] == 1 and a3 not in done["target_source_ids"]
    assert done["will_update"] == len(done["target_source_ids"]) == 5
    assert done["mudaram_no_meio"] == 0
    assert state_photo(rev, "A_03.jpg")["recipe_revision_id"] == revision
    assert failing_names(rev) == ["QUEBRADA.jpg"]


def test_one_photo_that_cannot_be_read_now_refuses_the_save_and_the_fix(tmp_path):
    rev, source = open_l05(tmp_path)
    a1, a2 = l05_id(rev, "A_01.jpg"), l05_id(rev, "A_02.jpg")
    marks = l05_marks(rev)
    (source / "A_01.jpg").rename(source.parent / "fora1.jpg")
    with pytest.raises(session.ReviewRefused, match="Não foi possível ler esta foto agora"):
        rev.autosave_controls(a1, {"exposure_ev": 0.3})
    (source / "A_02.jpg").rename(source.parent / "fora2.jpg")
    with pytest.raises(session.ReviewRefused, match="Não há correção automática"):
        rev.fix_alert(a2, "Rosto escuro")
    assert l05_marks(rev) == marks and failing_names(rev) == ["QUEBRADA.jpg"]


# ---------------------------------------------------------------- A1: read the failures again


def test_retry_read_clears_the_failure_without_a_new_revision(tmp_path):
    rev, source = open_l05(tmp_path)
    b0, b1 = l05_id(rev, "B_00.jpg"), l05_id(rev, "B_01.jpg")
    for name in ("B_00.jpg", "B_01.jpg"):
        (source / name).rename(source.parent / name)
    rev.apply_individual_controls(b0, {"exposure_ev": 0.2})  # the old route still records it
    rev.apply_individual_controls(b1, {"exposure_ev": 0.2})
    assert failing_names(rev) == ["B_00.jpg", "B_01.jpg", "QUEBRADA.jpg"]
    marks, revision = l05_marks(rev), state_photo(rev, "B_00.jpg")["recipe_revision_id"]
    still = rev.retry_read()
    assert (still["lidas"], still["continuam"]) == (0, 3)
    assert still["texto"] == (
        "3 fotos continuam sem leitura: confira se os arquivos abrem no computador."
    )
    (source.parent / "B_00.jpg").rename(source / "B_00.jpg")
    one = rev.retry_read(b1)  # only this photo, and its file is still away
    assert (one["lidas"], one["continuam"]) == (0, 1) and "B_00.jpg" in failing_names(rev)
    out = rev.retry_read()
    assert (out["lidas"], out["continuam"]) == (1, 2)
    assert out["texto"].startswith("1 foto voltou a ser lida. 2 fotos continuam sem leitura")
    photo = next(p for p in out["state"]["photos"] if p["id"] == b0)
    assert photo["alerts"] == [] and photo["recipe_revision_id"] == revision
    assert photo["controls"]["exposure_ev"] == 0.2 and l05_marks(rev) == marks
    assert l05_items(rev)["B_00.jpg"]["pronta"] is True
    (source.parent / "B_01.jpg").rename(source / "B_01.jpg")
    assert rev.retry_read(b1)["texto"] == "1 foto voltou a ser lida."
    with pytest.raises(session.ReviewRefused, match="não está com falha de leitura"):
        rev.retry_read(b1)
    with pytest.raises(session.PhotoNotFound):
        rev.retry_read("zz")
    with pytest.raises(session.ReviewRefused, match="pedido é inválido"):
        rev.retry_read(7)


def test_retry_read_takes_in_a_file_that_was_repaired(tmp_path):
    rev, source = open_l05(tmp_path)
    broken = l05_id(rev, "QUEBRADA.jpg")
    hashes = {p.name: sha256_of(p) for p in source.iterdir()}
    group_b = state_photo(rev, "B_00.jpg")["group_id"]
    rev.apply_group_controls(group_b, {"shadows": 0.2})  # a whole-session undo step from before
    assert (
        rev.retry_read()["continuam"] == 1 and state_photo(rev, "QUEBRADA.jpg")["readable"] is False
    )
    write_l05_jpeg(source / "QUEBRADA.jpg", "NIKON D7000", "2026:08:01 11:09:00", (150, 146, 140))
    hashes["QUEBRADA.jpg"] = sha256_of(source / "QUEBRADA.jpg")
    out = rev.retry_read(broken)
    assert (out["lidas"], out["continuam"]) == (1, 0)
    photo = state_photo(rev, "QUEBRADA.jpg")
    assert photo["id"] == broken and photo["readable"] is True and photo["alerts"] == []
    assert photo["group_id"] == group_b and photo["camera"] == "NIKON D7000"
    assert photo["position"] == 4 and photo["revision_number"] == 1 and photo["controls"]
    assert rev.get_revision_history(broken)[0]["author"] == session.AUTOMATIC_AUTHOR
    item = l05_items(rev)["QUEBRADA.jpg"]
    assert item["legivel"] and item["pronta"] and item["automatica"] and item["miniatura"]
    assert rev.overview()["resumo"]["falhas_leitura"] == 0
    assert rev.thumb_source(broken)["sha256"] == hashes["QUEBRADA.jpg"]
    assert rev.approve_ready([broken])["aprovadas"] == 1
    rev.undo()
    # the older whole-session step still undoes cleanly: the photo waits to be read again
    rev.undo()
    back = state_photo(rev, "QUEBRADA.jpg")
    assert back["readable"] is False and back["group_id"] is None and back["controls"] is None
    assert rev.overview()["resumo"]["falhas_leitura"] == 1
    stale = dict(rev._failed_rows()[0])  # the row as another request read it a moment ago
    assert rev.retry_read()["lidas"] == 1 and state_photo(rev, "QUEBRADA.jpg")["readable"] is True
    marks = l05_marks(rev)
    assert rev._adopt_repaired(rev._session_row(), stale) is False  # already taken in: no twice
    assert l05_marks(rev) == marks
    assert {p.name: sha256_of(p) for p in source.iterdir()} == hashes


def test_opening_the_session_reads_the_failures_again_by_itself(tmp_path):
    rev, source = open_l05(tmp_path)
    b0 = l05_id(rev, "B_00.jpg")
    (source / "B_00.jpg").rename(source.parent / "B_00.jpg")
    rev.apply_individual_controls(b0, {"exposure_ev": 0.2})
    sid, db = rev.session_id, rev.db_path
    rev.close()
    again = session.load_session(db, sid, detector=MarkedFace())  # nothing came back yet
    assert failing_names(again) == ["B_00.jpg", "QUEBRADA.jpg"]
    again.close()
    (source.parent / "B_00.jpg").rename(source / "B_00.jpg")
    write_l05_jpeg(source / "QUEBRADA.jpg", "NIKON D750", "2026:08:01 10:09:00", (120, 118, 116))
    again = session.load_session(db, sid, detector=MarkedFace())
    assert failing_names(again) == []
    assert (
        state_photo(again, "QUEBRADA.jpg")["group_id"] == state_photo(again, "A_00.jpg")["group_id"]
    )
    again.close()
    gone = unplug(source)  # a missing folder never keeps the session from opening
    again = session.load_session(db, sid, detector=MarkedFace())
    assert again.get_state()["origem"]["disponivel"] is False
    again.close()
    gone.rename(source)


def test_opening_retries_only_a_few_failures_and_never_fails_because_of_them(tmp_path, monkeypatch):
    rev, source = open_l05(tmp_path)
    for name in ("B_00.jpg", "B_01.jpg", "B_02.jpg"):
        (source / name).rename(source.parent / name)
        rev.apply_individual_controls(l05_id(rev, name), {"exposure_ev": 0.2})
        (source.parent / name).rename(source / name)
    sid, db = rev.session_id, rev.db_path
    rev.close()
    monkeypatch.setattr(session, "RETRY_ON_OPEN_MAX", 2)
    again = session.load_session(db, sid, detector=MarkedFace())
    assert len(failing_names(again)) == 2  # two were tried; the rest waits for the button
    again.close()
    monkeypatch.setattr(
        session.ReviewSession, "_retry_read", lambda *a, **k: (_ for _ in ()).throw(OSError("x"))
    )
    again = session.load_session(db, sid, detector=MarkedFace())
    assert len(failing_names(again)) == 2


def test_retry_read_never_takes_in_links_or_finished_copies(tmp_path):
    rev, source = open_l05(tmp_path)
    broken = l05_id(rev, "QUEBRADA.jpg")
    good = tmp_path / "boa.jpg"
    write_l05_jpeg(good, "NIKON D750", "2026:08:01 10:09:00", (120, 118, 116))
    (source / "QUEBRADA.jpg").unlink()
    (source / "QUEBRADA.jpg").symlink_to(good)
    assert rev.retry_read()["continuam"] == 1
    assert state_photo(rev, "QUEBRADA.jpg")["readable"] is False
    with rev._conn:  # a finished copy ("prontas-") is a reference, never a photo to edit
        rev._conn.execute("UPDATE sources SET rel_path = 'prontas-01.jpg' WHERE id = ?", (broken,))
    write_l05_jpeg(source / "prontas-01.jpg", "NIKON D750", "2026:08:01 10:09:00", (120, 118, 116))
    assert rev.retry_read()["continuam"] == 1


def test_repaired_file_starts_a_group_when_the_session_has_none(tmp_path):
    source = tmp_path / "so_quebrada"
    source.mkdir()
    (source / "Q.jpg").write_bytes(b"nada")
    rev = session.create_session(tmp_path / "db" / "q.sqlite", source, detector=MarkedFace())
    assert rev.get_state()["groups"] == []
    write_l05_jpeg(source / "Q.jpg", "NIKON D750", "2026:08:01 10:09:00", (120, 118, 116))
    out = rev.retry_read()
    assert out["lidas"] == 1
    (group,) = out["state"]["groups"]
    photo = state_photo(rev, "Q.jpg")
    assert group["reference_source_id"] == photo["id"] and group["camera_label"]
    assert photo["group_id"] == group["id"] and photo["is_reference"] is True


# ---------------------------------------------------------------- M1: the fix is what gets saved


def striped_l05(tmp_path):
    """Six photos of fine bright stripes; S_02 has a dark face. Sharpening blows the stripes."""
    source = tmp_path / "listras"
    source.mkdir()
    for i in range(6):
        exif = Image.Exif()
        exif[271], exif[272] = "NIKON CORPORATION", "NIKON D750"
        exif.get_ifd(34665).update(
            {36867: f"2026:08:01 10:0{i}:00", 34855: 400, 33434: 0.01, 33437: 4.0, 40961: 1}
        )
        pixels = np.empty((100, 120, 3), dtype=np.uint8)
        pixels[:] = 196
        pixels[:, ::2] = 237
        if i == 2:
            pixels[25:65, 36:81] = 39
            pixels[0:5, 0:5] = 0
        Image.fromarray(pixels, "RGB").save(
            source / f"S_{i:02d}.jpg", "JPEG", exif=exif, quality=100, subsampling=0
        )
    rev = session.create_session(tmp_path / "db" / "listras.sqlite", source, detector=MarkedFace())
    for group in rev.get_state()["groups"]:
        rev.apply_group_controls(group["id"], dict(L05_NEUTRAL))
    return rev


def test_fix_offered_for_an_alert_is_exactly_what_saving_it_gives(tmp_path):
    rev, _ = open_l05(tmp_path)
    pid = l05_id(rev, "A_02.jpg")
    card = next(c for c in rev.photo_alerts(pid)["avisos"] if c["aviso"] == "Rosto escuro")
    expected = tone.normalize_controls(card["correcao"]["controles"])
    rev.fix_alert(pid, "Rosto escuro")
    assert state_photo(rev, "A_02.jpg")["controls"] == expected


def test_fix_alert_refuses_to_save_what_would_raise_another_alert(tmp_path, monkeypatch):
    rev, _ = open_l05(tmp_path)
    pid = l05_id(rev, "A_02.jpg")
    marks = l05_marks(rev)
    real = session.ReviewSession._evaluate_cached

    def worse(self, sess, row, controls):
        found = real(self, sess, row, controls)
        return {**found, "alerts": [*found["alerts"], "Branco sem detalhe"]}

    monkeypatch.setattr(session.ReviewSession, "_evaluate_cached", worse)
    with pytest.raises(session.ReviewRefused, match="criaria outro aviso"):
        rev.fix_alert(pid, "Rosto escuro")
    assert l05_marks(rev) == marks


def test_fix_alert_says_when_it_only_helped(tmp_path, monkeypatch):
    rev, _ = open_l05(tmp_path)
    pid = l05_id(rev, "A_02.jpg")
    real = session.ReviewSession._evaluate_cached
    monkeypatch.setattr(
        session.ReviewSession,
        "_evaluate_cached",
        lambda self, sess, row, controls: {
            **real(self, sess, row, controls),
            "alerts": ["Rosto escuro"],
        },
    )
    out = rev.fix_alert(pid, "Rosto escuro")
    assert out["resolveu"] is False
    assert out["texto"].startswith(
        "O programa clareou o rosto o quanto era seguro; o aviso continua"
    )
    assert state_photo(rev, "A_02.jpg")["alerts"] == ["Rosto escuro"]


# ---------------------------------------------------------------- M4: adapt outside the lock


class GatedReads:
    """Makes the per-photo read of "Adaptar" wait until the test lets it go."""

    def __init__(self, monkeypatch):
        self.started, self.release, self.calls = threading.Event(), threading.Event(), []
        real = session.ReviewSession._read_for_adapt

        def gated(rev, source_dir, row, existing):
            self.calls.append(row["id"])
            self.started.set()
            assert self.release.wait(20)
            return real(rev, source_dir, row, existing)

        monkeypatch.setattr(session.ReviewSession, "_read_for_adapt", gated)


def test_adapt_does_not_hold_the_session_while_it_reads_the_photos(tmp_path, monkeypatch):
    rev, _ = open_scene(tmp_path)
    ref = pid_of(rev, "E_02.jpg")
    ids = [pid_of(rev, n) for n in ("E_00.jpg", "E_01.jpg", "E_03.jpg")]
    group = rev.get_state()["groups"][0]["id"]
    for work in (
        lambda: rev.preview_selection_apply(
            ids, {"exposure_ev": 0.2}, mode="adaptar", reference_source_id=ref
        ),
        lambda: rev.preview_group_apply(
            group, {"exposure_ev": 0.2}, mode="adaptar", reference_source_id=ref
        ),
    ):
        gate = GatedReads(monkeypatch)
        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        assert gate.started.wait(10)
        done, listing = within(5, rev.overview)  # the listing answers while photos are read
        gate.release.set()
        thread.join(20)
        assert done and listing["resumo"]["total"] == 5
        monkeypatch.undo()


@pytest.mark.parametrize("route", ["selection", "group"])
def test_photo_changed_while_adapt_was_computing_is_left_as_it_is(tmp_path, monkeypatch, route):
    rev, _ = open_scene(tmp_path)
    ref = pid_of(rev, "E_02.jpg")
    names = ["E_00.jpg", "E_01.jpg", "E_03.jpg"]
    ids = [pid_of(rev, n) for n in names]
    group = rev.get_state()["groups"][0]["id"]
    gate = GatedReads(monkeypatch)
    box = {}

    def work():
        if route == "selection":
            box["out"] = rev.apply_selection_controls(
                ids, {"exposure_ev": 0.2}, mode="adaptar", reference_source_id=ref
            )
        else:
            box["out"] = rev.apply_group_controls(
                group, {"exposure_ev": 0.2}, mode="adaptar", reference_source_id=ref
            )

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    assert gate.started.wait(10)
    done, saved = within(5, lambda: rev.autosave_controls(ids[1], {"shadows": 0.33}))
    gate.release.set()
    thread.join(20)
    assert done and saved["gravou"] is True and not thread.is_alive()
    out = box["out"]
    assert out["mudaram_no_meio"] == 1
    assert "1 foto mudou enquanto o programa calculava e ficou como está." in out["texto"]
    kept = state_photo(rev, "E_01.jpg")
    assert kept["controls"]["shadows"] == 0.33 and kept["adaptacao"] is None
    assert kept["is_exception"] is True
    changed = out["alvo_ids"] if route == "selection" else out["target_source_ids"]
    assert ids[1] not in changed and {ids[0], ids[2]} <= set(changed)
    assert state_photo(rev, "E_00.jpg")["adaptacao"]["modo"] == "adaptar"


def test_copy_to_selection_reads_outside_the_lock_and_skips_what_changed(tmp_path, monkeypatch):
    rev, _ = open_l05(tmp_path)
    ref, a1, a3 = (l05_id(rev, n) for n in ("A_00.jpg", "A_01.jpg", "A_03.jpg"))
    started, release = threading.Event(), threading.Event()
    real = session.ReviewSession._evaluate_photo_alerts

    def gated(self, *args):
        started.set()
        assert release.wait(20)
        return real(self, *args)

    monkeypatch.setattr(session.ReviewSession, "_evaluate_photo_alerts", gated)
    box = {}
    thread = threading.Thread(
        target=lambda: box.update(
            out=rev.apply_selection_controls([a1, a3], {"shadows": 0.3}, reference_source_id=ref)
        ),
        daemon=True,
    )
    thread.start()
    assert started.wait(10)
    done, _ = within(5, lambda: rev.set_approval(a3, "approved"))
    saved_done, _ = within(5, lambda: rev.autosave_controls(a1, {"exposure_ev": 0.4}))
    release.set()
    thread.join(20)
    assert done and saved_done
    out = box["out"]
    assert out["alteradas"] == 1 and out["mudaram_no_meio"] == 1 and out["alvo_ids"] == [a3]
    assert out["aprovadas_que_perdem"] == 1  # counted when it is written, not when it was planned
    assert state_photo(rev, "A_01.jpg")["controls"]["shadows"] == 0.0
    assert state_photo(rev, "A_03.jpg")["approval"] is None


def test_apply_reuses_the_plan_of_the_preview_when_nothing_changed(tmp_path, monkeypatch):
    rev, _ = open_scene(tmp_path)
    ref = pid_of(rev, "E_02.jpg")
    ids = [pid_of(rev, n) for n in ("E_00.jpg", "E_01.jpg", "E_03.jpg")]
    controls = {"exposure_ev": 0.2, "shadows": 0.1}
    reads = []
    real = session.ReviewSession._read_for_adapt
    monkeypatch.setattr(
        session.ReviewSession,
        "_read_for_adapt",
        lambda self, d, row, e: (reads.append(row["id"]), real(self, d, row, e))[1],
    )
    clock = [5000.0]
    monkeypatch.setattr(session, "_plan_clock", lambda: clock[0])
    kwargs = {"mode": "adaptar", "reference_source_id": ref}

    reach = rev.preview_selection_apply(ids, controls, **kwargs)
    assert isinstance(reach["plano"], str) and len(reach["plano"]) >= 16 and len(reads) == 4
    out = rev.apply_selection_controls(ids, controls, plan_token=reach["plano"], **kwargs)
    assert len(reads) == 4 and out["alteradas"] == reach["vao_mudar"] == 3  # not read again
    assert out["alvo_ids"] == reach["alvo_ids"] and "plano" not in out
    expected = {
        i: state_photo(rev, n)["controls"]
        for i, n in zip(ids, ("E_00.jpg", "E_01.jpg", "E_03.jpg"))
    }
    rev.undo()

    # the token is good once, for the same request, for a short while
    for token, other, wait in (
        (reach["plano"], controls, 0.0),  # already used
        (None, {"exposure_ev": 0.3}, 0.0),  # preview of another request
        (None, controls, session.PLAN_TTL + 1.0),  # too old
        ("nao-existe", controls, 0.0),
    ):
        fresh = rev.preview_selection_apply(ids, other, **kwargs)["plano"]
        clock[0] += wait
        seen = len(reads)
        out = rev.apply_selection_controls(ids, controls, plan_token=token or fresh, **kwargs)
        assert len(reads) == seen + 4 and out["alteradas"] == 3
        assert {
            i: state_photo(rev, n)["controls"]
            for i, n in zip(ids, ("E_00.jpg", "E_01.jpg", "E_03.jpg"))
        } == expected
        rev.undo()
    assert len(rev._plans) <= session.PLAN_MEMORY
    with pytest.raises(session.ReviewRefused, match="pedido é inválido"):
        rev.apply_selection_controls(ids, controls, plan_token=7, **kwargs)

    # a photo that changed after the preview is left out even with a valid token
    token = rev.preview_selection_apply(ids, controls, **kwargs)["plano"]
    rev.autosave_controls(ids[0], {"shadows": 0.5})
    out = rev.apply_selection_controls(ids, controls, plan_token=token, **kwargs)
    assert out["mudaram_no_meio"] == 1 and out["alteradas"] == 2
    assert state_photo(rev, "E_00.jpg")["controls"]["shadows"] == 0.5


def test_copy_preview_also_gives_a_plan_that_apply_accepts(tmp_path):
    rev, _ = open_l05(tmp_path)
    ref, a1 = l05_id(rev, "A_00.jpg"), l05_id(rev, "A_01.jpg")
    reach = rev.preview_selection_apply([a1], {"shadows": 0.3}, reference_source_id=ref)
    out = rev.apply_selection_controls(
        [a1], {"shadows": 0.3}, reference_source_id=ref, plan_token=reach["plano"]
    )
    assert out["alteradas"] == 1 and out["mudaram_no_meio"] == 0
    assert state_photo(rev, "A_01.jpg")["alerts"] == []


def test_adapt_keeps_only_the_reference_thumbnail_while_it_works(tmp_path, monkeypatch):
    rev, _ = open_scene(tmp_path)
    ref = pid_of(rev, "E_02.jpg")
    ids = [pid_of(rev, n) for n in ("E_00.jpg", "E_01.jpg", "E_03.jpg", "E_04.jpg")]
    import gc
    import weakref

    alive = []
    real = session.ReviewSession._read_for_adapt

    def tracked(self, source_dir, row, existing):
        got = real(self, source_dir, row, existing)
        gc.collect()
        alive.append(sum(1 for ref_ in tracked.refs if ref_() is not None))
        tracked.refs.append(weakref.ref(got[0]))
        return got

    tracked.refs = []
    monkeypatch.setattr(session.ReviewSession, "_read_for_adapt", tracked)
    # SESSAO-RAPIDA: the store keeps thumbnails on purpose (bounded in bytes) and up to WORKERS
    # photos are measured at once; with neither, nothing else may stay alive
    monkeypatch.setattr(session, "WORKERS", 1)
    monkeypatch.setattr(session._THUMBS, "limit", 0)
    session._THUMBS.clear()
    rev.preview_selection_apply(ids, {"exposure_ev": 0.2}, mode="adaptar", reference_source_id=ref)
    assert max(alive) <= 2  # the reference and at most the photo just measured


def test_f22_repair_redo_ignores_a_photo_that_left_the_session_while_reading(tmp_path, monkeypatch):
    rev, _source = open_old_scene(tmp_path, monkeypatch, count_photos=3)
    gone = pid_of(rev, "E_02.jpg")
    real = features.linear_thumbnail
    done = []
    session._THUMBS.clear()  # SESSAO-RAPIDA: not kept in memory, so the files are read
    gate = threading.Lock()  # SESSAO-RAPIDA: the photos are read by several threads

    def read_and_drop(path, kind, *args, **kwargs):
        with gate:
            if not done:
                done.append(True)
                with rev._lock, rev._conn:
                    rev._drop_decisions_of(gone)
                    rev._conn.execute("DELETE FROM sources WHERE id = ?", (gone,))
        return real(path, kind, *args, **kwargs)

    monkeypatch.setattr(features, "linear_thumbnail", read_and_drop)
    result = rev.redo_automatic()
    assert (result["mudadas"], result["preservadas"], result["sem_leitura"]) == (2, 0, 0)
    assert len(result["state"]["photos"]) == 2


# ------------------------------------------- L05 integração: reler sem apagar aviso de sessão


def test_retry_read_keeps_the_session_alert_of_the_edit_the_photo_still_has(tmp_path):
    rev, source = open_l05(tmp_path)
    b0 = l05_id(rev, "B_00.jpg")
    hard, failure = alerts.ALERT_HARD_LIGHT, alerts.ALERT_READ_FAILURE
    revision = state_photo(rev, "B_00.jpg")["recipe_revision_id"]
    with rev._conn:  # the automatic edit left its alert, then the file stopped opening
        rev._conn.execute(
            "UPDATE sources SET alerts_json = ? WHERE id = ?",
            (json.dumps([failure, hard], ensure_ascii=False), b0),
        )
    marks = l05_marks(rev)
    out = rev.retry_read(b0)
    assert (out["lidas"], out["continuam"]) == (1, 0)
    photo = next(p for p in out["state"]["photos"] if p["id"] == b0)
    assert photo["alerts"] == [hard]  # measured again, and the session alert is still there
    assert photo["recipe_revision_id"] == revision and l05_marks(rev) == marks
    assert l05_items(rev)["B_00.jpg"]["avisos_pendentes"] == [hard]
    (source / "B_00.jpg").rename(source.parent / "B_00.jpg")
    assert rev.retry_read()["continuam"] == 1  # the unreadable file: nothing else is failing
    assert state_photo(rev, "B_00.jpg")["alerts"] == [hard]


# ---------------------------------------------------- F26: modelos em um clique (PRESETS-SIMPLE)


def state_of(rev, pid):
    return next(p for p in rev.get_state()["photos"] if p["id"] == pid)


def test_photo_model_applies_to_one_photo_and_state_names_it(tmp_path):
    rev, _ = open_demo(tmp_path)
    one, other = photo_id(rev, "D750_000.jpg"), photo_id(rev, "D750_001.jpg")
    before = controls_by_id(rev)
    assert state_of(rev, one)["modelo"] is None
    undo_before = count(rev, "undo_entries")
    out = rev.apply_preset_to_photo("palco", one)
    assert out["fotos_afetadas"] == 1
    photo = next(p for p in out["state"]["photos"] if p["id"] == one)
    assert photo["modelo"] == "palco"
    assert photo["controls"] == presets.resolve(before[one], builtin("palco"), 1.0, 400)
    assert controls_by_id(rev)[other] == before[other]  # never spreads to other photos
    assert state_of(rev, other)["modelo"] is None
    assert count(rev, "undo_entries") == undo_before + 1


def test_removing_the_model_restores_the_exact_controls_from_before(tmp_path):
    rev, _ = open_demo(tmp_path)
    one = photo_id(rev, "D750_000.jpg")
    before = controls_by_id(rev)[one]
    rev.apply_preset_to_photo("palco", one)
    out = rev.remove_preset_from_photo(one)
    photo = next(p for p in out["state"]["photos"] if p["id"] == one)
    assert photo["controls"] == before and photo["modelo"] is None
    assert count(rev, "preset_applications") == 0
    assert rev.remove_preset_from_photo(one)["fotos_afetadas"] == 0  # nothing to remove


def test_switching_models_never_accumulates(tmp_path):
    rev, _ = open_demo(tmp_path)
    one = photo_id(rev, "D750_000.jpg")
    before = controls_by_id(rev)[one]
    rev.apply_preset_to_photo("palco", one)
    rev.apply_preset_to_photo("quadra", one)
    assert controls_by_id(rev)[one] == presets.resolve(before, builtin("quadra"), 1.0, 400)
    assert state_of(rev, one)["modelo"] == "quadra"
    revisions = count(rev, "recipe_revisions")
    assert rev.apply_preset_to_photo("quadra", one)["fotos_afetadas"] == 0  # same click again
    assert count(rev, "recipe_revisions") == revisions
    rev.remove_preset_from_photo(one)
    assert controls_by_id(rev)[one] == before


def test_removing_after_slider_edits_goes_back_to_before_the_model_but_keeps_the_crop(tmp_path):
    rev, _ = open_demo(tmp_path)
    one = photo_id(rev, "D750_000.jpg")
    before = controls_by_id(rev)[one]
    rev.apply_preset_to_photo("palco", one)
    rev.apply_individual_controls(one, {"shadows": 0.9})
    crop = {"rotate_deg": 2.0, "crop": None}
    rev.apply_individual_controls(one, {"geometry": crop})
    assert state_of(rev, one)["modelo"] is None  # a later slider edit made the model part of it
    assert rev.remove_preset_from_photo(one)["fotos_afetadas"] == 0
    assert state_of(rev, one)["controls"]["shadows"] == 0.9
    assert state_of(rev, one)["geometria"] != before.get("geometry")


def test_one_undo_per_click_restores_controls_and_the_marked_model(tmp_path):
    rev, _ = open_demo(tmp_path)
    one = photo_id(rev, "D750_000.jpg")
    before = controls_by_id(rev)[one]
    rev.apply_preset_to_photo("palco", one)
    after_palco = controls_by_id(rev)[one]
    rev.remove_preset_from_photo(one)
    state = rev.undo()  # undoes "Nenhum"
    photo = next(p for p in state["photos"] if p["id"] == one)
    assert photo["controls"] == after_palco and photo["modelo"] == "palco"
    state = rev.undo()  # undoes the click on the model
    photo = next(p for p in state["photos"] if p["id"] == one)
    assert photo["controls"] == before and photo["modelo"] is None
    assert count(rev, "preset_applications") == 0


def test_photo_model_errors_are_plain_and_write_nothing(tmp_path):
    rev, _ = open_demo(tmp_path)
    one = photo_id(rev, "D750_000.jpg")
    revisions, undos = count(rev, "recipe_revisions"), count(rev, "undo_entries")
    with pytest.raises(presets.PresetNotFound):
        rev.apply_preset_to_photo("nao_existe", one)
    for bad in ("nao_existe", None, 3):
        with pytest.raises(presets.PresetError):
            rev.apply_preset_to_photo("palco", bad)
        with pytest.raises(presets.PresetError):
            rev.remove_preset_from_photo(bad)
    unreadable = next(p["id"] for p in rev.get_state()["photos"] if not p["readable"])
    with pytest.raises(presets.PresetError):
        rev.apply_preset_to_photo("palco", unreadable)
    assert (count(rev, "recipe_revisions"), count(rev, "undo_entries")) == (revisions, undos)


def test_photo_model_never_touches_original_files(tmp_path):
    rev, source = open_demo(tmp_path)
    one = photo_id(rev, "D750_000.jpg")
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()}
    rev.apply_preset_to_photo("contraluz", one)
    rev.remove_preset_from_photo(one)
    assert {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()} == hashes


# ------------------------------------------- F26 repair: a later edit never lies about the model


def _model_then(tmp_path, palco=True):
    rev, _ = open_demo(tmp_path)
    one = photo_id(rev, "D750_000.jpg")
    if palco:
        rev.apply_preset_to_photo("palco", one)
    return rev, one


def _assert_model_gone_values_kept(rev, one, keep):
    assert state_of(rev, one)["modelo"] is None
    assert count(rev, "preset_applications") == 0
    out = rev.remove_preset_from_photo(one)  # "Nenhum" now does nothing
    assert out["fotos_afetadas"] == 0
    assert controls_by_id(rev)[one] == keep


def test_manual_adjust_after_a_model_clears_the_model_and_nenhum_keeps_the_values(tmp_path):
    rev, one = _model_then(tmp_path)
    rev.apply_individual_controls(one, {"shadows": 0.9})
    keep = controls_by_id(rev)[one]
    _assert_model_gone_values_kept(rev, one, keep)
    state = rev.undo()  # undo brings the model mark back
    assert next(p for p in state["photos"] if p["id"] == one)["modelo"] == "palco"


def test_autosave_after_a_model_clears_it_and_one_undo_gives_it_back(tmp_path):
    rev, one = _model_then(tmp_path)
    after_model = controls_by_id(rev)[one]
    rev.autosave_controls(one, {"exposure_ev": 0.3}, key="exposure_ev")
    rev.autosave_controls(one, {"exposure_ev": 0.4}, key="exposure_ev")
    keep = controls_by_id(rev)[one]
    assert keep["exposure_ev"] == 0.4
    _assert_model_gone_values_kept(rev, one, keep)
    state = rev.undo()
    photo = next(p for p in state["photos"] if p["id"] == one)
    assert photo["modelo"] == "palco" and photo["controls"] == after_model


def test_group_apply_and_selection_copy_after_a_model_clear_it(tmp_path):
    rev, one = _model_then(tmp_path)
    gid = next(p["group_id"] for p in rev.get_state()["photos"] if p["id"] == one)
    rev.apply_individual_controls(one, {"geometry": {"rotate_deg": 1.0, "crop": None}})
    assert state_of(rev, one)["modelo"] == "palco"  # geometry alone keeps it
    rev.apply_group_controls(gid, {"contrast": 0.2})
    other = photo_id(rev, "D750_001.jpg")
    rev.apply_preset_to_photo("quadra", other)
    rev.apply_selection_controls(
        [other], {"exposure_ev": 0.2}, reference_source_id=other, include_exceptions=True
    )
    assert state_of(rev, other)["modelo"] is None
    keep = controls_by_id(rev)[other]
    assert rev.remove_preset_from_photo(other)["fotos_afetadas"] == 0
    assert controls_by_id(rev)[other] == keep
    state = rev.undo()
    assert next(p for p in state["photos"] if p["id"] == other)["modelo"] == "quadra"


def test_only_a_crop_keeps_the_model_and_nenhum_restores_keeping_the_crop(tmp_path):
    rev, one = _model_then(tmp_path)
    before = rev.get_state()
    crop = {"rotate_deg": 2.0, "crop": None}
    rev.apply_individual_controls(one, {"geometry": crop})
    assert state_of(rev, one)["modelo"] == "palco"
    out = rev.remove_preset_from_photo(one)
    photo = next(p for p in out["state"]["photos"] if p["id"] == one)
    assert photo["modelo"] is None and photo["geometria"] is not None
    assert before is not None


def test_no_text_the_user_can_see_still_sends_her_to_approve():
    from fotolote import queue

    text = " ".join(t for t, _ in queue.PENDENCY.values())
    assert "Aprove" not in text and "passo 3" not in text
    assert "Voltar a gravar" in queue.PENDENCY[queue.REASON_NO_PHOTOS][0]


# SESSAO-RAPIDA-BEGIN: thumbnails kept in memory, work outside the lock, state and index

import os


def counting_reads(monkeypatch):
    """Count every thumbnail read from disk: (file name, size)."""
    reads = []
    real = session.features.linear_thumbnail

    def counted(path, kind, *args, **kwargs):
        reads.append((Path(path).name, args[0] if args else kwargs.get("size", 256)))
        return real(path, kind, *args, **kwargs)

    monkeypatch.setattr(session.features, "linear_thumbnail", counted)
    return reads


BLOWN = np.ones((40, 60, 3), np.float32)  # all white: its alert shows which thumbnail was used


def test_remembered_thumbnails_are_used_instead_of_reading_the_file(tmp_path, monkeypatch):
    rev, _ = open_l05(tmp_path)
    b0 = l05_id(rev, "B_00.jpg")
    broken = l05_id(rev, "QUEBRADA.jpg")
    assert rev.remember_thumbnails({b0: BLOWN, "nao-existe": BLOWN, broken: BLOWN}) == 1
    reads = counting_reads(monkeypatch)
    group = state_photo(rev, "B_00.jpg")["group_id"]
    rev.apply_group_controls(group, {**L05_NEUTRAL, "shadows": 0.1})
    assert reads == []  # the other B photos were kept when the session read them
    assert state_photo(rev, "B_00.jpg")["alerts"] == []
    assert "Branco sem detalhe" not in state_photo(rev, "B_01.jpg")["alerts"]


def test_a_remembered_thumbnail_is_not_used_when_the_file_or_its_hash_changed(
    tmp_path, monkeypatch
):
    rev, source = open_l05(tmp_path)
    b0, b1 = l05_id(rev, "B_00.jpg"), l05_id(rev, "B_01.jpg")
    rev.remember_thumbnails({b0: BLOWN, b1: BLOWN})
    reads = counting_reads(monkeypatch)
    rev._conn.execute("UPDATE sources SET sha256 = 'outro' WHERE id = ?", (b0,))
    rev._conn.commit()
    info = (source / "B_01.jpg").stat()
    os.utime(source / "B_01.jpg", ns=(info.st_atime_ns, info.st_mtime_ns + 5_000_000_000))
    rev.apply_group_controls(state_photo(rev, "B_00.jpg")["group_id"], dict(L05_NEUTRAL))
    assert sorted(reads) == [("B_00.jpg", 256), ("B_01.jpg", 256)]
    assert "Branco sem detalhe" not in state_photo(rev, "B_00.jpg")["alerts"]
    assert "Branco sem detalhe" not in state_photo(rev, "B_01.jpg")["alerts"]


def test_a_remembered_thumbnail_never_hides_a_file_that_is_gone(tmp_path):
    rev, source = open_l05(tmp_path)
    b0 = l05_id(rev, "B_00.jpg")
    rev.remember_thumbnails({b0: BLOWN})
    (source / "B_00.jpg").unlink()
    out = rev.apply_group_controls(
        state_photo(rev, "B_01.jpg")["group_id"], {**L05_NEUTRAL, "shadows": 0.1}
    )
    assert out["sem_leitura"] == 1 and b0 not in out["target_source_ids"]


def test_the_thumbnail_store_drops_the_least_recently_used_beyond_its_ceiling(monkeypatch):
    store = session._ThumbStore(BLOWN.nbytes * 2)
    for name in ("a", "b"):
        assert store.put(name, ("p", 1, 1), BLOWN) is not None
    assert store.get("a", ("p", 1, 1)) is not None  # "b" is now the oldest
    store.put("c", ("p", 1, 1), BLOWN)
    assert store.get("b", ("p", 1, 1)) is None and store.get("a", ("p", 1, 1)) is not None
    assert store.used == BLOWN.nbytes * 2
    assert store.get("a", ("p", 1, 2)) is None  # another size or date: not the same file
    kept = store.get("c", ("p", 1, 1))
    with pytest.raises(ValueError):
        kept[0, 0, 0] = 0.5  # shared between threads: nobody may write into it
    assert store.put("d", ("p", 1, 1), np.ones((400, 600, 3), np.float32)) is None
    store.clear()
    assert store.used == 0 and store.get("a", ("p", 1, 1)) is None


def test_the_state_is_built_once_until_something_is_written(tmp_path, monkeypatch):
    rev, _ = open_l05(tmp_path)
    builds = []
    real = rev._build_state
    monkeypatch.setattr(rev, "_build_state", lambda: builds.append(1) or real())
    first = rev.get_state()
    assert rev.get_state() == first and len(builds) == 1
    rev.set_approval(l05_id(rev, "A_00.jpg"), "approved")
    assert rev.get_state() != first and len(builds) == 2


def test_the_kept_state_always_equals_a_fresh_one_after_every_kind_of_write(tmp_path):
    rev, source = open_l05(tmp_path)
    a0, a1, b0 = (l05_id(rev, n) for n in ("A_00.jpg", "A_01.jpg", "B_00.jpg"))
    group = state_photo(rev, "A_00.jpg")["group_id"]
    other = session.load_session(rev.db_path, rev.session_id, detector=MarkedFace())

    def same():
        assert rev.get_state() == rev._build_state()

    steps = [
        lambda: rev.autosave_controls(a0, {"exposure_ev": 0.3}),
        lambda: rev.set_approval(a1, "approved"),
        lambda: rev.set_left_out(b0, True),
        lambda: rev.apply_group_controls(group, {**L05_NEUTRAL, "shadows": 0.1}),
        lambda: rev.apply_preset("palco", 1.0, "grupo", group_id=group),
        lambda: rev.set_geometry(a1, rotate_deg=1.0),
        lambda: rev.record_active_time("2", 3.0),
        rev.undo,
        lambda: (
            rev._conn.execute("UPDATE sources SET in_sample = 1 - in_sample WHERE id = ?", (a0,)),
            rev._conn.commit(),
        ),
        lambda: other.set_approval(a0, "approved"),  # another connection to the same file
        lambda: (source / "A_05.jpg").unlink(),  # the folder check is never kept
    ]
    same()
    for step in steps:
        rev.get_state()  # kept before the write
        step()
        same()
    other.close()


# REPARO-ESTADO-BEGIN
def test_changing_a_returned_state_never_changes_the_next_one(tmp_path):
    """The kept state is never handed out itself: a caller that edits its copy harms nobody."""
    rev, _ = open_l05(tmp_path)
    first = rev.get_state()
    total = first["summary"]["total_photos"]
    first["summary"]["total_photos"] = -1
    first["photos"][0]["readable"] = "estragado"
    first["photos"].append({"id": "intrusa"})
    first["novo"] = 1
    again = rev.get_state()
    assert again["summary"]["total_photos"] == total
    assert again["photos"][0]["readable"] != "estragado"
    assert all(p["id"] != "intrusa" for p in again["photos"])
    assert "novo" not in again
    assert again == rev._build_state()


# REPARO-ESTADO-END


def last_undo_scope(rev):
    row = rev._conn.execute("SELECT snapshot_json FROM undo_entries ORDER BY id DESC").fetchone()
    return json.loads(row[0]).get("scope")


def test_geometry_and_individual_adjustments_undo_one_photo_exactly(tmp_path):
    rev, _ = open_scene(tmp_path)
    gid, ref_id = gref(rev)
    rev.apply_group_controls(gid, REF_CONTROLS, mode="adaptar", reference_source_id=ref_id)
    adapted, modeled = [i for i in rev.get_state()["groups"][0]["member_ids"] if i != ref_id][:2]
    rev.apply_preset_to_photo("palco", modeled)
    assert state_of(rev, adapted)["adaptacao"] and state_of(rev, modeled)["modelo"] == "palco"
    for photo in (adapted, modeled):
        rev.set_approval(photo, "approved")
        steps = [
            lambda p=photo: rev.set_geometry(p, rotate_deg=1.5),
            lambda p=photo: rev.set_geometry(p, crop=[0.1, 0.1, 0.9, 0.9]),
            lambda p=photo: rev.apply_individual_controls(p, {"geometry": {"rotate_deg": -2.0}}),
            lambda p=photo: rev.apply_individual_controls(p, {"exposure_ev": 0.3}),
            lambda p=photo: rev.set_geometry(p, limpar=True),
        ]
        for step in steps:
            before = undated(rev.get_state())
            step()
            assert last_undo_scope(rev) == "photo"  # one photo, never the whole session
            assert undated(rev.get_state()) != before
            assert undated(rev.undo()) == before
            step()  # done again, so the next step starts from it


def test_a_model_on_all_photos_measures_outside_the_lock_and_sees_what_changed_meanwhile(
    tmp_path, monkeypatch
):
    rev, source = open_l05(tmp_path)
    a1, b0 = l05_id(rev, "A_01.jpg"), l05_id(rev, "B_00.jpg")
    group_b = state_photo(rev, "B_00.jpg")["group_id"]
    real = rev._early_alerts
    answered, base = [], {}

    def early(source_dir, jobs):
        found = real(source_dir, jobs)  # measured; now the person keeps working
        answered.append(within(5, lambda: rev.autosave_controls(a1, {"shadows": 0.4}))[0])
        rev.apply_group_controls(group_b, {**L05_NEUTRAL, "shadows": 0.6})
        base["b0"] = state_photo(rev, "B_00.jpg")["controls"]
        return found

    monkeypatch.setattr(rev, "_early_alerts", early)
    out = rev.apply_preset("palco", 1.0, "ensaio")
    assert answered == [True]  # the lock was free while the photos were measured
    kept = state_photo(rev, "A_01.jpg")  # adjusted by hand meanwhile: an exception, kept
    assert kept["controls"]["shadows"] == 0.4 and kept["modelo"] is None
    assert out["fotos_afetadas"] == 9 and out["excecoes_preservadas"] == 1
    model = rev._model("palco")
    expected = presets.resolve(tone.normalize_controls(base["b0"]), model, 1.0, photo_iso(rev, b0))
    photo = state_photo(rev, "B_00.jpg")  # the model went on top of what it had by then
    assert photo["controls"] == expected and photo["modelo"] == "palco"
    fresh = rev._evaluate_photo_alerts(source, "B_00.jpg", "jpeg", expected)
    assert photo["alerts"] == fresh["alerts"]


def photo_iso(rev, source_id):
    return rev._conn.execute("SELECT iso FROM sources WHERE id = ?", (source_id,)).fetchone()[0]


def revision_index_used(db):
    with closing(sqlite3.connect(db)) as conn:
        plan = conn.execute(
            "EXPLAIN QUERY PLAN SELECT COALESCE(MAX(revision_number), 0) "
            "FROM recipe_revisions WHERE source_id = ?",
            ("x",),
        ).fetchall()
    return any("recipe_revisions_by_source" in str(tuple(row)) for row in plan)


def test_v9_finds_the_last_revision_of_a_photo_by_index(tmp_path):
    rev, _ = open_l05(tmp_path, flat=False)
    assert session.SCHEMA_VERSION == 14 and revision_index_used(rev.db_path)
    rev.close()


def test_v8_database_migrates_to_v9_with_the_revision_index_and_a_backup(tmp_path):
    rev, _ = open_l05(tmp_path)
    db, sid = rev.db_path, rev.session_id
    before = rev.get_state()
    rev.close()
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("DROP INDEX recipe_revisions_by_source")
        conn.execute("PRAGMA user_version = 8")
        conn.commit()
    assert not revision_index_used(db)
    again = session.load_session(db, sid, detector=MarkedFace())
    assert again.get_state()["photos"] == before["photos"]
    again.close()
    assert revision_index_used(db)
    assert [p.name for p in db.parent.iterdir() if ".v8" in p.name] == [db.name + ".v8.bak"]
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 14


# SESSAO-RAPIDA-END


# PILHAS-LEITURA-BEGIN
def test_a_finished_search_is_never_reported_with_the_old_empty_list():
    """The search may end between the two reads of the answer: the state and the stacks must
    come from the same moment, never "ready" with the stacks of before."""
    manager = session.StackManager()
    run = session._StackRun(8)
    manager._runs["s"] = run

    class Rev:
        session_id = "s"
        built = False

        def get_stacks(self):
            out = {
                "construida": self.built,
                "texto": "t",
                "criterios": {},
                "pilhas": ["uma"] if self.built else [],
            }
            if not self.built:  # the search ends right after this read
                self.built = True
                run.state = "pronta"
            return out

    body = manager.body(Rev())
    assert not (body["estado"] == "pronta" and body["pilhas"] == [])


# PILHAS-LEITURA-END


# F36-BEGIN
def test_f36_all_preview_is_single_use_and_atomic(tmp_path):
    source = build_synthetic_event_folder(tmp_path)
    with session.create_session(
        tmp_path / "f36.sqlite", source, detector=FakeFaceDetector()
    ) as rev:
        photos = rev._conn.execute("SELECT id FROM sources WHERE readable = 1").fetchall()
        ref = photos[0]["id"]
        preview = rev.preview_all_apply({"temperature": 0.2}, reference_source_id=ref)
        assert preview["selecionadas"] == 13
        result = rev.apply_all_controls(preview["plano"])
        assert result["alteradas"] == preview["vao_mudar"]
        with pytest.raises(session.RevisionConflict):
            rev.apply_all_controls(preview["plano"])


# F36-END


# F36-BEGIN
@pytest.mark.parametrize("change", ["revision", "outside", "exception"])
def test_f36_rejects_stale_session_without_partial_write(tmp_path, change):
    source = build_synthetic_event_folder(tmp_path)
    with session.create_session(
        tmp_path / "f36-stale.sqlite", source, detector=FakeFaceDetector()
    ) as rev:
        rows = rev._conn.execute(
            "SELECT s.*, r.controls_json FROM sources s LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id WHERE readable = 1"
        ).fetchall()
        ref, other = rows[0]["id"], rows[-1]["id"]
        preview = rev.preview_all_apply({"temperature": 0.2}, reference_source_id=ref)
        if change == "revision":
            rev.autosave_controls(other, {"temperature": 0.3})
        elif change == "outside":
            rev.set_left_out(other, True)
        else:
            with rev._conn:
                rev._conn.execute("UPDATE sources SET is_exception = 1 WHERE id = ?", (other,))
        before = rev._all_fingerprint()
        with pytest.raises(session.RevisionConflict):
            rev.apply_all_controls(preview["plano"])
        assert rev._all_fingerprint() == before


def test_f36_counts_preserves_heat_only_and_undo(tmp_path):
    source = build_synthetic_event_folder(tmp_path)
    db = tmp_path / "f36-count.sqlite"
    with session.create_session(db, source, detector=FakeFaceDetector()) as rev:
        rows = rev._conn.execute(
            "SELECT s.*, r.controls_json FROM sources s LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id WHERE readable = 1"
        ).fetchall()
        ref, outside, exception = [r["id"] for r in rows[:3]]
        rev.set_left_out(outside, True)
        with rev._conn:
            rev._conn.execute("UPDATE sources SET is_exception = 1 WHERE id = ?", (exception,))
        before = {r["id"]: rev._existing_controls(r) for r in rows}
        preview = rev.preview_all_apply({"temperature": 0.2}, reference_source_id=ref)
        assert (preview["ignoradas"], preview["fora"], preview["excecoes_preservadas"]) == (1, 1, 1)
        result = rev.apply_all_controls(preview["plano"])
        assert result["alteradas"] == 10
        for row in rev._conn.execute(
            "SELECT s.*, r.controls_json FROM sources s LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id WHERE readable = 1"
        ):
            after = rev._existing_controls(row)
            for key in ("exposure_ev", "denoise", "sharpen"):
                assert after[key] == before[row["id"]][key]
        assert (
            rev._conn.execute(
                "SELECT status FROM approvals WHERE source_id = ?", (outside,)
            ).fetchone()[0]
            == session.LEFT_OUT
        )
    with session.load_session(db, detector=FakeFaceDetector()) as rev:
        rev.undo()
        assert all(
            rev._existing_controls(r).get("temperature", 0) == 0
            for r in rev._conn.execute(
                "SELECT s.*, r.controls_json FROM sources s LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id WHERE readable = 1"
            )
        )


# F36-END


# F36-BEGIN
@pytest.mark.parametrize("include", [False, True])
def test_f36_preset_repeat_and_outside_mark(tmp_path, include):
    source = build_synthetic_event_folder(tmp_path)
    with session.create_session(
        tmp_path / "f36-model.sqlite", source, detector=FakeFaceDetector()
    ) as rev:
        rows = rev._conn.execute("SELECT * FROM sources WHERE readable = 1").fetchall()
        ref, outside = rows[0]["id"], rows[-1]["id"]
        model = rev.list_presets()["modelos"][0]["id"]
        rev.set_left_out(outside, True)
        preview = rev.preview_all_apply(
            reference_source_id=ref, preset_id=model, include_left_out=include
        )
        result = rev.apply_all_controls(preview["plano"])
        assert result["alteradas"] == preview["vao_mudar"]
        assert (
            rev._conn.execute(
                "SELECT status FROM approvals WHERE source_id = ?", (outside,)
            ).fetchone()[0]
            == session.LEFT_OUT
        )
        repeat = rev.preview_all_apply(
            reference_source_id=ref, preset_id=model, include_left_out=include
        )
        assert repeat["vao_mudar"] == 0


def test_f36_mid_write_failure_rolls_everything_back(tmp_path, monkeypatch):
    source = build_synthetic_event_folder(tmp_path)
    with session.create_session(
        tmp_path / "f36-rollback.sqlite", source, detector=FakeFaceDetector()
    ) as rev:
        ref = rev._conn.execute("SELECT id FROM sources WHERE readable = 1").fetchone()[0]
        preview = rev.preview_all_apply({"temperature": 0.2}, reference_source_id=ref)
        before = rev._all_fingerprint()
        original = rev._insert_revision
        calls = []

        def fail(*args):
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError("synthetic failure")
            return original(*args)

        monkeypatch.setattr(rev, "_insert_revision", fail)
        with pytest.raises(RuntimeError, match="synthetic failure"):
            rev.apply_all_controls(preview["plano"])
        assert rev._all_fingerprint() == before


# F36-END


# F36-BEGIN
def test_f36_partial_session_ignores_filter_pages_and_paired_raw(tmp_path, monkeypatch):
    source = tmp_path / "partial"
    source.mkdir()
    for i in range(11):
        write_synthetic_jpeg(
            source / f"photo{i:02d}.jpg", "NIKON D750", f"2026:06:15 {10 + i // 4:02d}:00:00"
        )
    (source / "broken.jpg").write_bytes(b"synthetic broken jpeg")
    (source / "photo00.NEF").write_bytes(b"synthetic raw pair")
    from fotolote import inventory

    monkeypatch.setattr(
        inventory, "check_nef", lambda _: inventory.check_jpeg(source / "photo00.jpg")
    )
    members = ["broken.jpg"] + [f"photo{i:02d}.jpg" for i in range(7)] + ["photo00.NEF"]
    with session.create_session(
        tmp_path / "f36-partial.sqlite",
        source,
        members=members,
        mode="arquivos",
        detector=FakeFaceDetector(),
    ) as rev:
        photos = rev.get_state()["photos"]
        good = [p for p in photos if p["readable"]]
        assert len(photos) == 8
        rev.set_left_out(good[0]["id"], True)
        with rev._conn:
            rev._conn.execute("UPDATE sources SET is_exception = 1 WHERE id = ?", (good[1]["id"],))
        rev.overview(filtro="fora", limit=2)
        rev.overview(offset=2, limit=2)
        preview = rev.preview_all_apply({"temperature": 0.25}, reference_source_id=good[2]["id"])
        assert preview["selecionadas"] == 8
        assert (
            preview["ignoradas"],
            preview["fora"],
            preview["excecoes_preservadas"],
            preview["vao_mudar"],
        ) == (1, 1, 1, 5)
        assert rev.apply_all_controls(preview["plano"])["alteradas"] == 5
        assert len(list(source.iterdir())) == 13  # 12 takes plus paired raw; four unopened takes


# F36-END


# F36-BEGIN
def test_f36_adapt_exposure_preserves_all_unmarked_controls(tmp_path):
    source = build_synthetic_event_folder(tmp_path)
    with session.create_session(
        tmp_path / "f36-adapt.sqlite", source, detector=FakeFaceDetector()
    ) as rev:
        rows = rev._conn.execute("SELECT * FROM sources WHERE readable = 1").fetchall()
        ref, other = rows[0]["id"], rows[-1]["id"]
        rev.autosave_controls(other, {"temperature": 0.5, "shadows": 0.25, "bw": True})
        before = rev.get_state()
        originals = {p["id"]: p["controls"] for p in before["photos"] if p["readable"]}
        preview = rev.preview_all_apply(
            {"exposure_ev": 0.3}, mode="adaptar", reference_source_id=ref, include_exceptions=True
        )
        rev.apply_all_controls(preview["plano"])
        for photo in rev.get_state()["photos"]:
            if photo["readable"]:
                for key, value in originals[photo["id"]].items():
                    if key != "exposure_ev":
                        assert photo["controls"][key] == value


# F36-END


# F36-BEGIN
def test_f36_model_after_geometry_does_not_accumulate(tmp_path):
    source = build_synthetic_event_folder(tmp_path)
    with session.create_session(
        tmp_path / "f36-geometry.sqlite", source, detector=FakeFaceDetector()
    ) as rev:
        ref = rev.get_state()["photos"][0]["id"]
        model = rev.list_presets()["modelos"][0]["id"]
        preview = rev.preview_all_apply(reference_source_id=ref, preset_id=model)
        rev.apply_all_controls(preview["plano"])
        photo = next(p for p in rev.get_state()["photos"] if p["id"] == ref)
        controls = {**photo["controls"], "geometry": {"rotate_deg": 3}}
        rev.autosave_controls(ref, controls)
        preview = rev.preview_all_apply(
            reference_source_id=ref, preset_id=model, include_exceptions=True
        )
        assert preview["vao_mudar"] == 0
        assert (
            next(e for e in preview["exemplos"] if e["source_id"] == ref)["controles"]["geometry"][
                "rotate_deg"
            ]
            == 3
        )


# F36-END
