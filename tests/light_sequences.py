"""F31: deterministic synthetic sequences of measurements and the comparison of group rules.

Every sequence knows the true light: `truth` is the set of paths that start a new light inside a
camera's sequence, and `light` is the noiseless level (EV) of each frame. Synthetic numbers only;
nothing here proves behaviour under real light.
"""

import itertools
import math
from datetime import datetime, timedelta

import numpy as np

from fotolote import groups

CONDITIONS = (
    "estavel",
    "estavel_sem_ev",
    "palco_colorido",
    "quadra",
    "flash",
    "nuvens",
    "anoitecer",
    "salto",
    "salto_moderado",
    "saltos_curtos",
    "sala_aba",
    "pausa",
    "sem_horario",
    "poucas",
    "contraluz",
    "duas_cameras",
)
# conditions whose light does not change: every split inside them is an extra one
STABLE = ("estavel", "estavel_sem_ev", "palco_colorido", "quadra", "flash", "saltos_curtos")
DEV_SEEDS = tuple(range(8))
PROOF_SEEDS = tuple(range(1000, 1012))
TOLERANCE = 2  # photos of the same camera between a proposed and a true boundary
VARIANTS = ("atual", "persistente", "ampla", "unir")
EPOCH = datetime(2026, 1, 1, 9, 0, 0)


class Shoot:
    """One sequence being built, camera by camera."""

    def __init__(self, rng, noise, chroma_noise, odd):
        self.rng, self.noise, self.chroma_noise, self.odd = rng, noise, chroma_noise, odd
        self.items, self.features, self.light = [], {}, {}
        self.truth = set()
        self.clock = {}
        self.settings = {}
        self.count = 0

    def frame(
        self,
        level,
        colour=(0.0, 0.0),
        *,
        camera="Z 6",
        flash=False,
        backlight=0.02,
        subject_ev=0.3,
        ev=True,
        timed=True,
        new_light=False,
        bias=(0.0, 0.0),
        wait=None,
    ):
        rng = self.rng
        self.count += 1
        path = f"f{self.count:05}.jpg"
        self.clock[camera] = self.clock.get(camera, 0.0) + (
            float(rng.uniform(3, 20)) if wait is None else wait
        )
        stop = self.settings.get(camera, 0.0)
        if ev and rng.random() < 0.04:  # the photographer moves the exposure; the light does not
            stop = float(np.clip(stop + rng.choice([-1 / 3, 1 / 3]), -1.0, 1.0))
            self.settings[camera] = stop
        measured = level + rng.normal(0, self.noise)
        if rng.random() < self.odd:  # framing: a window, a dark costume, the floor
            measured += rng.choice([-1.0, 1.0]) * rng.uniform(1.0, 2.0)
        cast = np.array(colour) + np.array(bias) + rng.normal(0, self.chroma_noise, 2)
        subject = subject_ev + rng.normal(0, 0.2)
        if flash:
            measured += rng.uniform(1.8, 3.0)
            cast = 0.2 * cast + rng.normal(0, 0.03, 2)
            subject += 0.8
        aperture, iso, base = 2.8, 1600, 1 / 500
        time = base * 2**stop
        q50 = min(max(2**measured * time * iso / 100 / aperture**2, 1e-4), 1.0)
        capture = None
        if timed:
            capture = (EPOCH + timedelta(seconds=int(self.clock[camera]))).strftime(
                "%Y:%m:%d %H:%M:%S"
            )
        self.items.append({"path": path, "camera": camera, "capture": capture, "kind": "jpeg"})
        self.features[path] = {
            "scene_ev": round(math.log2(q50 * aperture**2 / (time * iso / 100)), 4) if ev else None,
            "q50": round(q50, 4),
            "chroma": [round(float(c), 4) for c in cast],
            "flash": bool(flash),
            "subsec": None,
            "iso": iso if ev else None,
            "time": time if ev else None,
            "aperture": aperture if ev else None,
            "subject": round(min(q50 * 2**subject, 1.0), 4),
            "backlight": round(float(np.clip(backlight + rng.normal(0, 0.02), 0, 1)), 4),
        }
        self.light[path] = float(level)
        if new_light:
            self.truth.add(path)
        return path


def sequence(condition, seed, proof=None):
    """(items, features, truth, light) of one condition; the same arguments give the same data."""
    proof = seed >= 1000 if proof is None else proof
    rng = np.random.default_rng([CONDITIONS.index(condition), seed])
    noise = float(rng.uniform(0.30, 0.65) if proof else rng.uniform(0.35, 0.55))
    chroma = float(rng.uniform(0.04, 0.10) if proof else rng.uniform(0.05, 0.08))
    odd = float(rng.uniform(0.02, 0.09) if proof else rng.uniform(0.03, 0.07))
    shoot = Shoot(rng, noise, chroma, odd)
    size = int(rng.integers(150, 301))
    level = float(rng.uniform(2.0, 4.5))  # low enough for q50 not to reach white after a jump
    colour = (float(rng.uniform(-0.3, 0.3)), float(rng.uniform(-0.3, 0.3)))

    def run(count, lv=level, col=colour, *, new=False, **kw):
        for n in range(count):
            shoot.frame(lv, col, new_light=new and n == 0, **kw)

    if condition == "estavel":
        run(size)
    elif condition == "estavel_sem_ev":
        run(size, ev=False)
    elif condition == "palco_colorido":
        swing = float(rng.uniform(0.18, 0.32))
        hold, phase = 0, 0
        for _ in range(size):
            if hold <= 0:
                hold, phase = int(rng.integers(1, 4)), int(rng.integers(0, 3))
            hold -= 1
            angle = 2 * math.pi * phase / 3
            tint = (colour[0] + swing * math.cos(angle), colour[1] + swing * math.sin(angle))
            shoot.frame(level + float(rng.normal(0, 0.2)), tint)
    elif condition == "quadra":
        for n in range(size):
            lamps = 0.12 * math.sin(n / 3.1)  # flicker of the gym lamps
            shoot.frame(level + float(rng.normal(0, 0.25)), (colour[0] + lamps, colour[1] - lamps))
    elif condition == "flash":
        burst = 0
        for n in range(size):
            if not burst and n > 4 and rng.random() < 0.06:
                burst = int(rng.integers(1, 4))
            shoot.frame(level, colour, flash=burst > 0)
            burst = max(burst - 1, 0)
    elif condition == "nuvens":
        period = float(rng.uniform(90, 160))
        for n in range(size):
            wave = math.sin(2 * math.pi * n / period)
            shoot.frame(level + 0.8 * wave, (colour[0] + 0.08 * wave, colour[1] - 0.08 * wave))
    elif condition == "anoitecer":
        fall = float(rng.uniform(3.5, 5.0))
        for n in range(size):
            step = n / (size - 1)
            shoot.frame(level - fall * step, (colour[0] - 0.4 * step, colour[1] + 0.4 * step))
    elif condition in ("salto", "salto_moderado"):
        lv, col = level, colour
        for part in range(int(rng.integers(3, 6))):
            if part:
                sign = 1 if rng.random() < 0.5 else -1
                if abs(lv - level) > 1:  # back towards the first light, never drifting to white
                    sign = -1 if lv > level else 1
                if condition == "salto_moderado":
                    lv += sign * float(rng.uniform(1.6, 1.9))
                elif rng.random() < 0.6:
                    lv += sign * float(rng.uniform(2.2, 3.2))
                else:
                    col = (col[0] + sign * float(rng.uniform(0.4, 0.6)), col[1])
            run(int(rng.integers(12, 60)), lv, col, new=bool(part))
    elif condition == "saltos_curtos":
        short, sign = 0, 1
        for n in range(size):
            if not short and n > 4 and rng.random() < 0.05:
                short, sign = int(rng.integers(1, 3)), 1 if rng.random() < 0.5 else -1
            shoot.frame(level + (2.5 * sign if short else 0.0), colour)
            short = max(short - 1, 0)
    elif condition == "sala_aba":
        other = level + float(rng.choice([-1, 1]) * rng.uniform(2.0, 3.0))
        tint = (colour[0] + float(rng.uniform(0.2, 0.4)), colour[1])
        run(int(rng.integers(20, 60)))
        run(int(rng.integers(6, 50)), other, tint, new=True)
        run(int(rng.integers(20, 60)), new=True)
    elif condition == "pausa":
        run(int(rng.integers(20, 80)))
        shoot.frame(level, colour, wait=float(rng.uniform(1900, 4000)), new_light=True)
        run(int(rng.integers(20, 80)))
    elif condition == "sem_horario":
        missing = 1.0 if seed % 2 else 0.15
        other = level - 2.8
        for n in range(size):
            shoot.frame(level, colour, timed=rng.random() >= missing)
        for n in range(size // 3):
            shoot.frame(other, colour, timed=missing < 1.0, new_light=n == 0)
        if missing < 1.0:  # the untimed frames go to the end of the order, by name
            untimed = {i["path"] for i in shoot.items if i["capture"] is None}
            order = [i["path"] for i in shoot.items if i["capture"]] + sorted(untimed)
            shoot.truth = {
                b for a, b in itertools.pairwise(order) if shoot.light[a] != shoot.light[b]
            }
    elif condition == "poucas":
        count = seed % 4 + 1
        change = count > 2 and seed % 8 >= 4
        for n in range(count):
            late = change and n >= count - 1
            shoot.frame(level - 3.0 if late else level, colour, new_light=late)
    elif condition == "contraluz":
        for part in range(int(rng.integers(4, 8))):
            against = part % 2 == 1
            run(
                int(rng.integers(8, 30)),
                level + (float(rng.uniform(0.6, 1.0)) if against else 0.0),
                new=bool(part),
                backlight=0.45 if against else 0.03,
                subject_ev=-1.6 if against else 0.3,
            )
    elif condition == "duas_cameras":
        bias = (float(rng.uniform(0.08, 0.16)), -float(rng.uniform(0.05, 0.12)))
        later = level - 2.8
        half = size // 2
        seen = set()
        for n in range(size):
            camera = "Z 9" if rng.random() < 0.45 else "Z 6"
            changed = n >= half
            shoot.frame(
                later if changed else level,
                colour,
                camera=camera,
                bias=bias if camera == "Z 9" else (0.0, 0.0),
                new_light=changed and camera not in seen,
                wait=0.0,
            )
            if changed:
                seen.add(camera)
            for name in ("Z 6", "Z 9"):  # one shared clock
                shoot.clock[name] = shoot.clock[camera] + float(rng.uniform(1, 6))
    else:
        raise ValueError(condition)
    return shoot.items, shoot.features, shoot.truth, shoot.light


def as_groups(streams, boundaries):
    """Groups in screen order, the input of `join_similar`."""
    starts, result = set(boundaries), []
    for stream in streams:
        for n, path in enumerate(stream["order"]):
            if not n or path in starts:
                result.append(
                    {"id": path, "members": [], "camera": stream["camera"], "fixed_start": False}
                )
            result[-1]["members"].append(path)
    return result


def apply_unions(current, unions):
    """The groups after the unions are applied, as the session would store them."""
    owner = {gid: n for n, union in enumerate(unions) for gid in union["ids"]}
    done, result = set(), []
    for group in current:
        n = owner.get(group["id"])
        if n is None:
            result.append(group)
            continue
        if n in done:
            continue
        done.add(n)
        union = unions[n]
        parts = [g for g in current if g["id"] in union["ids"]]
        cameras = {g["camera"] for g in parts}
        result.append(
            {
                "id": union["ids"][0],
                "members": list(union["members"]),
                "camera": cameras.pop() if len(cameras) == 1 else None,
                "fixed_start": parts[0]["fixed_start"],
            }
        )
    return result


def split(variant, items, features):
    """(streams, list of groups as lists of paths) of one variant."""
    by_path = {i["path"]: i for i in items}
    streams = groups.order(items, features)
    rule = {"persistente": "propose_persistent", "ampla": "propose_broad"}.get(variant, "propose")
    boundaries = []
    for stream in streams:
        boundaries += getattr(groups, rule)(stream, by_path, features)[0]
    current = as_groups(streams, boundaries)
    if variant == "unir":
        current = apply_unions(current, groups.join_similar(current, by_path, features))
    return streams, [g["members"] for g in current]


def evaluate(streams, parts, truth, light):
    """Counts of one sequence; boundaries are compared by position inside each camera."""
    starts = {p[0] for p in parts}
    found = missed = extra = 0
    for stream in streams:
        order = stream["order"]
        real = [n for n, p in enumerate(order) if n and p in truth]
        proposed = [n for n, p in enumerate(order) if n and p in starts]
        free = list(proposed)
        for position in real:
            near = [n for n in free if abs(n - position) <= TOLERANCE]
            if near:
                free.remove(min(near, key=lambda n: (abs(n - position), n)))
                found += 1
            else:
                missed += 1
        extra += len(free)
    spans = [max(light[p] for p in part) - min(light[p] for p in part) for part in parts]
    return {
        "photos": sum(len(p) for p in parts),
        "sizes": [len(p) for p in parts],
        "found": found,
        "missed": missed,
        "extra": extra,
        "span": max(spans, default=0.0),
    }


def summarize(rows):
    photos = sum(r["photos"] for r in rows)
    sizes = [s for r in rows for s in r["sizes"]]
    found, missed, extra = (sum(r[k] for r in rows) for k in ("found", "missed", "extra"))
    return {
        "photos": photos,
        "groups_per_100": round(100 * len(sizes) / photos, 1),
        "median_size": float(np.median(sizes)),
        "singletons": sum(s == 1 for s in sizes),
        "found": found,
        "missed": missed,
        "extra": extra,
        "precision": round(found / (found + extra), 2) if found + extra else None,
        "recall": round(found / (found + missed), 2) if found + missed else None,
        "span": round(max(r["span"] for r in rows), 1),
    }


def compare(seeds, variants=VARIANTS, conditions=CONDITIONS):
    """{condition: {variant: summary}}."""
    table = {}
    for condition in conditions:
        data = [sequence(condition, seed) for seed in seeds]
        table[condition] = {}
        for variant in variants:
            rows = []
            for items, features, truth, light in data:
                streams, parts = split(variant, items, features)
                rows.append(evaluate(streams, parts, truth, light))
            table[condition][variant] = summarize(rows)
    return table


def text(table):
    head = ("condição", "variante", "g/100", "med", "unit", "achadas", "perdidas", "extras")
    lines = ["| " + " | ".join((*head, "prec", "rec", "amplitude EV")) + " |"]
    lines.append("|" + "---|" * 11)
    for condition, rows in table.items():
        for variant, r in rows.items():
            cells = [condition, variant, r["groups_per_100"], r["median_size"], r["singletons"]]
            cells += [r["found"], r["missed"], r["extra"], r["precision"], r["recall"], r["span"]]
            lines.append("| " + " | ".join("-" if c is None else str(c) for c in cells) + " |")
    return "\n".join(lines)
