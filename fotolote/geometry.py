"""Straighten and crop: pure geometry on linear images; numpy and Pillow only, no I/O.

Conventions: `rotate_deg` is positive for a clockwise turn of the picture, in the range
-45..45. `crop` is `[left, top, right, bottom]` in 0..1 over the ORIGINAL (already upright)
frame, as an axis-aligned rectangle of the turned frame (the canvas keeps the original size
and the turn is about its centre). A missing crop means the largest rectangle with the
frame's own proportions that holds no empty corner for the given turn.
"""

import math
import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PIL import Image

MAX_ROTATE = 45.0
MAX_PROPOSAL_DEG = 10.0  # the automatic suggestion keeps its old limit
MIN_SIDE = 0.2
ORIGINS = ("proposta", "manual")
KEYS = {"rotate_deg", "crop", "origem"}
EDGE_MARGIN_PX = 2.0  # keeps the bicubic footprint inside the turned frame
SKEW_MIN_SIDE = 16
SKEW_BAND = 10.0  # edges that deviate more than this from an axis are not "straight lines"
SKEW_BIN = 0.1
SKEW_PEAK_WINDOW = 0.5
SKEW_SMOOTH_BINS = 3
MIN_EDGE_PIXELS = 60
MIN_EDGE_MAGNITUDE = 0.02
EDGE_QUANTILE = 0.9
TENSOR_PASSES = 20
LUMA_PASSES = 3
MIN_COHERENCE = 0.7
AXIAL_FULL = 0.3
MIN_CONFIDENCE = 0.3
HIGH_CONFIDENCE = 0.6
MIN_PROPOSAL_DEG = 0.3
MAX_SAFE_DEG = 3.0
MAX_SAFE_LOSS_PCT = 10.0
INVALID = "Os ajustes de endireitar e cortar são inválidos."
OUT_OF_RANGE = "O giro deve ficar entre -45 e 45 graus."
BAD_CROP = "O corte é inválido. Use quatro valores entre 0 e 1, com pelo menos 20% de cada lado."
LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


_PLANES = ThreadPoolExecutor(max_workers=max(1, min(3, os.cpu_count() or 1)))  # F83


class GeometryError(ValueError):
    """Invalid geometry; the message is plain text for the screen."""


def _number(value, message):
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise GeometryError(message)
    try:  # a huge integer does not fit a float: refused like any other bad number
        number = float(value)
    except OverflowError:
        raise GeometryError(message) from None
    if not math.isfinite(number):
        raise GeometryError(message)
    return number


def normalize(geometry):
    """Validated geometry, or None when it is neutral (no turn and no crop)."""
    if geometry is None:
        return None
    if type(geometry) is not dict or set(geometry) - KEYS:
        raise GeometryError(INVALID)
    rotate = round(_number(geometry.get("rotate_deg", 0.0), INVALID), 2) + 0.0
    if abs(rotate) > MAX_ROTATE:
        raise GeometryError(OUT_OF_RANGE)
    origin = geometry.get("origem", "manual")
    if origin not in ORIGINS:
        raise GeometryError(INVALID)
    raw = geometry.get("crop")
    crop = None
    if raw is not None:
        if not isinstance(raw, list | tuple) or len(raw) != 4:
            raise GeometryError(BAD_CROP)
        crop = [round(_number(v, BAD_CROP), 4) + 0.0 for v in raw]
        left, top, right, bottom = crop
        if min(crop) < 0.0 or max(crop) > 1.0:
            raise GeometryError(BAD_CROP)
        if right - left < MIN_SIDE - 1e-9 or bottom - top < MIN_SIDE - 1e-9:
            raise GeometryError(BAD_CROP)
    if rotate == 0.0 and crop is None:
        return None
    return {"rotate_deg": rotate, "crop": crop, "origem": origin}


def _scale_for(width, height, radians, margin=0.0):
    """Largest s so the frame scaled by s (same proportions) fits the turned frame."""
    c, s = abs(math.cos(radians)), abs(math.sin(radians))
    first = (width - 2 * margin) / (width * c + height * s)
    second = (height - 2 * margin) / (width * s + height * c)
    return max(0.0, min(first, second, 1.0))


def inscribed_rect(width, height, degrees):
    """(w, h) of the largest axis-aligned rectangle, same proportions, inside the turned frame."""
    scale = _scale_for(width, height, math.radians(degrees))
    return width * scale, height * scale


def _clip(polygon, normal, limit):
    """Keep the part of a convex polygon where normal . p <= limit (Sutherland-Hodgman)."""
    out = []
    for index, current in enumerate(polygon):
        before = polygon[index - 1]
        d_current = normal[0] * current[0] + normal[1] * current[1] - limit
        d_before = normal[0] * before[0] + normal[1] * before[1] - limit
        if (d_current <= 1e-9) != (d_before <= 1e-9):
            t = d_before / (d_before - d_current)
            out.append(
                (before[0] + t * (current[0] - before[0]), before[1] + t * (current[1] - before[1]))
            )
        if d_current <= 1e-9:
            out.append(current)
    return out


def _centre_region(width, height, radians, half_w, half_h, margin):
    """Convex polygon of centres (relative to the frame centre) that keep a rect inside."""
    c, s = math.cos(radians), math.sin(radians)
    reach_u, reach_v = width / 2 - margin, height / 2 - margin
    # the rectangle also stays on the canvas (a turned picture pokes out of it at the corners)
    box_x, box_y = max(width / 2 - half_w, 0.0), max(height / 2 - half_h, 0.0)
    polygon = [(-box_x, -box_y), (box_x, -box_y), (box_x, box_y), (-box_x, box_y)]
    for sign_x in (-1, 1):
        for sign_y in (-1, 1):
            ex, ey = sign_x * half_w, sign_y * half_h
            shift_u, shift_v = c * ex + s * ey, -s * ex + c * ey
            for sign in (-1, 1):
                polygon = _clip(polygon, (sign * c, sign * s), reach_u - sign * shift_u)
                polygon = _clip(polygon, (-sign * s, sign * c), reach_v - sign * shift_v)
                if not polygon:
                    return []
    return polygon


def _nearest(polygon, point):
    best, best_distance = polygon[0], math.inf
    for index, a in enumerate(polygon):
        b = polygon[(index + 1) % len(polygon)]
        ex, ey = b[0] - a[0], b[1] - a[1]
        length = ex * ex + ey * ey
        t = (
            0.0
            if length == 0
            else max(0.0, min(1.0, ((point[0] - a[0]) * ex + (point[1] - a[1]) * ey) / length))
        )
        candidate = (a[0] + t * ex, a[1] + t * ey)
        distance = math.hypot(point[0] - candidate[0], point[1] - candidate[1])
        if distance < best_distance:
            best, best_distance = candidate, distance
    return best


def _orient(polygon):
    area = sum(
        polygon[i][0] * polygon[(i + 1) % len(polygon)][1]
        - polygon[(i + 1) % len(polygon)][0] * polygon[i][1]
        for i in range(len(polygon))
    )
    return polygon if area >= 0 else polygon[::-1]


def fit_crop(width, height, degrees, crop):
    """Crop `[l, t, r, b]` (0..1 over the original frame) that holds no empty corner.

    Without a crop it is the centred inscribed rectangle. A crop that leaves the valid area
    is moved, and shrunk only if moving is not enough, as little as possible.
    """
    radians = math.radians(degrees)
    margin = EDGE_MARGIN_PX if degrees != 0 else 0.0
    if crop is None:
        scale = _scale_for(width, height, radians, margin)
        half_w, half_h = scale / 2, scale / 2
        return [
            round(0.5 - half_w, 6),
            round(0.5 - half_h, 6),
            round(0.5 + half_w, 6),
            round(0.5 + half_h, 6),
        ]
    left, top, right, bottom = (min(max(float(v), 0.0), 1.0) for v in crop)
    if degrees == 0:
        return [left, top, right, bottom]
    a, b = (right - left) * width / 2, (bottom - top) * height / 2
    centre = ((left + right) / 2 - 0.5) * width, ((top + bottom) / 2 - 0.5) * height

    def place(factor):
        polygon = _centre_region(width, height, radians, a * factor, b * factor, margin)
        if not polygon:
            return None
        return centre if _fits(polygon, centre) else _nearest(_orient(polygon), centre)

    placed = place(1.0)
    factor = 1.0
    if placed is None:
        low, high = 0.0, 1.0
        for _ in range(40):
            mid = (low + high) / 2
            if place(mid) is None:
                high = mid
            else:
                low = mid
        factor = low * (1 - 1e-6)
        placed = place(factor)
    cx, cy = placed
    half_w, half_h = a * factor / width, b * factor / height
    edges = (
        0.5 + cx / width - half_w,
        0.5 + cy / height - half_h,
        0.5 + cx / width + half_w,
        0.5 + cy / height + half_h,
    )
    return [round(min(max(v, 0.0), 1.0), 6) + 0.0 for v in edges]


def _fits(polygon, point):
    polygon = _orient(polygon)
    if len(polygon) < 3:
        return False
    for index, a in enumerate(polygon):
        b = polygon[(index + 1) % len(polygon)]
        if (b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0]) < -1e-7:
            return False
    return True


def _pixel_box(width, height, crop):
    left = min(max(round(crop[0] * width), 0), width - 1)
    top = min(max(round(crop[1] * height), 0), height - 1)
    right = min(max(round(crop[2] * width), left + 1), width)
    bottom = min(max(round(crop[3] * height), top + 1), height)
    return left, top, right, bottom


def apply(linear, geometry):
    """Turn about the centre and crop; None gives back the very same array."""
    if geometry is None:
        return linear
    geo = normalize(geometry)
    if geo is None:
        return linear
    image = np.asarray(linear, dtype=np.float32)
    height, width = image.shape[:2]
    degrees = geo["rotate_deg"]
    crop = fit_crop(width, height, degrees, geo["crop"])
    left, top, right, bottom = _pixel_box(width, height, crop)
    if degrees == 0:
        return np.ascontiguousarray(image[top:bottom, left:right])
    rad = math.radians(degrees)
    c, s = math.cos(rad), math.sin(rad)
    cx, cy = width / 2, height / 2
    ox, oy = left - cx, top - cy
    coefficients = (c, s, cx + c * ox + s * oy, -s, c, cy - s * ox + c * oy)
    size = (right - left, bottom - top)
    ceiling = max(1.0, float(image.max())) if image.size else 1.0

    def turn(channel):
        plane = Image.fromarray(np.ascontiguousarray(image[..., channel]), "F")
        turned = plane.transform(
            size, Image.Transform.AFFINE, coefficients, Image.Resampling.BICUBIC
        )
        return np.clip(np.asarray(turned, dtype=np.float32), 0.0, ceiling)

    planes = list(_PLANES.map(turn, range(image.shape[2])))  # Pillow lets go of the interpreter
    return np.stack(planes, axis=-1).astype(np.float32)


def _blur121(plane):
    for axis in (0, 1):
        padded = np.pad(plane, [(1, 1) if a == axis else (0, 0) for a in range(2)], mode="edge")
        size = plane.shape[axis]
        plane = (
            np.take(padded, np.arange(0, size), axis=axis)
            + 2 * np.take(padded, np.arange(1, size + 1), axis=axis)
            + np.take(padded, np.arange(2, size + 2), axis=axis)
        ) / 4
    return plane


def estimate_skew(linear_thumb):
    """Turn to APPLY to straighten, by the consensus of near-horizontal/vertical edges.

    Returns `{"degrees": float, "confidence": 0..1}` or None when there is no reliable
    consensus (flat or noisy picture, diagonals, grids).
    """
    thumb = np.asarray(linear_thumb, dtype=np.float32)
    if thumb.ndim != 3 or min(thumb.shape[:2]) < SKEW_MIN_SIDE:
        return None
    luma = np.sqrt(np.clip(thumb @ LUMA, 0.0, 1.0))
    for _ in range(LUMA_PASSES):
        luma = _blur121(luma)
    gx = (
        (  # Scharr: nearly isotropic, so the edge direction is not pulled towards the axes
            3 * (luma[:-2, 2:] - luma[:-2, :-2])
            + 10 * (luma[1:-1, 2:] - luma[1:-1, :-2])
            + 3 * (luma[2:, 2:] - luma[2:, :-2])
        )
        / 32
    )
    gy = (
        3 * (luma[2:, :-2] - luma[:-2, :-2])
        + 10 * (luma[2:, 1:-1] - luma[:-2, 1:-1])
        + 3 * (luma[2:, 2:] - luma[:-2, 2:])
    ) / 32
    jxx, jyy, jxy = gx * gx, gy * gy, gx * gy
    for _ in range(TENSOR_PASSES):  # structure tensor: averages stair steps along a line
        jxx, jyy, jxy = _blur121(jxx), _blur121(jyy), _blur121(jxy)
    trace = jxx + jyy
    strength = np.sqrt(trace)
    coherence = np.sqrt((jxx - jyy) ** 2 + 4 * jxy**2) / np.maximum(trace, 1e-12)
    limit = max(float(np.quantile(strength, EDGE_QUANTILE)), MIN_EDGE_MAGNITUDE)
    strong = (strength >= limit) & (coherence >= MIN_COHERENCE)
    if int(strong.sum()) < MIN_EDGE_PIXELS:
        return None
    weight = (strength * coherence)[strong].astype(np.float64)
    normal = 0.5 * np.degrees(np.arctan2(2 * jxy[strong], (jxx - jyy)[strong]))
    deviation = (normal + 45.0) % 90.0 - 45.0  # distance to the nearest axis, in -45..45
    total = float(weight.sum())
    near = np.abs(deviation) <= SKEW_BAND
    axial = float(weight[near].sum())
    if axial <= 0.0 or axial / total <= 0.0:
        return None
    values, weights = deviation[near], weight[near]
    edges = np.arange(-SKEW_BAND, SKEW_BAND + SKEW_BIN / 2, SKEW_BIN)
    histogram, _ = np.histogram(values, bins=edges, weights=weights)
    kernel = np.exp(
        -0.5 * (np.arange(-3 * SKEW_SMOOTH_BINS, 3 * SKEW_SMOOTH_BINS + 1) / SKEW_SMOOTH_BINS) ** 2
    )
    smooth = np.convolve(histogram, kernel / kernel.sum(), mode="same")
    peak = float(edges[int(smooth.argmax())] + SKEW_BIN / 2)
    window = np.abs(values - peak) <= SKEW_PEAK_WINDOW
    if not window.any() or weights[window].sum() <= 0:
        return None
    refined = float(np.average(values[window], weights=weights[window]))
    window = np.abs(values - refined) <= SKEW_PEAK_WINDOW
    concentration = float(weights[window].sum() / axial)
    confidence = concentration * min(1.0, axial / total / AXIAL_FULL)
    if confidence < MIN_CONFIDENCE:
        return None
    return {"degrees": round(-refined, 2) + 0.0, "confidence": round(min(confidence, 1.0), 3)}


def _comma(value):
    return f"{value:.1f}".replace(".", ",")


def propose(linear_thumb, width, height):
    """Reversible proposal for one photo, or None when there is nothing safe to suggest."""
    found = estimate_skew(linear_thumb)
    if found is None or abs(found["degrees"]) < MIN_PROPOSAL_DEG:
        return None
    rotate = round(max(-MAX_PROPOSAL_DEG, min(MAX_PROPOSAL_DEG, found["degrees"])), 1) + 0.0
    crop = [round(v, 4) for v in fit_crop(width, height, rotate, None)]
    kept = (crop[2] - crop[0]) * (crop[3] - crop[1])
    loss = round((1.0 - kept) * 100, 1)
    sure = found["confidence"] >= HIGH_CONFIDENCE
    side = "direita" if rotate > 0 else "esquerda"
    if loss < 1.0:
        cut = "cortar menos de 1% das bordas"
    else:
        cut = f"cortar {round(loss)}% das bordas"
    return {
        "rotate_deg": rotate,
        "crop": crop,
        "perda_pct": loss,
        "confianca": "alta" if sure else "baixa",
        "exige_aceite": abs(rotate) > MAX_SAFE_DEG or loss > MAX_SAFE_LOSS_PCT or not sure,
        "texto": f"Girar {_comma(abs(rotate))}° para a {side} e {cut}.",
    }
