"""F83: the fast calculation of the screen, and exact speed-ups with the very same bits."""

import io
import math
import threading

import cv2
import numpy as np
import pytest
from PIL import Image, ImageCms

from fotolote import color, detail, develop, geometry, rapido, tone

# ---------- frozen copies of the functions of commit bc4b319: the exact ones must not move


def frozen_encode(linear):
    x = np.clip(np.asarray(linear, dtype=np.float32), 0, 1)
    srgb = np.where(x <= 0.0031308, 12.92 * x, 1.055 * x ** (1 / 2.4) - 0.055)
    with np.errstate(invalid="ignore"):
        return np.rint(srgb * 255).astype(np.uint8)


def frozen_geometry(linear, geo_in):
    geo = geometry.normalize(geo_in)
    image = np.asarray(linear, dtype=np.float32)
    height, width = image.shape[:2]
    degrees = geo["rotate_deg"]
    crop = geometry.fit_crop(width, height, degrees, geo["crop"])
    left, top, right, bottom = geometry._pixel_box(width, height, crop)
    if degrees == 0:
        return np.ascontiguousarray(image[top:bottom, left:right])
    rad = math.radians(degrees)
    c, s = math.cos(rad), math.sin(rad)
    cx, cy = width / 2, height / 2
    ox, oy = left - cx, top - cy
    coefficients = (c, s, cx + c * ox + s * oy, -s, c, cy - s * ox + c * oy)
    size = (right - left, bottom - top)
    ceiling = max(1.0, float(image.max())) if image.size else 1.0
    planes = []
    for channel in range(image.shape[2]):
        plane = Image.fromarray(np.ascontiguousarray(image[..., channel]), "F")
        turned = plane.transform(
            size, Image.Transform.AFFINE, coefficients, Image.Resampling.BICUBIC
        )
        planes.append(np.clip(np.asarray(turned, dtype=np.float32), 0.0, ceiling))
    return np.stack(planes, axis=-1).astype(np.float32)


def frozen_noise(x, denoise, block):
    colour, grain = block.get("color"), block.get("luma")
    use_color = colour["amount"] > 0 if colour else denoise > 0
    use_grain = grain["amount"] > 0 if grain else denoise > 0
    if not (use_color or use_grain):
        return x
    y = x @ tone.LUMA
    chroma = x - y[..., None]
    p = np.sqrt(np.maximum(y, 0.0))
    new_chroma, new_y = chroma, y
    box = detail._box
    if use_color:
        if colour:
            radius = detail.COLOR_RADIUS_MIN + round(detail.COLOR_RADIUS_SPAN * colour["smooth"])
            threshold = detail.COLOR_THRESHOLD * 2.0 ** (-3.0 * colour["detail"])
            scale = p + detail.COLOR_FLOOR
            red, blue = (chroma[..., c] / scale for c in (0, 2))
            weight = frozen_weight([red, blue, p], radius, threshold * threshold)
            keep = box(weight, radius)
            red, blue = (
                (keep * q + box((1.0 - weight) * box(q, radius), radius)) * scale
                for q in (red, blue)
            )
            green = -(tone.LUMA[0] * red + tone.LUMA[2] * blue) / tone.LUMA[1]
            change = colour["amount"] * (np.stack([red, green, blue], axis=-1) - chroma)
            new_chroma = chroma + change
        else:
            smooth = np.stack([tone.blur(chroma[..., c], 1.5) for c in range(3)], axis=-1)
            new_chroma = (1 - denoise) * chroma + denoise * smooth
    if use_grain:
        if grain:
            radius = detail.LUMA_RADIUS
            threshold = detail.LUMA_THRESHOLD * 2.0 ** (-3.0 * grain["detail"])
            weight = frozen_weight([p], radius, threshold * threshold)
            keep = box(weight, radius)
            smooth = keep * p + box((1.0 - weight) * box(p, radius), radius)
            removed = p - smooth
            coarse = grain["contrast"] * box(removed, detail.CONTRAST_RADIUS)
            q = np.maximum(p + grain["amount"] * (coarse - removed), 0.0)
            new_y = y + (q * q - y)
        else:
            new_y = (1 - 0.3 * denoise) * y + 0.3 * denoise * tone.blur(y, 0.8)
    return (new_y[..., None] + new_chroma).astype(np.float32)


def frozen_weight(planes, radius, eps):
    variance = 0.0
    for plane in planes:
        soft = detail._box(plane, 1)
        mean = detail._box(soft, radius)
        variance = variance + np.maximum(detail._box(soft * soft, radius) - mean * mean, 0.0)
    return variance / (variance + eps)


def frozen_sharpen(x, legacy, block):
    params = block.get("sharpen")
    if params is None:
        if legacy <= 0:
            return x
        y = x @ tone.LUMA
        delta = legacy * np.clip(y - tone.blur(y, 1.0), -0.05, 0.05)
        return tone.scale(x, ((y + delta) / np.maximum(y, 1e-6)).astype(np.float32))
    if params["amount"] <= 0:
        return x
    y = np.maximum(x @ tone.LUMA, 0.0)
    p = np.sqrt(y)
    band = p - tone.blur(p, params["radius"])
    band += detail.FINE_GAIN * params["detail"] * (p - tone.blur(p, detail.FINE_SIGMA))
    limit = detail.HALO_MIN + detail.HALO_SPAN * params["detail"]
    delta = limit * np.tanh(detail.SHARPEN_GAIN * params["amount"] / limit * band)
    amount = params["mask"]
    if amount > 0:
        soft = np.pad(tone.blur(p, 1.0), 1, mode="edge")
        across = soft[1:-1, 2:] - soft[1:-1, :-2]
        down = soft[2:, 1:-1] - soft[:-2, 1:-1]
        gradient = detail._box(np.sqrt(across * across + down * down) / 2, detail.MASK_RADIUS)
        threshold = detail.MASK_THRESHOLD * amount
        t = np.clip((gradient - threshold / 2) / threshold, 0.0, 1.0)
        mask = t * t * (3 - 2 * t)
    else:
        mask = np.ones_like(p)
    delta *= mask
    q = np.maximum(p + delta, 0.0)
    ratio = np.minimum(q * q / np.maximum(y, 1e-6), detail.MAX_RATIO)
    return tone.scale(x, np.where(delta == 0, 1.0, ratio).astype(np.float32))


def frozen_apply(linear, controls):
    x = tone._toned(linear, controls)
    d = controls["denoise"]
    if controls.get("detail"):
        block = controls["detail"]
        x = frozen_sharpen(frozen_noise(x, d, block), controls["sharpen"], block)
        d = 0
    if d > 0:
        y = x @ tone.LUMA
        chroma = x - y[..., None]
        smooth = np.stack([tone.blur(chroma[..., c], 1.5) for c in range(3)], axis=-1)
        chroma = (1 - d) * chroma + d * smooth
        y = (1 - 0.3 * d) * y + 0.3 * d * tone.blur(y, 0.8)
        x = (y[..., None] + chroma).astype(np.float32)
    if controls["sharpen"] > 0 and not controls.get("detail"):
        y = x @ tone.LUMA
        delta = controls["sharpen"] * np.clip(y - tone.blur(y, 1.0), -0.05, 0.05)
        x = tone.scale(x, ((y + delta) / np.maximum(y, 1e-6)).astype(np.float32))
    vibrance = float(controls.get("vibrance", 0.0))
    if vibrance != 0.0 and not controls.get("bw", False):
        high = x.max(axis=-1)
        saturation = np.clip((high - x.min(axis=-1)) / np.maximum(high, 1e-6), 0, 1)
        y = (x @ tone.LUMA)[..., None]
        x = y + (x - y) * (1 + np.float32(vibrance) * (1 - saturation))[..., None]
    if controls.get("bw", False):
        mono = x @ tone.LUMA
        x = np.stack([mono, mono, mono], axis=-1)
    return np.clip(x, 0, 1).astype(np.float32)


# ---------- synthetic pictures and recipes


def pictures(h=250, w=180):
    rng = np.random.default_rng(3)
    ramp = np.linspace(0, 1, w, dtype=np.float32)[None, :, None].repeat(h, 0).repeat(3, 2)

    def noise(a):
        return rng.normal(0, a, (h, w, 3)).astype(np.float32)

    def clip(a):
        return np.clip(a, 0, 1.05).astype(np.float32)

    out = {
        "degrade_escuro": clip(ramp * 0.02 + noise(0.0005)),
        "clara": clip(0.6 + 0.45 * ramp + noise(0.03)),
        "escura": clip(0.01 + noise(0.01)),
        "saturada": clip(ramp * np.array([1.0, 0.05, 0.0], np.float32) + noise(0.02)),
        "aleatoria": rng.random((h, w, 3)).astype(np.float32) ** 3,
    }
    line = out["clara"].copy()
    line[:, w // 2 : w // 2 + 2] = 0
    line[h // 2] = 1
    out["linha_forte"] = line
    return out


def recipe(**changes):
    return tone.normalize_controls({**tone.neutral(), **changes})


RANGES = {
    "exposure_ev": (-3, 3),
    "shadows": (-1, 1),
    "highlights": (-1, 1),
    "whites": (-1, 1),
    "blacks": (-1, 1),
    "temperature": (-1, 1),
    "tint": (-1, 1),
    "contrast": (-1, 1),
    "vibrance": (-1, 1),
    "denoise": (0.5,),
    "sharpen": (1.0,),
    "bw": (True,),
}
STRONG = {
    "sharpen": {"amount": 1.0, "radius": 3.0, "detail": 1.0, "mask": 1.0},
    "luma": {"amount": 1.0, "detail": 0.0, "contrast": 1.0},
    "color": {"amount": 1.0, "detail": 0.0, "smooth": 1.0},
}
FINE = {
    "sharpen": {"amount": 0.6, "radius": 0.5, "detail": 0.0, "mask": 0.0},
    "luma": {"amount": 0.6, "detail": 1.0, "contrast": 0.0},
    "color": {"amount": 0.6, "detail": 1.0, "smooth": 0.0},
}


def recipes():
    out = [recipe()]
    for key, values in RANGES.items():
        out += [recipe(**{key: v}) for v in values]
    for gains in ((4, 1, 0.25), (0.25, 1, 4), (4, 4, 4), (0.25, 0.25, 0.25)):
        out.append(recipe(wb={"mode": "manual", "gains": list(gains)}))
    rng = np.random.default_rng(11)
    for _ in range(30):
        changes = {}
        for key, values in RANGES.items():
            if key == "bw":
                changes[key] = bool(rng.random() < 0.1)
            elif rng.random() < 0.55:
                low, high = (0, values[0]) if len(values) == 1 else values
                changes[key] = float(rng.uniform(low, high))
        out.append(recipe(**changes))
    return out


def detail_recipes():
    out = []
    for block in (STRONG, FINE):
        out.append(recipe(detail={"v": 1, **block}, denoise=0.3, sharpen=0.4))
        for family in block:
            out.append(recipe(detail={"v": 1, family: block[family]}, denoise=0.3, sharpen=0.4))
    out.append(recipe(detail={"v": 1, **STRONG}, exposure_ev=2.0, vibrance=1.0, contrast=1.0))
    return out


OLD = {  # a recipe saved before whites, contrast, vibrance and detail existed
    "exposure_ev": 0.4,
    "shadows": 0.2,
    "highlights": 0.3,
    "wb": {"mode": "captura", "gains": [1.0, 1.0, 1.0]},
    "denoise": 0.2,
    "sharpen": 0.3,
}


def exact(linear, controls):
    return np.asarray(develop.encode(tone.apply(linear, controls)), np.int16)


def worst(linear, controls, **kw):
    before = linear.copy()
    got = rapido.render(linear, controls, **kw)
    assert np.array_equal(linear, before), "a entrada mudou"
    assert got.mode == "RGB" and got.size == (linear.shape[1], linear.shape[0])
    return int(np.abs(np.asarray(got, np.int16) - exact(linear, controls)).max())


# ---------- the fast path


@pytest.mark.parametrize("name", list(pictures(4, 4)))
def test_fast_is_within_one_level_of_exact(name):
    linear = pictures()[name]
    for controls in [*recipes(), *detail_recipes(), OLD]:
        assert worst(linear, controls) <= 1, controls


@pytest.mark.parametrize("workers", [1, 3, 6])
def test_no_seam_between_strips(workers):
    base = np.concatenate(list(pictures(150, 90).values()))  # 900 rows: six strips
    for controls in (recipe(denoise=0.5, sharpen=1.0), *detail_recipes()[::4]):
        assert worst(base, controls, workers=workers) <= 1
        one = np.asarray(rapido.render(base, controls, workers=1), np.int16)
        many = np.asarray(rapido.render(base, controls, workers=workers), np.int16)
        assert np.abs(one - many).max() <= 1


@pytest.mark.parametrize("shape", [(1, 1), (1, 9), (9, 1), (4, 4), (5, 7), (31, 2), (400, 20)])
def test_smaller_than_the_margin_and_vertical(shape):
    linear = np.random.default_rng(5).random((*shape, 3)).astype(np.float32)
    for controls in (recipe(denoise=0.5, sharpen=1.0, vibrance=0.5), *detail_recipes()[::3]):
        assert worst(linear, controls) <= 1


def test_one_core(monkeypatch):
    monkeypatch.setattr(rapido.os, "cpu_count", lambda: 1)
    monkeypatch.setattr(rapido, "_POOL", None)  # nothing may be queued
    assert worst(pictures(600, 40)["clara"], recipe(denoise=0.5, sharpen=1.0)) <= 1


def test_read_only_and_cropped_input():
    linear = pictures(300, 200)["aleatoria"][7:290, 3:150]
    linear.flags.writeable = False
    assert worst(linear, recipe(exposure_ev=1.0, sharpen=0.5)) <= 1


def test_default_workers_by_size(monkeypatch):
    seen = []
    real = rapido._strips
    monkeypatch.setattr(rapido, "_strips", lambda rows, n: seen.append(n) or real(rows, n))
    monkeypatch.setattr(rapido.os, "cpu_count", lambda: 12)
    rapido.render(np.zeros((100, 100, 3), np.float32), recipe())
    rapido.render(np.zeros((1300, 1200, 3), np.float32), recipe())
    assert seen == [4, 6]


def test_four_requests_at_once_do_not_mix():
    base = np.concatenate(list(pictures(150, 90).values()))
    controls = [recipe(exposure_ev=v, denoise=0.3, sharpen=0.5) for v in (-1.0, 0.0, 0.5, 1.5)]
    alone = [np.asarray(rapido.render(base, c)) for c in controls]
    threads, wrong = cv2.getNumThreads(), []

    def ask(i):
        for _ in range(5):
            if not np.array_equal(np.asarray(rapido.render(base, controls[i])), alone[i]):
                wrong.append(i)

    running = [threading.Thread(target=ask, args=(i,), daemon=True) for i in range(4)]
    for thread in running:
        thread.start()
    for thread in running:
        thread.join(60)
    assert not any(t.is_alive() for t in running) and not wrong
    assert cv2.getNumThreads() == threads


# ---------- the exact path: the very same bits


def boundary_values():
    """Every float32 where the frozen formula changes level, and two neighbours each side."""
    one = int(np.float32(1).view(np.int32))
    levels = np.arange(1, 256)
    low, high = np.zeros(255, np.int64), np.full(255, one, np.int64)
    while (low < high).any():
        mid = (low + high) // 2
        ok = frozen_encode(mid.astype(np.int32).view(np.float32)) >= levels
        high, low = np.where(ok, mid, high), np.where(ok, low, mid + 1)
    codes = (low[:, None] + np.arange(-2, 3)).ravel().clip(0, one)
    return codes.astype(np.int32).view(np.float32)


def test_encode_keeps_every_byte():
    rng = np.random.default_rng(1)
    one = int(np.float32(1).view(np.int32))
    odd = [-1e9, -1.0, -1e-30, -0.0, 0.0, 1e-45, 1.0, 1.0000001, 2.0, np.inf, -np.inf]
    values = np.concatenate(
        [
            boundary_values(),
            rng.integers(0, one + 1, 300_000).astype(np.int32).view(np.float32),
            rng.random(100_000).astype(np.float32),
            np.array([*odd, np.nan, -np.nan], np.float32),
        ]
    )
    values = values[: values.size // 3 * 3].reshape(1, -1, 3)
    before = values.copy()
    assert np.array_equal(np.asarray(develop.encode(values)), frozen_encode(values))
    assert np.array_equal(values, before, equal_nan=True)
    wide = rng.random((40, 30, 3)) * 1.2 - 0.1  # float64, as some callers may give
    assert np.array_equal(np.asarray(develop.encode(wide)), frozen_encode(wide))


def test_encode_runs_on_the_queue_of_the_caller():
    from concurrent.futures import ThreadPoolExecutor

    linear = np.random.default_rng(1).random((1100, 1000, 3)).astype(np.float32)
    used = []

    class Mine(ThreadPoolExecutor):
        def submit(self, *args, **kw):
            used.append(1)
            return super().submit(*args, **kw)

    with Mine(2) as pool:
        got = develop.encode(linear, pool=pool)
    assert used and np.array_equal(np.asarray(got), frozen_encode(linear))


@pytest.mark.parametrize("degrees", [-31.0, -2.5, 0.7, 12.0])
def test_turn_keeps_every_bit(degrees):
    image = pictures(260, 340)["aleatoria"] * 1.3
    geo = {"rotate_deg": degrees, "crop": [0.1, 0.05, 0.9, 0.8]}
    got = geometry.apply(image, geo)
    assert got.dtype == np.float32 and np.array_equal(got, frozen_geometry(image, geo))


@pytest.mark.parametrize("name", list(pictures(4, 4)))
def test_tone_apply_keeps_every_bit(name):
    linear = pictures(90, 70)[name]
    signed = linear - np.float32(0.01)  # below zero and both zeros reach the vibrance
    signed[::7, ::5] = -0.0
    for controls in [*recipes(), *detail_recipes(), OLD | {"vibrance": 0.7}]:
        for x in (linear, signed):
            if controls.get("detail") and x is signed:
                continue
            assert np.array_equal(tone.apply(x, controls), frozen_apply(x, controls)), controls


def profiled(mode, size, icc):
    rng = np.random.default_rng(4)
    bands = len(mode)
    data = rng.integers(0, 256, (size[1], size[0], bands), np.uint8)
    image = Image.fromarray(data, mode)
    image.info["icc_profile"] = icc
    return image


@pytest.mark.parametrize("mode", ["RGB", "RGBA"])
@pytest.mark.parametrize("size", [(64, 48), (1300, 901)])
def test_profile_conversion_keeps_every_byte(mode, size):
    icc = color.ADOBE_RGB.tobytes()
    image = profiled(mode, size, icc)
    want = ImageCms.profileToProfile(
        image,
        ImageCms.ImageCmsProfile(io.BytesIO(icc)),
        color.SRGB,
        outputMode="RGB",
        renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC,
    )
    got, label = color.convert(image, True)
    assert label == "ICC → sRGB" and got.mode == want.mode and got.size == want.size
    assert got.tobytes() == want.tobytes()
    assert got.info.get("icc_profile") == want.info.get("icc_profile")


def test_big_profile_conversion_runs_in_strips(monkeypatch):
    seen = set()
    real = color._transform_strip

    def spy(*args):
        seen.add(args[-1])
        return real(*args)

    monkeypatch.setattr(color, "_transform_strip", spy)
    color.convert(profiled("RGB", (1300, 901), color.ADOBE_RGB.tobytes()), True)
    assert len(seen) > 1


def test_wrong_profile_still_fails_the_same_way():
    image = profiled("RGB", (1300, 901), b"not a profile")
    with pytest.raises((OSError, ImageCms.PyCMSError)):
        color.convert(image, True)
    gray = Image.new("L", (1300, 901))
    gray.info["icc_profile"] = color.ADOBE_RGB.tobytes()
    with pytest.raises(ImageCms.PyCMSError):
        color.convert(gray, True)


# ---------- pure colour against exact black: luminance cancels and sharpening hangs on it


def srgb_linear(colour):
    v = np.float32(colour) / 255
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4).astype(np.float32)


COLOUR_MAX = {"amount": 1.0, "detail": 0.0, "smooth": 1.0}
SHARP = {"amount": 0.5, "radius": 1.0, "detail": 0.25, "mask": 0.0}
ON_BLACK = [
    recipe(detail={"v": 1, "color": COLOUR_MAX}, sharpen=0.3),
    recipe(detail={"v": 1, "color": COLOUR_MAX, "sharpen": SHARP}),
    recipe(
        detail={"v": 1, "color": COLOUR_MAX, "sharpen": SHARP},
        temperature=1.0,
        shadows=1.0,
        blacks=1.0,
    ),
    recipe(
        detail={"v": 1, "luma": {"amount": 0.0}},
        denoise=0.5,
        sharpen=1.0,
        temperature=1.0,
        tint=-1.0,
        shadows=1.0,
        highlights=0.5,
        whites=-0.5,
    ),
]


@pytest.mark.parametrize("colour", [(0, 0, 255), (255, 0, 0), (0, 255, 0), (255, 0, 255)])
def test_pure_colour_on_black(colour):
    square = np.zeros((300, 200, 3), np.float32)
    square[80:220, 40:160] = srgb_linear(colour)
    for controls in ON_BLACK:
        assert worst(square, controls) <= 1, controls


def black_and_colour_case(rng):
    """A small picture of exact black and saturated colour, and a recipe with `detail`."""
    palette = [(0, 0, 0), (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 0, 255), (255, 255, 255)]
    palette += [(0, 255, 255), (255, 255, 0), (40, 0, 0), (3, 3, 255), (128, 128, 128)]
    h, w = int(rng.integers(8, 90)), int(rng.integers(8, 90))
    picture = np.zeros((h, w, 3), np.float32)
    for _ in range(int(rng.integers(1, 7))):
        top, left = int(rng.integers(h)), int(rng.integers(w))
        colour = srgb_linear(palette[int(rng.integers(len(palette)))])
        picture[top : top + int(rng.integers(1, h)), left : left + int(rng.integers(1, w))] = colour
    if rng.random() < 0.3:
        dots = rng.random((h, w)) < 0.1
        picture[dots] = rng.random((int(dots.sum()), 3))

    def pick(low, high):
        return float(rng.choice([low, high, rng.uniform(low, high)]))

    block = {"v": 1}
    for family, defaults in tone.DETAIL_DEFAULTS.items():
        if rng.random() < 0.6:
            block[family] = {name: pick(*tone.DETAIL_LIMITS[name]) for name in defaults}
    if len(block) == 1:
        block["color"] = dict(COLOUR_MAX)
    changes = {"detail": block}
    for key, values in RANGES.items():
        if key != "bw" and rng.random() < 0.4:
            changes[key] = pick(0 if len(values) == 1 else values[0], values[-1])
    changes["bw"] = bool(rng.random() < 0.1)
    return picture, recipe(**changes)


def test_black_and_colour_sweep():
    rng = np.random.default_rng(2)
    for n in range(250):
        picture, controls = black_and_colour_case(rng)
        assert worst(picture, controls) <= 1, (n, controls)


def test_almost_black_beside_colour():
    """Below 1e-6 the exact factor falls to zero with the light, and sharpening magnifies it."""
    rng = np.random.default_rng(6)
    for _ in range(23):
        picture, controls = black_and_colour_case(rng)
        picture = picture + (rng.integers(0, 3, picture.shape) * 1e-5).astype(np.float32)
        picture = np.asarray(picture, np.float32)
    assert worst(picture, controls) <= 1


def test_curve_is_fine_enough_for_a_channel_near_zero():
    """A channel left near zero between large ones shows the step of the curve table."""
    controls = recipe(
        exposure_ev=3.0,
        shadows=0.5746,
        highlights=1.0,
        whites=1.0,
        blacks=0.2482,
        temperature=0.1106,
        contrast=-1.0,
        tint=-1.0,
        vibrance=-1.0,
        denoise=0.5,
        detail={
            "v": 1,
            "sharpen": {"amount": 1.0, "radius": 0.5, "detail": 0.0, "mask": 0.0},
            "luma": {"amount": 1.0, "detail": 0.0, "contrast": 0.0},
            "color": {"amount": 0.0, "detail": 0.8, "smooth": 0.82},
        },
    )
    picture = np.random.default_rng(21).random((60, 60, 3)).astype(np.float32)
    assert worst(picture, controls) <= 1
