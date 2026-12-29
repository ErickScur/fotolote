"""F30: manual noise reduction and sharpening; pure numpy, no I/O.

Each family (`sharpen`, `luma`, `color`) is manual when present in the recipe's `detail` block and
automatic when absent: an automatic family runs the matching part of the old calculation of
`tone.apply`. Order: noise (colour and grain, both from the same input), then sharpening.

The work goes in square tiles with `reach()` pixels of overlap, on few threads: the temporaries
stay small whatever the size of the photo, and a tile gives the very pixels the whole picture
would give. Grain and sharpening work on the square root of luminance, close to how the eye sees
it, so one threshold serves shadows and light.
"""

import os
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import tone

TILE = 384
WORKERS = max(1, min(4, os.cpu_count() or 1))
# grain: edge-preserving smoothing (guided filter)
LUMA_RADIUS = 3
LUMA_THRESHOLD = 0.06  # at detail 0; each third of `detail` halves it
CONTRAST_RADIUS = 2
# colour spots: the three colour differences smoothed with one shared weight
COLOR_RADIUS_MIN = 2
COLOR_RADIUS_SPAN = 8  # added at smooth 1
COLOR_THRESHOLD = 0.2  # at detail 0
COLOR_FLOOR = 0.05  # colour differences are measured relative to sqrt(luminance) + this
# sharpening
SHARPEN_GAIN = 1.5
FINE_SIGMA = 0.5
FINE_GAIN = 2.0  # extra weight of the finest structure at detail 1
HALO_MIN = 0.015  # largest change of sqrt(luminance), at detail 0
HALO_SPAN = 0.06  # added at detail 1
MASK_THRESHOLD = 0.03  # gradient of sqrt(luminance) left alone at mask 1
MASK_RADIUS = 2
MAX_RATIO = 4.0  # near black, sharpening never multiplies a pixel by more than this
# reach in pixels of the automatic (old) filters: blur(1.5), blur(0.8) and blur(1.0)
AUTO_NOISE_REACH = 5
AUTO_SHARPEN_REACH = 3

_POOL = ThreadPoolExecutor(max_workers=WORKERS)


def reach():
    """Farthest pixel that can change the result of one pixel: noise, then sharpening."""
    color = 2 * (COLOR_RADIUS_MIN + COLOR_RADIUS_SPAN) + 1
    grain = 2 * LUMA_RADIUS + 1 + CONTRAST_RADIUS
    radius_max = tone.DETAIL_LIMITS["radius"][1]
    sharpen = int(np.ceil(3 * radius_max))
    mask = 3 + 1 + MASK_RADIUS  # blur(1.0), central difference, mean
    return max(color, grain, AUTO_NOISE_REACH) + max(sharpen, mask, AUTO_SHARPEN_REACH)


def _window_sum(a, size, axis):
    """Sum of every `size` neighbours along `axis`, adding runs of 1, 2, 4... pixels.

    Only the neighbours are added (no running total), so the result of a pixel does not
    depend on where the tile begins, and the additions stay few and fast in float32.
    """

    def part(array, start, stop):
        return array[start:stop] if axis == 0 else array[:, start:stop]

    length = a.shape[axis] - size + 1
    total, run_, width, offset = None, a, 1, 0
    while width <= size:
        if size & width:
            piece = part(run_, offset, offset + length)
            total = piece.copy() if total is None else np.add(total, piece, out=total)
            offset += width
        if width * 2 <= size:
            run_ = part(run_, 0, -width) + part(run_, width, None)
        width *= 2
    return total


def _box(plane, radius):
    """Mean of the (2 radius + 1) square around each pixel; borders are mirrored."""
    size = 2 * radius + 1
    out = plane
    for axis in (0, 1):
        if out.shape[axis] > radius:  # same mirror as np.pad "reflect", much cheaper
            if axis == 0:
                padded = np.concatenate((out[radius:0:-1], out, out[-2 : -radius - 2 : -1]))
            else:
                padded = np.concatenate(
                    (out[:, radius:0:-1], out, out[:, -2 : -radius - 2 : -1]), axis=1
                )
        else:
            pad = [(radius, radius) if a == axis else (0, 0) for a in range(2)]
            padded = np.pad(out, pad, mode="reflect")
        out = _window_sum(padded, size, axis) * np.float32(1 / size)
    return out


# F83: the filters the calculation is made with; the screen path (`rapido`) brings its own
Filters = namedtuple("Filters", "box blur")
EXACT = Filters(_box, lambda plane, sigma: tone.blur(plane, sigma))


def _luminance(x):
    return np.maximum(x @ tone.LUMA, 0.0)


def _guide_weight(planes, radius, eps, box):
    """1 where the neighbourhood has structure (kept), 0 where it is only grain (smoothed).

    The variation is measured after a 3x3 mean, which removes most grain and keeps edges.
    """
    variance = 0.0
    for plane in planes:
        soft = box(plane, 1)
        mean = box(soft, radius)
        variance = variance + np.maximum(box(soft * soft, radius) - mean * mean, 0.0)
    return variance / (variance + eps)


def _guided(plane, keep, weight, radius, box):
    """Guided filter of `plane` by itself with the weights already measured."""
    return keep * plane + box((1.0 - weight) * box(plane, radius), radius)


def _grain_change(y, p, params, box):
    """Change of luminance made by the manual grain reduction."""
    threshold = LUMA_THRESHOLD * 2.0 ** (-3.0 * params["detail"])
    weight = _guide_weight([p], LUMA_RADIUS, threshold * threshold, box)
    smooth = _guided(p, box(weight, LUMA_RADIUS), weight, LUMA_RADIUS, box)
    removed = p - smooth
    # contrast: the coarser part of what was removed goes back, the finest grain stays out
    change = params["amount"] * (params["contrast"] * box(removed, CONTRAST_RADIUS) - removed)
    q = np.maximum(p + change, 0.0)
    return q * q - y


def _color_change(chroma, p, params, box):
    """Change of the colour differences made by the manual colour reduction; luminance stays."""
    radius = COLOR_RADIUS_MIN + round(COLOR_RADIUS_SPAN * params["smooth"])
    threshold = COLOR_THRESHOLD * 2.0 ** (-3.0 * params["detail"])
    scale = p + COLOR_FLOOR
    # red and blue differences only: green is what keeps the luminance of the difference at zero
    red, blue = (chroma[..., c] / scale for c in (0, 2))
    weight = _guide_weight([red, blue, p], radius, threshold * threshold, box)
    keep = box(weight, radius)
    red, blue = (_guided(plane, keep, weight, radius, box) * scale for plane in (red, blue))
    green = -(tone.LUMA[0] * red + tone.LUMA[2] * blue) / tone.LUMA[1]
    return params["amount"] * (np.stack([red, green, blue], axis=-1) - chroma)


def _noise(x, denoise, block, filters=EXACT):
    color, grain = block.get("color"), block.get("luma")
    use_color = color["amount"] > 0 if color else denoise > 0
    use_grain = grain["amount"] > 0 if grain else denoise > 0
    if not (use_color or use_grain):
        return x
    y = x @ tone.LUMA
    chroma = x - y[..., None]
    p = np.sqrt(np.maximum(y, 0.0))
    new_chroma, new_y = chroma, y
    if use_color:
        if color:
            new_chroma = chroma + _color_change(chroma, p, color, filters.box)
        else:
            smooth = np.stack([filters.blur(chroma[..., c], 1.5) for c in range(3)], axis=-1)
            new_chroma = (1 - denoise) * chroma + denoise * smooth
    if use_grain:
        if grain:
            new_y = y + _grain_change(y, p, grain, filters.box)
        else:
            new_y = (1 - 0.3 * denoise) * y + 0.3 * denoise * filters.blur(y, 0.8)
    # below zero stays, as in the old calculation: black and white still counts on it
    return (new_y[..., None] + new_chroma).astype(np.float32)


def _mask_plane(p, amount, filters=EXACT):
    """0 where the area is smooth (not sharpened), 1 on edges; `amount` 0 means everywhere."""
    if amount <= 0:
        return np.ones_like(p)
    soft = np.pad(filters.blur(p, 1.0), 1, mode="edge")
    across = soft[1:-1, 2:] - soft[1:-1, :-2]
    down = soft[2:, 1:-1] - soft[:-2, 1:-1]
    gradient = filters.box(np.sqrt(across * across + down * down) / 2, MASK_RADIUS)
    threshold = MASK_THRESHOLD * amount
    t = np.clip((gradient - threshold / 2) / threshold, 0.0, 1.0)
    return t * t * (3 - 2 * t)


def _sharpen(x, legacy, block, filters=EXACT):
    params = block.get("sharpen")
    if params is None:
        if legacy <= 0:
            return x
        y = x @ tone.LUMA
        delta = legacy * np.clip(y - filters.blur(y, 1.0), -0.05, 0.05)
        return tone.scale(x, ((y + delta) / np.maximum(y, 1e-6)).astype(np.float32))
    if params["amount"] <= 0:
        return x
    y = _luminance(x)
    p = np.sqrt(y)
    band = p - filters.blur(p, params["radius"])
    band += FINE_GAIN * params["detail"] * (p - filters.blur(p, FINE_SIGMA))
    limit = HALO_MIN + HALO_SPAN * params["detail"]
    delta = limit * np.tanh(SHARPEN_GAIN * params["amount"] / limit * band)
    delta *= _mask_plane(p, params["mask"], filters)
    q = np.maximum(p + delta, 0.0)
    ratio = np.minimum(q * q / np.maximum(y, 1e-6), MAX_RATIO)
    return tone.scale(x, np.where(delta == 0, 1.0, ratio).astype(np.float32))


def _tiles(x, work, out, queue=None):
    """Run `work` on overlapping tiles of `x` and keep the middle of each one in `out`."""
    margin = reach()
    height, width = x.shape[:2]

    # a picture as narrow as the 100% piece goes in full-width bands: less overlap to redo
    across = width if width <= 5 * TILE else TILE

    def one(corner):
        top, left = corner
        bottom, right = min(top + TILE, height), min(left + across, width)
        up, west = max(top - margin, 0), max(left - margin, 0)
        piece = x[up : min(bottom + margin, height), west : min(right + margin, width)]
        result = work(piece)
        out[top:bottom, left:right] = result[top - up : bottom - up, left - west : right - west]

    corners = [(t, left) for t in range(0, height, TILE) for left in range(0, width, across)]
    if len(corners) == 1:
        one(corners[0])
    elif queue is None:
        for _ in _POOL.map(one, corners):
            pass
    else:  # F86: the caller's own queue, anything with `submit`
        for done in [queue.submit(one, corner) for corner in corners]:
            done.result()
    return out


def run(x, controls, queue=None):
    """Noise and sharpening of a recipe with a `detail` block, on linear RGB after the curve."""
    block, denoise, legacy = controls["detail"], controls["denoise"], controls["sharpen"]
    if x.ndim != 3:
        raise ValueError("Imagem inválida")

    def work(piece):
        return _sharpen(_noise(piece, denoise, block), legacy, block)

    return _tiles(x, work, np.empty_like(x), queue)


def mask(x, controls):
    """Plane 0..1 of where the sharpening acts, measured on the picture it receives."""
    block, denoise = controls.get("detail") or {}, controls["denoise"]
    params = block.get("sharpen")
    out = np.ones(x.shape[:2], np.float32)
    if params is None or params["mask"] <= 0:
        return out

    def work(piece):
        return _mask_plane(np.sqrt(_luminance(_noise(piece, denoise, block))), params["mask"])

    return _tiles(x, work, out)
