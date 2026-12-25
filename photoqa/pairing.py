"""F40: match a final to its original and measure the difference.

Pure numpy and Pillow on top of `photoqa.engine`; nothing is written. The record is JSON only,
and anything that identifies a shot (capture time, picture hash) stays under "privado".
Geometry is only accepted when the match is clear: when in doubt the pair is incomparable.
"""

# F40-BEGIN
import datetime
import io
import math

import numpy as np
from PIL import Image

from photoqa import engine
from photoqa.adapter import PendingPair, adapt_reference
from photoqa.core import MAX_PIXELS

METHOD_VERSION = "photoqa-pairing-v2"
AXES = (
    "exposicao",
    "sombras",
    "realces",
    "contraste",
    "calor",
    "matiz",
    "saturacao",
    "estouro",
    "ruido",
    "borda",
    "recorte",
)
COMPARISONS = ("final_vs_base", "auto_vs_base", "final_vs_auto")
COLOUR_AXES = ("calor", "matiz", "saturacao")
SHAPE_AXES = ("contraste", "sombras", "realces")
FAMILIES = {"NIKON D7000": "D7000", "NIKON D750": "D750"}

WORK = 512  # long side of the measurement thumbnails
ALIGN = 384  # long side of the refinement
COARSE = 160  # long side of the crop search
MIN_TEMPLATE = 32
SAME_ASPECT = 0.01
IDENTITY_CORR = 0.85  # accepted without a search
MIN_CORR = 0.45
PEAK_MARGIN = 0.06  # over the best candidate that shows a clearly different box
DISTANT_IOU = 0.8
MIN_SCALE = 0.35  # smallest kept width, as a share of the largest possible
SCALE_STEP = 1.02
TILES = 4
TILE_SHIFT = 4
TILE_CORR = 0.3
TILE_SHARE = 0.75  # textured tiles that must agree with no more than one pixel of shift
TEXTURE_STD = 0.08  # EV of local deviation from which a pixel counts as textured
TEXTURE_SHARE = 0.08
STRUCTURE_RADIUS = 4
STRUCTURE_FLOOR = 0.12  # EV; keeps the noise of flat areas from counting as structure

CLIP = 0.98
BLACK = 0.002
MIN_VALID = 0.05
BLOCK = 16
LOCAL_EV = 0.5
LOCAL_LIMIT = 0.4
LOCAL_SHAPE_LIMIT = 0.15  # above this share the shape of the tone is not trustworthy
CURVE_BINS = 16
BW_CHROMA = 2.5  # p95 chroma below which a picture has no colour
COLOUR_CHROMA = 6.0  # p95 chroma from which the original has colour
SAT_CHROMA = 3.0
QUANT_LIMIT = 12.0  # mean luma quantization step above which detail is not measured
DETAIL_BLOCK = 16
DETAIL_FLOOR = 0.01  # EV
FLAT_SHARE = 0.15
EDGE_QUANTILE = 0.98

EQUIVALENT_SIZE = 96
EQUIVALENT_RANGE = {
    "exposure_ev": 3.0,
    "shadows": 1.0,
    "highlights": 1.0,
    "whites": 1.0,
    "blacks": 1.0,
    "temperature": 1.0,
}
EQUIVALENT_STEPS = (0.25, 0.05)
EQUIVALENT_PASSES = 2
EQUIVALENT_TOLERANCE = 1.1
COLOUR_WEIGHT = 0.02  # EV per delta E of colour


def _r(value):
    if value is None:
        return None
    value = float(value)
    return round(value, 4) + 0.0 if math.isfinite(value) else None


def _axis(value=None, motive=None):
    value = _r(value)
    return {"valor": value, "motivo": motive if value is None else None}


# ---------------------------------------------------------------- arrays


def _resize(plane, size, box=None, method=Image.BOX):
    """Resample a float plane or RGB array to (width, height) from a fractional pixel box."""
    if plane.ndim == 3:
        return np.stack(
            [_resize(plane[..., c], size, box, method) for c in range(plane.shape[2])], axis=-1
        )
    image = Image.fromarray(np.ascontiguousarray(plane, np.float32), "F")
    return np.asarray(image.resize(size, method, box=box), np.float32)


def _log(lum, floor=2**-10):
    return np.log2(np.maximum(lum, floor))


def _box_sum(plane, radius):
    size = 2 * radius + 1
    padded = np.pad(plane.astype(np.float64), radius, mode="reflect")
    total = np.zeros((padded.shape[0] + 1, padded.shape[1] + 1))
    total[1:, 1:] = padded.cumsum(0).cumsum(1)
    return total[size:, size:] - total[:-size, size:] - total[size:, :-size] + total[:-size, :-size]


def _local(lum):
    """(log luminance minus its local mean, local deviation)."""
    value = _log(lum).astype(np.float64)
    area = (2 * STRUCTURE_RADIUS + 1) ** 2
    mean = _box_sum(value, STRUCTURE_RADIUS) / area
    var = _box_sum(value**2, STRUCTURE_RADIUS) / area - mean**2
    return value - mean, np.sqrt(np.maximum(var, 0))


def _structure(lum):
    """Tone-insensitive map: local mean removed, local deviation normalized."""
    soft = (lum + np.roll(lum, 1, 0) + np.roll(lum, 1, 1) + np.roll(lum, (1, 1), (0, 1))) / 4
    soft[0], soft[:, 0] = lum[0], lum[:, 0]
    detail, deviation = _local(soft)
    return np.clip(detail / np.sqrt(deviation**2 + STRUCTURE_FLOOR**2), -3, 3).astype(np.float32)


def _corr(a, b):
    a, b = a - a.mean(), b - b.mean()
    scale = math.sqrt(float((a * a).sum()) * float((b * b).sum()))
    return float((a * b).sum()) / scale if scale > 1e-9 else 0.0


def _match(image, template):
    """Normalized correlation of the template at every position inside the image."""
    height, width = image.shape
    h, w = template.shape
    zero = (template - template.mean()).astype(np.float64)
    shape = [1 << math.ceil(math.log2(n)) for n in (height, width)]
    spectrum = np.fft.rfft2(image, shape) * np.conj(np.fft.rfft2(zero, shape))
    top = np.fft.irfft2(spectrum, shape)[: height - h + 1, : width - w + 1]
    sums = []
    for plane in (image.astype(np.float64), image.astype(np.float64) ** 2):
        total = np.zeros((height + 1, width + 1))
        total[1:, 1:] = plane.cumsum(0).cumsum(1)
        sums.append(total[h:, w:] - total[:-h, w:] - total[h:, :-w] + total[:-h, :-w])
    energy = np.maximum(sums[1] - sums[0] ** 2 / (h * w), 0)
    scale = np.sqrt(energy * float((zero**2).sum()))
    return np.where(scale > 1e-6, top / np.maximum(scale, 1e-6), 0.0).astype(np.float32)


# ---------------------------------------------------------------- geometry


def _fit_size(size, long_side):
    scale = long_side / max(size)
    return max(1, round(size[0] * scale)), max(1, round(size[1] * scale))


def _template(final_lum, width, aspect_scale):
    """The final resampled to `width` pixels of the reference, at an exact scale."""
    h, w = final_lum.shape
    scale = width * aspect_scale / w
    tw, th = int(w * scale + 1e-6), int(h * scale + 1e-6)
    if min(tw, th) < MIN_TEMPLATE // 2:
        return None
    box = (0, 0, min(tw / scale, w), min(th / scale, h))
    return _resize(final_lum, (tw, th), box, Image.BILINEAR)


def _iou(x, y, w, h, other):
    ox, oy, ow, oh = other
    iw = np.clip(np.minimum(x + w, ox + ow) - np.maximum(x, ox), 0, None)
    ih = np.clip(np.minimum(y + h, oy + oh) - np.maximum(y, oy), 0, None)
    inter = iw * ih
    return inter / (w * h + ow * oh - inter)


def _search(before_lum, final_lum, kmax):
    """Best width share and position of the final inside the original, with its peak margin."""
    size = _fit_size(before_lum.shape[::-1], COARSE)
    reference = _structure(_resize(before_lum, size, method=Image.BILINEAR))
    rw, rh = size
    found = []
    k = kmax
    while k >= kmax * MIN_SCALE:
        template = _template(final_lum, rw, k)
        if template is not None and min(template.shape) >= MIN_TEMPLATE // 2:
            template = template[:rh, :rw]
            box = (template.shape[1] / rw, template.shape[0] / rh)
            found.append((k, box, _match(reference, _structure(template))))
        k /= SCALE_STEP
    if not found:
        return None
    best = max(found, key=lambda item: float(item[2].max()))
    py, px = np.unravel_index(int(best[2].argmax()), best[2].shape)
    chosen = (px / rw, py / rh, *best[1])
    second = 0.0
    for _, (bw, bh), scores in found:
        yy, xx = np.mgrid[0 : scores.shape[0], 0 : scores.shape[1]]
        distant = _iou(xx / rw, yy / rh, bw, bh, chosen) < DISTANT_IOU
        if distant.any():
            second = max(second, float(scores[distant].max()))
    return {"k": best[0], "x": chosen[0], "y": chosen[1], "margin": float(best[2].max()) - second}


def _refine(reference, final_lum, found, kmax):
    """Re-run the search around the coarse answer on the refinement grid."""
    rh, rw = reference.shape
    cx, cy = found["x"] * rw, found["y"] * rh
    reach = math.ceil(max(rw, rh) / COARSE * 2) + 4
    best = None
    for step in range(-10, 11):
        k = min(found["k"] * (1 + step * 0.0025), kmax)
        template = _template(final_lum, rw, k)
        if template is None:
            continue
        template = template[:rh, :rw]
        th, tw = template.shape
        x0 = min(max(int(cx) - reach, 0), rw - tw)
        y0 = min(max(int(cy) - reach, 0), rh - th)
        region = reference[y0 : min(y0 + th + 2 * reach, rh), x0 : min(x0 + tw + 2 * reach, rw)]
        structure = _structure(template)
        scores = _match(region, structure)
        py, px = np.unravel_index(int(scores.argmax()), scores.shape)
        score = float(scores[py, px])
        if best is None or score > best[0]:
            best = (score, x0 + px, y0 + py, structure)
    return best


def _tiles_agree(reference, template, x, y):
    """Every textured part of the match must sit where the whole does."""
    th, tw = template.shape
    pad = TILE_SHIFT
    padded = np.pad(reference, pad, mode="constant")
    total = agree = 0
    for i in range(TILES):
        for j in range(TILES):
            ys = slice(i * th // TILES, (i + 1) * th // TILES)
            xs = slice(j * tw // TILES, (j + 1) * tw // TILES)
            tile = template[ys, xs]
            if float(tile.std()) < 0.3:
                continue
            h, w = tile.shape
            top, left = y + ys.start, x + xs.start
            window = padded[top : top + h + 2 * pad, left : left + w + 2 * pad]
            if window.shape != (h + 2 * pad, w + 2 * pad):
                continue
            scores = _match(window, tile)
            py, px = np.unravel_index(int(scores.argmax()), scores.shape)
            total += 1
            agree += bool(
                abs(int(py) - pad) <= 1
                and abs(int(px) - pad) <= 1
                and float(scores[py, px]) >= TILE_CORR
            )
    return total >= 3 and agree / total >= TILE_SHARE


def _incomparable(motive, corr=None):
    return {"estado": "incomparavel", "motivo": motive, "correlacao": _r(corr), "caixa": None}


def align(before_lum, final_lum, before_size, final_size):
    """Geometry of the final inside the original; sizes are the upright full pixel sizes."""
    _, deviation = _local(_resize(final_lum, _fit_size(final_size, ALIGN), method=Image.BILINEAR))
    if float((deviation > TEXTURE_STD).mean()) < TEXTURE_SHARE:
        return _incomparable("textura_insuficiente")
    ratio = (final_size[0] / final_size[1]) / (before_size[0] / before_size[1])
    size = _fit_size(before_size, ALIGN)
    reference = _structure(_resize(before_lum, size, method=Image.BILINEAR))
    identical = {"estado": "identica", "motivo": None, "caixa": [0.0, 0.0, 1.0, 1.0]}
    if abs(ratio - 1) <= SAME_ASPECT:
        template = _structure(_resize(final_lum, size, method=Image.BILINEAR))
        corr = _corr(reference, template)
        if corr >= IDENTITY_CORR and _tiles_agree(reference, template, 0, 0):
            return {**identical, "correlacao": _r(corr)}
    kmax = min(1.0, ratio)
    found = _search(before_lum, final_lum, kmax)
    if found is None:
        return _incomparable("geometria_nao_validada")
    best = _refine(reference, final_lum, found, kmax)
    if best is None:
        return _incomparable("geometria_nao_validada")
    score, x, y, template = best
    if (
        score < MIN_CORR
        or found["margin"] < PEAK_MARGIN
        or not _tiles_agree(reference, template, x, y)
    ):
        return _incomparable("geometria_nao_validada", score)
    rw, rh = size
    box = [x / rw, y / rh, (x + template.shape[1]) / rw, (y + template.shape[0]) / rh]
    if (
        abs(ratio - 1) <= SAME_ASPECT
        and max(box[0], box[1]) <= 0.005
        and min(box[2], box[3]) >= 0.99
    ):
        return {**identical, "correlacao": _r(score)}
    return {
        "estado": "recorte",
        "motivo": None,
        "correlacao": _r(score),
        "caixa": [_r(min(max(v, 0.0), 1.0)) for v in box],
    }


# ---------------------------------------------------------------- colour and tone


def _lab(linear):
    matrix = np.array(
        [
            [0.4124, 0.3576, 0.1805],
            [0.2126, 0.7152, 0.0722],
            [0.0193, 0.1192, 0.9505],
        ],
        np.float32,
    )
    xyz = linear @ matrix.T / np.array([0.95047, 1.0, 1.08883], np.float32)
    f = np.where(xyz > 0.008856, np.cbrt(np.maximum(xyz, 0)), 7.787 * xyz + 16 / 116)
    fx, fy, fz = f[..., 0], f[..., 1], f[..., 2]
    return np.stack([116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)], axis=-1)


def _chroma(lab):
    return np.hypot(lab[..., 1], lab[..., 2])


def _black_and_white(base, final):
    return bool(
        np.percentile(_chroma(_lab(final)), 95) < BW_CHROMA
        and np.percentile(_chroma(_lab(base)), 95) >= COLOUR_CHROMA
    )


def _usable(a, b):
    ok = (a.max(axis=-1) < CLIP) & (b.max(axis=-1) < CLIP)
    return ok & (a @ engine.LUMA >= BLACK) & (b @ engine.LUMA >= BLACK)


def _curve(x, delta):
    """Median change per brightness band of the original: the photo's global tone curve."""
    edges = np.quantile(x, np.linspace(0, 1, CURVE_BINS + 1))
    index = np.clip(np.searchsorted(edges, x, side="right") - 1, 0, CURVE_BINS - 1)
    centres, medians = [], []
    for band in range(CURVE_BINS):
        inside = index == band
        if inside.sum() >= 20:
            centres.append(float(np.median(x[inside])))
            medians.append(float(np.median(delta[inside])))
    if not centres:
        return np.array([0.0]), np.array([float(np.median(delta))])
    return np.array(centres), np.array(medians)


def _block_size(shape):
    return max(4, round(BLOCK * max(shape) / WORK))


def _local_edits(base, final, valid):
    """(mask of blocks that leave the global curve, their share, the curve)."""
    x = _log(base @ engine.LUMA)
    delta = _log(final @ engine.LUMA) - x
    height, width = x.shape
    block = _block_size(x.shape)
    rows, cols = math.ceil(height / block), math.ceil(width / block)
    cells = [
        (slice(r * block, (r + 1) * block), slice(c * block, (c + 1) * block))
        for r in range(rows)
        for c in range(cols)
    ]
    local = np.zeros(x.shape, bool)
    centres, medians = _curve(x[valid], delta[valid])
    for _ in range(4):  # the curve is refitted without the blocks already set apart
        residual = delta - np.interp(x, centres, medians)
        local = np.zeros(x.shape, bool)
        for cell in cells:
            inside = valid[cell]
            if inside.sum() >= 8 and abs(float(np.median(residual[cell][inside]))) > LOCAL_EV:
                local[cell] = True
        kept = valid & ~local
        if kept.sum() < 50:
            break
        centres, medians = _curve(x[kept], delta[kept])
    share = float((local & valid).sum()) / max(int(valid.sum()), 1)
    return local, share, (centres, medians)


def _measure_tone(first, second, mask, weights):
    """Every tone and colour axis of `second` against `first` on the same grid."""
    a_lum, b_lum = first @ engine.LUMA, second @ engine.LUMA
    a, b = _log(a_lum[mask]), _log(b_lum[mask])
    delta = b - a
    exposure = engine.weighted_quantiles(delta, weights[mask], (0.5,))[0]
    low, high = np.quantile(a, (0.25, 0.75))
    # Colour is read at the first picture's luminance: a change of exposure alone moves a*, b*
    # and chroma in Lab, and must not be reported as warmth or saturation.
    levelled = second[mask] * (a_lum[mask] / b_lum[mask])[:, None]
    lab_a, lab_b = _lab(first[mask]), _lab(levelled)
    chroma_a, chroma_b = _chroma(lab_a), _chroma(lab_b)
    coloured = chroma_a > SAT_CHROMA
    saturation = None
    if coloured.mean() >= 0.01:
        # Weighted by the original chroma: faint pixels of a darkened picture gain chroma
        # from 8-bit rounding alone and would otherwise decide the median.
        ratio = np.log2(np.maximum(chroma_b[coloured], 0.1) / chroma_a[coloured])
        saturation = engine.weighted_quantiles(ratio, chroma_a[coloured], (0.5,))[0]
    channels = [
        float((second[..., c] >= CLIP).mean() - (first[..., c] >= CLIP).mean()) for c in range(3)
    ]
    spread_a = np.subtract(*np.quantile(a, (0.9, 0.1)))
    spread_b = np.subtract(*np.quantile(b, (0.9, 0.1)))
    values = {
        "exposicao": exposure,
        "sombras": float(np.median(delta[a <= low])) - exposure,
        "realces": float(np.median(delta[a >= high])) - exposure,
        "contraste": float(spread_b - spread_a),
        "calor": float(np.median(lab_b[..., 2] - lab_a[..., 2])),
        "matiz": float(np.median(lab_b[..., 1] - lab_a[..., 1])),
        "saturacao": saturation,
        "estouro": max(channels),
    }
    return values, [_r(v) for v in channels]


def _lab_distance(picture, final, mask):
    """Median delta E 76 to the final, lightness included; None without enough common area."""
    if mask.sum() < 50:
        return None
    return float(np.median(np.linalg.norm(_lab(final[mask]) - _lab(picture[mask]), axis=-1)))


def _percentiles(pictures, weights):
    logs = {name: _log(linear @ engine.LUMA) for name, linear in pictures.items()}
    quantiles = (0.1, 0.5, 0.9)
    return {
        "assunto": {
            name: [_r(v) for v in engine.weighted_quantiles(value, weights, quantiles)]
            for name, value in logs.items()
        },
        "quadro": {
            name: [_r(v) for v in np.quantile(value, quantiles)] for name, value in logs.items()
        },
    }


# ---------------------------------------------------------------- detail


def _compressed(blob):
    with Image.open(io.BytesIO(blob)) as image:
        table = getattr(image, "quantization", {}).get(0)
    return table is not None and sum(table) / len(table) > QUANT_LIMIT


def _detail(before_image, after_image, curve):
    """(noise, edge contrast) ratios in log2 at full size, or (None, None) without support."""
    centres, medians = curve
    if len(centres) > 1:  # local slope of the global curve: compensates tone, not noise
        mid = (centres[1:] + centres[:-1]) / 2
        step = np.maximum(np.diff(centres), 0.25)
        slopes = np.clip(1 + np.diff(medians) / step, 0.5, 2.0)
    else:
        mid, slopes = np.array([0.0]), np.array([1.0])
    a_pixels, b_pixels = np.asarray(before_image), np.asarray(after_image)
    height = a_pixels.shape[0]
    strip = DETAIL_BLOCK * 32
    tops = range(0, height, 2 * strip if height > 4 * strip else strip)  # big: every other strip

    def log_strip(pixels, top):
        linear = engine.linearize8(pixels[top : top + strip])
        return _log(linear @ engine.LUMA)

    def binned(value):
        """2x2 means: halves the noise before an edge is chosen or measured."""
        rows, cols = value.shape[0] // 2, value.shape[1] // 2
        return value[: rows * 2, : cols * 2].reshape(rows, 2, cols, 2).mean(axis=(1, 3))

    def gradient(value):
        return np.hypot(np.diff(value, axis=1)[:-1], np.diff(value, axis=0)[:, :-1])

    samples = [gradient(binned(log_strip(a_pixels, top)))[::3, ::3].ravel() for top in tops]
    threshold = float(np.quantile(np.concatenate(samples), EDGE_QUANTILE))
    noise_a, noise_b, levels, edge_a, edge_b = [], [], [], 0.0, 0.0
    for top in tops:
        a, b = log_strip(a_pixels, top), log_strip(b_pixels, top)
        small = binned(a)
        ga, gb = gradient(small), gradient(binned(b))
        strong = (ga > max(threshold, 0.05)) & (small[:-1, :-1] > math.log2(0.01))
        if strong.any():
            slope = np.interp(small[:-1, :-1][strong], mid, slopes)
            edge_a += float(ga[strong].sum())
            edge_b += float((gb[strong] / slope).sum())
        rows, cols = a.shape[0] // DETAIL_BLOCK, a.shape[1] // DETAIL_BLOCK
        if not rows or not cols:
            continue
        for value, store in ((a, noise_a), (b, noise_b)):
            blocks = value[: rows * DETAIL_BLOCK, : cols * DETAIL_BLOCK].reshape(
                rows, DETAIL_BLOCK, cols, DETAIL_BLOCK
            )
            across = np.abs(np.diff(blocks, axis=3))
            down = np.abs(np.diff(blocks, axis=1))
            pair = np.concatenate(
                [
                    across.transpose(0, 2, 1, 3).reshape(rows, cols, -1),
                    down.transpose(0, 2, 1, 3).reshape(rows, cols, -1),
                ],
                axis=-1,
            )
            store.append(pair.mean(axis=-1).ravel() * 0.886)  # mean |diff| to sigma
        blocks = a[: rows * DETAIL_BLOCK, : cols * DETAIL_BLOCK].reshape(
            rows, DETAIL_BLOCK, cols, DETAIL_BLOCK
        )
        levels.append(blocks.mean(axis=(1, 3)).ravel())
    noise = edge = None
    if levels:
        na, nb, level = (np.concatenate(v) for v in (noise_a, noise_b, levels))
        after = level + np.interp(level, centres, medians)  # where the block lands in the final
        low, high = math.log2(0.03), math.log2(0.7)
        usable = (level > low) & (level < high) & (after > low) & (after < high)
        if usable.sum() >= 20:
            flat = usable & (na <= np.quantile(na[usable], FLAT_SHARE))
            slope = np.interp(level[flat], mid, slopes)
            noise = float(
                np.median(
                    np.log2(np.hypot(nb[flat] / slope, DETAIL_FLOOR))
                    - np.log2(np.hypot(na[flat], DETAIL_FLOOR))
                )
            )
    if edge_a > 0 and edge_b > 0:
        edge = math.log2(edge_b / edge_a)
    return noise, edge


# ---------------------------------------------------------------- equivalent


def _objective(small, target_log, target_lab, mask, controls):
    out = engine.apply(small, controls)[mask]
    error = np.abs(_log(out @ engine.LUMA) - target_log)
    lab = _lab(out)
    colour = np.hypot(lab[:, 1] - target_lab[:, 1], lab[:, 2] - target_lab[:, 2])
    cost = np.minimum(error, 1.5).mean() + COLOUR_WEIGHT * np.minimum(colour, 30).mean()
    return float(cost), float(np.median(error))


def _equivalent(base, final, mask, black_and_white):
    """Fotolote controls that bring the original closest to the final, one at a time."""
    size = _fit_size(base.shape[1::-1], EQUIVALENT_SIZE)
    small, target = _resize(base, size), _resize(final, size)
    keep = _resize(mask.astype(np.float32), size) > 0.99
    if keep.sum() < 50:
        return None
    target_log, target_lab = _log(target[keep] @ engine.LUMA), _lab(target[keep])
    controls = {**engine.neutral_controls(), "bw": black_and_white}
    names = [n for n in EQUIVALENT_RANGE if not (black_and_white and n == "temperature")]

    seen = {}

    def cost(name, value):
        trial = {**controls, name: value}
        key = tuple(trial[n] for n in names)
        if key not in seen:
            seen[key] = _objective(small, target_log, target_lab, keep, trial)[0]
        return seen[key]

    def grid(name, centre, reach, step):
        limit = EQUIVALENT_RANGE[name]
        low, high = max(centre - reach, -limit), min(centre + reach, limit)
        count = round((high - low) / step) + 1
        return [round(float(v), 4) for v in np.linspace(low, high, max(count, 1))]

    coarse, fine = EQUIVALENT_STEPS
    for turn in range(EQUIVALENT_PASSES):
        for name in names:
            best = controls[name]
            if turn == 0:  # later passes only polish around the value already found
                tried = grid(name, 0.0, EQUIVALENT_RANGE[name], coarse) + [best]
                best = min(tried, key=lambda v: (cost(name, v), abs(v)))
            tried = grid(name, best, coarse, fine) + [best]
            controls[name] = min(tried, key=lambda v: (cost(name, v), abs(v)))
    found = {}
    for name in names:
        value = controls[name]
        floor = cost(name, value)
        allowed = floor * EQUIVALENT_TOLERANCE + 1e-4
        ends = []
        for direction in (-1, 1):
            end = value
            for i in range(1, 41):
                other = round(value + direction * i * EQUIVALENT_STEPS[1], 4)
                if abs(other) > EQUIVALENT_RANGE[name] or cost(name, other) > allowed:
                    break
                end = other
            ends.append(end)
        found[name] = {
            "valor": _r(value),
            "faixa": [_r(ends[0]), _r(ends[1])],
            "no_limite": bool(abs(value) >= EQUIVALENT_RANGE[name] - 1e-6),
        }
    residue = _objective(small, target_log, target_lab, keep, controls)[1]
    return {"controles": found, "residuo_ev": _r(residue)}


# ---------------------------------------------------------------- the pair


def _camera_fields(blob):
    """Allowed camera family and capture time; no other EXIF value leaves this function."""
    with Image.open(io.BytesIO(blob)) as image:
        exif = image.getexif()
        model = str(exif.get(272, "")).strip("\0 ").upper()
        sub = exif.get_ifd(34665)
        when, fraction = sub.get(36867), str(sub.get(37521, "")).strip("\0 ")
    family = FAMILIES.get(model, "outra") if model else "desconhecida"
    captured = None
    try:
        stamp = datetime.datetime.strptime(str(when).strip("\0 "), "%Y:%m:%d %H:%M:%S")
        captured = stamp.replace(tzinfo=datetime.UTC).timestamp()
        if fraction.isdigit():
            captured += int(fraction) / 10 ** len(fraction)
    except ValueError:
        pass
    return family, _r(captured)


def _iso_band(iso):
    if not iso or iso <= 0:
        return "desconhecida"
    for limit, name in ((400, "ate_400"), (1600, "401_1600"), (6400, "1601_6400")):
        if iso <= limit:
            return name
    return "acima_6400"


def _entry(measured, family):
    iso = measured.get("iso")
    iso = int(iso) if iso and iso > 0 else None
    subject = measured.get("subject")
    return {
        "familia_camera": family,
        "iso": iso,
        "faixa_iso": _iso_band(iso),
        "escuro": _r(measured["dark"]),
        "contraluz": _r(measured["backlight"]),
        "assunto": _r(subject),
        "assunto_parcela": _r(measured["subject_share"]),
        "estouro": _r(measured["clip"]),
        "dominante": [_r(v) for v in measured["chroma"]],
        "contraste": _r(math.log2((measured["q90"] + 2**-10) / (measured["q10"] + 2**-10))),
    }


def _picture_hash(linear):
    grey = np.sqrt(np.clip(linear @ engine.LUMA, 0, 1))
    small = _resize(grey, (17, 16))
    bits = (small[:, 1:] > small[:, :-1]).ravel()
    return np.packbits(bits).tobytes().hex()


def _empty_comparisons(motive):
    return {name: {axis: _axis(motive=motive) for axis in AXES} for name in COMPARISONS}


def measure_pair(before_blob, before_fmt, after_blob, *, max_pixels=MAX_PIXELS):
    """Measure one original and its delivered final; raises PendingPair or QAError."""
    before_image = after_image = None
    try:
        before_image, _ = adapt_reference(before_blob, before_fmt, max_pixels=max_pixels)
        after_image, _ = adapt_reference(after_blob, "JPEG", max_pixels=max_pixels)
        return _measure(before_blob, before_fmt, after_blob, before_image, after_image)
    finally:
        for image in (before_image, after_image):
            if image is not None:
                image.close()


def _measure(before_blob, before_fmt, after_blob, before_image, after_image):
    base = engine.base_thumbnail(before_blob, before_fmt, WORK)
    automatic = engine.automatic(before_blob, before_fmt)
    family, captured = _camera_fields(before_blob)
    final = engine.reduce_image(after_image, 2 * WORK)
    black_and_white = _black_and_white(base, final)
    geometry = align(base @ engine.LUMA, final @ engine.LUMA, before_image.size, after_image.size)
    record = {
        "metodo": METHOD_VERSION,
        "base": "nef_neutro" if before_fmt == "NEF" else "jpeg_camera",
        "pb": black_and_white,
        "geometria": geometry,
        "entrada": _entry(automatic["medidas"], family),
        "privado": {"captura": captured, "dhash": _picture_hash(base)},
        "comparacoes": None,
        "canais": None,
        "percentis": None,
        "distancia_lab": None,
        "fracao_valida": None,
        "fracao_local": None,
        "controles_auto": automatic["controles"],
        "equivalente": None,
    }

    def refuse(motive):
        record["geometria"] = _incomparable(motive, geometry["correlacao"])
        record["comparacoes"] = _empty_comparisons(motive)
        return record

    if geometry["estado"] == "incomparavel":
        record["comparacoes"] = _empty_comparisons(geometry["motivo"])
        return record

    x0, y0, x1, y1 = geometry["caixa"]
    height, width = base.shape[:2]
    box = (x0 * width, y0 * height, x1 * width, y1 * height)
    grid = _fit_size(after_image.size, min(WORK, round(max(box[2] - box[0], box[3] - box[1]))))
    controls = engine.thumbnail_controls(automatic["controles"])
    pictures = {
        "base": _resize(base, grid, box),
        "auto": _resize(engine.apply(base, controls), grid, box),
        "final": _resize(final, grid),
    }
    pairs = {
        "final_vs_base": ("base", "final"),
        "auto_vs_base": ("base", "auto"),
        "final_vs_auto": ("auto", "final"),
    }
    usable = _usable(pictures["base"], pictures["final"])
    record["fracao_valida"] = _r(usable.mean())
    if usable.mean() < MIN_VALID:
        return refuse("area_valida_insuficiente")
    local, share, curve = _local_edits(pictures["base"], pictures["final"], usable)
    record["fracao_local"] = _r(share)
    if share > LOCAL_LIMIT:
        return refuse("edicao_local_extensa")
    extensive = share > LOCAL_SHAPE_LIMIT
    if extensive:  # one block more: the edge of a retouch leaks into the tone
        local = _box_sum(local, _block_size(local.shape)) > 0
    masks = {name: _usable(pictures[a], pictures[b]) & ~local for name, (a, b) in pairs.items()}
    record["fracao_valida"] = _r(masks["final_vs_base"].mean())
    if min(mask.mean() for mask in masks.values()) < MIN_VALID:
        return refuse("area_valida_insuficiente")

    weights = engine.subject_weights(usable.shape)
    area = 1.0 if geometry["estado"] == "identica" else (x1 - x0) * (y1 - y0)
    comparisons, channels = {}, {}
    for name, (a, b) in pairs.items():
        values, channels[name] = _measure_tone(pictures[a], pictures[b], masks[name], weights)
        axes = {axis: _axis(value, "sem_cor") for axis, value in values.items()}
        axes["ruido"] = _axis(motive="nao_medido")
        axes["borda"] = _axis(motive="nao_medido")
        axes["recorte"] = _axis(1.0 if name == "auto_vs_base" else area)
        if black_and_white and name != "auto_vs_base":
            for axis in COLOUR_AXES:
                axes[axis] = _axis(motive="pb")
        if extensive and name != "auto_vs_base":
            for axis in SHAPE_AXES:
                axes[axis] = _axis(motive="edicao_local")
        comparisons[name] = {axis: axes[axis] for axis in AXES}

    detail = comparisons["final_vs_base"]
    if geometry["estado"] != "identica" or before_image.size != after_image.size:
        motive = "escala"
    elif _compressed(after_blob) or (before_fmt == "JPEG" and _compressed(before_blob)):
        motive = "compressao"
    else:
        motive = None
    if motive:
        detail["ruido"], detail["borda"] = _axis(motive=motive), _axis(motive=motive)
    else:
        noise, edge = _detail(before_image, after_image, curve)
        detail["ruido"] = _axis(noise, "textura_insuficiente")
        detail["borda"] = _axis(edge, "textura_insuficiente")

    record["comparacoes"] = comparisons
    record["canais"] = {"estouro": channels}
    record["percentis"] = _percentiles(pictures, weights)
    shared = masks["final_vs_base"] & masks["final_vs_auto"]  # comparable distances
    distances = {
        side: _r(_lab_distance(pictures[side], pictures["final"], shared))
        for side in ("base", "auto")
    }
    record["distancia_lab"] = None if None in distances.values() else distances
    record["equivalente"] = _equivalent(
        pictures["base"], pictures["final"], masks["final_vs_base"], black_and_white
    )
    return record


# F40-END


# F41-BEGIN
def picture_hash(blob, fmt):
    """256-bit difference hash of the original, as hexadecimal; used to spot near duplicates."""
    return _picture_hash(engine.base_thumbnail(blob, fmt, WORK))


def camera_family(blob):
    try:
        return _camera_fields(blob)[0]
    except (OSError, ValueError, SyntaxError, TypeError, KeyError):
        return "desconhecida"


def prepare_pair(before_blob, before_fmt, after_blob, *, max_pixels=MAX_PIXELS):
    """Read and align one pair, before any recipe. Raises PendingPair when not comparable.

    `base` is the whole original, `box` the part of it the final shows, `original` that part on
    the common `grid` and `target` the final on the same grid.
    """
    before_image, _ = adapt_reference(before_blob, before_fmt, max_pixels=max_pixels)
    after_image, _ = adapt_reference(after_blob, "JPEG", max_pixels=max_pixels)
    with before_image, after_image:
        base = engine.base_thumbnail(before_blob, before_fmt, WORK)
        final = engine.reduce_image(after_image, 2 * WORK)
        black_and_white = _black_and_white(base, final)
        geometry = align(
            base @ engine.LUMA, final @ engine.LUMA, before_image.size, after_image.size
        )
        if geometry["estado"] == "incomparavel":
            raise PendingPair(geometry["motivo"])
        x0, y0, x1, y1 = geometry["caixa"]
        height, width = base.shape[:2]
        box = (x0 * width, y0 * height, x1 * width, y1 * height)
        longest = max(box[2] - box[0], box[3] - box[1])
        grid = _fit_size(after_image.size, min(WORK, round(longest)))
        target = _resize(final, grid)
    return {
        "base": base,
        "box": box,
        "grid": grid,
        "original": _resize(base, grid, box),
        "target": target,
        "pb": black_and_white,
        "geometria": geometry,
    }


def local_mask(original, target):
    """(usable area, blocks set apart as local edits); raises PendingPair when unfit."""
    usable = _usable(original, target)
    if usable.mean() < MIN_VALID:
        raise PendingPair("area_valida_insuficiente")
    local, share, _ = _local_edits(original, target, usable)
    if share > LOCAL_LIMIT:
        raise PendingPair("edicao_local_extensa")
    if share > LOCAL_SHAPE_LIMIT:  # as in measure_pair: the edge of a retouch leaks
        local = _box_sum(local, _block_size(local.shape)) > 0
    return usable, local


def control_distances(before_blob, before_fmt, after_blob, controls, *, max_pixels=MAX_PIXELS):
    """Median delta E 76 to the final for each recipe applied to the original.

    Same alignment, usable area and local-edit mask as `measure_pair`; detail controls are off
    because they cannot be judged on thumbnails. Raises PendingPair when not comparable.
    """
    pair = prepare_pair(before_blob, before_fmt, after_blob, max_pixels=max_pixels)
    base, box, grid, target = (pair[name] for name in ("base", "box", "grid", "target"))
    black_and_white = pair["pb"]
    usable, local = local_mask(pair["original"], target)
    shared = usable & ~local
    pictures = {}
    for name, values in controls.items():
        recipe = {**engine.thumbnail_controls(values), "bw": values["bw"] or black_and_white}
        pictures[name] = _resize(engine.apply(base, recipe), grid, box)
        shared = shared & _usable(pictures[name], target)
    # One common area, so the distances of the recipes are comparable with each other.
    if shared.mean() < MIN_VALID:
        raise PendingPair("area_valida_insuficiente")
    result = {
        name: _r(_lab_distance(picture, target, shared)) for name, picture in pictures.items()
    }
    if None in result.values():
        raise PendingPair("area_valida_insuficiente")
    return result


# F41-END
