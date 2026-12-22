"""Deterministic synthetic photographers for F09: hidden styles, noise and no pictures."""

import numpy as np

from fotolote import learning

# log2 subject, dark, backlight, log2 iso/400, chroma r, chroma b
SPREAD = np.array([1.0, 0.25, 0.15, 1.5, 0.3, 0.3])
SITUATIONS = {
    "palco": (-3.3, 0.65, 0.02, 3.0, 0.5, -0.4),
    "quadra": (-2.0, 0.05, 0.05, 2.0, 0.1, -0.2),
    "contraluz": (-3.0, 0.05, 0.35, -1.0, 0.0, 0.0),
    "suave": (-1.7, 0.02, 0.05, -1.0, 0.05, -0.05),
    "externa": (-1.3, 0.02, 0.15, -2.0, -0.1, 0.1),
    "neon": (-2.6, 0.45, 0.02, 2.5, -0.7, 0.9),
}
COMMON = ("palco", "quadra", "contraluz", "suave", "externa")
# error weight per control: Exposure and Warmth 1, the others half
WEIGHTS = np.array([1.0, 0.5, 0.5, 0.5, 0.5, 1.0])
ZERO = dict.fromkeys(learning.CONTROLS, 0.0)


def delta(exp=0.0, hl=0.0, sh=0.0, wh=0.0, bl=0.0, temp=0.0):
    return np.array([exp, hl, sh, wh, bl, temp])


def vector(values):
    return np.array([(values or {}).get(key, 0.0) for key in learning.CONTROLS])


def controls(array):
    return {key: round(float(v), 4) for key, v in zip(learning.CONTROLS, array, strict=True)}


def truth(case, situation, x, progress):
    """Her preferred change over the pure automatic, before noise."""
    if case == "none":
        return delta()
    if case in ("style", "huge"):
        out = delta(exp=0.2, temp=0.08)
        out += {
            "palco": delta(exp=0.2, sh=-0.15, temp=-0.12),
            "contraluz": delta(sh=0.2, hl=0.15),
            "quadra": delta(bl=-0.1),
            "neon": delta(exp=-0.3),
        }.get(situation, delta())
        return out + delta(exp=float(np.clip(-0.12 * (x[0] + 2.2), -0.2, 0.2)))
    if case == "drift":
        level = -0.15 + 0.2 * progress if progress < 0.5 else 0.3 + 0.2 * (progress - 0.5)
        return delta(exp=level, temp=level / 2)
    if case == "rare":
        return delta(exp=-0.3, temp=-0.15) if situation == "neon" else delta(exp=0.35, temp=0.15)
    raise ValueError(case)


def measures(x):
    subject = float(2.0 ** x[0])
    return {
        "subject": subject,
        "lit50": subject,
        "dark": float(np.clip(x[1], 0.0, 1.0)),
        "backlight": float(np.clip(x[2], 0.0, 1.0)),
        "iso": round(float(400 * 2.0 ** x[3])),
        "chroma": [float(x[4]), float(x[5])],
    }


def record(session, index, x, final, *, origin="individual", applied=None, group=None, **extra):
    """One synthetic photo; `extra` overrides any field of learning.Record."""
    fields = {
        "session": f"s{session:03d}",
        "order": f"2026-{session:05d}",
        "source": f"p{session}-{index}",
        "sha": f"sha-{session}-{index}",
        "group": f"g{index // 8}" if group is None else group,
        "camera": "camera-a",
        "capture": 100.0 * index,
        "measures": measures(x),
        "base": dict(ZERO),
        "final": controls(final),
        "applied": None if applied is None else controls(applied),
        "origin": origin,
    }
    return learning.Record(**{**fields, **extra})


def sequence(case, seed, sessions=16, photos=(24, 48)):
    """[(records, situations)] per session, in time order. Same seed, same photographer."""
    rng = np.random.default_rng(seed)
    out = []
    for s in range(sessions):
        chosen = list(rng.choice(COMMON, size=rng.integers(1, 4), replace=False))
        if s % 7 == 5:
            chosen.append("neon")
        huge = case == "huge" and s == 3
        size = 500 if huge else int(rng.integers(*photos))
        offset = rng.normal(0, 0.15 if case == "none" else 0.05, 6)
        offset = offset * delta(1, 0.5, 0.5, 0.3, 0.3, 0.6)
        records, names = [], []
        for situation in chosen:
            centre = np.array(SITUATIONS[situation]) + rng.normal(0, 0.4, 6) * SPREAD
            count = max(4, size // len(chosen) // (3 if situation == "neon" else 1))
            for _ in range(count):
                x = centre + rng.normal(0, 0.35, 6) * SPREAD
                y = truth(case, situation, x, s / max(sessions - 1, 1)) + offset
                if huge:  # one huge session with the opposite taste
                    y = -truth("style", situation, x, 0) + offset
                noise = rng.normal(0, 0.2 if case == "none" else 0.07, 6)
                y = y + noise * delta(1, 0.7, 0.7, 0.5, 0.5, 0.5)
                records.append(record(s, len(records), x, y))
                names.append(situation)
        out.append((records, np.array(names)))
    return out


def flat(seq):
    return [r for records, _ in seq for r in records]


def error(predicted, records):
    """Mean weighted distance to what she would deliver (base is zero in these sequences)."""
    target = np.array([vector(r.final) - vector(r.base) for r in records])
    return float((np.abs(predicted - target) @ WEIGHTS).mean())


def predict(model, records):
    return model.predict([r.measures for r in records], [r.camera for r in records])


# F09-REPARO2-BEGIN: a scene with the opposite taste inside sessions she treats one way
def rare_scene(scene, every, seed, sessions=19, share=12):
    """(history, test photos): the rare `scene` appears each `every` sessions (0: never)."""
    rng = np.random.default_rng(seed)

    def one(session, scenes, counts):
        out = []
        for name, count in zip(scenes, counts, strict=True):
            centre = np.array(SITUATIONS[name]) + rng.normal(0, 0.4, 6) * SPREAD
            for _ in range(count):
                x = centre + rng.normal(0, 0.35, 6) * SPREAD
                want = delta(exp=-0.3, temp=-0.15) if name == scene else delta(exp=0.35, temp=0.15)
                want = want + rng.normal(0, 0.07, 6) * delta(1, 0.7, 0.7, 0.5, 0.5, 0.5)
                out.append(record(session, len(out), x, want))
        return out

    common = [name for name in COMMON if name != scene]
    history = []
    for s in range(sessions):
        chosen = list(rng.choice(common, size=rng.integers(1, 3), replace=False))
        counts = [30 // len(chosen)] * len(chosen)
        if every and s % every == every - 1:
            chosen.append(scene)
            counts.append(share)
        history += one(s, chosen, counts)
    return history, one(sessions, [scene], [40])


# F09-REPARO2-END
