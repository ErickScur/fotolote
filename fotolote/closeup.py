"""F59 "ver de perto": find the same detail in another photo; numpy only, no I/O.

Points are (x, y) in 0..1. `find` works on two reduced linear pictures before crop and turn;
`relocate` takes and gives points on the photos as the screen shows them.
"""

import math

import numpy as np

from . import geometry

PATCH = 0.03  # half side of the piece searched for, as a share of the long side
REACH = 0.25  # how far from the same place it is searched, same share
LOCAL_MEAN = 0.01  # radius of the average taken out, same share: light and ramps do not count
MIN_TEXTURE = 0.006  # spread below this is skin without detail, a wall, a clear sky
MIN_SCORE = 0.55
MARGIN = 0.15  # the second best place, away from the first, must be this much worse
RETURN = 0.01  # searched back, it must end this close to the click, same share
LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
OUTSIDE_TEXT = "Esse ponto ficou fora do corte da outra foto."
FACE_HEIGHT = 0.4  # F79: the piece of a face is centred this far down its box
NO_FACE_TEXT = "Nenhum rosto achado nesta foto. Clique no ponto que quer ver."
NO_SUCH_FACE_TEXT = "Não há esse rosto nesta foto."
PENDING_FACES_TEXT = (
    "Os rostos desta foto ainda estão sendo procurados. Clique no ponto que quer ver."
)
UNSEARCHED_FACES_TEXT = "Não foi possível procurar rostos nesta foto. Clique no ponto que quer ver."


def no_face_text(estado):
    """Why there is no face to go to, from the state of `ReviewSession.face_boxes`."""
    if estado in ("ok", "sem_rosto"):
        return NO_FACE_TEXT
    return PENDING_FACES_TEXT if estado == "pendente" else UNSEARCHED_FACES_TEXT


class OutsideCrop(ValueError):
    """The detail exists, but the crop of the other photo leaves it out."""


def _integral(plane):
    total = np.zeros((plane.shape[0] + 1, plane.shape[1] + 1))
    total[1:, 1:] = plane.cumsum(0).cumsum(1)
    return total


def _sums(plane, height, width):
    """Sum of every height x width window."""
    total = _integral(plane)
    return (
        total[height:, width:]
        - total[:-height, width:]
        - total[height:, :-width]
        + total[:-height, :-width]
    )


def _detail(linear):
    """Perceptual grey, lightly smoothed against grain, without its local average."""
    grey = np.sqrt(np.clip(linear @ LUMA, 0.0, None)).astype(np.float64)
    for axis in (0, 1):  # 1-2-1 blur
        pad = np.pad(grey, [(1, 1) if a == axis else (0, 0) for a in (0, 1)], mode="edge")
        size = grey.shape[axis]
        grey = (
            pad.take(range(size), axis)
            + 2 * pad.take(range(1, size + 1), axis)
            + pad.take(range(2, size + 2), axis)
        ) / 4
    radius = max(2, round(max(grey.shape) * LOCAL_MEAN))
    side = 2 * radius + 1
    return grey - _sums(np.pad(grey, radius, mode="reflect"), side, side) / side**2


def _scores(window, patch):
    """Normalized correlation of `patch` (zero mean) at every place of `window`."""
    height, width = patch.shape
    shape = window.shape
    product = np.fft.irfft2(np.fft.rfft2(window) * np.conj(np.fft.rfft2(patch, shape)), shape)
    product = product[: shape[0] - height + 1, : shape[1] - width + 1]
    spread = _sums(window * window, height, width) - _sums(window, height, width) ** 2 / patch.size
    floor = patch.size * MIN_TEXTURE**2
    return product / np.sqrt(np.maximum(spread, floor) * (patch * patch).sum())


def find(reference, target, point, box=None, target_boxes=()):
    """(point in `target`, found) for the detail at `point` of `reference`.

    A finding only counts when searching it back in `reference` ends at the click: with the
    clicked person hidden or gone, someone alike is matched forwards but points elsewhere.
    Weak, tied or one-way correlation gives back the very same point and False.

    F79: with `box`, the face `point` is on, and `target_boxes`, the faces of `target`, the
    piece searched for stays inside the face, so a still object beside it does not lead, and
    only a finding on a face counts.
    """
    first, second = _detail(reference), _detail(target)
    limit = None
    if box and target_boxes:
        height, width = first.shape
        limit = min(FACE_HEIGHT * box["h"] * height, box["w"] * width / 2)
    found = _search(first, second, point, limit)
    if found is None or (limit is not None and box_at(target_boxes, found) is None):
        return point, False
    back = _search(second, first, found, limit)
    height, width = first.shape
    if back is None or math.hypot(
        (back[0] - point[0]) * width, (back[1] - point[1]) * height
    ) >= RETURN * max(height, width):
        return point, False
    return found, True


def _search(reference, target, point, limit=None):
    """Where the piece around `point` of one detail plane is in the other, or None."""
    full_height, full_width = reference.shape[:2]
    height, width = target.shape[:2]
    long_side = max(full_height, full_width)
    half = round(long_side * PATCH)
    half = max(8, half if limit is None else min(half, round(limit)))
    side = 2 * half + 1
    if min(full_height, full_width, height, width) < side:
        return None
    column, row = point[0] * full_width, point[1] * full_height
    left = min(max(int(column) - half, 0), full_width - side)
    top = min(max(int(row) - half, 0), full_height - side)
    patch = reference[top : top + side, left : left + side]
    patch = patch - patch.mean()
    if patch.std() < MIN_TEXTURE:
        return None
    x0, y0, x1, y1 = 0, 0, width, height
    # a standing and a lying photo: the same place means nothing, the whole frame is searched
    if (width > height) == (full_width > full_height):
        reach = round(long_side * REACH) + half
        x0 = min(max(int(point[0] * width) - reach, 0), width - side)
        y0 = min(max(int(point[1] * height) - reach, 0), height - side)
        x1 = max(min(int(point[0] * width) + reach + 1, width), x0 + side)
        y1 = max(min(int(point[1] * height) + reach + 1, height), y0 + side)
    scores = _scores(target[y0:y1, x0:x1], patch)
    best_row, best_column = np.unravel_index(scores.argmax(), scores.shape)
    best = float(scores[best_row, best_column])
    others = scores.copy()
    others[
        max(best_row - half, 0) : best_row + half + 1,
        max(best_column - half, 0) : best_column + half + 1,
    ] = -1.0
    if best < MIN_SCORE or best - float(others.max()) < MARGIN:
        return None
    found = (
        (x0 + best_column + column - left) / width,
        (y0 + best_row + row - top) / height,
    )
    return tuple(float(min(max(v, 0.0), 1.0)) for v in found)


def _frame(width, height, geo):
    """(turn in radians, crop) as `geometry.apply` uses them on a width x height picture."""
    geo = geometry.normalize(geo)
    if geo is None:
        return 0.0, (0.0, 0.0, 1.0, 1.0)
    degrees = geo["rotate_deg"]
    return math.radians(degrees), geometry.fit_crop(width, height, degrees, geo["crop"])


def to_original(point, width, height, geo):
    """Point of the cropped and turned photo, on the photo as it was taken."""
    turn, (left, top, right, bottom) = _frame(width, height, geo)
    c, s = math.cos(turn), math.sin(turn)
    dx = (left + point[0] * (right - left) - 0.5) * width
    dy = (top + point[1] * (bottom - top) - 0.5) * height
    return (c * dx + s * dy) / width + 0.5, (-s * dx + c * dy) / height + 0.5


def to_shown(point, width, height, geo):
    """The opposite of `to_original`; outside 0..1 when the crop leaves the point out."""
    turn, (left, top, right, bottom) = _frame(width, height, geo)
    c, s = math.cos(turn), math.sin(turn)
    dx, dy = (point[0] - 0.5) * width, (point[1] - 0.5) * height
    x, y = (c * dx - s * dy) / width + 0.5, (s * dx + c * dy) / height + 0.5
    return (x - left) / (right - left), (y - top) / (bottom - top)


def box_at(boxes, point):
    """The smallest box holding `point` (original photo, 0..1), or None."""
    holding = [
        b
        for b in boxes
        if b["x"] <= point[0] <= b["x"] + b["w"] and b["y"] <= point[1] <= b["y"] + b["h"]
    ]
    return min(holding, key=lambda b: b["w"] * b["h"], default=None)


def face_points(boxes, width, height, geo):
    """(x, y) of each face on the photo as shown, left to right, and the number of the largest.

    A face cut away is left out; the size is that of what shows after crop and turn.
    """
    faces = []
    for b in boxes:
        middle = (b["x"] + b["w"] / 2, b["y"] + FACE_HEIGHT * b["h"])
        point = to_shown(middle, width, height, geo)
        if not (0 <= point[0] <= 1 and 0 <= point[1] <= 1):
            continue
        corners = (
            to_shown((x, y), width, height, geo)
            for x in (b["x"], b["x"] + b["w"])
            for y in (b["y"], b["y"] + b["h"])
        )
        area = 1.0
        for axis in zip(*corners, strict=True):
            area *= min(max(axis), 1) - max(min(axis), 0)
        faces.append((point, area))
    faces.sort()
    largest = max(range(len(faces)), key=lambda n: faces[n][1], default=0)
    return [point for point, _ in faces], largest


def relocate(
    reference, target, point, reference_geo, target_geo, reference_boxes=(), target_boxes=()
):
    """(x, y, found) on the target as shown, for `point` of the reference as shown.

    Without a finding the point comes back as it was sent.
    """
    height, width = reference.shape[:2]
    original = to_original(point, width, height, reference_geo)
    box = box_at(reference_boxes, original)
    there, found = find(reference, target, original, box, target_boxes)
    if not found:
        return (*point, False)
    height, width = target.shape[:2]
    x, y = to_shown(there, width, height, target_geo)
    if not (-1e-3 <= x <= 1.001 and -1e-3 <= y <= 1.001):
        raise OutsideCrop(OUTSIDE_TEXT)
    return min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0), True
