"""Local, read-only source inventory. No automatic reference matching."""

import hashlib
import json
import os
import re
import stat
import unicodedata
import warnings
from collections import defaultdict
from pathlib import Path
from tempfile import NamedTemporaryFile

import rawpy
from PIL import Image


def linked(path):
    return (
        bool(getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        or path.is_symlink()
    )


def private_output(source, output):
    """Validate before creating even the first missing parent."""
    local = Path.cwd() / "local"
    target = output.absolute()
    if ".." in target.parts or not target.is_relative_to(local) or target == local:
        raise ValueError("Destino fora de local")
    for component in (target, *target.parents):
        if component == local.parent:
            break
        if os.path.lexists(component) and linked(component):
            raise ValueError("Link no destino")
    root = source.resolve(strict=True)
    inside = any(parent.exists() and parent.samefile(root) for parent in target.parents)
    if not root.is_dir() or linked(source) or inside:
        raise ValueError("Origem ou destino inseguro")
    return target


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def metadata(image):
    exif = image.getexif()
    return tuple(
        str(value or "")[:64]
        for value in (exif.get(272), exif.get_ifd(34665).get(36867), exif.get_ifd(34665).get(42033))
    )


def check_nef(path):
    with Image.open(path) as image:
        if image.format != "TIFF" or "NIKON" not in str(image.getexif().get(271)).upper():
            raise ValueError("NEF inválido")
        info = metadata(image)
    with rawpy.imread(str(path)) as raw:
        if raw.raw_image.size == 0:
            raise ValueError("Sensor vazio")
    return info


def check_jpeg(path):
    with Image.open(path) as image:
        if image.format not in {"JPEG", "MPO"}:
            raise ValueError("JPEG inválido")
        info = metadata(image)
        image.load()
        return info


def inspect(path, name, session):
    raw = path.suffix.lower() == ".nef"
    checksum = digest(path)
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        camera, capture, body = (check_nef if raw else check_jpeg)(path)
    identity = json.dumps([session, name, checksum]).encode()
    suffix = re.search(r"[0-9]+$", path.stem)
    return {
        "id": hashlib.sha256(identity).hexdigest(),
        "path": name,
        "sha256": checksum,
        "kind": "nef" if raw else "jpeg",
        "camera": camera,
        "body": body.strip(),
        "capture": capture,
        "reference": path.stem.casefold().startswith("prontas-"),
        "number": suffix[0] if suffix else None,
        "size": path.stat().st_size,
    }


def group(items, key):
    groups = defaultdict(list)
    for item in items:
        groups[key(item)].append(item)
    return groups


def portable(path):
    return unicodedata.normalize("NFC", path).casefold()


def select(inputs, prefer_raw):
    selected = []
    pairs = []
    for assets in group(inputs, lambda i: str(Path(i["path"]).with_suffix(""))).values():
        if (
            len(assets) == 2
            and len({a["kind"] for a in assets}) == 2
            and len({(a["camera"], a["capture"], a["body"]) for a in assets}) == 1
            and assets[0]["camera"]
            and assets[0]["capture"]
            and assets[0]["body"]
        ):
            pairs.append([a["path"] for a in assets])
            selected.append(next(a for a in assets if (a["kind"] == "nef") == prefer_raw))
        else:
            selected.extend(assets)
    return selected, pairs


def associations(selected, refs):
    candidates, ambiguous, orphans = [], [], []
    for number, assets in group(selected + refs, lambda i: i["number"]).items():
        photos = [i["path"] for i in assets if not i["reference"]]
        finals = [i["path"] for i in assets if i["reference"]]
        if not number or not photos:
            orphans.extend(finals)
        elif len(photos) > 1 or len(finals) > 1:
            ambiguous.append(number)
        elif finals:
            candidates.append([photos[0], finals[0]])
    return {"candidates": candidates, "ambiguous": ambiguous, "orphans": orphans}


def scan(root, session, folder, items, errors):
    for path in sorted(folder.iterdir(), key=lambda p: p.name):
        name = path.relative_to(root).as_posix()
        try:
            if linked(path):
                errors[name] = "link ignorado"
            elif path.is_dir():
                scan(root, session, path, items, errors)
            elif path.suffix.lower() in {".jpg", ".jpeg", ".mpo", ".nef"} and path.is_file():
                items.append(inspect(path, name, session))
        except (
            OSError,
            ValueError,
            SyntaxError,
            TypeError,
            Image.DecompressionBombError,
            rawpy.LibRawError,
            UserWarning,
        ):
            errors[name] = "falha de leitura"


def inventory(source: Path, session: str, prefer_raw=False):
    if linked(source) or not session.strip() or len(session) > 128:
        raise ValueError("Sessão ou origem inválida")
    items, errors = [], {}
    scan(source, session, source, items, errors)
    inputs = [i for i in items if not i["reference"]]
    refs = [i for i in items if i["reference"]]
    selected, pairs = select(inputs, prefer_raw)

    def repeated(key):
        return [
            [i["path"] for i in assets] for assets in group(items, key).values() if len(assets) > 1
        ]

    return dict(
        schema=1,
        session=session,
        items=[{k: v for k, v in item.items() if k != "body"} for item in items],
        errors=errors,
        pairs=pairs,
        selected=[i["path"] for i in selected],
        duplicates=repeated(lambda i: i["sha256"]),
        collisions=repeated(lambda i: portable(i["path"])),
        summary={
            "files": len(items),
            "inputs": len(inputs),
            "references": len(refs),
            "errors": len(errors),
            "selected": len(selected),
        },
        **associations(selected, refs),
    )


def write_exclusive(target, data):
    """Create target atomically from text or a writer; never overwrite, never leave a temporary."""
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with NamedTemporaryFile(dir=target.parent, mode="w", encoding="utf8", delete=False) as file:
        temporary = Path(file.name)
        try:
            data(file) if callable(data) else file.write(data)
            file.close()
            os.link(temporary, target)
        finally:
            file.close()
            temporary.unlink(missing_ok=True)


def save_inventory(source, output, session, prefer_raw=False):
    target = private_output(source, output)
    if target.suffix.lower() != ".json":
        raise ValueError("Use .json")
    result = inventory(source, session, prefer_raw)
    write_exclusive(target, lambda file: json.dump(result, file, indent=2))
    return result
