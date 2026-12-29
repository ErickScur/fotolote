"""Pure tone and colour proposal from frame measurements; no I/O, no image libraries."""

import copy
import math

import numpy as np

CLIP_SOFT = 0.005  # new clipping tolerated, as a share of the frame
# First automatic edit (F22). Calibrated against the 23 reference pairs: the direction and size
# of what the photographer does, never her finals as input.
SUBJECT_TARGET = 0.36  # linear level the subject is pulled towards
SUBJECT_SHARE = 0.5  # share of the distance to the target that Exposure covers (scene mood stays)
SUBJECT_BRIGHT = 0.5  # only a subject above this level is darkened
UNLIT = 0.001  # below this there is no measurable light
EV_MIN = -0.5
EV_MAX = 2.0
EV_MAX_HIGH_ISO = 1.25  # largest gain at ISO_HARD and above
ISO_SOFT = 1600  # the gain limit starts to fall here
ISO_HARD = 6400
UNCERTAIN_SHARE = 0.15  # subject share of the central weight below which the measure is unsure
UNCERTAIN_EV_MAX = 1.0  # moderate gain when the measure is unsure
BACKLIGHT_MIN = 0.05  # bright-background share of the frame where backlight handling starts
# Backlight values from 11 real sessions (L12): the same choice came out with any session left out.
BACKLIGHT_FULL = 0.4  # share at which it is fully on: Exposure follows the subject alone
BACKLIGHT_TARGET = 0.36  # level a fully backlit subject is pulled towards: that of any subject
STAGE_MIN = 0.5  # black share of the frame where a stage starts to be handled like backlight
STAGE_FULL = 0.7  # share at which Exposure follows the subject alone
STYLE_SHADOWS = 0.2  # shadows are opened a little on every lit scene
STYLE_HIGHLIGHTS = 0.2  # highlights are held a little on every lit scene
BACKLIGHT_SHADOWS = 0.0  # added with full backlight: her finals keep the usual depth
BACKLIGHT_HIGHLIGHTS = 0.3  # added with full backlight
HIGHLIGHT_SAFE = 0.8  # subject highlights pushed above this level raise Highlights
BACKGROUND_LUMA = 0.45  # luminance from which a pixel counts as bright background
BLOWN_LUMA = 0.7  # a clipped pixel this bright is white without detail, not saturated colour
WHITE_LUMA = 0.9  # a pixel this bright before any gain already counts as white
CHANNEL_CLIP = CLIP_SOFT  # new coloured (single-channel, not white) clipping tolerated
CHANNEL_GROWTH = 1.0  # or this share of the coloured clipping the frame already had
BACKGROUND_CLIP_SHARE = 0.25  # share of the bright background allowed to lose detail
GROUP_KEEP = 0.5  # share of a real light difference kept between photos of one group
GROUP_PULL_MAX = 1.0  # EV; smoothing never moves a photo further than this from its own proposal
FIXED_EV = 0.5
HEADROOM_BONUS = 0.5
CURVE_MAX = 0.6
CLIP_REVIEW = 0.02
LOW_KEY = 0.5
DENOISE_MAX = 0.5
SHARPEN_BASE = 0.3
GROUP_TOLERANCE = 0.2
FIT_STEP = 0.25
FIT_HIGHLIGHTS = 0.3
FIT_HIGHLIGHTS_MAX = 0.8  # Highlights may be raised this far before Exposure is cut
FIT_HIGHLIGHTS_STEP = 0.1
FIT_HIGHLIGHTS_MARGIN = 0.2  # held above the least that is enough: bright clothes keep detail
FIT_SHADOWS_STEP = 0.1
CLIP_LEVEL = 0.98
MANUAL_EV_LIMIT = 3.0
TEMP_EV = 0.35
# F56: Contraste, Matiz e Vibração; manual only, absent when zero
TINT_EV = 0.25  # positive is magenta
CONTRAST_K = 0.6  # below 1.0 the curve stays monotonic over the whole range
OPTIONAL = ("contrast", "tint", "vibrance")
WHITE_POINT_SIDE = 5  # pixels of the median around the clicked point
WHITE_POINT_DARK_LUMA = 0.01
WHITE_POINT_BLOWN = "Este ponto está estourado, sem cor para medir. Clique em outro branco."
WHITE_POINT_DARK = "Este ponto é escuro demais para medir a cor. Clique em algo mais claro."
WHITE_POINT_STRONG = (
    "Este ponto tem cor forte demais para servir de branco. Clique em algo branco ou cinza."
)
WHITE_POINT_BAD = "Clique em um ponto dentro da foto."
# F58: luz pelo rosto; starting points, not yet checked with real photos
FACE_SIDE_SHARE = 0.04  # side of the square measured, share of the longer side of the photo
FACE_TARGET = 0.30  # linear level a face is raised towards
FACE_RISE_MAX = 0.70  # EV above the automatic Exposure, never more
FACE_DARK_LUMA = 0.002  # below this there is only black
FACE_BLOWN = "Este ponto está estourado, sem luz para medir. Clique em outra parte do rosto."
FACE_DARK = "Este ponto está preto, sem nada para medir. Clique em outra parte do rosto."
REVIEW_UNLIT = "sem área iluminada mensurável"
REVIEW_EXTREME = "ganho extremo"
REVIEW_UNCERTAIN = "assunto pequeno, conferir a luz"
REVIEW_LOW_KEY = "cena escura, fundo preservado"
REVIEW_CLIPPED = "área estourada, revisar realces"
REVIEW_NO_ISO = "ISO ausente"
REVIEW_FIT = "ganho reduzido para proteger realces"
REVIEW_FIT_LIMIT = "realces no limite"
# reasons that mean the light could not be measured or protected well: the photo asks for a look
# (a gain above the ceiling alone does not: the proposal is still the best measured answer)
REVIEW_ATTENTION = (REVIEW_UNCERTAIN, REVIEW_FIT_LIMIT, REVIEW_UNLIT)


LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)

# DETALHE-BEGIN (F30): the optional `detail` block of a recipe; one entry per manual family
DETAIL_VERSION = 1
DETAIL_DEFAULTS = {
    "sharpen": {"amount": 0.3, "radius": 1.0, "detail": 0.25, "mask": 0.0},
    "luma": {"amount": 0.3, "detail": 0.5, "contrast": 0.0},
    "color": {"amount": 0.3, "detail": 0.5, "smooth": 0.5},
}
DETAIL_LIMITS = {
    "amount": (0.0, 1.0),
    "radius": (0.5, 3.0),
    "detail": (0.0, 1.0),
    "mask": (0.0, 1.0),
    "contrast": (0.0, 1.0),
    "smooth": (0.0, 1.0),
}
DETAIL_MARGIN = 30  # pixels; farthest reach of every filter together (detail.reach, tested)
BAD_DETAIL = "Ajuste de detalhe inválido"


def normalize_detail_family(family, raw):
    """One manual family, complete and inside its limits; the input is not modified."""
    defaults = DETAIL_DEFAULTS[family]
    if type(raw) is not dict or set(raw) - set(defaults):
        raise ValueError(BAD_DETAIL)
    out = {}
    for name, default in defaults.items():
        value = raw.get(name, default)
        if value is None:
            raise ValueError(BAD_DETAIL)
        out[name] = r4(clamp(_finite_number(value), *DETAIL_LIMITS[name]))
    return out


def check_detail(raw):
    """The block as a dict of the families it mentions (None means automatic), or ValueError."""
    if type(raw) is not dict or set(raw) - {"v", *DETAIL_DEFAULTS}:
        raise ValueError(BAD_DETAIL)
    version = raw.get("v", DETAIL_VERSION)
    if type(version) is not int or version != DETAIL_VERSION:
        raise ValueError(BAD_DETAIL)
    return {
        family: None if raw[family] is None else normalize_detail_family(family, raw[family])
        for family in DETAIL_DEFAULTS
        if family in raw
    }


def normalize_detail(raw):
    """The stored form of the block, or None when nothing is manual."""
    if raw is None:
        return None
    manual = {k: v for k, v in check_detail(raw).items() if v is not None}
    return {"v": DETAIL_VERSION, **manual} if manual else None


def without_detail(controls):
    """The controls for a reduced picture: manual detail is only real at full size."""
    return {key: value for key, value in controls.items() if key != "detail"}


def sharpen_mask(linear, controls):
    """Plane 0..1 of where the sharpening of this recipe acts, at the size given."""
    from . import detail

    return detail.mask(_toned(linear, controls), controls)


# DETALHE-END


def clamp(value, low, high):
    return min(max(value, low), high)


def r4(value):
    return round(float(value), 4) + 0.0


def neutral():
    return {
        "exposure_ev": 0.0,
        "shadows": 0.0,
        "highlights": 0.0,
        "wb": {"mode": "captura", "gains": [1.0, 1.0, 1.0]},
        "denoise": 0.0,
        "sharpen": 0.0,
    }


def fixed():
    return {**neutral(), "exposure_ev": FIXED_EV}


def _finite_number(value, default=0.0):
    if value is None:
        return float(default)
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise ValueError("Valor numérico inválido")
    return float(value)


def normalize_controls(controls):
    """Validate and clamp manual/review controls without mutating input."""
    if type(controls) is not dict:
        raise ValueError("Controles devem ser um dicionário")
    wb_in = controls.get("wb")
    if wb_in is None:
        wb = neutral()["wb"]
    else:
        if type(wb_in) is not dict:
            raise ValueError("Balanço de branco inválido")
        raw_gains = wb_in.get("gains", [1.0, 1.0, 1.0])
        if not isinstance(raw_gains, list | tuple) or len(raw_gains) != 3:
            raise ValueError("Ganhos de balanço de branco inválidos")
        gains = [r4(clamp(_finite_number(g, 1.0), 0.25, 4.0)) for g in raw_gains]
        mode = str(wb_in.get("mode") or "captura")[:32]
        wb = {"mode": mode, "gains": gains}
    result = {
        "exposure_ev": r4(
            clamp(
                _finite_number(controls.get("exposure_ev", 0.0)), -MANUAL_EV_LIMIT, MANUAL_EV_LIMIT
            )
        ),
        "shadows": r4(clamp(_finite_number(controls.get("shadows", 0.0)), -1.0, 1.0)),
        "highlights": r4(clamp(_finite_number(controls.get("highlights", 0.0)), -1.0, 1.0)),
        "whites": r4(clamp(_finite_number(controls.get("whites", 0.0)), -1.0, 1.0)),
        "blacks": r4(clamp(_finite_number(controls.get("blacks", 0.0)), -1.0, 1.0)),
        "temperature": r4(clamp(_finite_number(controls.get("temperature", 0.0)), -1.0, 1.0)),
        "bw": bool(controls.get("bw", False)),
        "wb": wb,
        "denoise": r4(clamp(_finite_number(controls.get("denoise", 0.0)), 0.0, DENOISE_MAX)),
        "sharpen": r4(clamp(_finite_number(controls.get("sharpen", 0.0)), 0.0, 1.0)),
    }
    from . import geometry  # local import keeps the tone module free of image-library cycles

    geo = geometry.normalize(controls.get("geometry"))
    if geo is not None:  # absent when neutral: old recipes keep their exact shape
        result["geometry"] = geo
    for key in OPTIONAL:  # F56: absent when zero, the same rule
        value = r4(clamp(_finite_number(controls.get(key, 0.0)), -1.0, 1.0))
        if value != 0.0:
            result[key] = value
    block = normalize_detail(controls.get("detail"))
    if block is not None:  # absent when all automatic: the same rule
        result["detail"] = block
    return result


def noise(iso, ev):
    """Denoise and sharpen from ISO and the applied gain."""
    if iso is None or not math.isfinite(iso) or iso <= 0:
        return 0.0, SHARPEN_BASE
    effective = iso * 2 ** max(ev, 0.0)
    denoise = r4(clamp(math.log2(effective / 800) / 3 * DENOISE_MAX, 0.0, DENOISE_MAX))
    return denoise, r4(SHARPEN_BASE * (1 - denoise))


def _positive(value):
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0
    )


def _subject(features):
    """Subject level, its highlights, share and backlight; old measurements fall back to the scene."""
    if "subject" in features:
        level = features["subject"]
        high = features.get("subject_hi") or level
        return level, high, features.get("subject_share", 1.0), features.get("backlight", 0.0)
    return features["lit50"], features["q99"], 1.0, 0.0


def ev_limit(features):
    """Largest automatic gain for this frame and whether the subject measure is unsure."""
    iso = features.get("iso")
    limit = EV_MAX
    if _positive(iso) and iso > ISO_SOFT:
        share = clamp(math.log2(iso / ISO_SOFT) / math.log2(ISO_HARD / ISO_SOFT), 0.0, 1.0)
        limit = EV_MAX + share * (EV_MAX_HIGH_ISO - EV_MAX)
    _, _, share, _ = _subject(features)
    unsure = features.get("subject_kind", "centro") == "centro" and share < UNCERTAIN_SHARE
    if not unsure:
        return limit, limit, False
    top, lit = min(limit, UNCERTAIN_EV_MAX), features.get("lit50")
    if _positive(lit):  # the measure may be a small dark thing: the lit scene must not wash out
        top = min(top, max(math.log2(SUBJECT_BRIGHT / lit), 0.0))
    return top, limit, True


def _backlight(features):
    """How far the backlight handling is on, 0 to 1; never with an unsure subject measure."""
    if ev_limit(features)[2]:
        return 0.0
    share = _subject(features)[3]
    return clamp((share - BACKLIGHT_MIN) / (BACKLIGHT_FULL - BACKLIGHT_MIN), 0.0, 1.0)


def _target(back):
    """Level the subject is pulled towards; backlight may have its own (today the same)."""
    return SUBJECT_TARGET + back * (BACKLIGHT_TARGET - SUBJECT_TARGET)


def propose(features):
    """Controls and review reasons from the frame's own measurements only.

    The subject decides, not the scene: Exposure covers part of the distance between the subject
    level and a bright target, all of it under backlight or on a black stage, and is never
    negative because of a bright background.
    Shadows open and highlights are held in the photographer's direction, on a black stage too:
    the curve multiplies, so black stays black. An unsure measure never turns the backlight
    handling on and keeps Shadows closed on a stage.
    """
    clip, dark, iso = features["clip"], features["dark"], features["iso"]
    level, high, _, _ = _subject(features)
    review = []
    unlit = level is None or level < UNLIT
    wanted = limited = ev = back = 0.0
    unsure = False
    if unlit:
        review.append(REVIEW_UNLIT)
    else:
        top, iso_top, unsure = ev_limit(features)
        if unsure:
            review.append(REVIEW_UNCERTAIN)
        back = _backlight(features)
        stage = clamp((dark - STAGE_MIN) / (STAGE_FULL - STAGE_MIN), 0.0, 1.0)
        share = SUBJECT_SHARE + (1 - SUBJECT_SHARE) * max(back, stage)
        wanted = share * math.log2(_target(back) / level)
        if wanted < 0:  # a bright scene is left alone; only a subject that is too bright comes down
            wanted = math.log2(SUBJECT_BRIGHT / level) if level > SUBJECT_BRIGHT else 0.0
        if wanted < EV_MIN or wanted > iso_top:
            review.append(REVIEW_EXTREME)
        limited = clamp(wanted, EV_MIN, top)
        headroom = max(math.log2(CLIP_LEVEL / max(high, 1e-4)), 0.0)
        ev = limited if limited <= 0 else min(limited, headroom + HEADROOM_BONUS)
    low_key = dark >= LOW_KEY
    if unlit:
        shadows = highlights = 0.0
    else:
        highlights = max(math.log2(max(high, 1e-4) * 2**ev / HIGHLIGHT_SAFE), 0.0)
        if not low_key:
            highlights = max(highlights, STYLE_HIGHLIGHTS + back * BACKLIGHT_HIGHLIGHTS)
        if clip > CLIP_SOFT:
            highlights = max(highlights, 0.2)
        highlights = clamp(highlights, 0.0, CURVE_MAX)
        if low_key:
            review.append(REVIEW_LOW_KEY)
        if ev < 0 or (low_key and unsure):
            shadows = 0.0
        else:
            style = STYLE_SHADOWS + back * BACKLIGHT_SHADOWS
            shadows = clamp(style + max(limited - ev, 0.0) / 2, 0.0, CURVE_MAX)
    if clip > CLIP_REVIEW:
        review.append(REVIEW_CLIPPED)
    if iso is None or not math.isfinite(iso) or iso <= 0:
        review.append(REVIEW_NO_ISO)
    denoise, sharpen = noise(iso, ev)
    controls = {
        **neutral(),
        "exposure_ev": r4(ev),
        "shadows": r4(shadows),
        "highlights": r4(highlights),
        "denoise": denoise,
        "sharpen": sharpen,
    }
    return {"controls": controls, "review": review}


def median(values):
    ordered = sorted(values)
    n = len(ordered)
    return (ordered[(n - 1) // 2] + ordered[n // 2]) / 2


def _capture(features):
    """log2 of the light the capture settings let in; None when a setting is missing."""
    iso, time, aperture = (features.get(key) for key in ("iso", "time", "aperture"))
    if not (_positive(iso) and _positive(time) and _positive(aperture)):
        return None
    return math.log2(time * iso / aperture**2)


def _smooth_exposure(result, proposals, members, features):
    """Even out Exposure inside a light group without erasing real light differences.

    A capture that let in more or less light than its neighbours is compensated only as far as
    the subject really came out brighter or darker for it: one scene shot at three exposures
    ends at one level, while a frame the camera compensated (auto ISO, a wider aperture in a
    darker corner) is left alone. What is left, a subject that is really brighter or darker
    under the same settings, keeps only GROUP_KEEP of its own response. Smoothing never takes
    a subject above the target nor a photo below zero, unless its own subject is too bright.
    """
    rows = []
    for path in members:
        measured = features.get(path)
        if type(measured) is not dict:
            continue
        capture, level = _capture(measured), _subject(measured)[0]
        if capture is None or level is None or level < UNLIT:
            continue
        rows.append((path, capture, math.log2(level), proposals[path]["controls"]["exposure_ev"]))
    if len(rows) < 2:
        return
    centre = median([capture for _, capture, _, _ in rows])
    middle = median([level for _, _, level, _ in rows])

    def compensated(capture, level):
        """The part of the capture offset that shows as a subject level difference."""
        offset = capture - centre
        sign = 1.0 if offset >= 0 else -1.0
        return sign * min(abs(offset), max(0.0, sign * (level - middle)))

    rows = [(*row, compensated(row[1], row[2])) for row in rows]
    base = median([own + SUBJECT_SHARE * comp for _, _, _, own, comp in rows])
    light = median([level - comp for _, _, level, _, comp in rows])
    for path, _, level, own, comp in rows:
        wanted = base - comp - GROUP_KEEP * SUBJECT_SHARE * (level - comp - light)
        to_target = math.log2(_target(_backlight(features[path]))) - level
        top = max(own, min(ev_limit(features[path])[0], to_target))
        if REVIEW_FIT in proposals[path]["review"]:
            top = own  # already brought down to protect highlights: never raised again
        floor = EV_MIN if level > math.log2(SUBJECT_BRIGHT) else min(own, 0.0)
        ev = clamp(wanted, own - GROUP_PULL_MAX, own + GROUP_PULL_MAX)
        ev = r4(clamp(ev, floor, top))
        if ev != own:
            controls = result[path]["controls"]
            controls["exposure_ev"] = ev
            controls["denoise"], controls["sharpen"] = noise(features[path].get("iso"), ev)


def resolve(proposals, exceptions=(), features=None):
    """Share shadows and highlights by the group median; the rest stays individual.

    With the members' measurements in `features`, Exposure is also smoothed inside the group.
    """
    result = copy.deepcopy(proposals)
    isolated = set(exceptions)
    members = [p for p in proposals if p not in isolated]
    for path in isolated & proposals.keys():
        result[path]["review"].append("quadro isolado do grupo")
    if len(members) < 2:
        return result
    shared = {
        key: r4(median([proposals[p]["controls"][key] for p in members]))
        for key in ("shadows", "highlights")
    }
    for path in members:
        controls, odd = result[path]["controls"], False
        for key, value in shared.items():
            if abs(controls[key] - value) <= GROUP_TOLERANCE:
                if key == "highlights" or REVIEW_FIT in proposals[path]["review"]:
                    # never undo what protects highlights: they only go up, shadows only down
                    pick = max if key == "highlights" else min
                    controls[key] = pick(controls[key], value)
                else:
                    controls[key] = value
            else:
                odd = True
        if odd:
            result[path]["review"].append("exceção do grupo")
    if features is not None:
        _smooth_exposure(result, proposals, members, features)
    return result


def curve(y, shadows, highlights, whites=0.0, blacks=0.0):
    """Soft shoulder for highlights, then a shadow lift; monotonic, 0 stays 0."""
    y = np.clip(np.asarray(y), 0, None)
    if highlights > 0:
        k = 1 - min(highlights, 1.0)
        y = np.where(y > k, k + (1 - k) * np.tanh((y - k) / (1 - k)), y)
    elif highlights < 0:
        y = y + (-highlights) * 0.35 * y**2 * np.maximum(1 - y, 0)
    y = np.clip(y, 0, 1)
    if shadows >= 0:
        y = y + 2 * shadows * y * (1 - y) ** 3
    else:
        y = y + 0.75 * shadows * y * (1 - y) ** 2
    if whites != 0.0:
        y = np.clip(y, 0, 1)
        y = y + 0.35 * whites * y**2 * (1 - 0.3 * y)
    if blacks != 0.0:
        y = np.clip(y, 0, 1)
        if blacks > 0:
            y = y + 1.40 * blacks * y * (1 - y) ** 4
        else:
            y = np.maximum(y + 0.50 * blacks * y * (1 - y) ** 3, 0)
    return y


def blur(plane, sigma):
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
        term = np.empty_like(out)  # E1-IMAGEM: one buffer, a view per tap, the very same sums
        window = [slice(None)] * out.ndim
        for i, tap in enumerate(taps):
            window[axis] = slice(i, i + size)
            np.multiply(tap, padded[tuple(window)], out=term)
            acc += term
        out = acc
    return out


def scale(x, factor):
    return x * factor[..., None]


def _toned(linear, controls):
    """White balance, temperature, tint, Exposure, curve and contrast: before the filters."""
    x = np.asarray(linear, dtype=np.float32) * np.asarray(controls["wb"]["gains"], np.float32)
    temperature = float(controls.get("temperature", 0.0))
    if temperature != 0.0:
        temp_gains = np.array(
            [2 ** (TEMP_EV * temperature), 1.0, 2 ** (-TEMP_EV * temperature)],
            dtype=np.float32,
        )
        x = x * temp_gains
    tint = float(controls.get("tint", 0.0))
    if tint != 0.0:  # F56: green down and red and blue up, the light of grey kept
        side = 2 ** (TINT_EV * tint)
        gains = np.array([side, 2 ** (-TINT_EV * tint), side], dtype=np.float32)
        x = x * (gains / np.float32(gains @ LUMA))
    x = x * np.float32(2 ** controls["exposure_ev"])
    y = x @ LUMA
    whites = float(controls.get("whites", 0.0))
    blacks = float(controls.get("blacks", 0.0))
    ratio = curve(
        np.maximum(y, 0),
        controls["shadows"],
        controls["highlights"],
        whites=whites,
        blacks=blacks,
    )
    contrast = float(controls.get("contrast", 0.0))
    if contrast != 0.0:  # F56: an S on the perceived level; ends and middle stay
        p = np.clip(ratio, 0, 1) ** np.float32(1 / 2.2)
        p = p + np.float32(CONTRAST_K * contrast) * p * (1 - p) * (2 * p - 1)
        # above 1 the curve is left as it is: cutting there would jump at the first touch
        ratio = np.where(ratio < 1, np.clip(p, 0, 1) ** np.float32(2.2), ratio)
    return scale(x, (ratio / np.maximum(y, 1e-6)).astype(np.float32))


def apply(linear, controls):
    """Run the recipe on linear RGB; the input is never modified."""
    x = _toned(linear, controls)
    d = controls["denoise"]
    if controls.get("detail"):  # F30: manual families; an old recipe never comes here
        from . import detail

        x = detail.run(x, controls)
        d = 0
    if d > 0:
        y = x @ LUMA
        chroma = x - y[..., None]
        smooth = np.stack([blur(chroma[..., c], 1.5) for c in range(3)], axis=-1)
        chroma = (1 - d) * chroma + d * smooth
        y = (1 - 0.3 * d) * y + 0.3 * d * blur(y, 0.8)
        x = (y[..., None] + chroma).astype(np.float32)
    if controls["sharpen"] > 0 and not controls.get("detail"):
        y = x @ LUMA
        delta = controls["sharpen"] * np.clip(y - blur(y, 1.0), -0.05, 0.05)
        x = scale(x, ((y + delta) / np.maximum(y, 1e-6)).astype(np.float32))
    vibrance = float(controls.get("vibrance", 0.0))
    if vibrance != 0.0 and not controls.get("bw", False):  # F56: less where already saturated
        r, g, b = x[..., 0], x[..., 1], x[..., 2]  # F83: channel by channel, far sooner
        high = np.maximum(np.maximum(r, g), b)
        low = np.minimum(np.minimum(r, g), b)
        saturation = np.clip((high - low) / np.maximum(high, 1e-6), 0, 1)
        y = (x @ LUMA)[..., None]
        x = y + (x - y) * (1 + np.float32(vibrance) * (1 - saturation))[..., None]
    if controls.get("bw", False):
        mono = x @ LUMA
        x = np.stack([mono, mono, mono], axis=-1)
    return np.clip(x, 0, 1).astype(np.float32)


def white_point(rgb, wb_gains):
    """Temperature and Tint that turn this captured colour grey, by the model of `_toned`."""
    rgb = np.asarray(rgb, dtype=np.float64)
    if rgb.max() >= CLIP_LEVEL:
        raise ValueError(WHITE_POINT_BLOWN)
    if rgb @ LUMA < WHITE_POINT_DARK_LUMA:
        raise ValueError(WHITE_POINT_DARK)
    if rgb.min() <= 0:  # a channel with nothing: no gain can bring it up to the others
        raise ValueError(WHITE_POINT_STRONG)
    red, green, blue = (float(v) for v in rgb * np.asarray(wb_gains, dtype=np.float64))
    wanted = (
        math.log2(blue / red) / (2 * TEMP_EV),
        math.log2(green / math.sqrt(red * blue)) / (2 * TINT_EV),
    )
    temperature, tint = (r4(clamp(v, -1.0, 1.0)) for v in wanted)
    limited = any(abs(v) > 1.0 + 1e-4 for v in wanted)
    return {"temperature": temperature, "tint": tint, "limitado": limited}


def face_light(level, automatic, current):
    """Exposure that lights a face of linear `level`, counted from the automatic Exposure:
    never below the current one, never past the target, and the same on a second click."""
    if not level >= FACE_DARK_LUMA:  # NaN too
        raise ValueError(FACE_DARK)
    if level >= CLIP_LEVEL:
        raise ValueError(FACE_BLOWN)
    on_target = math.log2(FACE_TARGET / level)  # total Exposure that puts the face on it
    wanted = 0.5 * (on_target - automatic)
    rise = clamp(wanted, 0.0, FACE_RISE_MAX)
    reach = min(automatic + rise, on_target)
    exposure = r4(min(max(current, reach), MANUAL_EV_LIMIT))
    changed = exposure != r4(current)
    return {
        "exposure_ev": exposure,
        "mudou": changed,
        "limitado": changed and wanted > FACE_RISE_MAX,
    }


def recipe(item, group, doc, engine, proposal):
    return {
        "schema": 1,
        "path": item["path"],
        "source": item["sha256"],
        "group": group["id"],
        "groups_revision": doc["revision"],
        "engine": dict(engine),
        "author": "automática",
        "controls": proposal["controls"],
        "review": list(proposal["review"]),
    }


def clipped(linear):
    """Fraction of pixels with any channel at or above CLIP_LEVEL."""
    return float((np.asarray(linear) >= CLIP_LEVEL).any(axis=-1).mean())


def _clip_marks(pixels):
    """Per pixel: any channel clipped, and clipped while bright (white without detail)."""
    pixels = np.asarray(pixels)
    channel = (pixels >= CLIP_LEVEL).any(axis=-1)
    return channel, channel & ((pixels @ LUMA) >= BLOWN_LUMA)


def fit(linear, proposal, iso, *, relax_shadows=True):
    """Reduce highlights risk on a linear thumbnail of the frame itself; never mutates.

    Three things are protected: the subject and midtones (no new white without detail beyond
    CLIP_SOFT of the frame), the bright background (only BACKGROUND_CLIP_SHARE of it may lose
    detail) and colour (coloured clipping, a channel at the limit that is not white, may grow by
    CHANNEL_CLIP or CHANNEL_GROWTH of what the frame already had; white answers to the two
    white rules only). Highlights go up first, in steps up to FIT_HIGHLIGHTS_MAX and only when
    that is enough, then Exposure comes down to zero at most and, last, Shadows are released
    unless `relax_shadows` is off.
    """
    result = copy.deepcopy(proposal)
    controls = result["controls"]
    linear = np.asarray(linear, dtype=np.float32)
    luma = linear @ LUMA
    background = luma >= BACKGROUND_LUMA
    channel, blown = _clip_marks(linear)
    gone = blown | (luma >= WHITE_LUMA)  # already white: nothing left to protect there
    coloured = float((channel & ~blown).mean())
    allowed_colour = coloured + max(CHANNEL_CLIP, CHANNEL_GROWTH * coloured)
    allowed_frame = CLIP_SOFT + BACKGROUND_CLIP_SHARE * float((background & ~gone).mean())

    def over(sharpened=False):
        plain = {**without_detail(controls), "denoise": 0.0}
        if not sharpened:
            plain["sharpen"] = 0.0
        after_channel, after_blown = _clip_marks(apply(linear, plain))
        fresh = after_blown & ~gone
        return (
            float((after_channel & ~after_blown).mean()) > allowed_colour
            or float(fresh.mean()) > allowed_frame
            or float((fresh & ~background).mean()) > CLIP_SOFT
        )

    def note(reason):
        if reason not in result["review"]:
            result["review"].append(reason)

    if not over():
        return result
    start = dict(controls)
    held = controls["highlights"] = max(controls["highlights"], FIT_HIGHLIGHTS)

    def solved():
        """True when the frame is safe here, raising Highlights by the least that is enough."""
        if not over():
            return True
        if held >= FIT_HIGHLIGHTS_MAX:
            return False
        controls["highlights"] = FIT_HIGHLIGHTS_MAX
        if over():  # not even the largest raise is enough at this Exposure: put it back
            controls["highlights"] = held
            return False
        steps = round((FIT_HIGHLIGHTS_MAX - held) / FIT_HIGHLIGHTS_STEP - 1e-9)
        for step in range(1, steps + 1):
            controls["highlights"] = r4(min(held + step * FIT_HIGHLIGHTS_STEP, FIT_HIGHLIGHTS_MAX))
            if not over():
                break
        controls["highlights"] = r4(
            min(controls["highlights"] + FIT_HIGHLIGHTS_MARGIN, FIT_HIGHLIGHTS_MAX)
        )
        return True

    safe = solved()
    while not safe and controls["exposure_ev"] > 0:
        controls["exposure_ev"] = r4(max(controls["exposure_ev"] - FIT_STEP, 0.0))
        safe = solved()
    released = False
    while not safe and relax_shadows and controls["shadows"] > 0 and over():
        controls["shadows"] = r4(max(controls["shadows"] - FIT_SHADOWS_STEP, 0.0))
        released = True
    # released shadows stop just under the limit, where the halo of sharpening tips an edge over
    while released and controls["shadows"] > 0 and over(sharpened=True):
        controls["shadows"] = r4(max(controls["shadows"] - FIT_SHADOWS_STEP, 0.0))
    if controls != start:
        controls["denoise"], controls["sharpen"] = noise(iso, controls["exposure_ev"])
        note(REVIEW_FIT)
    if over():
        note(REVIEW_FIT_LIMIT)
    return result
