import itertools
import json
import math

import numpy as np
import pytest

from fotolote import features, tone
from fotolote.tone import (
    CURVE_MAX,
    DENOISE_MAX,
    EV_MAX,
    EV_MIN,
    apply,
    blur,
    curve,
    fixed,
    neutral,
    propose,
    recipe,
    resolve,
)

CAPTURE = {"mode": "captura", "gains": [1.0, 1.0, 1.0]}


def feats(lit50=0.18, q99=0.7, clip=0.0, dark=0.1, iso=400, **extra):
    return {"lit50": lit50, "q99": q99, "clip": clip, "dark": dark, "iso": iso, **extra}


def test_constants():
    assert (tone.EV_MIN, tone.EV_MAX, tone.FIXED_EV) == (-0.5, 2.0, 0.5)
    assert (tone.HEADROOM_BONUS, tone.CURVE_MAX, tone.CLIP_REVIEW) == (0.5, 0.6, 0.02)
    assert (tone.CLIP_SOFT, tone.LOW_KEY, tone.DENOISE_MAX) == (0.005, 0.5, 0.5)
    assert (tone.SHARPEN_BASE, tone.GROUP_TOLERANCE) == (0.3, 0.2)
    # F22: the subject, not the scene, decides; partial compensation towards a bright target
    assert (tone.SUBJECT_TARGET, tone.SUBJECT_SHARE, tone.SUBJECT_BRIGHT) == (0.36, 0.5, 0.5)
    assert (tone.EV_MAX_HIGH_ISO, tone.ISO_SOFT, tone.ISO_HARD) == (1.25, 1600, 6400)
    assert (tone.UNCERTAIN_SHARE, tone.UNCERTAIN_EV_MAX) == (0.15, 1.0)
    # L12: 11 real sessions; she keeps a backlit subject at the level of any other photo
    assert (tone.BACKLIGHT_MIN, tone.BACKLIGHT_FULL, tone.BACKLIGHT_TARGET) == (0.05, 0.4, 0.36)
    assert (tone.STYLE_SHADOWS, tone.STYLE_HIGHLIGHTS) == (0.2, 0.2)
    assert (tone.BACKLIGHT_SHADOWS, tone.BACKLIGHT_HIGHLIGHTS) == (0.0, 0.3)
    assert (tone.HIGHLIGHT_SAFE, tone.BACKGROUND_LUMA, tone.BLOWN_LUMA) == (0.8, 0.45, 0.7)
    assert (tone.WHITE_LUMA, tone.UNLIT, tone.FIT_SHADOWS_STEP) == (0.9, 0.001, 0.1)
    assert (tone.CHANNEL_CLIP, tone.CHANNEL_GROWTH, tone.BACKGROUND_CLIP_SHARE) == (
        0.005,
        1.0,  # repair: only coloured clipping is counted, so what was there may double
        0.25,
    )
    assert (tone.GROUP_KEEP, tone.GROUP_PULL_MAX) == (0.5, 1.0)


def test_neutral_and_fixed():
    assert neutral() == {
        "exposure_ev": 0.0, "shadows": 0.0, "highlights": 0.0, "wb": CAPTURE,
        "denoise": 0.0, "sharpen": 0.0,
    }  # fmt: skip
    assert fixed() == {**neutral(), "exposure_ev": 0.5}
    neutral()["wb"]["gains"][0] = 9.0
    assert neutral()["wb"] == CAPTURE


def test_dark_stage_opens_the_subject_a_little_and_keeps_the_background():
    # repair: on a black stage the subject is followed in full, like under backlight
    result = propose(feats(lit50=0.2, q99=0.6, clip=0.0, dark=0.7))
    c = result["controls"]
    assert c["exposure_ev"] == pytest.approx(math.log2(0.36 / 0.2), abs=1e-4)
    assert 0 < c["exposure_ev"] < 1.0  # a subject that is nearly there is opened only a little
    # tune: Shadows open as on any lit scene; the curve multiplies, so black stays black
    assert c["shadows"] == pytest.approx(tone.STYLE_SHADOWS, abs=1e-4)
    assert c["highlights"] == pytest.approx(math.log2(0.6 * 2 ** c["exposure_ev"] / 0.8), abs=1e-3)
    assert "cena escura, fundo preservado" in result["review"]
    assert "ganho extremo" not in result["review"]


def test_underexposed_stage_is_limited_by_the_subject_headroom():
    result = propose(feats(lit50=0.04, q99=0.6, clip=0.0, dark=0.7))
    c = result["controls"]
    headroom = math.log2(0.98 / 0.6)
    assert c["exposure_ev"] == pytest.approx(headroom + 0.5, abs=1e-4)
    assert 0 < c["exposure_ev"] < EV_MAX
    # tune: half of what the headroom denies to Exposure goes to Shadows, as off the stage
    assert c["shadows"] == pytest.approx(
        tone.STYLE_SHADOWS + (EV_MAX - c["exposure_ev"]) / 2, abs=1e-4
    )
    assert c["highlights"] == pytest.approx(CURVE_MAX, abs=1e-4)  # holds what the gain pushes up
    # repair: the stage asks for the whole distance (3.2 EV), more than the limit, and says so
    assert "ganho extremo" in result["review"]
    assert "cena escura, fundo preservado" in result["review"]
    mild = propose(feats(lit50=0.1, q99=0.6, clip=0.0, dark=0.7))
    assert mild["controls"]["exposure_ev"] == pytest.approx(headroom + 0.5, abs=1e-4)
    assert "ganho extremo" not in mild["review"]


def test_bright_window_never_darkens_and_follows_the_subject():
    data = feats(lit50=0.3, q99=1.0, clip=0.15, dark=0.1)
    data.update(subject=0.05, subject_hi=0.12, subject_share=0.4, backlight=0.5)
    result = propose(data)
    c = result["controls"]
    assert c["exposure_ev"] == pytest.approx(EV_MAX, abs=1e-4)  # wanted log2(0.36/0.05) = 2.85
    assert c["highlights"] == pytest.approx(0.5, abs=1e-4)  # style 0.2 + backlight 0.3
    assert c["shadows"] == pytest.approx(0.2, abs=1e-4)  # L12: the usual style, no extra
    assert "área estourada, revisar realces" in result["review"]
    assert "ganho extremo" in result["review"]
    scene_only = propose(feats(lit50=0.3, q99=1.0, clip=0.15, dark=0.1))
    assert scene_only["controls"]["exposure_ev"] >= 0.0


def test_well_exposed_scene_stays_nearly_neutral():
    result = propose(feats(lit50=0.36, q99=0.7, clip=0.0, dark=0.35, iso=400))
    c = result["controls"]
    assert c["exposure_ev"] == pytest.approx(0.0, abs=1e-4)
    assert c["shadows"] == pytest.approx(tone.STYLE_SHADOWS, abs=1e-4)
    assert c["highlights"] == pytest.approx(tone.STYLE_HIGHLIGHTS, abs=1e-4)
    assert result["review"] == []
    before = np.float32(0.36)
    after = float(curve(before, c["shadows"], c["highlights"]))
    assert abs(math.log2(after / 0.36)) < 0.2


def test_small_reflection_does_not_hold_the_gain():
    result = propose(feats(lit50=0.09, q99=0.5, clip=0.003, dark=0.1))
    c = result["controls"]
    assert c["exposure_ev"] == pytest.approx(1.0, abs=1e-4)  # half of log2(0.36/0.09)
    assert c["highlights"] == pytest.approx(math.log2(0.5 * 2 / 0.8), abs=1e-4)
    assert c["shadows"] == pytest.approx(tone.STYLE_SHADOWS, abs=1e-4)
    assert "área estourada, revisar realces" not in result["review"]


def test_only_a_subject_that_is_too_bright_is_darkened():
    for level in (0.2, 0.3, 0.36, 0.45, 0.5):
        assert propose(feats(lit50=level, q99=0.8))["controls"]["exposure_ev"] >= 0.0
    assert propose(feats(lit50=0.45, q99=0.8))["controls"]["exposure_ev"] == 0.0
    mild = propose(feats(lit50=0.6, q99=0.8))
    assert mild["controls"]["exposure_ev"] == pytest.approx(math.log2(0.5 / 0.6), abs=1e-4)
    assert "ganho extremo" not in mild["review"]
    low = propose(feats(lit50=0.9, q99=0.95))
    assert low["controls"]["exposure_ev"] == pytest.approx(EV_MIN, abs=1e-4)
    assert "ganho extremo" in low["review"]
    for result in (low, mild):
        assert result["controls"]["shadows"] == 0.0
        assert result["controls"]["highlights"] == pytest.approx(tone.STYLE_HIGHLIGHTS, abs=1e-4)


def test_colourful_scene_keeps_capture_white_balance_and_ignores_extra_keys():
    result = propose(feats(chroma=[1.5, -1.5], q50=0.1, scene_ev=3.0, flash=True, lit90=0.4))
    assert result["controls"]["wb"] == CAPTURE
    assert result["controls"]["wb"] is not CAPTURE
    base = propose(feats())
    assert propose(feats(chroma=[1.5, -1.5], extra="x"))["controls"] == base["controls"]


def test_limits_over_a_grid():
    grid = itertools.product(
        (0.001, 0.02, 0.05, 0.1, 0.18, 0.3, 0.6),
        (0.2, 0.7, 0.98, 1.0),
        (0.0, 0.004, 0.01, 0.05, 0.5),
        (0.0, 0.3, 0.6, 0.95),
        (None, 0, 100, 800, 6400, 102400),
    )
    for lit50, q99, clip, dark, iso in grid:
        result = propose(feats(lit50=lit50, q99=q99, clip=clip, dark=dark, iso=iso))
        c = result["controls"]
        assert EV_MIN <= c["exposure_ev"] <= EV_MAX
        assert 0 <= c["shadows"] <= CURVE_MAX
        assert 0 <= c["highlights"] <= CURVE_MAX
        assert 0 <= c["denoise"] <= DENOISE_MAX
        assert c["sharpen"] == pytest.approx(0.3 * (1 - c["denoise"]), abs=1e-3)
        assert c["wb"] == CAPTURE
        assert all(isinstance(r, str) for r in result["review"])
        json.dumps(result, allow_nan=False)
        for key in ("exposure_ev", "shadows", "highlights", "denoise", "sharpen"):
            assert c[key] == round(c[key], 4)


def test_noise_follows_iso_and_applied_gain():
    assert propose(feats(iso=400))["controls"]["denoise"] == 0.0
    high = propose(feats(lit50=0.36, iso=6400))["controls"]
    assert high["exposure_ev"] == pytest.approx(0.0, abs=1e-4)
    assert high["denoise"] == pytest.approx(0.5, abs=1e-4)
    assert high["sharpen"] == pytest.approx(0.3 * 0.5, abs=1e-4)
    missing = propose(feats(iso=None))
    assert missing["controls"]["denoise"] == 0.0
    assert "ISO ausente" in missing["review"]
    assert missing["controls"]["sharpen"] == pytest.approx(0.3, abs=1e-4)
    assert "ISO ausente" in propose(feats(iso=0))["review"]
    flat = propose(feats(lit50=0.36, q99=0.5, iso=800))["controls"]
    lifted = propose(feats(lit50=0.09, q99=0.5, iso=800))["controls"]
    assert flat["denoise"] == 0.0
    assert lifted["exposure_ev"] == pytest.approx(1.0, abs=1e-4)
    assert lifted["denoise"] == pytest.approx(1 / 3 * 0.5, abs=1e-4)
    assert lifted["denoise"] > flat["denoise"]


def test_propose_does_not_mutate_input():
    data = feats(chroma=[0.1, 0.2])
    before = json.dumps(data, sort_keys=True)
    propose(data)
    assert json.dumps(data, sort_keys=True) == before


def member(shadows=0.0, highlights=0.0, ev=0.0, review=()):
    controls = {**neutral(), "shadows": shadows, "highlights": highlights, "exposure_ev": ev}
    controls.update(denoise=0.1, sharpen=0.27)
    return {"controls": controls, "review": list(review)}


def test_resolve_shares_group_median_within_tolerance():
    proposals = {
        "a": member(0.1, 0.0, ev=0.3),
        "b": member(0.2, 0.1, ev=0.9),
        "c": member(0.3, 0.2, ev=-0.2),
    }
    result = resolve(proposals)
    for key, ev, hl in (("a", 0.3, 0.0), ("b", 0.9, 0.1), ("c", -0.2, 0.2)):
        c = result[key]["controls"]
        assert c["shadows"] == pytest.approx(0.2, abs=1e-4)
        assert c["highlights"] == pytest.approx(max(hl, 0.1), abs=1e-4)
        assert c["exposure_ev"] == ev
        assert c["denoise"] == 0.1
        assert c["sharpen"] == 0.27
        assert c["wb"] == CAPTURE
        assert result[key]["review"] == []


def test_resolve_marks_outside_tolerance_and_isolated_members():
    proposals = {
        "a": member(0.0, 0.0),
        "b": member(0.0, 0.0),
        "c": member(0.0, 0.0),
        "d": member(0.05, 0.0),
        "far": member(0.5, 0.0),
        "odd": member(0.6, 0.6, review=["x"]),
    }
    result = resolve(proposals, exceptions=("odd",))
    assert result["a"]["controls"]["shadows"] == 0.0
    assert result["d"]["controls"]["shadows"] == 0.0  # median of the five, without odd
    assert "exceção do grupo" not in result["d"]["review"]
    assert result["far"]["controls"]["shadows"] == 0.5
    assert "exceção do grupo" in result["far"]["review"]
    assert "exceção do grupo" not in result["a"]["review"]
    assert result["odd"]["controls"]["shadows"] == 0.6
    assert result["odd"]["controls"]["highlights"] == 0.6
    assert result["odd"]["review"] == ["x", "quadro isolado do grupo"]


def test_resolve_median_excludes_exceptions_and_does_not_mutate():
    proposals = {"a": member(0.2), "b": member(0.2), "odd": member(0.6)}
    snapshot = json.dumps(proposals, sort_keys=True)
    result = resolve(proposals, ["odd"])
    assert json.dumps(proposals, sort_keys=True) == snapshot
    assert result["a"]["controls"]["shadows"] == 0.2
    assert result["odd"]["controls"]["shadows"] == 0.6
    assert result is not proposals
    assert result["a"]["controls"] is not proposals["a"]["controls"]


def test_resolve_single_member_group_is_unchanged():
    proposals = {"a": member(0.3, 0.4, ev=1.0, review=["y"])}
    assert resolve(proposals) == proposals
    assert resolve(proposals, ["a"])["a"]["review"] == ["y", "quadro isolado do grupo"]


SETTINGS = [(0.0, 0.0), (0.3, 0.0), (0.0, 0.5), (0.6, 0.6), (0.2, 0.2), (0.6, 0.0)]


@pytest.mark.parametrize(("shadows", "highlights"), SETTINGS)
def test_curve_is_monotonic_and_bounded(shadows, highlights):
    y = np.linspace(0, 3, 6001)
    out = curve(y, shadows, highlights)
    assert out.shape == y.shape
    assert np.all(np.diff(out) >= -1e-9)
    assert out[0] == 0.0
    assert curve(np.array([0.0]), shadows, highlights)[0] == 0.0
    if highlights > 0:
        assert out.max() <= 1.0 + 1e-9


def test_curve_identity_and_effects():
    y = np.linspace(0, 1, 101)
    assert np.allclose(curve(y, 0.0, 0.0), y, atol=1e-9)
    assert np.all(curve(y, 0.5, 0.0) >= y - 1e-9)
    assert curve(np.array([0.2]), 0.5, 0.0)[0] > 0.2
    soft = curve(np.array([0.95]), 0.0, 0.5)[0]
    assert soft < 0.95
    k = 0.5
    assert curve(np.array([k]), 0.0, 0.5)[0] == pytest.approx(k)
    assert curve(np.array([0.3]), 0.0, 0.5)[0] == pytest.approx(0.3)


def test_blur_preserves_constant_and_mass():
    flat = np.full((20, 30), 0.37, dtype=np.float32)
    assert np.allclose(blur(flat, 1.5), 0.37, atol=1e-5)
    assert blur(flat, 1.5).shape == flat.shape
    spike = np.zeros((21, 21), dtype=np.float32)
    spike[10, 10] = 1.0
    out = blur(spike, 1.0)
    assert out.sum() == pytest.approx(1.0, abs=1e-4)
    assert out[10, 10] < 1.0
    assert out[10, 10] == out.max()


def pic(value=0.1, shape=(16, 20)):
    return np.full((*shape, 3), value, dtype=np.float32)


def test_apply_neutral_is_identity_within_unit_range():
    rng = np.random.default_rng(1)
    image = rng.random((12, 14, 3), dtype=np.float32)
    out = apply(image, neutral())
    assert out.dtype == np.float32
    assert np.allclose(out, image, atol=1e-6)
    over = np.array([[[1.4, -0.2, 0.5]]], dtype=np.float32)
    assert np.allclose(apply(over, neutral()), [[[1.0, 0.0, 0.5]]], atol=1e-6)


def test_apply_exposure_doubles_unsaturated_values():
    out = apply(pic(0.1), {**neutral(), "exposure_ev": 1.0})
    assert np.allclose(out, 0.2, atol=1e-6)
    assert np.allclose(apply(pic(0.1), {**neutral(), "exposure_ev": -1.0}), 0.05, atol=1e-6)


def test_apply_keeps_black_black_and_stays_in_range():
    black = np.zeros((8, 8, 3), dtype=np.float32)
    controls = {**neutral(), "shadows": 0.6, "highlights": 0.6, "exposure_ev": 1.0}
    assert np.array_equal(apply(black, controls), black)
    bright = np.random.default_rng(2).random((8, 8, 3), dtype=np.float32) * 4
    out = apply(bright, {**controls, "denoise": 0.5, "sharpen": 0.3})
    assert out.dtype == np.float32
    assert out.min() >= 0.0
    assert out.max() <= 1.0


def test_apply_preserves_chroma_and_does_not_mutate_input():
    image = np.empty((8, 8, 3), dtype=np.float32)
    image[:] = [0.10, 0.06, 0.03]
    image[:, 4:] = [0.20, 0.10, 0.05]
    copy = image.copy()
    controls = {**neutral(), "shadows": 0.5, "highlights": 0.3, "exposure_ev": 0.5}
    out = apply(image, controls)
    assert np.array_equal(image, copy)
    assert np.all(out < 1.0)
    for before, after in ((image[0, 0], out[0, 0]), (image[0, 7], out[0, 7])):
        assert after[0] / after[1] == pytest.approx(before[0] / before[1], rel=1e-4)
        assert after[2] / after[1] == pytest.approx(before[2] / before[1], rel=1e-4)
    assert out[0, 0, 1] > image[0, 0, 1]


def test_apply_white_balance_gains():
    wb = {"mode": "manual", "gains": [2.0, 1.0, 0.5]}
    out = apply(pic(0.1), {**neutral(), "wb": wb})
    assert out[0, 0] == pytest.approx([0.2, 0.1, 0.05], abs=1e-6)


def test_apply_denoise_reduces_noise_variance():
    rng = np.random.default_rng(3)
    noisy = (0.3 + rng.normal(0, 0.05, (48, 48, 3))).clip(0, 1).astype(np.float32)
    base = apply(noisy, neutral())
    clean = apply(noisy, {**neutral(), "denoise": 0.5})
    assert clean.var() < base.var() * 0.8
    assert abs(clean.mean() - base.mean()) < 0.01


def test_apply_sharpen_does_not_create_large_halo():
    step = np.full((16, 32, 3), 0.2, dtype=np.float32)
    step[:, 16:] = 0.6
    out = apply(step, {**neutral(), "sharpen": 0.3})
    delta = np.abs(out - step)
    assert delta.max() > 0.001
    assert delta.max() <= 0.05
    assert out[:, 16].mean() > out[:, 15].mean()


def test_recipe_has_v1_fields_and_nothing_from_the_final():
    item = {"path": "a.jpg", "sha256": "ab" * 32, "kind": "jpeg", "reference": False}
    group = {"id": "g1234abcd", "members": ["a.jpg"]}
    doc = {"revision": 3, "session": "s"}
    engine = {"name": "fotolote", "version": "1"}
    result = recipe(item, group, doc, engine, propose(feats()))
    assert result == {
        "schema": 1,
        "path": "a.jpg",
        "source": "ab" * 32,
        "group": "g1234abcd",
        "groups_revision": 3,
        "engine": engine,
        "author": "automática",
        "controls": propose(feats())["controls"],
        "review": [],
    }
    text = json.dumps(result)
    assert "PRONTAS" not in text and "reference" not in text
    json.dumps(result, allow_nan=False)


def solid_frame(pixel, shape=(40, 50)):
    return np.broadcast_to(np.asarray(pixel, dtype=np.float32), (*shape, 3)).copy()


def measured(linear, iso=400):
    lum = linear @ tone.LUMA
    lit = lum[lum >= 0.01]
    return {
        "lit50": float(np.quantile(lit, 0.5)),
        "q99": float(np.quantile(lum, 0.99)),
        "clip": float(tone.clipped(linear)),
        "dark": float((lum < 0.01).mean()),
        "iso": iso,
    }


def flat(controls):
    return {**controls, "denoise": 0.0, "sharpen": 0.0}


def excess(linear, controls):
    out = apply(linear, flat(controls))
    return float(tone.clipped(out)) - float(tone.clipped(linear)) - tone.CLIP_SOFT


def manual(ev=0.0, shadows=0.0, highlights=0.0, iso=400):
    controls = {**neutral(), "exposure_ev": ev, "shadows": shadows, "highlights": highlights}
    controls["denoise"], controls["sharpen"] = (round(v, 4) for v in tone.noise(iso, ev))
    return {"controls": controls, "review": []}


def red_stage():
    frame = solid_frame([0.02, 0.02, 0.02])
    frame[:8, :10] = [0.9, 0.05, 0.05]
    return frame


def test_fit_constants_and_clipped():
    assert (tone.FIT_STEP, tone.FIT_HIGHLIGHTS, tone.CLIP_LEVEL) == (0.25, 0.3, 0.98)
    frame = solid_frame([0.1, 0.1, 0.1])
    frame[:10, :10] = [0.98, 0.0, 0.0]
    assert tone.clipped(frame) == pytest.approx(100 / 2000)
    assert tone.clipped(solid_frame([0.5, 0.5, 0.5])) == 0.0


def test_noise_matches_the_old_inline_formulas():
    assert tone.noise(None, 0.0) == (0.0, tone.SHARPEN_BASE)
    assert tone.noise(0, 1.0) == (0.0, tone.SHARPEN_BASE)
    assert tone.noise(400, 0.0) == (0.0, tone.SHARPEN_BASE)
    assert tone.noise(6400, 0.0) == (0.5, pytest.approx(0.15))
    assert tone.noise(6400, -1.0) == tone.noise(6400, 0.0)
    assert tone.noise(800, 1.0)[0] == pytest.approx(0.1667, abs=1e-4)
    for iso, ev in ((100, 0.2), (1600, 0.7), (3200, 1.5)):
        c = propose(feats(lit50=0.18 * 2**-ev, q99=0.3, iso=iso))["controls"]
        denoise, sharpen = tone.noise(iso, c["exposure_ev"])
        assert (c["denoise"], c["sharpen"]) == (round(denoise, 4), round(sharpen, 4))


def test_fit_stops_channel_clipping_the_input_did_not_have():
    frame = solid_frame([0.0, 0.0, 0.0])
    frame[:8, :10] = [0.9, 0.05, 0.05]
    proposal = propose(measured(frame))
    controls = proposal["controls"]
    assert controls["exposure_ev"] > 0.25
    assert excess(frame, controls) > 0  # the defect: the recipe clips what the input did not
    before = json.dumps(proposal, sort_keys=True)
    fitted = tone.fit(frame, proposal, 400)
    assert json.dumps(proposal, sort_keys=True) == before
    assert excess(frame, fitted["controls"]) <= 0
    assert "ganho reduzido para proteger realces" in fitted["review"]
    assert fitted["controls"]["exposure_ev"] < controls["exposure_ev"]
    denoise, sharpen = tone.noise(400, fitted["controls"]["exposure_ev"])
    assert fitted["controls"]["denoise"] == round(denoise, 4)
    assert fitted["controls"]["sharpen"] == round(sharpen, 4)
    # tune: the stage now opens Shadows, and they are released last when the light needs it
    assert controls["shadows"] == pytest.approx(tone.STYLE_SHADOWS, abs=1e-4)
    assert fitted["controls"]["shadows"] == 0.0 and fitted["controls"]["exposure_ev"] == 0.0
    assert fitted["controls"]["wb"] == CAPTURE


def test_fit_leaves_safe_frames_untouched():
    frame = solid_frame([0.09, 0.09, 0.09])
    proposal = propose(measured(frame))
    snapshot = json.dumps(proposal, sort_keys=True)
    fitted = tone.fit(frame, proposal, 400)
    assert fitted == proposal
    assert fitted is not proposal
    assert fitted["controls"] is not proposal["controls"]
    assert json.dumps(proposal, sort_keys=True) == snapshot
    assert fitted["review"] == proposal["review"]


def test_fit_never_touches_zero_or_negative_exposure():
    frame = solid_frame([0.02, 0.02, 0.02])
    frame[:8, :10] = [0.97, 0.02, 0.02]
    for ev in (-0.3, 0.0):
        proposal = manual(ev=ev, shadows=0.6)
        assert excess(frame, proposal["controls"]) > 0
        fitted = tone.fit(frame, proposal, 400, relax_shadows=False)
        assert fitted["controls"]["exposure_ev"] == ev
        assert fitted["controls"]["shadows"] == 0.6
        assert fitted["controls"]["wb"] == CAPTURE
        assert fitted["controls"]["highlights"] == 0.3
        assert "realces no limite" in fitted["review"]
    assert tone.fit(solid_frame([1.0, 1.0, 1.0]), manual(ev=-0.2), 400) == manual(ev=-0.2)


def test_fit_highlight_shoulder_alone_can_be_enough():
    frame = solid_frame([0.7, 0.7 * 0.9, 0.7 * 0.8])
    proposal = manual(ev=0.5)
    assert excess(frame, proposal["controls"]) > 0
    fitted = tone.fit(frame, proposal, 400)
    assert excess(frame, fitted["controls"]) <= 0
    assert fitted["controls"]["exposure_ev"] == 0.5
    assert fitted["controls"]["highlights"] == 0.3
    assert "ganho reduzido para proteger realces" in fitted["review"]
    assert "realces no limite" not in fitted["review"]


def test_fit_ends_at_zero_exposure_and_flags_the_limit():
    frame = solid_frame([0.02, 0.02, 0.02])
    frame[:8, :10] = [0.95, 0.02, 0.02]
    fitted = tone.fit(frame, manual(ev=1.5, shadows=0.6), 400, relax_shadows=False)
    assert fitted["controls"]["exposure_ev"] == 0.0
    assert excess(frame, fitted["controls"]) > 0
    assert fitted["review"][-2:] == ["ganho reduzido para proteger realces", "realces no limite"]
    assert fitted["controls"]["denoise"] == 0.0
    assert fitted["controls"]["sharpen"] == tone.SHARPEN_BASE


def test_fit_keeps_existing_review_reasons():
    proposal = manual(ev=1.5)
    proposal["review"] = ["ISO ausente"]
    fitted = tone.fit(red_stage(), proposal, None)
    assert fitted["review"][0] == "ISO ausente"
    assert fitted["controls"]["denoise"] == 0.0
    assert proposal["review"] == ["ISO ausente"]


def test_resolve_never_lowers_individual_highlights():
    proposals = {"a": member(0.0, 0.0), "b": member(0.1, 0.15), "c": member(0.3, 0.3)}
    result = resolve(proposals)
    assert result["c"]["controls"]["highlights"] == 0.3
    assert result["a"]["controls"]["highlights"] == 0.15
    assert result["b"]["controls"]["highlights"] == 0.15
    assert [result[k]["controls"]["shadows"] for k in "abc"] == [0.1, 0.1, 0.1]


def test_unlit_frame_gets_neutral_tone_and_its_own_reason():
    result = propose(feats(lit50=0.0, q99=0.0, clip=0.0, dark=1.0))
    c = result["controls"]
    assert (c["exposure_ev"], c["shadows"], c["highlights"]) == (0.0, 0.0, 0.0)
    assert "sem área iluminada mensurável" in result["review"]
    assert "ganho extremo" not in result["review"]
    assert (c["denoise"], c["sharpen"]) == tone.noise(400, 0.0)


def test_normalize_controls_clamps_preserves_defaults_and_never_mutates():
    raw = {
        "exposure_ev": 9.5,
        "shadows": -2.4,
        "highlights": 3.1,
        "whites": 1.8,
        "blacks": -1.9,
        "temperature": 2.2,
        "bw": 1,
        "denoise": 9.0,
        "sharpen": -0.5,
        "wb": {"mode": "captura", "gains": [10.0, 1.0, 0.05]},
    }
    before = json.dumps(raw, sort_keys=True)
    normalized = tone.normalize_controls(raw)
    assert json.dumps(raw, sort_keys=True) == before
    assert normalized is not raw
    assert normalized["wb"] is not raw["wb"]
    assert normalized["exposure_ev"] == 3.0
    assert normalized["shadows"] == -1.0
    assert normalized["highlights"] == 1.0
    assert normalized["whites"] == 1.0
    assert normalized["blacks"] == -1.0
    assert normalized["temperature"] == 1.0
    assert normalized["bw"] is True
    assert normalized["denoise"] == DENOISE_MAX
    assert normalized["sharpen"] == 0.0
    assert normalized["wb"]["gains"] == [4.0, 1.0, 0.25]

    defaults = tone.normalize_controls({})
    assert defaults == {
        "exposure_ev": 0.0,
        "shadows": 0.0,
        "highlights": 0.0,
        "whites": 0.0,
        "blacks": 0.0,
        "temperature": 0.0,
        "bw": False,
        "wb": CAPTURE,
        "denoise": 0.0,
        "sharpen": 0.0,
    }
    with pytest.raises(ValueError):
        tone.normalize_controls("invalido")
    with pytest.raises(ValueError):
        tone.normalize_controls({"exposure_ev": float("nan")})
    with pytest.raises(ValueError):
        tone.normalize_controls({"temperature": float("inf")})


def test_apply_backward_compatibility_when_optional_f05_keys_omitted():
    rng = np.random.default_rng(42)
    frame = rng.random((24, 32, 3), dtype=np.float32)
    f04_controls = {
        "exposure_ev": 0.45,
        "shadows": 0.35,
        "highlights": 0.25,
        "wb": {"mode": "captura", "gains": [1.05, 1.0, 0.95]},
        "denoise": 0.15,
        "sharpen": 0.25,
    }
    with_zeros = {
        **f04_controls,
        "whites": 0.0,
        "blacks": 0.0,
        "temperature": 0.0,
        "bw": False,
    }
    out_f04 = apply(frame, f04_controls)
    out_f05_zero = apply(frame, with_zeros)
    assert np.array_equal(out_f04, out_f05_zero)


def test_apply_whites_and_blacks_adjust_tonal_extremes():
    ramp = np.linspace(0.02, 0.92, 19, dtype=np.float32).reshape(1, 19, 1)
    frame = np.repeat(ramp, 3, axis=2)
    base = apply(frame, neutral())

    whites_up = apply(frame, {**neutral(), "whites": 0.8})
    whites_down = apply(frame, {**neutral(), "whites": -0.8})
    assert whites_up[0, -2, 0] > base[0, -2, 0]
    assert whites_down[0, -2, 0] < base[0, -2, 0]
    # Whites affect upper tones much more than deep shadows
    assert (whites_up[0, -2, 0] - base[0, -2, 0]) > (whites_up[0, 1, 0] - base[0, 1, 0])

    blacks_up = apply(frame, {**neutral(), "blacks": 0.8})
    blacks_down = apply(frame, {**neutral(), "blacks": -0.8})
    assert blacks_up[0, 1, 0] > base[0, 1, 0]
    assert blacks_down[0, 1, 0] < base[0, 1, 0]
    # Blacks affect lower tones much more than bright highlights
    assert abs(blacks_up[0, 1, 0] - base[0, 1, 0]) > abs(blacks_up[0, -2, 0] - base[0, -2, 0])


def test_apply_negative_shadows_and_negative_highlights():
    ramp = np.linspace(0.05, 0.90, 18, dtype=np.float32).reshape(1, 18, 1)
    frame = np.repeat(ramp, 3, axis=2)
    base = apply(frame, neutral())

    neg_shadows = apply(frame, {**neutral(), "shadows": -0.6})
    assert neg_shadows[0, 2, 0] < base[0, 2, 0]
    assert np.all(np.diff(neg_shadows[0, :, 0]) >= -1e-6)

    neg_highlights = apply(frame, {**neutral(), "highlights": -0.6})
    assert neg_highlights[0, -2, 0] > base[0, -2, 0]
    assert np.all(np.diff(neg_highlights[0, :, 0]) >= -1e-6)


def test_apply_temperature_warm_and_cool():
    gray = solid_frame([0.25, 0.25, 0.25], shape=(8, 8))
    warm = apply(gray, {**neutral(), "temperature": 0.7})
    cool = apply(gray, {**neutral(), "temperature": -0.7})

    assert warm[0, 0, 0] > 0.25  # warm raises R
    assert warm[0, 0, 2] < 0.25  # warm lowers B
    assert cool[0, 0, 2] > 0.25  # cool raises B
    assert cool[0, 0, 0] < 0.25  # cool lowers R


def test_apply_bw_yields_neutral_rec709_luminance_and_false_preserves_color():
    color_frame = solid_frame([0.50, 0.20, 0.10], shape=(10, 12))
    mono = apply(color_frame, {**neutral(), "bw": True})
    expected_luma = 0.50 * 0.2126 + 0.20 * 0.7152 + 0.10 * 0.0722
    assert mono.dtype == np.float32
    assert np.allclose(mono[..., 0], mono[..., 1], atol=1e-6)
    assert np.allclose(mono[..., 1], mono[..., 2], atol=1e-6)
    assert mono[0, 0, 0] == pytest.approx(expected_luma, abs=1e-5)

    kept = apply(color_frame, {**neutral(), "bw": False})
    assert kept[0, 0, 0] > kept[0, 0, 1] > kept[0, 0, 2]


@pytest.mark.parametrize("blacks_val", [0.5, 1.0])
def test_positive_blacks_is_continuous_at_zero_without_chroma_explosion(blacks_val):
    assert curve(np.array([0.0]), 0.0, 0.0, blacks=blacks_val)[0] == 0.0

    pure_black = np.array([[[0.0, 0.0, 0.0]]], dtype=np.float32)
    near_black = np.array([[[0.0005, 0.0005, 0.0005]]], dtype=np.float32)
    chroma_toe = np.array([[[0.001, 0.0, 0.0]]], dtype=np.float32)

    controls = {**neutral(), "blacks": blacks_val}
    out_zero = apply(pure_black, controls)
    out_near = apply(near_black, controls)
    out_chroma = apply(chroma_toe, controls)

    assert np.array_equal(out_zero, pure_black)
    # Continuity near zero: no abrupt jump from 0.0 to ~0.20
    assert float(out_near.max()) < 0.05
    assert float(out_near[0, 0, 0]) > 0.0005
    # No 1/y chromatic explosion on tiny single-channel values
    assert float(out_chroma.max()) < 0.30


def test_curve_highlight_recovery_is_monotonic_up_to_one():
    sample = np.array([0.8], dtype=np.float32)
    levels = (0.5, 0.9, 0.95, 0.99, 1.0)
    values = [float(curve(sample, 0.0, h)[0]) for h in levels]
    for prev_val, next_val in itertools.pairwise(values):
        assert next_val <= prev_val + 1e-7


def test_controls_without_geometry_have_no_geometry_key_and_stay_identical():
    plain = tone.normalize_controls(neutral())
    assert "geometry" not in plain
    for neutral_geo in (None, {}, {"rotate_deg": 0, "crop": None}):
        assert tone.normalize_controls({**neutral(), "geometry": neutral_geo}) == plain


def test_controls_keep_a_valid_geometry_normalized_and_reject_a_bad_one():
    geo = {"rotate_deg": 1.234, "crop": [0.1, 0.1, 0.9, 0.9]}
    out = tone.normalize_controls({**neutral(), "geometry": geo})
    assert out["geometry"] == {
        "rotate_deg": 1.23,
        "crop": [0.1, 0.1, 0.9, 0.9],
        "origem": "manual",
    }
    assert tone.normalize_controls(out) == out
    for bad in ({"rotate_deg": 60}, {"crop": [0.5, 0, 0.4, 1]}, "x", {"foo": 1}):
        with pytest.raises(ValueError):
            tone.normalize_controls({**neutral(), "geometry": bad})


def test_apply_ignores_the_geometry_key():
    image = np.random.default_rng(5).random((6, 8, 3)).astype(np.float32)
    controls = {**neutral(), "exposure_ev": 0.3}
    with_geo = tone.normalize_controls({**controls, "geometry": {"rotate_deg": 2.0}})
    assert np.array_equal(apply(image, with_geo), apply(image, tone.normalize_controls(controls)))


# ------------------------------------------------- F22: the subject decides the first edit


def scene(background, subject=None, box=(15, 45, 24, 56), shape=(60, 80)):
    """Linear thumbnail with a soft texture: a background and an optional subject block."""
    yy, xx = np.mgrid[0 : shape[0], 0 : shape[1]].astype(np.float32)
    texture = 0.9 + 0.1 * np.sin(xx / 5.0) * np.cos(yy / 4.0)
    thumb = np.empty((*shape, 3), np.float32)
    thumb[:] = (background * texture)[..., None]
    if subject is not None:
        y0, y1, x0, x1 = box
        thumb[y0:y1, x0:x1] = (subject * texture[y0:y1, x0:x1])[..., None]
    return np.clip(thumb, 0.0, 1.0)


def automatic(thumb, iso=400, **exposure):
    data = {**features.frame_stats(thumb), "iso": iso, **exposure}
    return tone.fit(thumb, propose(data), iso), data


def block_level(thumb, controls, box=(15, 45, 24, 56)):
    y0, y1, x0, x1 = box
    out = apply(thumb, flat(controls)) @ tone.LUMA
    return float(np.median(out[y0:y1, x0:x1]))


def test_f22_backlit_subject_is_opened_and_the_bright_background_is_held():
    thumb = scene(1.2, 0.07)  # background blown in most of the frame
    result, data = automatic(thumb)
    c = result["controls"]
    assert data["lit50"] > 0.5  # the old rule looked here and darkened the frame
    assert c["exposure_ev"] >= 1.0
    assert block_level(thumb, c) > 2.5 * 0.07
    assert c["highlights"] >= tone.STYLE_HIGHLIGHTS + tone.BACKLIGHT_HIGHLIGHTS - 1e-4
    assert c["shadows"] >= tone.STYLE_SHADOWS + tone.BACKLIGHT_SHADOWS - 1e-4
    out = apply(thumb, flat(c))
    subject_clip = float((out[15:45, 24:56] >= tone.CLIP_LEVEL).any(axis=-1).mean())
    assert subject_clip == 0.0


def test_f22_bright_background_alone_never_gives_negative_exposure():
    for background in (0.5, 0.7, 0.93, 1.2):
        for subject in (0.03, 0.1, 0.2, 0.35):
            result, _ = automatic(scene(background, subject))
            assert result["controls"]["exposure_ev"] >= 0.0, (background, subject)
    grid = itertools.product((0.02, 0.1, 0.3, 0.5), (0.0, 0.2, 0.6, 1.0), (0.0, 0.1, 0.5))
    for level, backlight, clip in grid:
        data = feats(lit50=0.6, q99=1.0, clip=clip)
        data.update(subject=level, subject_hi=level, subject_share=0.5, backlight=backlight)
        assert propose(data)["controls"]["exposure_ev"] >= 0.0


def test_f22_small_subject_on_a_black_stage_is_opened_with_care():
    box = (26, 34, 35, 45)
    thumb = scene(0.0, 0.08, box=box)
    result, data = automatic(thumb)
    c = result["controls"]
    assert data["subject_share"] < tone.UNCERTAIN_SHARE
    assert 0.5 <= c["exposure_ev"] <= tone.UNCERTAIN_EV_MAX
    assert c["shadows"] == 0.0
    assert "cena escura, fundo preservado" in result["review"]
    assert "assunto pequeno, conferir a luz" in result["review"]
    out = apply(thumb, flat(c)) @ tone.LUMA
    assert float(out[:10].max()) == 0.0  # the stage stays black
    assert block_level(thumb, c, box) > 0.08


def test_f22_large_subject_on_a_dark_stage_is_opened_further():
    thumb = scene(0.0, 0.05)
    result, data = automatic(thumb)
    assert data["subject_share"] >= tone.UNCERTAIN_SHARE
    assert result["controls"]["exposure_ev"] > tone.UNCERTAIN_EV_MAX
    assert result["controls"]["shadows"] == pytest.approx(tone.STYLE_SHADOWS, abs=1e-4)  # tune
    assert "assunto pequeno, conferir a luz" not in result["review"]


def test_f22_uniform_well_exposed_scene_is_nearly_neutral():
    thumb = scene(0.36)
    result, _ = automatic(thumb)
    c = result["controls"]
    assert abs(c["exposure_ev"]) <= 0.1
    after = float(np.median(apply(thumb, flat(c)) @ tone.LUMA))
    assert abs(math.log2(after / float(np.median(thumb @ tone.LUMA)))) < 0.25
    assert result["review"] == []
    grey, _ = automatic(scene(0.18))
    assert 0.3 <= grey["controls"]["exposure_ev"] <= 0.7  # brighter, never a full stop


def test_f22_subject_that_is_really_blown_is_reduced():
    result, data = automatic(scene(0.2, 0.97, box=(10, 50, 16, 64)))
    c = result["controls"]
    assert data["subject"] > tone.SUBJECT_BRIGHT
    assert EV_MIN <= c["exposure_ev"] < -0.3
    assert c["shadows"] == 0.0


def test_f22_very_dark_scene_at_high_iso_is_limited_and_denoised():
    thumb = scene(0.008, 0.012)
    result, _ = automatic(thumb, iso=12800)
    c = result["controls"]
    assert c["exposure_ev"] == pytest.approx(tone.EV_MAX_HIGH_ISO, abs=1e-4)
    assert "ganho extremo" in result["review"]
    assert c["denoise"] == DENOISE_MAX
    low_iso, _ = automatic(thumb, iso=200)
    assert low_iso["controls"]["exposure_ev"] == pytest.approx(EV_MAX, abs=1e-4)
    middle, _ = automatic(thumb, iso=3200)
    assert tone.EV_MAX_HIGH_ISO < middle["controls"]["exposure_ev"] < EV_MAX


def test_f22_frame_without_a_clear_subject_is_left_alone_and_flagged():
    result, data = automatic(scene(0.0))
    c = result["controls"]
    assert data["subject"] is None
    assert (c["exposure_ev"], c["shadows"], c["highlights"]) == (0.0, 0.0, 0.0)
    assert "sem área iluminada mensurável" in result["review"]
    legacy = propose({"lit50": 0.2, "q99": 0.5, "clip": 0.0, "dark": 0.0, "iso": 400})
    assert legacy["controls"]["exposure_ev"] > 0  # old measurements without a subject still work


def test_f22_proposal_is_deterministic_and_never_mutates_the_thumbnail():
    thumb = scene(0.93, 0.07)
    before = thumb.copy()
    first, data = automatic(thumb)
    second, again = automatic(thumb)
    assert first == second and data == again
    assert np.array_equal(thumb, before)
    json.dumps(first, allow_nan=False)


def bracket(levels, offsets, iso=400):
    """One scene shot with different capture exposures; `offsets` are EV on the shutter."""
    thumbs, proposals, measured_by = {}, {}, {}
    for i, (level, offset) in enumerate(zip(levels, offsets, strict=True)):
        name = f"f{i}.jpg"
        thumbs[name] = scene(level * 0.7, level)
        exposure = {} if offset is None else {"time": 0.01 * 2**offset, "aperture": 4.0}
        proposals[name], measured_by[name] = automatic(thumbs[name], iso=iso, **exposure)
    return thumbs, proposals, measured_by


def levels_of(thumbs, proposals):
    return [math.log2(block_level(thumbs[n], proposals[n]["controls"])) for n in sorted(thumbs)]


def test_f22_same_scene_in_three_capture_exposures_ends_at_the_same_level():
    thumbs, proposals, measured_by = bracket((0.06, 0.12, 0.24), (-1.0, 0.0, 1.0))
    alone = levels_of(thumbs, proposals)
    assert max(alone) - min(alone) > 0.4  # each frame alone only compensates half
    snapshot = json.dumps(proposals, sort_keys=True)
    result = resolve(proposals, features=measured_by)
    assert json.dumps(proposals, sort_keys=True) == snapshot
    together = levels_of(thumbs, result)
    assert max(together) - min(together) < 0.15
    evs = [result[n]["controls"]["exposure_ev"] for n in sorted(result)]
    assert evs[0] > evs[1] > evs[2]
    assert evs[1] == pytest.approx(proposals["f1.jpg"]["controls"]["exposure_ev"], abs=0.05)
    for name in result:
        c = result[name]["controls"]
        assert (c["denoise"], c["sharpen"]) == tone.noise(400, c["exposure_ev"])
        assert c["exposure_ev"] == round(c["exposure_ev"], 4)
    assert resolve(proposals, features=measured_by) == result


def test_f22_same_light_different_subject_does_not_jump():
    _thumbs, proposals, measured_by = bracket((0.06, 0.2, 0.2, 0.2), (0.0, 0.0, 0.0, 0.0))
    own = [proposals[n]["controls"]["exposure_ev"] for n in sorted(proposals)]
    result = resolve(proposals, features=measured_by)
    evs = [result[n]["controls"]["exposure_ev"] for n in sorted(result)]
    assert own[0] - own[1] > 0.6
    assert 0.2 < evs[0] - evs[1] < 0.6 * (own[0] - own[1])  # smoothed, the difference survives
    assert evs[1:] == pytest.approx(own[1:], abs=1e-4)


def test_f22_smoothing_skips_isolated_unlit_and_frames_without_capture_data():
    _thumbs, proposals, measured_by = bracket(
        (0.06, 0.12, 0.24, 0.24, 0.24), (-1.0, 0.0, 1.0, None, 1.0)
    )
    proposals["preta.jpg"], measured_by["preta.jpg"] = automatic(scene(0.0), time=0.01, aperture=4)
    result = resolve(proposals, ["f4.jpg"], features=measured_by)
    for name in ("f3.jpg", "f4.jpg", "preta.jpg"):
        assert result[name]["controls"]["exposure_ev"] == proposals[name]["controls"]["exposure_ev"]
    assert (
        result["f0.jpg"]["controls"]["exposure_ev"] > proposals["f0.jpg"]["controls"]["exposure_ev"]
    )
    partial = {k: v for k, v in measured_by.items() if k != "f1.jpg"}  # one has no measurements
    assert resolve(proposals, ["f4.jpg"], features=partial)["f1.jpg"] == {
        **proposals["f1.jpg"],
        "controls": resolve(proposals, ["f4.jpg"])["f1.jpg"]["controls"],
        "review": resolve(proposals, ["f4.jpg"])["f1.jpg"]["review"],
    }
    untouched = resolve(proposals)
    for name in proposals:
        assert (
            untouched[name]["controls"]["exposure_ev"] == proposals[name]["controls"]["exposure_ev"]
        )


def test_f22_smoothing_never_goes_negative_without_a_brighter_capture_and_is_bounded():
    _thumbs, proposals, measured_by = bracket((0.4, 0.1, 0.1, 0.1), (0.0, 0.0, 0.0, 0.0))
    result = resolve(proposals, features=measured_by)
    assert result["f0.jpg"]["controls"]["exposure_ev"] >= 0.0
    _thumbs, proposals, measured_by = bracket((0.02, 0.3, 0.3, 0.3), (-4.0, 0.0, 0.0, 0.0))
    result = resolve(proposals, features=measured_by)
    moved = (
        result["f0.jpg"]["controls"]["exposure_ev"] - proposals["f0.jpg"]["controls"]["exposure_ev"]
    )
    assert abs(moved) <= tone.GROUP_PULL_MAX + 1e-4
    for name in result:
        assert EV_MIN <= result[name]["controls"]["exposure_ev"] <= EV_MAX
    # repair: a brighter capture alone no longer goes negative (the camera may have compensated)
    _thumbs, proposals, measured_by = bracket((0.5, 0.25, 0.25), (1.0, 0.0, 0.0))
    result = resolve(proposals, features=measured_by)
    assert result["f0.jpg"]["controls"]["exposure_ev"] == 0.0


def test_f22_fit_lets_a_bright_background_go_but_protects_the_subject():
    thumb = scene(0.6, 0.3)
    background_share = 1 - (30 * 32) / (60 * 80)
    # repair: white is judged by the white rules alone, so the gain that only costs a quarter
    # of the bright background is kept (ev 1.5) and a stronger one is still brought down
    for ev, reduced in ((1.5, False), (2.5, True)):
        strong = manual(ev=ev, highlights=0.5)
        fitted = tone.fit(thumb, strong, 400)
        out = apply(thumb, flat(fitted["controls"]))
        blown = (out >= tone.CLIP_LEVEL).any(axis=-1)
        assert float(blown[15:45, 24:56].mean()) <= tone.CLIP_SOFT
        assert float(blown.mean()) <= tone.CLIP_SOFT + tone.BACKGROUND_CLIP_SHARE * background_share
        assert (fitted["controls"]["exposure_ev"] < ev) is reduced
        assert ("ganho reduzido para proteger realces" in fitted["review"]) is (fitted != strong)
    assert fitted != strong


def test_f22_fit_lets_existing_saturated_colour_grow_but_never_new_white():
    grown = solid_frame([0.05, 0.05, 0.05])
    grown[:20, :] = [0.99, 0.1, 0.1]  # half the frame already saturated in one channel
    grown[20:28, :] = [0.6, 0.12, 0.12]  # 20% more would saturate: within the growth allowed
    assert tone.fit(grown, manual(ev=1.0), 400) == manual(ev=1.0)
    fresh = solid_frame([0.05, 0.05, 0.05])
    fresh[20:28, :] = [0.6, 0.12, 0.12]  # the same new saturation on a frame that had none
    fitted = tone.fit(fresh, manual(ev=1.0), 400)
    assert fitted["controls"]["exposure_ev"] < 1.0
    assert excess(fresh, fitted["controls"]) <= 0
    white = grown.copy()
    white[20:28, :] = [0.6, 0.55, 0.5]  # this band would become white without detail
    fitted = tone.fit(white, manual(ev=1.0), 400)
    assert fitted != manual(ev=1.0)
    out = apply(white, flat(fitted["controls"]))
    assert float((out[20:28] >= tone.CLIP_LEVEL).any(axis=-1).mean()) == 0.0
    tiny = solid_frame([0.05, 0.05, 0.05])
    tiny[:2, :4] = [0.6, 0.6, 0.6]  # 0.4% of the frame: below what is tolerated
    assert tone.fit(tiny, manual(ev=1.0), 400) == manual(ev=1.0)


def test_f22_fit_releases_shadows_last_and_reports_each_reason_once():
    frame = red_stage()
    proposal = manual(ev=0.5, shadows=0.4)
    kept = tone.fit(frame, proposal, 400, relax_shadows=False)
    assert kept["controls"]["shadows"] == 0.4 and "realces no limite" in kept["review"]
    released = tone.fit(frame, proposal, 400)
    assert released["controls"]["shadows"] < 0.4
    assert released["controls"]["exposure_ev"] == 0.0
    assert excess(frame, released["controls"]) <= 0
    assert "realces no limite" not in released["review"]
    again = tone.fit(frame, kept, 400, relax_shadows=False)
    assert again["review"].count("realces no limite") == 1
    assert again["review"].count("ganho reduzido para proteger realces") == 1


def test_f22_resolve_never_undoes_the_highlight_protection():
    protected = member(0.1, 0.3, ev=0.5, review=["ganho reduzido para proteger realces"])
    proposals = {"a": protected, "b": member(0.3, 0.2, ev=1.5), "c": member(0.3, 0.2, ev=1.5)}
    measured_by = {
        name: {"subject": 0.1, "iso": 400, "time": 0.01, "aperture": 4.0} for name in proposals
    }
    result = resolve(proposals, features=measured_by)
    assert result["a"]["controls"]["shadows"] == 0.1  # the group median 0.3 would lift it again
    assert result["a"]["controls"]["highlights"] == 0.3
    assert result["a"]["controls"]["exposure_ev"] == 0.5  # and the group would raise it to 1.5
    assert result["b"]["controls"]["shadows"] == 0.3
    free = {**proposals, "a": member(0.1, 0.3, ev=0.5)}
    assert resolve(free, features=measured_by)["a"]["controls"]["exposure_ev"] > 0.5
    assert resolve(free, features=measured_by)["a"]["controls"]["shadows"] == 0.3


# ------------------------------------------------- F22 repair: review findings and more gain

H, W = 120, 180


def texture(seed=0, amp=0.25, shape=(H, W)):
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0 : shape[0], 0 : shape[1]].astype(np.float32)
    grain = rng.normal(0, 0.04, shape)
    return np.clip(1 + amp * np.sin(xx / 5.0) * np.cos(yy / 4.0) + grain, 0.3, 2).astype(np.float32)


def centre_mask(share_h=0.6, share_w=0.4):
    mask = np.zeros((H, W), bool)
    h, w = int(H * share_h), int(W * share_w)
    y0, x0 = (H - h) // 2 + 8, (W - w) // 2
    mask[y0 : y0 + h, x0 : x0 + w] = True
    return mask


def backlit(subject=0.06, window=1.0, window_share=0.55, wall=0.10, seed=0):
    """Skin-tinted subject in the centre, a window on the top of the frame, a wall below."""
    t = texture(seed)
    thumb = np.empty((H, W, 3), np.float32)
    thumb[:] = (wall * t)[..., None]
    rows = int(H * window_share)
    thumb[:rows] = np.clip(window * (0.9 + 0.1 * t[:rows]), 0, 1)[..., None]
    mask = centre_mask()
    thumb[mask] = (subject * t[mask])[:, None] * np.asarray((1.25, 0.95, 0.75), np.float32)
    return np.clip(thumb, 0, 1), mask


def backlit_gradient(subject=0.06, seed=0, clipped=0.4, low=0.5):
    """The same with a real window: a gradient from `low` to white, part of it already blown."""
    thumb, mask = backlit(subject, 1.0, 0.55, 0.10, seed)
    rows = int(H * 0.55)
    xx = np.linspace(0, 1, W, dtype=np.float32)[None, :].repeat(rows, 0)
    ramp = np.clip(low + (1 - low) * xx / (1 - clipped), 0, 1)
    window = np.clip(ramp * (0.93 + 0.07 * texture(seed + 1, shape=(rows, W))), 0, 1)
    top = thumb[:rows].copy()
    top[~mask[:rows]] = window[~mask[:rows]][:, None]
    thumb[:rows] = top
    return thumb, mask


def backlit_dress(seed=0):
    """Backlit bride: dark skin and a bright dress, both the subject, against a blown window."""
    thumb, mask = backlit_gradient(0.07, seed)
    dress = np.zeros((H, W), bool)
    dress[70:104, 60:120] = True
    thumb[dress] = np.clip(0.68 * texture(seed + 3, 0.15)[dress], 0, 0.9)[:, None]
    return thumb, mask, dress


def stage(
    subject=0.09, share=(0.35, 0.2), spot=(1.0, 0.04, 0.35), spot_share=0.04, seed=0, black=0.003
):
    """Small subject on a black stage with a saturated coloured spotlight and its halo."""
    t = texture(seed)
    thumb = np.empty((H, W, 3), np.float32)
    thumb[:] = (black * t)[..., None]
    mask = centre_mask(*share)
    thumb[mask] = (subject * t[mask])[:, None] * np.asarray((1.25, 0.95, 0.75), np.float32)
    if spot_share:
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        r = np.sqrt((yy - 15) ** 2 + (xx - 150) ** 2)
        radius = math.sqrt(spot_share * H * W / math.pi)
        thumb[r <= radius] = np.asarray(spot, np.float32)
        ring = (r > radius) & (r <= 2.2 * radius)
        fall = ((2.2 * radius - r[ring]) / (1.2 * radius)) ** 2
        thumb[ring] = np.maximum(thumb[ring], fall[:, None] * np.asarray(spot, np.float32) * 0.9)
    return np.clip(thumb, 0, 1), mask


def led_face(seed=0):
    """A face lit by a red LED on a black stage: its red is close to clipping."""
    thumb, mask = stage(spot_share=0.0, seed=seed)
    thumb[mask] = texture(seed)[mask][:, None] * np.asarray((0.62, 0.10, 0.12), np.float32)
    return np.clip(thumb, 0, 1), mask


def marks(thumb, controls):
    return tone._clip_marks(apply(thumb, flat(controls)))


def subject_gain(thumb, mask, controls):
    before = float(np.median((thumb @ tone.LUMA)[mask]))
    after = float(np.median((apply(thumb, flat(controls)) @ tone.LUMA)[mask]))
    return math.log2(after / before)


def test_f22_repair_constants():
    assert (tone.CHANNEL_GROWTH, tone.FIT_HIGHLIGHTS_STEP) == (1.0, 0.1)
    assert (tone.FIT_HIGHLIGHTS_MAX, tone.FIT_HIGHLIGHTS_MARGIN) == (0.8, 0.2)
    assert (tone.STAGE_MIN, tone.STAGE_FULL) == (0.5, 0.7)
    assert not hasattr(tone, "GROUP_CAPTURE_STEP")
    # tune: a gain above the ceiling alone is no longer a reason to ask for a look
    assert set(tone.REVIEW_ATTENTION) == {
        "assunto pequeno, conferir a luz",
        "realces no limite",
        "sem área iluminada mensurável",
    }
    assert tone.REVIEW_EXTREME == "ganho extremo"


def test_f22_repair_capture_the_camera_compensated_is_not_darkened():
    # third frame in a darker corner: auto ISO let in 2 EV more and the subject is at the same level
    _thumbs, proposals, measured_by = bracket((0.18, 0.18, 0.18), (0.0, 0.0, 2.0))
    result = resolve(proposals, features=measured_by)
    for name in proposals:
        own = proposals[name]["controls"]["exposure_ev"]
        assert own > 0.3
        assert result[name]["controls"]["exposure_ev"] == pytest.approx(own, abs=1e-4)
    # partly compensated: only the part that shows as a brighter subject is taken back
    thumbs, proposals, measured_by = bracket((0.12, 0.12, 0.17), (0.0, 0.0, 2.0))
    result = resolve(proposals, features=measured_by)
    evs = [result[n]["controls"]["exposure_ev"] for n in sorted(result)]
    assert evs[2] >= 0.0 and evs[0] == pytest.approx(evs[1], abs=1e-4)
    together = levels_of(thumbs, result)
    assert max(together) - min(together) < 0.15


def test_f22_repair_smoothing_floor_is_zero_unless_the_subject_itself_is_too_bright():
    _thumbs, proposals, measured_by = bracket((0.45, 0.2, 0.2), (1.0, 0.0, 0.0))
    assert measured_by["f0.jpg"]["subject"] <= tone.SUBJECT_BRIGHT
    result = resolve(proposals, features=measured_by)
    assert result["f0.jpg"]["controls"]["exposure_ev"] == 0.0  # brighter capture, subject is fine
    big = (10, 50, 16, 64)
    proposals, measured_by = {}, {}
    for name, level, time in (("a", 0.62, 0.02), ("b", 0.3, 0.01), ("c", 0.3, 0.01)):
        thumb = scene(0.2, level, box=big)
        proposals[name], measured_by[name] = automatic(thumb, time=time, aperture=4.0)
    own = proposals["a"]["controls"]["exposure_ev"]
    assert measured_by["a"]["subject"] > tone.SUBJECT_BRIGHT and EV_MIN < own < 0.0
    result = resolve(proposals, features=measured_by)
    assert EV_MIN <= result["a"]["controls"]["exposure_ev"] < own  # too bright: may go further


def test_f22_repair_smoothing_never_lifts_a_backlit_subject_above_the_target():
    proposals, measured_by = {}, {}
    for i, level in enumerate((0.08, 0.12, 0.22)):
        thumb, _ = backlit(level, seed=i)
        proposals[i], measured_by[i] = automatic(thumb, time=0.01, aperture=2.8)
    result = resolve(proposals, features=measured_by)
    for i in proposals:
        own = proposals[i]["controls"]["exposure_ev"]
        assert measured_by[i]["backlight"] >= tone.BACKLIGHT_FULL  # tune: the backlit target
        to_target = math.log2(tone.BACKLIGHT_TARGET / measured_by[i]["subject"])
        assert result[i]["controls"]["exposure_ev"] <= max(own, to_target) + 1e-4, i
    assert result[0]["controls"]["exposure_ev"] > result[2]["controls"]["exposure_ev"]


def test_f22_repair_unsure_measure_never_washes_a_bright_well_exposed_scene():
    for share in (0.012, 0.03):  # a microphone or dark hair in the middle of a bright frame
        t = texture(1, 0.15)
        thumb = np.clip(0.6 * t, 0, 1)[..., None].repeat(3, -1).astype(np.float32)
        side = int(math.sqrt(share * H * W))
        y0, x0 = H // 2 - side // 2, W // 2 - side // 2
        thumb[y0 : y0 + side, x0 : x0 + side] = 0.03
        result, data = automatic(thumb)
        c = result["controls"]
        assert data["subject_share"] < tone.UNCERTAIN_SHARE and data["backlight"] > 0.9
        assert c["exposure_ev"] == 0.0, share
        assert c["shadows"] == pytest.approx(tone.STYLE_SHADOWS, abs=1e-4)  # backlight stays off
        assert c["highlights"] == pytest.approx(tone.STYLE_HIGHLIGHTS, abs=1e-4)
        assert "assunto pequeno, conferir a luz" in result["review"]
    unsure = feats(lit50=0.3, q99=0.9, subject=0.03, subject_hi=0.05, subject_share=0.05)
    unsure.update(backlight=0.9, subject_kind="centro")
    c = propose(unsure)["controls"]
    assert c["exposure_ev"] == pytest.approx(math.log2(tone.SUBJECT_BRIGHT / 0.3), abs=1e-4)
    assert c["shadows"] == pytest.approx(tone.STYLE_SHADOWS, abs=1e-4)
    face = propose({**unsure, "subject_kind": "rosto"})  # a detected face is a sure measure
    assert face["controls"]["exposure_ev"] == pytest.approx(EV_MAX, abs=1e-4)
    assert "assunto pequeno, conferir a luz" not in face["review"]


def test_f22_repair_noise_ignores_a_non_finite_iso():
    for iso in (float("nan"), float("inf"), -float("inf")):
        assert tone.noise(iso, 0.5) == (0.0, tone.SHARPEN_BASE)
    controls = propose(feats(iso=float("nan")))["controls"]
    json.dumps(controls, allow_nan=False)


def test_f22_repair_colour_rule_counts_only_coloured_clipping():
    frame = solid_frame([0.06, 0.06, 0.06], shape=(50, 100))
    ramp = np.linspace(0.5, 0.9, 100, dtype=np.float32)
    frame[:20] = ramp[None, :, None]  # bright background, 40% of the frame, not yet white
    proposal = manual(ev=0.25)
    _, blown = marks(frame, proposal["controls"])
    share = float(blown.mean())
    assert tone.CHANNEL_CLIP < share < tone.BACKGROUND_CLIP_SHARE * 0.4  # white rules allow it
    assert tone.fit(frame, proposal, 400) == proposal
    coloured = frame.copy()
    coloured[:20] *= np.asarray([1.0, 0.25, 0.25], np.float32)  # the same area in saturated red
    fitted = tone.fit(coloured, proposal, 400)
    assert fitted["controls"]["exposure_ev"] < 0.25  # new coloured clipping keeps its 0.5%


def test_f22_repair_fit_raises_highlights_before_cutting_exposure():
    thumb, mask = backlit(0.06, window=0.90)  # bright curtain that still has detail
    result, _ = automatic(thumb)
    c = result["controls"]
    assert c["exposure_ev"] >= 1.0  # was +0.5
    assert tone.FIT_HIGHLIGHTS < c["highlights"] <= tone.FIT_HIGHLIGHTS_MAX
    assert subject_gain(thumb, mask, c) > 1.3  # L12: less Shadows, same Exposure
    _, blown = marks(thumb, c)
    window = (thumb @ tone.LUMA) >= tone.BACKGROUND_LUMA
    assert float(blown[window].mean()) <= tone.BACKGROUND_CLIP_SHARE + tone.CLIP_SOFT / 0.5
    assert "ganho reduzido para proteger realces" in result["review"]
    # highlights that cannot solve it are put back: coloured light does not answer to them
    frame = red_stage()
    fitted = tone.fit(frame, manual(ev=1.5, shadows=0.6), 400, relax_shadows=False)
    assert fitted["controls"]["highlights"] == tone.FIT_HIGHLIGHTS
    assert fitted["controls"]["exposure_ev"] == 0.0
    # the first shoulder is still tried alone
    soft = solid_frame([0.7, 0.7 * 0.9, 0.7 * 0.8])
    assert tone.fit(soft, manual(ev=0.5), 400)["controls"]["highlights"] == tone.FIT_HIGHLIGHTS


def test_f22_repair_backlit_gains_more_and_keeps_the_bright_dress():
    thumb, mask = backlit_gradient(0.06)
    result, _ = automatic(thumb)
    assert result["controls"]["exposure_ev"] >= 1.25
    assert subject_gain(thumb, mask, result["controls"]) > 1.5  # L12: less Shadows
    thumb, mask, dress = backlit_dress()
    result, _ = automatic(thumb)
    _, blown = marks(thumb, result["controls"])
    _, before = tone._clip_marks(thumb)
    assert float(before[dress].mean()) == 0.0
    assert float(blown[dress].mean()) <= 0.05  # was 28% of the dress turned to plain white
    assert result["controls"]["exposure_ev"] >= 1.0
    assert subject_gain(thumb, mask, result["controls"]) > 1.5


def test_f22_repair_stage_follows_the_subject_in_full():
    half = propose(feats(lit50=0.2, q99=0.5, dark=0.5))["controls"]["exposure_ev"]
    assert half == pytest.approx(0.5 * math.log2(0.36 / 0.2), abs=1e-4)
    middle = propose(feats(lit50=0.2, q99=0.5, dark=0.6))["controls"]["exposure_ev"]
    assert middle == pytest.approx(0.75 * math.log2(0.36 / 0.2), abs=1e-4)
    full = propose(feats(lit50=0.2, q99=0.5, dark=0.9))["controls"]["exposure_ev"]
    assert full == pytest.approx(math.log2(0.36 / 0.2), abs=1e-4)
    # the ISO and the unsure-measure ceilings still hold
    noisy = propose(feats(lit50=0.05, q99=0.2, dark=0.8, iso=6400))
    assert noisy["controls"]["exposure_ev"] == pytest.approx(tone.EV_MAX_HIGH_ISO, abs=1e-4)
    small = feats(lit50=0.05, q99=0.2, dark=0.8, subject=0.05, subject_hi=0.1, subject_share=0.05)
    assert propose(small)["controls"]["exposure_ev"] == pytest.approx(
        tone.UNCERTAIN_EV_MAX, abs=1e-4
    )
    thumb, mask = stage(share=(0.5, 0.35))
    result, _ = automatic(thumb, iso=800)
    assert subject_gain(thumb, mask, result["controls"]) > 1.25  # was +0.75
    out = apply(thumb, flat(result["controls"])) @ tone.LUMA
    assert float(np.median(out)) < 0.02  # the stage stays black
    channel, blown = marks(thumb, result["controls"])
    assert float(blown.mean()) == 0.0 and float(channel[mask].mean()) == 0.0


def test_f22_repair_face_under_a_led_keeps_its_channel():
    thumb, mask = led_face()
    result, _ = automatic(thumb, iso=1600)
    channel, _ = marks(thumb, result["controls"])
    before, _ = tone._clip_marks(thumb)
    assert float(before[mask].mean()) == 0.0
    assert float(channel[mask].mean()) <= 0.005  # was 5.5% of the face
    assert result["controls"]["exposure_ev"] >= 0.0


def test_f22_repair_edges_of_the_unsure_limit_and_of_the_highlight_raise():
    unsure = feats(lit50=0.0, q99=0.2, subject=0.05, subject_hi=0.1, subject_share=0.05)
    assert tone.ev_limit(unsure) == (tone.UNCERTAIN_EV_MAX, EV_MAX, True)  # no lit scene to keep
    assert tone.ev_limit({**unsure, "lit50": 0.25})[0] == pytest.approx(1.0, abs=1e-4)
    assert tone.ev_limit({**unsure, "lit50": 0.8})[0] == 0.0
    assert tone.ev_limit({**unsure, "subject_share": 0.5}) == (EV_MAX, EV_MAX, False)
    # highlights already at the ceiling: nothing to raise, Exposure comes down as before
    thumb, _ = backlit(0.06, window=0.90)
    fitted = tone.fit(thumb, manual(ev=2.0, highlights=tone.FIT_HIGHLIGHTS_MAX), 400)
    assert fitted["controls"]["highlights"] == tone.FIT_HIGHLIGHTS_MAX
    assert 0.0 < fitted["controls"]["exposure_ev"] < 2.0
    assert "ganho reduzido para proteger realces" in fitted["review"]
    above = tone.fit(thumb, manual(ev=2.0, highlights=1.0), 400)
    assert above["controls"]["highlights"] == 1.0  # a manual value above the ceiling is kept


def test_f22_repair_smoothing_needs_two_frames_with_capture_data():
    _thumbs, proposals, measured_by = bracket((0.06, 0.24), (0.0, None))
    result = resolve(proposals, features=measured_by)
    for name in proposals:
        assert result[name]["controls"]["exposure_ev"] == proposals[name]["controls"]["exposure_ev"]


# ------------------------------------------ F22 tune: closer to the finals on stage and backlight


def test_l12_backlight_follows_the_subject_alone_up_to_the_usual_level():
    def ev(backlight, level=0.2, **extra):
        data = feats(lit50=0.3, q99=0.9)
        data.update(subject=level, subject_hi=level, subject_share=0.9, backlight=backlight)
        return propose({**data, **extra})["controls"]["exposure_ev"]

    assert ev(0.05) == pytest.approx(0.5 * math.log2(0.36 / 0.2), abs=1e-4)  # not yet backlight
    assert ev(0.225) == pytest.approx(0.75 * math.log2(0.36 / 0.2), abs=1e-4)  # half way
    assert ev(0.4) == pytest.approx(math.log2(0.36 / 0.2), abs=1e-4)  # the subject alone decides
    assert ev(0.9) == ev(0.4)
    assert ev(0.4, level=0.4) == 0.0  # bright enough already: left alone
    assert ev(0.4, level=0.5) == 0.0
    assert ev(0.4, level=0.6) == pytest.approx(math.log2(0.5 / 0.6), abs=1e-4)  # still comes down
    # an unsure measure never turns the backlight handling on
    assert ev(0.9, level=0.2, subject_share=0.05, subject_kind="centro") == pytest.approx(
        0.5 * math.log2(0.36 / 0.2), abs=1e-4
    )


def test_f22_tune_moderate_backlight_opens_the_subject_further():
    # a window in a sixth of the frame and a subject one stop under the target (like 5509)
    thumb, mask = backlit(0.2, window=0.7, window_share=0.16, wall=0.2)
    result, data = automatic(thumb)
    c = result["controls"]
    assert 0.12 < data["backlight"] < 0.2 and data["subject"] == pytest.approx(0.2, abs=0.02)
    plain = propose({**data, "backlight": 0.0})["controls"]["exposure_ev"]
    assert c["exposure_ev"] > plain + 0.1  # further than the same subject with no window
    assert subject_gain(thumb, mask, c) >= 0.7
    channel, blown = marks(thumb, c)
    assert float(channel[mask].mean()) == 0.0
    assert float(blown.mean()) <= tone.CLIP_SOFT  # the window keeps its detail
    assert c["highlights"] > tone.STYLE_HIGHLIGHTS
    assert c["shadows"] == pytest.approx(tone.STYLE_SHADOWS, abs=1e-4)


def test_f22_tune_stage_opens_shadows_and_the_black_stays_black():
    # black measured on the real stage frames sits near 0.0015, far below the 0.01 of the measure
    thumb, mask = stage(subject=0.05, share=(0.5, 0.35), black=0.0015)
    result, data = automatic(thumb, iso=800)
    c = result["controls"]
    assert data["dark"] >= tone.LOW_KEY and data["subject_share"] >= tone.UNCERTAIN_SHARE
    assert c["shadows"] >= tone.STYLE_SHADOWS - 1e-4  # was 0.0
    assert c["exposure_ev"] >= 1.0
    assert subject_gain(thumb, mask, c) > 1.55  # was +1.50 with Exposure alone
    out = apply(thumb, flat(c)) @ tone.LUMA
    black = (thumb @ tone.LUMA) < 0.0025  # the stage itself, without the halo of the spotlight
    assert float(black.mean()) > 0.5 and float(out[black].max()) < 0.01
    channel, blown = marks(thumb, c)
    before, _ = tone._clip_marks(thumb)
    assert float(blown.mean()) == 0.0
    assert float(channel[mask].mean()) == 0.0 and float(before[mask].mean()) == 0.0
    assert "cena escura, fundo preservado" in result["review"]
    # an unsure measure and a subject that comes down keep Shadows closed
    small = feats(lit50=0.05, q99=0.2, dark=0.8, subject=0.05, subject_hi=0.1, subject_share=0.05)
    assert propose(small)["controls"]["shadows"] == 0.0
    bright = propose(feats(lit50=0.7, q99=0.9, dark=0.6))["controls"]
    assert bright["exposure_ev"] < 0 and bright["shadows"] == 0.0
    unlit = propose(feats(lit50=0.0005, q99=0.001, dark=1.0))["controls"]
    assert unlit["shadows"] == 0.0


def test_f22_tune_extreme_gain_alone_asks_for_no_look():
    # the target asks for more than the ceiling: the reason is kept, the alert is not owed to it
    result = propose(feats(lit50=0.04, q99=0.2, dark=0.7))
    assert tone.REVIEW_EXTREME in result["review"]
    assert not set(result["review"]) & set(tone.REVIEW_ATTENTION)
    for reason in (tone.REVIEW_UNCERTAIN, tone.REVIEW_UNLIT, tone.REVIEW_FIT_LIMIT):
        assert reason in tone.REVIEW_ATTENTION


# E1-IMAGEM-BEGIN
def _blur_with_take(plane, sigma):
    """The blur as it was, one `np.take` per tap: the reference for the faster one."""
    radius = math.ceil(3 * sigma)
    taps = np.exp(-0.5 * (np.arange(-radius, radius + 1) / sigma) ** 2)
    taps = (taps / taps.sum()).astype(plane.dtype)
    out = np.asarray(plane)
    for axis in (0, 1):
        pad = [(0, 0)] * out.ndim
        pad[axis] = (radius, radius)
        padded = np.pad(out, pad, mode="reflect")
        size = out.shape[axis]
        acc = np.zeros_like(out)
        for i, tap in enumerate(taps):
            acc += tap * np.take(padded, np.arange(i, i + size), axis=axis)
        out = acc
    return out


def test_e1_blur_gives_the_very_same_pixels_without_take(monkeypatch):
    rng = np.random.default_rng(11)
    cases = []
    for shape in ((40, 33), (64, 64), (7, 9), (20, 30, 3)):
        plane = rng.random(shape, dtype=np.float32)
        for sigma in (0.8, 1.0, 1.5):
            cases.append((plane, sigma, _blur_with_take(plane, sigma)))

    def refuse(*args, **kwargs):
        raise AssertionError("np.take copia a imagem inteira a cada passo")

    monkeypatch.setattr(tone.np, "take", refuse)
    for plane, sigma, expected in cases:
        got = tone.blur(plane, sigma)
        assert got.dtype == expected.dtype and np.array_equal(got, expected)


# E1-IMAGEM-END


def test_l12_backlight_never_washes_the_subject():
    """A backlit subject goes to the usual level: no brighter target and no extra Shadows."""
    for level in (0.05, 0.1, 0.2, 0.3):
        for backlight in (0.1, 0.25, 0.4, 0.9):
            data = feats(lit50=0.5, q99=0.6, iso=100)
            data.update(subject=level, subject_hi=level, subject_share=0.6, backlight=backlight)
            c = propose(data)["controls"]
            assert level * 2 ** c["exposure_ev"] <= tone.SUBJECT_TARGET + 1e-3, (level, backlight)
            plain = propose({**data, "backlight": 0.0})["controls"]
            assert c["exposure_ev"] >= plain["exposure_ev"]  # still opened by the subject alone
            if c["exposure_ev"] < EV_MAX:
                assert c["shadows"] == pytest.approx(tone.STYLE_SHADOWS, abs=1e-4)
