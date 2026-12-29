"""Bounded-disk LRU cache of half-resolution sRGB+ICC proxy previews outside source folders."""

import contextlib
import ctypes
import hashlib
import io
import json
import math
import os
import re
import shutil
import stat
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
import rawpy
from PIL import Image, ImageOps

from . import features, geometry, rapido, tone, vez
from .color import SRGB, convert, nef_params
from .develop import MAX_PIXELS, encode
from .inventory import digest, linked
from .selection import SelectionRefused

# F46: the disk ceiling is a part of the free space, between these two; unused previews expire
DEFAULT_MAX_BYTES = 200 * 1024 * 1024
MAX_DISK_BYTES = 2 * 1024 * 1024 * 1024
FREE_SHARE = 0.05
UNUSED_SECONDS = 30 * 86400
RENEW_AFTER = 86400  # a used file has its date renewed at most once a day
# F46: part of every cache key; raise only the kind whose calculation changed
CALC_VERSION = {"jpeg": 1, "nef": 2}
SCREEN_CALC = "rapido1"  # F83: the screen pictures on disk; never taken for exact ones
DEFAULT_MAX_SIZE = 1024
DETAIL_SIZE = 2400  # long side of the enlarged preview asked for when she zooms in (F26)
DETAIL_WORKERS = 2  # detail previews decoded side by side: they are big
DETAIL_SHARE = 0.25  # the detail level may hold at most this part of the byte budget...
DETAIL_MIN_BYTES = 32 * 1024 * 1024  # ...but never less than this (a dozen big pictures)
THUMB_SIZE = 240  # long side of the overview thumbnails (F25)
THUMB_EVICT_EVERY = 50  # thumbnails are tiny: the byte budget is checked once per so many
THUMB_WORKERS = max(1, min(6, os.cpu_count() or 1))  # thumbnails decoded side by side
CROP_MODES = ("com", "sem", "mascara")  # DETALHE: the 100% view
CROP_STRIPS = 4  # rows of the base for the graphics card converted side by side
JPEG_START, JPEG_END = b"\xff\xd8", b"\xff\xd9"
RESERVED_NAME = re.compile(r"fotolote-[0-9a-f]{32}\.jpg")
# E1-IMAGEM-BEGIN
PREVIEW_WORKERS = 3  # screen previews decoded side by side (requests no longer wait in line)
BASE_ENTRIES = 8  # reduced linear pictures kept in memory: a new adjustment skips the decoding
BASE_MAX_BYTES = 192 * 1024 * 1024  # ...and never more than this (a detail picture is ~46 MB)
# F84: with 8 GB or more, up to a quarter of the free memory, never above this
MEMORY_CEILING = 512 * 1024 * 1024
MEMORY_TOTAL_MIN = 8 * 1024**3  # an 8 GB computer reports a little less and keeps the above
MEMORY_LOW = 2 * 1024**3  # less than this free: the limits above, as on a smaller computer
MEMORY_SECONDS = 5  # a reading of the free memory is good for this long: a drag pays nothing
PREPARE_WAITING = 4  # neighbours waiting for the screen to be quiet; older ones are dropped
BANDS = max(1, min(6, os.cpu_count() or 1))  # a photo is linearized and reduced in bands
BAND_MIN_PIXELS = 500_000  # below this, one thread is as fast
CHANGED_TEXT = (
    "Esta foto mudou na pasta depois de aberta. Devolva o arquivo original ou deixe a foto de fora."
)
GONE_TEXT = "Esta foto não está mais na pasta do ensaio."
MISSING_FOLDER_TEXT = (
    "Não foi possível encontrar esta pasta. Confira se ela continua no mesmo lugar."
)
LINKED_FOLDER_TEXT = "Esta pasta é um atalho. Escolha a pasta de verdade, com as fotos."
NOT_A_FOLDER_TEXT = "Isto não é uma pasta. Escolha a pasta com as fotos."
OVERLAP_TEXT = "Destino não pode ficar dentro da pasta de origem"
DIGEST_MEMORY = 4096  # originals whose checked hash is remembered by size and date
_PLANES = ThreadPoolExecutor(max_workers=3)  # colour planes of one exact reduction
_STRIPS = ThreadPoolExecutor(max_workers=CROP_STRIPS)  # its own, filters use theirs
_BANDS = ThreadPoolExecutor(max_workers=BANDS)
# E1-IMAGEM-END


def _deepest_existing(path):
    current = path
    while not os.path.lexists(current):
        parent = current.parent
        if parent == current:
            break
        current = parent
    return current


def _same_file(first, second):
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def _same_tree(existing_target, source, target_exists):
    """Real identity (device+inode) overlap, immune to case-insensitive path spelling."""
    current = existing_target
    while True:  # target (or an existing ancestor of it) is the source or lies inside it
        if _same_file(current, source):
            return True
        if current.parent == current:
            break
        current = current.parent
    if not target_exists:
        return False
    current = source
    while True:  # the source lies inside the target
        if _same_file(current, existing_target):
            return True
        if current.parent == current:
            return False
        current = current.parent


def validate_outside_source(target_path, source_dir):
    """Ensure target_path is never symlinked and never equal to or inside source_dir."""
    target = Path(target_path).absolute()
    if ".." in target.parts:
        raise ValueError("Caminho de destino inválido")
    if os.path.lexists(target) and linked(target):
        raise ValueError("Link simbólico no destino")
    existing_target = _deepest_existing(target)
    if os.path.lexists(existing_target) and linked(existing_target):
        raise ValueError("Link simbólico no ancestral do destino")
    resolved_ancestor = existing_target.resolve(strict=True)
    rel_tail = target.relative_to(existing_target)
    resolved_target = resolved_ancestor / rel_tail

    if source_dir is not None:
        src = Path(source_dir)
        if not os.path.lexists(src):
            raise SelectionRefused(MISSING_FOLDER_TEXT)
        if linked(src):
            raise SelectionRefused(LINKED_FOLDER_TEXT)
        resolved_source = src.resolve(strict=True)
        if not resolved_source.is_dir():
            raise SelectionRefused(NOT_A_FOLDER_TEXT)
        folded_target = Path(os.path.normcase(resolved_target))
        folded_source = Path(os.path.normcase(resolved_source))
        if (
            resolved_target == resolved_source
            or resolved_target.is_relative_to(resolved_source)
            or resolved_source.is_relative_to(resolved_target)
            or folded_target.is_relative_to(folded_source)
            or folded_source.is_relative_to(folded_target)
            or _same_tree(existing_target, resolved_source, existing_target == target)
        ):
            raise ValueError(OVERLAP_TEXT)
    return target


def _calc_version(kind):
    return CALC_VERSION["nef" if kind == "nef" else "jpeg"]


def _disk_ceiling(folder):
    """About 5% of the free space, between 200 MB and 2 GB; the minimum when unknown."""
    try:
        free = shutil.disk_usage(_deepest_existing(folder)).free
    except OSError:
        return DEFAULT_MAX_BYTES
    return min(max(int(free * FREE_SHARE), DEFAULT_MAX_BYTES), MAX_DISK_BYTES)


def _fit_long_side(linear, size):
    """Exact reduction to `size` on the long side (the box reduction only divides by integers)."""
    height, width = linear.shape[:2]
    longest = max(height, width)
    if longest <= size:
        return linear
    ratio = size / longest
    new = (max(1, round(width * ratio)), max(1, round(height * ratio)))

    def plane(c):
        resized = Image.fromarray(np.ascontiguousarray(linear[..., c]), "F").resize(
            new, Image.Resampling.LANCZOS
        )
        return np.asarray(resized, dtype=np.float32)

    # E1-IMAGEM: Pillow lets go of the interpreter while resizing: the planes run side by side
    planes = list(_PLANES.map(plane, range(linear.shape[2])))
    return np.clip(np.stack(planes, axis=-1), 0.0, None).astype(np.float32)


def shaped_size(width, height, geo):
    """(width, height) of the picture `geometry.apply` would give, without making one."""
    geo = geometry.normalize(geo)
    if geo is None:
        return width, height
    crop = geometry.fit_crop(width, height, geo["rotate_deg"], geo["crop"])
    left, top, right, bottom = geometry._pixel_box(width, height, crop)
    return right - left, bottom - top


def _half_floats(linear):
    """Little-endian half precision bytes of the picture, converted in strips side by side."""
    out = np.empty(linear.shape, "<f2")
    step = -(-len(linear) // CROP_STRIPS)

    def one(top):
        out[top : top + step] = linear[top : top + step]

    for _ in _STRIPS.map(one, range(0, len(linear), step)):
        pass
    return out.tobytes()


def _pack(linear):
    """(16-bit codes, top): the square root of the light, finer than half precision (DETALHE).

    Half precision has 2048 steps up to white, too few once a strong recipe multiplies them.
    `linear` is only read; it is worked by rows to keep the temporaries small.
    """
    top = max(float(linear.max()), 1e-6)
    codes = np.empty(linear.shape, np.uint16)
    for start in range(0, len(linear), 256):
        rows = np.clip(linear[start : start + 256], 0, None) / top
        codes[start : start + 256] = np.rint(np.sqrt(rows, dtype=np.float32) * 65535)
    codes.setflags(write=False)
    return codes, top


def _unpack(codes, top):
    root = codes.astype(np.float32) * np.float32(np.sqrt(top) / 65535)
    return root * root


def _memory():
    """(total, free) physical memory in bytes; None when it cannot be measured."""
    if os.name != "nt":
        return None

    class Status(ctypes.Structure):  # MEMORYSTATUSEX
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)]
        _fields_ += [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong)]
        _fields_ += [("rest", ctypes.c_ulonglong * 5)]

    status = Status(length=ctypes.sizeof(Status))
    try:
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
    except (OSError, AttributeError):
        return None
    return status.total, status.free


def _memory_ceiling(measured):
    if measured is None or measured[0] < MEMORY_TOTAL_MIN or measured[1] < MEMORY_LOW:
        return BASE_MAX_BYTES
    return min(measured[1] // 4, MEMORY_CEILING)


def _upright(original):
    """8-bit sRGB picture of an open JPEG, upright, as `develop.reduce` makes it."""
    pixels, _ = convert(original, True)
    pixels.info["exif"] = original.getexif().tobytes()
    pixels = ImageOps.exif_transpose(pixels)
    return pixels if pixels.mode == "RGB" else pixels.convert("RGB")


def _linear_small(image, size):
    """`features.linear_reduced` in horizontal bands side by side: the very same numbers."""
    step = max(1, math.ceil(max(image.size) / size))
    width, rows = image.width // step * step, image.height // step
    if width * rows * step < BAND_MIN_PIXELS:
        return features.linear_reduced(image, size)
    image.load()  # once, before the threads share it
    out = np.empty((rows, width // step, 3), np.float32)
    each = -(-rows // BANDS)

    def one(top):
        bottom = min(top + each, rows)
        band = image.crop((0, top * step, width, bottom * step))
        for channel, plane in enumerate(band.split()):
            plane = plane.point(features._LINEAR_TABLE, "F")
            out[top:bottom, :, channel] = plane.reduce(step) if step >= 2 else plane

    for _ in _BANDS.map(one, range(0, rows, each)):
        pass
    return out


def _reduced(original, size, draft=None):
    """`develop.reduce(original, True, size, draft)`, bit for bit, sooner."""
    original.seek(0)
    target = size * 2 if draft is None else draft
    original.draft("RGB", features.draft_box(original.size, target))
    pixels = _upright(original)
    factor = max(pixels.size) // (2 * size)
    if factor >= 2:
        pixels = pixels.reduce(factor)
    return _linear_small(pixels, size)


def _jpeg_pixels(path):
    """The whole upright JPEG in 8 bits, or None for another format."""
    with Image.open(path) as original:
        if original.format not in {"JPEG", "MPO"}:
            return None
        if original.width * original.height > MAX_PIXELS:
            raise ValueError("Dimensões fora do limite")
        return np.asarray(_upright(original))


def _load_proxy_linear(path, kind, max_size, native=False):
    """Load half-resolution linear sRGB bounded by max_size, opening NEF only once.

    `native` (the detail level) skips the halving of JPEG and TIFF: the picture is only
    ever reduced to max_size (exactly), never enlarged.
    """
    if kind == "nef":
        with rawpy.imread(str(path)) as raw:
            height, width = raw.sizes.raw_height, raw.sizes.raw_width
            if width * height > MAX_PIXELS:
                raise ValueError("Dimensões fora do limite")
            rgb = raw.postprocess(**nef_params(half_size=True))
        longest = max(rgb.shape[:2])
        target_size = min(max_size * 2 if native else max_size, max(1, longest))
        small = (
            features.shrink(rgb.astype(np.float32) / 65535, target_size)
            .astype(np.float32)
            .clip(0.0, 1.0)
        )
        return _fit_long_side(small, max_size) if native else small

    with Image.open(path) as img:
        width, height = img.size
        if width * height > MAX_PIXELS:
            raise ValueError("Dimensões fora do limite")
        longest = max(width, height)
        if native:
            # E1-IMAGEM: the decoder halves the photo (or more) for free while it stays at
            # least max_size; then one exact reduction. The integer linear box is skipped.
            return _fit_long_side(_reduced(img, longest, draft=max_size), max_size)
        if img.format not in {"JPEG", "MPO"}:
            raise ValueError("Formato inesperado")
        half = max(1, longest // 2)
        floor = min(longest, 64)
        return _reduced(img, min(max_size, max(half, floor)))


class ProxyCache:
    """Half-resolution sRGB+ICC JPEG proxy cache with strict LRU byte budget enforcement."""

    def __init__(self, cache_dir, max_bytes=None, max_size=DEFAULT_MAX_SIZE, source_dir=None):
        if max_bytes is not None and (
            isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0
        ):
            raise ValueError("Limite de bytes inválido")
        if (
            isinstance(max_size, bool)
            or not isinstance(max_size, int)
            or not 64 <= max_size <= 4096
        ):
            raise ValueError("Tamanho máximo inválido")
        self.cache_dir = validate_outside_source(cache_dir, source_dir)
        max_bytes = _disk_ceiling(self.cache_dir) if max_bytes is None else max_bytes
        self.max_bytes = max_bytes
        self.max_size = max_size
        self._clock = 0
        self._access = {}
        self._hits = 0
        self._misses = 0
        self._thumb_writes = 0
        # Thumbnails are served by many request threads at once: `_state` guards the counters
        # (held for an instant), one lock per file name keeps two requests from building the
        # same file, and `_decoding` bounds how many are built side by side.
        self._state = threading.Lock()
        self._key_locks = {}
        self._decoding = threading.BoundedSemaphore(THUMB_WORKERS)
        self._detail_decoding = threading.BoundedSemaphore(DETAIL_WORKERS)
        self._evicting = threading.Lock()
        self._detail_names = set()  # files of the detail level built by this run
        self.detail_budget = min(max_bytes, max(int(max_bytes * DETAIL_SHARE), DETAIL_MIN_BYTES))
        # E1-IMAGEM-BEGIN: the bytes on disk are counted here, so a new preview never lists the
        # folder; the reduced linear pictures and the checked hashes of the originals stay in
        # memory, so a new adjustment of an open photo neither reads nor decodes it again.
        self._preview_decoding = threading.BoundedSemaphore(PREVIEW_WORKERS)
        self._sizes = {}
        self._bytes = 0
        self._bases = OrderedDict()
        self._measured = None  # (when, what `_memory` said)
        self._open = None  # sha of the photo she last adjusted or zoomed into
        self.base_bytes = _memory_ceiling(self._free_memory())
        self._wanted = OrderedDict()  # neighbours whose base waits for a quiet screen
        self._preparer = None
        self._closed = False
        self._digests = {}
        # DETALHE: one native picture for the 100% view, one native decoding at a time
        self._native = None  # (key, pixels, top): 8 bits and None, or see _pack
        self._native_decoding = threading.Lock()
        if self.cache_dir.exists():
            entries = []
            for item in self._managed_files():
                with contextlib.suppress(OSError):
                    info = item.stat()
                    entries.append((info.st_mtime_ns, item.name, info.st_size))
            for _, name, size in sorted(entries):
                self._access[name] = self._next_tick()
                self._sizes[name] = size
                self._bytes += size
        # E1-IMAGEM-END

    def _managed_files(self):
        # The cache directory may also contain unrelated photos, including hash-named JPEGs.
        return [
            path
            for path in self.cache_dir.glob("fotolote-*.jpg")
            if re.fullmatch(r"fotolote-[0-9a-f]{32}\.jpg", path.name)
            and not linked(path)
            and path.is_file()
        ]

    def _next_tick(self):
        self._clock += 1
        return self._clock

    def _touch(self, name, *, hit=False, miss=False):
        with self._state:
            self._hits += 1 if hit else 0
            self._misses += 1 if miss else 0
            self._access[name] = self._next_tick()
        if not miss:
            self._renew(name)

    def _renew(self, name):
        """The date on disk says when the file was last used (see `expire`)."""
        path = self.cache_dir / name
        with contextlib.suppress(OSError):
            if time.time() - path.lstat().st_mtime > RENEW_AFTER and not linked(path):
                os.utime(path)

    def expire(self):
        """Delete the program's own previews that nobody used for 30 days."""
        limit = time.time() - UNUSED_SECONDS
        with contextlib.suppress(OSError):
            for path in self._reserved_entries():
                with contextlib.suppress(OSError):  # one stubborn file does not stop the rest
                    info = path.lstat()
                    if info.st_mtime >= limit or linked(path) or not stat.S_ISREG(info.st_mode):
                        continue
                    with self._state:
                        if path.name not in self._key_locks:
                            self._remove(path.name)

    @contextmanager
    def _key_lock(self, name):
        """Hold the lock of one cache file; the lock exists only while somebody wants it."""
        with self._state:
            entry = self._key_locks.setdefault(name, [threading.Lock(), 0])
            entry[1] += 1
        try:
            with entry[0]:
                yield
        finally:
            with self._state:
                entry[1] -= 1
                if entry[1] == 0:
                    self._key_locks.pop(name, None)

    def _cache_key(self, expected_sha256, variant, effective_controls, size=None, kind="jpeg"):
        parts = [expected_sha256, variant, self.max_size, effective_controls, _calc_version(kind)]
        if size is not None:  # the screen level keeps the name it always had
            parts.append({"size": size})
        payload = json.dumps(parts, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return "fotolote-" + hashlib.sha256(payload).hexdigest()[:32]

    def get_preview(
        self,
        source_dir,
        rel_path,
        kind,
        expected_sha256,
        controls=None,
        variant="after",
        size=None,
    ):
        """Path of the preview; `size` (long side, 64..4096) asks for the detail level."""
        return self._preview(source_dir, rel_path, kind, expected_sha256, controls, variant, size)[
            0
        ]

    def read_preview(
        self,
        source_dir,
        rel_path,
        kind,
        expected_sha256,
        controls=None,
        variant="after",
        size=None,
        draft=False,
        prepare=False,
    ):
        """(path, JPEG bytes), read while nothing may evict or rebuild the file.

        Never needs the server lock: one lock per cache file, and few decodings at a time.
        `draft` is the picture that follows the slider: (None, bytes), see `_draft`.
        `prepare`: a screen picture already on disk also gets its base ready, later.
        """
        if draft:
            return None, self._draft(source_dir, rel_path, kind, expected_sha256, controls, size)
        return self._preview(
            source_dir,
            rel_path,
            kind,
            expected_sha256,
            controls,
            variant,
            size,
            read=True,
            prepare=prepare,
        )

    def _draft(self, source_dir, rel_path, kind, expected_sha256, controls, size=None):
        """F46: the screen picture without noise reduction nor sharpening, only in memory.

        It shares the reduced linear picture of the full preview (a bounded memory) and
        writes nothing to disk.
        """
        validate_outside_source(self.cache_dir, source_dir)
        rel = Path(rel_path)
        if rel.is_absolute() or ".." in rel.parts:
            raise ValueError("Caminho relativo inválido")
        effective = self._thumb_controls(controls)  # no noise reduction, no sharpening
        self._open = expected_sha256
        image = self._render(Path(source_dir) / rel, kind, expected_sha256, effective, size)
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=92, subsampling=0, icc_profile=SRGB.tobytes())
        return buffer.getvalue()

    def _preview(
        self,
        source_dir,
        rel_path,
        kind,
        expected_sha256,
        controls,
        variant,
        size,
        read=False,
        prepare=False,
    ):
        if variant not in {"before", "after"}:
            raise ValueError("Variante de prévia inválida")
        if size is not None and (
            isinstance(size, bool) or not isinstance(size, int) or not 64 <= size <= 4096
        ):
            raise ValueError("Tamanho de prévia inválido")
        validate_outside_source(self.cache_dir, source_dir)
        rel = Path(rel_path)
        if rel.is_absolute() or ".." in rel.parts:
            raise ValueError("Caminho relativo inválido")
        effective = (
            tone.normalize_controls(tone.neutral())
            if variant == "before"
            else tone.normalize_controls(controls if controls is not None else tone.neutral())
        )
        # DETALHE: manual detail is only real at full size (native_crop); same key, same pixels
        effective = tone.without_detail(effective)
        if size is not None:
            self._open = expected_sha256
        drawn = f"{SCREEN_CALC}:{variant}"  # who calculated it is part of the name
        key = self._cache_key(expected_sha256, drawn, effective, size, kind)
        self.cache_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = self.cache_dir / f"{key}.jpg"
        built = False
        with self._key_lock(target.name):
            if os.path.lexists(target):
                if linked(target):
                    raise ValueError("Link simbólico no arquivo de prévia")
                self._touch(target.name, hit=True)
            else:
                self._build_preview(  # E1-IMAGEM: the decoding guards are in _linear_base
                    Path(source_dir) / rel, kind, expected_sha256, effective, size, target
                )
                self._touch(target.name, miss=True)
                if size is not None:
                    with self._state:
                        self._detail_names.add(target.name)
                built = True
            data = target.read_bytes() if read else None
        if prepare and not built and size is None:
            geo = effective.get("geometry")
            self._prepare(Path(source_dir) / rel, kind, expected_sha256, geo)
        if built:
            if size is not None:
                self._evict_detail(keep_name=target.name)
            self._evict(keep_name=target.name)
        return target, data

    def _build_preview(self, src_file, kind, expected_sha256, effective, size, target):
        image = self._render(src_file, kind, expected_sha256, effective, size)
        self._write_jpeg(image, target, 92)

    def _render(self, src_file, kind, expected_sha256, effective, size):
        self._check_source(src_file, expected_sha256)  # E1-IMAGEM
        linear = self._turned(  # turn and crop before tone
            src_file, kind, expected_sha256, size, effective.get("geometry")
        )
        return rapido.render(linear, effective)  # F83: the screen only

    # E1-IMAGEM-BEGIN
    def _check_source(self, src_file, expected_sha256):
        if not os.path.lexists(src_file):
            raise SelectionRefused(GONE_TEXT)
        if linked(src_file) or self._source_digest(src_file) != expected_sha256:
            raise SelectionRefused(CHANGED_TEXT)

    def check_unchanged(self, source_dir, rel_path, expected_sha256, stamp=None):
        """F50: refuse to show a kept picture of an original that was replaced or deleted.

        `stamp` is the (size, mtime_ns) saved by the last check of the session. The file is
        read again only when neither it nor the one remembered here matches, so a date
        rounded by the disk costs one reading and never a refusal. A folder out of reach or
        a disk that does not answer is no proof of change.
        """
        src_file = Path(source_dir) / rel_path
        try:
            info = os.stat(src_file)
            if stamp == (info.st_size, info.st_mtime_ns) and not linked(src_file):
                return
            if linked(src_file) or self._source_digest(src_file) != expected_sha256:
                raise SelectionRefused(CHANGED_TEXT)
        except FileNotFoundError:
            if os.path.isdir(source_dir):
                raise SelectionRefused(GONE_TEXT) from None
        except OSError:
            return

    def _source_digest(self, src_file):
        """sha256 of the original, read again only when its size or date changed (D-P5)."""

        def stamp():
            info = os.stat(src_file)
            return info.st_size, info.st_mtime_ns

        key = os.path.normcase(os.path.abspath(src_file))
        before = stamp()
        with self._state:
            known = self._digests.get(key)
        if known is not None and known[0] == before:
            return known[1]
        value = digest(src_file)
        if stamp() == before:  # never remember a hash taken while the file was being written
            with self._state:
                self._digests.pop(key, None)
                self._digests[key] = (before, value)
                while len(self._digests) > DIGEST_MEMORY:
                    self._digests.pop(next(iter(self._digests)))
        return value

    def _linear_base(self, src_file, kind, expected_sha256, size):
        """Reduced linear picture of the photo, before geometry and tone; kept in memory.

        Before and after, and every adjustment, share it: only the first one decodes. One
        lock per picture keeps two requests from decoding the same photo at once.
        """
        native = size is not None
        side = size if native else self.max_size
        key = (expected_sha256, kind, side, native)
        with self._key_lock(f"linear-{expected_sha256}-{kind}-{side}-{int(native)}"):
            with self._state:
                base = self._bases.get(key)
                if base is not None:
                    self._bases.move_to_end(key)
            if base is None:
                if native:
                    with self._detail_decoding:
                        base = _load_proxy_linear(src_file, kind, side, native=True)
                else:
                    with self._preview_decoding:
                        base = _load_proxy_linear(src_file, kind, side)
                self._keep(key, base)
        return base

    def _free_memory(self):
        """`_memory`, read again only every `MEMORY_SECONDS`."""
        now = time.monotonic()
        if self._measured is None or now - self._measured[0] >= MEMORY_SECONDS:
            self._measured = (now, _memory())
        return self._measured[1]

    def _keep(self, key, base):
        base.setflags(write=False)  # shared: geometry and tone always make new arrays
        measured = self._free_memory()
        limit = self.base_bytes
        if measured is not None and measured[1] < MEMORY_LOW:
            limit = min(limit, BASE_MAX_BYTES)
        with self._state:
            self._bases[key] = base
            self._trim_bases(limit)

    def _turned(self, src_file, kind, expected_sha256, size, geo):
        """`_linear_base` already turned and cropped, kept in memory while the geometry holds."""
        geo = geometry.normalize(geo)
        if geo is None:
            return self._linear_base(src_file, kind, expected_sha256, size)
        side = self.max_size if size is None else size
        plain = (expected_sha256, kind, side, size is not None)
        key = (*plain, json.dumps(geo, sort_keys=True))
        with self._state:
            held = self._bases.get(key)
            if held is not None:
                self._bases.move_to_end(key)
                return held
        held = geometry.apply(self._linear_base(src_file, kind, expected_sha256, size), geo)
        with self._state:  # one turn per photo and size: the one of the moment
            for old in [k for k in self._bases if len(k) == 5 and k[:4] == plain]:
                del self._bases[old]
        self._keep(key, held)
        return held

    def _prepare(self, src_file, kind, expected_sha256, geo):
        """F84: the base of a photo shown from disk, made once the screen is quiet."""
        plain = (expected_sha256, kind, self.max_size, False)
        with self._state:
            held = any(key[:4] == plain for key in self._bases)
            if self._closed or held:
                return
            self._wanted.pop(plain, None)
            self._wanted[plain] = (src_file, kind, expected_sha256, geo)
            while len(self._wanted) > PREPARE_WAITING:
                self._wanted.popitem(last=False)
            if self._preparer is None:
                self._preparer = threading.Thread(target=self._prepare_waiting, daemon=True)
                self._preparer.start()

    def _prepare_waiting(self):
        """One decoding at a time, the newest first, never while the screen is asking."""
        while True:
            vez.esperar(lambda: self._closed)
            with self._state:
                if self._closed or not self._wanted:
                    self._preparer = None
                    return
                _, (src_file, kind, sha, geo) = self._wanted.popitem(last=True)
            with contextlib.suppress(Exception):  # the screen says why when she gets there
                self._check_source(src_file, sha)
                self._turned(src_file, kind, sha, None, geo)

    def close(self):
        with self._state:
            self._closed = True
            self._wanted.clear()

    def gpu_base(self, source_dir, rel_path, kind, expected_sha256, geo, size=None):
        """(bytes, width, height) of the screen's linear picture, turned and cropped (C9).

        RGB interleaved, little-endian half precision, top row first. Nothing is written.
        """
        validate_outside_source(self.cache_dir, source_dir)
        rel = Path(rel_path)
        if rel.is_absolute() or ".." in rel.parts:
            raise ValueError("Caminho relativo inválido")
        src_file = Path(source_dir) / rel
        self._check_source(src_file, expected_sha256)
        self._open = expected_sha256
        linear = self._turned(src_file, kind, expected_sha256, size, geo)
        height, width = linear.shape[:2]
        return _half_floats(linear), width, height

    def _trim_bases(self, limit):
        """Called with `_state` held: at most `BASE_ENTRIES` pictures and `limit` bytes.

        Pictures of other photos leave before those of the open one, even the one just made
        (its caller already holds it); in each, the oldest zoom picture first.
        """
        newest = next(reversed(self._bases))
        opened = self._open or newest[0]
        while len(self._bases) > 1 and (
            len(self._bases) > BASE_ENTRIES or sum(b.nbytes for b in self._bases.values()) > limit
        ):
            rank = lambda k: (k[0] == opened, k == newest, not k[3])
            del self._bases[min(self._bases, key=rank)]

    def _record(self, name, size):
        with self._state:
            self._bytes += size - self._sizes.get(name, 0)
            self._sizes[name] = size

    def _forget(self, name):
        """Drop a file from the counters; called with `_state` held."""
        self._bytes -= self._sizes.pop(name, 0)
        self._access.pop(name, None)

    def _remove(self, name):
        """Delete one cache file (a planted link is left alone); called with `_state` held."""
        path = self.cache_dir / name
        if not linked(path):
            path.unlink(missing_ok=True)
        self._forget(name)

    # E1-IMAGEM-END

    # CONTA-GOTAS-BEGIN: colour of one point, before any adjustment
    def point_colour(self, source_dir, rel_path, kind, expected_sha256, geo, x, y):
        """Median linear RGB around (x, y), 0..1 on the photo already cropped and turned."""
        linear = self._shown_base(source_dir, rel_path, kind, expected_sha256, geo)
        patch = self._around(linear, x, y, tone.WHITE_POINT_SIDE)
        return np.median(patch.reshape(-1, 3), axis=0)

    def point_light(self, source_dir, rel_path, kind, expected_sha256, geo, x, y):
        """F58: median linear luminance of a square around (x, y), as `point_colour`."""
        linear = self._shown_base(source_dir, rel_path, kind, expected_sha256, geo)
        side = max(round(tone.FACE_SIDE_SHARE * max(linear.shape[:2])), 1)
        return float(np.median(self._around(linear, x, y, side) @ tone.LUMA))

    @staticmethod
    def _around(linear, x, y, side):
        height, width = linear.shape[:2]
        half = side // 2
        column = min(int(x * width), width - 1)
        row = min(int(y * height), height - 1)
        return linear[
            max(row - half, 0) : row + half + 1, max(column - half, 0) : column + half + 1
        ]

    def _shown_base(self, source_dir, rel_path, kind, expected_sha256, geo):
        validate_outside_source(self.cache_dir, source_dir)
        rel = Path(rel_path)
        if rel.is_absolute() or ".." in rel.parts:
            raise ValueError("Caminho relativo inválido")
        src_file = Path(source_dir) / rel
        self._check_source(src_file, expected_sha256)
        return self._turned(src_file, kind, expected_sha256, None, geo)

    # CONTA-GOTAS-END

    # DETALHE-BEGIN: the 100% view, at the size and with the calculation of the recording

    def native_crop(
        self, source_dir, rel_path, kind, expected_sha256, controls, x, y, width, height, mode="com"
    ):
        """(picture, box) of a piece of the photo as it will be recorded, before compression.

        `x`, `y` (0..1) are the centre on the photo already cropped and turned. `mode`: "com";
        "sem" (noise reduction and sharpening off); "mascara" (where the sharpening acts).
        A photo smaller than asked gives what there is. Only the piece, with the reach of the
        filters around it, goes through the recipe.
        """
        if mode not in CROP_MODES:
            raise ValueError("Modo de visualização inválido")
        validate_outside_source(self.cache_dir, source_dir)
        rel = Path(rel_path)
        if rel.is_absolute() or ".." in rel.parts:
            raise ValueError("Caminho relativo inválido")
        effective = tone.normalize_controls(controls if controls is not None else tone.neutral())
        if mode == "sem":
            effective = {**tone.without_detail(effective), "denoise": 0.0, "sharpen": 0.0}
        self._open = expected_sha256
        base, top = self._native_base(
            Path(source_dir) / rel, kind, expected_sha256, effective.get("geometry")
        )
        full_height, full_width = base.shape[:2]
        width, height = min(width, full_width), min(height, full_height)
        x0 = min(max(round(x * full_width - width / 2), 0), full_width - width)
        y0 = min(max(round(y * full_height - height / 2), 0), full_height - height)
        margin = tone.DETAIL_MARGIN
        left, up = max(x0 - margin, 0), max(y0 - margin, 0)
        part = base[up : y0 + height + margin, left : x0 + width + margin]
        piece = features.linearize8(part) if top is None else _unpack(part, top)
        if mode == "mascara":
            inner = (slice(y0 - up, y0 - up + height), slice(x0 - left, x0 - left + width))
            plane = tone.sharpen_mask(piece, effective)[inner]
            grey = np.rint(plane * 255).astype(np.uint8)
            image = Image.fromarray(np.stack([grey, grey, grey], axis=-1), "RGB")
        else:
            inner = (x0 - left, y0 - up, x0 - left + width, y0 - up + height)
            image = rapido.render(piece, effective).crop(inner)
        box = {
            "x0": x0,
            "y0": y0,
            "largura": width,
            "altura": height,
            "foto_largura": full_width,
            "foto_altura": full_height,
        }
        return image, box

    def _native_base(self, src_file, kind, expected_sha256, geo):
        """(pixels, top) of the full photo after crop and turn, held for the next piece.

        An unturned JPEG stays in its 8 bits (~72 MB at 24 MP), `top` None, and only the
        piece asked is linearized. The rest is held as `_pack` gives it (~144 MB).
        """
        from . import export  # export imports this module

        self._check_source(src_file, expected_sha256)
        key = (expected_sha256, kind, json.dumps(geo, sort_keys=True))
        with self._native_decoding:  # a second request waits instead of decoding again
            with self._state:
                held = self._native
            if held is not None and held[0] == key:
                return held[1:]
            with self._state:
                self._native = None  # the old picture leaves before the new one is read
            held = None
            geo = geometry.normalize(geo)
            turned = geo is not None and geo["rotate_deg"] != 0
            pixels = None if kind == "nef" or turned else _jpeg_pixels(src_file)
            if pixels is None:
                linear = geometry.apply(export.load_full_linear(src_file, kind), geo)
                pixels, top = _pack(linear)
            else:
                top = None
                if geo is not None:
                    height, width = pixels.shape[:2]
                    crop = geometry.fit_crop(width, height, 0.0, geo["crop"])
                    x0, y0, x1, y1 = geometry._pixel_box(width, height, crop)
                    pixels = pixels[y0:y1, x0:x1].copy()
                pixels.setflags(write=False)
            with self._state:
                self._native = (key, pixels, top)
        return pixels, top

    # DETALHE-END

    # ------------------------------------------------ small thumbnails of the edited photo (F25)

    def _write_jpeg(self, image, target, quality):
        with NamedTemporaryFile(dir=self.cache_dir, suffix=".tmp", delete=False) as tmp:
            tmp_path = Path(tmp.name)
            try:
                image.save(tmp, "JPEG", quality=quality, subsampling=0, icc_profile=SRGB.tobytes())
                tmp.flush()
                tmp.close()
                if os.path.lexists(target) and linked(target):
                    raise ValueError("Link simbólico no arquivo de prévia")
                written = os.path.getsize(tmp_path)  # E1-IMAGEM
                os.replace(tmp_path, target)
                self._record(target.name, written)  # E1-IMAGEM
            finally:
                tmp.close()
                tmp_path.unlink(missing_ok=True)

    def _existing(self, target):
        """True when the cache file is there; a planted symlink is refused, never followed."""
        if not os.path.lexists(target):
            return False
        if linked(target):
            raise ValueError("Link simbólico no arquivo de prévia")
        return True

    def _thumb_key(self, *parts):
        payload = json.dumps(list(parts), sort_keys=True, separators=(",", ":")).encode("utf-8")
        return "fotolote-" + hashlib.sha256(payload).hexdigest()[:32]

    def _drop_damaged(self, path):
        path.unlink(missing_ok=True)
        with self._state:
            self._forget(path.name)  # E1-IMAGEM

    def _usable(self, target):
        """True for a whole JPEG; a damaged or empty cache file is deleted to be made again."""
        if not self._existing(target):
            return False
        try:
            with target.open("rb") as stream:
                size = stream.seek(0, os.SEEK_END)
                whole = size >= 4 and stream.seek(0) == 0 and stream.read(2) == JPEG_START
                whole = whole and stream.seek(size - 2) and stream.read(2) == JPEG_END
        except OSError:
            whole = False
        if not whole:
            self._drop_damaged(target)
        return bool(whole)

    def _base_pixels(self, base):
        """Pixels of the stored neutral base, or None when it is missing or damaged."""
        if not self._existing(base):
            return None
        try:
            with Image.open(base) as stored:
                return np.asarray(stored.convert("RGB"), dtype=np.uint8)  # E1-IMAGEM: 8 bits
        except (OSError, SyntaxError, ValueError):
            self._drop_damaged(base)
            return None

    @staticmethod
    def _thumb_controls(controls):
        effective = tone.normalize_controls(controls if controls is not None else tone.neutral())
        return {**tone.without_detail(effective), "denoise": 0.0, "sharpen": 0.0}

    def thumbnail_tag(self, expected_sha256, controls=None, size=THUMB_SIZE, kind="jpeg"):
        """Name of the thumbnail of these controls (its ETag), known without building it."""
        effective = self._thumb_controls(controls)
        return self._thumb_name(expected_sha256, kind, size, effective)[-32:]

    def _thumb_name(self, expected_sha256, kind, size, effective):
        version = _calc_version(kind)
        return self._thumb_key(expected_sha256, "thumb", size, effective, version)

    def get_thumbnail(
        self, source_dir, rel_path, kind, expected_sha256, controls=None, size=THUMB_SIZE
    ):
        """Small sRGB JPEG of the edited photo; the original is read once per photo, reduced.

        A neutral base of `size` pixels is stored per photo; every revision is rendered from
        that base, so a new revision costs milliseconds and never reopens the original.
        Noise reduction and sharpening are left out: they are invisible at this size.
        Safe to call from many threads: the same file is never built twice at once.
        """
        return self._thumbnail(source_dir, rel_path, kind, expected_sha256, controls, size)[0]

    def read_thumbnail(
        self, source_dir, rel_path, kind, expected_sha256, controls=None, size=THUMB_SIZE
    ):
        """(tag, JPEG bytes) of the thumbnail, read while nothing may evict or rebuild it."""
        target, data = self._thumbnail(
            source_dir, rel_path, kind, expected_sha256, controls, size, read=True
        )
        return target.stem[-32:], data

    def _thumbnail(self, source_dir, rel_path, kind, expected_sha256, controls, size, read=False):
        if isinstance(size, bool) or not isinstance(size, int) or not 64 <= size <= 512:
            raise ValueError("Tamanho de miniatura inválido")
        validate_outside_source(self.cache_dir, source_dir)
        rel = Path(rel_path)
        if rel.is_absolute() or ".." in rel.parts:
            raise ValueError("Caminho relativo inválido")
        effective = self._thumb_controls(controls)
        self.cache_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = self.cache_dir / (
            self._thumb_name(expected_sha256, kind, size, effective) + ".jpg"
        )
        evict = False
        with self._key_lock(target.name):
            if self._usable(target):
                self._touch(target.name, hit=True)
            else:
                with self._decoding:
                    self._build_thumbnail(
                        Path(source_dir) / rel, kind, expected_sha256, effective, size, target
                    )
                self._touch(target.name, miss=True)
                with self._state:
                    self._thumb_writes += 1
                    evict = self._thumb_writes % THUMB_EVICT_EVERY == 0
            data = target.read_bytes() if read else None
        if evict:
            self._evict(keep_name=target.name)
        return target, data

    def _build_thumbnail(self, src_file, kind, expected_sha256, effective, size, target):
        name = self._thumb_key(expected_sha256, "thumb-base", size, _calc_version(kind))
        base = self.cache_dir / (name + ".jpg")
        with self._key_lock(base.name):
            pixels = self._base_pixels(base)
            if pixels is None:
                self._check_source(src_file, expected_sha256)  # E1-IMAGEM
                self._write_jpeg(encode(_load_proxy_linear(src_file, kind, size)), base, 95)
                pixels = self._base_pixels(base)
                if pixels is None:
                    raise ValueError("Miniatura não pôde ser guardada")
            self._touch(base.name)
        linear = features.linearize8(pixels)  # E1-IMAGEM: same numbers as decode(pixels / 255)
        linear = geometry.apply(linear, effective.get("geometry"))
        self._write_jpeg(encode(tone.apply(linear, effective)), target, 85)

    def _evict_detail(self, keep_name=None):
        """The big pictures have a ceiling of their own: they leave among themselves, oldest
        first, so they never push out the screen pictures and thumbnails."""
        if not self._evicting.acquire(blocking=False):
            return
        try:  # E1-IMAGEM: from the counted sizes, without listing the folder
            with self._state:
                sizes = {n: self._sizes[n] for n in self._detail_names if n in self._sizes}
                self._detail_names &= sizes.keys()  # forget what is gone
                order = dict(self._access)
            total = sum(sizes.values())
            for name in sorted(sizes, key=lambda n: order.get(n, 0)):
                if total <= self.detail_budget:
                    break
                with self._state:
                    if name == keep_name or name in self._key_locks:
                        continue
                    self._remove(name)
                    self._detail_names.discard(name)
                total -= sizes[name]
        finally:
            self._evicting.release()

    def _evict(self, keep_name=None):
        with self._state:  # E1-IMAGEM: the counted total says whether there is anything to do
            if self._bytes <= self.max_bytes:
                return
        if not self._evicting.acquire(blocking=False):
            return  # another thread is already making room
        try:
            with self._state:
                sizes = dict(self._sizes)
                order = dict(self._access)
                details = set(self._detail_names)
            total = sum(sizes.values())
            # screen pictures and thumbnails leave first; the big ones have their own ceiling
            for name in sorted(sizes, key=lambda n: (n in details, order.get(n, 0))):
                if total <= self.max_bytes:
                    break
                with self._state:  # never a file a request is building or sending right now
                    if name == keep_name or name in self._key_locks:
                        continue
                    self._remove(name)
                total -= sizes[name]
        finally:
            self._evicting.release()

    def stats(self):
        """Raises OSError when the space cannot be measured: zero is never invented."""
        total = count = 0
        for path in self._reserved_entries():
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue  # left meanwhile
            if not linked(path) and stat.S_ISREG(info.st_mode):
                total += info.st_size
                count += 1
        return {"hits": self._hits, "misses": self._misses, "bytes": total, "entries": count}

    def clear(self):
        """Delete only the program's own preview files (reserved names) at the top level.

        Links are left alone. What is in use stays and is counted. Raises OSError when the
        folder cannot be listed.
        """
        removed = freed = kept = kept_bytes = 0
        for path in self._reserved_entries():
            size = 0
            try:
                info = path.lstat()
                if linked(path) or not stat.S_ISREG(info.st_mode):
                    continue
                size = info.st_size
                with self._state:  # nobody can start using the file while this is held
                    if path.name in self._key_locks:
                        kept, kept_bytes = kept + 1, kept_bytes + size
                        continue
                    os.unlink(path)
                    self._forget(path.name)  # E1-IMAGEM
            except FileNotFoundError:
                continue
            except OSError:  # on Windows: the file is open somewhere
                kept, kept_bytes = kept + 1, kept_bytes + size
                continue
            removed += 1
            freed += size
        with self._state:  # E1-IMAGEM: what was cleared is decoded again when asked
            self._bases.clear()
            self._wanted.clear()
            self._native = None  # DETALHE
        return {
            "arquivos_removidos": removed,
            "bytes_liberados": freed,
            "nao_removidos": kept,
            "bytes_nao_removidos": kept_bytes,
        }

    def _reserved_entries(self):
        try:
            names = os.listdir(self.cache_dir)
        except FileNotFoundError:
            return []
        return [self.cache_dir / n for n in names if RESERVED_NAME.fullmatch(n)]
