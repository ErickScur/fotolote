"""Light groups from a manifest: order per camera, propose boundaries, edit, score."""

import argparse
import copy
import hashlib
import json
import math
import os
import sys
from datetime import datetime
from pathlib import Path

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
