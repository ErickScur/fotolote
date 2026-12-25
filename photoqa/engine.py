"""F40: read-only adapter over the Fotolote engine.

This is the only photoqa module that imports fotolote. It opens no database and creates no
folder; every function takes bytes or arrays. The automatic edit is the product's for a single
photo with no face detector (no smoothing with neighbours of a group).
"""

# F40-BEGIN
import contextlib
import functools
import hashlib
import io
import json
import struct
from pathlib import Path

import numpy as np
import PIL
import rawpy
from PIL import Image, ImageCms

from fotolote import autoadjust, color, detail, develop, features, geometry, presets, tone
from fotolote.version import __version__
from photoqa.adapter import PendingPair
from photoqa.core import QAError

# geometry is called by tone.normalize_controls, so it decides results too
SOURCES = (tone, features, autoadjust, presets, color, develop, geometry, detail)
KINDS = {"NEF": "nef", "JPEG": "jpeg"}
THUMB = 256  # the automatic edit's thumbnail, as in the product
MAX_SIDE = 8192
JPEG_QUALITY = 96
ICC_DATE = struct.pack(">6H", 2000, 1, 1, 0, 0, 0)
DECODE_ERRORS = (
    OSError,
    ValueError,
    SyntaxError,
    TypeError,
    KeyError,
    rawpy.LibRawError,
    ImageCms.PyCMSError,
    Image.DecompressionBombError,
)
FAILED = "Falha ao decodificar a referência."

LUMA = tone.LUMA


def source_hash(data):
    """SHA-256 of a source file with line endings normalized."""
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


@functools.lru_cache(maxsize=1)
def _signature_json():
    record = {
        "motor": f"fotolote-{__version__}",
        "fontes_sha256": {
            module.__name__.rsplit(".", 1)[-1]: source_hash(Path(module.__file__).read_bytes())
            for module in SOURCES
        },
        "bibliotecas": {
            "rawpy": rawpy.__version__,
            "libraw": ".".join(str(part) for part in rawpy.libraw_version),
            "numpy": np.__version__,
            "Pillow": PIL.__version__,
        },
    }
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"))
    record["assinatura"] = hashlib.sha256(canonical.encode()).hexdigest()
    return json.dumps(record, sort_keys=True)


def signature():
    """What decides the engine's result: source hashes and library versions."""
    return json.loads(_signature_json())


def _kind(blob, fmt):
    kind = KINDS.get(fmt)
    if kind is None:
        raise PendingPair("formato_nao_suportado")
    if kind == "jpeg":
        _check_profile(blob)
    return kind


def _check_profile(blob):
    with _decoding(), Image.open(io.BytesIO(blob)) as image:
        if image.format not in {"JPEG", "MPO"}:
            raise PendingPair("formato_nao_suportado")
        if image.width * image.height > develop.MAX_PIXELS:
            raise PendingPair("dimensao_acima_do_limite")
        if not image.info.get("icc_profile") and color.declared(image) is None:
            raise PendingPair("perfil_indeterminado")


@contextlib.contextmanager
def _decoding():
    """Turn any decoding failure into a path-free QAError."""
    try:
        yield
    except (PendingPair, QAError):
        raise
    except DECODE_ERRORS:
        raise QAError(FAILED) from None


def base_thumbnail(blob, fmt, size=THUMB):
    """Linear sRGB float32 (h, w, 3), upright, longest side at most `size`."""
    kind = _kind(blob, fmt)
    with _decoding():
        return features.linear_thumbnail(io.BytesIO(blob), kind, size)


def neutral_controls():
    return tone.normalize_controls(tone.neutral())


def thumbnail_controls(controles):
    """The recipe without noise and sharpness, which only mean something at full size."""
    return {**tone.without_detail(controles), "denoise": 0.0, "sharpen": 0.0}


def apply(linear, controles):
    with _decoding():
        return tone.apply(linear, tone.normalize_controls(controles))


def first_edit(blob, fmt):
    """One photo before the group step: its thumbnail, measurements and first fit."""
    kind = _kind(blob, fmt)
    with _decoding():
        thumb = features.linear_thumbnail(io.BytesIO(blob), kind, THUMB)
        measured = features.measure(io.BytesIO(blob), kind, thumb=thumb)
        first = tone.fit(thumb, tone.propose(measured), measured.get("iso"))
    return thumb, measured, first


def group_edits(rows):
    """The first edit of photos taken as one group, in the order of `first_edit` rows."""
    with _decoding():
        resolved = tone.resolve(
            {i: first for i, (_, _, first) in enumerate(rows)},
            (),
            features={i: measured for i, (_, measured, _) in enumerate(rows)},
        )
        result = []
        for i, (thumb, measured, _) in enumerate(rows):
            fitted = tone.fit(thumb, resolved[i], measured.get("iso"))
            result.append(
                {
                    "controles": tone.normalize_controls(fitted["controls"]),
                    "medidas": measured,
                    "revisao": list(fitted["review"]),
                }
            )
    return result


def automatic(blob, fmt):
    """The product's first edit of one photo on its own: fit, group step, fit again."""
    return group_edits([first_edit(blob, fmt)])[0]


def _full_linear(blob, kind, max_side):
    """The equivalent of `develop.load_linear` for bytes."""
    if kind == "jpeg":
        with Image.open(io.BytesIO(blob)) as original:
            return develop.reduce(original, True, max_side)
    with rawpy.imread(io.BytesIO(blob)) as raw:
        if raw.sizes.raw_height * raw.sizes.raw_width > develop.MAX_PIXELS:
            raise PendingPair("dimensao_acima_do_limite")
        rgb = raw.postprocess(**color.nef_params(half_size=False))
    return features.shrink(rgb.astype(np.float32) / 65535, max_side).astype(np.float32).clip(0, 1)


@functools.lru_cache(maxsize=1)
def _icc():
    """sRGB profile with a fixed creation date, so renders repeat across processes."""
    data = bytearray(color.SRGB.tobytes())
    data[24:36] = ICC_DATE
    data[84:100] = bytes(16)
    return bytes(data)


def render(blob, fmt, controles, max_side=MAX_SIDE):
    """Full-size JPEG of the recipe: sRGB with ICC, no EXIF, same bytes every time."""
    if type(max_side) is not int or not 1 <= max_side <= MAX_SIDE:
        raise QAError(f"Lado máximo esperado entre 1 e {MAX_SIDE}.")
    kind = _kind(blob, fmt)
    with _decoding():
        linear = _full_linear(blob, kind, max_side)
        image = develop.encode(tone.apply(linear, tone.normalize_controls(controles)))
        out = io.BytesIO()
        image.save(out, "JPEG", quality=JPEG_QUALITY, subsampling=0, icc_profile=_icc())
        return out.getvalue()


def validate_recipe(documento):
    try:
        return presets.import_document(documento)
    except presets.PresetError as exc:
        raise QAError(str(exc)) from None


def resolve_recipe(base_controles, modelo, intensidade, iso):
    try:
        return presets.resolve(base_controles, modelo, intensidade, iso)
    except presets.PresetError as exc:
        raise QAError(str(exc)) from None
    except (ValueError, TypeError, KeyError):
        raise QAError("Receita inválida.") from None


def linearize8(pixels):
    """8-bit sRGB to linear float32, the engine's own table."""
    return features.linearize8(pixels)


def reduce_image(image, size):
    """Linear block mean of an 8-bit RGB picture, long side at most `size`."""
    return features.linear_reduced(image, size)


def subject_weights(shape):
    return autoadjust.subject_weights(shape)[0]


def weighted_quantiles(values, weights, quantiles):
    return autoadjust.weighted_quantiles(values, weights, quantiles)


# F40-END

# F41-BEGIN
UNSURE_SUBJECT = tone.REVIEW_UNCERTAIN  # review reason: the subject is too small to trust
# F41-END
