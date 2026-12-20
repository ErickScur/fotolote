"""Per-photo adaptation to a group reference (F21); pure numpy, no I/O.

The subject light level (a weighted median of log luminance, every pixel counted) and colour of
a small linear thumbnail are measured once for the reference (already adjusted) and, for every other photo, the Exposure that brings the subject
to the same level is solved, with limits and highlight protection. Temperature follows half
of the measured colour gap. Everything starts from the photo's own thumbnail and the
reference values, never from the photo's current controls, so repeating never accumulates.
"""

import copy
import math

import numpy as np

from . import tone

EV_LIMIT = 1.5  # largest Exposure change relative to the reference Exposure
TEMP_LIMIT = 0.30  # largest Temperature change relative to the reference Temperature
TEMP_SHARE = 0.5  # share of the measured colour gap that Temperature closes
LEVEL_TOLERANCE = 0.25  # EV; a photo further than this from the target level is flagged
STRONG_CAST = 0.6  # log2 chroma distance above which the reference light counts as stage light
CLIP_SAFE = tone.CLIP_SOFT  # clipped share of the frame tolerated after raising the Exposure
LUMA_FLOOR = 0.005  # luminance floor of the measure; every pixel counts, none is dropped
SIGMA_SHARE = 0.22  # width of the central weight, as a share of each dimension
CLIP_STEP = 0.1  # Exposure reduction step of the highlight protection
SOLVE_ITERATIONS = 4
SOLVE_ACCURACY = 0.02  # EV; stop iterating once this close to the target
SIGNATURE_QUANTILES = (0.1, 0.5, 0.9)  # centre quantiles compared with the reference
SCENE_DIFF_SOFT = 0.5  # EV; the correction starts to fade above this scene mismatch
SCENE_DIFF_LIMIT = 0.75  # EV; above this the scene is not comparable: flag and attenuate
SCENE_ATTENUATION = 0.5  # share of the correction kept when the scene is not comparable
STRONG_CAST_MIN_SHARE = 1e-4  # smallest channel mean used in colour ratios


def _plain(controls):
    """Controls without the spatial filters, which do not change levels but cost time."""
    return {**controls, "denoise": 0.0, "sharpen": 0.0}


def _valid_boxes(boxes):
    result = []
    for box in boxes or ():
        if type(box) is not dict:
            continue
        try:
            x, y, w, h = (float(box[key]) for key in ("x", "y", "w", "h"))
        except (KeyError, TypeError, ValueError):
            continue
        if not all(math.isfinite(v) for v in (x, y, w, h)) or w <= 0 or h <= 0:
            continue
        x, y = tone.clamp(x, 0.0, 1.0), tone.clamp(y, 0.0, 1.0)
        w, h = tone.clamp(w, 0.0, 1.0 - x), tone.clamp(h, 0.0, 1.0 - y)
        if w > 0 and h > 0:
            result.append((w * h, x, y, w, h))
    return result


def subject_weights(shape, boxes=None):
    """Per-pixel subject weight and which measure it is: "rosto" (largest box) or "centro"."""
    height, width = int(shape[0]), int(shape[1])
    valid = _valid_boxes(boxes)
    if valid:
        _, x, y, w, h = max(valid)
        x0, y0 = min(int(x * width), width - 1), min(int(y * height), height - 1)
        x1 = max(x0 + 1, min(math.ceil((x + w) * width), width))
        y1 = max(y0 + 1, min(math.ceil((y + h) * height), height))
        weights = np.zeros((height, width), np.float32)
        weights[y0:y1, x0:x1] = 1.0
        return weights, "rosto"
    yy = (np.arange(height, dtype=np.float32) + 0.5) / height - 0.5
    xx = (np.arange(width, dtype=np.float32) + 0.5) / width - 0.5
    gauss_y = np.exp(-0.5 * (yy / SIGMA_SHARE) ** 2)
    gauss_x = np.exp(-0.5 * (xx / SIGMA_SHARE) ** 2)
    return np.outer(gauss_y, gauss_x).astype(np.float32), "centro"


def _log_luminance(linear):
    lum = np.asarray(linear, dtype=np.float32) @ tone.LUMA
    return np.log2(np.maximum(lum, LUMA_FLOOR))


def _weighted_quantiles(values, weights, quantiles):
    """Weighted quantiles with linear interpolation between pixel centres."""
    flat, w = values.ravel(), np.asarray(weights, np.float64).ravel()
    keep = w > 0
    if not keep.any():
        return [float(math.log2(LUMA_FLOOR))] * len(quantiles)
    flat, w = flat[keep], w[keep]
    order = np.argsort(flat, kind="stable")
    flat, w = flat[order], w[order]
    cum = np.cumsum(w)
    positions = (cum - 0.5 * w) / cum[-1]
    return [float(v) for v in np.interp(quantiles, positions, flat)]


weighted_quantiles = _weighted_quantiles  # public name, reused by the first automatic edit (F22)


def subject_level(linear, weights):
    """Weighted median of log2 luminance (EV): continuous, no pixel is excluded."""
    values = _log_luminance(linear)
    return _weighted_quantiles(values, np.asarray(weights, np.float32), (0.5,))[0]


def _channel_means(linear, weights):
    clipped = linear.max(axis=-1) >= tone.CLIP_LEVEL
    kept = weights * ~clipped
    if float(kept.sum()) < 0.05 * max(float(weights.sum()), 1e-9):
        kept = weights
    total = max(float(kept.sum()), 1e-9)
    return [
        max(float((kept * linear[..., c]).sum() / total), STRONG_CAST_MIN_SHARE) for c in range(3)
    ]


def subject_color(linear, weights):
    """log2(R/B) of the weighted subject colour."""
    r, _, b = _channel_means(np.asarray(linear, np.float32), np.asarray(weights, np.float32))
    return float(math.log2(r / b))


def is_strong_cast(linear, weights):
    """True when the subject's light is strongly coloured (stage light), measured unadjusted."""
    r, g, b = _channel_means(np.asarray(linear, np.float32), np.asarray(weights, np.float32))
    return bool(math.hypot(math.log2(r / g), math.log2(b / g)) >= STRONG_CAST)


def scene_signature(thumb):
    """Weighted centre quantiles (10%, 50%, 90%) of the unadjusted thumbnail, log2 luminance."""
    thumb = np.asarray(thumb, dtype=np.float32)
    centre, _ = subject_weights(thumb.shape)
    return _weighted_quantiles(_log_luminance(thumb), centre, SIGNATURE_QUANTILES)


def scene_mismatch(signature, reference_signature):
    """Largest disagreement (EV) between how the photo and the reference differ per quantile."""
    if not signature or not reference_signature:
        return 0.0
    black = math.log2(LUMA_FLOOR) + 1e-6
    middle = len(SIGNATURE_QUANTILES) // 2
    gaps = [
        a - b
        for i, (a, b) in enumerate(zip(signature, reference_signature, strict=True))
        # an outer quantile at the floor in both says nothing; the median (the measure) always counts
        if i == middle or a > black or b > black
    ]
    if len(gaps) < 2:
        return 0.0
    return float(max(gaps) - min(gaps))


def solve_exposure(thumb, controls_ref_like, target_level, weights, *, ev_ref):
    """Exposure that brings the subject to `target_level`, within limits and protecting highlights."""
    low = max(ev_ref - EV_LIMIT, -tone.MANUAL_EV_LIMIT)
    high = min(ev_ref + EV_LIMIT, tone.MANUAL_EV_LIMIT)
    base = _plain(controls_ref_like)

    def render(ev):
        return tone.apply(thumb, {**base, "exposure_ev": ev})

    def level_at(ev):
        return subject_level(render(ev), weights)

    ev = tone.clamp(ev_ref, low, high)
    wanted = ev_ref
    best_ev, best_err = ev, abs(level_at(ev) - target_level)
    for _ in range(SOLVE_ITERATIONS):
        if best_err <= SOLVE_ACCURACY:
            break
        wanted = ev + (target_level - level_at(ev))
        ev = tone.clamp(wanted, low, high)
        err = abs(level_at(ev) - target_level)
        if err < best_err:
            best_ev, best_err = ev, err
    ev = best_ev
    cut = wanted < low - SOLVE_ACCURACY or wanted > high + SOLVE_ACCURACY

    reference_clip = tone.clipped(render(ev_ref))
    protected = False
    frac = tone.clipped(render(ev))
    while frac > CLIP_SAFE and frac > reference_clip and ev > low + 1e-9:
        ev = max(round(ev - CLIP_STEP, 4), low)
        protected = True
        frac = tone.clipped(render(ev))
    error = abs(level_at(ev) - target_level)
    motivo = None
    if protected and error > LEVEL_TOLERANCE:
        motivo = "realces"
    elif cut and error > LEVEL_TOLERANCE:
        motivo = "limite"
    return {"ev": float(ev), "no_limite": motivo is not None, "motivo": motivo}


def solve_temperature(
    thumb, controls, target_color, weights, *, temp_ref, reference_bw, reference_cast
):
    """Temperature that closes TEMP_SHARE of the colour gap, or the reference one if it must not move."""
    if reference_bw or reference_cast:
        return float(temp_ref)
    gains = np.asarray(controls["wb"]["gains"], np.float32)
    own = subject_color(np.asarray(thumb, np.float32) * gains, weights)
    gap = float(target_color) - own
    # tone.apply scales R by 2**(TEMP_EV*t) and B by 2**(-TEMP_EV*t): log2(R/B) moves 2*TEMP_EV*t
    step = TEMP_SHARE * gap / (2 * tone.TEMP_EV)
    step = tone.clamp(step, -TEMP_LIMIT, TEMP_LIMIT)
    return float(tone.clamp(temp_ref + step, -1.0, 1.0))


def measure_reference(thumb_ref, controls_ref, boxes=None):
    """Measure the adjusted reference once: subject level and colour, B&W, cast, Exposure, Temp."""
    controls = tone.normalize_controls(controls_ref)
    thumb = np.asarray(thumb_ref, dtype=np.float32)
    weights, medida = subject_weights(thumb.shape, boxes)
    gains = np.asarray(controls["wb"]["gains"], np.float32)
    return {
        "level": subject_level(tone.apply(thumb, _plain(controls)), weights),
        "color": subject_color(thumb * gains, weights),
        "bw": bool(controls["bw"]),
        "cast": is_strong_cast(thumb, weights),
        "ev": controls["exposure_ev"],
        "temperature": controls["temperature"],
        "medida": medida,
        "signature": scene_signature(thumb) if medida == "centro" else None,
    }


def adapt(thumb, reference, controls, boxes=None):
    """Reference controls with Exposure and Temperature adapted to this photo's thumbnail."""
    controls = tone.normalize_controls(controls)
    thumb = np.asarray(thumb, dtype=np.float32)
    weights, medida = subject_weights(thumb.shape, boxes)
    solved = solve_exposure(thumb, controls, reference["level"], weights, ev_ref=reference["ev"])
    temperature = solve_temperature(
        thumb,
        controls,
        reference["color"],
        weights,
        temp_ref=reference["temperature"],
        reference_bw=reference["bw"],
        reference_cast=reference["cast"],
    )
    ev = solved["ev"]
    flagged = bool(solved["no_limite"])
    if medida == "centro" and reference.get("signature"):
        mismatch = scene_mismatch(scene_signature(thumb), reference["signature"])
        fade = tone.clamp((mismatch - SCENE_DIFF_SOFT) / (SCENE_DIFF_LIMIT - SCENE_DIFF_SOFT), 0, 1)
        keep = 1.0 - (1.0 - SCENE_ATTENUATION) * fade
        ev = reference["ev"] + keep * (ev - reference["ev"])
        flagged = flagged or mismatch > SCENE_DIFF_LIMIT
    result = copy.deepcopy(controls)
    result.pop("geometry", None)
    result["exposure_ev"] = ev
    result["temperature"] = temperature
    result = tone.normalize_controls(result)
    return {
        "controls": result,
        "medida": medida,
        "no_limite": flagged,
        "exposicao": result["exposure_ev"],
    }
