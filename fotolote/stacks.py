"""Pure burst stacking and best-frame suggestion over small linear thumbnails (numpy only).

Nothing here reads files, writes files or hides a photo: it only groups look-alike neighbours,
scores them and names a suggestion. Eye state is an input (`eyes`) so a future eye detector can
plug in; the default pipeline passes "indisponivel" and nothing is invented.
"""

import numpy as np

BURST_SECONDS = 3  # consecutive frames further apart than this never join a stack
BREAK_SECONDS = 10  # two frames further apart than this never share a stack
MAX_STACK = 30  # the 31st look-alike frame opens another stack
SIGNATURE_SIZE = 16  # signature is SIGNATURE_SIZE x SIGNATURE_SIZE block means
SIMILARITY_MIN = 0.85  # minimum correlation between neighbouring signatures
LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
LOG_FLOOR = 1e-4
CLIP_LEVEL = 0.98  # a pixel with any channel at or above this counts as blown out
CLIP_LIMIT = 0.05  # blown-out area above this fraction marks the frame "clara"
LEVEL_RATIO = 1.6  # mean level this far above/below the stack median marks clara/escura
SHARPNESS_WEIGHT = 1.0  # sharpness (0..1 of the stack best) dominates the combined score
EXPOSURE_PENALTY = 0.15  # score discount for "clara" or "escura"
EYES_BONUS = 0.2  # open eyes
EYES_PENALTY = 0.5  # closed eyes
TIE_EPSILON = 1e-9
FOCUS_BLOCKS = 8  # the frame (or face box) is measured on FOCUS_BLOCKS x FOCUS_BLOCKS blocks
FOCUS_TOP = 0.25  # the note is the mean of this strongest share of the blocks
FLOOR_PERCENTILE = 10  # the plainest blocks, where the noise floor is read
GRAIN_SHARE = 0.7  # plainest blocks are grain only when another frequency explains this much
NOISE_GUARD = 0.25  # a block this little above the floor is grain, not detail
TIE_RATIO = 1.25  # sharper only when the note is this many times the other one
REGION_SHARE = 0.25  # blocks this strong, next to the strongest one, enter the region check
REGION_LIMIT = 0.1  # share of those blocks the other frame must win: focus somewhere else
EYES_UNAVAILABLE = "indisponivel"
EYES_OPEN = "abertos"
EYES_CLOSED = "fechados"

REASON_SHARPEST = "A mais nítida da sequência."
REASON_LIGHT = "Nitidez parecida; esta tem a luz mais equilibrada."
REASON_LIGHT_ONLY = "Esta tem a luz mais equilibrada da sequência."
REASON_EYES = "Esta tem os olhos abertos."
REASON_FIRST = "A primeira da sequência; as notas são iguais."
REASON_BEST = "Melhor nota combinada da sequência."
REASON_TIE = "Não dá para dizer qual está mais nítida. Compare."


def _luminance(linear_thumb):
    return np.asarray(linear_thumb, dtype=np.float32) @ LUMA


def signature(linear_thumb):
    """Exposure-robust fingerprint: log luminance block means, mean removed, unit norm."""
    lum = _luminance(linear_thumb)
    h, w = lum.shape
    bh, bw = max(h // SIGNATURE_SIZE, 1), max(w // SIGNATURE_SIZE, 1)
    rows, cols = min(h // bh, SIGNATURE_SIZE), min(w // bw, SIGNATURE_SIZE)
    blocks = lum[: rows * bh, : cols * bw].reshape(rows, bh, cols, bw).mean(axis=(1, 3))
    logged = np.log(np.maximum(blocks, LOG_FLOOR)).astype(np.float64)
    out = np.zeros((SIGNATURE_SIZE, SIGNATURE_SIZE), dtype=np.float64)
    out[:rows, :cols] = logged - logged.mean()
    flat = out.ravel()
    norm = float(np.linalg.norm(flat))
    return (flat / norm).astype(np.float32) if norm > 1e-9 else np.zeros_like(flat, np.float32)


def similarity(sig_a, sig_b):
    """Correlation of two signatures in [-1, 1]; two flat frames count as identical."""
    a, b = np.asarray(sig_a, dtype=np.float64), np.asarray(sig_b, dtype=np.float64)
    flat_a, flat_b = not a.any(), not b.any()
    if flat_a or flat_b:
        return 1.0 if flat_a and flat_b else 0.0
    return float(np.clip(np.dot(a, b), -1.0, 1.0))


def _region(lum, box):
    if not box:
        return lum
    h, w = lum.shape
    x0, y0 = int(box["x"] * w), int(box["y"] * h)
    x1, y1 = int(np.ceil((box["x"] + box["w"]) * w)), int(np.ceil((box["y"] + box["h"]) * h))
    part = lum[y0:y1, x0:x1]
    return part if part.shape[0] >= 3 and part.shape[1] >= 3 else lum


def _grain_energy(root, flat, bh, bw, cols):
    """Laplacian energy that white grain alone would leave in the `flat` blocks.

    Read from another frequency (second difference in both directions), which edges and smooth
    texture barely reach: the median of its size, per block, gives the grain level.
    """
    found = []
    for index in flat:
        y, x = divmod(int(index), cols)
        part = root[y * bh : (y + 1) * bh + 2, x * bw : (x + 1) * bw + 2]
        across = part[:, :-2] - 2 * part[:, 1:-1] + part[:, 2:]
        both = across[:-2] - 2 * across[1:-1] + across[2:]
        # white grain of deviation s gives 6s here (median size 0.6745 x 6s) and 20s² above
        found.append(20 * (float(np.median(np.abs(both))) / (0.6745 * 6)) ** 2)
    return float(np.median(found))


def focus(linear_thumb, box=None):
    """{"sharpness", "blocks"}: detail per block, net of the noise floor and brightness-neutral.

    The Laplacian runs on the square root of luminance, where sensor grain weighs about the same
    in shadows and lights. The energy of the plainest blocks is taken away from every block, but
    only when they hold grain: with texture all over the frame they hold detail, and a blurred
    part would otherwise lower the floor and raise the note of the whole frame.
    "sharpness" is the mean of the strongest blocks.
    """
    lum = _region(_luminance(linear_thumb), box)
    if lum.shape[0] < 3 or lum.shape[1] < 3:
        return {"sharpness": 0.0, "blocks": np.zeros((1, 1), np.float32)}
    root = np.sqrt(np.clip(lum, 0, None))
    lap = root[1:-1, 1:-1] * -4
    lap += root[:-2, 1:-1]
    lap += root[2:, 1:-1]
    lap += root[1:-1, :-2]
    lap += root[1:-1, 2:]
    lap *= lap
    rows, cols = (min(FOCUS_BLOCKS, n) for n in lap.shape)
    bh, bw = lap.shape[0] // rows, lap.shape[1] // cols
    energy = lap[: rows * bh, : cols * bw].reshape(rows, bh, cols, bw)
    energy = energy.mean(axis=(1, 3), dtype=np.float64)
    floor = float(np.percentile(energy, FLOOR_PERCENTILE))
    flat = np.flatnonzero(energy.ravel() <= floor)
    grain = _grain_energy(root, flat, bh, bw, cols)
    # below the share the plainest blocks are detail: nothing is taken away
    floor = min(floor, grain) if grain >= GRAIN_SHARE * floor else 0.0
    net = energy - floor
    net[net <= NOISE_GUARD * floor] = 0.0
    net /= max(float(root.mean(dtype=np.float64)) ** 2, LOG_FLOOR)
    strongest = np.sort(net, axis=None)[-max(round(net.size * FOCUS_TOP), 1) :]
    return {"sharpness": float(strongest.mean()), "blocks": net.astype(np.float32)}


def sharpness(linear_thumb, box=None):
    return focus(linear_thumb, box)["sharpness"]


def level_of(linear_thumb):
    return float(_luminance(linear_thumb).mean())


def clipped_of(linear_thumb):
    return float((np.asarray(linear_thumb) >= CLIP_LEVEL).any(axis=2).mean())


def measure(linear_thumb, box=None):
    """Everything `build` needs from one thumbnail.

    `focus` of a larger reading of the same photo may replace "sharpness" and "blocks".
    """
    return {
        "signature": signature(linear_thumb),
        **focus(linear_thumb, box),
        "level": level_of(linear_thumb),
        "clipped": clipped_of(linear_thumb),
    }


def note_for(level, clipped, stack_median_level):
    """ "boa", "clara" or "escura" from mean level, blown-out area and the stack median."""
    if clipped > CLIP_LIMIT:
        return "clara"
    median = max(float(stack_median_level), LOG_FLOOR)
    ratio = max(float(level), LOG_FLOOR) / median
    if ratio > LEVEL_RATIO:
        return "clara"
    if ratio < 1 / LEVEL_RATIO:
        return "escura"
    return "boa"


def exposure_note(linear_thumb, stack_median_level):
    return note_for(level_of(linear_thumb), clipped_of(linear_thumb), stack_median_level)


def _epoch(photo):
    value = photo.get("capture_epoch")
    return None if value is None else float(value)


def _joins(stack, photo, like=None):
    """True when `photo` follows `stack`; `like` is the member it must look like (the last)."""
    last = stack[-1]
    first_t, last_t, t = _epoch(stack[0]), _epoch(last), _epoch(photo)
    if t is None or last_t is None or first_t is None or len(stack) >= MAX_STACK:
        return False
    if photo.get("group_id") is None or photo["group_id"] != last.get("group_id"):
        return False
    if photo.get("camera") != last.get("camera"):
        return False
    if not 0 <= t - last_t <= BURST_SECONDS or t - first_t > BREAK_SECONDS:
        return False
    return similarity((like or last)["signature"], photo["signature"]) >= SIMILARITY_MIN


def _bridges(stack, photo, after):
    """True for a blown out frame whose neighbours on both sides look alike: it was the flash,
    not another picture. It needs the next frame, so it never ends a stack."""
    if after is None or photo["clipped"] <= CLIP_LIMIT:
        return False
    before = stack[-1]
    anyway = {**before, "signature": photo["signature"]}
    return _joins(stack, photo, anyway) and _joins([*stack, photo], after, before)


def _runs(photos):
    photos = list(photos)
    runs, current, like = [], [], None
    for index, photo in enumerate(photos):
        if current and _joins(current, photo, like):
            current.append(photo)
            like = None
            continue
        after = photos[index + 1] if index + 1 < len(photos) else None
        if current and like is None and _bridges(current, photo, after):
            like = current[-1]  # the next one is compared with the frame before the flash
            current.append(photo)
            continue
        like = None
        if len(current) >= 2:
            runs.append(current)
        current = [photo]
    if len(current) >= 2:
        runs.append(current)
    return runs


def _score(rows, criteria):
    scores = []
    for row in rows:
        total = 0.0
        if criteria.get("nitidez"):
            total += SHARPNESS_WEIGHT * row["_ratio"]
        if criteria.get("exposicao") and row["exposicao"] != "boa":
            total -= EXPOSURE_PENALTY
        if criteria.get("olhos"):
            if row["olhos"] == EYES_OPEN:
                total += EYES_BONUS
            elif row["olhos"] == EYES_CLOSED:
                total -= EYES_PENALTY
        scores.append(total)
    return scores


def _elsewhere(pick, other):
    """True when `other` is clearly sharper than `pick` in enough blocks of the frame."""
    a, b = pick.get("blocks"), other.get("blocks")
    if a is None or b is None or a.shape != b.shape:
        return False
    used = np.maximum(a, b)
    used = used > REGION_SHARE * used.max()
    won = int((used & (b > TIE_RATIO * a)).sum())
    return won >= max(2, REGION_LIMIT * int(used.sum()))


def _clearly_sharper(a, b):
    return a["_ratio"] > 0 and a["_ratio"] >= TIE_RATIO * b["_ratio"]


def _unsure(run, rows, scores, pick, criteria):
    """True when nothing real puts `pick` ahead of some other frame, or focus is elsewhere."""
    extras = _score(rows, {**criteria, "nitidez": False})
    for i, row in enumerate(rows):
        if i == pick:
            continue
        if scores[i] >= scores[pick] - TIE_EPSILON:
            return True
        if _elsewhere(run[pick], run[i]):
            return True
        if extras[pick] <= extras[i] + TIE_EPSILON and not _clearly_sharper(rows[pick], row):
            return True
    return False


def _reason(rows, scores, pick, criteria):
    best = scores[pick]
    tied = [i for i, s in enumerate(scores) if abs(s - best) <= TIE_EPSILON]
    if len(tied) == len(rows):
        return REASON_FIRST
    if len(tied) > 1:
        return REASON_BEST
    row = rows[pick]
    if criteria.get("nitidez"):
        if all(_clearly_sharper(row, other) for other in rows if other is not row):
            return REASON_SHARPEST
        if criteria.get("exposicao") and row["exposicao"] == "boa":
            return REASON_LIGHT
        if criteria.get("olhos") and row["olhos"] == EYES_OPEN:
            return REASON_EYES
        return REASON_BEST
    if criteria.get("exposicao") and row["exposicao"] == "boa":
        return REASON_LIGHT_ONLY
    if criteria.get("olhos") and row["olhos"] == EYES_OPEN:
        return REASON_EYES
    return REASON_BEST


def _stack(run, criteria):
    median = float(np.median([p["level"] for p in run]))
    top = max(float(p["sharpness"]) for p in run)
    rows = []
    for p in run:
        ratio = float(p["sharpness"]) / top if top > 0 else 1.0
        rows.append(
            {
                "id": p["id"],
                "nitidez": round(100 * ratio),
                "exposicao": note_for(p["level"], p["clipped"], median),
                "olhos": p.get("eyes") or EYES_UNAVAILABLE,
                "sugerida": False,
                "motivo": "",
                "_ratio": ratio,
            }
        )
    if any(criteria.get(k) for k in ("nitidez", "exposicao", "olhos")):
        scores = _score(rows, criteria)
        best = max(scores)
        pick = next(i for i, s in enumerate(scores) if s >= best - TIE_EPSILON)
        if criteria.get("nitidez") and _unsure(run, rows, scores, pick, criteria):
            for row in rows:  # no suggestion: the reason says so, and is stored with each photo
                row["motivo"] = REASON_TIE
        else:
            rows[pick]["sugerida"] = True
            rows[pick]["motivo"] = _reason(rows, scores, pick, criteria)
    for row in rows:
        del row["_ratio"]
    return {"group_id": run[0]["group_id"], "members": rows}


def sequences(photos):
    """Ids of the frames of each stack `build` would make: the ones worth reading larger."""
    return [[p["id"] for p in run] for run in _runs(list(photos))]


def build(photos, criteria):
    """Stack ordered readable photos; `photos` must be sorted by camera, then capture time.

    Each photo: {id, group_id, camera, capture_epoch | None, signature, sharpness, level,
    clipped, eyes, blocks (optional)}. Returns [{group_id, members: [{id, nitidez, exposicao,
    olhos, sugerida, motivo}]}] with 2 to MAX_STACK members each, in capture order. With
    "nitidez" on, a stack with no clear winner has no member "sugerida" and every "motivo" is
    REASON_TIE.
    """
    return [_stack(run, criteria or {}) for run in _runs(list(photos))]
