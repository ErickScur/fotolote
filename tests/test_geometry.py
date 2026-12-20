import math

import numpy as np
import pytest
from PIL import Image, ImageDraw

from fotolote import geometry

RATIOS = {"3:2": (300, 200), "2:3": (200, 300), "1:1": (240, 240), "16:9": (320, 180)}
ANGLES = [-10, -7.3, -4, -1.5, -0.5, -0.01, 0.01, 0.5, 1.5, 4, 7.3, 10]


# --------------------------------------------------------------------------- normalize


def test_normalize_neutral_returns_none():
    assert geometry.normalize(None) is None
    assert geometry.normalize({}) is None
    assert geometry.normalize({"rotate_deg": 0, "crop": None}) is None
    assert geometry.normalize({"rotate_deg": 0.004, "crop": None, "origem": "proposta"}) is None


def test_normalize_fills_defaults_and_rounds():
    out = geometry.normalize({"rotate_deg": 1.23456, "crop": (0.0301, 0.04, 0.97, 0.96)})
    assert out == {"rotate_deg": 1.23, "crop": [0.0301, 0.04, 0.97, 0.96], "origem": "manual"}
    assert geometry.normalize(out) == out  # idempotent
    only_crop = geometry.normalize({"crop": [0, 0, 0.5, 0.5]})
    assert only_crop == {"rotate_deg": 0.0, "crop": [0.0, 0.0, 0.5, 0.5], "origem": "manual"}


def test_normalize_keeps_origin_proposal():
    out = geometry.normalize({"rotate_deg": 2, "crop": None, "origem": "proposta"})
    assert out["origem"] == "proposta" and out["crop"] is None


@pytest.mark.parametrize(
    "bad",
    [
        "texto",
        [1],
        {"rotate_deg": 45.5},
        {"rotate_deg": -45.01},
        {"rotate_deg": 90},
        {"rotate_deg": "1"},
        {"rotate_deg": True},
        {"rotate_deg": float("nan")},
        {"rotate_deg": float("inf")},
        {"rotate_deg": 1, "extra": 1},
        {"rotate_deg": 1, "origem": "robo"},
        {"rotate_deg": 1, "origem": 3},
        {"crop": [0.1, 0.1, 0.9]},
        {"crop": "abc"},
        {"crop": [0.1, 0.1, 0.9, "x"]},
        {"crop": [0.1, 0.1, 0.9, True]},
        {"crop": [0.1, 0.1, 0.9, float("nan")]},
        {"crop": [-0.1, 0.0, 0.9, 0.9]},
        {"crop": [0.0, 0.0, 1.1, 0.9]},
        {"crop": [0.5, 0.0, 0.4, 0.9]},
        {"crop": [0.0, 0.6, 0.9, 0.5]},
        {"crop": [0.0, 0.0, 0.19, 0.9]},
        {"crop": [0.0, 0.0, 0.9, 0.19]},
    ],
)
def test_normalize_rejects_invalid_values_with_plain_text(bad):
    with pytest.raises(ValueError) as caught:
        geometry.normalize(bad)
    assert isinstance(caught.value, geometry.GeometryError)
    assert (
        str(caught.value) and "/" not in str(caught.value) and "Traceback" not in str(caught.value)
    )


# ---------------------------------------------------------------- inscribed rect / fit


@pytest.mark.parametrize("name", RATIOS)
def test_inscribed_rect_keeps_aspect_and_shrinks_with_angle(name):
    width, height = RATIOS[name]
    assert geometry.inscribed_rect(width, height, 0) == (width, height)
    last = width * height + 1
    for degrees in [0.5, 1, 2, 4, 6, 8, 10]:
        w, h = geometry.inscribed_rect(width, height, degrees)
        assert w / h == pytest.approx(width / height, rel=1e-9)
        assert w * h < last
        last = w * h
        assert geometry.inscribed_rect(width, height, -degrees) == (w, h)


def test_inscribed_rect_known_value_and_corners_touch_the_rotated_frame():
    width, height, degrees = 300, 200, 5
    w, h = geometry.inscribed_rect(width, height, degrees)
    rad = math.radians(degrees)
    reach_u = (w / 2) * math.cos(rad) + (h / 2) * math.sin(rad)
    reach_v = (w / 2) * math.sin(rad) + (h / 2) * math.cos(rad)
    assert max(reach_u / (width / 2), reach_v / (height / 2)) == pytest.approx(1.0, rel=1e-9)
    assert min(reach_u / (width / 2), reach_v / (height / 2)) <= 1.0 + 1e-9


def test_fit_crop_without_crop_is_centered_inscribed_rect():
    assert geometry.fit_crop(300, 200, 0, None) == [0.0, 0.0, 1.0, 1.0]
    left, top, right, bottom = geometry.fit_crop(300, 200, 4, None)
    assert left == pytest.approx(1 - right, abs=1e-3) and top == pytest.approx(1 - bottom, abs=1e-3)
    assert (right - left) / (bottom - top) == pytest.approx(1.0, rel=0.05)  # same 3:2 on a unit
    assert 0 < left < 0.2 and 0 < top < 0.2


def _inside_valid_area(width, height, degrees, crop, slack=1e-6):
    rad = math.radians(degrees)
    c, s = math.cos(rad), math.sin(rad)
    left, top, right, bottom = crop
    for x, y in [(left, top), (right, top), (left, bottom), (right, bottom)]:
        qx, qy = (x - 0.5) * width, (y - 0.5) * height
        u, v = c * qx + s * qy, -s * qx + c * qy
        if abs(u) > width / 2 + slack or abs(v) > height / 2 + slack:
            return False
    return True


def test_fit_crop_pulls_a_crop_that_leaves_the_valid_area_back_inside():
    for degrees in (-8, -2, 3, 9):
        for crop in ([0.0, 0.0, 1.0, 1.0], [0.0, 0.0, 0.6, 0.6], [0.5, 0.5, 1.0, 1.0]):
            fitted = geometry.fit_crop(300, 200, degrees, crop)
            assert _inside_valid_area(300, 200, degrees, fitted)
            assert fitted[2] - fitted[0] >= 0.2 - 1e-9 and fitted[3] - fitted[1] >= 0.2 - 1e-9


def test_fit_crop_leaves_a_valid_crop_untouched_and_only_shifts_when_it_can():
    inside = [0.3, 0.3, 0.6, 0.6]
    assert geometry.fit_crop(300, 200, 2, inside) == pytest.approx(inside, abs=1e-9)
    shifted = geometry.fit_crop(300, 200, 5, [0.0, 0.2, 0.3, 0.5])
    assert shifted[2] - shifted[0] == pytest.approx(0.3, abs=1e-4)  # size kept, only moved
    assert shifted[0] > 0.0
    assert _inside_valid_area(300, 200, 5, shifted)


def test_fit_crop_without_rotation_only_clamps():
    assert geometry.fit_crop(300, 200, 0, [0.1, 0.2, 0.7, 0.9]) == [0.1, 0.2, 0.7, 0.9]


# --------------------------------------------------------------------------------- apply


def test_apply_without_geometry_returns_the_same_array():
    image = np.random.default_rng(1).random((20, 30, 3)).astype(np.float32)
    assert geometry.apply(image, None) is image


@pytest.mark.parametrize("name", RATIOS)
def test_apply_never_leaves_empty_border(name):
    width, height = RATIOS[name]
    ones = np.ones((height, width, 3), dtype=np.float32)
    for degrees in ANGLES:
        out = geometry.apply(ones, {"rotate_deg": degrees, "crop": None, "origem": "manual"})
        assert out.dtype == np.float32 and out.ndim == 3 and out.shape[2] == 3
        assert out.min() >= 0.999, (name, degrees, float(out.min()))
        assert out.max() <= 1.0 + 1e-4


def test_apply_with_a_manual_crop_outside_the_area_is_fitted_not_black():
    ones = np.ones((200, 300, 3), dtype=np.float32)
    geo = {"rotate_deg": 6.0, "crop": [0.0, 0.0, 1.0, 1.0], "origem": "manual"}
    out = geometry.apply(ones, geo)
    assert out.min() >= 0.999


def test_apply_output_size_follows_the_crop_and_has_no_negative_values():
    rng = np.random.default_rng(3)
    image = (rng.random((200, 300, 3)) > 0.5).astype(np.float32)  # hard edges: bicubic overshoot
    geo = {"rotate_deg": 3.0, "crop": [0.2, 0.25, 0.8, 0.75], "origem": "manual"}
    out = geometry.apply(image, geo)
    assert out.min() >= 0.0
    assert out.shape[1] == pytest.approx(180, abs=3) and out.shape[0] == pytest.approx(100, abs=3)
    assert image.shape == (200, 300, 3)


def test_apply_without_rotation_is_an_exact_slice():
    image = np.random.default_rng(2).random((40, 60, 3)).astype(np.float32)
    out = geometry.apply(image, {"rotate_deg": 0.0, "crop": [0.25, 0.25, 0.75, 0.75]})
    assert np.array_equal(out, image[10:30, 15:45])


def test_apply_positive_degrees_turn_the_picture_clockwise():
    base = Image.new("F", (400, 300), 0.0)
    ImageDraw.Draw(base).rectangle([0, 148, 399, 151], fill=1.0)  # horizontal line
    image = np.stack([np.asarray(base)] * 3, axis=-1)
    out = geometry.apply(image, {"rotate_deg": 5.0, "crop": None, "origem": "manual"})
    column_left = out[:, 5, 0].argmax()
    column_right = out[:, out.shape[1] - 6, 0].argmax()
    assert column_right > column_left  # right end goes down: clockwise
    expected = Image.fromarray(image[..., 0], "F").rotate(-5.0, Image.Resampling.BICUBIC)
    top = (300 - out.shape[0]) // 2
    left = (400 - out.shape[1]) // 2
    reference = np.asarray(expected)[top : top + out.shape[0], left : left + out.shape[1]]
    assert np.abs(out[..., 0] - reference).max() < 0.2  # same turn as the reference library


# ------------------------------------------------------------------------- skew estimate


def _tilted_image(tilt_cw=0.0, seed=0, diagonal=False, out_size=(512, 341)):
    """Light wall with dark window frames and floor lines; tilted clockwise by `tilt_cw`.

    Drawn at twice the size, turned, and reduced with a smoothing filter, like a real photo.
    """
    rng = np.random.default_rng(seed)
    rows, cols = 2000, 2800
    canvas = Image.new("L", (cols, rows), 220)
    draw = ImageDraw.Draw(canvas)
    if diagonal:
        for k in range(-rows, cols, 140):
            draw.line([k, 0, k + rows, rows], fill=40, width=14)
    else:
        for _ in range(14):
            x0, y0 = int(rng.integers(0, cols - 600)), int(rng.integers(0, rows - 500))
            w, h = int(rng.integers(240, 600)), int(rng.integers(200, 480))
            draw.rectangle([x0, y0, x0 + w, y0 + h], outline=40, width=16)
        for y in range(160, rows, 340):
            draw.line([0, y, cols, y], fill=90, width=14)
    tilted = canvas.rotate(-tilt_cw, Image.Resampling.BICUBIC)
    top, left = (rows - 800) // 2, (cols - 1200) // 2
    tilted = tilted.crop((left, top, left + 1200, top + 800))
    return tilted.resize(out_size, Image.Resampling.LANCZOS)


def write_tilted_jpeg(path, tilt_cw, seed=0, size=(1200, 800), rgb=(1.0, 1.0, 1.0), exif=None):
    """Synthetic photo for tests: straight lines turned clockwise by `tilt_cw` degrees."""
    gray = np.asarray(_tilted_image(tilt_cw, seed, out_size=size), dtype=np.float32)
    pixels = np.stack([gray * c for c in rgb], axis=-1).clip(0, 255).astype(np.uint8)
    Image.fromarray(pixels, "RGB").save(
        path, "JPEG", quality=95, subsampling=0, **({"exif": exif} if exif else {})
    )


def _scene(tilt_cw=0.0, seed=0, diagonal=False):
    gray = np.asarray(_tilted_image(tilt_cw, seed, diagonal), dtype=np.float32) / 255
    return np.stack([gray**2.2] * 3, axis=-1).astype(np.float32)


@pytest.mark.parametrize("tilt", [0.5, -0.5, 1.5, -1.5, 4.0, -4.0, 8.0, -8.0])
def test_estimate_skew_finds_the_turn_to_apply_with_the_right_sign(tilt):
    found = geometry.estimate_skew(_scene(tilt, seed=11))
    assert found is not None
    assert found["degrees"] == pytest.approx(-tilt, abs=0.3)
    assert 0.0 <= found["confidence"] <= 1.0


def test_estimate_skew_on_a_straight_scene_is_about_zero():
    found = geometry.estimate_skew(_scene(0.0, seed=4))
    assert found is None or abs(found["degrees"]) <= 0.3


@pytest.mark.parametrize("tilt", [1.5, -3.0])
def test_applying_the_proposal_straightens_the_lines(tilt):
    tilted = _scene(tilt, seed=5)
    height, width = tilted.shape[:2]
    proposal = geometry.propose(tilted, width, height)
    assert proposal is not None
    straightened = geometry.apply(
        tilted,
        {"rotate_deg": proposal["rotate_deg"], "crop": proposal["crop"], "origem": "proposta"},
    )
    again = geometry.estimate_skew(straightened)
    assert again is None or abs(again["degrees"]) < 0.35


def test_estimate_skew_ignores_diagonals_and_grids():
    diagonal = geometry.estimate_skew(_scene(0.0, diagonal=True))
    assert diagonal is None or diagonal["confidence"] < geometry.HIGH_CONFIDENCE
    grid = np.zeros((300, 400), dtype=np.float32) + 0.8
    image = Image.fromarray((grid * 255).astype(np.uint8), "L")
    draw = ImageDraw.Draw(image)
    for k in range(-400, 800, 40):
        draw.line([k, 0, k + 300, 300], fill=30, width=3)
        draw.line([k, 300, k + 300, 0], fill=30, width=3)
    arr = np.asarray(image, dtype=np.float32) / 255
    cross = geometry.estimate_skew(np.stack([arr] * 3, axis=-1))
    assert cross is None or cross["confidence"] < geometry.HIGH_CONFIDENCE


def test_estimate_skew_returns_none_for_flat_noise_and_tiny_images():
    assert geometry.estimate_skew(np.full((100, 150, 3), 0.4, dtype=np.float32)) is None
    noise = np.random.default_rng(9).random((200, 300, 3)).astype(np.float32)
    assert geometry.estimate_skew(noise) is None
    assert geometry.estimate_skew(np.zeros((4, 4, 3), dtype=np.float32)) is None


def test_estimate_skew_works_on_a_vertical_portrait():
    scene = _scene(-2.0, seed=8)
    portrait = np.ascontiguousarray(np.rot90(scene))  # now taller than wide
    assert portrait.shape[0] > portrait.shape[1]
    found = geometry.estimate_skew(portrait)
    assert found is not None and abs(found["degrees"]) == pytest.approx(2.0, abs=0.3)


# ----------------------------------------------------------------------------- proposal


def test_propose_builds_the_contract_with_plain_text():
    scene = _scene(1.2, seed=21)
    h, w = scene.shape[:2]
    proposal = geometry.propose(scene, 6000, 4000)
    assert proposal is not None
    assert set(proposal) == {
        "rotate_deg",
        "crop",
        "perda_pct",
        "confianca",
        "exige_aceite",
        "texto",
    }
    assert proposal["rotate_deg"] == pytest.approx(-1.2, abs=0.3)
    assert proposal["confianca"] in {"alta", "baixa"}
    assert len(proposal["crop"]) == 4
    assert proposal["perda_pct"] > 0
    side = "direita" if proposal["rotate_deg"] > 0 else "esquerda"
    assert f"para a {side}" in proposal["texto"] and "," in proposal["texto"]
    assert proposal["texto"].startswith("Girar ") and "%" in proposal["texto"]
    assert (h, w) == scene.shape[:2]


def test_propose_text_uses_decimal_comma_and_direction(monkeypatch):
    monkeypatch.setattr(
        geometry, "estimate_skew", lambda thumb: {"degrees": 1.23, "confidence": 0.9}
    )
    thumb = np.zeros((10, 10, 3), dtype=np.float32)
    right = geometry.propose(thumb, 6000, 4000)
    assert right["rotate_deg"] == 1.2
    assert right["texto"].startswith("Girar 1,2° para a direita e cortar ")
    assert right["texto"].endswith("% das bordas.")
    assert right["confianca"] == "alta" and right["exige_aceite"] is False
    monkeypatch.setattr(
        geometry, "estimate_skew", lambda thumb: {"degrees": -2.04, "confidence": 0.9}
    )
    assert geometry.propose(thumb, 6000, 4000)["texto"].startswith("Girar 2,0° para a esquerda")


def test_propose_requires_acceptance_for_big_turn_big_loss_or_low_confidence(monkeypatch):
    thumb = np.zeros((10, 10, 3), dtype=np.float32)

    def fake(degrees, confidence):
        monkeypatch.setattr(
            geometry, "estimate_skew", lambda t: {"degrees": degrees, "confidence": confidence}
        )
        return geometry.propose(thumb, 6000, 4000)

    assert fake(1.0, 0.9)["exige_aceite"] is False
    assert fake(2.0, 0.9)["exige_aceite"] is False  # loss still under 10 percent
    assert fake(4.0, 0.9)["exige_aceite"] is True  # more than 3 degrees
    assert fake(3.0, 0.9)["exige_aceite"] is True  # 3:2 frame at 3 degrees loses over 10 percent
    low = fake(1.0, 0.35)
    assert low["confianca"] == "baixa" and low["exige_aceite"] is True
    wide = fake(8.0, 0.9)
    assert wide["perda_pct"] > geometry.MAX_SAFE_LOSS_PCT and wide["exige_aceite"] is True
    assert fake(0.2, 0.9) is None  # below 0.3 degrees there is nothing to propose
    assert fake(0.29, 0.9) is None
    assert fake(0.3, 0.9) is not None


def test_propose_returns_none_when_there_is_no_skew():
    assert geometry.propose(np.full((50, 50, 3), 0.5, dtype=np.float32), 600, 400) is None


def test_marked_point_off_centre_moves_clockwise_in_a_canvas_of_the_same_size():
    """Contract: the turn is about the frame centre on a canvas of the original size, and the
    crop is a rectangle of that turned canvas (normalized over the original width and height)."""
    width, height = 400, 300
    image = np.zeros((height, width, 3), dtype=np.float32)
    image[145:156, 295:306] = 1.0  # blob right of the centre (200, 150)
    geo = {"rotate_deg": 5.0, "crop": [0.0, 0.0, 1.0, 1.0], "origem": "manual"}
    crop = geometry.fit_crop(width, height, 5.0, geo["crop"])
    out = geometry.apply(image, geo)
    left, top = round(crop[0] * width), round(crop[1] * height)
    ys, xs = np.nonzero(out[..., 0] > 0.5)
    cx, cy = xs.mean() + left + 0.5, ys.mean() + top + 0.5
    expected_x = 200 + 100 * math.cos(math.radians(5))
    expected_y = 150 + 100 * math.sin(math.radians(5))  # clockwise: right of centre goes down
    assert cy > 150 + 5
    assert (cx, cy) == pytest.approx((expected_x, expected_y), abs=1.5)
