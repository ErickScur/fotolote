"""F53: how far the automatic edit stays from the final, one freedom at a time.

Read-only and stateless. Every step is a delta E 76 distance to the delivered final:

E1 today's automatic (the session as one group)   E2 the six controls, inside the program's range
E3 plus contrast   E4 plus tint and saturation   E5 plus a free lightness curve and colour table
E6 plus a smooth 6x6 field: what differs by region

E2 to E6 see the final of the very photo, so they are ceilings, not promised gains. Choices are
made on 256 px and measured on 512 px; E5 and E6 are fitted on half the blocks and measured on
the other half. `remendo` marks a pair where E5 leaves a compact part of the frame far behind.
"""

# F53-BEGIN
import itertools
import math
import os
import random
import struct
from collections import OrderedDict
from pathlib import Path
from xml.etree import ElementTree

import numpy as np

from photoqa import engine, pairing, style
from photoqa.adapter import PendingPair
from photoqa.batch import _build_manifest_pairs, _select_before, resolve_store
from photoqa.core import QAError
from photoqa.reference_intake import neutral

VERSION = "photoqa-ladder-v1"
ACCOUNTS = ("mediana", "media_teto")  # median without local blocks; capped mean with them
STEPS = ("E1", "E2", "E3", "E4", "E5", "E6")
CEILING = 40.0  # delta E; one wild pixel weighs no more than this in the mean
SMALL = 256
CONTROLS = ("exposure_ev", "shadows", "highlights", "whites", "blacks", "temperature")
EXTRA = {"contraste": 0.0, "matiz": 0.0, "saturacao": 1.0}  # neutral values
BOUNDS = {name: (-1.0, 1.0) for name in CONTROLS} | {
    "exposure_ev": (-3.0, 3.0),
    "contraste": (-1.0, 1.0),
    "matiz": (-20.0, 20.0),
    "saturacao": (0.0, 2.0),
}
STRIDE = {name: 0.5 for name in CONTROLS} | {"contraste": 0.5, "matiz": 4.0, "saturacao": 0.4}
FACTORS = (1.0, 0.5, 0.25, 0.1, 0.05)
PASSES = 8
# curve shapes tried again from the best answer: one descent alone stops in a side valley
CURVE = ("shadows", "highlights", "whites", "blacks")
BENDS = ((0.7, 0.0, 0.0, 0.7), (-0.7, 0.0, 0.0, -0.7))  # for the six controls alone
ENDS = ((0.0, 0.0, -1.0, 0.0), (0.0, 0.0, 1.0, 0.0))  # once something else may move too
KEPT = 32  # engine outputs a renderer remembers; each is a whole picture
PATCH_EXCESS = 3.0  # delta E a block is left above the pair's typical block
PATCH_SHARE = 0.03  # of the useful area, in such blocks, for the pair to have a patch
CURVE_NODES = 17  # L 0..100
TABLE = (5, 9, 9)  # L, a*, b*
CHROMA_REACH = 64.0
FIELD = 6
SHRINK = 8  # pixels a node needs to be trusted by half
RISE = 0.01  # delta E on 512 px above which a step is reported as having gone up
SHORTCUT = 3  # photos drawn to correct the rest of the session
SEED = 53
WORTH = 1.0  # delta E, a difference one can barely see


# ---------------------------------------------------------------- one pair


def prepare(before_blob, before_fmt, after_blob, controls):
    """The pair and its two masks, fixed before any step. `controls` is the E1 recipe."""
    pair = pairing.prepare_pair(before_blob, before_fmt, after_blob)
    recipe = engine.thumbnail_controls(controls)
    recipe["bw"] = recipe["bw"] or pair["pb"]
    target = pair["target"]
    usable, local = pairing.local_mask(pair["original"], target)
    seen = usable & pairing._usable(_picture(pair, recipe), target)
    masks = {"mediana": seen & ~local, "media_teto": seen}
    if (
        min(mask.mean() for mask in masks.values()) < pairing.MIN_VALID
        or masks["mediana"].sum() < 50
    ):
        raise PendingPair("area_valida_insuficiente")
    height, width = target.shape[:2]
    small = pairing._fit_size((width, height), min(SMALL, max(width, height)))
    pair.update(
        recipe=recipe,
        masks=masks,
        small_linear=pairing._resize(pair["base"], small, pair["box"]),
        small_target=pairing._lab(pairing._resize(target, small)),
        small_masks={
            name: pairing._resize(mask.astype(np.float32), small) > 0.99
            for name, mask in masks.items()
        },
        target_lab=pairing._lab(target),
        blocks=tuple(math.ceil(n / pairing.BLOCK) for n in (height, width)),
    )
    if min(mask.sum() for mask in pair["small_masks"].values()) < 50:
        raise PendingPair("area_valida_insuficiente")
    return pair


def _picture(pair, recipe):
    """The recipe on the common grid, the way `control_distances` draws it."""
    return pairing._resize(engine.apply(pair["base"], recipe), pair["grid"], pair["box"])


def _places(mask, blocks):
    """(u, v, half) of every masked pixel: relative position and block parity."""
    rows, cols = np.nonzero(mask)
    u = (cols + 0.5) / mask.shape[1]
    v = (rows + 0.5) / mask.shape[0]
    half = ((v * blocks[0]).astype(int) + (u * blocks[1]).astype(int)) % 2
    return u, v, half


def _distance(predicted, target, account):
    gap = np.linalg.norm(predicted - target, axis=-1)
    if account == "mediana":
        return float(np.median(gap))
    return float(np.minimum(gap, CEILING).mean())


def _adjust(lab, params):
    """Contrast, then saturation and tint, on a Lab output."""
    light, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    away = light - 50
    light = light + params["contraste"] * away * np.clip(1 - np.abs(away) / 50, 0, None)
    a = a * params["saturacao"] + params["matiz"]
    b = b * params["saturacao"]
    return np.stack([light, a, b], axis=-1).astype(np.float32)


def _start(recipe):
    return {name: float(recipe[name]) for name in CONTROLS} | EXTRA


def _renderer(recipe, draw):
    """params -> Lab of `draw(recipe)`; the engine's part is kept by its six controls."""
    cache = OrderedDict()

    def lab(params):
        key = tuple(params[name] for name in CONTROLS)
        if key not in cache:
            six = {name: params[name] for name in CONTROLS}
            cache[key] = pairing._lab(draw({**recipe, **six}))
            if len(cache) > KEPT:
                cache.popitem(last=False)
        cache.move_to_end(key)
        return _adjust(cache[key], params)

    return lab


def _descend(cost, start, names):
    """Coordinate descent: a move is kept only when it lowers the cost.

    After each round the whole round's displacement is tried again: the curve controls undo one
    another, and a search along one axis at a time crawls along that valley.
    """
    params, best = dict(start), cost(start)

    def take(move):
        """Apply a displacement inside the bounds while it keeps helping."""
        nonlocal params, best
        walked = False
        while True:
            trial = dict(params)
            for name, change in move.items():
                value = round(trial[name] + change, 4)
                trial[name] = min(max(value, BOUNDS[name][0]), BOUNDS[name][1])
            if trial == params:
                return walked
            found = cost(trial)
            if found >= best - 1e-6:
                return walked
            params, best, walked = trial, found, True

    for factor in FACTORS:
        for _ in range(PASSES):
            before = dict(params)
            for name in names:
                step = STRIDE[name] * factor
                if not take({name: step}):
                    take({name: -step})
            if params == before:
                break
            take({name: params[name] - before[name] for name in names})
    return params


def _search(cost, start, names, shapes):
    """The descent, then again from other curve shapes; never worse than the first one."""
    best = _descend(cost, start, names)
    for shape in shapes:
        other = _descend(cost, {**best, **dict(zip(CURVE, shape, strict=True))}, names)
        if cost(other) < cost(best):
            best = other
    return best


# ---------------------------------------------------------------- E5 and E6


def _group_stat(keys, values, size, account):
    """Median (or capped mean) of `values` per key, pulled to zero where there is little."""
    count = np.bincount(keys, minlength=size)
    if account == "mediana":
        ordered = values[np.lexsort((values, keys))]
        first = np.cumsum(count) - count
        out = np.zeros(size)
        full = count > 0
        low = ordered[first[full] + (count[full] - 1) // 2]
        high = ordered[first[full] + count[full] // 2]
        out[full] = (low + high) / 2
    else:
        total = np.bincount(keys, np.clip(values, -CEILING, CEILING), minlength=size)
        out = total / np.maximum(count, 1)
    return out * count / (count + SHRINK)


def _axis_points(values, low, high, size):
    place = np.clip((values - low) / (high - low), 0, 1) * (size - 1)
    index = np.minimum(place.astype(int), size - 2)
    return index, place - index


def _blend(table, coordinates):
    """Multilinear reading of a table whose last axis holds the components."""
    out = 0.0
    for corner in np.ndindex(*(2,) * len(coordinates)):
        weight = 1.0
        for bit, (_, share) in zip(corner, coordinates, strict=True):
            weight = weight * (share if bit else 1 - share)
        where = tuple(index + bit for bit, (index, _) in zip(corner, coordinates, strict=True))
        out = out + table[where] * weight[:, None]
    return out


class _Free:
    """Lightness curve and colour table read from the input colour, field read from position."""

    def __init__(self):
        self.curve = np.zeros((CURVE_NODES, 1))
        self.table = np.zeros((*TABLE, 2))
        self.field = np.zeros((FIELD, FIELD, 3))

    def predict(self, lab, u, v):
        light, a, b = lab[:, 0], lab[:, 1], lab[:, 2]
        out = lab.astype(np.float64)
        out[:, :1] += _blend(self.curve, [_axis_points(light, 0, 100, CURVE_NODES)])
        colour = [
            _axis_points(light, 0, 100, TABLE[0]),
            _axis_points(a, -CHROMA_REACH, CHROMA_REACH, TABLE[1]),
            _axis_points(b, -CHROMA_REACH, CHROMA_REACH, TABLE[2]),
        ]
        out[:, 1:] += _blend(self.table, colour)
        out += _blend(self.field, [_axis_points(v, 0, 1, FIELD), _axis_points(u, 0, 1, FIELD)])
        return out


def _nearest(values, low, high, size):
    return np.rint(np.clip((values - low) / (high - low), 0, 1) * (size - 1)).astype(int)


def _fit(lab, target, u, v, account, trail):
    """(E5 model, E6 model) from one half; every move must lower the account on that half."""
    model = _Free()
    if len(lab) == 0:
        return model, model
    best = _distance(lab, target, account)
    light = _nearest(lab[:, 0], 0, 100, CURVE_NODES)
    colour = np.ravel_multi_index(
        (
            _nearest(lab[:, 0], 0, 100, TABLE[0]),
            _nearest(lab[:, 1], -CHROMA_REACH, CHROMA_REACH, TABLE[1]),
            _nearest(lab[:, 2], -CHROMA_REACH, CHROMA_REACH, TABLE[2]),
        ),
        TABLE,
    )
    region = _nearest(v, 0, 1, FIELD) * FIELD + _nearest(u, 0, 1, FIELD)

    def move(name, keys, columns):
        nonlocal best
        residual = target - model.predict(lab, u, v)
        old = getattr(model, name)
        size = old.size // old.shape[-1]
        change = [_group_stat(keys, residual[:, c], size, account) for c in columns]
        setattr(model, name, old + np.stack(change, axis=-1).reshape(old.shape))
        found = _distance(model.predict(lab, u, v), target, account)
        if found < best:
            trail.append((best, found))
            best = found
        else:
            setattr(model, name, old)

    for _ in range(3):
        move("curve", light, (0,))
        move("table", colour, (1, 2))
    free = _Free()
    free.curve, free.table = model.curve, model.table
    for _ in range(6):
        move("field", region, (0, 1, 2))
    return free, model


def _crossed(fit_lab, fit_target, fit_places, lab, places, account, trail):
    """E5 and E6 predictions of `lab`, each half from the model of the other half."""
    u, v, half = places
    out = [lab.astype(np.float64), lab.astype(np.float64)]
    for side in (0, 1):
        taught = fit_places[2] != side
        models = _fit(
            fit_lab[taught],
            fit_target[taught],
            fit_places[0][taught],
            fit_places[1][taught],
            account,
            trail,
        )
        judged = half == side
        for result, model in zip(out, models, strict=True):
            result[judged] = model.predict(lab[judged], u[judged], v[judged])
    return out


def _patched(gap, places, blocks):
    """Whether compact blocks are left far above the pair's own typical block."""
    u, v, _ = places
    rows, cols = blocks
    key = (v * rows).astype(int) * cols + (u * cols).astype(int)
    order = np.argsort(key, kind="stable")
    cells = np.split(gap[order], np.flatnonzero(np.diff(key[order])) + 1)
    level = np.array([np.median(cell) for cell in cells])
    size = np.array([len(cell) for cell in cells])
    far = level - np.median(level) >= PATCH_EXCESS
    return bool(size[far].sum() >= PATCH_SHARE * size.sum())


# ---------------------------------------------------------------- the climb


def _climb_account(pair, account):
    small_mask, mask = pair["small_masks"][account], pair["masks"][account]
    linear = pair["small_linear"][small_mask][None]
    small_target = pair["small_target"][small_mask]
    target = pair["target_lab"][mask]
    small = _renderer(pair["recipe"], lambda recipe: engine.apply(linear, recipe)[0])
    full = _renderer(pair["recipe"], lambda recipe: _picture(pair, recipe))

    def cost(params):
        return _distance(small(params), small_target, account)

    def measure(params):
        return _distance(full(params)[mask], target, account)

    first = _start(pair["recipe"])
    params = {"E1": first, "E2": _search(cost, first, CONTROLS, BENDS)}
    params["E3"] = _search(cost, params["E2"], (*CONTROLS, "contraste"), ENDS)
    params["E4"] = _search(cost, params["E3"], (*CONTROLS, *EXTRA), ENDS)
    alone = {"contraste": measure(params["E3"])}
    for name in ("matiz", "saturacao"):
        alone[name] = measure(_descend(cost, params["E2"], (*CONTROLS, name)))
    decided = {step: cost(value) for step, value in params.items()}
    measured = {step: measure(value) for step, value in params.items()}

    places = _places(small_mask, pair["blocks"])
    lab = small(params["E4"])
    trail = []
    held = _crossed(lab, small_target, places, lab, places, account, trail)
    seen = _places(mask, pair["blocks"])
    wide = _crossed(
        lab,
        small_target,
        places,
        full(params["E4"])[mask],
        seen,
        account,
        [],
    )
    for step, low, high in zip(("E5", "E6"), held, wide, strict=True):
        decided[step] = _distance(low, small_target, account)
        measured[step] = _distance(high, target, account)
    gap = np.linalg.norm(wide[0] - target, axis=-1)  # what E5 leaves, on the unfitted half
    return {
        "remendo": _patched(gap, seen, pair["blocks"]),
        "256": decided,
        "512": measured,
        "sozinhos": alone,
        "ajuste": trail,
        "correcao": {name: params["E2"][name] - first[name] for name in CONTROLS},
    }


def climb(pair):
    """Every step of one prepared pair, in both accounts."""
    found = {account: _climb_account(pair, account) for account in ACCOUNTS}
    # the patch is looked for where local blocks still count
    return {"contas": found, "remendo": found["media_teto"].pop("remendo")}


def corrected(pair, correction, account):
    """Distance of E1 plus a correction of the six controls, measured on 512 px."""
    recipe = dict(pair["recipe"])
    for name, change in correction.items():
        recipe[name] = min(max(recipe[name] + change, BOUNDS[name][0]), BOUNDS[name][1])
    mask = pair["masks"][account]
    lab = pairing._lab(_picture(pair, recipe))[mask]
    return _distance(lab, pair["target_lab"][mask], account)


# ---------------------------------------------------------------- what the finals recorded

CRS = "{http://ns.adobe.com/camera-raw-settings/1.0/}"
RDF_ITEM = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}li"
XMP_HEAD = b"http://ns.adobe.com/xap/1.0/\0"
XMP_EXTENDED = b"http://ns.adobe.com/xmp/extension/\0"
MARKS = ("corte", "angulo", "mascaras", "retoque", "contraste", "clareza", "curva", "hsl")
MASKS = (
    "MaskGroupBasedCorrections",
    "GradientBasedCorrections",
    "CircularGradientBasedCorrections",
    "PaintBasedCorrections",
)
RETOUCH = ("RetouchInfo", "RetouchAreas", "RedEyeInfo")
CURVES = tuple(f"ToneCurvePV2012{channel}" for channel in ("", "Red", "Green", "Blue"))
PARAMETRIC = tuple(f"Parametric{name}" for name in ("Shadows", "Darks", "Lights", "Highlights"))
MIXER = ("HueAdjustment", "SaturationAdjustment", "LuminanceAdjustment")
CROP = ("HasCrop", "CropTop", "CropLeft", "CropBottom", "CropRight")
NOT_SETTINGS = {"RawFileName", "AlreadyApplied", "HasSettings", "Version"}
XMP_LIMIT = 1 << 20  # bytes of standard packets in one final


def _xmp_segments(blob):
    """(standard XMP packets, whether there is extended XMP) from the APP1 of a JPEG."""
    packets, extended, pos = [], False, 2
    while pos + 4 <= len(blob) and blob[pos] == 0xFF:
        marker = blob[pos + 1]
        if marker == 0xFF:
            pos += 1
            continue
        if marker == 0xDA:
            break
        if marker == 0x01 or 0xD0 <= marker <= 0xD9:
            pos += 2
            continue
        length = struct.unpack_from(">H", blob, pos + 2)[0]
        if length < 2:
            break
        data = blob[pos + 4 : pos + 2 + length]
        if marker == 0xE1 and data.startswith(XMP_HEAD):
            packets.append(data[len(XMP_HEAD) :].rstrip(b"\0"))
        elif marker == 0xE1 and data.startswith(XMP_EXTENDED):
            extended = True
        pos += 2 + length
    return packets, extended


def _properties(element, found):
    """crs values by name, from attributes and elements; a profile's own Look is not hers."""
    if element.tag == f"{CRS}Look":
        return
    for key, value in element.attrib.items():
        if key.startswith(CRS):
            found[key.removeprefix(CRS)] = value
    if element.tag.startswith(CRS):
        items = [(item.text or "").strip() for item in element.iter(RDF_ITEM)]
        found[element.tag.removeprefix(CRS)] = items or (element.text or "").strip()
    for child in element:
        _properties(child, found)


def _number(value, default=0.0):
    try:
        return float(value)
    except (ValueError, TypeError):
        return default


def _marks(found, extended):
    """Each mark as True, False, or None when it may sit in the part that was not read."""

    def moved(name, neutral_value=0.0):
        return _number(found.get(name), neutral_value) != neutral_value

    def listed(names):
        return any(isinstance(found.get(name), list) for name in names)

    def bent(name):
        points = found.get(name)
        if not isinstance(points, list):
            return False
        return [p.replace(" ", "") for p in points] != ["0,0", "255,255"]

    crop = str(found.get("HasCrop", "")).lower() == "true" or any(
        (moved("CropTop"), moved("CropLeft"), moved("CropBottom", 1.0), moved("CropRight", 1.0))
    )
    values = (
        crop,
        moved("CropAngle"),
        listed(MASKS),
        listed(RETOUCH),
        moved("Contrast2012" if "Contrast2012" in found else "Contrast"),
        moved("Clarity2012" if "Clarity2012" in found else "Clarity"),
        any(map(bent, CURVES)) or any(map(moved, PARAMETRIC)),
        any(moved(name) for name in found if name.startswith(MIXER)),
    )
    fields = (
        CROP,
        ("CropAngle",),
        MASKS,
        RETOUCH,
        ("Contrast2012", "Contrast"),
        ("Clarity2012", "Clarity"),
        CURVES + PARAMETRIC,
        tuple(name for name in found if name.startswith(MIXER)),
    )
    return {
        mark: None if extended and not value and not any(n in found for n in names) else value
        for mark, value, names in zip(MARKS, values, fields, strict=True)
    }


def recorded(blob):
    """("dado" | "sem_dado" | "nao_lido" | "recusado", marks or None, has extended XMP).

    Extended XMP is never read. Nothing here raises: a packet that cannot be read is counted.
    """
    packets, extended = _xmp_segments(blob)
    if any(b"<!" in packet for packet in packets):
        return "recusado", None, extended
    found = {}
    try:
        if sum(map(len, packets)) > XMP_LIMIT:
            raise ValueError
        for packet in packets:
            if b"\0" in packet:  # not UTF-8, so the check above could not be trusted
                raise ValueError
            packet.decode("utf-8")
            _properties(ElementTree.fromstring(packet), found)
        marks = _marks(found, extended)
    except Exception:  # noqa: BLE001 - whatever one packet raises stays with that final
        return "nao_lido", None, extended
    if not set(found) - NOT_SETTINGS:
        return "nao_lido" if extended else "sem_dado", None, extended
    return "dado", marks, extended


def _tally(seen):
    statuses = ("sem_dado", "nao_lido", "recusado")
    out = {name: sum(s == name for s, _, _ in seen) for name in statuses}
    data = [marks for status, marks, _ in seen if status == "dado"]
    out["com_dado"] = len(data)
    out["estendido_nao_lido"] = sum(extended for _, _, extended in seen)
    for mark in MARKS:
        read = [marks[mark] for marks in data if marks[mark] is not None]
        out[mark] = sum(read) if read else None
    out["campos_nao_lidos"] = {mark: sum(marks[mark] is None for marks in data) for mark in MARKS}
    return out


# ---------------------------------------------------------------- one session


def _round(value):
    return round(float(value), 4) + 0.0


def _summary(values):
    return {"media": _round(np.mean(values)), "mediana": _round(np.median(values))}


def _gain(rows, account, first, second):
    """Summary of what each pair gains from one step to the other."""
    values = [row["contas"][account]["512"] for row in rows]
    return _summary([value[first] - value[second] for value in values])


def _read(store, eid, item):
    return store.files.read_managed(item[0], eid, item[1]["sha256"])


def _refusal(error):
    if isinstance(error, PendingPair):
        return error.reason
    return "erro_leitura" if isinstance(error, QAError) else "erro_processamento"


def _summarize(rows, shortcut):
    """Steps, shortcut and differences of one session from its measured pairs."""
    degraus = {
        account: {
            step: _summary([row["contas"][account]["512"][step] for row in rows]) for step in STEPS
        }
        for account in ACCOUNTS
    }
    alone = {
        account: {
            name: _summary([row["contas"][account]["sozinhos"][name] for row in rows])
            for name in EXTRA
        }
        for account in ACCOUNTS
    }
    risen = {
        account: {
            step: sum(
                row["contas"][account]["512"][step] > row["contas"][account]["512"][previous] + RISE
                for row in rows
            )
            for previous, step in itertools.pairwise(STEPS)
        }
        for account in ACCOUNTS
    }
    atalho = None
    if shortcut["mediana"]:
        atalho = {
            account: {
                "pares": len(shortcut[account]),
                "E1": _summary([first for first, _ in shortcut[account]]),
                "atalho": _summary([value for _, value in shortcut[account]]),
            }
            for account in ACCOUNTS
        }
    patched = sum(row["remendo"] for row in rows)
    aligned = sorted(range(len(rows)), key=lambda i: rows[i]["correlacao"])[len(rows) // 4 :]
    return {
        "degraus": degraus,
        "sozinhos": alone,
        "atalho": atalho,
        "subiu_em_512": risen,
        "diferencas": {
            "P": _gain(rows, "mediana", "E1", "E2"),
            "C": _gain(rows, "mediana", "E2", "E4"),
            "R": _gain(rows, "media_teto", "E5", "E6"),
            "R_sem_pior_alinhamento": _gain([rows[i] for i in aligned], "media_teto", "E5", "E6"),
        },
        "remendo": {"pares": patched, "fracao": _round(patched / len(rows))},
    }


def _session(store, eid):
    snapshot = store.ensaio_snapshot(eid, purposes=style.PURPOSES)
    manifest = _build_manifest_pairs(snapshot["arquivos"])
    order = sorted(manifest)
    random.Random(f"{SEED}-{eid}").shuffle(order)  # the first ones that measure are the drawn
    refused, seen, firsts = {}, [], {}

    def refuse(reason):
        refused[reason] = refused.get(reason, 0) + 1

    # first pass: the automatic edit of the whole session as one group
    for pid in sorted(order):
        entry = manifest[pid]
        before = _select_before(entry["antes"], "auto")
        try:
            seen.append(recorded(_read(store, eid, entry["depois"])))
        except QAError:
            refuse("erro_integridade")
            continue
        try:
            firsts[pid] = engine.first_edit(_read(store, eid, before), before[1]["format"])
        except Exception as error:  # noqa: BLE001 - whatever one pair raises stays with it
            refuse(_refusal(error))
    edits = dict(zip(firsts, engine.group_edits(list(firsts.values())), strict=True))
    firsts.clear()

    rows, drawn, correction = [], [], None
    shortcut = {account: [] for account in ACCOUNTS}
    for pid in order:
        if pid not in edits:
            continue
        entry = manifest[pid]
        before = _select_before(entry["antes"], "auto")
        try:
            pair = prepare(
                _read(store, eid, before),
                before[1]["format"],
                _read(store, eid, entry["depois"]),
                edits[pid]["controles"],
            )
            row = climb(pair)
            row["correlacao"] = pair["geometria"]["correlacao"]
        except Exception as error:  # noqa: BLE001 - whatever one pair raises stays with it
            refuse(_refusal(error))
            continue
        rows.append(row)
        if correction is None:
            drawn.append(row)
            if len(drawn) == SHORTCUT:
                correction = {
                    account: {
                        name: float(
                            np.median([d["contas"][account]["correcao"][name] for d in drawn])
                        )
                        for name in CONTROLS
                    }
                    for account in ACCOUNTS
                }
        else:
            for account in ACCOUNTS:
                value = corrected(pair, correction[account], account)
                shortcut[account].append((row["contas"][account]["512"]["E1"], value))
    result = {
        "ensaio_id": eid,
        "pares": len(manifest),
        "medidos": len(rows),
        "recusados": dict(sorted(refused.items())),
        "gravado": _tally(seen),
    }
    if rows:
        result.update(_summarize(rows, shortcut))
    return result


# ---------------------------------------------------------------- the report


def _average(trees):
    """Leaf by leaf mean of equally shaped summaries: every session weighs the same."""
    if isinstance(trees[0], dict):
        return {key: _average([tree[key] for tree in trees]) for key in trees[0]}
    return _round(np.mean(trees))


def _total(trees):
    if isinstance(trees[0], dict):
        return {key: _total([tree[key] for tree in trees]) for key in trees[0]}
    values = [value for value in trees if value is not None]
    return sum(values) if values else None


def _overall(sessions):
    measured = [s for s in sessions if s["medidos"]]
    out = {"ensaios": len(measured), "gravado": _total([s["gravado"] for s in sessions])}
    if not measured:
        return out
    for name in ("degraus", "sozinhos", "diferencas"):
        out[name] = _average([s[name] for s in measured])
    out["subiu_em_512"] = _total([s["subiu_em_512"] for s in measured])
    drawn = [s["atalho"] for s in measured if s["atalho"]]
    out["atalho"] = None
    if drawn:
        out["atalho"] = {
            "ensaios": len(drawn),
            **{
                account: _average(
                    [{k: tree[account][k] for k in ("E1", "atalho")} for tree in drawn]
                )
                for account in ACCOUNTS
            },
        }
    out["remendo"] = {
        "fracao": _round(np.mean([s["remendo"]["fracao"] for s in measured])),
        "ensaios_com_metade_ou_mais": sum(s["remendo"]["fracao"] >= 0.5 for s in measured),
    }
    out["ensaios_com_1_ou_mais"] = {
        name: {
            how: sum(s["diferencas"][name][how] >= WORTH for s in measured)
            for how in ("media", "mediana")
        }
        for name in measured[0]["diferencas"]
    }
    return out


def report(*, destination=None, repository=None, ensaios=None):
    repo = (
        repository
        if repository is not None
        else (os.environ.get("PHOTOQA_REPOSITORY") or str(Path.cwd()))
    )
    chosen = destination or os.environ.get("PHOTOQA_DESTINATION")
    if not chosen or not Path(chosen).is_dir():  # reading only: nothing is created
        raise QAError("Destino privado não configurado.")
    store = resolve_store(chosen, repo)
    requested = sorted({neutral(e) for e in ensaios or []})
    grants = style._grants(store)
    for eid in requested:
        if eid not in grants:
            raise QAError("Ensaio desconhecido.")
        if grants[eid] == "reserva_cega":
            raise QAError("Reserva cega não entra na medida.")
        if grants[eid] is not None:
            raise QAError("Finalidade bloqueada.")
    sessions, excluded = [], {}
    for eid in requested or sorted(grants):
        if grants[eid] is not None:
            excluded[grants[eid]] = excluded.get(grants[eid], 0) + 1
            continue
        sessions.append(_session(store, eid))
    if not sessions:
        raise QAError("Nenhum ensaio permitido para medir.")
    data = {
        "versao": VERSION,
        "metodo": pairing.METHOD_VERSION,
        "motor": engine.signature()["assinatura"],
        "ensaios": sessions,
        "ensaios_excluidos": dict(sorted(excluded.items())),
        "geral": _overall(sessions),
    }
    for session in sessions:  # revoked while computing: nothing of it leaves
        style._refuse_revoked(store, session["ensaio_id"])
    return 0, data


# F53-END
