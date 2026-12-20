"""Bounded-disk LRU cache of half-resolution sRGB+ICC proxy previews outside source folders."""

import contextlib
import hashlib
import json
import os
import re
import stat
import threading
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
import rawpy
from PIL import Image

from . import features, geometry, tone
from .color import SRGB
from .develop import MAX_PIXELS, encode, load_linear
from .inventory import digest, linked

DEFAULT_MAX_BYTES = 200 * 1024 * 1024
DEFAULT_MAX_SIZE = 1024
DETAIL_SIZE = 2400  # long side of the enlarged preview asked for when she zooms in (F26)
DETAIL_WORKERS = 2  # detail previews decoded side by side: they are big
DETAIL_SHARE = 0.25  # the detail level may hold at most this part of the byte budget...
DETAIL_MIN_BYTES = 32 * 1024 * 1024  # ...but never less than this (a dozen big pictures)
THUMB_SIZE = 240  # long side of the overview thumbnails (F25)
THUMB_EVICT_EVERY = 50  # thumbnails are tiny: the byte budget is checked once per so many
THUMB_WORKERS = 3  # thumbnails decoded side by side; more only fights for the disk and memory
JPEG_START, JPEG_END = b"\xff\xd8", b"\xff\xd9"
RESERVED_NAME = re.compile(r"fotolote-[0-9a-f]{32}\.jpg")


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
        if not os.path.lexists(src) or linked(src):
            raise ValueError("Pasta de origem inválida ou com link simbólico")
        resolved_source = src.resolve(strict=True)
        if not resolved_source.is_dir():
            raise ValueError("Pasta de origem inválida")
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
            raise ValueError("Destino não pode ficar dentro da pasta de origem")
    return target


def _fit_long_side(linear, size):
    """Exact reduction to `size` on the long side (the box reduction only divides by integers)."""
    height, width = linear.shape[:2]
    longest = max(height, width)
    if longest <= size:
        return linear
    ratio = size / longest
    new = (max(1, round(width * ratio)), max(1, round(height * ratio)))
    planes = [
        np.asarray(
            Image.fromarray(np.ascontiguousarray(linear[..., c]), "F").resize(
                new, Image.Resampling.LANCZOS
            ),
            dtype=np.float32,
        )
        for c in range(linear.shape[2])
    ]
    return np.clip(np.stack(planes, axis=-1), 0.0, None).astype(np.float32)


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
            rgb = raw.postprocess(
                half_size=True,
                use_camera_wb=True,
                use_auto_wb=False,
                no_auto_bright=True,
                output_bps=16,
                gamma=(1, 1),
                output_color=rawpy.ColorSpace.sRGB,
            )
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
        # up to twice the size is decoded, then reduced exactly: sharper than the integer box
        return _fit_long_side(load_linear(path, kind, min(max_size * 2, longest)), max_size)
    half = max(1, longest // 2)
    floor = min(longest, 64)
    target_size = min(max_size, max(half, floor))
    return load_linear(path, kind, target_size)


class ProxyCache:
    """Half-resolution sRGB+ICC JPEG proxy cache with strict LRU byte budget enforcement."""

    def __init__(
        self, cache_dir, max_bytes=DEFAULT_MAX_BYTES, max_size=DEFAULT_MAX_SIZE, source_dir=None
    ):
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
            raise ValueError("Limite de bytes inválido")
        if (
            isinstance(max_size, bool)
            or not isinstance(max_size, int)
            or not 64 <= max_size <= 4096
        ):
            raise ValueError("Tamanho máximo inválido")
        self.cache_dir = validate_outside_source(cache_dir, source_dir)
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
        if self.cache_dir.exists():
            entries = sorted(self._managed_files(), key=lambda p: p.stat().st_mtime_ns)
            for item in entries:
                self._access[item.name] = self._next_tick()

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

    def _cache_key(self, expected_sha256, variant, effective_controls, size=None):
        parts = [expected_sha256, variant, self.max_size, effective_controls]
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
    ):
        """(path, JPEG bytes), read while nothing may evict or rebuild the file.

        Never needs the server lock: one lock per cache file, and few decodings at a time.
        """
        return self._preview(
            source_dir, rel_path, kind, expected_sha256, controls, variant, size, read=True
        )

    def _preview(
        self, source_dir, rel_path, kind, expected_sha256, controls, variant, size, read=False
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
        key = self._cache_key(expected_sha256, variant, effective, size)
        self.cache_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = self.cache_dir / f"{key}.jpg"
        built = False
        with self._key_lock(target.name):
            if os.path.lexists(target):
                if linked(target):
                    raise ValueError("Link simbólico no arquivo de prévia")
                self._touch(target.name, hit=True)
            else:
                guard = self._detail_decoding if size is not None else contextlib.nullcontext()
                with guard:
                    self._build_preview(
                        Path(source_dir) / rel, kind, expected_sha256, effective, size, target
                    )
                self._touch(target.name, miss=True)
                if size is not None:
                    with self._state:
                        self._detail_names.add(target.name)
                built = True
            data = target.read_bytes() if read else None
        if built:
            if size is not None:
                self._evict_detail(keep_name=target.name)
            self._evict(keep_name=target.name)
        return target, data

    def _build_preview(self, src_file, kind, expected_sha256, effective, size, target):
        if not os.path.lexists(src_file) or linked(src_file):
            raise ValueError("Arquivo de origem inválido ou link simbólico")
        if digest(src_file) != expected_sha256:
            raise ValueError("Arquivo de origem foi alterado")
        if size is None:
            linear = _load_proxy_linear(src_file, kind, self.max_size)
        else:
            linear = _load_proxy_linear(src_file, kind, size, native=True)
        linear = geometry.apply(linear, effective.get("geometry"))  # turn and crop before tone
        image = encode(tone.apply(linear, effective))
        self._write_jpeg(image, target, 92)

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
                os.replace(tmp_path, target)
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
            self._access.pop(path.name, None)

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
                return np.asarray(stored.convert("RGB"), dtype=np.float32) / 255
        except (OSError, SyntaxError, ValueError):
            self._drop_damaged(base)
            return None

    @staticmethod
    def _thumb_controls(controls):
        effective = tone.normalize_controls(controls if controls is not None else tone.neutral())
        return {**effective, "denoise": 0.0, "sharpen": 0.0}

    def thumbnail_tag(self, expected_sha256, controls=None, size=THUMB_SIZE):
        """Name of the thumbnail of these controls (its ETag), known without building it."""
        key = self._thumb_key(expected_sha256, "thumb", size, self._thumb_controls(controls))
        return key[-32:]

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
            self._thumb_key(expected_sha256, "thumb", size, effective) + ".jpg"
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
        base = self.cache_dir / (self._thumb_key(expected_sha256, "thumb-base", size) + ".jpg")
        with self._key_lock(base.name):
            pixels = self._base_pixels(base)
            if pixels is None:
                if not os.path.lexists(src_file) or linked(src_file):
                    raise ValueError("Arquivo de origem inválido ou link simbólico")
                if digest(src_file) != expected_sha256:
                    raise ValueError("Arquivo de origem foi alterado")
                self._write_jpeg(encode(_load_proxy_linear(src_file, kind, size)), base, 95)
                pixels = self._base_pixels(base)
                if pixels is None:
                    raise ValueError("Miniatura não pôde ser guardada")
            self._touch(base.name)
        linear = features.decode(pixels).astype(np.float32)
        linear = geometry.apply(linear, effective.get("geometry"))
        self._write_jpeg(encode(tone.apply(linear, effective)), target, 85)

    def _evict_detail(self, keep_name=None):
        """The big pictures have a ceiling of their own: they leave among themselves, oldest
        first, so they never push out the screen pictures and thumbnails."""
        if not self._evicting.acquire(blocking=False):
            return
        try:
            with self._state:
                names = set(self._detail_names)
            sizes = {}
            for path in self._managed_files():
                if path.name in names:
                    with contextlib.suppress(OSError):
                        sizes[path] = path.stat().st_size
            with self._state:
                self._detail_names &= {p.name for p in sizes}  # forget what is gone
                order = dict(self._access)
            total = sum(sizes.values())
            for candidate in sorted(sizes, key=lambda p: order.get(p.name, 0)):
                if total <= self.detail_budget:
                    break
                with self._state:
                    if candidate.name == keep_name or candidate.name in self._key_locks:
                        continue
                    self._access.pop(candidate.name, None)
                    self._detail_names.discard(candidate.name)
                    candidate.unlink(missing_ok=True)
                total -= sizes[candidate]
        finally:
            self._evicting.release()

    def _evict(self, keep_name=None):
        if not self._evicting.acquire(blocking=False):
            return  # another thread is already making room
        try:
            sizes = {}
            for path in self._managed_files():
                try:
                    sizes[path] = path.stat().st_size
                except OSError:  # removed meanwhile by another request
                    continue
            total = sum(sizes.values())
            if total <= self.max_bytes:
                return
            with self._state:
                order = dict(self._access)
                details = set(self._detail_names)
            # screen pictures and thumbnails leave first; the big ones have their own ceiling
            for candidate in sorted(sizes, key=lambda p: (p.name in details, order.get(p.name, 0))):
                if total <= self.max_bytes:
                    break
                with self._state:  # never a file a request is building or sending right now
                    if candidate.name == keep_name or candidate.name in self._key_locks:
                        continue
                    self._access.pop(candidate.name, None)
                    candidate.unlink(missing_ok=True)
                total -= sizes[candidate]
        finally:
            self._evicting.release()

    def stats(self):
        if not self.cache_dir.exists():
            return {"hits": self._hits, "misses": self._misses, "bytes": 0, "entries": 0}
        files = self._managed_files()
        return {
            "hits": self._hits,
            "misses": self._misses,
            "bytes": sum(p.stat().st_size for p in files),
            "entries": len(files),
        }

    def clear(self):
        """Delete only the program's own preview files (reserved names) at the top level."""
        removed = freed = 0
        if not self.cache_dir.is_dir():
            return {"arquivos_removidos": 0, "bytes_liberados": 0}
        for path in self._reserved_entries():
            try:
                with self._key_lock(path.name):  # waits for a request that is sending it
                    info = path.lstat()
                    is_link = linked(path)
                    if not is_link and not stat.S_ISREG(info.st_mode):
                        continue
                    os.unlink(path)
            except FileNotFoundError:
                continue
            except OSError:
                continue
            removed += 1
            freed += 0 if is_link else info.st_size
            with self._state:
                self._access.pop(path.name, None)
        return {"arquivos_removidos": removed, "bytes_liberados": freed}

    def _reserved_entries(self):
        try:
            names = os.listdir(self.cache_dir)
        except OSError:
            return []
        return [self.cache_dir / n for n in names if RESERVED_NAME.fullmatch(n)]
