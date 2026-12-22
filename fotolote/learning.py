"""What the photographer changes on top of the automatic edit (F09). Pure: numpy and tone only."""

import copy
import hashlib
import json
import math
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from . import tone

CONTROLS = ("exposure_ev", "highlights", "shadows", "whites", "blacks", "temperature")
FORMAT = 1
ACTED = ("individual", "copia", "correcao", "restaurada")  # she decided
PASSIVE = ("vista", "entregue")  # she accepted
_PRIORITY = {"individual": 6, "copia": 5, "correcao": 4, "vista": 3, "entregue": 2, "restaurada": 1}
_WEIGHT = {
    "individual": 1.0,
    "copia": 1.0,
    "correcao": 0.3,
    "vista": 0.35,
    "entregue": 0.1,
    "restaurada": 0.1,
}
_SHARED = ("copia", "restaurada")  # a whole group is one decision
LIMITS = np.array([0.75, 0.40, 0.35, 0.30, 0.30, 0.25])  # largest change per control
TINY = np.array([0.03, 0.02, 0.02, 0.02, 0.02, 0.02])  # anything smaller is zero
ERROR_WEIGHTS = np.array([1.0, 0.5, 0.5, 0.5, 0.5, 1.0])
# features: log2 subject, dark, backlight, log2 ISO/400, chroma r, chroma b
SCALE = np.array([1.0, 0.25, 0.15, 1.5, 0.3, 0.3])
CENTRE = np.array([-2.2, 0.15, 0.1, 0.5, 0.0, 0.0])
_SITUATIONS = ("palco", "contraluz", "iso alto", "cor forte")
BACKLIT = 0.15
HIGH_ISO = 3200
STRONG_COLOUR = 0.6
BURST_GAP = 3.0  # seconds
SESSION_WEIGHT = 40.0
HALF_LIFE = 8.0  # sessions
RECENCY_FLOOR = 0.3
CELL = 0.5  # grid step, in SCALE units, that condenses the photos of one session
PROTOTYPES = 4000
CHUNK = 256
FEW_SESSIONS = 2.0  # confidence n / (n + this)
HABIT_WEIGHT = 12.0
HUBER = 0.25
RIDGE = 12.0
RIDGE_INTERCEPT = 2.0
BANDWIDTH = 0.8
NEAR_WEIGHT = 1.0
NEAR_SESSIONS = 0.5
OTHER_CAMERA = 0.2  # weight of a similar photo taken with another camera
GATE = 5.0  # nearby weight from which the whole change applies
ALONE = 1.0  # nearby weight of a single decision: by itself it changes nothing
# the closest examples only: how dense they are here, against how dense they usually are
NEIGHBOURHOOD = 0.35  # width, in the same units as BANDWIDTH
SPARSE = 0.03  # share of the usual density up to which nothing changes
DENSE = 0.25  # share from which the whole change applies
REFERENCES = 512  # prototypes that say what the usual density is
ALIKE = 1.0  # groups closer than this (mean square, SCALE units) are alike, in the proof
ALIKE_WEIGHT = 0.5  # a lighter group of photos says nothing about a harm
GROUP_SPREAD = 0.15
FOLDS = 30
DECISIONS = 4
SESSION_BANDWIDTH = 1.0
SESSION_GATE = 2.0
# Student's t, two sided, 10% shared by the six controls: {degrees of freedom: value}
_STUDENT = {
    3: 4.86, 4: 3.96, 5: 3.53, 6: 3.29, 7: 3.13, 8: 3.02, 9: 2.93, 10: 2.87,
    12: 2.78, 15: 2.69, 19: 2.63, 30: 2.54, 60: 2.46,
}  # fmt: skip
_MEASURES = (
    "q10",
    "q50",
    "q90",
    "q99",
    "lit50",
    "lit90",
    "center",
    "dark",
    "clip",
    "subject",
    "subject_hi",
    "subject_share",
    "backlight",
    "iso",
    "scene_ev",
)


class Cancelled(Exception):
    """The caller asked the training to stop."""


@dataclass(frozen=True)
class Record:
    session: str
    order: str
    source: str
    sha: str
    group: str
    camera: str
    capture: float | None
    measures: dict
    base: dict
    final: dict
    applied: dict | None
    origin: str
    operation: str = ""  # copies written by one action carry the same mark


def _number(value):
    """The value as a finite float, or None."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def clean_measures(measured: dict) -> dict:
    """Closed list of numbers; idempotent. No text, names or capture details."""
    chroma = measured.get("chroma")
    pair = chroma if isinstance(chroma, list | tuple) and len(chroma) == 2 else (None, None)
    values = {key: measured.get(key) for key in _MEASURES}
    values["chroma_r"] = measured.get("chroma_r", pair[0])
    values["chroma_b"] = measured.get("chroma_b", pair[1])
    return {key: n for key, value in values.items() if (n := _number(value)) is not None}


def controls6(controls: dict) -> dict:
    return {key: _number(controls.get(key, 0.0)) or 0.0 for key in CONTROLS}


def _probe_thumbs():
    """Fixed synthetic thumbnails: daylight, black stage, backlight and clipped highlights."""
    ramp = np.linspace(0.0, 1.0, 64, dtype=np.float32)
    plane = np.outer(ramp, ramp[::-1])
    day = np.stack([0.05 + 0.5 * plane, 0.05 + 0.4 * plane, 0.04 + 0.3 * plane], axis=-1)
    stage = np.full((64, 64, 3), 0.002, dtype=np.float32)
    stage[20:44, 24:40] = (0.12, 0.08, 0.05)
    back = np.full((64, 64, 3), 0.8, dtype=np.float32)
    back[16:56, 20:44] = (0.04, 0.035, 0.03)
    bright = day.copy()
    bright[20:44, 20:44] = (0.7, 0.66, 0.6)
    bright[28:36, 28:36] = (1.0, 0.5, 0.2)
    return (day, stage, back, bright)


@lru_cache(maxsize=1)
def engine_id() -> str:
    """Signature of what the automatic edit does, from its output on fixed thumbnails."""
    from . import features

    thumbs = _probe_thumbs()
    measured, proposals = {}, {}
    for index, thumb in enumerate(thumbs):
        for iso in (100, 3200):
            key = f"{index}-{iso}"
            stats = {**features.frame_stats(thumb), "iso": iso, "time": 0.005, "aperture": 2.8}
            measured[key] = stats
            proposals[key] = tone.fit(thumb, tone.propose(stats), iso)
    resolved = tone.resolve(proposals, features=measured)
    final = {k: tone.fit(thumbs[int(k[0])], v, measured[k]["iso"]) for k, v in resolved.items()}
    text = json.dumps([measured, proposals, final], sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()[:16]


# --- examples ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Block:
    """One session: a row per photo and its condensation into a few weighted cells."""

    session: str
    order: str
    x: np.ndarray  # (n, 6) features, from the measures only
    y: np.ndarray  # (n, 6) her change over the pure automatic
    w: np.ndarray  # (n,) weight before recency
    cameras: tuple
    groups: tuple
    flags: np.ndarray  # (n, len(_SITUATIONS)) bool
    cells: tuple  # (x, y, w, camera) condensed
    decided: float  # weight of her own decisions; what she only accepted adds no confidence


def _features(measures):
    """(six features, situation flags) of one photo, or None when the light was not measured."""
    m = clean_measures(measures)
    level = m.get("subject") or m.get("lit50")
    if level is None or level <= 0:
        return None
    iso = m.get("iso", 0.0)
    dark, back = m.get("dark", 0.0), m.get("backlight", 0.0)
    red, blue = m.get("chroma_r", 0.0), m.get("chroma_b", 0.0)
    x = (
        math.log2(max(level, 1e-3)),
        dark,
        back,
        math.log2(iso / 400) if iso > 0 else 0.0,
        red,
        blue,
    )
    flags = (
        dark >= tone.STAGE_MIN,
        back >= BACKLIT,
        iso >= HIGH_ISO,
        max(abs(red), abs(blue)) >= STRONG_COLOUR,
    )
    return x, flags


def _vector(values):
    return np.array([_number((values or {}).get(key, 0.0)) or 0.0 for key in CONTROLS])


def _target(record):
    """What this photo teaches: her change over the pure automatic, inside twice the limits."""
    if record.origin in PASSIVE:
        change = _vector(record.applied)
    else:
        change = _vector(record.final) - _vector(record.base)
    return np.clip(change, -2 * LIMITS, 2 * LIMITS)


def _unique(records):
    """One record per content: by priority of the origin, ties by the most recent."""
    best = {}
    for record in records:
        if record.origin not in _PRIORITY:
            continue
        key = record.sha or (record.session, record.source)
        rank = (_PRIORITY[record.origin], record.order, record.session, record.source)
        if key not in best or rank > best[key][0]:
            best[key] = (rank, record)
    return [record for _, record in best.values()]


def _bursts(records):
    """Indexes of each run of one camera with at most BURST_GAP seconds between neighbours."""
    timed = sorted(
        (r.camera, r.capture, r.source, i)
        for i, r in enumerate(records)
        if _number(r.capture) is not None
    )
    runs, last = [], None
    for camera, capture, _, index in timed:
        if last is None or camera != last[0] or capture - last[1] > BURST_GAP:
            runs.append([])
        runs[-1].append(index)
        last = (camera, capture)
    return runs


def _marks(record):
    """What two copies of one action share: the group, the values, the change or the action."""
    final, base = _vector(record.final), _vector(record.base)
    marks = [
        ("grupo", record.group),
        ("valores", *np.round(final, 3).tolist()),
        ("mudanca", *np.round(final - base, 3).tolist()),
    ]
    if record.origin == "copia" and record.operation:
        marks.append(("acao", record.operation))
    return [(record.origin, *mark) for mark in marks]


def units(records, bursts=False) -> list:
    """One number per photo of a session, equal for those that are one decision of hers: the
    copies of one action (across groups too) and, with `bursts`, a burst."""
    parent = list(range(len(records)))

    def root(i):
        while parent[i] != i:
            parent[i] = i = parent[parent[i]]
        return i

    first = {}
    for index, r in enumerate(records):
        if r.origin in _SHARED:
            for mark in _marks(r):
                parent[root(index)] = root(first.setdefault(mark, index))
    if bursts:
        for run in _bursts(records):
            for index in run[1:]:
                parent[root(index)] = root(run[0])
    return [root(i) for i in range(len(records))]


def _weights(records):
    """Weight of each photo of one session: origin, copies, bursts and the session limit."""
    unit = units(records)
    size = np.bincount(unit, minlength=len(records))
    w = np.array(
        [
            _WEIGHT[r.origin] / (size[unit[i]] if r.origin in _SHARED else 1)
            for i, r in enumerate(records)
        ]
    )
    for run in _bursts(records):
        total = float(w[run].sum())
        top = max(_WEIGHT[records[i].origin] for i in run)
        if total > top:
            w[run] *= top / total
    total = float(w.sum())
    return w * min(1.0, SESSION_WEIGHT / total) if total > 0 else w


def _condense(x, y, w, keys, step):
    """Weighted mean of the rows that share a key and fall in one cell of the feature grid."""
    grid = np.round(x / (SCALE * step)).astype(np.int64)
    table = np.column_stack([keys, grid])
    _, first, cell = np.unique(table, axis=0, return_index=True, return_inverse=True)
    cell = cell.reshape(-1)
    total = np.bincount(cell, weights=w)

    def mean(values):
        columns = [np.bincount(cell, weights=w * column) for column in values.T]
        return np.stack(columns, axis=1) / total[:, None]

    return mean(x), mean(y), total, keys[first]


def examples(records, cancel=None) -> list:
    """One block per session, in time order; each content once."""
    sessions = {}
    for record in _unique(records):
        sessions.setdefault((record.order, record.session), []).append(record)
    blocks = []
    for (order, session), photos in sorted(sessions.items()):
        _check(cancel)
        photos.sort(key=lambda r: r.source)
        measured = [(r, _features(r.measures)) for r in photos]
        measured = [(r, f) for r, f in measured if f is not None]
        if not measured:
            continue
        photos = [r for r, _ in measured]
        x = np.array([f[0] for _, f in measured], dtype=np.float64)
        y = np.array([_target(r) for r in photos])
        w = _weights(photos)
        names, camera = np.unique([r.camera for r in photos], return_inverse=True)
        cx, cy, cw, index = _condense(x, y, w, camera.reshape(-1), CELL)
        blocks.append(
            Block(
                session=session,
                order=order,
                x=x,
                y=y,
                w=w,
                cameras=tuple(r.camera for r in photos),
                groups=tuple(r.group for r in photos),
                flags=np.array([f[1] for _, f in measured], dtype=bool),
                cells=(cx, cy, cw, tuple(str(names[i]) for i in index)),
                decided=float(w[[r.origin in ACTED for r in photos]].sum()),
            )
        )
    return blocks


# --- model -------------------------------------------------------------------------------------


def _check(cancel):
    if cancel is not None and cancel():
        raise Cancelled()


def _camera_key(camera):
    """A camera is only told apart, never named: a short hash."""
    return hashlib.sha256(str(camera).encode("utf-8")).hexdigest()[:8]


def _expand(x):
    z = (x - CENTRE) / SCALE
    extra = np.column_stack([(x[:, 1] > 0.4) * 2.0, (x[:, 2] > 0.2) * 2.0, (x[:, 3] > 1.5) * 1.0])
    return np.column_stack([np.ones(len(x)), z, extra])


WIDTH = 10  # columns of _expand


def _habit(y, w, decided, confidence):
    """Robust mean: a far off correction pulls much less than the many."""
    total = w.sum()
    mean = (w[:, None] * y).sum(0) / total
    for _ in range(3):
        pull = w[:, None] * np.minimum(1.0, HUBER / np.maximum(np.abs(y - mean), 1e-9))
        mean = (pull * y).sum(0) / pull.sum(0)
    return mean * decided / (decided + HABIT_WEIGHT) * confidence


def _ridge(x, y, w, confidence):
    design = _expand(x)
    penalty = np.eye(WIDTH) * RIDGE
    penalty[0, 0] = RIDGE_INTERCEPT
    weighted = design * w[:, None]
    return np.linalg.solve(weighted.T @ design + penalty, weighted.T @ y) * confidence


class Model:
    """Three layers, each on what the one above left, and a gate by what is near the photo."""

    def __init__(self, habit, beta, x, y, w, session, camera, cameras):
        self.habit, self.beta, self.x, self.y, self.w = habit, beta, x, y, w
        self.session, self.camera, self.cameras = session, camera, cameras
        self._usual = None  # the usual density, found at the first prediction

    def _near(self, q, cameras):
        """(weighted residual of the similar photos, how much is near) for each query."""
        out, support = np.zeros((len(q), 6)), np.zeros(len(q))
        if not len(self.w):
            return out, support
        _, column = np.unique(self.session, return_inverse=True)
        by_session = np.eye(column.max() + 1)[column.reshape(-1)]
        points = self.x / SCALE
        known = np.array(self.cameras)[self.camera]
        for start in range(0, len(q), CHUNK):
            part = q[start : start + CHUNK] / SCALE
            d2 = (
                (part**2).sum(1)[:, None] + (points**2).sum(1) - 2 * part @ points.T
            ) / points.shape[1]
            close = np.exp(-np.maximum(d2, 0.0) / BANDWIDTH**2) * self.w
            support[start : start + CHUNK] = close.sum(1)
            other = np.array(cameras[start : start + CHUNK])[:, None] != known[None]
            close = close * np.where(other, OTHER_CAMERA, 1.0)
            total = close.sum(1)
            per = close @ by_session
            effective = total**2 / np.maximum((per**2).sum(1), 1e-300)
            trust = total / (total + NEAR_WEIGHT) * effective / (effective + NEAR_SESSIONS)
            mean = (close @ self.y) / np.maximum(total, 1e-300)[:, None]
            out[start : start + CHUNK] = mean * trust[:, None]
        return out, support

    def _density(self, points):
        """Weight of the examples right around each point (in SCALE units)."""
        known = self.x / SCALE
        out = np.zeros(len(points))
        for start in range(0, len(points), CHUNK):
            part = points[start : start + CHUNK]
            d2 = (part**2).sum(1)[:, None] + (known**2).sum(1) - 2 * part @ known.T
            close = np.exp(-np.maximum(d2, 0.0) / known.shape[1] / NEIGHBOURHOOD**2)
            out[start : start + CHUNK] = close @ self.w
        return out

    def _familiar(self, x):
        """0 to 1: whether photos like these are among what was learned from."""
        if self._usual is None:
            step = max(1, math.ceil(len(self.w) / REFERENCES))
            self._usual = float(np.median(self._density(self.x[::step] / SCALE)))
        share = self._density(x / SCALE) / max(self._usual, 1e-300)
        return np.clip((share - SPARSE) / (DENSE - SPARSE), 0.0, 1.0)

    def _predict(self, x, cameras):
        """Features already extracted; limits applied."""
        if not len(x) or not len(self.w):
            return np.zeros((len(x), 6))
        near, support = self._near(x, [_camera_key(c) for c in cameras])
        inside = np.clip(x, self.x.min(0), self.x.max(0))  # never extrapolate
        total = self.habit + _expand(inside) @ self.beta + near
        enough = np.clip((support - ALONE) / (GATE - ALONE), 0.0, 1.0)
        total = total * (enough * self._familiar(x))[:, None]
        return _bounded(total, x)

    def predict(self, measures, cameras) -> np.ndarray:
        """(n, 6) change over the pure automatic; exactly zero where there is no evidence."""
        out = np.zeros((len(measures), 6))
        known = [(i, f[0]) for i, m in enumerate(measures) if (f := _features(m)) is not None]
        if known:
            rows = [i for i, _ in known]
            out[rows] = self._predict(np.array([x for _, x in known]), [cameras[i] for i in rows])
        return out

    def to_dict(self) -> dict:
        return {
            "formato": FORMAT,
            "habito": self.habit.tolist(),
            "regressao": self.beta.tolist(),
            "x": self.x.tolist(),
            "y": self.y.tolist(),
            "peso": self.w.tolist(),
            "ensaio": self.session.tolist(),
            "camera": self.camera.tolist(),
            "cameras": list(self.cameras),
        }

    @classmethod
    def from_dict(cls, raw) -> "Model":
        """ValueError for anything damaged or of another format."""
        bad = ValueError("Perfil aprendido danificado ou de outra versão")
        keys = {"formato", "habito", "regressao", "x", "y", "peso", "ensaio", "camera", "cameras"}
        if type(raw) is not dict or set(raw) != keys:
            raise bad
        if type(raw["formato"]) is not int or raw["formato"] != FORMAT:
            raise bad
        rows, cameras = raw["peso"], raw["cameras"]
        if type(rows) is not list or len(rows) > PROTOTYPES:
            raise bad
        if type(cameras) is not list or any(
            type(c) is not str or len(c) != 8 or set(c) - set("0123456789abcdef") for c in cameras
        ):
            raise bad

        def array(value, shape):
            if type(value) is not list:
                raise bad
            try:
                out = np.array(value)
            except (ValueError, TypeError, OverflowError):
                raise bad from None
            if not len(value):
                out = out.reshape(shape).astype(np.float64)
            if out.shape != shape or out.dtype.kind not in "if" or not np.isfinite(out).all():
                raise bad
            return out

        def index(value, limit):
            out = array(value, (m,))
            if m and (out != np.round(out)).any() or ((out < 0) | (out >= limit)).any():
                raise bad
            return out.astype(np.int64)

        m = len(rows)
        model = cls(
            array(raw["habito"], (6,)).astype(np.float64),
            array(raw["regressao"], (WIDTH, 6)).astype(np.float64),
            array(raw["x"], (m, 6)).astype(np.float64),
            array(raw["y"], (m, 6)).astype(np.float64),
            array(raw["peso"], (m,)).astype(np.float64),
            index(raw["ensaio"], 1_000_000),
            index(raw["camera"], len(cameras)),
            list(cameras),
        )
        if (model.w < 0).any():
            raise bad
        return model


def _empty():
    none = np.zeros((0, 6))
    nothing = np.zeros(0, dtype=np.int64)
    return Model(np.zeros(6), np.zeros((WIDTH, 6)), none, none, np.zeros(0), nothing, nothing, [])


def fit(blocks, cancel=None) -> Model:
    """Train on `blocks`, all earlier than what is to be predicted."""
    _check(cancel)
    if not blocks:
        return _empty()
    count = len(blocks)
    x = np.concatenate([b.cells[0] for b in blocks])
    y = np.concatenate([b.cells[1] for b in blocks])
    recency = [max(RECENCY_FLOOR, 0.5 ** ((count - 1 - i) / HALF_LIFE)) for i in range(count)]
    w = np.concatenate([b.cells[2] * r for b, r in zip(blocks, recency, strict=True)])
    session = np.concatenate([np.full(len(b.cells[2]), i) for i, b in enumerate(blocks)])
    keys = [_camera_key(c) for b in blocks for c in b.cells[3]]
    cameras, camera = np.unique(keys, return_inverse=True)
    camera = camera.reshape(-1)
    step = CELL
    while len(w) > PROTOTYPES and step < CELL * 64:
        _check(cancel)
        step *= 2
        x, y, w, pair = _condense(x, y, w, session * len(cameras) + camera, step)
        session, camera = pair // len(cameras), pair % len(cameras)
    if len(w) > PROTOTYPES:  # thousands of sessions: the most recent ones stay
        x, y, w = x[-PROTOTYPES:], y[-PROTOTYPES:], w[-PROTOTYPES:]
        session, camera = session[-PROTOTYPES:], camera[-PROTOTYPES:]
    sessions = sum(b.decided > 0 for b in blocks)
    confidence = sessions / (sessions + FEW_SESSIONS)
    decided = sum(b.decided * r for b, r in zip(blocks, recency, strict=True))
    habit = _habit(y, w, decided, confidence).round(6)
    rest = y - habit
    beta = _ridge(x, rest, w, confidence).round(6)
    _check(cancel)
    rest = rest - _expand(x) @ beta
    return Model(
        habit,
        beta,
        x.round(5),
        rest.round(5),
        w.round(5),
        session,
        camera,
        [str(c) for c in cameras],
    )


CANDIDATES = [("camadas", fit)]


def _bounded(delta, x):
    """Limit per control (Warmth halved on stage or strong colour) and zero for tiny values."""
    careful = (x[:, 1] >= tone.STAGE_MIN) | (np.abs(x[:, 4:6]).max(1) >= STRONG_COLOUR)
    limits = np.tile(LIMITS, (len(delta), 1))
    limits[careful, 5] /= 2
    out = np.clip(delta, -limits, limits)
    return np.where(np.abs(out) < TINY, 0.0, out)


def coherent(deltas, measures=None) -> np.ndarray:
    """Photos of one group: half way to the median and never further than GROUP_SPREAD.

    A control a photo had no change in stays without one; with the `measures` of each photo,
    its own limits apply again.
    """
    x = None
    if measures is not None:
        x = np.array([(f or (np.zeros(6),))[0] for f in map(_features, measures)])
    return _coherent(np.asarray(deltas, dtype=np.float64), x)


def _coherent(deltas, x=None):
    if not len(deltas):
        return deltas.copy()
    middle = np.median(deltas, axis=0)
    out = middle + np.clip((deltas - middle) / 2, -GROUP_SPREAD, GROUP_SPREAD)
    out = np.where(deltas == 0.0, 0.0, out)
    return out if x is None else _bounded(out, x)


# --- proof -------------------------------------------------------------------------------------


def _members(groups):
    members = {}
    for index, group in enumerate(groups):
        members.setdefault(group, []).append(index)
    return members


def _errors(model, block):
    predicted = model._predict(block.x, block.cameras)
    out = predicted.copy()
    for rows in _members(block.groups).values():
        out[rows] = _coherent(predicted[rows], block.x[rows])
    return np.abs(out - block.y) @ ERROR_WEIGHTS


def _worse(candidate, pure):
    return candidate > pure * 1.08 + 0.02


def _harmed(block, pure, mine):
    """[(where, pure error, error)] of her groups of photos the model made worse in a session
    where it helped most of the rest. When the whole session got worse her taste moved, which
    is not about one kind of photo."""
    rows, helped = [], 0.0
    for members in _members(block.groups).values():
        w = block.w[members]
        total = float(w.sum())
        before, after = float(pure[members] @ w) / total, float(mine[members] @ w) / total
        if after < before * 0.92:
            helped += total
        elif total >= ALIKE_WEIGHT and _worse(after, before):
            where = (w @ block.x[members]) / total / SCALE
            rows.append((where.tolist(), before, after))
    return rows if helped >= 0.5 * block.w.sum() else []


def _alike(folds, candidate):
    """The photos alike that got worse in the most sessions (two or more), or None."""
    found = [
        (number, np.array(where), before, after)
        for number, fold in enumerate(folds)
        for where, before, after in fold.get("_piores", {}).get(candidate, ())
    ]
    if not found:
        return None
    places = np.array([row[1] for row in found])
    worst = None
    for place in places:
        near = [found[i] for i in np.flatnonzero(((places - place) ** 2).mean(1) < ALIKE**2)]
        sessions = len({row[0] for row in near})
        if sessions >= 2 and (worst is None or sessions > worst["ensaios"]):
            worst = {
                "ensaios": sessions,
                "puro": float(np.mean([row[2] for row in near])),
                "candidato": float(np.mean([row[3] for row in near])),
            }
    return worst


def _situations(block, cameras):
    """Rows of the block that belong to each situation."""
    masks = {"geral": np.ones(len(block.w), dtype=bool)}
    masks.update({name: block.flags[:, i] for i, name in enumerate(_SITUATIONS)})
    own = np.array(block.cameras)
    masks.update({f"camera {n}": own == camera for n, camera in enumerate(cameras, 1)})
    return masks


def _fold(blocks, index, active=None, cutoff="", cancel=None, cameras=None):
    """Session `index` predicted only from the ones before it, as it would be used."""
    block = blocks[index]
    if cameras is None:
        cameras = list(dict.fromkeys(c for b in blocks for c in b.cameras))
    errors = {"puro": np.abs(block.y) @ ERROR_WEIGHTS}
    harmed = {}
    for number, (_, train) in enumerate(CANDIDATES):
        errors[number] = _errors(train(blocks[:index], cancel=cancel), block)
        harmed[number] = _harmed(block, errors["puro"], errors[number])
    if active is not None and block.order > cutoff:
        errors["ativo"] = _errors(active, block)
    situations = {}
    for name, mask in _situations(block, cameras).items():
        weight = block.w[mask].sum()
        if weight > 0:
            situations[name] = {
                key: float((e[mask] * block.w[mask]).sum() / weight) for key, e in errors.items()
            }
    situations["_piores"] = harmed
    return situations


def _metrics(folds) -> dict:
    """Aggregate the folds (the last FOLDS); every session counts the same."""
    folds = [f for f in folds if "geral" in f][-FOLDS:]
    result = {
        "ensaios": len(folds),
        "modelo": 0,
        "puro": 0.0,
        "candidato": 0.0,
        "ganho": 0.0,
        "ganho_ep": 0.0,
        "fracao": 0.0,
        "situacoes": {},
        "ativo": None,
    }
    if not folds:
        return result
    overall = [f["geral"] for f in folds]
    means = [np.mean([e[n] for e in overall]) for n in range(len(CANDIDATES))]
    best = int(np.argmin(means))
    pure = np.array([e["puro"] for e in overall])
    mine = np.array([e[best] for e in overall])
    gain = pure - mine
    spread = float(gain.std(ddof=1) / math.sqrt(len(gain))) if len(gain) > 1 else math.inf
    ratio = float(gain.mean()) / max(spread, 1e-9)
    result.update(
        modelo=best,
        puro=float(pure.mean()),
        candidato=float(mine.mean()),
        ganho=float(gain.mean()),
        ganho_ep=float(np.clip(ratio, -1e6, 1e6)),
        fracao=float((gain > 0).mean()),
    )
    for name in sorted({name for f in folds for name in f if not name.startswith("_")}):
        rows = [f[name] for f in folds if name in f]
        result["situacoes"][name] = {
            "ensaios": len(rows),
            "puro": float(np.mean([r["puro"] for r in rows])),
            "candidato": float(np.mean([r[best] for r in rows])),
        }
    alike = _alike(folds, best)
    if alike is not None:
        result["situacoes"]["parecidas"] = alike
    rows = [e for e in overall if "ativo" in e]
    if rows:
        result["ativo"] = {
            "ensaios": len(rows),
            "erro": float(np.mean([r["ativo"] for r in rows])),
            "puro": float(np.mean([r["puro"] for r in rows])),
            "candidato": float(np.mean([r[best] for r in rows])),
            "piores": sum(r["ativo"] > r["puro"] for r in rows),
        }
    return result


def evaluate(blocks, active=None, cutoff="", cancel=None) -> dict:
    """Each session (from the third) predicted from the earlier ones. Numbers only."""
    cameras = list(dict.fromkeys(c for b in blocks for c in b.cameras))
    folds = []
    for index in range(2, len(blocks))[-FOLDS:]:
        _check(cancel)
        folds.append(_fold(blocks, index, active, cutoff, cancel, cameras))
    return _metrics(folds)


def decide(metrics) -> str:
    """ "promover" the candidate, "voltar" from a failing active profile, or "manter"."""
    active = metrics["ativo"]
    pure, gain = metrics["puro"], metrics["ganho"]
    harmed = any(
        s["ensaios"] >= 2 and _worse(s["candidato"], s["puro"])
        for s in metrics["situacoes"].values()
    )
    if (
        metrics["ensaios"] >= 4
        and gain >= max(0.015, 0.08 * pure)
        and metrics["fracao"] >= 0.7
        and metrics["ganho_ep"] >= 2.2
        and not harmed
        and (active is None or active["candidato"] < active["erro"])
    ):
        return "promover"
    if (
        active is not None
        and active["ensaios"] >= 2
        and active["erro"] - active["puro"] > 0.01
        and active["piores"] * 2 > active["ensaios"]
    ):
        return "voltar"
    return "manter"


# --- applying ----------------------------------------------------------------------------------


def personalize(thumb, controls, delta, iso, review=()):
    """(controls with the learned change and the highlight protection, what was really added)."""
    values = _vector(delta) if isinstance(delta, dict) else np.asarray(delta, dtype=np.float64)
    nothing = copy.deepcopy(controls), dict.fromkeys(CONTROLS, 0.0)
    if not values.any():
        return nothing
    old = controls6(controls)
    for factor in (1.0, 0.5, 0.25):
        out = copy.deepcopy(controls)
        for key, change in zip(CONTROLS, values * factor, strict=True):
            if change:
                limit = tone.MANUAL_EV_LIMIT if key == "exposure_ev" else 1.0
                out[key] = tone.r4(tone.clamp(old[key] + change, -limit, limit))
        if out.get("exposure_ev") != controls.get("exposure_ev"):
            out["denoise"], out["sharpen"] = tone.noise(iso, out["exposure_ev"])
        fitted = tone.fit(thumb, {"controls": out, "review": list(review)}, iso)
        if tone.REVIEW_FIT_LIMIT in fitted["review"] and tone.REVIEW_FIT_LIMIT not in review:
            continue
        out = fitted["controls"]
        new = controls6(out)
        return out, {key: tone.r4(new[key] - old[key]) for key in CONTROLS}
    return nothing


# --- the open session --------------------------------------------------------------------------


def session_adaptation(records, measures, cameras, applied):
    """Total change (n, 6) for untouched photos from her decisions in this session, or None."""
    acted = [r for r in records if r.origin in ACTED]
    acted = [(r, f) for r in acted if (f := _features(r.measures)) is not None]
    if not acted:
        return None
    photos = [r for r, _ in acted]
    x = np.array([f[0] for _, f in acted])
    residual = np.array([_vector(r.final) - _vector(r.base) - _vector(r.applied) for r in photos])
    residual = np.clip(residual, -2 * LIMITS, 2 * LIMITS)
    members = _members(units(photos, bursts=True))  # one per copy and per burst
    if len(members) < DECISIONS:
        return None
    ux = np.array([x[rows].mean(0) for rows in members.values()])
    uy = np.array([residual[rows].mean(0) for rows in members.values()])
    count = len(members)
    mean = uy.mean(0)
    error = uy.std(0, ddof=1) / math.sqrt(count)
    # six controls are tried at once: noise alone must rarely pass in any of them
    needed = _STUDENT[max(k for k in _STUDENT if k <= count - 1)]
    agrees = (np.abs(mean) >= 0.03) & (np.abs(mean) > needed * error)
    if not agrees.any():
        return None
    total = np.array([_vector(a) if isinstance(a, dict) or a is None else a for a in applied])
    total = total.reshape(len(measures), 6).astype(np.float64)
    cameras_known = [{photos[i].camera for i in rows} for rows in members.values()]
    for index, measured in enumerate(measures):
        features = _features(measured)
        if features is None:
            continue
        query = np.array(features[0])
        d2 = (((ux - query) / SCALE) ** 2).mean(1)
        close = np.exp(-d2 / SESSION_BANDWIDTH**2)
        support = close.sum()
        close = close * np.array(
            [1.0 if cameras[index] in known else OTHER_CAMERA for known in cameras_known]
        )
        if close.sum() <= 0:
            continue
        local = close @ uy / close.sum()
        gate = min(support / SESSION_GATE, 1.0) * count / (count + 1)
        change = np.where(agrees, local * gate, 0.0)
        change = np.where(np.abs(change) < TINY, 0.0, change)
        if change.any():
            total[index] = _bounded((total[index] + change)[None], query[None])[0]
    return total


def corrections_by_session(records):
    """[(order, photos she corrected per 100, photos)] in time order."""
    sessions = {}
    for r in records:
        photos = sessions.setdefault((r.order, r.session), {})
        moved = np.abs(_vector(r.final) - _vector(r.base) - _vector(r.applied)).max() > 1e-3
        corrected = r.origin in ("individual", "copia", "correcao") and bool(moved)
        photos[r.source] = photos.get(r.source, False) or corrected
    return [
        (order, round(100.0 * sum(photos.values()) / len(photos), 1), len(photos))
        for (order, _), photos in sorted(sessions.items())
    ]
