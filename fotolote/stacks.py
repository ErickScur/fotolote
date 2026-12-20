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
EYES_UNAVAILABLE = "indisponivel"
EYES_OPEN = "abertos"
EYES_CLOSED = "fechados"

REASON_SHARPEST = "A mais nítida da sequência."
REASON_LIGHT = "Nitidez parecida; esta tem a luz mais equilibrada."
REASON_LIGHT_ONLY = "Esta tem a luz mais equilibrada da sequência."
REASON_EYES = "Esta tem os olhos abertos."
REASON_FIRST = "A primeira da sequência; as notas são iguais."
REASON_BEST = "Melhor nota combinada da sequência."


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


def sharpness(linear_thumb, box=None):
    """Laplacian variance of luminance over the squared mean level (brightness-neutral)."""
    lum = _region(_luminance(linear_thumb), box).astype(np.float64)
    if lum.shape[0] < 3 or lum.shape[1] < 3:
        return 0.0
    lap = lum[:-2, 1:-1] + lum[2:, 1:-1] + lum[1:-1, :-2] + lum[1:-1, 2:] - 4 * lum[1:-1, 1:-1]
    level = max(float(lum.mean()), LOG_FLOOR)
    return float(lap.var() / (level * level))


def level_of(linear_thumb):
    return float(_luminance(linear_thumb).mean())


def clipped_of(linear_thumb):
    return float((np.asarray(linear_thumb) >= CLIP_LEVEL).any(axis=2).mean())


def measure(linear_thumb, box=None):
    """Everything `build` needs from one thumbnail."""
    return {
        "signature": signature(linear_thumb),
        "sharpness": sharpness(linear_thumb, box),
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


def _joins(stack, photo):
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
    return similarity(last["signature"], photo["signature"]) >= SIMILARITY_MIN


def _runs(photos):
    runs, current = [], []
    for photo in photos:
        if current and _joins(current, photo):
            current.append(photo)
            continue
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


def _reason(rows, scores, pick, criteria):
    best = scores[pick]
    tied = [i for i, s in enumerate(scores) if abs(s - best) <= TIE_EPSILON]
    if len(tied) == len(rows):
        return REASON_FIRST
    if len(tied) > 1:
        return REASON_BEST
    row = rows[pick]
    if criteria.get("nitidez"):
        top = max(r["_ratio"] for r in rows)
        if row["_ratio"] >= top - TIE_EPSILON:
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
        pick = next(i for i, s in enumerate(scores) if s >= best - TIE_EPSILON)  # first wins ties
        rows[pick]["sugerida"] = True
        rows[pick]["motivo"] = _reason(rows, scores, pick, criteria)
    for row in rows:
        del row["_ratio"]
    return {"group_id": run[0]["group_id"], "members": rows}


def build(photos, criteria):
    """Stack ordered readable photos; `photos` must be sorted by camera, then capture time.

    Each photo: {id, group_id, camera, capture_epoch | None, signature, sharpness, level,
    clipped, eyes}. Returns [{group_id, members: [{id, nitidez, exposicao, olhos, sugerida,
    motivo}]}] with 2 to MAX_STACK members each, in capture order.
    """
    return [_stack(run, criteria or {}) for run in _runs(list(photos))]
