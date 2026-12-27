"""Develop previews and recipes per photo, privately under `local/`.

Neutral, fixed-gain and adaptive previews are written for each photo; the finished
references only enter afterwards, to measure distances, and never reach `tone.propose`.
The destination must be new. If an unexpected error stops a run, the partial folder is
kept for inspection and a repeat needs a new destination.
"""

import argparse
import hashlib
import json
import os
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import PIL
import rawpy
from PIL import Image, ImageCms, ImageOps

from . import features, groups, tone
from .color import SRGB, convert, nef_params
from .gallery import write_gallery
from .inventory import digest, linked, private_output, write_exclusive

SIZE = 2048
MAX_PIXELS = 60_000_000
MIN_SIZE, MAX_SIZE = 64, 8192
ENGINE = {"name": "fotolote.tone", "version": "1"}
VARIANTS = ("neutral", "fixed", "adaptive")
LABELS = {
    "neutral": "Neutra",
    "fixed": "Ganho fixo",
    "adaptive": "Adaptativa",
    "ref": "Referência pronta",
}
READ_ERRORS = (*groups.READ_ERRORS, KeyError, ImageCms.PyCMSError)


def reduce(original, camera, size, draft=None):
    """Linear thumbnail. Large decodes are first cut by an integer factor on the encoded
    8-bit values (to bound memory); the final reduction to `size` happens in linear light.

    The decoder itself skips pixels while the long side stays at or above `draft` (default
    twice `size`), with a box of the photo's own shape.
    """
    if original.format not in {"JPEG", "MPO"}:
        raise ValueError("Formato inesperado")
    if original.width * original.height > MAX_PIXELS:
        raise ValueError("Dimensões fora do limite")
    original.seek(0)
    target = size * 2 if draft is None else draft  # E1-IMAGEM
    original.draft("RGB", features.draft_box(original.size, target))  # E1-IMAGEM: real shape
    pixels, _ = convert(original, camera)
    pixels.info["exif"] = original.getexif().tobytes()
    pixels = ImageOps.exif_transpose(pixels)
    factor = max(pixels.size) // (2 * size)
    if factor >= 2:
        pixels = pixels.reduce(factor)
    return features.linear_reduced(pixels, size)  # E1-IMAGEM: table + block mean in linear


def load_linear(path, kind, size):
    """Linear sRGB float32 (h, w, 3) with the longest side at most `size`."""
    if kind == "nef":
        with rawpy.imread(str(path)) as raw:
            if raw.sizes.raw_height * raw.sizes.raw_width > MAX_PIXELS:
                raise ValueError("Dimensões fora do limite")
            rgb = raw.postprocess(**nef_params(half_size=False))
        return features.shrink(rgb.astype(np.float32) / 65535, size).astype(np.float32).clip(0, 1)
    with Image.open(path) as original:
        return reduce(original, True, size)


# E1-IMAGEM-BEGIN
ENCODE_ROWS = 128  # a big picture is encoded in bands of rows side by side: same numbers
ENCODE_MIN_PIXELS = 1_000_000
_ENCODE_POOL = ThreadPoolExecutor(max_workers=max(1, min(4, os.cpu_count() or 1)))


def _srgb8(x):
    """The sRGB curve in 8 bits, for x in 0..1: what the table below repeats bit by bit."""
    srgb = np.where(x <= 0.0031308, 12.92 * x, 1.055 * x ** (1 / 2.4) - 0.055)
    return np.rint(srgb * 255).astype(np.uint8)


def _srgb8_table():
    """One entry per 65,536 neighbouring float32 of 0..1 (never more than one step inside).

    `(entry + low 16 bits) >> 16` is the level: the low bits carry over exactly from the first
    float that reaches the next level. Measured on this machine's own formula, at import.
    """
    one = int(np.float32(1).view(np.int32))
    levels = np.arange(1, 256)
    first, high = np.zeros(255, np.int64), np.full(255, one, np.int64)
    while (first < high).any():
        middle = (first + high) // 2
        reached = _srgb8(middle.astype(np.int32).view(np.float32)) >= levels
        high = np.where(reached, middle, high)
        first = np.where(reached, first, middle + 1)
    starts = np.arange((one >> 16) + 1) << 16
    table = (np.searchsorted(first, starts, "left") << 16).astype(np.int32)
    table[first >> 16] += (0x10000 - (first & 0xFFFF)).astype(np.int32)
    return table


_SRGB8 = _srgb8_table()
_CHUNK = 1 << 16  # values per turn: the temporaries stay in the processor's cache


def _encode_band(linear, out):
    linear, flat = np.asarray(linear, dtype=np.float32).reshape(-1), out.reshape(-1)
    for start in range(0, linear.size, _CHUNK):
        x = np.fmax(linear[start : start + _CHUNK], 0)  # a new array; not a number is black
        np.fmin(x, 1, out=x)
        x += np.float32(0)  # no negative zero: its bits are not an index
        bits = x.view(np.int32)
        value = _SRGB8.take(bits >> 16)
        bits &= 0xFFFF
        value += bits
        value >>= 16
        flat[start : start + _CHUNK] = value


def encode(linear, pool=None):
    """8-bit sRGB picture; a big one is split on `pool` (the shared queue when None)."""
    linear = np.asarray(linear)
    out = np.empty(linear.shape, dtype=np.uint8)
    rows = linear.shape[0]
    if linear.size // max(linear.shape[-1], 1) < ENCODE_MIN_PIXELS or rows < 2 * ENCODE_ROWS:
        _encode_band(linear, out)
    else:  # numpy lets go of the interpreter in these loops: the bands run in parallel
        bands = [slice(r, min(r + ENCODE_ROWS, rows)) for r in range(0, rows, ENCODE_ROWS)]
        queue = _ENCODE_POOL if pool is None else pool
        for done in [queue.submit(_encode_band, linear[b], out[b]) for b in bands]:
            done.result()
    return Image.fromarray(out, "RGB")


# E1-IMAGEM-END


def write_preview(linear, output):
    image = encode(linear)
    with output.open("xb") as stream:
        image.save(stream, "JPEG", quality=96, subsampling=0, icc_profile=SRGB.tobytes())


def stats(image):
    gray = np.asarray(image.convert("L"))
    l10, l50, l90 = (round(float(v), 4) for v in np.quantile(gray, [0.1, 0.5, 0.9]))
    clip = (np.asarray(image.convert("RGB")) == 255).any(axis=2).mean() * 100
    return {"l10": l10, "l50": l50, "l90": l90, "clip": round(float(clip), 4)}


def safe(source, name, item):
    path = Path(name)
    if item is None or path.is_absolute() or ".." in path.parts:
        raise ValueError("Item inválido")
    return source / path


def spread(values):
    return {"min": min(values), "median": round(statistics.median(values), 4), "max": max(values)}


def note(controls):
    return (
        f"{controls['exposure_ev']:+.2f} EV · sombras {controls['shadows']:.2f}"
        f" · realces {controls['highlights']:.2f}"
    )


def constants():
    return {k: v for k, v in vars(tone).items() if k.isupper() and isinstance(v, int | float)}


def plan(source, manifest, doc, errors):
    """Measure, propose and share by group. Nothing here sees a finished reference."""
    known = {i["path"]: i for i in manifest["items"]}
    plans, index = {}, 0
    for group in doc["groups"]:
        found = {}
        for name in group["members"]:
            index += 1
            try:
                item = known.get(name)
                path = safe(source, name, item)
                if linked(path):
                    errors[name] = "link ignorado"
                elif digest(path) != item["sha256"]:
                    errors[name] = "fonte alterada"
                else:
                    measured = features.measure(path, item["kind"])
                    thumb = features.linear_thumbnail(path, item["kind"])
                    fitted = tone.fit(thumb, tone.propose(measured), measured["iso"])
                    found[name] = (index, item, measured, fitted)
            except READ_ERRORS:
                errors[name] = "falha de leitura"
        proposals = {n: v[3] for n, v in found.items()}
        isolated = [n for n in group["exceptions"] if n in proposals]
        for name, result in tone.resolve(proposals, isolated).items():
            number, item, measured, _ = found[name]
            plans[name] = (number, item, group, measured, result)
    return plans, known


def render(source, folder, plans, errors, size):
    done, rows = {}, []
    for name, (index, item, _, _, result) in plans.items():
        try:
            path = source / name
            if linked(path) or digest(path) != item["sha256"]:
                errors[name] = "fonte alterada"
                continue
            linear = load_linear(path, item["kind"], size)
        except READ_ERRORS:
            errors[name] = "falha de leitura"
            continue
        number, shots = f"{index:04d}", {}
        controls = {
            "neutral": tone.neutral(),
            "fixed": tone.fixed(),
            "adaptive": result["controls"],
        }
        for variant in VARIANTS:
            out = tone.apply(linear, controls[variant])
            write_preview(out, folder / f"{number}-{variant}.jpg")
            shots[variant] = stats(encode(out))
            rows.append(
                {
                    "file": f"{number}-{variant}.jpg",
                    "scene": number,
                    "label": LABELS[variant],
                    "note": note(controls[variant]),
                }
            )
        done[name] = shots
    return done, rows


def evaluate(source, folder, manifest, known, plans, done, errors, size):
    """Distances to the finished references, computed after every recipe is ready."""
    refs, rows = {}, []
    for name, final in manifest.get("candidates", []):
        if name not in done:
            continue
        try:
            item = known.get(final)
            path = safe(source, final, item)
            if linked(path) or digest(path) != item["sha256"]:
                errors[final] = "referência alterada"
                continue
            with Image.open(path) as image:
                linear = reduce(image, False, size)
            number = f"{plans[name][0]:04d}"
            write_preview(linear, folder / f"{number}-ref.jpg")
        except READ_ERRORS:
            errors[final] = "falha de leitura"
            continue
        ref = stats(encode(linear))
        refs[name] = {
            "stats": ref,
            "distance": {v: abs(done[name][v]["l50"] - ref["l50"]) for v in VARIANTS},
        }
        rows.append(
            {
                "file": f"{number}-ref.jpg",
                "scene": number,
                "label": LABELS["ref"],
                "note": "Final entregue",
            }
        )
    return refs, rows


def group_rows(photos):
    rows = {}
    for photo in photos:
        rows.setdefault(photo["group"], []).append(photo["recipe"]["controls"])
    keys = ("exposure_ev", "shadows", "highlights")
    return [
        {"id": gid, "members": len(items), **{k: spread([c[k] for c in items]) for k in keys}}
        for gid, items in rows.items()
    ]


def summarize(report):
    distances = [p["reference"]["distance"] for p in report["photos"] if p["reference"]]

    def closest(name):
        others = [v for v in VARIANTS if v != name]
        return sum(all(d[name] < d[o] for o in others) for d in distances)

    counts = {v: closest(v) for v in VARIANTS}
    return {
        "photos": len(report["photos"]),
        "review": len(report["review"]),
        "errors": len(report["errors"]),
        "with_reference": len(distances),
        "adaptive_closest": counts["adaptive"],
        "neutral_closest": counts["neutral"],
        "fixed_closest": counts["fixed"],
        "tied": len(distances) - sum(counts.values()),
        "median_distance": {
            v: statistics.median([d[v] for d in distances]) if distances else None for v in VARIANTS
        },
    }


def valid_size(size):
    if isinstance(size, bool) or not isinstance(size, int) or not MIN_SIZE <= size <= MAX_SIZE:
        raise ValueError("Tamanho inválido")
    return size


def guard(manifest, doc):
    """Only selected photos may be developed; finished references never reach a recipe."""
    items = {i["path"]: i for i in manifest["items"]}
    finals = {p[1] for p in manifest.get("candidates", []) if isinstance(p, list) and len(p) > 1}
    selected = set(manifest["selected"])
    paths = [p for g in doc["groups"] for p in g["members"]]
    paths += [p for s in doc["streams"] for p in s["order"]]
    for path in paths:
        if path in finals or path not in selected or items.get(path, {}).get("reference"):
            raise ValueError("Referência ou item fora da seleção nos grupos")


def run(source, manifest_path, groups_path, output, size=SIZE):
    valid_size(size)
    target = private_output(source, output)
    if os.path.lexists(target):
        raise ValueError("Destino já existe")
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf8"))
    if not isinstance(manifest, dict) or manifest.get("schema") != 1:
        raise ValueError("Manifesto incompatível")
    doc = groups.load(groups_path)
    groups.check(doc)
    canonical = json.dumps(manifest, sort_keys=True).encode()
    if doc.get("manifest_sha256") != hashlib.sha256(canonical).hexdigest():
        raise ValueError("Grupos de outro manifesto")
    guard(manifest, doc)
    errors = {}
    plans, known = plan(source, manifest, doc, errors)
    target.mkdir(mode=0o700, parents=True)
    done, rows = render(source, target, plans, errors, size)
    refs, ref_rows = evaluate(source, target, manifest, known, plans, done, errors, size)
    photos, recipes = [], []
    for name, shots in done.items():
        index, item, group, measured, result = plans[name]
        made = tone.recipe(item, group, doc, ENGINE, result)
        recipes.append(made)
        photos.append(
            {
                "index": index,
                "path": name,
                "group": group["id"],
                "recipe": made,
                "features": {k: measured[k] for k in ("lit50", "q99", "clip", "dark", "iso")},
                "stats": shots,
                "reference": refs.get(name),
            }
        )
    report = {
        "schema": 1,
        "session": doc["session"],
        "groups_revision": doc["revision"],
        "engine": {"rawpy": rawpy.__version__, "pillow": PIL.__version__},
        "constants": constants(),
        "photos": photos,
        "groups": group_rows(photos),
        "review": [
            {"path": p["path"], "reasons": p["recipe"]["review"]}
            for p in photos
            if p["recipe"]["review"]
        ],
        "errors": errors,
    }
    report["summary"] = summarize(report)
    for filename, data in (("recipes.json", recipes), ("report.json", report)):
        text = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False)
        write_exclusive(target / filename, text)
    by_scene = {}
    for row in [*rows, *ref_rows]:
        by_scene.setdefault(row["scene"], []).append(row)
    write_gallery(target, [r for scene in sorted(by_scene) for r in by_scene[scene]])
    return report["summary"]


def size_arg(text):
    try:
        return valid_size(int(text))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"use um inteiro entre {MIN_SIZE} e {MAX_SIZE}") from exc


def main(argv=None):
    parser = argparse.ArgumentParser(prog="fotolote.develop")
    for field in ("source", "manifest", "groups", "output"):
        parser.add_argument(field, type=Path)
    parser.add_argument("--size", type=size_arg, default=SIZE)
    args = parser.parse_args(argv)
    try:
        summary = run(args.source, args.manifest, args.groups, args.output, args.size)
    except Exception:  # noqa: BLE001 - any failure is reported generically, without paths
        print("Erro: não foi possível concluir a operação.", file=sys.stderr)
        return 1
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
