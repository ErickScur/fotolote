"""F30: manual detail (noise and sharpening) on synthetic pictures, measured effects only."""

import hashlib
import io
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
from PIL import Image

from fotolote import alerts, archive, detail, export, geometry, presets, preview, session, tone, web
from fotolote.develop import encode

# DETALHE-BEGIN: old recipes keep their pixels


def scene():
    rng = np.random.default_rng(30)
    ramp = np.linspace(0.0, 1.0, 96, dtype=np.float32)
    img = np.repeat(ramp[None, :, None], 64, 0).repeat(3, 2)
    img = img * np.array([1.0, 0.8, 0.6], np.float32)
    img[20:40, 30:60] = (0.05, 0.3, 0.7)
    img = img + rng.normal(0, 0.03, img.shape).astype(np.float32)
    img[:8, :8] = 0.0
    return np.clip(img, 0, 1).astype(np.float32)


OLD_RECIPES = {
    "neutra": {},
    "auto": {
        "exposure_ev": 1.0,
        "shadows": 0.3,
        "highlights": 0.4,
        "denoise": 0.3333,
        "sharpen": 0.2,
    },
    "sharpen1": {"sharpen": 1.0},
    "denoise05": {"denoise": 0.5},
    "bw": {"bw": True, "denoise": 0.2, "sharpen": 0.3},
    "geom": {
        "denoise": 0.25,
        "sharpen": 0.3,
        "geometry": {"rotate_deg": 3.0, "crop": [0.1, 0.1, 0.9, 0.9]},
    },
    "wb": {"wb": {"mode": "manual", "gains": [1.3, 1.0, 0.7]}, "temperature": 0.5, "sharpen": 0.3},
    "extremos": {
        "exposure_ev": 3.0,
        "shadows": 1.0,
        "highlights": -1.0,
        "whites": 1.0,
        "blacks": -1.0,
        "temperature": -1.0,
        "denoise": 0.5,
        "sharpen": 1.0,
    },
}
# generated on Windows by the code of commit 97c7ac9 (before F30), 8-bit pixels of this scene
OLD_HASHES = {
    "neutra": "c2c06f53cb12c71e43044e0cdcdda66ea8fa3650cfbad8dae194b6f6db9f8c62",
    "auto": "9d88995c4b569f69b58df36cc7b716012e46a62f0aaa25b19ae330cbadf810d1",
    "sharpen1": "8a0c5d8e5304dd8f4e3524e8c00291ed89a97a401f2316f63b91fa1e35202362",
    "denoise05": "18de98a8ddf2e8b8152a23891dee1676a21978261efa7de68a29916f88a271f4",
    "bw": "3d1eaf5ac7d21a53f4c438acf275aefa42ca1f0e887bcfa0961f668639d2ddee",
    "geom": "bef6f575330eea92df69f91c1affb871e0e83761b6f6003ebfe3740b3adccf31",
    "wb": "e8fff7feb59ba4ccd8c2f986d79225fb431362255a608cc675621a9ab2985190",
    "extremos": "fa75b06d1cfb0cfd90f622956df337861124c9eaeed2f76eb8075cdd610909b2",
}


def _controls(name):
    return tone.normalize_controls({**tone.neutral(), **OLD_RECIPES[name]})


def _frozen_apply(linear, controls):
    """`tone.apply` of commit 97c7ac9, copied: exact on every platform."""
    x = np.asarray(linear, dtype=np.float32) * np.asarray(controls["wb"]["gains"], np.float32)
    temperature = float(controls.get("temperature", 0.0))
    if temperature != 0.0:
        gains = [2 ** (tone.TEMP_EV * temperature), 1.0, 2 ** (-tone.TEMP_EV * temperature)]
        x = x * np.array(gains, dtype=np.float32)
    x = x * np.float32(2 ** controls["exposure_ev"])
    y = x @ tone.LUMA
    ratio = tone.curve(
        np.maximum(y, 0),
        controls["shadows"],
        controls["highlights"],
        whites=float(controls.get("whites", 0.0)),
        blacks=float(controls.get("blacks", 0.0)),
    )
    x = tone.scale(x, (ratio / np.maximum(y, 1e-6)).astype(np.float32))
    d = controls["denoise"]
    if d > 0:
        y = x @ tone.LUMA
        chroma = x - y[..., None]
        smooth = np.stack([tone.blur(chroma[..., c], 1.5) for c in range(3)], axis=-1)
        chroma = (1 - d) * chroma + d * smooth
        y = (1 - 0.3 * d) * y + 0.3 * d * tone.blur(y, 0.8)
        x = (y[..., None] + chroma).astype(np.float32)
    if controls["sharpen"] > 0:
        y = x @ tone.LUMA
        delta = controls["sharpen"] * np.clip(y - tone.blur(y, 1.0), -0.05, 0.05)
        x = tone.scale(x, ((y + delta) / np.maximum(y, 1e-6)).astype(np.float32))
    if controls.get("bw", False):
        mono = x @ tone.LUMA
        x = np.stack([mono, mono, mono], axis=-1)
    return np.clip(x, 0, 1).astype(np.float32)


@pytest.mark.parametrize("name", OLD_RECIPES)
def test_old_recipe_is_exactly_the_old_calculation(name):
    controls = _controls(name)
    assert "detail" not in controls
    picture = geometry.apply(scene(), controls.get("geometry"))
    assert np.array_equal(tone.apply(picture, controls), _frozen_apply(picture, controls))


@pytest.mark.skipif(sys.platform != "win32", reason="resumos gerados no Windows antes da F30")
@pytest.mark.parametrize("name", OLD_RECIPES)
def test_old_recipe_keeps_the_recorded_pixels(name):
    controls = _controls(name)
    picture = geometry.apply(scene(), controls.get("geometry"))
    image = encode(tone.apply(picture, controls))
    assert hashlib.sha256(image.tobytes()).hexdigest() == OLD_HASHES[name]


# ------------------------------------------------------------------------------ the recipe

SHARPEN = {"amount": 0.6, "radius": 1.0, "detail": 0.25, "mask": 0.0}
LUMA = {"amount": 0.8, "detail": 0.5, "contrast": 0.0}
COLOR = {"amount": 0.8, "detail": 0.5, "smooth": 0.5}


def recipe(auto_noise=0.0, auto_sharp=0.0, /, **families):
    raw = {**tone.neutral(), "denoise": auto_noise, "sharpen": auto_sharp}
    if families:
        raw["detail"] = {"v": 1, **families}
    return tone.normalize_controls(raw)


def test_partial_family_gets_the_defaults_and_out_of_range_is_clamped():
    got = recipe(sharpen={"amount": 7, "radius": 0.1}, color={})["detail"]
    assert got["v"] == 1 and "luma" not in got
    assert got["sharpen"] == {**tone.DETAIL_DEFAULTS["sharpen"], "amount": 1.0, "radius": 0.5}
    assert got["color"] == tone.DETAIL_DEFAULTS["color"]
    assert recipe(sharpen={"radius": 9})["detail"]["sharpen"]["radius"] == 3.0


@pytest.mark.parametrize("block", [None, {}, {"v": 1}, {"v": 1, "luma": None}])
def test_block_without_manual_family_disappears(block):
    got = tone.normalize_controls({**tone.neutral(), "detail": block})
    assert got == tone.normalize_controls(tone.neutral()) and "detail" not in got


def test_normalize_is_stable_and_does_not_mutate_the_input():
    raw = {**tone.neutral(), "detail": {"v": 1, "luma": {"amount": 0.123456}}}
    kept = json.dumps(raw)
    once = tone.normalize_controls(raw)
    assert tone.normalize_controls(once) == once and json.dumps(raw) == kept


@pytest.mark.parametrize(
    "block",
    [
        [],
        "x",
        {"v": 2, "luma": {}},
        {"v": True, "luma": {}},
        {"v": "1"},
        {"v": 1, "outra": {}},
        {"v": 1, "luma": []},
        {"v": 1, "luma": {"outra": 1}},
        {"v": 1, "luma": {"radius": 1}},
        {"v": 1, "luma": {"amount": True}},
        {"v": 1, "luma": {"amount": None}},
        {"v": 1, "luma": {"amount": "1"}},
        {"v": 1, "luma": {"amount": float("nan")}},
        {"v": 1, "sharpen": {"radius": float("inf")}},
    ],
)
def test_bad_detail_block_is_refused(block):
    with pytest.raises(ValueError):
        tone.normalize_controls({**tone.neutral(), "detail": block})


def test_without_detail_removes_only_the_block():
    full = recipe(0.2, luma=LUMA)
    assert tone.without_detail(full) == recipe(0.2)
    assert "detail" in full


# ------------------------------------------------------------------------------ the filters


def noisy(seed=1, level=0.2, luma=0.02, color=0.02, size=(96, 96)):
    """Flat grey with independent luminance and colour grain."""
    rng = np.random.default_rng(seed)
    img = np.full((*size, 3), level, np.float32)
    img += rng.normal(0, luma, size).astype(np.float32)[..., None]
    grain = rng.normal(0, color, (*size, 3)).astype(np.float32)
    img += grain - (grain @ tone.LUMA)[..., None]
    return np.clip(img, 0, 1)


def step(low=0.1, high=0.5, size=(64, 64), soft=0.0):
    img = np.full((*size, 3), low, np.float32)
    img[:, size[1] // 2 :] = high
    if soft:
        img = tone.blur(img, soft)
    return img


def wave(period, amplitude=0.04, level=0.25, size=(64, 96)):
    x = np.arange(size[1], dtype=np.float32)
    row = level + amplitude * np.sin(2 * np.pi * x / period)
    return np.repeat(np.repeat(row[None, :, None], size[0], 0), 3, 2).astype(np.float32)


def luma(img):
    return (img @ tone.LUMA)[12:-12, 12:-12]


def chroma(img):
    return (img - (img @ tone.LUMA)[..., None])[12:-12, 12:-12]


def run(img, **families):
    return tone.apply(img, recipe(**families))


def test_manual_zero_has_no_effect_at_all():
    img = noisy()
    zero = {k: {"amount": 0.0} for k in ("sharpen", "luma", "color")}
    assert np.array_equal(run(img, **zero), tone.apply(img, recipe()))


def manual(img, auto_noise, auto_sharp, **families):
    return tone.apply(img, recipe(auto_noise, auto_sharp, **families))


def test_absent_family_uses_the_old_automatic_part():
    img = noisy()
    old = tone.apply(img, recipe(0.4))
    assert np.array_equal(manual(img, 0.4, 0.6, sharpen={"amount": 0.0}), old)
    sharp = tone.apply(img, recipe(0.0, 0.6))
    zero = {"amount": 0.0}
    np.testing.assert_allclose(manual(img, 0.4, 0.6, luma=zero, color=zero), sharp, atol=1e-6)
    # colour manual at zero: the automatic grain part stays, the automatic colour part leaves
    got = manual(img, 0.4, 0.0, color=zero)
    np.testing.assert_allclose(chroma(got), chroma(img), atol=1e-6)
    np.testing.assert_allclose(luma(got), luma(old), atol=1e-6)
    got = manual(img, 0.4, 0.0, luma=zero)
    np.testing.assert_allclose(luma(got), luma(img), atol=1e-6)
    np.testing.assert_allclose(chroma(got), chroma(old), atol=1e-6)


def test_automatic_part_is_the_old_one_in_black_and_white_of_saturated_colour():
    rng = np.random.default_rng(1)
    img = np.empty((64, 64, 3), np.float32)
    img[:, :32], img[:, 32:] = (0.02, 0.0, 0.0), (0.0, 0.0, 0.6)
    img = np.clip(img + rng.normal(0, 0.01, img.shape), 0, 1).astype(np.float32)
    old = tone.normalize_controls({**recipe(0.6), "bw": True})
    new = tone.normalize_controls({**old, "detail": {"sharpen": {"amount": 0.0}}})
    np.testing.assert_allclose(tone.apply(img, new), tone.apply(img, old), atol=1e-6)


def test_luma_amount_lowers_grain():
    img = noisy()
    little = run(img, luma={**LUMA, "amount": 0.3})
    much = run(img, luma=LUMA)
    assert luma(much).std() < luma(little).std() < luma(img).std()
    assert luma(much).std() < 0.6 * luma(img).std()


def test_luma_detail_keeps_more_texture():
    img = wave(8, amplitude=0.03)
    soft = run(img, luma={**LUMA, "detail": 0.1})
    keep = run(img, luma={**LUMA, "detail": 0.9})
    assert luma(keep).std() > 1.3 * luma(soft).std()


def test_luma_contrast_gives_back_local_variation():
    img = noisy()

    def local(picture):
        plane = luma(picture)
        return plane[:64, :64].reshape(16, 4, 16, 4).mean(axis=(1, 3)).std()

    flat = run(img, luma={**LUMA, "detail": 0.0})
    firm = run(img, luma={**LUMA, "detail": 0.0, "contrast": 1.0})
    assert local(firm) > 1.15 * local(flat)


def test_color_amount_lowers_color_grain_and_keeps_luminance():
    img = noisy()
    little = run(img, color={**COLOR, "amount": 0.3})
    much = run(img, color=COLOR)
    assert chroma(much).std() < chroma(little).std() < chroma(img).std()
    assert chroma(much).std() < 0.5 * chroma(img).std()
    np.testing.assert_allclose(luma(much), luma(img), atol=2e-3)


def color_edge():
    img = np.full((64, 64, 3), 0.2, np.float32)
    img[:, 32:] = (0.3, 0.172, 0.2)
    return img


def test_color_detail_protects_color_edges():
    img = color_edge()

    def bleed(picture):
        return np.abs(picture[32, 26:38] - img[32, 26:38]).max()

    low = run(img, color={**COLOR, "amount": 1.0, "detail": 0.0})
    high = run(img, color={**COLOR, "amount": 1.0, "detail": 1.0})
    assert bleed(high) < 0.5 * bleed(low)


def test_color_smooth_reaches_larger_stains():
    rng = np.random.default_rng(5)
    stains = rng.normal(0, 0.03, (24, 24, 3)).astype(np.float32).repeat(5, 0).repeat(5, 1)
    stains -= (stains @ tone.LUMA)[..., None]
    img = np.clip(0.2 + stains, 0, 1).astype(np.float32)
    small = run(img, color={**COLOR, "amount": 1.0, "smooth": 0.0, "detail": 0.2})
    large = run(img, color={**COLOR, "amount": 1.0, "smooth": 1.0, "detail": 0.2})
    assert chroma(large).std() < 0.75 * chroma(small).std()


def slope(picture):
    return np.abs(np.diff(picture[32, :, 1])).max()


def test_sharpen_amount_raises_edge_slope():
    img = step(soft=1.0)
    little = run(img, sharpen={**SHARPEN, "amount": 0.2})
    much = run(img, sharpen=SHARPEN)
    assert slope(much) > slope(little) > slope(img)


def test_sharpen_radius_reaches_coarser_structure():
    img = wave(20, amplitude=0.02)
    fine = run(img, sharpen={**SHARPEN, "radius": 0.5})
    coarse = run(img, sharpen={**SHARPEN, "radius": 3.0})
    assert luma(coarse).std() > 1.2 * luma(fine).std()


def test_sharpen_detail_boosts_fine_texture_more():
    img = wave(4, amplitude=0.01)
    low = run(img, sharpen={**SHARPEN, "detail": 0.0})
    high = run(img, sharpen={**SHARPEN, "detail": 1.0})
    assert luma(high).std() > 1.15 * luma(low).std()


def overshoot(picture, img):
    return max(float(picture.max() - img.max()), float(img.min() - picture.min()))


def test_sharpen_halo_is_limited_and_grows_with_detail():
    img = step(0.1, 0.6)
    low = run(img, sharpen={**SHARPEN, "amount": 1.0, "detail": 0.0})
    high = run(img, sharpen={**SHARPEN, "amount": 1.0, "detail": 1.0})
    assert 0 < overshoot(low, img) < overshoot(high, img) < 0.2
    assert overshoot(low, img) < 0.05


def test_sharpen_mask_spares_flat_areas_and_keeps_edges():
    img = noisy(color=0.0, luma=0.01)
    img[:, 48:] += 0.3
    open_ = run(img, sharpen={**SHARPEN, "mask": 0.0})
    masked = run(img, sharpen={**SHARPEN, "mask": 0.6})
    flat = (slice(8, -8), slice(8, 36))
    changed = np.abs(masked[flat] - img[flat]).mean()
    assert changed < 0.25 * np.abs(open_[flat] - img[flat]).mean()
    edge = (slice(8, -8), slice(46, 50))
    assert np.abs(masked[edge] - img[edge]).mean() > 0.6 * np.abs(open_[edge] - img[edge]).mean()


def test_sharpen_mask_picture_follows_the_mask_control():
    img = noisy(color=0.0, luma=0.01)
    img[:, 48:] += 0.3
    all_ = tone.sharpen_mask(img, recipe(sharpen=SHARPEN))
    some = tone.sharpen_mask(img, recipe(sharpen={**SHARPEN, "mask": 0.6}))
    assert all_.shape == img.shape[:2] and all_.min() == 1.0
    assert some[:, 8:36].mean() < 0.1 and some[8:-8, 48].mean() > 0.9
    assert tone.sharpen_mask(img, recipe(0.0, 0.3)).min() == 1.0  # automatic: everywhere


ALL = {
    "sharpen": {"amount": 1.0, "radius": 3.0, "detail": 1.0, "mask": 0.3},
    "luma": {"amount": 1.0, "detail": 0.3, "contrast": 1.0},
    "color": {"amount": 1.0, "detail": 0.3, "smooth": 1.0},
}


def test_black_stays_black_and_output_stays_in_range():
    black = np.zeros((40, 40, 3), np.float32)
    assert np.array_equal(tone.apply(black, recipe(**ALL)), black)
    wild = noisy(level=0.5, luma=0.5, color=0.5)
    wild[:20] = 0.0
    out = tone.apply(wild, tone.normalize_controls({**recipe(**ALL), "exposure_ev": 3.0}))
    assert np.isfinite(out).all() and out.min() >= 0 and out.max() <= 1
    assert out.dtype == np.float32 and out.shape == wild.shape


def test_black_and_white_stays_grey_and_input_is_not_modified():
    img = noisy()
    kept = img.copy()
    out = tone.apply(img, tone.normalize_controls({**recipe(**ALL), "bw": True}))
    assert np.array_equal(out[..., 0], out[..., 1]) and np.array_equal(img, kept)


def big():
    img = noisy(seed=9, size=(150, 170), luma=0.04, color=0.04)
    img[40:90, 60:130] += 0.3
    return img


@pytest.mark.parametrize("denoise", [0.0, 0.4])
def test_tiles_give_the_same_picture_as_one_piece(monkeypatch, denoise):
    families = [ALL, {"sharpen": ALL["sharpen"]}, {"luma": ALL["luma"]}]
    for chosen in families:
        controls = tone.normalize_controls(
            {**tone.neutral(), "denoise": denoise, "sharpen": 0.4, "detail": {"v": 1, **chosen}}
        )
        monkeypatch.setattr(detail, "TILE", 10_000)
        whole = tone.apply(big(), controls)
        monkeypatch.setattr(detail, "TILE", 30)  # narrow enough to cut both ways
        np.testing.assert_allclose(tone.apply(big(), controls), whole, atol=2e-6)


@pytest.mark.parametrize("chosen", [ALL, {"color": ALL["color"]}, {"sharpen": ALL["sharpen"]}])
def test_nothing_beyond_the_margin_changes_a_pixel(chosen):
    assert tone.DETAIL_MARGIN == detail.reach()
    margin = tone.DETAIL_MARGIN
    img = big()
    far = img.copy()
    inner = (slice(60, 80), slice(70, 90))
    outside = np.ones(img.shape[:2], bool)
    outside[60 - margin : 80 + margin, 70 - margin : 90 + margin] = False
    far[outside] = 0.9
    controls = recipe(**chosen)
    np.testing.assert_allclose(
        tone.apply(far, controls)[inner], tone.apply(img, controls)[inner], atol=2e-6
    )


# DETALHE-END


# DETALHE-SERVIDOR-BEGIN: session, models, copy of the adjustments, previews, crop and route


def camera_picture(width=320, height=240, seed=7):
    rng = np.random.default_rng(seed)
    ramp = np.linspace(40, 200, width)
    pixels = np.repeat(ramp[None, :, None], height, 0).repeat(3, 2) * np.array([1.0, 0.85, 0.7])
    pixels[height // 3 : height // 2, width // 4 : width // 2] = (40, 90, 190)
    pixels += rng.normal(0, 7, pixels.shape)
    return np.clip(pixels, 0, 255).astype(np.uint8)


def write_jpeg(path, pixels=None, second=0):
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON CORPORATION", "D750"
    sub = exif.get_ifd(34665)
    sub.update({36867: f"2026:05:10 14:20:{second:02d}", 34855: 3200, 40961: 1})
    sub.update({33434: 0.01, 33437: 4.0, 42033: "SN-1"})
    pixels = camera_picture() if pixels is None else pixels
    Image.fromarray(pixels, "RGB").save(path, "JPEG", exif=exif, quality=95, subsampling=0)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def shoot(tmp_path, count=4):
    source = tmp_path / "ensaio"
    source.mkdir()
    for index in range(count):
        write_jpeg(source / f"f{index}.jpg", second=index)
    return source


@pytest.fixture
def opened(tmp_path):
    rev = session.create_session(tmp_path / "db" / "s.sqlite", shoot(tmp_path))
    yield rev
    rev.close()


def photo_controls(rev):
    return {p["id"]: p["controls"] for p in rev.get_state()["photos"]}


FAMILIES = {"sharpen": SHARPEN, "luma": LUMA, "color": COLOR}


def test_merge_object_is_manual_null_is_automatic_and_absent_keeps(opened):
    pid = next(iter(photo_controls(opened)))
    opened.autosave_controls(pid, {"detail": {"sharpen": SHARPEN, "color": COLOR}})
    assert photo_controls(opened)[pid]["detail"] == {"v": 1, "sharpen": SHARPEN, "color": COLOR}
    before = photo_controls(opened)[pid]
    opened.autosave_controls(pid, {"exposure_ev": before["exposure_ev"] + 1.0})
    after = photo_controls(opened)[pid]
    assert after["detail"] == before["detail"]  # light never recalculates a manual family
    opened.autosave_controls(pid, {"detail": {"sharpen": None, "luma": LUMA}})
    assert photo_controls(opened)[pid]["detail"] == {"v": 1, "luma": LUMA, "color": COLOR}
    opened.autosave_controls(pid, {"detail": None})
    assert "detail" not in photo_controls(opened)[pid]
    with pytest.raises(ValueError):
        opened.apply_individual_controls(pid, {"detail": {"v": 2}})
    with pytest.raises(session.ReviewRefused):
        opened.autosave_controls(pid, {"detail": {"luma": {"amount": float("nan")}}})


def test_a_detail_only_change_keeps_the_stored_automatic_values(opened):
    pid = next(iter(photo_controls(opened)))
    opened.autosave_controls(pid, {"denoise": 0.11, "sharpen": 0.77})
    opened.autosave_controls(pid, {"detail": {"color": COLOR}})
    got = photo_controls(opened)[pid]
    assert (got["denoise"], got["sharpen"]) == (0.11, 0.77)


def test_autosave_with_one_key_stays_one_undo_step(opened):
    pid = next(iter(photo_controls(opened)))
    original = photo_controls(opened)[pid]
    for amount in (0.2, 0.4, 0.9):
        block = {"luma": {**LUMA, "amount": amount}}
        opened.autosave_controls(pid, {"detail": block}, key="luma")
    assert photo_controls(opened)[pid]["detail"]["luma"]["amount"] == 0.9
    opened.undo()
    assert photo_controls(opened)[pid] == original


def group_of(rev):
    state = rev.get_state()
    group = state["groups"][0]
    return group["id"], group["reference_source_id"]


@pytest.mark.parametrize("mode", ["copiar", "adaptar"])
def test_group_apply_takes_only_the_families_sent(opened, mode):
    group, ref = group_of(opened)
    others = [i for i in photo_controls(opened) if i != ref]
    assert len(others) >= 2
    exception, target = others[0], others[1]
    opened.autosave_controls(ref, {"detail": {"sharpen": SHARPEN, "luma": LUMA}})
    opened.apply_individual_controls(exception, {"detail": {"color": COLOR}})
    opened.apply_group_controls(group, {"exposure_ev": 0.4}, mode=mode, reference_source_id=ref)
    assert "detail" not in photo_controls(opened)[target]
    opened.apply_group_controls(
        group, {"detail": {"color": COLOR}}, mode=mode, reference_source_id=ref
    )
    kept = photo_controls(opened)
    opened.apply_group_controls(
        group, {"detail": {"sharpen": SHARPEN}}, mode=mode, reference_source_id=ref
    )
    now = photo_controls(opened)
    assert now[target]["detail"] == {"v": 1, "sharpen": SHARPEN, "color": COLOR}
    assert now[exception]["detail"] == {"v": 1, "color": COLOR}
    opened.undo()
    assert photo_controls(opened) == kept


def test_apply_to_all_keeps_every_unmarked_family(opened):
    ids = list(photo_controls(opened))
    ref, other = ids[0], ids[1]
    opened.autosave_controls(other, {"detail": {"color": COLOR}})
    opened.apply_individual_controls(other, {"detail": {"color": COLOR}})
    before = photo_controls(opened)
    plan = opened.preview_all_apply(
        {"detail": {"luma": LUMA}}, reference_source_id=ref, include_exceptions=True
    )
    opened.apply_all_controls(plan["plano"])
    after = photo_controls(opened)
    assert after[other]["detail"] == {"v": 1, "luma": LUMA, "color": COLOR}
    for pid in ids:
        assert after[pid]["detail"]["luma"] == LUMA
        rest = {k: v for k, v in after[pid].items() if k != "detail"}
        assert rest == {k: v for k, v in before[pid].items() if k != "detail"}
    plan = opened.preview_all_apply(
        {"temperature": 0.2}, reference_source_id=ref, include_exceptions=True
    )
    opened.apply_all_controls(plan["plano"])
    assert all(photo_controls(opened)[p]["detail"] == after[p]["detail"] for p in ids)


def test_detail_never_reaches_the_reduced_pictures_of_the_session(opened, monkeypatch):
    pid = next(iter(photo_controls(opened)))

    def never(*args, **kwargs):
        raise AssertionError("filtro manual em imagem reduzida")

    monkeypatch.setattr(detail, "run", never)
    group, ref = group_of(opened)
    opened.autosave_controls(ref, {"detail": FAMILIES})
    opened.autosave_controls(pid, {"exposure_ev": -3.0, "detail": FAMILIES})
    opened.photo_alerts(pid)
    opened.apply_group_controls(group, {"detail": FAMILIES}, mode="adaptar")
    opened.set_geometry(pid, rotate_deg=2.0)


def test_measures_on_a_reduced_picture_never_run_the_manual_filters(monkeypatch):
    def never(*args, **kwargs):
        raise AssertionError("filtro manual em imagem reduzida")

    monkeypatch.setattr(detail, "run", never)
    bright = scene()
    stored = recipe(0.2, 0.3, **FAMILIES)
    proposal = {"controls": {**stored, "exposure_ev": 1.0}, "review": []}
    tone.fit(bright, proposal, 400)
    names = alerts.alert_details(bright, controls=tone.without_detail(stored))["alerts"]
    assert names
    for name in names:  # what a save would store has the block; the measure leaves it out
        alerts.suggest_fix(
            name,
            bright,
            tone.without_detail(stored),
            finalize=lambda candidate: {**candidate, "detail": stored["detail"]},
        )


# ---------------------------------------------------------------- models and the copy


def test_model_says_that_it_brings_manual_detail_closer():
    spec = {"detail_luma": {"op": "definir", "valor": {"amount": 1.0}}}
    model = presets.validate({"nome": "Pele", "controles": spec})
    (line,) = presets.describe(model, 0.4)
    assert line["controle"] == "Granulado" and "manual" in line["texto"]


def test_model_with_detail_sets_adapts_and_interpolates():
    model = presets.validate(
        {
            "nome": "Pele",
            "controles": {
                "detail_luma": {"op": "definir", "valor": {"amount": 0.9}},
                "detail_color": {"op": "adaptar"},
                "detail_sharpen": {"op": "manter"},
            },
        }
    )
    assert model["controles"]["detail_luma"]["valor"] == {
        **tone.DETAIL_DEFAULTS["luma"],
        "amount": 0.9,
    }
    base = recipe(luma={"amount": 0.1, "detail": 0.1}, color=COLOR, sharpen=SHARPEN)
    half = presets.resolve(base, model, 0.5, 800)["detail"]
    assert half["luma"] == {"amount": 0.5, "detail": 0.3, "contrast": 0.0}
    assert "color" not in half and half["sharpen"] == SHARPEN
    assert presets.resolve(base, model, 0.0, 800) == base
    assert presets.resolve(base, model, 0.4, 800)["detail"]["color"] == COLOR
    plain = tone.normalize_controls(tone.neutral())
    assert "detail" not in presets.resolve(plain, model, 0.49, 800)
    assert presets.resolve(plain, model, 0.5, 800)["detail"]["luma"]["amount"] == 0.9
    lines = {line["controle"] for line in presets.describe(model, 1.0)}
    assert lines == {"Granulado", "Pontos de cor"}
    assert [line["controle"] for line in presets.describe(model, 0.2)] == ["Granulado"]


@pytest.mark.parametrize(
    "spec",
    [
        {"op": "somar", "valor": {}},
        {"op": "definir"},
        {"op": "definir", "valor": 0.5},
        {"op": "definir", "valor": {"amount": 2}},
        {"op": "definir", "valor": {"radius": 1}},
        {"op": "definir", "valor": {"amount": True}},
    ],
)
def test_model_with_bad_detail_is_refused(spec):
    with pytest.raises(presets.PresetError):
        presets.validate({"nome": "x", "controles": {"detail_luma": spec}})


def test_model_file_takes_the_next_version_only_with_detail():
    screen = {"exposure_ev": 0.2, "detail": {"v": 1, "sharpen": SHARPEN}}
    model = presets.from_controls("Nitido", "", screen)
    assert model["controles"]["detail_sharpen"] == {"op": "definir", "valor": SHARPEN}
    assert "detail_luma" not in model["controles"]
    document = presets.export_document(model)
    assert document["versao"] == 2
    assert presets.import_document(document) == model
    with pytest.raises(presets.PresetError):
        presets.import_document({**document, "versao": 1})
    with pytest.raises(presets.PresetError):
        presets.import_document({**document, "versao": 4})
    old = presets.export_document(presets.from_controls("Sem", "", {"exposure_ev": 0.2}))
    assert old["versao"] == 1
    assert presets.import_document(old) and presets.import_document({**old, "versao": 2})


def test_copy_of_the_adjustments_takes_the_next_version_only_with_detail(opened):
    document = archive.build_document(opened)
    assert document["versao"] == 2
    pid = next(iter(photo_controls(opened)))
    opened.autosave_controls(pid, {"detail": FAMILIES})
    document = archive.build_document(opened)
    assert document["versao"] == 3
    checked = archive.validate_document(json.loads(json.dumps(document)))
    stored = [p["controles"].get("detail") for p in checked["fotos"]]
    assert stored.count({"v": 1, **FAMILIES}) == 1
    for version in (1, 2, 5):
        with pytest.raises(ValueError):
            archive.validate_document({**document, "versao": version})


@pytest.mark.parametrize(
    "block",
    [
        None,
        [],
        {"v": 1},
        {"v": 2, "luma": LUMA},
        {"v": 1, "luma": None},
        {"v": 1, "luma": {**LUMA, "amount": 2}},
        {"v": 1, "luma": {**LUMA, "outra": 0}},
        {"v": 1, "luma": {**LUMA, "amount": "1"}},
        {"v": 1, "outra": {}},
    ],
)
def test_copy_with_a_bad_detail_block_is_refused(opened, block):
    pid = next(iter(photo_controls(opened)))
    opened.autosave_controls(pid, {"detail": FAMILIES})
    document = archive.build_document(opened)
    for photo in document["fotos"]:
        photo["controles"]["detail"] = block
    with pytest.raises(ValueError):
        archive.validate_document(document)


def test_restoring_the_copy_brings_the_detail_back(opened, tmp_path):
    pid = next(iter(photo_controls(opened)))
    opened.autosave_controls(pid, {"detail": FAMILIES})
    (tmp_path / "copias").mkdir()
    copy_ = archive.export_archive(opened, tmp_path / "copias")
    created = []

    def create(folder, **scope):
        created.append(session.create_session(tmp_path / "outro" / "s.sqlite", folder, **scope))
        return created[-1]

    manager = archive.RestoreManager(create)
    try:
        manager.start(copy_, tmp_path / "ensaio")
        deadline = time.monotonic() + 30
        while manager.status()["estado"] not in ("aplicada", "falhou"):
            assert time.monotonic() < deadline
            time.sleep(0.02)
        assert manager.status()["estado"] == "aplicada"
        blocks = [c.get("detail") for c in photo_controls(created[-1]).values()]
        assert blocks.count({"v": 1, **FAMILIES}) == 1 and blocks.count(None) == 3
    finally:
        manager.shutdown()
        for made in created:
            made.close()


# ---------------------------------------------------------------- previews and the crop


def test_reduced_previews_and_thumbnails_ignore_detail(tmp_path):
    source = tmp_path / "origem"
    source.mkdir()
    sha = write_jpeg(source / "a.jpg")
    cache = preview.ProxyCache(tmp_path / "cache")
    plain = recipe(0.3, 0.2)
    manual_ = recipe(0.3, 0.2, **FAMILIES)
    args = (source, "a.jpg", "jpeg", sha)
    first = cache.read_preview(*args, controls=plain)
    second = cache.read_preview(*args, controls=manual_)
    assert first == second
    assert cache.thumbnail_tag(sha, plain) == cache.thumbnail_tag(sha, manual_)
    assert cache.read_thumbnail(*args, controls=manual_) == cache.read_thumbnail(
        *args, controls=plain
    )


CROPS = [(0.5, 0.5), (0.0, 0.0), (1.0, 1.0), (1.0, 0.0), (0.31, 0.62)]


def full(path, controls, kind="jpeg"):
    return np.asarray(encode(export.render_linear(path, kind, controls)), np.int16)


def check_crops(cache, source, name, sha, controls, kind="jpeg", size=(96, 80)):
    whole = full(source / name, controls, kind)
    height, width = whole.shape[:2]
    for x, y in CROPS:
        image, box = cache.native_crop(source, name, kind, sha, controls, x, y, *size)
        assert (box["foto_largura"], box["foto_altura"]) == (width, height)
        assert (box["largura"], box["altura"]) == image.size == size
        assert 0 <= box["x0"] <= width - size[0] and 0 <= box["y0"] <= height - size[1]
        part = whole[box["y0"] : box["y0"] + size[1], box["x0"] : box["x0"] + size[0]]
        worst = np.abs(np.asarray(image, np.int16) - part).max()
        assert worst <= 1, (x, y, int(worst))


@pytest.mark.parametrize(
    "geo",
    [
        None,
        {"rotate_deg": 0.0, "crop": [0.1, 0.05, 0.8, 0.95]},
        {"rotate_deg": 3.5, "crop": [0.1, 0.1, 0.9, 0.9]},
    ],
)
def test_crop_is_the_recorded_picture(tmp_path, geo):
    source = tmp_path / "origem"
    source.mkdir()
    sha = write_jpeg(source / "a.jpg")
    cache = preview.ProxyCache(tmp_path / "cache")
    extra = {"exposure_ev": 3.0, "shadows": 0.5, "denoise": 0.3, "geometry": geo}
    for chosen in (ALL, {"sharpen": SHARPEN}, {}):
        controls = tone.normalize_controls({**recipe(0.3, 0.4, **chosen), **extra})
        check_crops(cache, source, "a.jpg", sha, controls)


def test_crop_follows_the_crop_and_turn_of_the_moment(tmp_path):
    source = tmp_path / "origem"
    source.mkdir()
    sha = write_jpeg(source / "a.jpg")
    cache = preview.ProxyCache(tmp_path / "cache")
    for geo in (None, {"rotate_deg": 4.0}, {"crop": [0.2, 0.1, 0.8, 0.9]}, None):
        controls = tone.normalize_controls({**recipe(0.2, 0.3), "geometry": geo})
        check_crops(cache, source, "a.jpg", sha, controls)


def test_crop_of_saturated_colour_under_the_strongest_recipe(tmp_path):
    rng = np.random.default_rng(5)
    picture = np.tile(np.linspace(0, 255, 700)[None, :, None], (500, 1, 3))
    picture[160:250] = (200, 20, 30)
    picture[250:330] = (10, 30, 220)
    picture = np.clip(picture + rng.normal(0, 12, picture.shape), 0, 255).astype(np.uint8)
    source = tmp_path / "origem"
    source.mkdir()
    sha = write_jpeg(source / "a.jpg", picture)
    cache = preview.ProxyCache(tmp_path / "cache")
    strong = recipe(
        sharpen={"amount": 1, "radius": 3, "detail": 1, "mask": 0.3},
        luma={"amount": 1, "detail": 0, "contrast": 1},
    )
    for shadows, whites, temperature in ((-1, 1, -1), (1, 1, 1), (1, -1, 0)):
        light = {"exposure_ev": 3, "highlights": -1, "shadows": shadows}
        light |= {"whites": whites, "temperature": temperature}
        controls = tone.normalize_controls({**strong, **light})
        check_crops(cache, source, "a.jpg", sha, controls, size=(700, 500))


def test_crop_worked_in_strips_is_the_recorded_picture(tmp_path):
    source = tmp_path / "origem"
    source.mkdir()
    sha = write_jpeg(source / "a.jpg", camera_picture(700, 900))
    cache = preview.ProxyCache(tmp_path / "cache")
    for chosen in (ALL, {}):
        controls = tone.normalize_controls({**recipe(0.5, 1.0, **chosen), "exposure_ev": 1.0})
        check_crops(cache, source, "a.jpg", sha, controls, size=(640, 800))


def test_crop_of_a_raw_file_is_the_recorded_picture(tmp_path, monkeypatch):
    rng = np.random.default_rng(3)
    data = (camera_picture().astype(np.uint16) * 180 + rng.integers(0, 200, (240, 320, 3))).astype(
        np.uint16
    )

    class Raw:
        sizes = type("S", (), {"raw_height": 240, "raw_width": 320})()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def postprocess(self, **options):
            assert options["half_size"] is False
            return data

    monkeypatch.setattr(export.rawpy, "imread", lambda path: Raw())
    source = tmp_path / "origem"
    source.mkdir()
    (source / "a.nef").write_bytes(b"sintetico")
    sha = hashlib.sha256(b"sintetico").hexdigest()
    cache = preview.ProxyCache(tmp_path / "cache")
    controls = tone.normalize_controls({**recipe(**ALL), "exposure_ev": 2.0})
    check_crops(cache, source, "a.nef", sha, controls, "nef")


def test_crop_smaller_photo_modes_and_refusals(tmp_path):
    source = tmp_path / "origem"
    source.mkdir()
    sha = write_jpeg(source / "a.jpg", camera_picture(100, 70))
    cache = preview.ProxyCache(tmp_path / "cache")
    controls = recipe(0.4, 0.5, luma=LUMA, sharpen={**SHARPEN, "mask": 0.5})
    args = (source, "a.jpg", "jpeg", sha, controls, 0.5, 0.5, 600, 400)
    image, box = cache.native_crop(*args)
    assert image.size == (100, 70) == (box["largura"], box["altura"])
    without, _ = cache.native_crop(*args, mode="sem")
    plain = tone.normalize_controls({**tone.without_detail(controls), "denoise": 0, "sharpen": 0})
    assert np.abs(np.asarray(without, np.int16) - full(source / "a.jpg", plain)).max() <= 1
    grey, _ = cache.native_crop(*args, mode="mascara")
    pixels = np.asarray(grey)
    assert grey.mode == "RGB" and np.array_equal(pixels[..., 0], pixels[..., 2])
    assert pixels.min() < 60 and pixels.max() > 200
    with pytest.raises(ValueError):
        cache.native_crop(*args, mode="outra")
    write_jpeg(source / "a.jpg", camera_picture(100, 70, seed=99))
    with pytest.raises(ValueError, match="mudou"):
        cache.native_crop(*args)


def test_crop_keeps_one_compact_picture_and_clear_releases_it(tmp_path, monkeypatch):
    source = tmp_path / "origem"
    source.mkdir()
    shas = {n: write_jpeg(source / n, camera_picture(seed=i)) for i, n in enumerate("ab")}
    calls = []
    real = preview._jpeg_pixels  # F82: an unturned JPEG is read and held in 8 bits

    def counted(path):
        calls.append(path.name)
        time.sleep(0.05)
        return real(path)

    monkeypatch.setattr(preview, "_jpeg_pixels", counted)
    cache = preview.ProxyCache(tmp_path / "cache")

    def ask(name):
        return cache.native_crop(source, name, "jpeg", shas[name], recipe(), 0.5, 0.5, 64, 64)

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(ask, "aaaa"))
    assert calls == ["a"]  # waits for the one decoding instead of repeating it
    base = cache._native[1]
    assert base.dtype == np.uint8 and not base.flags.writeable
    ask("b")
    ask("a")
    assert calls == ["a", "b", "a"]
    cache.clear()
    assert cache._native is None
    assert not list((tmp_path / "cache").glob("*.png"))


# ---------------------------------------------------------------- route


@pytest.fixture
def server(tmp_path):
    made = web.create_server(tmp_path / "db" / "s.sqlite", tmp_path / "cache", port=0)
    thread = threading.Thread(target=made.serve_forever, daemon=True)
    thread.start()
    try:
        yield made, tmp_path
    finally:
        made.shutdown()
        made.server_close()
        thread.join(timeout=5)


def post(server_, path, payload):
    request_ = urllib.request.Request(
        server_.base_url + path,
        data=json.dumps(payload).encode(),
        headers={"X-Fotolote-Token": server_.token, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request_, timeout=30) as answer:
            return answer.status, answer.headers, answer.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


def crop_route(server_, tmp_path):
    source = shoot(tmp_path, 2)
    code, _, body = post(server_, "/api/sessions", {"source_dir": str(source), "esperar": True})
    assert code == 201
    state = json.loads(body)
    photo = state["photos"][0]["id"]
    return state["session_id"], photo, f"/api/sessions/{state['session_id']}/photos/{photo}/recorte"


BODY = {"x": 0.5, "y": 0.5, "largura": 128, "altura": 96, "modo": "com"}


def test_crop_route_answers_a_lossless_srgb_picture_and_its_box(server):
    made, tmp_path = server
    sid, photo, path = crop_route(made, tmp_path)
    draft = {"detail": {"sharpen": SHARPEN}, "exposure_ev": 0.5}
    code, headers, body = post(made, path, {**BODY, "controls": draft})
    assert code == 200
    assert headers["Content-Type"] == "image/png" and headers["Cache-Control"] == "no-store"
    box = json.loads(headers["X-Fotolote-Recorte"])
    assert box == {
        "x0": 96,
        "y0": 72,
        "largura": 128,
        "altura": 96,
        "foto_largura": 320,
        "foto_altura": 240,
    }
    image = Image.open(io.BytesIO(body))
    assert image.format == "PNG" and image.size == (128, 96) and image.info["icc_profile"]
    rev = made.get_session(sid)
    assert "detail" not in photo_controls(rev)[photo]  # a draft writes nothing
    for extra in ({}, {"modo": "sem"}, {"modo": "mascara", "controls": draft}):
        assert post(made, path, {**BODY, **extra})[0] == 200


@pytest.mark.parametrize(
    "change",
    [
        {"x": 1.5},
        {"y": -0.1},
        {"x": True},
        {"x": "0.5"},
        {"largura": 63},
        {"altura": 1601},
        {"largura": 100.5},
        {"modo": "outro"},
        {"ultimo_vale": "sim"},
        {"controls": []},
        {"controls": {"detail": {"v": 9}}},
        {"x": None},
    ],
)
def test_crop_route_refuses_bad_requests_without_paths(server, change):
    made, tmp_path = server
    _, _, path = crop_route(made, tmp_path)
    code, _, body = post(made, path, {**BODY, **change})
    assert code == 400
    text = json.loads(body)["erro"]
    assert text and str(tmp_path) not in text and "Traceback" not in text


def test_crop_route_of_a_missing_original_says_so_without_paths(server):
    made, tmp_path = server
    _, _, path = crop_route(made, tmp_path)
    for name in (tmp_path / "ensaio").iterdir():
        name.unlink()
    code, _, body = post(made, path, BODY)
    assert code == 400 and str(tmp_path).encode() not in body


def test_crop_route_only_draws_the_newest_request(server, monkeypatch):
    made, tmp_path = server
    _, _, path = crop_route(made, tmp_path)
    started, release, drawn = threading.Event(), threading.Event(), []
    real = made.cache.native_crop

    def slow(*args, **kwargs):
        drawn.append(1)
        started.set()
        release.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(made.cache, "native_crop", slow)
    body = {**BODY, "ultimo_vale": True}
    with ThreadPoolExecutor(3) as pool:
        first = pool.submit(post, made, path, body)
        assert started.wait(10)
        second = pool.submit(post, made, path, body)
        third = pool.submit(post, made, path, body)
        deadline = time.monotonic() + 10
        while made.crops.latest(next(iter(made.crops._latest), None)) < 3:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert made.drafts._latest == {}  # its own queue: a slider draft is not replaced
        release.set()
        codes = sorted(f.result()[0] for f in (first, second, third))
    assert codes == [200, 200, 409] and len(drawn) == 2


# DETALHE-SERVIDOR-END
