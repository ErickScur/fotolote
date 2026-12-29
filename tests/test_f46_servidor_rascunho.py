"""F46/C12: the slider draft is light, lives only in memory and writes nothing to disk."""

import io

import numpy as np
import pytest
from PIL import Image
from test_preview import make_synthetic_jpeg
from test_web import _open_big, request, running_server  # noqa: F401  (fixture)

from fotolote import preview, tone

NOISY = {**tone.neutral(), "exposure_ev": 0.5, "denoise": 0.6, "sharpen": 0.8}


def photo(tmp_path, name="a.jpg", level=110):
    source = tmp_path / "origem"
    source.mkdir(exist_ok=True)
    return source, make_synthetic_jpeg(source / name, rgb=(level, 95, 80))


def draft(cache, source, sha, controls, name="a.jpg"):
    return cache.read_preview(source, name, "jpeg", sha, controls=controls, draft=True)


def test_draft_is_a_jpeg_in_memory_without_noise_reduction_or_sharpening(tmp_path):
    source, sha = photo(tmp_path)
    cache = preview.ProxyCache(tmp_path / "cache")
    path, data = draft(cache, source, sha, NOISY)
    assert path is None and not (tmp_path / "cache").exists()
    plain = draft(cache, source, sha, {**NOISY, "denoise": 0.0, "sharpen": 0.0})[1]
    assert data == plain
    with Image.open(io.BytesIO(data)) as image:
        assert image.size == (400, 300) and image.info["icc_profile"]
        dark = np.asarray(draft_image(cache, source, sha, {**NOISY, "exposure_ev": -0.5}))
        assert np.asarray(image.convert("RGB")).mean() > dark.mean() + 10


def draft_image(cache, source, sha, controls):
    return Image.open(io.BytesIO(draft(cache, source, sha, controls)[1])).convert("RGB")


def test_draft_refuses_a_changed_original(tmp_path):
    source, sha = photo(tmp_path)
    make_synthetic_jpeg(source / "a.jpg", rgb=(10, 20, 30))
    with pytest.raises(ValueError):
        draft(preview.ProxyCache(tmp_path / "cache"), source, sha, NOISY)


def test_drafts_of_many_photos_keep_a_bounded_number_of_pictures_in_memory(tmp_path):
    cache = preview.ProxyCache(tmp_path / "cache")
    for number in range(preview.BASE_ENTRIES + 3):
        source, sha = photo(tmp_path, f"{number}.jpg", 40 + 12 * number)  # all different
        draft(cache, source, sha, NOISY, f"{number}.jpg")
    assert len(cache._bases) == preview.BASE_ENTRIES
    assert sum(b.nbytes for b in cache._bases.values()) <= preview.BASE_MAX_BYTES
    assert not (tmp_path / "cache").exists()


def test_dragging_adds_no_file_and_releasing_adds_the_full_preview(running_server):  # noqa: F811
    server, tmp_path = running_server
    sid, pid = _open_big(server, tmp_path)
    url = f"{server.base_url}/api/sessions/{sid}/preview/{pid}"
    before = set(server.cache_dir.glob("*"))

    def post(body):
        code, _, data = request(url, "POST", server.token, body)
        return code, data

    for ev in (0.1, 0.2, 0.3):
        code, data = post({"controls": {"exposure_ev": ev}, "ultimo_vale": True})
        assert code == 200 and data.startswith(b"\xff\xd8")
    assert set(server.cache_dir.glob("*")) == before
    assert post({"controls": {"exposure_ev": 0.3}})[0] == 200
    assert len(set(server.cache_dir.glob("*")) - before) == 1
