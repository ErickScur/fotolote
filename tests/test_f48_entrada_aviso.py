"""F48: one warning per session when the JPG of a pair is much smaller than its NEF."""

import sqlite3
from contextlib import closing
from pathlib import Path

import numpy as np
import pytest
import tifffile
from PIL import Image

from fotolote import inventory, opening, session

STAMP = "2026:06:15 18:00:{:02d}"


class NoFaces:
    available = True

    def detect(self, linear):
        return []


def jpeg(path, i, size):
    """A JPEG of `size` pixels that the program reads; photo `i` of the camera."""
    rng = np.random.default_rng(i)
    pixels = rng.integers(90, 160, (size[1], size[0], 3)).astype(np.uint8)
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON CORPORATION", "NIKON D750"
    exif.get_ifd(34665).update({36867: STAMP.format(i), 34855: 400, 40961: 1})
    Image.fromarray(pixels, "RGB").save(path, "JPEG", exif=exif, quality=90)


def nef(path, i, width=400, height=300):
    """A NEF that LibRaw opens; its capture time comes from the name (see `timed`)."""
    with tifffile.TiffWriter(path) as tif:
        tif.write(
            np.zeros((12, 16, 3), np.uint8),
            photometric="rgb",
            subifds=1,
            metadata=None,
            extratags=[
                (271, "s", 0, "NIKON CORPORATION", True),
                (272, "s", 0, "NIKON D750", True),
                (315, "s", 0, STAMP.format(i), True),
            ],
        )
        tif.write(
            np.full((height, width), 8000, np.uint16),
            photometric=32803,
            rowsperstrip=50,
            metadata=None,
            extratags=[(33421, "H", 2, (2, 2), True), (33422, "B", 4, (0, 1, 1, 2), True)],
        )


@pytest.fixture(autouse=True)
def timed(monkeypatch):
    """The synthetic NEF has no Exif directory: its capture time is in the artist tag."""
    real = inventory.metadata

    def metadata(image):
        if image.format == "TIFF":
            return "NIKON D750", image.getexif().get(315), ""
        return real(image)

    monkeypatch.setattr(inventory, "metadata", metadata)


def pairs(tmp_path, sizes):
    source = tmp_path / "evento"
    source.mkdir()
    for i, size in enumerate(sizes):
        jpeg(source / f"DSC_{i:04d}.JPG", i, size)
        nef(source / f"DSC_{i:04d}.NEF", i)
    return source


def opened(tmp_path, source, **more):
    db = tmp_path / "local" / "fotolote.db"
    return db, session.create_session(db, source, detector=NoFaces(), **more)


# below 90% of 400: 200, 359 (also standing up); not below: 360, 400, 300x360 standing up
MIXED = [(200, 150), (359, 270), (270, 359), (360, 270), (400, 300), (300, 360)]


def test_counts_exactly_the_smaller_ones_also_when_reopened(tmp_path):
    db, rev = opened(tmp_path, pairs(tmp_path, MIXED))
    try:
        assert rev.get_state()["jpg_pequenos"] == 3
        sid = rev.session_id
    finally:
        rev.close()
    again = session.load_session(db, sid, detector=NoFaces())
    try:
        assert again.get_state()["jpg_pequenos"] == 3
    finally:
        again.close()
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT * FROM entry_notices").fetchall() == [(sid, 3)]


def test_no_warning_when_no_jpeg_is_small(tmp_path):
    _, rev = opened(tmp_path, pairs(tmp_path, [(400, 300), (360, 270)]))
    try:
        assert "jpg_pequenos" not in rev.get_state()
    finally:
        rev.close()


def test_a_small_jpeg_without_its_nef_is_not_counted(tmp_path):
    source = pairs(tmp_path, [(200, 150)])
    jpeg(source / "DSC_0009.JPG", 9, (100, 80))
    _, rev = opened(tmp_path, source)
    try:
        assert rev.get_state()["jpg_pequenos"] == 1
    finally:
        rev.close()


def test_no_warning_when_the_nef_is_the_one_used(tmp_path):
    _, rev = opened(tmp_path, pairs(tmp_path, [(200, 150)]), prefer_raw=True)
    try:
        assert "jpg_pequenos" not in rev.get_state()
    finally:
        rev.close()


@pytest.mark.parametrize("suffix", [".NEF", ".JPG"])
def test_a_header_that_cannot_be_read_opens_the_photo_without_warning(
    tmp_path, monkeypatch, suffix
):
    real = inventory.dimensions

    def dimensions(path):
        if path.suffix == suffix:
            raise OSError("x")
        return real(path)

    monkeypatch.setattr(inventory, "dimensions", dimensions)
    _, rev = opened(tmp_path, pairs(tmp_path, [(200, 150)]))
    try:
        state = rev.get_state()
        assert "jpg_pequenos" not in state
        assert [p["readable"] for p in state["photos"]] == [True]
    finally:
        rev.close()


def test_the_unused_nef_is_still_not_read_nor_hashed(tmp_path, monkeypatch):
    source = pairs(tmp_path, [(200, 150), (400, 300)])
    read, developed = [], []
    real_read, real_bytes, real_raw = opening.read_file, Path.read_bytes, inventory.rawpy.imread

    def read_file(path):
        read.append(path.name)
        return real_read(path)

    def read_bytes(path):
        read.append(path.name)
        return real_bytes(path)

    class Header:
        """Only the sizes of the file: anything that unpacks the sensor fails here."""

        def __init__(self, path):
            with real_raw(path) as raw:
                self.sizes = raw.sizes

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def __getattr__(self, name):
            developed.append(name)
            raise AssertionError("leu o sensor")

    monkeypatch.setattr(opening, "read_file", read_file)
    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    monkeypatch.setattr(inventory.rawpy, "imread", Header)
    db, rev = opened(tmp_path, source)
    rev.close()
    assert sorted({n for n in read if n.startswith("DSC_")}) == ["DSC_0000.JPG", "DSC_0001.JPG"]
    assert developed == []
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM entry_notices").fetchone()[0] == 1
        assert conn.execute("SELECT kind FROM sources").fetchall() == [("jpeg",), ("jpeg",)]


def test_stopping_while_the_headers_are_compared_records_nothing(tmp_path, monkeypatch):
    import threading

    cancel = threading.Event()
    real, asked = inventory.dimensions, []

    def dimensions(path):
        asked.append(path.name)
        cancel.set()
        return real(path)

    monkeypatch.setattr(inventory, "dimensions", dimensions)
    source = pairs(tmp_path, [(200, 150), (200, 150)])
    with pytest.raises(session.OpenCancelled):
        opened(tmp_path, source, cancel=cancel)
    assert asked == ["DSC_0000.JPG", "DSC_0000.NEF"]  # the next pair is not even looked at
    assert not (tmp_path / "local" / "fotolote.db").exists()
