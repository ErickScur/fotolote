"""F50: the space estimate counts the pixels of the upright photo, as the recording does."""

from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from fotolote import export, geometry

GEOMETRY = {"rotate_deg": 8, "crop": [0.0, 0.1, 1.0, 0.9]}


def upright_pixels(width, height):
    geo = geometry.normalize(GEOMETRY)
    out = geometry.apply(np.zeros((height, width, 3), np.float32), geo)
    return geo, out.shape[0] * out.shape[1]


def estimated(tmp_path, name, kind, geo):
    export._FRAME_CACHE.clear()
    item = {"sha256": name, "rel_path": name, "kind": kind}
    return export._cropped_pixels(item, tmp_path, geo)


@pytest.mark.parametrize("orientation", [1, 3, 6, 8])
def test_jpeg_estimate_of_a_turned_and_cut_photo_matches_the_recording(tmp_path, orientation):
    exif = Image.Exif()
    exif[274] = orientation
    name = f"o{orientation}.jpg"
    Image.new("RGB", (600, 400), (90, 90, 90)).save(tmp_path / name, exif=exif)
    geo, real = upright_pixels(*((400, 600) if orientation in (6, 8) else (600, 400)))
    assert estimated(tmp_path, name, "jpeg", geo) == real


@pytest.mark.parametrize("flip", [0, 3, 5, 6])
def test_nef_estimate_of_a_turned_and_cut_photo_is_upright(tmp_path, monkeypatch, flip):
    class Raw:
        sizes = SimpleNamespace(raw_width=600, raw_height=400, flip=flip)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(export.rawpy, "imread", lambda path: Raw())
    geo, real = upright_pixels(*((400, 600) if flip in (5, 6) else (600, 400)))
    assert estimated(tmp_path, f"f{flip}.nef", "nef", geo) == real
