import json
import math
from unittest.mock import MagicMock

import numpy as np
import pytest
import rawpy
from PIL import Image, ImageCms
from PIL.TiffImagePlugin import IFDRational

from fotolote import features, tone
from fotolote.features import exposure, linear_thumbnail, measure


def lin(value):
    c = value / 255
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def write(
    path, pixels, *, tags=None, srgb=True, icc=False, orientation=None, fmt="JPEG", quality=95
):
    """Synthetic JPEG with controlled EXIF; `tags` maps Exif IFD ids to values."""
    image = Image.fromarray(np.asarray(pixels, dtype=np.uint8))
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON", "Z 6"
    if orientation:
        exif[274] = orientation
    sub = exif.get_ifd(34665)
    if srgb:
        sub[40961] = 1
    sub.update(tags or {})
    extra = {"icc_profile": ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()}
    image.save(path, fmt, exif=exif, quality=quality, subsampling=0, **(extra if icc else {}))
    return path


def solid(value, shape=(48, 64)):
    return np.full((*shape, 3), value, dtype=np.uint8)


def test_gray_119_is_linear_018(tmp_path):
    path = write(tmp_path / "a.jpg", solid(119))
    thumb = linear_thumbnail(path, "jpeg")
    assert thumb.dtype == np.float32
    assert thumb.shape == (48, 64, 3)
    assert thumb.mean() == pytest.approx(0.1845, abs=0.01)
    m = measure(path, "jpeg")
    for key in ("q10", "q50", "q90", "q99", "center"):
        assert m[key] == pytest.approx(0.1845, abs=0.01)
    assert m["dark"] == 0
    assert m["clip"] == 0
    assert m["chroma"] == [pytest.approx(0, abs=0.02)] * 2
    assert m["scene_ev"] is None


# LEITURA-UNICA-BEGIN
def test_thumbnail_from_bytes_already_read_equals_thumbnail_from_path(tmp_path):
    """Opening reads each file once: the same bytes give the hash and the thumbnail."""
    import io

    path = write(tmp_path / "a.jpg", solid(119, (48, 64)), orientation=6)
    from_path = linear_thumbnail(path, "jpeg")
    from_bytes = linear_thumbnail(io.BytesIO(path.read_bytes()), "jpeg")
    assert np.array_equal(from_path, from_bytes)


def test_nef_thumbnail_from_bytes_hands_the_stream_to_rawpy(monkeypatch):
    import io

    raw = MagicMock()
    raw.__enter__.return_value = raw
    raw.postprocess.return_value = np.full((300, 200, 3), 32768, dtype=np.uint16)
    imread = MagicMock(return_value=raw)
    monkeypatch.setattr("fotolote.features.rawpy.imread", imread)
    stream = io.BytesIO(b"synthetic")
    assert linear_thumbnail(stream, "nef", size=64).shape[2] == 3
    assert imread.call_args.args[0] is stream


# LEITURA-UNICA-END


def test_thumbnail_limits_size_and_applies_orientation_once(tmp_path):
    path = write(tmp_path / "a.jpg", solid(119, (48, 64)), orientation=6)
    assert linear_thumbnail(path, "jpeg").shape == (64, 48, 3)
    small = linear_thumbnail(path, "jpeg", size=32)
    assert max(small.shape[:2]) <= 32
    assert small.shape[0] > small.shape[1]


def test_quantiles_ordered_rounded_and_dark_clip_fractions(tmp_path):
    pixels = solid(10)
    pixels[:, :32] = 255
    m = measure(write(tmp_path / "a.jpg", pixels), "jpeg")
    assert m["dark"] == pytest.approx(0.5, abs=0.05)
    assert m["clip"] == pytest.approx(0.5, abs=0.05)
    assert m["q10"] <= m["q50"] <= m["q90"] <= m["q99"]
    assert m["q99"] == pytest.approx(1.0, abs=0.01)
    assert all(m[k] == round(m[k], 4) for k in ("q10", "q50", "q90", "q99", "center"))


def test_center_uses_central_half(tmp_path):
    pixels = solid(40)
    pixels[16:32, 16:48] = 200
    m = measure(write(tmp_path / "a.jpg", pixels), "jpeg")
    assert m["center"] == pytest.approx(lin(200), abs=0.03)
    assert m["q50"] == pytest.approx(lin(40), abs=0.02)


def test_chroma_is_log_ratio_over_green(tmp_path):
    m = measure(write(tmp_path / "a.jpg", solid([200, 100, 50])), "jpeg")
    assert m["chroma"][0] == pytest.approx(math.log2(lin(200) / lin(100)), abs=0.1)
    assert m["chroma"][1] == pytest.approx(math.log2(lin(50) / lin(100)), abs=0.1)


def test_chroma_ignores_extreme_pixels_and_falls_back_to_all(tmp_path):
    pixels = solid([200, 100, 50])
    pixels[:, :32] = 255
    assert measure(write(tmp_path / "a.jpg", pixels), "jpeg")["chroma"][0] == pytest.approx(
        math.log2(lin(200) / lin(100)), abs=0.1
    )
    dark = measure(write(tmp_path / "b.jpg", solid(0)), "jpeg")
    assert dark["chroma"] == [pytest.approx(0, abs=0.1)] * 2


def test_exposure_fields_and_scene_ev(tmp_path):
    tags = {
        34855: 400,
        33434: 0.01,
        33437: 4.0,
        37385: 25,
        37521: "05",
        36867: "2026:01:01 12:00:00",
    }
    path = write(tmp_path / "a.jpg", solid(119), tags=tags)
    assert exposure(path) == {
        "iso": 400,
        "time": pytest.approx(0.01),
        "aperture": 4.0,
        "flash": True,
        "subsec": "05",
    }
    m = measure(path, "jpeg")
    assert {"iso", "time", "aperture", "flash", "subsec"} <= m.keys()
    assert m["scene_ev"] == pytest.approx(math.log2(m["q50"] * 16 / (0.01 * 4)), abs=0.01)


def test_exposure_missing_fields_are_none_and_flash_off(tmp_path):
    bare = write(tmp_path / "a.jpg", solid(119))
    assert exposure(bare) == {k: None for k in ("iso", "time", "aperture", "flash", "subsec")}
    off = write(tmp_path / "b.jpg", solid(119), tags={37385: 24})
    assert exposure(off)["flash"] is False
    partial = write(tmp_path / "c.jpg", solid(119), tags={34855: 100, 33437: 4.0})
    assert measure(partial, "jpeg")["scene_ev"] is None


def test_icc_without_exif_declaration_is_accepted(tmp_path):
    path = write(tmp_path / "a.jpg", solid(119), srgb=False, icc=True)
    assert measure(path, "jpeg")["q50"] == pytest.approx(0.1845, abs=0.01)


def test_mpo_first_frame(tmp_path):
    path = write(tmp_path / "a.mpo", solid(119), fmt="MPO")
    assert linear_thumbnail(path, "jpeg").shape == (48, 64, 3)


def test_unknown_color_is_rejected(tmp_path):
    path = write(tmp_path / "a.jpg", solid(119), srgb=False)
    with pytest.raises(ValueError):
        linear_thumbnail(path, "jpeg")
    with pytest.raises(ValueError):
        measure(path, "jpeg")


def test_nef_uses_linear_half_size_rawpy(tmp_path, monkeypatch):
    raw = MagicMock()
    raw.__enter__.return_value = raw
    raw.postprocess.return_value = np.full((300, 200, 3), 32768, dtype=np.uint16)
    imread = MagicMock(return_value=raw)
    monkeypatch.setattr("fotolote.features.rawpy.imread", imread)
    path = tmp_path / "a.nef"
    path.write_bytes(b"synthetic")
    thumb = linear_thumbnail(path, "nef", size=64)
    assert str(imread.call_args.args[0]) == str(path)
    kwargs = raw.postprocess.call_args.kwargs
    assert kwargs["half_size"] is True
    assert kwargs["use_camera_wb"] is True
    assert kwargs["use_auto_wb"] is False
    assert kwargs["no_auto_bright"] is True
    assert kwargs["output_bps"] == 16
    assert kwargs["gamma"] == (1, 1)
    assert kwargs["output_color"] == rawpy.ColorSpace.sRGB
    assert "user_flip" not in kwargs
    assert thumb.dtype == np.float32
    assert max(thumb.shape[:2]) <= 64
    assert thumb.shape[0] > thumb.shape[1]
    assert thumb.mean() == pytest.approx(32768 / 65535, abs=0.01)


def test_zero_over_zero_exposure_time_is_none(tmp_path):
    path = write(
        tmp_path / "a.jpg", solid(119), tags={33434: IFDRational(0, 0), 34855: 100, 33437: 4.0}
    )
    assert exposure(path)["time"] is None
    m = measure(path, "jpeg")
    assert m["scene_ev"] is None
    json.dumps(m, allow_nan=False)


def test_non_finite_exposure_numbers_are_none(tmp_path):
    path = write(tmp_path / "a.jpg", solid(119), tags={33437: IFDRational(1, 0), 34855: 100})
    assert exposure(path)["aperture"] is None


def test_reduction_averages_in_linear_light(tmp_path):
    board = (np.indices((64, 64)).sum(axis=0) % 2 * 255).astype(np.uint8)
    path = write(tmp_path / "a.jpg", np.stack([board] * 3, axis=2), quality=100)
    thumb = linear_thumbnail(path, "jpeg", size=16)
    assert max(thumb.shape[:2]) <= 16
    assert thumb.mean() == pytest.approx(0.5, abs=0.05)  # gamma-space averaging gives about 0.21


def test_lit_quantiles_ignore_the_black_background(tmp_path):
    pixels = solid(0)
    pixels[:, 40:] = 119
    m = measure(write(tmp_path / "a.jpg", pixels), "jpeg")
    assert m["lit50"] == pytest.approx(0.1845, abs=0.02)
    assert m["lit90"] == pytest.approx(0.1845, abs=0.02)
    assert m["q50"] < 0.01 < m["lit50"]
    assert all(m[k] == round(m[k], 4) for k in ("lit50", "lit90"))
    json.dumps(m, allow_nan=False)


def test_lit_quantiles_fall_back_on_a_black_frame(tmp_path):
    m = measure(write(tmp_path / "a.jpg", solid(0)), "jpeg")
    assert m["lit50"] == m["q50"]
    assert m["lit90"] == m["q90"]
    uniform = measure(write(tmp_path / "b.jpg", solid(119)), "jpeg")
    assert uniform["lit50"] == pytest.approx(uniform["q50"], abs=1e-3)


# ---------------------------------------------------------------- F22: subject measure


def frame(background, shape=(60, 80)):
    return np.full((*shape, 3), background, dtype=np.float32)


def with_block(background, value, box=(15, 45, 24, 56), shape=(60, 80)):
    thumb = frame(background, shape)
    y0, y1, x0, x1 = box
    thumb[y0:y1, x0:x1] = value
    return thumb


def test_subject_ignores_a_blown_background_and_reports_the_backlight():
    got = features.subject(with_block(0.95, 0.08))
    assert got["subject"] == pytest.approx(0.08, abs=0.005)
    assert got["subject_hi"] == pytest.approx(0.08, abs=0.005)
    assert got["subject_kind"] == "centro"
    assert got["backlight"] > 0.5
    assert 0.2 < got["subject_share"] < 0.9


def test_subject_ignores_the_black_stage_and_reports_a_small_share():
    got = features.subject(with_block(0.0, 0.1, box=(26, 34, 35, 45)))
    assert got["subject"] == pytest.approx(0.1, abs=0.005)
    assert got["backlight"] == 0.0
    assert got["subject_share"] < tone.UNCERTAIN_SHARE


def test_subject_that_is_itself_blown_is_measured_as_bright():
    got = features.subject(with_block(0.2, 0.97, box=(10, 50, 16, 64)))
    assert got["subject"] > 0.9
    assert got["backlight"] == 0.0
    whole = features.subject(frame(0.97))
    assert whole["subject"] > 0.9 and whole["backlight"] == 0.0


def test_subject_of_a_black_frame_is_none():
    got = features.subject(frame(0.0))
    assert got["subject"] is None and got["subject_hi"] is None
    assert got["subject_share"] == 0.0 and got["backlight"] == 0.0


def test_subject_uses_the_largest_valid_face_box():
    thumb = with_block(0.95, 0.05)
    thumb[5:15, 60:70] = 0.3
    boxes = [
        {"x": 60 / 80, "y": 5 / 60, "w": 10 / 80, "h": 10 / 60, "score": 0.9},
        {"x": 0.0, "y": 0.0, "w": 0.01, "h": 0.01},
        {"x": "ruim"},
        "lixo",
    ]
    got = features.subject(thumb, boxes)
    assert got["subject_kind"] == "rosto"
    assert got["subject"] == pytest.approx(0.3, abs=0.005)
    assert got["subject_share"] == 1.0
    assert features.subject(thumb, [{"x": "ruim"}])["subject_kind"] == "centro"


def test_subject_is_deterministic_rounded_and_never_mutates():
    thumb = with_block(0.6, 0.12)
    before = thumb.copy()
    first, second = features.subject(thumb), features.subject(thumb)
    assert first == second
    assert np.array_equal(thumb, before)
    json.dumps(first, allow_nan=False)
    for key in ("subject", "subject_hi", "subject_share", "backlight"):
        assert first[key] == round(first[key], 4)


def test_measure_carries_the_subject_and_can_reuse_a_thumbnail(tmp_path, monkeypatch):
    pixels = np.full((60, 80, 3), 250, dtype=np.uint8)
    pixels[15:45, 24:56] = 80
    path = write(tmp_path / "contraluz.jpg", pixels, tags={34855: 800, 33434: 0.01, 33437: 4.0})
    m = measure(path, "jpeg")
    assert m["subject"] == pytest.approx(lin(80), abs=0.01)
    assert m["backlight"] > 0.5 and m["subject_kind"] == "centro"
    assert m["lit50"] > 0.5  # the scene median sits on the background, the subject does not
    thumb = linear_thumbnail(path, "jpeg")
    stats = features.frame_stats(thumb)
    assert {k: m[k] for k in stats} == stats
    monkeypatch.setattr(features, "linear_thumbnail", lambda *a, **k: pytest.fail("leu de novo"))
    assert measure(path, "jpeg", thumb=thumb) == m


def test_f22_repair_frame_stats_ignore_non_finite_pixels():
    thumb = with_block(0.1, 0.2)
    clean = features.frame_stats(thumb)
    for bad in (np.nan, np.inf, -np.inf):
        dirty = thumb.copy()
        dirty[2:4, 2:4] = bad
        stats = features.frame_stats(dirty)
        json.dumps(stats, allow_nan=False)
        assert stats["subject"] == clean["subject"]
        assert stats["q50"] == pytest.approx(clean["q50"], abs=0.01)


# E1-IMAGEM-BEGIN
def _old_shrink(pixels, size):
    step = math.ceil(max(pixels.shape[:2]) / size)
    if step < 2:
        return pixels
    h, w = (n // step * step for n in pixels.shape[:2])
    return pixels[:h, :w].reshape(h // step, step, w // step, step, 3).mean(axis=(1, 3))


def _spy_draft(monkeypatch):
    from PIL.JpegImagePlugin import JpegImageFile

    sizes, real = [], JpegImageFile.draft

    def spy(self, mode, size, *args, **kwargs):
        result = real(self, mode, size, *args, **kwargs)
        sizes.append(self.size)
        return result

    monkeypatch.setattr(JpegImageFile, "draft", spy)
    return sizes


def noisy(shape, seed=5):
    rng = np.random.default_rng(seed)
    base = np.linspace(20, 230, shape[1])[None, :, None] + rng.normal(0, 25, (*shape, 3))
    return np.clip(base, 0, 255).astype(np.uint8)


def test_e1_eight_bit_table_is_exactly_decode_for_every_value():
    every = np.arange(256, dtype=np.uint8).reshape(16, 16, 1).repeat(3, axis=2)
    for sample in (every, noisy((37, 53))):
        expected = features.decode(sample.astype(np.float32) / 255).astype(np.float32)
        got = features.linearize8(sample)
        assert got.dtype == np.float32 and got.shape == sample.shape
        assert np.array_equal(got, expected)


def test_e1_linear_reduction_of_an_8bit_image_is_decode_then_block_mean():
    pixels = noisy((123, 181))
    image = Image.fromarray(pixels)
    linear = features.decode(pixels.astype(np.float32) / 255)
    for size in (200, 181, 90, 60, 36):
        expected = _old_shrink(linear, size)
        got = features.linear_reduced(image, size)
        assert got.dtype == np.float32 and got.shape == expected.shape
        assert np.allclose(got, expected, atol=2e-6)


def test_e1_shrink_keeps_the_shape_and_values_of_the_block_mean():
    pixels = np.random.default_rng(2).random((101, 157, 3), dtype=np.float32)
    for size in (16, 50, 78, 157, 400):
        expected = _old_shrink(pixels, size)
        got = features.shrink(pixels, size)
        assert got.shape == expected.shape
        assert np.allclose(got, expected, atol=1e-6)


def test_e1_draft_box_follows_the_shape_of_the_photo():
    assert features.draft_box((6000, 4000), 1024) == (1024, 683)
    assert features.draft_box((4000, 6000), 1024) == (683, 1024)
    assert features.draft_box((300, 300), 1024) == (1024, 1024)
    for width, height, target in ((6000, 4000, 1024), (5568, 3712, 1024), (4000, 3000, 300)):
        box = features.draft_box((width, height), target)
        scale = min(width // box[0], height // box[1])
        reduced = max(a for a in (1, 2, 4, 8) if a <= scale)
        assert max(-(-width // reduced), -(-height // reduced)) >= target


def test_e1_thumbnail_of_a_wide_photo_decodes_only_what_it_needs(tmp_path, monkeypatch):
    path = write(tmp_path / "a.jpg", noisy((1600, 2400)), quality=90)
    sizes = _spy_draft(monkeypatch)
    thumb = linear_thumbnail(path, "jpeg", size=64)
    assert sizes == [(300, 200)]  # a square box stopped at 600x400
    assert thumb.shape == (40, 60, 3) and thumb.dtype == np.float32
    reference = features.decode(np.asarray(Image.open(path), dtype=np.float32) / 255)
    # the decoder's 1/8 scale averages this heavy noise in gamma: a little darker (D-P6)
    assert np.abs(thumb.mean(axis=(0, 1)) - reference.mean(axis=(0, 1))).max() < 0.015


# E1-IMAGEM-END
