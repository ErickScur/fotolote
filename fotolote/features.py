"""Read-only measurements of a small linear thumbnail; no pixels leave this module."""

import math
import threading
from contextlib import contextmanager

import numpy as np
import rawpy
from PIL import Image, ImageOps

from . import autoadjust, tone
from .color import convert, nef_params

LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
SUBJECT_DARK = 0.01  # below this a pixel is the black of a stage, never the subject
SUBJECT_MIN_SHARE = 0.01  # central weight the subject needs to be measured on its own
SUBJECT_BRIGHT_SHARE = 0.5  # central weight of bright pixels from which they may be the subject
SUBJECT_EDGE_RATIO = 0.5  # ...when the edges of the frame hold less than this share of it


def decode(srgb):
    return np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4)


# E1-IMAGEM-BEGIN
# `decode` of every 8-bit value: a table lookup gives the very same numbers, far faster
LINEAR_8BIT = decode(np.arange(256, dtype=np.float32) / 255).astype(np.float32)
_LINEAR_TABLE = LINEAR_8BIT.tolist()  # the same table for Pillow (8-bit band -> float band)


def linearize8(pixels):
    """`decode(pixels / 255)` of 8-bit pixels, as float32, by table lookup."""
    return LINEAR_8BIT[np.asarray(pixels, dtype=np.uint8)]


def draft_box(size, target):
    """Box for `Image.draft` with the long side at `target` and the photo's own shape.

    A square box stops the JPEG decoder at the scale the short side allows; with the real
    proportions both sides stay at or above the target while far fewer pixels are decoded.
    """
    width, height = size
    longest = max(width, height, 1)
    return (
        max(1, math.ceil(target * width / longest)),
        max(1, math.ceil(target * height / longest)),
    )


def _step(shape, size):
    return math.ceil(max(shape[:2]) / size)


def shrink(pixels, size):
    """Mean of whole step x step blocks (the incomplete edge is dropped), long side <= size."""
    step = _step(pixels.shape, size)
    if step < 2:
        return pixels
    if not np.issubdtype(pixels.dtype, np.floating):
        pixels = pixels.astype(np.float64)
    h, w = (n // step * step for n in pixels.shape[:2])
    pixels = pixels[:h, :w]
    rows = pixels[0::step].copy()  # sums of contiguous slices: no strided reductions
    for i in range(1, step):
        rows += pixels[i::step]
    rows = rows.reshape(h // step, w // step, step, *pixels.shape[2:])
    out = rows[:, :, 0].copy()
    for j in range(1, step):
        out += rows[:, :, j]
    return out * out.dtype.type(1 / (step * step))


def linear_reduced(image, size):
    """`shrink(linearize8(image), size)` of an 8-bit RGB picture, made by Pillow band by band.

    Same numbers up to float rounding; the bands never exist in float at full size together
    and Pillow works without holding the interpreter, so several photos run side by side.
    """
    if image.mode != "RGB":
        image = image.convert("RGB")
    step = _step((image.height, image.width), size)
    if step >= 2:
        width, height = image.width // step * step, image.height // step * step
        if (width, height) != image.size:
            image = image.crop((0, 0, width, height))
    planes = []
    for band in image.split():
        plane = band.point(_LINEAR_TABLE, "F")
        planes.append(np.asarray(plane.reduce(step) if step >= 2 else plane, dtype=np.float32))
    return np.stack(planes, axis=-1)


# E1-IMAGEM-END


FACE_IMAGE_SIDE = 1024  # long side of the picture the faces are searched on


_COLLECTING = threading.local()


@contextmanager
def face_views():
    """While inside, each `linear_thumbnail` of this thread also appends, from the same reading,
    the upright 8-bit sRGB picture, long side at most `FACE_IMAGE_SIDE`, faces are searched on."""
    before, views = getattr(_COLLECTING, "views", None), []
    _COLLECTING.views = views
    try:
        yield views
    finally:
        _COLLECTING.views = before


def linear_thumbnail(path, kind, size=256):
    """Linear sRGB float32 (h, w, 3) in [0, 1] with the longest side at most `size`.

    `path` may also be a binary stream of the file already read into memory (one read per
    file when a folder is opened: the same bytes give the hash and the thumbnail).
    Inside `face_views` the picture to search faces on comes too; the thumbnail does not change.
    """
    views = getattr(_COLLECTING, "views", None)
    if kind == "nef":
        with rawpy.imread(path if hasattr(path, "read") else str(path)) as raw:
            rgb = raw.postprocess(**nef_params(half_size=True))
        full = rgb.astype(np.float32) / 65535
        if views is not None:
            views.append(_encode8(shrink(full, FACE_IMAGE_SIDE)))
        return shrink(full, size).astype(np.float32).clip(0, 1)
    with Image.open(path) as original:
        if original.format not in {"JPEG", "MPO"}:
            raise ValueError("Formato inesperado")
        original.seek(0)
        original.draft("RGB", draft_box(original.size, size * 4))  # E1-IMAGEM
        pixels, _ = convert(original, camera=True)
        pixels.info["exif"] = original.getexif().tobytes()
        pixels = ImageOps.exif_transpose(pixels)
    if views is not None:
        views.append(_view8(pixels))
    return linear_reduced(pixels, size)  # E1-IMAGEM: table + block mean, no float power


def _view8(image):
    image = image.convert("RGB")
    scale = FACE_IMAGE_SIDE / max(image.size)
    if scale < 1:
        size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
        image = image.resize(size, Image.Resampling.BILINEAR)
    return np.asarray(image)


def _encode8(linear):
    linear = np.clip(linear, 0.0, 1.0)
    srgb = np.where(linear <= 0.0031308, 12.92 * linear, 1.055 * linear ** (1 / 2.4) - 0.055)
    return np.rint(srgb * 255).astype(np.uint8)


def exposure(path):
    with Image.open(path) as image:
        exif = image.getexif()
        sub = exif.get_ifd(34665)

    def number(tag):
        value = sub.get(tag)
        value = value[0] if isinstance(value, tuple) and value else value
        try:
            result = None if value is None else float(value)
        except (TypeError, ValueError, ZeroDivisionError):
            return None
        return result if result is not None and math.isfinite(result) else None

    iso, flash, subsec = number(34855), sub.get(37385), sub.get(37521)
    return {
        "iso": None if iso is None else int(iso),
        "time": number(33434),
        "aperture": number(33437),
        "flash": None if flash is None else bool(int(flash) & 1),
        "subsec": None if subsec is None else str(subsec),
    }


def subject(thumb, boxes=None):
    """Light level of the subject on a linear thumbnail, without the background.

    The largest face box when there is one, else a central weighted measure that leaves out the
    black of a stage and the bright background. Bright pixels are the subject itself only when
    they fill the centre and not the edges of the frame.
    """
    thumb = np.asarray(thumb, dtype=np.float32)
    lum = thumb @ LUMA
    weights, kind = autoadjust.subject_weights(lum.shape, boxes)
    weights = weights.astype(np.float64)
    total = float(weights.sum())
    bright = lum >= tone.BACKGROUND_LUMA
    lit = lum >= SUBJECT_DARK
    backlight = float(bright.mean())
    if kind == "rosto":
        kept = weights
        backlight = float((bright & (weights == 0)).mean())
    else:
        centre = float((weights * bright).sum()) / total
        outside = 1.0 - weights / float(weights.max())
        edges = float((outside * bright).sum()) / max(float(outside.sum()), 1e-9)
        if centre >= SUBJECT_BRIGHT_SHARE and edges < SUBJECT_EDGE_RATIO * centre:
            kept, backlight = weights * lit, 0.0  # the bright area is the subject
        else:
            kept = weights * (lit & ~bright)
    share = float(kept.sum()) / total
    if share < SUBJECT_MIN_SHARE:  # nothing between black and bright: measure whatever is lit
        kept, backlight = weights * lit, 0.0
        if float(kept.sum()) / total < SUBJECT_MIN_SHARE:
            return {
                "subject": None,
                "subject_hi": None,
                "subject_share": round(share, 4),
                "backlight": 0.0,
                "subject_kind": kind,
            }
    middle, high = autoadjust.weighted_quantiles(np.log2(np.maximum(lum, 1e-4)), kept, (0.5, 0.9))
    return {
        "subject": round(2.0**middle, 4),
        "subject_hi": round(2.0**high, 4),
        "subject_share": round(share, 4),
        "backlight": round(backlight, 4),
        "subject_kind": kind,
    }


def frame_stats(thumb):
    """Every pixel measurement of a linear thumbnail; pure, the file is not touched."""
    thumb = np.asarray(thumb, dtype=np.float32)
    thumb = np.where(np.isfinite(thumb), thumb, np.float32(0.0))  # a broken pixel is black
    lum = thumb @ LUMA
    h, w = lum.shape
    centre = lum[h // 4 : h - h // 4, w // 4 : w - w // 4]
    q10, q50, q90, q99 = (float(v) for v in np.quantile(lum, [0.1, 0.5, 0.9, 0.99]))
    lit = lum[lum >= 0.01]
    lit50, lit90 = (float(v) for v in np.quantile(lit, [0.5, 0.9])) if lit.size else (q50, q90)
    mid = (lum >= 0.02) & (lum <= 0.8)
    r, g, b = (
        max(float(thumb[..., c][mid if mid.any() else slice(None)].mean()), 1e-4) for c in range(3)
    )
    return {
        "q10": round(q10, 4),
        "q50": round(q50, 4),
        "q90": round(q90, 4),
        "q99": round(q99, 4),
        "lit50": round(lit50, 4),
        "lit90": round(lit90, 4),
        "center": round(float(np.median(centre)), 4),
        "dark": round(float((lum < 0.01).mean()), 4),
        "clip": round(float((thumb >= 0.98).any(axis=2).mean()), 4),
        "chroma": [round(math.log2(r / g), 4), round(math.log2(b / g), 4)],
        **subject(thumb),
    }


def measure(path, kind, thumb=None):
    """Measurements of one photo; pass `thumb` to reuse a thumbnail that was already read."""
    if thumb is None:
        thumb = linear_thumbnail(path, kind)
    stats = frame_stats(thumb)
    info = exposure(path)
    iso, time, aperture = info["iso"], info["time"], info["aperture"]
    ev = None
    if iso and time and aperture and min(iso, time, aperture) > 0:
        ev = math.log2(max(stats["q50"], 1e-4) * aperture**2 / (time * iso / 100))
    return {**stats, "scene_ev": None if ev is None else round(ev, 4), **info}
