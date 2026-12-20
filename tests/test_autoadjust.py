import copy
import itertools
import math

import numpy as np
import pytest

from fotolote import autoadjust, tone

H, W = 64, 96


def scene(subject=0.18, background=0.12, tint=(1.0, 1.0, 1.0)):
    """Synthetic frame: textured background and a brighter block in the middle."""
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    texture = 0.85 + 0.15 * np.sin(xx / 5.0) * np.cos(yy / 4.0)
    img = np.empty((H, W, 3), np.float32)
    img[:] = (background * texture)[..., None]
    img[16:48, 30:66] = (subject * texture[16:48, 30:66])[..., None]
    return np.clip(img * np.asarray(tint, np.float32), 0, 1).astype(np.float32)


def controls(**over):
    return tone.normalize_controls({**tone.neutral(), "exposure_ev": 0.3, **over})


def render_level(thumb, ctrl, boxes=None):
    weights, _ = autoadjust.subject_weights(thumb.shape, boxes)
    plain = {**ctrl, "denoise": 0.0, "sharpen": 0.0}
    return autoadjust.subject_level(tone.apply(thumb, plain), weights)


def reference_for(thumb, ctrl, boxes=None):
    return autoadjust.measure_reference(thumb, ctrl, boxes)


def test_constants_follow_the_contract():
    assert autoadjust.EV_LIMIT == 1.5
    assert autoadjust.TEMP_LIMIT == 0.30
    assert autoadjust.TEMP_SHARE == 0.5


def test_weights_use_largest_face_box_or_a_central_gaussian():
    boxes = [
        {"x": 0.1, "y": 0.1, "w": 0.1, "h": 0.1, "score": 0.9},
        {"x": 0.5, "y": 0.4, "w": 0.3, "h": 0.4, "score": 0.9},
    ]
    weights, medida = autoadjust.subject_weights((H, W, 3), boxes)
    assert medida == "rosto" and weights.shape == (H, W)
    assert set(np.unique(weights)) == {0.0, 1.0}
    assert weights[int(0.6 * H), int(0.65 * W)] == 1.0 and weights[2, 2] == 0.0
    assert weights[int(0.15 * H), int(0.15 * W)] == 0.0  # the smaller box is ignored

    centre, medida = autoadjust.subject_weights((H, W, 3), None)
    assert medida == "centro" and centre.max() == pytest.approx(1.0, abs=0.05)
    assert centre[H // 2, W // 2] > centre[0, 0] > 0.0
    _bad, medida = autoadjust.subject_weights(
        (H, W, 3), [{"x": float("nan"), "y": 0, "w": 1, "h": 1}, "lixo", {"x": 0.2, "w": 0}]
    )
    assert medida == "centro"


def test_subject_level_is_a_continuous_median_in_ev_that_keeps_every_pixel():
    img = np.full((H, W, 3), 0.25, np.float32)
    weights = np.ones((H, W), np.float32)
    assert autoadjust.subject_level(img, weights) == pytest.approx(-2.0, abs=0.01)
    img[:, : W // 4] = 1.0  # a clipped minority does not move the median
    assert autoadjust.subject_level(img, weights) == pytest.approx(-2.0, abs=0.01)
    img[: H // 4, W // 2 :] = 0.0  # neither does a black minority
    assert autoadjust.subject_level(img, weights) == pytest.approx(-2.0, abs=0.01)
    img[:, : W * 3 // 5] = 1.0  # a clipped majority counts as saturated, it is not dropped
    assert autoadjust.subject_level(img, weights) == pytest.approx(0.0, abs=0.01)
    assert math.isfinite(autoadjust.subject_level(np.ones((H, W, 3), np.float32), weights))
    black = autoadjust.subject_level(np.zeros((H, W, 3), np.float32), weights)
    assert black == pytest.approx(math.log2(autoadjust.LUMA_FLOOR))
    assert autoadjust.subject_level(img, np.zeros((H, W), np.float32)) == pytest.approx(black)


def test_subject_color_is_log_ratio_red_to_blue():
    img = np.empty((H, W, 3), np.float32)
    img[:] = (0.4, 0.2, 0.1)
    weights = np.ones((H, W), np.float32)
    assert autoadjust.subject_color(img, weights) == pytest.approx(2.0, abs=0.01)


def test_strong_cast_detects_stage_light_but_not_neutral_scenes():
    weights, _ = autoadjust.subject_weights((H, W, 3), None)
    assert not autoadjust.is_strong_cast(scene(), weights)
    assert not autoadjust.is_strong_cast(scene(tint=(1.1, 1.0, 0.9)), weights)
    assert autoadjust.is_strong_cast(scene(subject=0.1, tint=(1.0, 0.25, 1.0)), weights)


@pytest.mark.parametrize("k", [-1.2, -0.6, 0.6, 1.2])
def test_same_scene_at_other_exposures_lands_on_the_reference_level(k):
    ref_thumb, ctrl = scene(), controls()
    ref = reference_for(ref_thumb, ctrl)
    other = np.clip(ref_thumb * np.float32(2**k), 0, 1)
    result = autoadjust.adapt(other, ref, ctrl)
    assert result["medida"] == "centro" and not result["no_limite"]
    assert render_level(other, result["controls"]) == pytest.approx(ref["level"], abs=0.1)
    assert result["exposicao"] == pytest.approx(ctrl["exposure_ev"] - k, abs=0.25)
    assert result["controls"]["exposure_ev"] == result["exposicao"]


def test_much_darker_scene_stops_at_the_limit_and_is_flagged():
    ref_thumb, ctrl = scene(), controls()
    ref = reference_for(ref_thumb, ctrl)
    dark = ref_thumb * np.float32(2**-3)
    result = autoadjust.adapt(dark, ref, ctrl)
    assert result["exposicao"] == pytest.approx(ctrl["exposure_ev"] + 1.5, abs=1e-3)
    assert result["no_limite"] is True


def test_much_brighter_flash_photo_goes_negative_within_the_limit():
    ref_thumb, ctrl = scene(subject=0.1, background=0.05), controls()
    ref = reference_for(ref_thumb, ctrl)
    flash = np.clip(ref_thumb * np.float32(2**2), 0, 1)
    result = autoadjust.adapt(flash, ref, ctrl)
    assert result["exposicao"] < ctrl["exposure_ev"]
    assert result["exposicao"] >= ctrl["exposure_ev"] - 1.5 - 1e-6


def test_backlit_subject_is_not_pushed_into_extra_clipping():
    box = [{"x": 30 / W, "y": 16 / H, "w": 36 / W, "h": 32 / H, "score": 0.9}]
    ref_thumb, ctrl = scene(subject=0.18, background=0.5), controls(exposure_ev=0.0)
    ref = reference_for(ref_thumb, ctrl, box)
    back = scene(subject=0.07, background=0.6)
    base = tone.clipped(tone.apply(back, {**ctrl, "denoise": 0.0, "sharpen": 0.0}))
    result = autoadjust.adapt(back, ref, ctrl, boxes=box)
    final = tone.clipped(tone.apply(back, {**result["controls"], "denoise": 0.0, "sharpen": 0.0}))
    assert final <= max(base, tone.CLIP_SOFT) + 1e-9
    assert result["no_limite"] is True and result["exposicao"] < 1.4
    weights, _ = autoadjust.subject_weights(back.shape, box)
    solved = autoadjust.solve_exposure(back, ctrl, ref["level"], weights, ev_ref=0.0)
    assert solved["motivo"] == "realces" and solved["no_limite"] is True


def test_solve_exposure_reports_no_reason_when_it_reaches_the_target():
    thumb, ctrl = scene(), controls()
    weights, _ = autoadjust.subject_weights(thumb.shape)
    target = render_level(thumb, ctrl)
    solved = autoadjust.solve_exposure(thumb, ctrl, target, weights, ev_ref=0.3)
    assert solved == {"ev": pytest.approx(0.3, abs=0.05), "no_limite": False, "motivo": None}
    far = autoadjust.solve_exposure(thumb, ctrl, target + 5, weights, ev_ref=0.3)
    assert far["motivo"] == "limite" and far["no_limite"] and far["ev"] <= 0.3 + 1.5 + 1e-6


def test_strong_stage_colour_in_the_reference_copies_the_temperature():
    ref_thumb = scene(subject=0.1, background=0.03, tint=(1.0, 0.25, 1.0))
    ctrl = controls(temperature=0.1)
    ref = reference_for(ref_thumb, ctrl)
    assert ref["cast"] is True
    other = scene(subject=0.1, background=0.03, tint=(1.0, 0.3, 0.7))
    result = autoadjust.adapt(other, ref, ctrl)
    assert result["controls"]["temperature"] == 0.1


def test_neutral_scene_with_a_cooler_photo_moves_half_way_and_at_most_the_limit():
    ref_thumb, ctrl = scene(), controls(temperature=0.0)
    ref = reference_for(ref_thumb, ctrl)
    assert ref["cast"] is False
    cool = scene(tint=(0.9, 1.0, 1.1))
    weights, _ = autoadjust.subject_weights(cool.shape)
    gap = autoadjust.subject_color(ref_thumb, weights) - autoadjust.subject_color(cool, weights)
    expected = autoadjust.TEMP_SHARE * gap / (2 * tone.TEMP_EV)
    result = autoadjust.adapt(cool, ref, ctrl)
    assert 0 < result["controls"]["temperature"] <= 0.30
    assert result["controls"]["temperature"] == pytest.approx(min(expected, 0.30), abs=0.02)
    very_cool = scene(tint=(0.5, 1.0, 2.0))
    assert autoadjust.adapt(very_cool, ref, ctrl)["controls"]["temperature"] == 0.30
    assert autoadjust.adapt(scene(tint=(2.0, 1.0, 0.5)), ref, ctrl)["controls"][
        "temperature"
    ] == pytest.approx(-0.30)
    warm_ctrl = controls(temperature=0.5)
    warm_ref = reference_for(ref_thumb, warm_ctrl)
    shifted = autoadjust.adapt(cool, warm_ref, warm_ctrl)["controls"]["temperature"]
    assert 0.5 < shifted <= 0.8 + 1e-9


def test_black_and_white_reference_copies_temperature_and_keeps_bw():
    ref_thumb = scene()
    ctrl = controls(bw=True, temperature=0.2)
    ref = reference_for(ref_thumb, ctrl)
    assert ref["bw"] is True
    for tint in ((0.9, 1.0, 1.1), (1.0, 1.0, 1.0), (1.2, 1.0, 0.8)):
        result = autoadjust.adapt(scene(tint=tint) * np.float32(0.7), ref, ctrl)
        assert result["controls"]["bw"] is True
        assert result["controls"]["temperature"] == 0.2


def test_other_controls_are_copied_and_geometry_is_never_returned():
    ctrl = controls(shadows=0.3, highlights=0.2, whites=-0.1, blacks=0.1, denoise=0.2)
    ctrl["geometry"] = {"rotate_deg": 3.0, "crop": [0.1, 0.1, 0.9, 0.9]}
    ref = reference_for(scene(), ctrl)
    out = autoadjust.adapt(scene() * np.float32(0.8), ref, ctrl)["controls"]
    assert "geometry" not in out
    for key in ("shadows", "highlights", "whites", "blacks", "denoise", "sharpen", "wb"):
        assert out[key] == tone.normalize_controls(ctrl)[key]
    assert out == tone.normalize_controls(out)


def test_uniform_noise_without_a_clear_subject_is_finite_and_central():
    rng = np.random.default_rng(3)
    noise = rng.uniform(0.01, 0.05, (H, W, 3)).astype(np.float32)
    ctrl = controls()
    ref = reference_for(scene(), ctrl)
    result = autoadjust.adapt(noise, ref, ctrl)
    assert result["medida"] == "centro"
    assert math.isfinite(result["exposicao"])
    assert all(math.isfinite(v) for v in (result["controls"]["temperature"],))
    black = autoadjust.adapt(np.zeros((H, W, 3), np.float32), ref, ctrl)
    assert math.isfinite(black["exposicao"])
    white = autoadjust.adapt(np.ones((H, W, 3), np.float32), ref, ctrl)
    assert math.isfinite(white["exposicao"])


def test_face_box_changes_the_measure_and_the_result():
    ref_thumb, ctrl = scene(), controls()
    ref = reference_for(ref_thumb, ctrl)
    photo = scene(subject=0.18, background=0.12)
    photo[4:20, 4:24] *= np.float32(0.15)  # a dark face off centre
    box = [{"x": 4 / W, "y": 4 / H, "w": 20 / W, "h": 16 / H, "score": 0.9}]
    centre = autoadjust.adapt(photo, ref, ctrl)
    face = autoadjust.adapt(photo, ref, ctrl, boxes=box)
    assert face["medida"] == "rosto" and centre["medida"] == "centro"
    assert face["exposicao"] > centre["exposicao"] + 0.5


def test_deterministic_pure_and_independent_of_current_controls():
    ref_thumb, ctrl = scene(), controls(shadows=0.2)
    ref = reference_for(ref_thumb, ctrl)
    photo = np.clip(ref_thumb * np.float32(0.5), 0, 1)
    snapshot = photo.copy()
    ref_snapshot, ctrl_snapshot = copy.deepcopy(ref), copy.deepcopy(ctrl)
    first = autoadjust.adapt(photo, ref, ctrl)
    second = autoadjust.adapt(photo, ref, ctrl)
    assert first == second
    assert np.array_equal(photo, snapshot) and ref == ref_snapshot and ctrl == ctrl_snapshot
    assert set(ref) >= {"level", "color", "bw", "cast", "ev", "temperature"}


# ------------------------------------------------ independent ground truth (repair cycle)

RH, RW = 100, 150
NO_FILTERS = {"denoise": 0.0, "sharpen": 0.0}


def srgb_to_linear(code):
    v = code / 255.0
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def rect_mask(frac):
    """Centred rectangle with the frame's aspect covering `frac` of the area."""
    h, w = round(RH * frac**0.5), round(RW * frac**0.5)
    y0, x0 = (RH - h) // 2, (RW - w) // 2
    mask = np.zeros((RH, RW), bool)
    mask[y0 : y0 + h, x0 : x0 + w] = True
    return mask


def rect_scene(subject, background, frac=0.35, tint=(1.0, 1.0, 1.0)):
    """Known rectangle subject on a flat background, both with a mild texture."""
    yy, xx = np.mgrid[0:RH, 0:RW].astype(np.float32)
    texture = 1.0 + 0.08 * np.sin(xx / 3.0) * np.cos(yy / 2.5)
    mask = rect_mask(frac)
    img = np.where(mask, subject, background).astype(np.float32) * texture
    img = np.clip(img[..., None] * np.asarray(tint, np.float32), 0, 1).astype(np.float32)
    return img, mask


def truth_level(thumb, ctrl, mask):
    """Mean log2 luminance inside a mask the test knows, after the real renderer."""
    out = tone.apply(thumb, {**ctrl, **NO_FILTERS})
    return float(np.log2(np.maximum(out @ tone.LUMA, 1e-4))[mask].mean())


def adapt_case(ref_scene, target_scene, ref_ev=0.0):
    (ref_img, ref_mask), (img, mask) = ref_scene, target_scene
    ctrl = controls(exposure_ev=ref_ev)
    ref = autoadjust.measure_reference(ref_img, ctrl)
    result = autoadjust.adapt(img, ref, ctrl)
    error = truth_level(img, result["controls"], mask) - truth_level(ref_img, ctrl, ref_mask)
    return result, error


STAGE_CODES = [srgb_to_linear(c) for c in (2, 3, 4)]


@pytest.mark.parametrize("ref_bg", [0.0005, 0.003])
def test_black_stage_background_does_not_change_the_subject_correction(ref_bg):
    backgrounds = [0.0003, 0.0007, 0.0012, 0.002, 0.005, *STAGE_CODES]
    ref_scene = rect_scene(0.15, ref_bg)
    exposures = []
    for bg in backgrounds:
        result, error = adapt_case(ref_scene, rect_scene(0.15, bg))
        assert not result["no_limite"], bg
        assert abs(error) <= 0.15, (bg, error)
        exposures.append(result["exposicao"])
    assert max(exposures) - min(exposures) <= 0.1


@pytest.mark.parametrize("k", [-1.0, 1.0])
def test_stage_subject_moving_in_exposure_is_followed_on_black(k):
    ref_scene = rect_scene(0.15, 0.0005)
    result, error = adapt_case(ref_scene, rect_scene(0.15 * 2**k, 0.0005))
    assert not result["no_limite"]
    assert abs(error) <= 0.25


@pytest.mark.parametrize("subject,background", [(0.03, 0.9), (0.02, 0.95)])
def test_backlit_photo_gets_the_subject_close_or_a_warning(subject, background):
    ref_scene = rect_scene(0.12, 0.3, 0.30)
    result, error = adapt_case(ref_scene, rect_scene(subject, background, 0.30))
    assert abs(error) <= 0.5 or result["no_limite"], (error, result["exposicao"])


@pytest.mark.parametrize("frac", [0.04, 0.10, 0.25, 0.50])
@pytest.mark.parametrize("background", [0.02, 0.5])
def test_only_the_subject_changes_gets_close_or_a_warning(frac, background):
    ref_scene = rect_scene(0.2, background, frac)
    result, error = adapt_case(ref_scene, rect_scene(0.1, background, frac))
    assert abs(error) <= 0.5 or result["no_limite"], (frac, error, result["exposicao"])


@pytest.mark.parametrize("ref_bg,new_bg", [(0.5, 0.9), (0.3, 0.05), (0.9, 0.5)])
def test_only_the_background_changes_never_moves_the_subject_silently(ref_bg, new_bg):
    ref_scene = rect_scene(0.15, ref_bg)
    result, error = adapt_case(ref_scene, rect_scene(0.15, new_bg))
    assert abs(error) <= 0.5 or result["no_limite"], (error, result["exposicao"])


def test_simple_case_still_converges_without_warning_and_neighbours_agree():
    ref_scene = rect_scene(0.15, 0.1)
    for k in (-1.0, -0.5, 0.5, 1.0):
        img = np.clip(ref_scene[0] * np.float32(2**k), 0, 1)
        result, error = adapt_case(ref_scene, (img, ref_scene[1]))
        assert not result["no_limite"] and abs(error) <= 0.1, (k, error)
    ctrl = controls(exposure_ev=0.0)
    ref = autoadjust.measure_reference(ref_scene[0], ctrl)
    rng = np.random.default_rng(5)
    evs = [
        autoadjust.adapt(
            np.clip(ref_scene[0] * (1 + rng.normal(0, 0.03, ref_scene[0].shape)), 0, 1).astype(
                np.float32
            ),
            ref,
            ctrl,
        )["exposicao"]
        for _ in range(8)
    ]
    assert max(evs) - min(evs) < 0.02


def test_exposure_is_continuous_while_the_black_background_sweeps():
    ref_scene = rect_scene(0.15, 0.0005)
    ctrl = controls(exposure_ev=0.0)
    ref = autoadjust.measure_reference(ref_scene[0], ctrl)
    evs = [
        autoadjust.adapt(rect_scene(0.15, bg)[0], ref, ctrl)["exposicao"]
        for bg in np.geomspace(0.0002, 0.01, 30)
    ]
    assert max(abs(a - b) for a, b in itertools.pairwise(evs)) <= 0.15
    assert max(evs) - min(evs) <= 0.3


def test_extreme_frames_stay_finite_with_the_new_measure():
    ctrl = controls()
    ref = autoadjust.measure_reference(rect_scene(0.15, 0.1)[0], ctrl)
    for arr in (
        np.zeros((9, 9, 3), np.float32),
        np.ones((9, 9, 3), np.float32),
        np.full((1, 1, 3), 0.4, np.float32),
    ):
        out = autoadjust.adapt(arr, ref, ctrl)
        assert math.isfinite(out["exposicao"]) and math.isfinite(out["controls"]["temperature"])
        assert math.isfinite(autoadjust.measure_reference(arr, ctrl)["level"])


def test_scene_difference_attenuates_the_correction_and_flags():
    ref_scene = rect_scene(0.2, 0.02, 0.04)
    result, _ = adapt_case(ref_scene, rect_scene(0.1, 0.02, 0.04))
    assert result["no_limite"] is True
    assert autoadjust.SCENE_DIFF_LIMIT == 0.75 and autoadjust.SCENE_ATTENUATION == 0.5


@pytest.mark.parametrize("k", [-1.0, 1.0])
def test_tiny_stage_subject_on_black_is_flagged_because_the_centre_cannot_see_it(k):
    ref_scene = rect_scene(0.15, 0.0005, 0.04)
    result, _ = adapt_case(ref_scene, rect_scene(0.15 * 2**k, 0.0005, 0.04))
    assert result["no_limite"] is True
    same, _ = adapt_case(ref_scene, rect_scene(0.15, 0.0005, 0.04))
    assert same["no_limite"] is False
