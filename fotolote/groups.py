"""Light groups from a manifest: order per camera, propose boundaries, edit, score."""

import argparse
import copy
import hashlib
import itertools
import json
import math
import os
import sys
from datetime import datetime
from pathlib import Path
from statistics import median

import numpy as np
import rawpy
from PIL import Image

from .features import measure
from .inventory import digest, linked, portable, private_output, write_exclusive

GAP_SECONDS = 1800
EV_SCALE = 1.5
CHROMA_SCALE = 0.25
LUMA_SCALE = 2.0
POLICY = {
    "shared": ["wb", "textura", "vibração", "nitidez", "ruído"],
    "individual": ["exposição", "pretos"],
}
READ_ERRORS = (
    OSError,
    ValueError,
    SyntaxError,
    TypeError,
    Image.DecompressionBombError,
    rawpy.LibRawError,
    UserWarning,
)


def brightness(f):
    return f["scene_ev"] if f["scene_ev"] is not None else float(np.log2(max(f["q50"], 1e-4)))


def separation(a, b, scale, chroma):
    return max(abs(a - b) / scale, float(np.hypot(*chroma)) / CHROMA_SCALE)


def basis(rows):
    """Brightness of every frame on one scale: scene_ev only if all have it, else log2(q50)."""
    if all(f["scene_ev"] is not None for f in rows):
        return [f["scene_ev"] for f in rows], EV_SCALE
    return [float(np.log2(max(f["q50"], 1e-4))) for f in rows], LUMA_SCALE


def distance(a, b):
    (x, y), scale = basis([a, b])
    delta = [p - q for p, q in zip(a["chroma"], b["chroma"], strict=True)]
    return separation(x, y, scale, delta)


def moment(text):
    try:
        return datetime.strptime(text, "%Y:%m:%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def order(items, features):
    cameras = {}
    for item in items:
        cameras.setdefault(item.get("camera") or "desconhecida", []).append(item)
    streams = []
    for camera, rows in sorted(cameras.items()):
        timed = [i for i in rows if moment(i.get("capture"))]
        timed.sort(
            key=lambda i: (
                moment(i["capture"]),
                features[i["path"]].get("subsec") or "",
                portable(i["path"]),
            )
        )
        used = {i["path"] for i in timed}
        rest = sorted((i for i in rows if i["path"] not in used), key=lambda i: portable(i["path"]))
        confidence = "baixa" if rest else "normal"
        paths = [i["path"] for i in timed + rest]
        streams.append({"camera": camera, "confidence": confidence, "order": paths})
    return streams


def propose(stream, items_by_path, features):
    paths = stream["order"]
    if not paths:
        return [], {}

    def long_gap(a, b):
        x, y = moment(items_by_path[a].get("capture")), moment(items_by_path[b].get("capture"))
        return bool(x and y and (y - x).total_seconds() > GAP_SECONDS)

    def near(a, b):
        return distance(features[a], features[b]) < 1

    boundaries, exceptions, anchor = [paths[0]], {}, paths[0]
    for i in range(1, len(paths)):
        path = paths[i]
        following = paths[i + 1] if i + 1 < len(paths) else None
        if long_gap(paths[i - 1], path):
            boundaries.append(path)
        elif near(anchor, path):
            pass
        elif following and not long_gap(path, following) and near(anchor, following):
            flash = features[path].get("flash") is True
            exceptions[path] = "flash isolado" if flash else "quadro isolado"
            continue
        else:
            boundaries.append(path)
        anchor = path
    return boundaries, exceptions


def representatives(members, exceptions, features):
    pool = [m for m in members if m not in exceptions] or list(members)
    rows = [features[m] for m in pool]
    bright, scale = basis(rows)
    centre = np.median([[b, *f["chroma"]] for b, f in zip(bright, rows, strict=True)], axis=0)
    gaps = [
        separation(b, centre[0], scale, [f["chroma"][0] - centre[1], f["chroma"][1] - centre[2]])
        for b, f in zip(bright, rows, strict=True)
    ]
    typical = pool[int(np.argmin(gaps))]
    q10, q50, q90 = (float(v) for v in np.quantile(bright, [0.1, 0.5, 0.9]))
    extremes = {}
    if len(pool) >= 3:
        rank = range(len(pool))
        dark = min(rank, key=lambda i: (bright[i], -gaps[i], i))
        light = min(rank, key=lambda i: (-bright[i], -gaps[i], i))
        for name, pick in (("dark", dark), ("bright", light if light != dark else None)):
            if pick is not None and pool[pick] != typical:
                extremes[name] = pool[pick]
    spread = {"q10": round(q10, 4), "q50": round(q50, 4), "q90": round(q90, 4)}
    return {"typical": typical, "extremes": extremes, "spread": spread}


def make_groups(session, streams, boundaries, exceptions, features):
    starts, result = set(boundaries), []
    for index, stream in enumerate(streams):
        parts = []
        for path in stream["order"]:
            if path in starts or not parts:
                parts.append([])
            parts[-1].append(path)
        for members in parts:
            own = {m: exceptions[m] for m in members if m in exceptions}
            digest_id = hashlib.sha256(json.dumps([session, members[0]]).encode()).hexdigest()
            result.append(
                {
                    "id": "g" + digest_id[:8],
                    "stream": index,
                    "members": members,
                    "exceptions": own,
                    **representatives(members, own, features),
                    "confidence": stream["confidence"],
                }
            )
    return result


# F31-BEGIN
# Two rules beside `propose`, which stays the default: nothing here runs unless asked for.
# Constants were fixed on the development sequences of tests/light_sequences.py only.
WINDOW = 5  # frames looked ahead to confirm a change: one or two odd frames are not enough
UNTIMED_WINDOW = 3  # without capture times: bridge one frame at most, as `propose` does
MEMORY = 4  # accepted frames whose median is the light the next frame is compared with
JOIN_NEAR = 0.6  # distance (1 = a change for `propose`) between the medians of two groups
JOIN_SPREAD = 1.0  # brightness range of a union, in the same units (1.5 EV): no chain at dusk
JOIN_CHROMA_SPREAD = 1.6  # colour spread of a union (0.4 in log2): stage lamps swing this much
CAMERA_CHROMA = 1.2  # colour gap between two cameras in one light (0.3 in log2), own bias
SMOOTH = 7  # moving median before the range of a union: framing must not count as light
SUBJECT_LIMIT = 1.0  # EV between subject levels; F21 compensates up to 1.5
BACKLIGHT_LIMIT = 0.2  # share of bright background: more than this is another situation
SUSTAINED = 4  # from this many photos on, a small group is a light of its own, not a flicker
SHORT = 12  # a group this small, among other small ones, may be part of one flickering light
CHUNK = 12  # inside such a run any two stretches of this many frames must look alike
STEADY = 1.0  # ...that is, have medians closer than this (same units as JOIN_NEAR)
SEAM = 8  # frames on each side of a boundary that must agree
SEAM_GAP = 0.8  # ...in brightness and colour, by less than this (1 = a change for `propose`)
SEAM_OWN = 0.6  # ...unless the frames beside it are as typical of their own group as this
RUN_PHOTOS = 48  # longest run examined at once; longer lights then join pair by pair
LAST = 10.0  # score of a run of small groups: tried only when no pair or bridge is left
BRIDGED = "Flash ou foto solta no meio da mesma luz"
FLICKERING = "Grupinhos seguidos de uma luz que muda a cada poucas fotos"
SINGLE, FLASHES = 1, 3  # size of an odd group (or of a flash burst) bridged between equals


def comparable(f):
    """Whether a measurement can be compared: present and finite."""
    if not isinstance(f, dict):
        return False
    chroma, scene = f.get("chroma"), f.get("scene_ev")
    return (
        isinstance(chroma, list)
        and len(chroma) == 2
        and all(number(c) for c in chroma)
        and number(f.get("q50"))
        and (scene is None or number(scene))
    )


def gap(first, second):
    """`distance` between the medians of two lists of measurements."""
    bright, scale = basis(first + second)
    n = len(first)
    colour = [
        median(f["chroma"][axis] for f in first) - median(f["chroma"][axis] for f in second)
        for axis in (0, 1)
    ]
    return max(
        abs(median(bright[:n]) - median(bright[n:])) / scale, math.hypot(*colour) / CHROMA_SCALE
    )


def sustained_gap(first, second):
    """`gap`, also counting a change in the share of bright background (backlight)."""
    shares = [_shares(rows) for rows in (first, second)]
    extra = abs(median(shares[0]) - median(shares[1])) / BACKLIGHT_LIMIT if all(shares) else 0.0
    return max(gap(first, second), extra)


def capture_of(items_by_path, path):
    return moment(items_by_path.get(path, {}).get("capture"))


def paused(items_by_path, a, b):
    x, y = capture_of(items_by_path, a), capture_of(items_by_path, b)
    return bool(x and y and (y - x).total_seconds() > GAP_SECONDS)


def propose_persistent(stream, items_by_path, features):
    """Like `propose`, but a change counts only when the next frames confirm it."""
    paths = stream["order"]
    if not paths:
        return [], {}

    def ahead(i):
        """Frames from i that may confirm a change: same stretch, a short window."""
        timed = all(capture_of(items_by_path, p) for p in paths[max(i - 1, 0) : i + WINDOW])
        window = [paths[i]]
        for path in paths[i + 1 : i + (WINDOW if timed else UNTIMED_WINDOW)]:
            if paused(items_by_path, window[-1], path):
                break
            window.append(path)
        rows = [features[p] for p in window if comparable(features[p])]
        return [f for f in rows if f.get("flash") is not True] or rows

    def fresh(i):
        """Light of a group that starts at i: the window frames that agree with its median."""
        rows = ahead(i)
        return [f for f in rows if sustained_gap(rows, [f]) < 1]

    boundaries, exceptions, light = [paths[0]], {}, fresh(0)
    for i in range(1, len(paths)):
        path = paths[i]
        row = features[path]
        if paused(items_by_path, paths[i - 1], path):
            boundaries.append(path)
            light = fresh(i)
            continue
        if not comparable(row):
            exceptions[path] = "quadro isolado"
            continue
        if not light or sustained_gap(light, [row]) < 1:
            light = [*light, row][-MEMORY:]
            continue
        rows = ahead(i)
        flash = row.get("flash") is True
        far = sum(sustained_gap(light, [f]) >= 1 for f in rows)
        lone_flash = flash and any(f.get("flash") is not True for f in rows)
        if not lone_flash and 2 * far > len(rows) and sustained_gap(light, rows) >= 1:
            boundaries.append(path)
            light = fresh(i)
        else:
            exceptions[path] = "flash isolado" if flash else "quadro isolado"
    return boundaries, exceptions


class _Light:
    """Light of one run of photos, computed once from its members."""

    def __init__(self, members, good):
        self.members = members
        self.ok = all(p in good for p in members)
        if not self.ok:
            return
        rows = [good[p] for p in members]
        self.flash = all(f.get("flash") is True for f in rows)
        self.rows = [f for f in rows if f.get("flash") is not True] or rows
        self.chroma = np.array([f["chroma"] for f in self.rows])
        subject = [f["subject"] for f in self.rows if number(f.get("subject")) and f["subject"] > 0]
        self.subject = float(np.median(np.log2(subject))) if subject else None
        backlight = [f["backlight"] for f in self.rows if number(f.get("backlight"))]
        self.backlight = float(np.median(backlight)) if backlight else None


def _good(items_by_path, features):
    """The measurements that can be compared, checked once per photo."""
    return {p: f for p, f in features.items() if p in items_by_path and comparable(f)}


def _shares(rows):
    return [f["backlight"] for f in rows if number(f.get("backlight"))]


def _smoothed(values):
    """Moving median of SMOOTH frames, shorter at the two ends."""
    half = SMOOTH // 2
    count = len(values)
    result = np.empty(count)
    if count >= SMOOTH:
        windows = np.lib.stride_tricks.sliding_window_view(values, SMOOTH)
        result[half : count - half] = np.median(windows, axis=1)
    plain = values.tolist()
    for i in range(count):
        if i < half or i >= count - half or count < SMOOTH:
            result[i] = median(plain[max(i - half, 0) : i + half + 1])
    return result


def _same_scene(a, b):
    """Whether the subject and the background of two lights are compatible."""
    for name, limit in (("subject", SUBJECT_LIMIT), ("backlight", BACKLIGHT_LIMIT)):
        x, y = getattr(a, name), getattr(b, name)
        if x is not None and y is not None and abs(x - y) > limit:
            return False
    return True


def _hidden_change(first, second):
    """Whether the frames beside the boundary change light while the two medians agree.

    They must also stand apart from their own group: in a flickering light the few frames of a
    seam differ from each other just as often, but not in a sustained way.
    """
    tail, head = first[-SEAM:], second[:SEAM]
    if gap(tail, head) < SEAM_GAP:
        return False
    return max(gap(first, tail), gap(second, head)) >= SEAM_OWN


def _score(a, b, chroma_limit, seam=True):
    """How far apart two lights are (smaller is closer), or None when they must not join.

    `seam`: the groups follow one another, so the photos on each side of the boundary must agree
    too: a group that was already mixed may open with another light its own median hides.
    """
    bright, scale = basis(a.rows + b.rows)
    n = len(a.rows)
    level = abs(float(np.median(bright[:n])) - float(np.median(bright[n:]))) / scale
    colour = np.median(a.chroma, axis=0) - np.median(b.chroma, axis=0)
    tint = float(np.hypot(*colour)) / CHROMA_SCALE
    if level >= JOIN_NEAR or tint >= chroma_limit:
        return None
    low, high = np.quantile(_smoothed(np.array(bright)), [0.05, 0.95])
    if (high - low) / scale > JOIN_SPREAD:
        return None
    if not _same_scene(a, b):
        return None
    # the medians of two large groups may hide a change that sits right at the boundary
    tail, head = _shares(a.rows[-SEAM:]), _shares(b.rows[:SEAM])
    if tail and head and abs(float(np.median(tail) - np.median(head))) > BACKLIGHT_LIMIT:
        return None
    if seam and _hidden_change(a.rows, b.rows):
        return None
    return level + tint / 4


class _Run:
    """One group, or the union being built from several."""

    def __init__(self, ids, members, cameras, fixed, light, how=""):
        self.ids, self.members, self.cameras = ids, members, cameras
        self.fixed, self.light, self.how = fixed, light, how  # how: the reason to show, if any
        self.times = {}  # capture times by camera, found once: a run never changes


def _colour_spread_ok(light):
    centre = np.median(light.chroma, axis=0)
    radius = np.hypot(*(light.chroma - centre).T)
    return float(np.quantile(radius, 0.8)) / CHROMA_SCALE <= JOIN_CHROMA_SPREAD


def _steady(light):
    """Whether a run of small groups is one light: no two stretches of it differ."""
    bright, scale = basis(light.rows)
    values = np.column_stack(
        [np.array(bright) / scale, light.chroma / CHROMA_SCALE]
    )  # one unit is a change for `propose`
    size = min(CHUNK, len(values))
    shares = _shares(light.rows)
    if len(shares) == len(light.rows):
        lit = np.lib.stride_tricks.sliding_window_view(np.array(shares), size)
        if np.ptp(np.median(lit, axis=1)) > BACKLIGHT_LIMIT:
            return False
    stretches = np.lib.stride_tricks.sliding_window_view(values, size, axis=0)
    # one against the other: next to the median of the whole, half and half would hide a change
    middle = np.median(stretches, axis=2)
    apart = middle[:, None] - middle[None]
    if np.abs(apart[..., 0]).max() >= STEADY:
        return False
    if np.hypot(apart[..., 1], apart[..., 2]).max() >= STEADY:
        return False
    low, high = np.quantile(_smoothed(values[:, 0]), [0.05, 0.95])
    return bool(high - low <= JOIN_SPREAD) and _colour_spread_ok(light)


def _level(joint, parts):
    """No group stands apart in brightness or backlight, except a lone frame between others.

    Two places visited in turns are not a flicker: the groups that last must agree two by two,
    by the same limits as a pair.
    """
    lasting = [part.light for part in parts if len(part.light.rows) >= SUSTAINED]
    for n, a in enumerate(lasting):
        for b in lasting[n + 1 :]:
            if gap(a.rows, b.rows) >= JOIN_NEAR or not _same_scene(a, b):
                return False
    bright, scale = basis(joint.rows + [f for part in parts for f in part.light.rows])
    middle = float(np.median(bright[: len(joint.rows)]))
    start = len(joint.rows)
    for n, part in enumerate(parts):
        own = bright[start : start + len(part.light.rows)]
        start += len(own)
        if len(part.members) <= SINGLE and 0 < n < len(parts) - 1:
            continue
        share = part.light.backlight
        if share is not None and abs(share - joint.backlight) > BACKLIGHT_LIMIT:
            return False
        if abs(float(np.median(own)) - middle) / scale >= 1:
            return False
    return True


def _join_runs(runs, items_by_path, features, good, cameras, check=None):
    """Best pair (or bridge) first, until nothing else may join. Never divides.

    `check` is called often and stops everything by raising.
    """
    check = check or (lambda: None)
    times = {p: capture_of(items_by_path, p) for run in runs for p in run.members}

    def moments(run, camera=None):
        if camera not in run.times:
            run.times[camera] = [
                t
                for p in run.members
                if camera is None or _camera(items_by_path, p) == camera
                if (t := times[p])
            ]
        return run.times[camera]

    def follows(a, b):
        x, y = times[a.members[-1]], times[b.members[0]]
        return bool(x and y and 0 <= (y - x).total_seconds() <= GAP_SECONDS)

    def usable(run):
        return run.light.ok and len(run.cameras) == 1

    def key_of(parts):
        return tuple(tuple(part.ids) for part in parts)

    def score_of(a, b):
        key = key_of((a, b))
        if key not in scores:
            scores[key] = _score(a.light, b.light, JOIN_NEAR)
        return scores[key]

    def neighbours(chain):
        for i in range(len(chain) - 1):
            a, b = chain[i], chain[i + 1]
            if not (usable(a) and usable(b)) or b.fixed or not follows(a, b):
                continue
            score = score_of(a, b)
            if score is not None:
                yield score, [a, b], ""
            if i + 2 >= len(chain):
                continue
            c = chain[i + 2]
            odd = len(b.members) <= SINGLE or (b.light.ok and b.light.flash
                                              and len(b.members) <= FLASHES)  # fmt: skip
            if odd and usable(c) and not c.fixed and follows(b, c):
                score = score_of(a, c)
                if score is not None:
                    yield score + JOIN_NEAR, [a, b, c], BRIDGED

    def flickering(chain):
        """The longest stretches of small neighbouring groups that hold one steady light."""

        def small(run):
            return usable(run) and len(run.members) <= SHORT

        sizes = [len(run.members) for run in chain]
        linked = [small(b) and not b.fixed and follows(a, b) for a, b in itertools.pairwise(chain)]
        for i in range(len(chain) - 2):
            if not small(chain[i]):
                continue
            end, size = i + 1, sizes[i]
            while end < len(chain) and size + sizes[end] <= RUN_PHOTOS and linked[end - 1]:
                size += sizes[end]
                end += 1
            stretch = key_of(chain[i:end])
            if stretch not in longest:
                longest[stretch] = steady_prefix(chain[i:end])
            if longest[stretch]:
                parts, photos = longest[stretch]
                # after every pair and bridge; among runs, the longest first
                yield LAST - photos * 1e-6, parts, FLICKERING

    def steady_prefix(stretch):
        """(groups, photos) of the longest steady run that opens the stretch, or None."""
        for end in range(len(stretch), 2, -1):
            check()
            parts = stretch[:end]
            joint = _Light([p for part in parts for p in part.members], good)
            if _steady(joint) and _level(joint, parts):
                return parts, len(joint.members)
        return None

    def merge(parts, how, members=None):
        first = parts[0]
        members = members or [p for part in parts for p in part.members]
        return _Run(
            [i for part in parts for i in part.ids],
            members,
            set().union(*(part.cameras for part in parts)),
            first.fixed,
            _Light(members, good),
            how or next((part.how for part in parts if part.how), ""),
        )

    def replace(parts, new):
        where = runs.index(parts[0])
        runs[where] = new
        for part in parts[1:]:
            runs.remove(part)

    checked, scores, longest = {}, {}, {}

    def best(found):
        chosen = None
        for n, (score, parts, how) in enumerate(found):
            check()
            if chosen is None or (score, n) < chosen[0]:
                chosen = ((score, n), parts, how)
        return chosen

    def same_camera():
        for camera in sorted({c for run in runs for c in run.cameras}):
            own = [run for run in runs if camera in run.cameras]
            chain = sorted(own, key=lambda r: min(moments(r, camera), default=datetime.max))
            for score, parts, how in neighbours(chain):
                key = key_of(parts)
                if key not in checked:
                    joint = _Light([p for part in parts for p in part.members], good)
                    checked[key] = (joint, _colour_spread_ok(joint))
                if checked[key][1]:
                    yield score, parts, how
            yield from flickering(chain)

    while chosen := best(same_camera()):
        replace(chosen[1], merge(chosen[1], chosen[2]))

    # a split made by hand holds for every camera: no union spans the moment of one
    splits = [min(moments(r)) for r in runs if r.fixed and moments(r)]

    def across():
        timed = [r for r in runs if r.light.ok and len(moments(r)) == len(r.members)]
        timed.sort(key=lambda r: min(moments(r)))
        for i, a in enumerate(timed):
            for b in timed[i + 1 :]:
                if b.fixed or a.cameras & b.cameras or min(moments(b)) > max(moments(a)):
                    continue
                last = max(*moments(a), *moments(b))
                if any(min(moments(a)) < split <= last for split in splits):
                    continue
                key = ("cameras", *key_of((a, b)))
                if key not in scores:
                    scores[key] = _score(a.light, b.light, CAMERA_CHROMA, seam=False)
                score = scores[key]
                if score is not None:
                    yield score, [a, b], ""

    while cameras and (chosen := best(across())):
        parts = chosen[1]
        members = sorted(
            (p for part in parts for p in part.members),
            key=lambda p: (
                times[p],
                features[p].get("subsec") or "",
                portable(p),
            ),
        )
        replace(parts, merge(parts, "", members))
    return runs


def _camera(items_by_path, path):
    return items_by_path.get(path, {}).get("camera") or "desconhecida"


def propose_broad(stream, items_by_path, features):
    """`propose_persistent`, then neighbours with the same light become one group."""
    found, exceptions = propose_persistent(stream, items_by_path, features)
    starts, parts, good = set(found), [], _good(items_by_path, features)
    for path in stream["order"]:
        if path in starts or not parts:
            parts.append([])
        parts[-1].append(path)
    runs = [_Run([m[0]], m, {_camera(items_by_path, m[0])}, False, _Light(m, good)) for m in parts]
    joined = _join_runs(runs, items_by_path, features, good, False)
    return [run.members[0] for run in joined], exceptions


def join_similar(groups, items_by_path, features, *, cameras=False, check=None):
    """Which existing groups hold the same light and may become one; none is ever divided.

    `groups`, in screen order: {"id", "members", "camera", "fixed_start"}. A fixed start (a split
    made by hand) never joins the group before it. With `cameras`, groups of different cameras
    that overlap in time and share the light join too. `check` interrupts by raising.
    """
    ids = [g["id"] for g in groups]
    photos = [p for g in groups for p in g["members"]]
    if len(set(ids)) != len(ids) or len(set(photos)) != len(photos):
        raise ValueError("Grupos repetidos")
    good = _good(items_by_path, features)
    runs = [
        _Run(
            [g["id"]],
            list(g["members"]),
            {_camera(items_by_path, p) for p in g["members"]},
            bool(g.get("fixed_start")),
            _Light(list(g["members"]), good),
        )
        for g in groups
        if g["members"]
    ]
    result = []
    for run in _join_runs(runs, items_by_path, features, good, cameras, check):
        if len(run.ids) < 2:
            continue
        if len(run.cameras) > 1:
            reason = "Mesma luz nas duas câmeras"
        else:
            reason = run.how or "Mesma luz em grupos vizinhos"
        flashes = [p for p in run.members if features[p].get("flash") is True]
        odd = {p: "flash isolado" for p in flashes} if len(flashes) < len(run.members) else {}
        result.append(
            {
                "ids": run.ids,
                "members": run.members,
                "reason": reason,
                **representatives(run.members, odd, features),
            }
        )
    return result


# F31-END


def build(manifest, source, measured=None):
    """Groups of the selected photos. `measured` (ABERTURA): measurements already taken from the
    bytes the inventory read, by name; nothing is read again and a missing name is a failure."""
    if not isinstance(manifest, dict) or manifest.get("schema") != 1:
        raise ValueError("Manifesto incompatível")
    session = manifest["session"]
    paths = [i["path"] for i in manifest["items"]]
    if len(set(paths)) != len(paths) or len(set(manifest["selected"])) != len(manifest["selected"]):
        raise ValueError("Caminhos repetidos")
    known = {i["path"]: i for i in manifest["items"]}
    features, errors = {}, {}
    for name in manifest["selected"]:
        path = Path(name)
        item = known.get(name)
        try:
            if item is None or path.is_absolute() or ".." in path.parts:
                raise ValueError("Item inválido")
            if measured is not None:  # ABERTURA
                features[name] = measured[name]
            elif linked(source / path):
                errors[name] = "link ignorado"
            elif digest(source / path) != item["sha256"]:
                errors[name] = "fonte alterada"
            else:
                features[name] = measure(source / path, item["kind"])
        except READ_ERRORS + (KeyError,):
            errors[name] = "falha de leitura"
    items = [known[n] for n in manifest["selected"] if n in features]
    by_path = {i["path"]: i for i in items}
    streams = order(items, features)
    boundaries, exceptions = [], {}
    for stream in streams:
        found, odd = propose(stream, by_path, features)
        boundaries += found
        exceptions |= odd
    canonical = json.dumps(manifest, sort_keys=True).encode()
    return {
        "schema": 1,
        "session": session,
        "manifest_sha256": hashlib.sha256(canonical).hexdigest(),
        "revision": 0,
        "streams": streams,
        "auto": {"boundaries": boundaries, "exceptions": exceptions},
        "edits": [],
        "boundaries": list(boundaries),
        "groups": make_groups(session, streams, boundaries, exceptions, features),
        "features": features,
        "errors": errors,
        "policy": copy.deepcopy(POLICY),
    }


def number(value):
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def texts(value):
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def check(doc):
    """Reject malformed or hand-edited documents before any computation uses them."""
    keys = ("session", "streams", "auto", "edits", "boundaries", "groups", "features", "errors")
    if not isinstance(doc, dict) or doc.get("schema") != 1 or any(k not in doc for k in keys):
        raise ValueError("Documento inválido")
    ok = isinstance(doc["revision"], int) and isinstance(doc["streams"], list)
    ok = ok and isinstance(doc["features"], dict) and isinstance(doc["auto"], dict)
    ok = ok and texts(doc["boundaries"]) and isinstance(doc["groups"], list)
    ok = ok and all(isinstance(s, dict) and texts(s.get("order")) for s in doc["streams"])
    ok = ok and isinstance(doc["edits"], list) and isinstance(doc["auto"].get("exceptions"), dict)
    ok = ok and texts(doc["auto"].get("boundaries"))
    ok = ok and all(
        isinstance(g, dict)
        and texts(g.get("members"))
        and isinstance(g.get("exceptions"), dict)
        and isinstance(g.get("extremes"), dict)
        and isinstance(g.get("typical"), str)
        for g in doc["groups"]
    )
    if not ok:
        raise ValueError("Documento inválido")
    for path in (p for s in doc["streams"] for p in s["order"]):
        f = doc["features"].get(path)
        chroma = f.get("chroma") if isinstance(f, dict) else None
        scene = f.get("scene_ev") if isinstance(f, dict) else 0
        if not (
            isinstance(chroma, list)
            and len(chroma) == 2
            and all(number(c) for c in chroma)
            and number(f.get("q50"))
            and (scene is None or number(scene))
        ):
            raise ValueError("Documento inválido")


def edit(doc, op, at):
    check(doc)
    streams = doc["streams"]
    firsts = {s["order"][0] for s in streams if s["order"]}
    present = {p for s in streams for p in s["order"]}
    current = set(doc["boundaries"])
    if at not in present or op not in {"split", "merge"}:
        raise ValueError("Edição inválida")
    if op == "split" and at in current or op == "merge" and (at not in current or at in firsts):
        raise ValueError("Edição inválida")
    current = current | {at} if op == "split" else current - {at}
    new = copy.deepcopy(doc)
    new["boundaries"] = [p for s in streams for p in s["order"] if p in current]
    new["revision"] += 1
    new["edits"].append({"op": op, "at": at, "author": "humana"})
    new["groups"] = make_groups(
        doc["session"], streams, new["boundaries"], doc["auto"]["exceptions"], doc["features"]
    )
    return new


def score(doc, marks):
    check(doc)
    minutes = marks.get("minutes") if isinstance(marks, dict) else 0
    if not isinstance(marks, dict) or not texts(marks.get("boundaries")):
        raise ValueError("Marcas inválidas")
    if minutes is not None and not number(minutes):
        raise ValueError("Minutos inválidos")
    inner = {p for s in doc["streams"] for p in s["order"][1:]}
    everything = {p for s in doc["streams"] for p in s["order"]}
    marked = set(marks["boundaries"])
    if not marked <= everything:
        raise ValueError("Marca desconhecida")
    marked &= inner
    proposed = set(doc["auto"]["boundaries"]) & inner
    return {
        "matched": len(proposed & marked),
        "missed": len(marked - proposed),
        "extra": len(proposed - marked),
        "minutes": marks.get("minutes"),
    }


def destination(source, output):
    if source is not None:
        return private_output(source, output)
    local, target = Path.cwd() / "local", output.absolute()
    if ".." in target.parts or not target.is_relative_to(local) or target == local:
        raise ValueError("Destino fora de local")
    for part in (target, *target.parents):
        if part == local.parent:
            break
        if os.path.lexists(part) and linked(part):
            raise ValueError("Link no destino")
    return target


def prepare(source, output):
    """Validate the destination before any read or measurement."""
    target = destination(source, output)
    if target.suffix.lower() != ".json":
        raise ValueError("Use .json")
    if os.path.lexists(target):
        raise ValueError("Destino já existe")
    return target


def save(doc, source, output):
    """`source` is the read-only origin, or None when only `local/` must be checked."""
    target = prepare(source, output)
    try:
        write_exclusive(target, json.dumps(doc, indent=2, ensure_ascii=False, allow_nan=False))
    except FileExistsError as exc:
        raise ValueError("Destino já existe") from exc


def summary(doc):
    groups = doc["groups"]
    return {
        "groups": len(groups),
        "photos": sum(len(g["members"]) for g in groups),
        "exceptions": sum(len(g["exceptions"]) for g in groups),
        "errors": len(doc["errors"]),
        "revision": doc["revision"],
    }


def load(path):
    return json.loads(Path(path).read_text(encoding="utf8"))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="fotolote.groups")
    sub = parser.add_subparsers(dest="command", required=True)
    cmd = sub.add_parser("propose")
    cmd.add_argument("source", type=Path)
    cmd.add_argument("manifest", type=Path)
    cmd.add_argument("output", type=Path)
    for name in ("split", "merge"):
        cmd = sub.add_parser(name)
        cmd.add_argument("groups", type=Path)
        cmd.add_argument("output", type=Path)
        cmd.add_argument("--at", required=True)
    cmd = sub.add_parser("score")
    cmd.add_argument("groups", type=Path)
    cmd.add_argument("marks", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "propose":
            prepare(args.source, args.output)
            doc = build(load(args.manifest), args.source)
            save(doc, args.source, args.output)
        elif args.command == "score":
            print(json.dumps(score(load(args.groups), load(args.marks))))
            return 0
        else:
            prepare(None, args.output)
            doc = edit(load(args.groups), args.command, args.at)
            save(doc, None, args.output)
    except Exception:  # noqa: BLE001 - any failure, including malformed documents, is generic
        print("Erro: não foi possível concluir a operação.", file=sys.stderr)
        return 1
    print(json.dumps(summary(doc)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
