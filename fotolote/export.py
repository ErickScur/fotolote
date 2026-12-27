"""F06 export core: clean full-resolution JPEGs straight from the originals, safe to resume.

Portable and independent of the web layer. One photo at a time, no intermediate TIFF, metadata
rebuilt from scratch, never overwrites anything it did not write itself, and safe on FAT32/exFAT
volumes (no hard links). User-facing messages are plain Portuguese and never carry paths.
"""

import argparse
import ctypes
import errno
import functools
import hashlib
import io
import json
import math
import os
import re
import secrets
import shutil
import sqlite3
import stat
import struct
import sys
import threading
import time
import unicodedata
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager, suppress
from pathlib import Path

import cv2
import numpy as np
import rawpy
from PIL import Image, ImageDraw, ImageFont, ImageOps

from photoqa.core import guarded_warnings

from . import color, detail, develop, features, geometry, tone, vez
from .inventory import digest
from .preview import _deepest_existing, validate_outside_source
from .session import load_session

ENGINE_VERSION = "fotolote-export-2"
FALLBACK_PIXELS = 24_000_000
COPYRIGHT_LIMIT = 200
CREATOR_LIMIT = 120
REPLACE_ATTEMPTS = 5
REPLACE_RETRY_DELAY = 0.2
LEASE_TTL = 45.0  # seconds without a heartbeat before another run may take the session over
HEARTBEAT_INTERVAL = 10.0
MAX_PATH_CHARS = 240
DIM_CACHE_LIMIT = 5000
_DIM_CACHE = {}
_FRAME_CACHE = {}
MAX_STEM_BYTES = 100

PROFILES = {
    "pen_drive": {
        "label": "Pen Drive",
        "quality": 95,
        "subsampling": 0,
        "optimize": False,
        "watermark": False,
        "bytes_per_pixel": 1.5,
    },
    "banlek": {
        "label": "Banlek",
        "quality": 90,
        "subsampling": None,
        "optimize": True,
        "watermark": False,
        "bytes_per_pixel": 1.0,
    },
    "prova": {
        "label": "Prova com marca",
        "quality": 80,
        "subsampling": None,
        "optimize": True,
        "watermark": True,
        "max_side": 1600,
        "bytes_per_pixel": 0.8,
    },
    "impressao": {
        "label": "Impressão",
        "quality": 95,
        "subsampling": 0,
        "optimize": False,
        "watermark": False,
        "bytes_per_pixel": 1.5,
    },
}
MAX_DESTINATIONS = 4
PROVA = "prova"
# the uploader may only react to a file being created: until tested, keep reserving the name
RESERVE_PROFILES = {"banlek"}
COLOR_SPACES = ("srgb", "adobe_rgb")

TEMP_PATTERN = re.compile(r"^\.fotolote-[0-9a-f]{32}\.part$")
CAPTURE_PATTERN = re.compile(r"^\d{4}:\d{2}:\d{2} \d{2}:\d{2}:\d{2}$")
_O_BINARY = getattr(os, "O_BINARY", 0)
DEVICE_NAMES = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)}
DEVICE_NAMES |= {f"LPT{i}" for i in range(1, 10)}

REASON_EXISTS = (
    "já existe um arquivo com este nome no destino; nada foi sobrescrito. "
    "Apague ou renomeie esse arquivo e grave de novo."
)
EMPTY_SENTENCE = "{} está vazio nesta pasta. Apague esse arquivo e grave de novo."
REASON_EMPTY = "o arquivo " + EMPTY_SENTENCE
REASON_ALTERED = "o arquivo no destino foi alterado depois da gravação; nada foi sobrescrito"
REASON_CHANGED = (
    "a foto mudou na pasta depois de aberta; devolva o arquivo original ou deixe a foto de fora"
)
REASON_MISSING = "a foto original não foi encontrada"
REASON_UNREADABLE = "a foto original não pôde ser lida ou revelada"
REASON_INVALID = "a foto gravada não passou na conferência e foi descartada"
REASON_WRITE = "não foi possível gravar a foto no destino"
REASON_LONG = "nome ou pasta longos demais para gravar neste destino"
SOURCE_MISSING = (
    "A pasta das fotos originais não foi encontrada; reconecte o disco e tente de novo."
)
REASON_LOCKED = "o arquivo no destino está bloqueado ou em uso"
PAUSE_FULL = "disco cheio: libere espaço e continue"
PAUSE_GONE = "destino indisponível: reconecte o pen drive ou disco e continue"
PAUSE_USER = "pausada pelo usuário"
PAUSE_LEASE = "outra exportação assumiu esta sessão"
BUSY_MESSAGE = "Já há uma exportação em andamento para esta sessão."
PROVA_SEPARATE = "A prova com marca precisa ficar em uma pasta separada das fotos prontas."
MIX_SAME = (
    "Cada destino precisa de uma pasta própria: escolha pastas diferentes, uma fora da outra."
)
PROVA_SRGB = "A prova com marca é sempre em sRGB; desmarque a opção de Adobe RGB nesta linha."
NO_ROOM = (
    "Não há espaço livre suficiente no destino para esta exportação. "
    "Libere espaço ou escolha outro destino."
)
RESERVING = "reservando"  # reservation_state markers (structured column, never `reason`)
RESERVED = "reservado"

_ACTIVE = set()
_ACTIVE_LOCK = threading.Lock()


class ExportError(ValueError):
    """Refusal with a plain-Portuguese message that never includes paths."""


class _ItemFailure(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class _JobPause(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class _Skipped(Exception):
    """Left out or recipe changed while the job ran: the photo stays pending."""


class ExportControl:
    """Thread-safe pause/cancel requests, checked between photos."""

    def __init__(self):
        self._lock = threading.Lock()
        self._pause = False
        self._cancel = False

    def pause(self):
        with self._lock:
            self._pause = True

    def resume(self):
        with self._lock:
            self._pause = False

    def cancel(self):
        with self._lock:
            self._cancel = True

    @property
    def pause_requested(self):
        with self._lock:
            return self._pause

    @property
    def cancel_requested(self):
        with self._lock:
            return self._cancel


# ------------------------------------------------------------------------------ small pure helpers


def item_key(sha256, revision_id, engine, profile, color_space, copyright, creator):
    parts = [sha256, int(revision_id), engine, profile, color_space, copyright, creator]
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode("utf-8")).hexdigest()


def engine_version(kind):
    """The version of what records a file of `kind`; a NEF has its own (see `color`)."""
    return color.NEF_VERSION if kind == "nef" else ENGINE_VERSION


def clean_text(value, limit):
    """Single-line text without control characters; None when empty."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ExportError("Texto inválido.")
    if any(unicodedata.category(c) == "Cc" and not c.isspace() for c in value):
        raise ExportError("O texto contém caracteres não permitidos.")
    text = " ".join(value.split())
    if len(text) > limit:
        raise ExportError(f"O texto é longo demais (máximo de {limit} caracteres).")
    return text or None


def _fold(name):
    return unicodedata.normalize("NFC", name).casefold()


def _safe_stem(rel_path):
    """Portable output stem: NFC, no FAT/NTFS-invalid characters, no reserved device names."""
    stem = unicodedata.normalize("NFC", Path(rel_path).stem)
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "_", stem).strip(" .") or "foto"
    if stem.split(".")[0].upper() in DEVICE_NAMES:
        stem += "_"
    cut = stem.encode("utf-8")[:MAX_STEM_BYTES].decode("utf-8", "ignore")
    return cut.rstrip(" .") or "foto"


def _check_line(profile, color_space):
    if profile not in PROFILES:
        raise ExportError("Perfil de exportação desconhecido.")
    if color_space not in COLOR_SPACES:
        raise ExportError("Espaço de cor desconhecido.")
    if profile == PROVA and color_space != "srgb":
        raise ExportError(PROVA_SRGB)


def _clean_texts(copyright_text, creator):
    return clean_text(copyright_text, COPYRIGHT_LIMIT), clean_text(creator, CREATOR_LIMIT)


def _check_options(profile, color_space, copyright_text, creator):
    _check_line(profile, color_space)
    return _clean_texts(copyright_text, creator)


def _true_case(path):
    """Spelling of an existing path as stored on disk (matters on case-insensitive volumes)."""
    current = Path(path.anchor)
    for part in path.parts[1:]:
        try:
            names = os.listdir(current)
        except OSError:
            current = current / part
            continue
        match = part if part in names else next((n for n in names if _fold(n) == _fold(part)), part)
        current = current / match
    return current


def _canonical(target):
    existing = _deepest_existing(target)
    return _true_case(existing.resolve()) / target.relative_to(existing)


def _same_dir(first, second):
    if str(first) == str(second):
        return True
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def _validate_destination(rev, dest):
    text = str(dest)
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise ExportError("Destino inválido: o caminho tem caracteres não permitidos.")
    source_dir, _ = rev.export_plan_rows()
    try:
        source_exists = source_dir.is_dir()
    except OSError:
        source_exists = False
    if not source_exists:
        raise ExportError(SOURCE_MISSING)
    try:
        target = validate_outside_source(Path(os.path.expanduser(text)), source_dir)
        target = _canonical(target)
    except (ValueError, OSError):
        raise ExportError(
            "Destino inválido: escolha uma pasta fora da pasta das fotos originais, "
            "que não seja um atalho."
        ) from None
    if os.path.lexists(target) and not target.is_dir():
        raise ExportError("Destino inválido: escolha uma pasta, não um arquivo.")
    return target


def _find_job(rev, target, params):
    for job in rev.export_find_jobs(*params):
        if _same_dir(job["destination"], target):
            return job
    return None


def _equivalent_destinations(rev, target):
    return [str(target)] + [d for d in rev.export_destinations() if _same_dir(d, target)]


def _require_parent(target):
    """Only the last folder level is ever created; its parent must already exist."""
    if not os.path.lexists(target) and not target.parent.is_dir():
        raise ExportError("Pasta de destino não encontrada; confira se o pen drive está conectado.")


# ------------------------------------------------------------------------------------ plan


def _is_included(row):
    """F26: every readable photo is recorded unless it was left out ("review" mark)."""
    return row["approval_status"] != "review"


def _plan(rev):
    source_dir, rows = rev.export_plan_rows()
    readable = [r for r in rows if r["readable"]]
    by_name = {}
    for row in readable:  # rows are ordered by rel_path
        by_name.setdefault(_fold(f"{_safe_stem(row['rel_path'])}.jpg"), []).append(row)
    names, used = {}, set()
    for group in by_name.values():
        for number, row in enumerate(group, 1):
            stem = _safe_stem(row["rel_path"])
            name = f"{stem}.jpg" if len(group) == 1 else f"{stem}_{number}.jpg"
            while _fold(name) in used:
                number += 1
                name = f"{stem}_{number}.jpg"
            used.add(_fold(name))
            names[row["id"]] = name
    items = [
        {
            "source_id": r["id"],
            "rel_path": r["rel_path"],
            "kind": r["kind"],
            "sha256": r["sha256"],
            "capture": r["capture"],
            "recipe_revision_id": r["current_revision_id"],
            "controls": json.loads(r["controls_json"]) if r["controls_json"] else tone.neutral(),
            "output_name": names[r["id"]],
        }
        for r in readable
        if _is_included(r)
    ]
    pending = sum(1 for r in readable if not _is_included(r))
    failed = len(rows) - len(readable)
    plan = {"items": items, "pending": pending, "failed": failed, "all_names": sorted(used)}
    return source_dir, plan


def build_plan(rev):
    """Every readable photo not left out, on its current revision; `pending` = left out."""
    return _plan(rev)[1]


def _key_for(plan_item, profile, color_space, copyright_text, creator):
    return item_key(
        plan_item["sha256"],
        plan_item["recipe_revision_id"],
        engine_version(plan_item["kind"]),
        profile,
        color_space,
        copyright_text,
        creator,
    )


# ------------------------------------------------------------------------------- estimate


def _dimensions(path, kind):
    """(width, height) of the upright photo, which is what the turn and the crop apply to."""
    if kind == "nef":
        with rawpy.imread(str(path)) as raw:
            size = raw.sizes.raw_width, raw.sizes.raw_height
            return size[::-1] if raw.sizes.flip & 4 else size  # 5 and 6 lie on their side
    with Image.open(path) as image:
        return image.size[::-1] if image.getexif().get(274) in (5, 6, 7, 8) else image.size


def _pixels(path, kind):
    try:
        width, height = _dimensions(path, kind)
        return max(1, int(width) * int(height))
    except Exception:  # noqa: BLE001 - unknown size: assume a large camera frame (overestimate)
        return FALLBACK_PIXELS


def _file_matches_cheaply(path, row):
    try:
        return path.stat().st_size == row["bytes"]
    except OSError:
        return False


def _missing_items(rev, plan, dest, params):
    job = _find_job(rev, dest, params)
    rows = {}
    if job:
        rows = {(i["source_id"], i["item_key"]): i for i in rev.export_items(job["id"])}
    missing = []
    for item in plan["items"]:
        row = rows.get((item["source_id"], _key_for(item, *params)))
        if (
            row
            and row["state"] == "exportada"
            and _file_matches_cheaply(dest / row["output_name"], row)
        ):
            continue
        missing.append(item)
    return missing


_DIM_LOCK = threading.Lock()


def _remember_pixels(key, value):
    with _DIM_LOCK:
        while len(_DIM_CACHE) >= DIM_CACHE_LIMIT:
            _DIM_CACHE.pop(next(iter(_DIM_CACHE)))
        _DIM_CACHE[key] = value


def _cached_pixels(item, source_dir):
    """Pixel count per source hash, remembered so repeated estimates do not reopen files."""
    key = item["sha256"]
    with _DIM_LOCK:
        if key in _DIM_CACHE:
            return _DIM_CACHE[key]
    try:
        width, height = _dimensions(source_dir / item["rel_path"], item["kind"])
    except Exception:  # noqa: BLE001 - unknown size: overestimate, and do not remember it
        return FALLBACK_PIXELS
    value = max(1, int(width) * int(height))
    _remember_pixels(key, value)
    return value


def _cropped_pixels(item, source_dir, geo):
    """Pixels left after the turn and crop; the frame size is remembered per source hash."""
    key = item["sha256"]
    with _DIM_LOCK:
        dims = _FRAME_CACHE.get(key)
    if dims is None:
        try:
            dims = tuple(int(n) for n in _dimensions(source_dir / item["rel_path"], item["kind"]))
        except Exception:  # noqa: BLE001 - unknown size: overestimate, and do not remember it
            return FALLBACK_PIXELS
        with _DIM_LOCK:
            while len(_FRAME_CACHE) >= DIM_CACHE_LIMIT:
                _FRAME_CACHE.pop(next(iter(_FRAME_CACHE)))
            _FRAME_CACHE[key] = dims
    width, height = dims
    crop = geometry.fit_crop(width, height, geo["rotate_deg"], geo["crop"])
    return max(
        1,
        (round(crop[2] * width) - round(crop[0] * width))
        * (round(crop[3] * height) - round(crop[1] * height)),
    )


def _estimate_bytes(missing, source_dir, profile):
    spec = PROFILES[profile]
    factor = spec["bytes_per_pixel"]
    cap = spec["max_side"] ** 2 if spec.get("max_side") else None  # reduced copies: overestimate

    def pixels(item):
        geo = geometry.normalize((item.get("controls") or {}).get("geometry"))
        count = _cropped_pixels(item, source_dir, geo) if geo else _cached_pixels(item, source_dir)
        return min(count, cap) if cap else count

    total = sum(pixels(i) * factor + 256 * 1024 for i in missing)
    return int(total * 1.15)


def _free_bytes(dest, disk_usage):
    try:
        usage = (disk_usage or shutil.disk_usage)(_deepest_existing(dest))
        return int(usage.free)
    except OSError:
        raise ExportError("Não foi possível verificar o espaço livre no destino.") from None


def estimate(
    rev,
    dest,
    *,
    profile="pen_drive",
    color_space="srgb",
    copyright=None,
    creator=None,
    disk_usage=None,
):
    """Photos still to export, conservative bytes needed and bytes free at the destination."""
    copyright_text, creator_text = _check_options(profile, color_space, copyright, creator)
    target = _validate_destination(rev, dest)
    _require_parent(target)
    _check_mixing(rev, [{"target": target, "profile": profile}])
    source_dir, plan = _plan(rev)
    params = (profile, color_space, copyright_text, creator_text)
    return _estimate_for(rev, plan, source_dir, target, params, disk_usage)


def _estimate_for(rev, plan, source_dir, target, params, disk_usage):
    missing = _missing_items(rev, plan, target, params)
    needed = _estimate_bytes(missing, source_dir, params[0]) if missing else 0
    free = _free_bytes(target, disk_usage)
    return {
        "photos": len(missing),
        "bytes_estimated": needed,
        "bytes_free": free,
        "fits": needed <= free,
    }


# ------------------------------------------------------------------------------- rendering


# F86-BEGIN a tela tem a vez (C8)
SCREEN_WAIT_SECONDS = 2.0  # the most one photo waits for the screen to be quiet
SCREEN_STRIPS = 2  # past that, strips side by side while the screen is still in use
_LOCAL = threading.local()  # the photo being written on this thread


class _Photo:
    """One photo of a writing run: its waiting budget and the 8 bits its destinations share."""

    def __init__(self, control, share):
        self.control, self.share = control, share
        self.left = SCREEN_WAIT_SECONDS
        self.made = {}  # colour space -> (linear, picture, profile)

    def stopping(self):
        control = self.control
        return control is not None and (control.pause_requested or control.cancel_requested)

    def wait(self):
        """Let the screen go first; no lock is held, and a request to stop ends the wait."""
        if self.left > 0 and vez.ativa() and not self.stopping():
            began = time.monotonic()
            vez.esperar(self.stopping, teto=self.left)
            self.left -= time.monotonic() - began


@contextmanager
def _photo_turn(control, share=False):
    previous = getattr(_LOCAL, "photo", None)
    _LOCAL.photo = _Photo(control, share)
    try:
        yield
    finally:
        _LOCAL.photo = previous


def _wait_turn():
    photo = getattr(_LOCAL, "photo", None)
    if photo is not None:
        photo.wait()


class _Queue:
    """The strips of one step on the writing's threads: all of them, or two while she works."""

    def __init__(self, most=None):
        self.most = most or STRIPS  # side by side while the screen is quiet
        self.photo = getattr(_LOCAL, "photo", None)
        self.running = set()

    def submit(self, work, *args):
        photo = self.photo
        if photo is not None:
            photo.wait()
        while True:
            crowded = photo is not None and not photo.stopping() and vez.ativa()
            if len(self.running) < (min(SCREEN_STRIPS, self.most) if crowded else self.most):
                break
            _done, self.running = wait(self.running, return_when=FIRST_COMPLETED)
        future = _STRIPS.submit(work, *args)
        self.running.add(future)
        return future


# F86-END a tela tem a vez (C8)


def load_full_linear(path, kind):
    """The whole photo at native size as linear sRGB (float32, upright), before any change."""
    if kind == "nef":
        with rawpy.imread(str(path)) as raw:
            if raw.sizes.raw_height * raw.sizes.raw_width > develop.MAX_PIXELS:
                raise ValueError("Dimensões fora do limite")
            rgb = raw.postprocess(**color.nef_params(half_size=False))
        linear = np.clip(rgb.astype(np.float32) / 65535, 0.0, 1.0)
        del rgb
    else:
        linear = _jpeg_linear(path)
    return linear


def _jpeg_linear(path):
    """`develop.load_linear` at native size, linearised by one table call on three channels."""
    with Image.open(path) as original:
        if original.format not in {"JPEG", "MPO"}:
            raise ValueError("Formato inesperado")
        if original.width * original.height > develop.MAX_PIXELS:
            raise ValueError("Dimensões fora do limite")
        original.seek(0)
        original.draft("RGB", features.draft_box(original.size, max(original.size) * 2))
        pixels, _ = color.convert(original, True)
        pixels.info["exif"] = original.getexif().tobytes()
        pixels = ImageOps.exif_transpose(pixels)
    return cv2.LUT(np.asarray(pixels), features.LINEAR_8BIT.reshape(1, 256))


def render_linear(path, kind, controls):
    """Full-resolution linear sRGB (float32, upright) with the recipe applied."""
    _wait_turn()
    linear = load_full_linear(path, kind)
    linear = geometry.apply(linear, controls.get("geometry"))  # turn and crop before tone
    return _apply_strips(linear, controls)


# F44-BEGIN filtros em faixas
STRIP_ROWS = 160  # at 256 and 192 the 24 MP rehearsal did not clearly reach 30% less peak memory
STRIP_MIN_PIXELS = 1_000_000  # manual detail is only toned in strips on a big picture
STRIPS = max(1, min(6, os.cpu_count() or 1))
_STRIPS = ThreadPoolExecutor(max_workers=STRIPS)  # of the writing only, never of the screen


def _in_strips(work, rows):
    """`work(top)` for every strip, side by side, giving the screen its turn in between."""
    queue = _Queue()
    for done in [queue.submit(work, top) for top in range(0, rows, STRIP_ROWS)]:
        done.result()


def _margin(controls):
    """How far, in rows, the filters of a recipe without manual detail reach."""
    noise = detail.AUTO_NOISE_REACH if controls["denoise"] > 0 else 0
    return noise + (detail.AUTO_SHARPEN_REACH if controls["sharpen"] > 0 else 0)


def _apply_strips(linear, controls):
    """`tone.apply` in overlapping horizontal strips: the same pixels, sooner and in less memory.

    Manual detail already runs in tiles of its own: only what comes before and after it is cut.
    """
    rows = linear.shape[0]
    if controls.get("detail"):
        if linear.shape[0] * linear.shape[1] < STRIP_MIN_PIXELS:
            return tone.apply(linear, controls)
        return _detail_strips(linear, controls)
    if rows <= STRIP_ROWS:
        return tone.apply(linear, controls)
    margin = _margin(controls)
    out = np.empty(linear.shape, np.float32)

    def one(top):
        up = max(top - margin, 0)
        done = tone.apply(linear[up : top + STRIP_ROWS + margin], controls)
        out[top : top + STRIP_ROWS] = done[top - up : top - up + STRIP_ROWS]

    _in_strips(one, rows)
    return out


def _detail_strips(linear, controls):
    """`tone.apply` with a manual `detail` block: tone and finish in strips, detail in its tiles."""
    toned = np.empty(linear.shape, np.float32)

    def tone_one(top):
        toned[top : top + STRIP_ROWS] = tone._toned(linear[top : top + STRIP_ROWS], controls)

    _in_strips(tone_one, linear.shape[0])
    out = detail.run(toned, controls, queue=_Queue(detail.WORKERS))
    toned = None  # its memory is free before the finish
    vibrance = float(controls.get("vibrance", 0.0))
    mono = controls.get("bw", False)

    def finish(top):  # the end of `tone.apply`, pixel by pixel; the tests compare both
        x = out[top : top + STRIP_ROWS]
        if vibrance != 0.0 and not mono:
            high, low = x.max(axis=-1), x.min(axis=-1)
            saturation = np.clip((high - low) / np.maximum(high, 1e-6), 0, 1)
            y = (x @ tone.LUMA)[..., None]
            x = y + (x - y) * (1 + np.float32(vibrance) * (1 - saturation))[..., None]
        if mono:
            gray = x @ tone.LUMA
            x = np.stack([gray, gray, gray], axis=-1)
        out[top : top + STRIP_ROWS] = np.clip(x, 0, 1)

    _in_strips(finish, linear.shape[0])
    return out


# F44-END filtros em faixas


# ----------------------------------------------------------------------------- colour/ICC

_SRGB_TO_ADOBE = np.array(
    [[0.7152, 0.2848, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0412, 0.9588]], dtype=np.float32
)
_ADOBE_GAMMA = 563 / 256


def _s15(value):
    return struct.pack(">i", round(value * 65536))


def _xyz_tag(x, y, z):
    return b"XYZ \0\0\0\0" + _s15(x) + _s15(y) + _s15(z)


def _desc_tag(text):
    ascii_text = text.encode("ascii") + b"\0"
    return (
        b"desc\0\0\0\0"
        + struct.pack(">I", len(ascii_text))
        + ascii_text
        + b"\0" * 8  # empty unicode description
        + b"\0\0\0"  # empty scriptcode description
        + b"\0" * 67
    )


def _matrix_profile(description, note, colorants, curve):
    """Matrix/TRC v2 display profile (D50 PCS) from three colorants and one shared curve."""
    tags = {
        b"desc": _desc_tag(description),
        b"cprt": b"text\0\0\0\0" + note.encode("ascii") + b"\0",
        b"wtpt": _xyz_tag(0.9642, 1.0, 0.8249),
        b"rXYZ": _xyz_tag(*colorants[0]),
        b"gXYZ": _xyz_tag(*colorants[1]),
        b"bXYZ": _xyz_tag(*colorants[2]),
        b"rTRC": curve,
        b"gTRC": curve,
        b"bTRC": curve,
    }
    table_size = 4 + 12 * len(tags)
    offset = 128 + table_size
    table, body = b"", b""
    for sig, data in tags.items():
        table += sig + struct.pack(">II", offset + len(body), len(data))
        body += data + b"\0" * (-len(data) % 4)
    header = bytearray(128)
    struct.pack_into(">I", header, 0, 128 + table_size + len(body))
    struct.pack_into(">I", header, 8, 0x02100000)
    header[12:16], header[16:20], header[20:24] = b"mntr", b"RGB ", b"XYZ "
    struct.pack_into(">6H", header, 24, 2026, 1, 1, 0, 0, 0)
    header[36:40], header[40:44] = b"acsp", b"APPL"
    header[68:80] = _s15(0.9642) + _s15(1.0) + _s15(0.8249)
    return bytes(header) + struct.pack(">I", len(tags)) + table + body


@functools.cache
def adobe_rgb_profile():
    """Profile compatible with Adobe RGB (1998), built locally."""
    curve = b"curv\0\0\0\0" + struct.pack(">I", 1) + struct.pack(">H", 563)
    return _matrix_profile(
        "Adobe RGB (1998)",
        "Perfil local compativel com Adobe RGB (1998)",
        ((0.60974, 0.31111, 0.01947), (0.20528, 0.62567, 0.06087), (0.14919, 0.06322, 0.74457)),
        curve,
    )


@functools.cache
def srgb_profile():
    """sRGB as a v2 matrix/TRC profile with a tabulated curve (wide viewer compatibility)."""
    steps = 1024
    values = []
    for i in range(steps):
        v = i / (steps - 1)
        linear = v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
        values.append(round(linear * 65535))
    curve = b"curv\0\0\0\0" + struct.pack(">I", steps) + struct.pack(f">{steps}H", *values)
    return _matrix_profile(
        "sRGB IEC61966-2.1",
        "Perfil sRGB local (matriz e curva tabulada)",
        ((0.43607, 0.22249, 0.01392), (0.38515, 0.71687, 0.09708), (0.14307, 0.06061, 0.71410)),
        curve,
    )


def _adobe8(x):
    """The Adobe RGB curve in 8 bits, for x in 0..1: what the table repeats bit by bit."""
    return np.rint(x ** (1 / _ADOBE_GAMMA) * 255).astype(np.uint8)


@functools.cache
def _adobe_table():
    """As the sRGB table of `develop`: `(entry + low 16 bits) >> 16` is the level."""
    one = int(np.float32(1).view(np.int32))
    levels = np.arange(1, 256)
    first, high = np.zeros(255, np.int64), np.full(255, one, np.int64)
    while (first < high).any():
        middle = (first + high) // 2
        reached = _adobe8(middle.astype(np.int32).view(np.float32)) >= levels
        high = np.where(reached, middle, high)
        first = np.where(reached, first, middle + 1)
    starts = np.arange((one >> 16) + 1) << 16
    table = (np.searchsorted(first, starts, "left") << 16).astype(np.int32)
    table[first >> 16] += (0x10000 - (first & 0xFFFF)).astype(np.int32)
    return table


def _adobe_encode(linear):
    linear = np.asarray(linear, dtype=np.float32)
    out = np.empty(linear.shape, np.uint8)
    table = _adobe_table()

    def one(top):
        x = np.clip(linear[top : top + STRIP_ROWS], 0.0, 1.0) @ _SRGB_TO_ADOBE.T
        x = np.fmin(np.fmax(x, 0, out=x), 1, out=x)  # not a number is black
        x += np.float32(0)  # no negative zero: its bits are not an index
        bits = x.view(np.int32)
        value = table.take(bits >> 16)
        bits &= 0xFFFF
        value += bits
        value >>= 16
        out[top : top + STRIP_ROWS] = value

    _in_strips(one, linear.shape[0])
    return Image.fromarray(out, "RGB")


def _to_image(linear, color_space):
    photo = getattr(_LOCAL, "photo", None)
    made = photo.made.get(color_space) if photo is not None else None
    if made is not None and made[0] is linear:
        return made[1], made[2]
    if color_space == "srgb":
        image, icc = develop.encode(linear, pool=_Queue()), srgb_profile()
    else:
        image, icc = _adobe_encode(linear), adobe_rgb_profile()
    if photo is not None and photo.share:  # another destination takes the very same picture
        photo.made[color_space] = (linear, image, icc)
    return image, icc


# ---------------------------------------------------------------------------- metadata/JPEG


def _utf8(value):
    return value.encode("utf-8")


def _ascii(text):
    mapped = text.replace("©", "(c)").replace("®", "(R)").replace("™", "(TM)")
    return unicodedata.normalize("NFKD", mapped).encode("ascii", "ignore").decode("ascii").strip()


def _exif_bytes(capture, copyright_text, creator):
    """EXIF text tags are ASCII by specification: transliterated here, UTF-8 lives in IPTC."""
    exif = Image.Exif()
    usable_capture = capture if capture and CAPTURE_PATTERN.match(capture) else None
    if usable_capture:
        exif.get_ifd(34665)[36867] = usable_capture
    if creator and _ascii(creator):
        exif[315] = _ascii(creator)
    if copyright_text and _ascii(copyright_text):
        exif[33432] = _ascii(copyright_text)
    return exif.tobytes() if (usable_capture or len(exif)) else b""


def _iptc_segment(copyright_text, creator):
    if not (creator or copyright_text):
        return b""
    records = [(1, 90, b"\x1b%G")]
    if creator:
        records.append((2, 80, _utf8(creator)))
    if copyright_text:
        records.append((2, 116, _utf8(copyright_text)))
    data = b"".join(
        b"\x1c" + bytes([record, dataset]) + struct.pack(">H", len(value)) + value
        for record, dataset, value in records
    )
    block = b"8BIM\x04\x04\x00\x00" + struct.pack(">I", len(data)) + data + b"\0" * (len(data) % 2)
    payload = b"Photoshop 3.0\0" + block
    return b"\xff\xed" + struct.pack(">H", len(payload) + 2) + payload


def _fit_long_side(image, limit):
    """Reduce (never enlarge) so the longer side is at most `limit` pixels."""
    longest = max(image.size)
    if longest <= limit:
        return image
    scale = limit / longest
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    return image.resize(size, Image.Resampling.LANCZOS)


def _watermark(image, creator):
    """Semi-transparent diagonal text ("PROVA" and the creator's name) over an 8-bit image."""
    name = _ascii(creator)[:40] if creator else ""  # the built-in font has no accented glyphs
    label = f"PROVA - {name}" if name else "PROVA"
    width, height = image.size
    size = max(14, round(max(width, height) / 24))
    font = ImageFont.load_default(size=size)
    left, top, right, bottom = font.getbbox(label)
    text_w, text_h = max(1, right - left), max(1, bottom - top)
    diag = int(math.hypot(width, height)) + 2
    fill = Image.new("L", (diag, diag), 0)
    outline = Image.new("L", (diag, diag), 0)
    draw_fill, draw_outline = ImageDraw.Draw(fill), ImageDraw.Draw(outline)
    step_x, step_y = int(text_w * 1.6), int(text_h * 3.2)
    stroke = max(1, size // 18)
    for row, y in enumerate(range(-text_h, diag, step_y)):
        for x in range(-(row % 2) * step_x // 2, diag, step_x):
            draw_outline.text((x, y), label, font=font, fill=255, stroke_width=stroke)
            draw_fill.text((x, y), label, font=font, fill=255)
    box = ((diag - width) // 2, (diag - height) // 2)
    box += (box[0] + width, box[1] + height)
    light = np.asarray(fill.rotate(30, Image.Resampling.BICUBIC).crop(box), dtype=np.float32)
    dark = np.asarray(outline.rotate(30, Image.Resampling.BICUBIC).crop(box), dtype=np.float32)
    pixels = np.asarray(image, dtype=np.float32)
    pixels = pixels * (1 - (dark / 255 * 0.35)[..., None])
    alpha = (light / 255 * 0.45)[..., None]
    pixels = pixels * (1 - alpha) + 255 * alpha
    return Image.fromarray(np.rint(pixels).clip(0, 255).astype(np.uint8), "RGB")


def encode_jpeg(linear, profile, color_space, capture, copyright_text, creator):
    """JPEG bytes with embedded ICC and only capture date, Creator and Copyright metadata."""
    spec = PROFILES[profile]
    image, icc = _to_image(linear, color_space)
    if spec.get("max_side"):
        image = _fit_long_side(image, spec["max_side"])
    if spec["watermark"]:
        image = _watermark(image, creator)
    options = {
        "quality": spec["quality"],
        "optimize": spec["optimize"],
        "icc_profile": icc,
        "extra": _iptc_segment(copyright_text, creator),
    }
    exif = _exif_bytes(capture, copyright_text, creator)
    if exif:
        options["exif"] = exif
    if spec["subsampling"] is not None:
        options["subsampling"] = spec["subsampling"]
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", **options)
    return buffer.getvalue(), image.size


# --------------------------------------------------------------------------- safe writing


def _our_profiles(color_space=None):
    profiles = {"srgb": srgb_profile, "adobe_rgb": adobe_rgb_profile}
    return [make() for space, make in profiles.items() if color_space in (None, space)]


def validate_output(path, expected_size, color_space=None):
    """Decode fully and check size, orientation and that the ICC is exactly the destination's
    (one of ours when `color_space` is not given).

    No colour conversion here: that our profiles convert to sRGB is proved by the tests.
    """
    try:
        ok = _inspect_large(path, expected_size, _our_profiles(color_space))
    except ExportError:
        raise
    except Exception:  # noqa: BLE001 - any decode failure means the output is unusable
        ok = False
    if not ok:
        raise ExportError("A foto gravada não passou na conferência.")


def _inspect_large(path, expected_size, profiles=None):
    with guarded_warnings(), Image.open(path) as image:
        if image.format != "JPEG" or image.mode != "RGB":
            return False
        if image.size != tuple(expected_size) or image.getexif().get(274, 1) != 1:
            return False
        if image.info.get("icc_profile") not in (profiles or _our_profiles()):
            return False
        image.load()
    return True


def _write_temp(path, data):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | _O_BINARY, 0o644)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view) :]
        os.fsync(fd)
    finally:
        os.close(fd)


def _classify_destination_error(exc):
    full = {errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)}
    gone = {errno.ENODEV, errno.ENXIO, errno.EROFS, errno.ENOTCONN, errno.EIO}
    gone.add(getattr(errno, "ESTALE", 0))
    if exc.errno in full:
        raise _JobPause(PAUSE_FULL) from None
    if (
        isinstance(exc, FileNotFoundError | NotADirectoryError)
        or exc.errno in gone
        or getattr(exc, "winerror", None) in (21, 1117)
    ):
        raise _JobPause(PAUSE_GONE) from None
    raise _ItemFailure(REASON_WRITE) from None


def _unlink_quietly(path):
    """Best effort. True when the file is gone; False when it may still be there."""
    try:
        path.unlink()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return True


def _removed(path):
    """True only when this call deleted the file. An absent one proves nothing: the folder may be
    gone, or be another drive at the same path, so its record must stay."""
    try:
        path.unlink()
    except OSError:
        return False
    return True


def _ident(info):
    """Identity of the empty file we reserved: inode + mtime (never the device number).

    The device number can change when a removable drive is remounted, so it is not used.
    Some FAT/exFAT mounts report st_ino == 0; then mtime + ctime identify the file. Callers also
    require a regular file of size 0. Identities stored in an older format never match.
    """
    if info.st_ino:
        return f"i:{info.st_ino}:{info.st_mtime_ns}"
    return f"m:{info.st_mtime_ns}:{info.st_ctime_ns}"


def _is_our_reservation(path, ident):
    """Regular, empty and exactly the file we created (identity recorded after O_EXCL)."""
    try:
        info = path.lstat()
    except OSError:
        return False
    return (
        stat.S_ISREG(info.st_mode) and info.st_size == 0 and bool(ident) and _ident(info) == ident
    )


def _remove_own_reservation(path, ident):
    """Remove our empty reservation, never another file. False only when it may still be ours."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    if not _is_our_reservation(path, ident) or not stat.S_ISREG(info.st_mode):
        return True  # not (or no longer) the file we created: leave it alone
    return _unlink_quietly(path)


def _promote(tmp, final):
    for attempt in range(1, REPLACE_ATTEMPTS + 1):
        try:
            os.replace(tmp, final)
            return
        except PermissionError:
            if attempt == REPLACE_ATTEMPTS:
                raise _ItemFailure(REASON_LOCKED) from None
            time.sleep(REPLACE_RETRY_DELAY)
        except OSError as exc:
            _classify_destination_error(exc)


# EXCLUSIVE-RENAME-BEGIN
_RENAME_EXCL = 0x4  # macOS <sys/stdio.h>: fail instead of replacing
_NO_EXCLUSIVE = {errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL, errno.ENOSYS}


@functools.cache
def _renamex_np():
    if sys.platform != "darwin":
        return None
    function = getattr(ctypes.CDLL(None, use_errno=True), "renamex_np", None)
    if function is not None:
        function.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
    return function


def _rename_exclusive(tmp, final):
    """Rename that never replaces. False when this system or volume cannot promise that."""
    if os.name == "nt":
        os.rename(tmp, final)  # Windows refuses an existing name
        return True
    function = _renamex_np()
    if function is None:
        return False
    if function(os.fsencode(tmp), os.fsencode(final), _RENAME_EXCL) == 0:
        return True
    code = ctypes.get_errno()
    if code in _NO_EXCLUSIVE:
        return False
    raise OSError(code, os.strerror(code))  # EEXIST arrives as FileExistsError


def _promote_exclusive(tmp, final):
    """Give the finished temporary its name. False when the reservation method is needed."""
    for attempt in range(1, REPLACE_ATTEMPTS + 1):
        try:
            return _rename_exclusive(tmp, final)
        except FileExistsError:
            raise _ItemFailure(REASON_EXISTS) from None
        except PermissionError:
            if attempt == REPLACE_ATTEMPTS:
                raise _ItemFailure(REASON_LOCKED) from None
            time.sleep(REPLACE_RETRY_DELAY)
        except OSError as exc:
            _classify_destination_error(exc)


# EXCLUSIVE-RENAME-END


def _ensure_current(rev, plan_item):
    """Re-read the left-out mark and recipe: a changed photo is never exported with the old recipe."""
    current = rev.export_check_current(plan_item["source_id"])
    if not current["approved"] or current["revision_id"] != plan_item["recipe_revision_id"]:
        raise _Skipped


def _write_safely(ctx, plan_item, row, data, size, recover):
    rev, dest = ctx["rev"], ctx["dest"]
    item_id, final = row["id"], dest / row["output_name"]
    # a name still registered was not seen leaving (folder gone): use it again, keep the record
    inherited = TEMP_PATTERN.match(row.get("temp_name") or "")
    tmp = dest / (inherited[0] if inherited else f".fotolote-{secrets.token_hex(16)}.part")
    owns_final = False
    ident = row.get("reservation_ident") if recover else None
    try:
        rev.export_set_temp(item_id, tmp.name)  # registered as ours BEFORE it exists
        try:
            _write_temp(tmp, data)
        except OSError as exc:
            _classify_destination_error(exc)
        try:
            validate_output(tmp, size, ctx["color_space"])
            if _sha256_file(tmp) != hashlib.sha256(data).hexdigest():
                raise ExportError("Gravação divergente.")
        except ExportError:
            raise _ItemFailure(REASON_INVALID) from None
        except OSError as exc:
            _classify_destination_error(exc)
        if not recover:
            if _final_size(final) is not None:  # checked BEFORE marking: a marker means "was free"
                raise _ItemFailure(REASON_EXISTS)
            if ctx["profile"] not in RESERVE_PROFILES:
                # expected size/hash first, so a crash right after the rename is adopted; the
                # marker never authorises replacing anything
                rev.export_set_reservation(
                    item_id, RESERVING, len(data), hashlib.sha256(data).hexdigest()
                )
                _ensure_current(rev, plan_item)
                if _promote_exclusive(tmp, final):
                    if not inherited:
                        rev.export_set_temp(item_id, None)
                    return
            rev.export_set_reservation(item_id, RESERVING)
            try:
                fd = os.open(final, os.O_CREAT | os.O_EXCL | os.O_WRONLY | _O_BINARY, 0o644)
                try:
                    ident = _ident(os.fstat(fd))  # recorded only AFTER the exclusive create
                finally:
                    os.close(fd)
            except FileExistsError:
                rev.export_set_reservation(item_id, None)
                raise _ItemFailure(REASON_EXISTS) from None
            except OSError as exc:
                rev.export_set_reservation(item_id, None)
                _classify_destination_error(exc)
        owns_final = True
        # expected size/hash are recorded BEFORE the replace, so a crash right after it is adopted
        rev.export_set_reservation(
            item_id, RESERVED, len(data), hashlib.sha256(data).hexdigest(), ident
        )
        _ensure_current(rev, plan_item)
        if not _is_our_reservation(final, ident):  # swapped or written to since we reserved it
            owns_final = False
            raise _ItemFailure(REASON_EXISTS)
        _promote(tmp, final)
        owns_final = False
        if not inherited:
            rev.export_set_temp(item_id, None)
    except Exception:
        if _removed(tmp) and not inherited:
            rev.export_set_temp(item_id, None)
        # forgotten only if seen: with the folder gone, the empty file is still ours to resume
        if owns_final and os.path.lexists(final) and _remove_own_reservation(final, ident):
            rev.export_set_reservation(item_id, None)
        raise


def _sha256_file(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _hash_or_pause(path):
    try:
        return _sha256_file(path)
    except OSError:
        raise _JobPause(PAUSE_GONE) from None


def _clean_registered_temps(rev, dest):
    """Remove only temporaries this session registered for this folder, whatever the job
    (never other `.part` files)."""
    for job in rev.export_all_jobs():
        if not _same_dir(job["destination"], dest):
            continue
        for item in rev.export_temp_items(job["id"]):
            name = item["temp_name"]
            if not TEMP_PATTERN.match(name) or _removed(dest / name):
                rev.export_set_temp(item["id"], None)


# ------------------------------------------------------------------------------ one photo


def _final_size(final):
    """None when absent, -1 when not a regular file, else its size. Drive trouble pauses."""
    try:
        info = final.lstat()
    except FileNotFoundError:
        return None
    except OSError:
        raise _JobPause(PAUSE_GONE) from None
    return info.st_size if stat.S_ISREG(info.st_mode) else -1


def _render_bytes(ctx, plan_item):
    try:
        linear = ctx["render"](
            ctx["source_dir"] / plan_item["rel_path"], plan_item["kind"], plan_item["controls"]
        )
        return encode_jpeg(
            linear,
            ctx["profile"],
            ctx["color_space"],
            plan_item["capture"],
            ctx["copyright"],
            ctx["creator"],
        )
    except Exception:  # noqa: BLE001 - reason is generic on purpose (no paths, no EXIF)
        raise _ItemFailure(REASON_UNREADABLE) from None


def _export_one(ctx, plan_item, row):
    """Export a single photo. Returns the final item state; raises _ItemFailure/_JobPause."""
    rev, dest = ctx["rev"], ctx["dest"]
    final = dest / row["output_name"]
    _ensure_current(rev, plan_item)
    if len(str(final)) > MAX_PATH_CHARS:
        raise _ItemFailure(REASON_LONG)
    on_disk = _final_size(final)
    empty = REASON_EMPTY.format(row["output_name"])  # never removed: it may not be ours
    if row["output_sha256"] and on_disk is not None:
        if on_disk == row["bytes"] and _hash_or_pause(final) == row["output_sha256"]:
            return "exportada"
        raise _ItemFailure(empty if on_disk == 0 else REASON_ALTERED)
    recover = False
    if on_disk is not None:
        if (
            row["pending_sha256"]
            and on_disk == row["pending_bytes"]
            and _hash_or_pause(final) == row["pending_sha256"]
        ):  # promoted just before an interruption: adopt it, no re-render
            rev.export_update_item(
                row["id"], "exportada", size=on_disk, sha256=row["pending_sha256"]
            )
            return "exportada"
        recover = (
            row["reservation_state"] == RESERVED
            and on_disk == 0
            and _is_our_reservation(final, row["reservation_ident"])
        )
        if not recover:
            raise _ItemFailure(empty if on_disk == 0 else REASON_EXISTS)
    try:
        current = ctx.get("digest", digest)(ctx["source_dir"] / plan_item["rel_path"])
    except FileNotFoundError:
        raise _ItemFailure(REASON_MISSING) from None
    except OSError:
        raise _ItemFailure(REASON_UNREADABLE) from None
    if current != plan_item["sha256"]:
        raise _ItemFailure(REASON_CHANGED)
    data, size = _render_bytes(ctx, plan_item)
    _write_safely(ctx, plan_item, row, data, size, recover)
    rev.export_update_item(
        row["id"], "exportada", size=len(data), sha256=hashlib.sha256(data).hexdigest()
    )
    return "exportada"


# ------------------------------------------------------------------------------- the queue


def _revision_name(name, revision_id, key, taken):
    stem = Path(name).stem
    candidates = [f"{stem}_r{revision_id}.jpg", f"{stem}_r{revision_id}_{key[:8]}.jpg"]
    candidates += [f"{stem}_r{revision_id}_{n}.jpg" for n in range(2, 1000)]
    return next(c for c in candidates if _fold(c) not in taken)


def _profile_name(name, profile):
    """Proof copies carry a `-prova` suffix before the extension."""
    if profile != PROVA:
        return name
    return f"{Path(name).stem}-prova{Path(name).suffix}"


def _adopt_published(rev, dest):
    """A photo published just before an interruption is ours when its bytes are the recorded
    ones: confirm it, so a newer recipe goes to a `_r` name. Anything else is left as it is."""
    for job in rev.export_all_jobs():
        if not _same_dir(job["destination"], dest):
            continue
        for item in rev.export_pending_items(job["id"]):
            path = dest / item["output_name"]
            with suppress(OSError):
                info = path.lstat()
                if (
                    stat.S_ISREG(info.st_mode)
                    and info.st_size == item["pending_bytes"]
                    and _sha256_file(path) == item["pending_sha256"]
                ):
                    rev.export_update_item(
                        item["id"], "exportada", size=info.st_size, sha256=item["pending_sha256"]
                    )


def _own_reservations(rev, dest):
    """name -> item holding it: the empty files we created here that are still as we left them."""
    return {
        _fold(item["output_name"]): item
        for item in rev.export_reservations(_equivalent_destinations(rev, dest))
        if _is_our_reservation(dest / item["output_name"], item["reservation_ident"])
    }


def _resolve_names(rev, job_id, dest, plan, params):
    """Create/find one item row per planned photo, keeping names stable and never reusing ours."""
    _adopt_published(rev, dest)
    owned = rev.export_destination_owned(_equivalent_destinations(rev, dest))
    existing = {(i["source_id"], i["item_key"]): i for i in rev.export_items(job_id)}
    taken = owned | set(plan["all_names"]) | {_fold(i["output_name"]) for i in existing.values()}
    reserved = _own_reservations(rev, dest)
    rows = {}
    for item in plan["items"]:
        key = _key_for(item, *params)
        known = existing.get((item["source_id"], key))
        name = known["output_name"] if known else _profile_name(item["output_name"], params[0])
        if not known and _fold(name) in owned:  # an earlier export of ours owns the plain name
            name = _revision_name(name, item["recipe_revision_id"], key, taken)
            taken.add(_fold(name))
        ensure = (job_id, item["source_id"], item["recipe_revision_id"], key, name)
        row = rev.export_ensure_item(*ensure)
        # reserved under another key (recipe or version changed): the same file, not a stranger
        held = reserved.pop(_fold(row["output_name"]), None)
        if held is not None and held["id"] != row["id"]:
            rev.export_take_reservation(held["id"], row["id"])
            row = rev.export_ensure_item(*ensure)
        rows[item["source_id"]] = row
    for held in reserved.values():  # no photo of this recording will fill these: take back
        if _remove_own_reservation(dest / held["output_name"], held["reservation_ident"]):
            rev.export_drop_reservation(held["id"])
    return rows


def _finish(rev, job_id, state, reason=None):
    rev.export_set_job_state(job_id, state, reason)
    return {
        "job_id": job_id,
        "state": state,
        "pause_reason": reason,
        "summary": summarize(rev, job_id),
    }


def _process_photo(ctx, plan_item, row):
    """One photo for one destination. None when done or skipped, else the reason to pause."""
    rev = ctx["rev"]
    try:
        state = _export_one(ctx, plan_item, row)
        rev.export_update_item(row["id"], state)
    except _JobPause as pause:
        rev.export_update_item(row["id"], "pendente")
        return pause.reason
    except _Skipped:
        rev.export_update_item(row["id"], "pendente")
    except _ItemFailure as failure:
        rev.export_update_item(row["id"], "falha", reason=failure.reason)
    except Exception as exc:  # noqa: BLE001 - one broken photo must not stop the queue
        reason = f"erro inesperado ao exportar esta foto ({type(exc).__name__})"
        rev.export_update_item(row["id"], "falha", reason=reason)
    return None


def _loop(ctx, plan, rows):
    rev, control = ctx["rev"], ctx["control"]
    for plan_item in plan["items"]:
        if control is not None and control.cancel_requested:
            return "cancelada", None
        if control is not None and control.pause_requested:
            return "pausada", PAUSE_USER
        if ctx["heartbeat"].lost or not rev.export_renew_lease(ctx["owner"]):
            return "pausada", PAUSE_LEASE
        with _photo_turn(control):
            pause = _process_photo(ctx, plan_item, rows[plan_item["source_id"]])
        if pause is not None:
            return "pausada", pause
    return "concluida", None


class _Heartbeat(threading.Thread):
    """Renews the lease on a timer for the whole run, however slow a render or the plan is."""

    def __init__(self, rev, owner):
        super().__init__(daemon=True)
        self._rev, self._owner = rev, owner
        self._stop_event = threading.Event()
        self.lost = False

    def run(self):
        while not self._stop_event.wait(HEARTBEAT_INTERVAL):
            try:
                if not self._rev.export_renew_lease(self._owner):
                    self.lost = True
                    return
            except sqlite3.Error:
                continue  # transient lock: try again on the next beat

    def stop(self):
        self._stop_event.set()
        if self.is_alive():
            self.join(timeout=5)


def busy_wait_seconds(rev):
    """Seconds until a live export lease on this session expires (0 when free)."""
    info = rev.export_lease_info()
    now = time.time()
    if info is None or info["renewed_at"] > now + 5.0:
        return 0
    return max(0, math.ceil(info["renewed_at"] + LEASE_TTL - now))


def _guard_key(rev):
    return (os.path.normcase(os.path.realpath(rev.db_path)), rev.session_id)


@contextmanager
def _lease_scope(rev):
    """One export pass per session: in-process guard, SQLite lease and its heartbeat."""
    guard = _guard_key(rev)
    with _ACTIVE_LOCK:
        if guard in _ACTIVE:
            raise ExportError(BUSY_MESSAGE)
        _ACTIVE.add(guard)
    owner = secrets.token_hex(8)
    leased = False
    heartbeat = None
    try:
        try:
            leased = rev.export_acquire_lease(owner, LEASE_TTL)
        except sqlite3.Error:
            raise ExportError(
                "O banco da sessão está ocupado; tente de novo em instantes."
            ) from None
        if not leased:
            raise ExportError(BUSY_MESSAGE)
        heartbeat = _Heartbeat(rev, owner)
        heartbeat.start()
        yield owner, heartbeat
    finally:
        if heartbeat is not None:
            heartbeat.stop()
        if leased:
            with suppress(Exception):  # releasing must not depend on anything else
                rev.export_release_lease(owner)
        with _ACTIVE_LOCK:
            _ACTIVE.discard(guard)


def _mark_interrupted(rev, job_ids):
    """Jobs still marked as running after an interruption become resumable (never masks)."""
    for job_id in job_ids:
        with suppress(Exception):
            current = rev.export_get_job(job_id)
            if current and current["state"] == "em_andamento":
                rev.export_set_job_state(job_id, "pausada", "exportação interrompida")


# ------------------------------------------------------------------ mixing rules (F13)


def _is_prova(profile):
    return profile == PROVA


def _inside(child, parent):
    c, p = [_fold(x) for x in child.parts], [_fold(x) for x in parent.parts]
    return len(c) > len(p) and c[: len(p)] == p


def _related(first, second):
    """Same or nested folder. Text is folded too: on case-insensitive disks two folders that
    do not exist yet and differ only by case or Unicode form are the same folder."""
    first, second = Path(first), Path(second)
    same_text = [_fold(x) for x in first.parts] == [_fold(x) for x in second.parts]
    return same_text or _same_dir(first, second) or _inside(first, second) or _inside(second, first)


def _check_mixing(rev, lines):
    """Folders of one pass never overlap; a proof never shares a folder with clean deliveries."""
    for index, first in enumerate(lines):
        for second in lines[index + 1 :]:
            if not _related(first["target"], second["target"]):
                continue
            mixed = _is_prova(first["profile"]) != _is_prova(second["profile"])
            raise ExportError(PROVA_SEPARATE if mixed else MIX_SAME)
    prior = rev.export_known_destinations()
    for line in lines:
        for job in prior:
            if _is_prova(job["profile"]) != _is_prova(line["profile"]) and _related(
                job["destination"], line["target"]
            ):
                raise ExportError(PROVA_SEPARATE)


def _normalize_destinations(destinations):
    if not isinstance(destinations, list | tuple) or not 1 <= len(destinations) <= MAX_DESTINATIONS:
        raise ExportError(f"Escolha de 1 a {MAX_DESTINATIONS} destinos.")
    entries = []
    for entry in destinations:
        if (
            not isinstance(entry, dict)
            or not entry.get("dest")
            or not isinstance(entry["dest"], str | os.PathLike)
        ):
            raise ExportError("Informe a pasta onde as fotos prontas serão gravadas.")
        entries.append(entry)
    return entries


def _build_line(rev, entry):
    profile = entry.get("profile", "pen_drive")
    color_space = entry.get("color_space", "srgb")
    _check_line(profile, color_space)
    target = _validate_destination(rev, entry["dest"])
    line = {
        "target": target,
        "profile": profile,
        "color_space": color_space,
        "job_id": entry.get("job_id"),
        "batch_id": entry.get("batch_id"),
        "batch_pos": entry.get("batch_pos"),
        "job": None,
    }
    return line


def _volume_key(path):
    """Device of the deepest existing folder: destinations on one volume share its free space."""
    existing = _deepest_existing(path)
    try:
        return os.stat(existing).st_dev
    except OSError:
        return str(existing)


def _estimate_lines(rev, plan, source_dir, lines, disk_usage):
    """Per-line estimate; lines on the same volume are checked against the same free space."""
    rows, totals = [], {}
    for line in lines:
        missing = _missing_items(rev, plan, line["target"], line["params"])
        needed = _estimate_bytes(missing, source_dir, line["params"][0]) if missing else 0
        volume = _volume_key(line["target"])
        totals[volume] = totals.get(volume, 0) + needed
        rows.append(
            {
                "photos": len(missing),
                "bytes_estimated": needed,
                "bytes_free": _free_bytes(line["target"], disk_usage),
                "_volume": volume,
                "_ids": {item["source_id"] for item in missing},
            }
        )
    for row in rows:
        row["fits"] = totals[row.pop("_volume")] <= row["bytes_free"]
    return rows


def estimate_multi(rev, destinations, *, copyright=None, creator=None, disk_usage=None):
    """Estimate for 1 to 4 destination lines ({"dest", "profile", "color_space"}).

    Returns {"destinos": [{"dest", "profile", "photos", "bytes_estimated", "bytes_free",
    "fits", "error"}], "photos" (distinct photos missing somewhere), "bytes_estimated" (sum),
    "fits" (all fit), "error" (first line error or None)}. A bad line is reported on its row;
    overlapping folders or the proof/clean mix raise ExportError.
    """
    copyright_text, creator_text = _clean_texts(copyright, creator)
    entries = _normalize_destinations(destinations)
    rows, lines = [], []
    for entry in entries:
        row = {
            "dest": str(entry["dest"]),
            "profile": entry.get("profile", "pen_drive"),
            "photos": 0,
            "bytes_estimated": 0,
            "bytes_free": 0,
            "fits": False,
            "error": None,
        }
        rows.append(row)
        try:
            line = _build_line(rev, entry)
            _require_parent(line["target"])
        except ExportError as refused:
            row["error"] = str(refused)
            continue
        line["params"] = (line["profile"], line["color_space"], copyright_text, creator_text)
        line["row"] = row
        lines.append(line)
    _check_mixing(rev, lines)
    if lines:
        source_dir, plan = _plan(rev)
        ids = set()
        for line, estimated in zip(
            lines, _estimate_lines(rev, plan, source_dir, lines, disk_usage), strict=True
        ):
            ids |= estimated.pop("_ids")
            line["row"].update(estimated)
            line["row"]["dest"] = str(line["target"])
    else:
        ids = set()
    error = next((row["error"] for row in rows if row["error"]), None)
    return {
        "destinos": rows,
        "photos": len(ids),
        "bytes_estimated": sum(row["bytes_estimated"] for row in rows),
        "fits": error is None and all(row["fits"] for row in rows),
        "error": error,
    }


def _link_job(rev, line, copyright_text, creator_text):
    """Find (or, for a resume with `job_id`, fetch) the job of one line and its parameters."""
    if line["job_id"] is not None:
        job = rev.export_get_job(line["job_id"])
        if (
            job is None
            or not _same_dir(job["destination"], line["target"])
            or (job["profile"], job["color_space"]) != (line["profile"], line["color_space"])
        ):
            raise ExportError("Exportação não encontrada para este destino.")
        line["params"] = (job["profile"], job["color_space"], job["copyright"], job["creator"])
        line["job"] = job
        return
    line["params"] = (line["profile"], line["color_space"], copyright_text, creator_text)
    line["job"] = _find_job(rev, line["target"], line["params"])
    if line["job"] is None:
        _require_parent(line["target"])


class _PhotoMemo:
    """Remembers one pure call for the photo in flight, so every destination shares it."""

    def __init__(self, func):
        self._func = func
        self._cache = {}

    def clear(self):
        self._cache.clear()

    def __call__(self, path, *args):
        key = str(path)
        if key not in self._cache:
            try:
                self._cache[key] = (True, self._func(path, *args))
            except Exception as exc:  # noqa: BLE001 - re-raised for every destination
                self._cache[key] = (False, exc)
        ok, value = self._cache[key]
        if not ok:
            raise value
        return value


def _run_lines(rev, runs, plan, control, owner, heartbeat, memos):
    """Photo by photo, every active destination; stops and pauses apply to all of them."""
    active = list(runs)
    for plan_item in plan["items"]:
        if not active:
            break
        stop = None
        if control is not None and control.cancel_requested:
            stop = ("cancelada", None)
        elif control is not None and control.pause_requested:
            stop = ("pausada", PAUSE_USER)
        elif heartbeat.lost or not rev.export_renew_lease(owner):
            stop = ("pausada", PAUSE_LEASE)
        if stop:
            for run in active:
                run["state"], run["reason"] = stop
            return
        for memo in memos:
            memo.clear()
        with _photo_turn(control, share=len(active) > 1):
            for run in list(active):
                pause = _process_photo(run["ctx"], plan_item, run["rows"][plan_item["source_id"]])
                if pause is not None:  # this destination stops now; the others go on
                    run["state"], run["reason"] = "pausada", pause
                    rev.export_set_job_state(run["line"]["job"]["id"], "pausada", pause)
                    active.remove(run)
    for run in active:
        run["state"] = "concluida"


def _aggregate_state(results):
    states = {result["state"] for result in results}
    if "cancelada" in states:
        return "cancelada"
    return "pausada" if "pausada" in states else "concluida"


def run_export_multi(
    rev,
    destinations,
    *,
    copyright=None,
    creator=None,
    control=None,
    render=None,
    disk_usage=None,
):
    """One pass over 1 to 4 destinations: each recorded photo is developed once.

    `destinations` is a list of {"dest", "profile", "color_space"} (profile defaults to
    pen_drive, color_space to srgb; an optional "job_id" resumes that very job). Every line is
    validated before anything is written. Each destination is its own job with exactly the
    safety steps of `run_export`; a destination that cannot continue (disk full, drive gone)
    pauses alone while the others finish. Calling again with the same lines continues only what
    is missing. Returns {"destinos": [{"job_id", "dest", "profile", "state", "pause_reason",
    "summary"}], "state": "concluida" | "pausada" | "cancelada"} in the order sent.
    """
    copyright_text, creator_text = _clean_texts(copyright, creator)
    lines = [_build_line(rev, entry) for entry in _normalize_destinations(destinations)]
    _check_mixing(rev, lines)
    touched = []
    with _lease_scope(rev) as (owner, heartbeat):
        try:
            for line in lines:
                _link_job(rev, line, copyright_text, creator_text)
            source_dir, plan = _plan(rev)
            estimates = _estimate_lines(rev, plan, source_dir, lines, disk_usage)
            if any(row["photos"] and not row["fits"] for row in estimates):
                raise ExportError(NO_ROOM)
            batch = lines[0]["batch_id"] or rev.export_new_batch()  # a resume keeps its pass
            for position, line in enumerate(lines):
                if line["job"] is None:
                    try:
                        line["target"].mkdir(exist_ok=True)  # last level only
                    except (OSError, ValueError):
                        raise ExportError("Não foi possível criar a pasta de destino.") from None
                    line["job"] = {"id": rev.export_create_job(line["target"], *line["params"])}
                job_id = line["job"]["id"]
                touched.append(job_id)
                rev.export_set_batch(
                    job_id, batch, line["batch_pos"] if line["batch_pos"] is not None else position
                )
                rev.export_set_job_state(job_id, "em_andamento")
            memos = [_PhotoMemo(render or render_linear), _PhotoMemo(lambda p: digest(p))]
            runs = []
            for line in lines:
                target, job_id = line["target"], line["job"]["id"]
                run = {"line": line, "state": None, "reason": None}
                runs.append(run)
                if not target.is_dir():
                    run["state"], run["reason"] = "pausada", PAUSE_GONE
                    continue
                _clean_registered_temps(rev, target)
                run["rows"] = _resolve_names(rev, job_id, target, plan, line["params"])
                run["ctx"] = {
                    "rev": rev,
                    "dest": target,
                    "source_dir": source_dir,
                    "profile": line["params"][0],
                    "color_space": line["params"][1],
                    "copyright": line["params"][2],
                    "creator": line["params"][3],
                    "control": control,
                    "render": memos[0],
                    "digest": memos[1],
                    "owner": owner,
                    "heartbeat": heartbeat,
                }
            _run_lines(
                rev, [r for r in runs if r["state"] is None], plan, control, owner, heartbeat, memos
            )
            if control is not None and control.cancel_requested:  # one cancel ends them all
                for run in runs:
                    if run["state"] == "pausada":
                        run["state"], run["reason"] = "cancelada", None
            results = []
            for run in runs:
                line = run["line"]
                result = _finish(rev, line["job"]["id"], run["state"], run["reason"])
                results.append({**result, "dest": str(line["target"]), "profile": line["profile"]})
            return {"destinos": results, "state": _aggregate_state(results)}
        finally:
            _mark_interrupted(rev, touched)


def run_export(
    rev,
    dest,
    *,
    profile="pen_drive",
    color_space="srgb",
    copyright=None,
    creator=None,
    control=None,
    job_id=None,
    render=None,
    disk_usage=None,
):
    """Export every photo not left out to `dest`, resuming any earlier matching job.

    Returns {"job_id", "state" (concluida|pausada|cancelada), "pause_reason", "summary"}.
    A run without `job_id` for the same session, destination and options as an earlier job
    (even a cancelled or paused one) continues that job: what was exported is not repeated.
    With `job_id` that job's own settings are used and `dest` must match its destination.
    Only one run per session may be active, across processes (SQLite lease).
    """
    copyright_text, creator_text = _check_options(profile, color_space, copyright, creator)
    target = _validate_destination(rev, dest)
    job = None
    with _lease_scope(rev) as (owner, heartbeat):
        try:
            if job_id is not None:
                job = rev.export_get_job(job_id)
                if job is None or not _same_dir(job["destination"], target):
                    raise ExportError("Exportação não encontrada para este destino.")
                params = (job["profile"], job["color_space"], job["copyright"], job["creator"])
            else:
                params = (profile, color_space, copyright_text, creator_text)
                job = _find_job(rev, target, params)
                if job is None:
                    _require_parent(target)
            _check_mixing(rev, [{"target": target, "profile": params[0]}])
            source_dir, plan = _plan(rev)
            space = _estimate_for(rev, plan, source_dir, target, params, disk_usage)
            if space["photos"] and not space["fits"]:
                raise ExportError(NO_ROOM)
            if job is None:
                try:
                    target.mkdir(exist_ok=True)  # last level only; never the whole tree
                except (OSError, ValueError):
                    raise ExportError("Não foi possível criar a pasta de destino.") from None
                job = {"id": rev.export_create_job(target, *params)}
            rev.export_set_batch(job["id"], rev.export_new_batch(), 0)
            rev.export_set_job_state(job["id"], "em_andamento")
            if not target.is_dir():
                return _finish(rev, job["id"], "pausada", PAUSE_GONE)
            _clean_registered_temps(rev, target)
            rows = _resolve_names(rev, job["id"], target, plan, params)
            ctx = {
                "rev": rev,
                "dest": target,
                "source_dir": source_dir,
                "profile": params[0],
                "color_space": params[1],
                "copyright": params[2],
                "creator": params[3],
                "control": control,
                "render": render or render_linear,
                "owner": owner,
                "heartbeat": heartbeat,
            }
            state, reason = _loop(ctx, plan, rows)
            return _finish(rev, job["id"], state, reason)
        finally:
            if job is not None:
                _mark_interrupted(rev, [job["id"]])


# ------------------------------------------------------------------------------- reporting


def list_items(rev, job_id):
    """Item rows of a job: id, source_id, rel_path, output_name, state, bytes, reason, ..."""
    return rev.export_items(job_id)


def _plural(count, singular, plural):
    return f"{count} {singular if count == 1 else plural}"


LEFT_BEHIND_SHOWN = 5


def _folder_labels(folders):
    """Short name of each folder, never the whole path; equal names get what tells them apart."""
    paths = [Path(folder) for folder in folders]
    names = [p.name or p.drive or "principal" for p in paths]
    labels = []
    for index, (path, name) in enumerate(zip(paths, names, strict=True)):
        twins = [p for p, other in zip(paths, names, strict=True) if _fold(other) == _fold(name)]
        label = f"“{name}”"
        letter = path.drive if len(path.drive) == 2 else ""  # never a network share name
        if len(twins) > 1 and letter and sum(_fold(p.drive) == _fold(letter) for p in twins) == 1:
            label += f" em {letter.upper()}"
        elif len(twins) > 1:
            label += f" ({index + 1})"
            for level in range(2, len(path.parts)):
                above = path.parts[-level]
                same = [p for p in twins if len(p.parts) > level and p.parts[-level] == above]
                if len(same) == 1:
                    label = f"“{name}” (dentro de {above})"
                    break
        labels.append(label)
    return labels


def left_behind(rev):
    """Our files still on disk that are no longer part of the recording: replaced in the same
    folder by a newer one, or of a photo left out since. Kept, never deleted.
    Returns [(short folder name, file names)], across every folder of this session."""
    _, rows = rev.export_plan_rows()
    readable = [r for r in rows if r["readable"]]
    left_out = {r["id"] for r in readable if not _is_included(r)}
    folders = []
    for job in rev.export_all_jobs():
        same = next((f for f in folders if _same_dir(f[0], job["destination"])), None)
        if same is None:
            folders.append((job["destination"], [job]))
        else:
            same[1].append(job)
    keys, behind = {}, []
    labels = _folder_labels([folder for folder, _ in folders])
    for (folder, jobs), label in zip(folders, labels, strict=True):
        files = {}  # source -> [(recorded with today's recipe, pass, job, item, name)]
        for job in jobs:
            params = (job["profile"], job["color_space"], job["copyright"], job["creator"])
            if params not in keys:
                keys[params] = {
                    r["id"]: item_key(
                        r["sha256"], r["current_revision_id"], engine_version(r["kind"]), *params
                    )
                    for r in readable
                }
            for item in rev.export_items(job["id"]):
                if item["state"] != "exportada":
                    continue
                with suppress(OSError):
                    if (Path(folder) / item["output_name"]).is_file():
                        files.setdefault(item["source_id"], []).append(
                            (
                                item["item_key"] == keys[params].get(item["source_id"]),
                                job["batch_id"] or 0,
                                job["id"],
                                item["id"],
                                item["output_name"],
                            )
                        )
        names = set()
        for source_id, found in files.items():
            keeper = None if source_id in left_out else max(found)[-1]
            names.update(entry[-1] for entry in found if entry[-1] != keeper)
        if names:
            behind.append((label, sorted(names)))
    return behind


def _shown(names):
    more = f" e mais {len(names) - LEFT_BEHIND_SHOWN}" if len(names) > LEFT_BEHIND_SHOWN else ""
    return ", ".join(names[:LEFT_BEHIND_SHOWN]) + more


def _left_behind_text(behind):
    if not behind:
        return ""
    count = sum(len(names) for _, names in behind)
    lead = (
        "1 foto gravada antes continua" if count == 1 else f"{count} fotos gravadas antes continuam"
    )
    verb = "não faz" if count == 1 else "não fazem"
    tail = f"e {verb} mais parte desta gravação"
    if len(behind) == 1:
        label, names = behind[0]
        return f"{lead} na pasta {label} {tail}: {_shown(names)}."
    listed = " ".join(f"Na pasta {label}: {_shown(names)}." for label, names in behind)
    return f"{lead} nas pastas {tail}. {listed}"


def _empty_files(rev):
    """[(short folder name, names)] of empty files at names of our recordings that no run will
    fill or remove by itself: without a confirmed identity they are only told, never deleted.
    Names a photo of today already reports as its failure are not repeated."""
    _, rows = rev.export_plan_rows()
    current = {r["id"]: r for r in rows if r["readable"] and _is_included(r)}
    folders = []
    for job in rev.export_all_jobs():
        same = next((f for f in folders if _same_dir(f[0], job["destination"])), None)
        if same is None:
            folders.append((job["destination"], [job]))
        else:
            same[1].append(job)
    labels = _folder_labels([folder for folder, _ in folders])
    found = []
    for (folder, jobs), label in zip(folders, labels, strict=True):
        if any(job["state"] == "em_andamento" for job in jobs):
            continue  # a name being written is empty for a moment
        ours = _own_reservations(rev, Path(folder))  # confirmed: the next run takes care
        names, said = set(), set()
        for job in jobs:
            params = (job["profile"], job["color_space"], job["copyright"], job["creator"])
            for item in rev.export_items(job["id"]):
                name, row = item["output_name"], current.get(item["source_id"])
                if item["output_sha256"] or _fold(name) in ours:
                    continue
                with suppress(OSError):
                    info = (Path(folder) / name).lstat()
                    if not stat.S_ISREG(info.st_mode) or info.st_size:
                        continue
                    names.add(name)
                    if (
                        item["reason"] == REASON_EMPTY.format(name)
                        and row
                        and item["item_key"]
                        == item_key(
                            row["sha256"],
                            row["current_revision_id"],
                            engine_version(row["kind"]),
                            *params,
                        )
                    ):
                        said.add(name)
        if names - said:
            found.append((label, sorted(names - said)))
    return found


def _empty_text(empties):
    texts = []
    for label, names in empties:
        if len(names) == 1:
            texts.append(
                f"{names[0]} está vazio na pasta {label}. Apague esse arquivo e grave de novo."
            )
        else:
            texts.append(
                f"Estão vazios na pasta {label}: {_shown(names)}. "
                "Apague esses arquivos e grave de novo."
            )
    return " ".join(texts)


def summarize(rev, job_id=None, behind=None):
    """Mutually exclusive counts that always add up to the number of photos.

    `obsolete` is informational (files of older versions still in any folder), never part of the
    sum; those files are kept, never deleted. `behind` reuses a `left_behind(rev)` already made.
    """
    job = rev.export_get_job(job_id) if job_id is not None else rev.export_latest_job()
    _, rows = rev.export_plan_rows()
    items, params = {}, None
    if job:
        params = (job["profile"], job["color_space"], job["copyright"], job["creator"])
        items = {(i["source_id"], i["item_key"]): i for i in rev.export_items(job["id"])}
    counts = {"exported": 0, "to_export": 0, "pending": 0, "failed": 0}
    current_keys = {}
    for row in rows:
        if params and row["readable"]:
            current_keys[row["id"]] = item_key(
                row["sha256"], row["current_revision_id"], engine_version(row["kind"]), *params
            )
        if not row["readable"]:
            counts["failed"] += 1
        elif not _is_included(row):
            counts["pending"] += 1
        else:
            item = items.get((row["id"], current_keys.get(row["id"])))
            state = item["state"] if item else "pendente"
            if state == "exportada":
                counts["exported"] += 1
            elif state == "falha":
                counts["failed"] += 1
            else:
                counts["to_export"] += 1
    total = len(rows)
    behind = left_behind(rev) if behind is None else behind
    names = [name for _, found in behind for name in found]
    obsolete = len(names)
    text = (
        f"{counts['exported']} de {total} {'foto exportada' if total == 1 else 'fotos exportadas'}; "
        f"{_plural(counts['to_export'], 'ainda a gravar', 'ainda a gravar')}; "
        f"{_plural(counts['pending'], 'deixada de fora', 'deixadas de fora')}; "
        f"{_plural(counts['failed'], 'com falha', 'com falha')}."
    )
    kept = " ".join(t for t in (_left_behind_text(behind), _empty_text(_empty_files(rev))) if t)
    if kept:
        text += " " + kept
    return {
        "total": total,
        **counts,
        "obsolete": obsolete,
        "left_behind": names[:LEFT_BEHIND_SHOWN],
        "left_behind_text": kept,
        "text": text,
    }


# ------------------------------------------------------------------------------------ CLI


class _NoDetector:
    available = False

    def detect(self, linear):
        return []


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print(
            "Opções inválidas. Use --db, --dest e, se quiser, --session, --profile.",
            file=sys.stderr,
        )
        raise SystemExit(1)


def _cli_lines(args):
    profiles = args.profile or ["pen_drive"]
    if len(profiles) not in (1, len(args.dest)):
        raise ExportError("Informe um --profile para todos os --dest ou um para cada --dest.")
    if len(profiles) == 1:
        profiles = profiles * len(args.dest)
    space = "adobe_rgb" if args.adobe_rgb else "srgb"
    return [
        {"dest": dest, "profile": profile, "color_space": space}
        for dest, profile in zip(args.dest, profiles, strict=True)
    ]


def _cli_payload(result):
    return {
        **result["summary"],
        "state": result["state"],
        "pause_reason": result["pause_reason"],
    }


def main(argv=None):
    parser = _Parser(
        prog="python -m fotolote.export",
        description="Exporta as fotos legíveis que não foram deixadas de fora.",
    )
    parser.add_argument("--db", required=True)
    parser.add_argument("--dest", required=True, action="append")
    parser.add_argument("--session")
    parser.add_argument("--profile", choices=sorted(PROFILES), action="append")
    parser.add_argument("--adobe-rgb", action="store_true")
    parser.add_argument("--copyright")
    parser.add_argument("--creator")
    args = parser.parse_args(argv)
    try:
        lines = _cli_lines(args)
        with load_session(args.db, args.session, detector=_NoDetector()) as rev:
            if len(lines) == 1:
                line = lines[0]
                result = run_export(
                    rev,
                    line["dest"],
                    profile=line["profile"],
                    color_space=line["color_space"],
                    copyright=args.copyright,
                    creator=args.creator,
                )
            else:
                result = run_export_multi(
                    rev, lines, copyright=args.copyright, creator=args.creator
                )
    except ExportError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (ValueError, OSError, sqlite3.Error):
        print("Não foi possível exportar. Confira o banco da sessão e o destino.", file=sys.stderr)
        return 1
    if len(lines) == 1:
        print(json.dumps(_cli_payload(result), ensure_ascii=False))
    else:
        payload = {
            "state": result["state"],
            "destinos": [
                {"destino": Path(item["dest"]).name, "profile": item["profile"]}
                | _cli_payload(item)
                for item in result["destinos"]
            ],
        }
        print(json.dumps(payload, ensure_ascii=False))
    return 0 if result["state"] == "concluida" else 1


if __name__ == "__main__":
    raise SystemExit(main())
