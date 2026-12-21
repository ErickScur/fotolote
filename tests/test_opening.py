"""Opening a folder: one read per file, pairs decided by the header, progress and cancel."""

# ABERTURA-BEGIN
import hashlib
import io
import json
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from fotolote import alerts, features, groups, inventory, opening, session, tone


class NoFaces:
    available = True

    def detect(self, linear):
        return []


def photo(path, i, level=120, *, camera="NIKON D750", stamp=None, srgb=True):
    rng = np.random.default_rng(i)
    xs, ys = np.meshgrid(np.arange(96), np.arange(64))
    base = np.stack([level + xs // 4, level + ys // 4, level + 10 + 0 * xs], -1)
    pixels = np.clip(base + rng.integers(-5, 6, base.shape), 0, 255).astype(np.uint8)
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON CORPORATION", camera
    stamp = stamp or f"2026:06:15 18:{i // 60:02d}:{i % 60:02d}"
    sub = {36867: stamp, 34855: 400, 33434: 0.01, 33437: 4.0, 37385: 0}
    if srgb:
        sub[40961] = 1
    exif.get_ifd(34665).update(sub)
    Image.fromarray(pixels, "RGB").save(path, "JPEG", exif=exif, quality=90)
    return stamp


def fake_nef(monkeypatch):
    """NEF files in tests are a marker `FAKE|model|time`: the real reader never sees them."""
    real = inventory.check_nef

    def check(path):
        data = Path(path).read_bytes()
        if data.startswith(b"FAKE|"):
            _, model, stamp = data.decode().split("|")
            return model, stamp, ""
        return real(path)

    monkeypatch.setattr(inventory, "check_nef", check)


def nef_beside(jpg, stamp, model="NIKON D750"):
    target = jpg.with_suffix(".NEF")
    target.write_bytes(f"FAKE|{model}|{stamp}".encode())
    return target


def folder(tmp_path):
    source = tmp_path / "evento"
    source.mkdir()
    for i in range(6):
        photo(source / f"DSC_{i:04d}.JPG", i, 50 if i < 3 else 190)
    return source


def count_reads(monkeypatch):
    reads = []
    real = opening.read_file

    def counting(path):
        reads.append(Path(path).name)
        return real(path)

    monkeypatch.setattr(opening, "read_file", counting)
    return reads


# --- header checks (D-P3) -----------------------------------------------------------------


def test_nef_header_check_never_unpacks_the_sensor(tmp_path, monkeypatch):
    path = tmp_path / "a.nef"
    Image.new("RGB", (8, 8)).save(path, "TIFF", tiffinfo={271: "NIKON CORPORATION", 272: "D750"})

    class Header:
        sizes = type("Sizes", (), {"raw_width": 6016, "raw_height": 4016})()

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        @property
        def raw_image(self):
            raise AssertionError("desempacotou o sensor")

    monkeypatch.setattr(inventory.rawpy, "imread", lambda p: Header())
    assert inventory.check_nef(path)[0] == "D750"
    Header.sizes.raw_width = 0
    with pytest.raises(ValueError):
        inventory.check_nef(path)


def test_jpeg_header_check_reads_only_the_header_and_validate_decodes(tmp_path):
    path = tmp_path / "a.jpg"
    photo(path, 1)
    data = path.read_bytes()
    path.write_bytes(data[:-200])
    assert inventory.check_jpeg(path)[0] == "NIKON D750"
    inventory.validate(data, "jpeg")
    with pytest.raises(OSError):
        inventory.validate(data[:-200], "jpeg")
    inventory.validate(b"anything", "nef")  # a NEF is validated by its header alone


# --- inventory: one read per selected file (D-P2, D-P4) -------------------------------------


def test_unselected_file_of_a_pair_is_listed_without_being_read(tmp_path, monkeypatch):
    fake_nef(monkeypatch)
    stamp = photo(tmp_path / "DSC_0042.JPG", 42)
    nef_beside(tmp_path / "DSC_0042.JPG", stamp)
    photo(tmp_path / "PRONTAS-0042.jpg", 43)
    reads = count_reads(monkeypatch)
    data = inventory.inventory(tmp_path, "s")
    assert sorted(reads) == ["DSC_0042.JPG", "PRONTAS-0042.jpg"]
    by_path = {i["path"]: i for i in data["items"]}
    assert by_path["DSC_0042.NEF"]["sha256"] == ""
    assert by_path["DSC_0042.NEF"]["size"] == (tmp_path / "DSC_0042.NEF").stat().st_size
    jpg = (tmp_path / "DSC_0042.JPG").read_bytes()
    assert by_path["DSC_0042.JPG"]["sha256"] == hashlib.sha256(jpg).hexdigest()
    assert data["selected"] == ["DSC_0042.JPG"] and data["duplicates"] == []
    assert data["pairs"] == [["DSC_0042.JPG", "DSC_0042.NEF"]]


def test_two_unselected_files_are_never_duplicates(tmp_path, monkeypatch):
    fake_nef(monkeypatch)
    for n in (1, 2):
        stamp = photo(tmp_path / f"DSC_000{n}.JPG", n)
        nef_beside(tmp_path / f"DSC_000{n}.JPG", stamp)
    assert inventory.inventory(tmp_path, "s")["duplicates"] == []


def test_broken_selected_file_gives_its_place_to_the_other_file_of_the_pair(tmp_path, monkeypatch):
    fake_nef(monkeypatch)
    stamp = photo(tmp_path / "DSC_0007.JPG", 7)
    data = (tmp_path / "DSC_0007.JPG").read_bytes()
    (tmp_path / "DSC_0007.JPG").write_bytes(data[:-200])
    nef_beside(tmp_path / "DSC_0007.JPG", stamp)
    reads = count_reads(monkeypatch)
    result = inventory.inventory(tmp_path, "s")
    assert result["errors"] == {"DSC_0007.JPG": "falha de leitura"}
    assert result["selected"] == ["DSC_0007.NEF"] and result["pairs"] == []
    assert [i["path"] for i in result["items"]] == ["DSC_0007.NEF"]
    nef = (tmp_path / "DSC_0007.NEF").read_bytes()
    assert result["items"][0]["sha256"] == hashlib.sha256(nef).hexdigest()
    assert sorted(reads) == ["DSC_0007.JPG", "DSC_0007.NEF"]


def test_inventory_progress_and_cancel(tmp_path):
    source = folder(tmp_path)
    seen = []
    inventory_cancel = threading.Event()

    def progress(stage, done, total, name):
        seen.append((stage, done, total, name))
        if stage == "lendo":
            inventory_cancel.set()

    with pytest.raises(opening.OpenCancelled):
        opening.gather(source, "s", progress=progress, cancel=inventory_cancel)
    assert {s for s, *_ in seen} == {"procurando", "lendo"}
    assert all(name is None or "/" not in name and "\\" not in name for *_, name in seen)


# --- groups.build with measures already taken -----------------------------------------------


def test_build_with_measures_already_taken_equals_build_from_disk(tmp_path, monkeypatch):
    source = folder(tmp_path)
    manifest = inventory.inventory(source, "s")
    from_disk = groups.build(manifest, source)
    measured = {}
    for name in manifest["selected"]:
        thumb = features.linear_thumbnail(source / name, "jpeg")
        measured[name] = features.measure(source / name, "jpeg", thumb=thumb)
    del measured["DSC_0004.JPG"]
    monkeypatch.setattr(groups, "measure", lambda *a, **k: pytest.fail("mediu de novo"))
    monkeypatch.setattr(groups, "digest", lambda *a, **k: pytest.fail("leu de novo"))
    given = groups.build(manifest, source, measured=measured)
    assert given["errors"] == {"DSC_0004.JPG": "falha de leitura"}
    expected = {k: v for k, v in from_disk["features"].items() if k != "DSC_0004.JPG"}
    assert given["features"] == expected
    assert [g["members"][0] for g in given["groups"]] == ["DSC_0000.JPG", "DSC_0003.JPG"]


# --- create_session ------------------------------------------------------------------------


def stored(db):
    with closing(sqlite3.connect(db)) as conn:
        conn.row_factory = sqlite3.Row
        return [
            dict(r)
            for r in conn.execute(
                "SELECT s.rel_path, s.group_id, s.position, s.readable, s.alerts_json, "
                "r.controls_json FROM sources s LEFT JOIN recipe_revisions r "
                "ON r.id = s.current_revision_id ORDER BY s.rel_path"
            )
        ]


def test_create_session_reads_each_photo_once_and_thumbnails_it_once(tmp_path, monkeypatch):
    fake_nef(monkeypatch)
    source = folder(tmp_path)
    nef_beside(source / "DSC_0001.JPG", "2026:06:15 18:00:01")
    reads, thumbs = count_reads(monkeypatch), []
    real = features.linear_thumbnail

    def counting(stream, kind, size=256):
        thumbs.append(kind)
        return real(stream, kind, size)

    monkeypatch.setattr(features, "linear_thumbnail", counting)
    remembered = {}
    monkeypatch.setattr(
        session.ReviewSession,
        "remember_thumbnails",
        lambda self, mapping: remembered.update(mapping),
        raising=False,
    )
    rev = session.create_session(tmp_path / "db" / "s.sqlite", source, detector=NoFaces())
    try:
        assert sorted(reads) == [f"DSC_{i:04d}.JPG" for i in range(6)]
        assert thumbs == ["jpeg"] * 6
        ids = {p["rel_path"]: p["id"] for p in rev.get_state()["photos"]}
        assert set(remembered) == set(ids.values())
        assert all(t.dtype == np.float32 and t.ndim == 3 for t in remembered.values())
    finally:
        rev.close()


def test_create_session_matches_the_photo_by_photo_computation(tmp_path):
    source = folder(tmp_path)
    photo(source / "SEMPERFIL.jpg", 9, srgb=False)
    (source / "QUEBRADA.jpg").write_bytes(b"nada")
    db = tmp_path / "db" / "s.sqlite"
    session.create_session(db, source, detector=NoFaces()).close()
    rows = {r["rel_path"]: r for r in stored(db)}
    assert not rows["SEMPERFIL.jpg"]["readable"] and not rows["QUEBRADA.jpg"]["readable"]
    manifest = inventory.inventory(source, "s")
    doc = groups.build(manifest, source)
    for grp in doc["groups"]:
        entries = {}
        for name in grp["members"]:
            thumb = features.linear_thumbnail(source / name, "jpeg")
            entries[name] = (thumb, doc["features"][name])
        isolated = [n for n in grp["exceptions"] if n in entries]
        expected = session._automatic_proposals(entries, isolated, NoFaces())
        for pos, name in enumerate(grp["members"]):
            controls = tone.normalize_controls(expected[name]["controls"])
            got = rows[name]
            assert got["position"] == pos
            assert got["controls_json"] == json.dumps(controls, sort_keys=True)
            names = alerts.evaluate_alerts(entries[name][0], controls=controls)["alerts"]
            assert set(names) <= set(json.loads(got["alerts_json"]))
    assert len({r["group_id"] for r in rows.values() if r["readable"]}) == len(doc["groups"])


def test_create_session_reports_every_stage_in_order(tmp_path):
    source = folder(tmp_path)
    seen = []

    def progress(stage, done, total, name):
        seen.append((stage, done, total, name))
        raise RuntimeError("a tela caiu")  # never stops the opening

    rev = session.create_session(
        tmp_path / "db" / "s.sqlite", source, detector=NoFaces(), progress=progress
    )
    rev.close()
    stages = [s for s, *_ in seen]
    order = ["procurando", "lendo", "separando", "editando"]
    assert sorted(set(stages), key=order.index) == order
    assert [s for i, s in enumerate(stages) if i == 0 or stages[i - 1] != s] == order
    last = {s: (d, t) for s, d, t, _ in seen}
    assert last["lendo"] == (6, 6) and last["editando"] == (6, 6)
    assert all(name is None or name.startswith("DSC_") for *_, name in seen)


@pytest.mark.parametrize("stage", ["procurando", "lendo", "separando", "editando"])
def test_cancel_leaves_nothing_in_the_database(tmp_path, stage):
    source = folder(tmp_path)
    db = tmp_path / "db" / "s.sqlite"
    stop = threading.Event()

    def progress(current, done, total, name):
        if current == stage:
            stop.set()

    with pytest.raises(session.OpenCancelled):
        session.create_session(db, source, detector=NoFaces(), progress=progress, cancel=stop)
    if db.exists():
        with closing(sqlite3.connect(db)) as conn:
            for table in ("sessions", "groups", "sources", "recipe_revisions"):
                assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def test_cancel_before_start_reads_nothing(tmp_path, monkeypatch):
    source = folder(tmp_path)
    reads = count_reads(monkeypatch)
    stop = threading.Event()
    stop.set()
    with pytest.raises(session.OpenCancelled):
        session.create_session(tmp_path / "db" / "s.sqlite", source, cancel=stop)
    assert reads == []
    assert issubclass(session.OpenCancelled, Exception)


def test_database_is_free_while_photos_are_edited(tmp_path, monkeypatch):
    source = folder(tmp_path)
    db = tmp_path / "db" / "s.sqlite"
    # F35: aesthetic evaluation is retired; probe the retained per-photo tonal computation.
    session._open_db(db).close()
    real, free = session._photo_outcome, []
    probe_lock = threading.Lock()

    def probe(*args, **kwargs):
        # Probes may run in parallel; do not let their own transactions contend.
        with probe_lock, closing(sqlite3.connect(db, timeout=0)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.rollback()
        free.append(True)
        return real(*args, **kwargs)

    monkeypatch.setattr(session, "_photo_outcome", probe)
    session.create_session(db, source, detector=NoFaces()).close()
    assert len(free) == 6


def test_progress_is_throttled_but_keeps_stage_changes_and_ends():
    clock, seen = [0.0], []
    report = opening.Progress(lambda *a: seen.append(a), clock=lambda: clock[0])
    for done in range(1, 101):
        report("lendo", done, 100, "a.jpg")
    assert seen == [("lendo", 1, 100, "a.jpg"), ("lendo", 100, 100, "a.jpg")]
    clock[0] = 0.05
    report("editando", 0, 3, None)
    clock[0] = 0.2
    report("editando", 1, 3, None)
    assert seen[-2:] == [("editando", 0, 3, None), ("editando", 1, 3, None)]
    opening.Progress(None)("lendo", 1, 2, None)  # no callback: nothing to do


def test_one_stream_per_read_gives_hash_thumbnail_and_measure(tmp_path):
    path = tmp_path / "a.jpg"
    photo(path, 3)
    data = path.read_bytes()
    thumb = features.linear_thumbnail(io.BytesIO(data), "jpeg")
    measured = features.measure(io.BytesIO(data), "jpeg", thumb=thumb)
    assert measured == features.measure(path, "jpeg")


# ABERTURA-END
