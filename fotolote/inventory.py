"""Local, read-only source inventory. No automatic reference matching."""

import hashlib
import io
import json
import os
import re
import stat
import unicodedata
from collections import defaultdict
from pathlib import Path
from tempfile import NamedTemporaryFile

import rawpy
from PIL import Image, TiffImagePlugin

from photoqa.core import guarded_warnings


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


# ABERTURA-BEGIN: headers decide, one full read per used file (D-P2, D-P3, D-P4)
READ_ERRORS = (
    OSError,
    ValueError,
    SyntaxError,
    TypeError,
    Image.DecompressionBombError,
    rawpy.LibRawError,
    UserWarning,
)


# Cut-NEF check. In doubt the photo opens; the slack was not measured on a real NEF.
NEF_SLACK = 4096  # bytes that may be missing from the sensor data
UNKNOWN = 0xFFFFFFFF  # an offset or length that says nothing


def _data_end(image):
    """Where the largest image of the SubIFDs (the sensor) ends; 0 when nothing tells.

    What cannot be read is left out, never a refusal. Run with `UserWarning` ignored.
    """
    image.fp.seek(0)
    header = image.fp.read(8)
    largest = (0, 0)  # (bytes, end)
    for offset in image.tag_v2.get(330, ()):  # SubIFDs: the preview and the sensor
        try:
            directory = TiffImagePlugin.ImageFileDirectory_v2(header)
            image.fp.seek(offset)
            directory.load(image.fp)
            strips = list(zip(directory.get(273, ()), directory.get(279, ()), strict=False))
            if strips and not any(UNKNOWN in strip for strip in strips):
                size = sum(length for _, length in strips)
                largest = max(largest, (size, max(start + length for start, length in strips)))
        except Exception:  # noqa: BLE001, S112 - a broken directory is not proof of a cut file
            continue
    return largest[1]


def check_nef(path):
    """Model, capture time and body of a NEF from its header; the sensor is never unpacked."""
    with guarded_warnings(), Image.open(path) as image:
        if image.format != "TIFF" or "NIKON" not in str(image.getexif().get(271)).upper():
            raise ValueError("NEF inválido")
        info = metadata(image)
    with guarded_warnings("ignore"), Image.open(path) as image:  # LibRaw opens a cut file
        if _data_end(image) > path.stat().st_size + NEF_SLACK:  # ...in silence
            raise ValueError("NEF incompleto")
    with rawpy.imread(str(path)) as raw:
        if not (raw.sizes.raw_width and raw.sizes.raw_height):
            raise ValueError("Sensor vazio")
    return info


def check_jpeg(path):
    """Model, capture time and body of a JPEG from its header; `validate` decodes it."""
    with guarded_warnings(), Image.open(path) as image:
        if image.format not in {"JPEG", "MPO"}:
            raise ValueError("JPEG inválido")
        return metadata(image)


def dimensions(path):
    """(width, height) of a photo, from its header alone (D-P4); not turned upright.

    Raises one of `READ_ERRORS` when the header cannot be read.
    """
    if path.suffix.lower() == ".nef":
        with rawpy.imread(str(path)) as raw:
            return raw.sizes.width, raw.sizes.height
    with guarded_warnings(), Image.open(path) as image:
        return image.size


def validate(data, kind):
    """A JPEG must decode to the end (reduced, cheap); a NEF was validated by its header."""
    if kind == "nef":
        return
    with Image.open(io.BytesIO(data)) as image:
        if image.format not in {"JPEG", "MPO"}:
            raise ValueError("JPEG inválido")
        image.draft("RGB", (1, 1))
        image.load()


def describe(path, name):
    """Everything about a file that its header tells, without its checksum (not read yet)."""
    raw = path.suffix.lower() == ".nef"
    camera, capture, body = (check_nef if raw else check_jpeg)(path)
    suffix = re.search(r"[0-9]+$", path.stem)
    return {
        "path": name,
        "kind": "nef" if raw else "jpeg",
        "camera": camera,
        "body": body.strip(),
        "capture": capture,
        "reference": path.stem.casefold().startswith("prontas-"),
        "number": suffix[0] if suffix else None,
        "size": path.stat().st_size,
    }


def identify(described, session, checksum):
    """The inventory item: id from session, name and checksum ("" when the file was not read)."""
    identity = json.dumps([session, described["path"], checksum]).encode()
    head = {"id": hashlib.sha256(identity).hexdigest(), "path": described["path"]}
    return {**head, "sha256": checksum, **described}


def inspect(path, name, session):
    data = path.read_bytes()
    described = describe(path, name)
    validate(data, described["kind"])
    return identify(described, session, hashlib.sha256(data).hexdigest())


# ABERTURA-END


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
        # Same name, model and capture time confirm the pair. The body serial must match too,
        # but cameras that never write it (empty in both files) still pair: otherwise every
        # shot of a RAW+JPG card would be read, edited and recorded twice.
        if (
            len(assets) == 2
            and len({a["kind"] for a in assets}) == 2
            and len({(a["camera"], a["capture"], a["body"]) for a in assets}) == 1
            and assets[0]["camera"]
            and assets[0]["capture"]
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


# ABERTURA-BEGIN
def scan(root, folder, found, errors):
    """Photo files under `folder` as (path, name), in name order; links are never followed."""
    for path in sorted(folder.iterdir(), key=lambda p: p.name):
        name = path.relative_to(root).as_posix()
        try:
            if linked(path):
                errors[name] = "link ignorado"
            elif path.is_dir():
                scan(root, path, found, errors)
            elif path.suffix.lower() in {".jpg", ".jpeg", ".mpo", ".nef"} and path.is_file():
                found.append((path, name))
        except READ_ERRORS:
            errors[name] = "falha de leitura"


def inventory(source: Path, session: str, prefer_raw=False):
    from . import opening  # the reading pipeline lives there; it builds on this module

    return opening.gather(source, session, prefer_raw)[0]


def manifest(session, items, errors, prefer_raw):
    """The inventory document from items already identified (checksum known or "")."""
    inputs = [i for i in items if not i["reference"]]
    refs = [i for i in items if i["reference"]]
    selected, pairs = select(inputs, prefer_raw)

    def repeated(key, among=items):
        return [
            [i["path"] for i in assets] for assets in group(among, key).values() if len(assets) > 1
        ]

    read = [i for i in items if i["sha256"]]  # a file left unread is nobody's duplicate
    # ABERTURA-END
    return dict(
        schema=1,
        session=session,
        items=[{k: v for k, v in item.items() if k != "body"} for item in items],
        errors=errors,
        pairs=pairs,
        selected=[i["path"] for i in selected],
        duplicates=repeated(lambda i: i["sha256"], read),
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
