"""Even out the light and warmth of a burst that flickered (F54); pure numpy, no I/O.

`sequences` cuts the marked photos by camera and time, never by light group. `measure` reads
one thumbnail as her recipe shows it, and `targets` gives every photo of a sequence the median
of its stretch: a sustained change splits the sequence, another scene is left alone.

Every limit below comes from synthetic sequences: a starting point, not proof on her photos.
"""

import numpy as np

from . import autoadjust, tone

EVEN_AUTHOR = "igualar"  # author of the revisions this action writes (read by the learning)
SEQUENCE_GAP_SECONDS = 3  # frames further apart than this never share a sequence
MIN_SEQUENCE = 3  # shorter runs are not touched; also the frames each side of a step needs
EV_LIMIT = 1.2  # largest Exposure change of one photo
TEMP_LIMIT = 0.40  # largest Temperature change of one photo
EV_DEADZONE = 0.05  # EV; closer than this to the target is already even
TEMP_DEADZONE = 0.02
STEP_EV = 0.4  # jump between two neighbours that, never crossed back, splits a sequence
STEP_COLOR = 0.3  # the same for log2(R/B)
GRID = 12  # blocks per side: the frame is compared place by place along the sequence
BLOCK_DARK = autoadjust.LUMA_FLOOR  # a block darker than this says nothing
BLOCK_BLOWN = 0.25  # nor one with more than this share of blown pixels
SURE_SPREADS = 3.0  # a photo moves only by more than this many times the blocks' spread
USABLE_SHARE = 0.25  # share of the frame that must be neither dark nor blown
SOLVE_STEPS = 3
ALIGN_STEPS = 4


def sequences(rows):
    """Lists of rows taken one after another by one camera; a row with no time stays alone."""
    ordered = sorted(
        rows,
        key=lambda r: (
            r["camera"] or "",
            r["capture_epoch"] is None,
            r["capture_epoch"] or 0.0,
            r["rel_path"],
        ),
    )
    found = []
    for row in ordered:
        last = found[-1][-1] if found else None
        joins = (
            last is not None
            and row["capture_epoch"] is not None
            and last["capture_epoch"] is not None
            and (row["camera"] or "") == (last["camera"] or "")
            and row["capture_epoch"] - last["capture_epoch"] <= SEQUENCE_GAP_SECONDS
        )
        if joins:
            found[-1].append(row)
        else:
            found.append([row])
    return found


def _blocks(thumb, controls):
    """(log2 luminance, log2 R/B, usable) of a grid of blocks, as `controls` show the frame."""
    shown = tone.apply(thumb, {**controls, "denoise": 0.0, "sharpen": 0.0})
    rows, cols = (min(GRID, side) for side in shown.shape[:2])
    bh, bw = shown.shape[0] // rows, shown.shape[1] // cols

    def mean(values):
        cut = values[: rows * bh, : cols * bw]
        return cut.reshape(rows, bh, cols, bw, -1).mean(axis=(1, 3))

    rgb = mean(shown)
    lum = rgb @ tone.LUMA
    blown = mean(shown.max(axis=-1) >= tone.CLIP_LEVEL)[..., 0]
    floor = autoadjust.STRONG_CAST_MIN_SHARE
    warmth = np.log2(np.maximum(rgb[..., 0], floor) / np.maximum(rgb[..., 2], floor))
    usable = (lum >= BLOCK_DARK) & (blown <= BLOCK_BLOWN)
    return np.log2(np.maximum(lum, floor)), warmth, usable


def measure(thumb, controls):
    """What `targets` needs of one photo, as its current controls show it."""
    controls = tone.normalize_controls(controls)
    thumb = np.asarray(thumb, dtype=np.float32)
    light, warmth, usable = _blocks(thumb, controls)
    taken = _blocks(thumb, tone.neutral())  # as captured, before any adjustment
    both = usable & taken[2]
    added = [
        float(np.median(now[both] - then[both])) if both.any() else 0.0
        for now, then in ((light, taken[0]), (warmth, taken[1]))
    ]
    return {
        "light": light,
        "warmth": warmth,
        "added": added,
        "usable": usable,
        "strong": autoadjust.is_strong_cast(thumb, np.ones(thumb.shape[:2], np.float32)),
        "bw": bool(controls["bw"]),
        "tall": thumb.shape[0] > thumb.shape[1],
    }


def _changes(medidas):
    """[(light, warmth, light spread, warmth spread) or None] against the median of each block.

    The median over the blocks is what the whole frame did; the median distance of the blocks
    from it says how sure that is. Light moves every block alike, composition each its own way.
    """
    usable = np.array([m["usable"] for m in medidas])
    known = usable.sum(axis=0) * 2 >= len(medidas)
    blocks = {
        key: np.where(usable, np.array([m[key] for m in medidas]), np.nan)[:, known]
        for key in ("light", "warmth")
    }
    usable = usable[:, known]
    enough = usable.sum(axis=1) >= USABLE_SHARE * known.size
    out = [None] * len(medidas)
    if not enough.any():
        return out
    change = {}
    for key, stack in blocks.items():
        # The typical frame is found with each photo's own change already taken away: with
        # half of them darker, the plain median of a block would fall on one side or the other.
        each = np.zeros(len(medidas))
        for _ in range(ALIGN_STEPS):
            typical = np.nanmedian(stack - each[:, None], axis=0)
            each = np.array(
                [
                    np.median((row - typical)[own]) if own.any() else 0.0
                    for row, own in zip(stack, usable, strict=True)
                ]
            )
        change[key] = each, typical
    for n in np.flatnonzero(enough):
        own = usable[n]
        found = [float(each[n]) for each, _ in change.values()]
        found += [
            float(np.median(np.abs(blocks[key][n][own] - typical[own] - each[n])))
            for key, (each, typical) in change.items()
        ]
        out[n] = tuple(found)
    return out


def _step(values, threshold):
    """(size, index) of the sharpest sustained change in `values`, or None.

    MIN_SEQUENCE frames or more on each side, none of one side crossing into the other, and a
    jump between the two neighbours where they meet: light that comes back, flicker and a slow
    ramp do not split.
    """
    best = None
    for k in range(MIN_SEQUENCE, len(values) - MIN_SEQUENCE + 1):
        left, right = values[:k], values[k:]
        apart = max(left) < min(right) or min(left) > max(right)
        size = abs(values[k] - values[k - 1]) / threshold
        if apart and size >= 1 and (best is None or size > best[0] + 1e-9):
            best = (size, k)
    return best


def _stretches(levels, colors, start=0):
    """[(start, end)] of the stretches between sustained changes."""
    steps = [s for s in (_step(levels, STEP_EV), _step(colors, STEP_COLOR)) if s]
    if not steps:
        return [(start, start + len(levels))]
    k = max(steps)[1]
    return _stretches(levels[:k], colors[:k], start) + _stretches(levels[k:], colors[k:], start + k)


def _medians(values, stretches):
    """The median of its stretch, for every photo."""
    return [float(np.median(values[a:b])) for a, b in stretches for _ in range(a, b)]


def targets(medidas):
    """One entry per photo of a sequence, in time order.

    None: not surely another light, left alone. Otherwise {"segment", "light", "warmth"}: how
    much the frame has to change, in EV and in log2 R/B. "segment" is None when too few photos
    remain to say anything, and "warmth" is None when Temperature must not move (unsure, strong
    colour anywhere, or black and white). Tall and wide frames never share a sequence.
    """
    out = [{"segment": None, "light": None, "warmth": None} for _ in medidas]
    first = 0
    for tall in (False, True):
        group = [i for i, m in enumerate(medidas) if m["tall"] is tall]
        first = _even_group(medidas, group, out, first)
    return out


def _even_group(medidas, group, out, first):
    """Fill `out` for one orientation; returns the number of the next free segment."""
    if len(group) < MIN_SEQUENCE:
        return first
    changes = dict(zip(group, _changes([medidas[i] for i in group]), strict=True))
    same = [i for i in group if changes[i] is not None]
    while len(same) >= MIN_SEQUENCE:  # the unsure ones must not take part in the median
        levels = [changes[i][0] for i in same]
        colors = [changes[i][1] for i in same]
        # A step belongs to the scene: it is looked for as captured, since the automatic
        # edit may already have softened it. The targets stay on what is shown now.
        stretches = _stretches(
            *([changes[i][k] - medidas[i]["added"][k] for i in same] for k in (0, 1))
        )
        level, color = _medians(levels, stretches), _medians(colors, stretches)
        sure = [
            i
            for n, i in enumerate(same)
            if max(abs(level[n] - levels[n]), EV_DEADZONE) > SURE_SPREADS * changes[i][2]
        ]
        if len(sure) == len(same):
            break
        same = sure
    for i in set(group) - set(same):
        out[i] = None
    if len(same) < MIN_SEQUENCE:
        return first
    colored = any(medidas[i]["strong"] or medidas[i]["bw"] for i in same)
    for n, i in enumerate(same):
        segment = next(k for k, (a, b) in enumerate(stretches) if a <= n < b)
        warmth = color[n] - colors[n]
        unsure = abs(warmth) <= SURE_SPREADS * changes[i][3]
        out[i].update(
            segment=first + segment,
            light=level[n] - levels[n],
            warmth=None if colored or unsure else warmth,
        )
    return first + len(stretches)


def solve(thumb, controls, medida, target):
    """(exposure_ev, temperature, hit_the_limit) that make the frame change by its target.

    `medida` is this photo's `measure` with these same `controls`.
    """
    controls = tone.normalize_controls(controls)
    thumb = np.asarray(thumb, dtype=np.float32)
    temperature, ev = controls["temperature"], controls["exposure_ev"]
    limited = False
    if target["warmth"] is not None:
        step = target["warmth"] / (2 * tone.TEMP_EV)
        if abs(step) > TEMP_DEADZONE:
            limited = abs(step) > TEMP_LIMIT + 1e-6
            temperature = tone.clamp(
                temperature + tone.clamp(step, -TEMP_LIMIT, TEMP_LIMIT), -1.0, 1.0
            )
    if abs(target["light"]) <= EV_DEADZONE:
        return tone.r4(ev), tone.r4(temperature), bool(limited)

    def shown(value):
        changed = {**controls, "temperature": temperature, "exposure_ev": value}
        return {**changed, "denoise": 0.0, "sharpen": 0.0}

    low = max(ev - EV_LIMIT, -tone.MANUAL_EV_LIMIT)
    high = min(ev + EV_LIMIT, tone.MANUAL_EV_LIMIT)
    wanted = ev + target["light"]
    for _ in range(SOLVE_STEPS):  # the tone curve does not answer Exposure one for one
        tried = tone.clamp(wanted, low, high)
        light, _, usable = _blocks(thumb, shown(tried))
        both = usable & medida["usable"]
        if not both.any():
            break
        wanted = tried + target["light"] - float(np.median(light[both] - medida["light"][both]))
    found = tone.clamp(wanted, low, high)
    limited = limited or abs(wanted - found) > autoadjust.SOLVE_ACCURACY
    allowed = max(autoadjust.CLIP_SAFE, tone.clipped(tone.apply(thumb, shown(ev))))
    while found > ev and tone.clipped(tone.apply(thumb, shown(found))) > allowed:
        found = max(found - autoadjust.CLIP_STEP, ev)  # highlights before evenness
        limited = True
    return tone.r4(found), tone.r4(temperature), bool(limited)
