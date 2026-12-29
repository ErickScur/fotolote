"""F83: the recipe for the screen only, sooner and at most one level away from the exact one.

`render(base, controls)` gives what `develop.encode(tone.apply(base, controls))` gives, within
1 level in 255. The curve comes from a table, the filters from OpenCV and the picture goes in
horizontal strips on threads of its own. Export, first edit, learning and photoqa stay exact.
OpenCV's own thread setting is never touched: it is of the whole process (face detector).
"""

import math
import os
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np
from PIL import Image

from . import detail, develop, tone

DARK = 0.02  # luminance under which sharpening magnifies the last bits of a colour
SMALL_PIXELS = 1_500_000  # up to here 4 strips pay off; above it, 6
_POOL = ThreadPoolExecutor(max_workers=max(1, min(6, os.cpu_count() or 1)))
_LUMA = tone.LUMA.reshape(1, 3)
# the curve is read by the bits of the luminance: 4096 steps in each doubling of the light
_SHIFT = 11
_TOP = 16.0  # above it the curve is flat
_FIRST = int(np.float32(2.0**-20).view(np.int32)) >> _SHIFT
_LAST = int(np.float32(_TOP).view(np.int32)) >> _SHIFT


def _blur(plane, sigma):
    """`tone.blur`, the same taps and mirrored borders."""
    radius = math.ceil(3 * sigma)
    taps = np.exp(-0.5 * (np.arange(-radius, radius + 1) / sigma) ** 2)
    taps = (taps / taps.sum()).astype(np.float32)
    return cv2.sepFilter2D(plane, cv2.CV_32F, taps, taps, borderType=cv2.BORDER_REFLECT_101)


def _box(plane, radius):
    """`detail._box`."""
    size = 2 * radius + 1
    return cv2.boxFilter(plane, cv2.CV_32F, (size, size), borderType=cv2.BORDER_REFLECT_101)


_FILTERS = detail.Filters(_box, _blur)


def _curve_table(controls):
    """Output luminance over input luminance, and the flat value of the top."""
    codes = (np.arange(_FIRST, _LAST + 1, dtype=np.int32) << _SHIFT) + (1 << (_SHIFT - 1))
    y = codes.view(np.float32)
    ratio = tone.curve(
        y,
        controls["shadows"],
        controls["highlights"],
        whites=float(controls.get("whites", 0.0)),
        blacks=float(controls.get("blacks", 0.0)),
    )
    contrast = float(controls.get("contrast", 0.0))
    if contrast != 0.0:  # as in tone._toned
        p = np.clip(ratio, 0, 1) ** np.float32(1 / 2.2)
        p = p + np.float32(tone.CONTRAST_K * contrast) * p * (1 - p) * (2 * p - 1)
        ratio = np.where(ratio < 1, np.clip(p, 0, 1) ** np.float32(2.2), ratio)
    return (ratio / y).astype(np.float32), float(ratio[-1])


def _gains(controls):
    """White balance, temperature, tint and Exposure in one multiplication."""
    gains = np.array(controls["wb"]["gains"], np.float32)
    temperature = float(controls.get("temperature", 0.0))
    if temperature != 0.0:
        side = 2 ** (tone.TEMP_EV * temperature)
        gains *= np.array([side, 1.0, 1 / side], np.float32)
    tint = float(controls.get("tint", 0.0))
    if tint != 0.0:
        side = 2 ** (tone.TINT_EV * tint)
        shift = np.array([side, 2 ** (-tone.TINT_EV * tint), side], np.float32)
        gains *= shift / np.float32(shift @ tone.LUMA)
    gains *= np.float32(2 ** controls["exposure_ev"])
    return (float(gains[0]), float(gains[1]), float(gains[2]), 0.0)


def _luma(x):
    return cv2.transform(x, _LUMA).reshape(x.shape[:2])


def _gray(plane):
    return cv2.merge((plane, plane, plane))


def _times(x, plane):
    """`tone.scale`, in place."""
    return cv2.multiply(x, _gray(plane), dst=x)


def _doubtful(x):
    """Dark points with a channel below zero, or None: colour spread over (almost) black.

    Sharpening divides by their luminance, which may be little more than rounding: the last bit
    of the calculation decides them. Those are redone by the exact one.
    """
    if x.reshape(-1).min() >= 0:
        return None
    r, g, b = cv2.split(x)
    points = (np.minimum(np.minimum(r, g), b) < 0) & (_luma(x) < DARK)
    return points if points.any() else None


def _exact(piece, controls):
    """`tone.apply` up to vibrance, on this thread alone (`detail.run` has a queue of its own)."""
    block, denoise = controls.get("detail") or {}, controls["denoise"]
    x = detail._noise(tone._toned(piece, controls), denoise, block)
    return detail._sharpen(x, controls["sharpen"], block)


def _recipe(piece, controls, gains, table):
    """`tone.apply` up to vibrance on one strip, and the points it cannot be trusted on."""
    ratio, high = table
    x = cv2.multiply(piece, gains)
    y = _luma(x)
    index = y.view(np.int32) >> _SHIFT
    np.subtract(index, _FIRST, out=index)
    factor = ratio.take(index, mode="clip")
    if y.max() >= _TOP:
        np.copyto(factor, high / np.maximum(y, 1e-6), where=y >= _TOP)
    if y.min() < 1e-6:  # tone._toned divides by no less than this: the factor falls to zero
        np.copyto(factor, factor * (y * np.float32(1e6)), where=y < 1e-6)
    x = _times(x, factor)

    denoise, sharpen = controls["denoise"], controls["sharpen"]
    block = controls.get("detail")
    doubt = None
    if block:
        x = detail._noise(x, denoise, block, _FILTERS)
        family = block.get("sharpen")
        if (family["amount"] if family else sharpen) > 0:
            doubt = _doubtful(x)
        x = detail._sharpen(x, sharpen, block, _FILTERS)
    else:
        if denoise > 0:
            y = _luma(x)
            chroma = cv2.subtract(x, _gray(y))
            smooth = _blur(chroma, 1.5)
            chroma = cv2.addWeighted(chroma, 1 - denoise, smooth, denoise, 0.0, dst=chroma)
            y = cv2.addWeighted(y, 1 - 0.3 * denoise, _blur(y, 0.8), 0.3 * denoise, 0.0)
            x = cv2.add(chroma, _gray(y), dst=chroma)
        if sharpen > 0:
            doubt = _doubtful(x)
            y = _luma(x)
            delta = cv2.subtract(y, _blur(y, 1.0))
            np.clip(delta, -0.05, 0.05, out=delta)
            delta *= np.float32(sharpen)
            delta += y
            np.maximum(y, 1e-6, out=y)
            x = _times(x, cv2.divide(delta, y, dst=delta))
    return x, doubt


def _finish(x, controls):
    """Vibrance, black and white and the limits; `x` may be changed."""
    vibrance = float(controls.get("vibrance", 0.0))
    if vibrance != 0.0 and not controls.get("bw", False):
        r, g, b = cv2.split(x)
        high = cv2.max(cv2.max(r, g), b)
        low = cv2.min(cv2.min(r, g), b)
        low = cv2.subtract(high, low, dst=low)
        np.maximum(high, 1e-6, out=high)
        saturation = cv2.divide(low, high, dst=low)
        np.clip(saturation, 0, 1, out=saturation)
        keep = cv2.addWeighted(saturation, -vibrance, saturation, 0.0, 1.0 + vibrance)
        grey = _gray(_luma(x))
        x = cv2.subtract(x, grey, dst=x)
        x = _times(x, keep.reshape(x.shape[:2]))
        x = cv2.add(x, grey, dst=x)
    if controls.get("bw", False):
        x = _gray(_luma(x))
    np.clip(x, 0, 1, out=x)
    return x


def _to_srgb(linear, out):
    """`develop.encode` through OpenCV's power: at most one level away, far sooner."""
    flat = linear.reshape(linear.shape[0], -1)
    power = cv2.pow(flat, 1 / 2.4)
    done = cv2.addWeighted(power, 1.055 * 255, power, 0.0, -0.055 * 255, dtype=cv2.CV_8U)
    low = flat <= 0.0031308
    done[low] = np.rint(flat[low] * (12.92 * 255))
    out[...] = done.reshape(out.shape)


def _margin(controls):
    """Rows a strip must borrow from its neighbours: the reach of the filters in use."""
    if controls.get("detail"):
        return max(detail.reach(), tone.DETAIL_MARGIN)
    noise = detail.AUTO_NOISE_REACH if controls["denoise"] > 0 else 0
    return noise + (detail.AUTO_SHARPEN_REACH if controls["sharpen"] > 0 else 0)


def _redo(piece, controls, points, first, margin, out):
    """Write the exact value on `points` (row 0 is row `first` of `piece`), and only there."""
    rows = np.flatnonzero(points.any(axis=1))
    columns = np.flatnonzero(points.any(axis=0))
    top, bottom = first + rows[0], first + rows[-1] + 1
    left, right = columns[0], columns[-1] + 1
    up, west = max(top - margin, 0), max(left - margin, 0)
    around = np.ascontiguousarray(piece[up : bottom + margin, west : right + margin])
    done = _finish(_exact(around, controls), controls)
    done = done[top - up : bottom - up, left - west : right - west]
    exact = np.empty(done.shape, np.uint8)
    develop._encode_band(done, exact)
    where = points[rows[0] : rows[-1] + 1, left:right]
    out[rows[0] : rows[-1] + 1, left:right][where] = exact[where]


def _strips(rows, count):
    """Top row and height of each strip; a short picture is not cut."""
    step = max(-(-rows // count), 4 * tone.DETAIL_MARGIN)
    return [(top, step) for top in range(0, rows, step)]


def render(base, controls, workers=None):
    """The picture of the screen: `base` is linear RGB, already turned and cropped.

    The input is not modified. `workers` is how many strips run side by side.
    """
    base = np.asarray(base, dtype=np.float32)
    rows, columns = base.shape[:2]
    if workers is None:
        workers = 4 if rows * columns <= SMALL_PIXELS else 6
    workers = max(1, min(workers, os.cpu_count() or 1))
    gains, table, margin = _gains(controls), _curve_table(controls), _margin(controls)
    out = np.empty(base.shape, np.uint8)

    def one(strip):
        top, step = strip
        up = max(top - margin, 0)
        piece = np.ascontiguousarray(base[up : top + step + margin])
        x, doubt = _recipe(piece, controls, gains, table)
        core = slice(top - up, top - up + step)
        _to_srgb(_finish(x, controls)[core], out[top : top + step])
        if doubt is not None and doubt[core].any():
            _redo(piece, controls, doubt[core], top - up, margin, out[top : top + step])

    strips = _strips(rows, workers)
    if workers == 1 or len(strips) == 1:
        for strip in strips:
            one(strip)
    else:
        for _ in _POOL.map(one, strips):
            pass
    return Image.fromarray(out, "RGB")
