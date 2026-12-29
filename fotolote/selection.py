"""F32: validated, ordered source membership; never expands an explicit selection."""

import stat
import threading
from collections import OrderedDict
from pathlib import Path, PurePosixPath, PureWindowsPath

from . import inventory


class SelectionRefused(ValueError):
    """A choice refused with a sentence written for her: the screen shows it as is."""


def validate_members(root, members):
    root = Path(root)
    if not isinstance(members, (list, tuple)) or len(members) > 200_000:
        raise SelectionRefused("A seleção de fotos é inválida.")
    result = []
    seen = set()
    for name in members:
        if (
            not isinstance(name, str)
            or not name
            or "\\" in name
            or ":" in name
            or any(ord(c) < 32 for c in name)
        ):
            raise SelectionRefused("A seleção de fotos é inválida.")
        rel = PurePosixPath(name)
        if (
            rel.is_absolute()
            or PureWindowsPath(name).drive
            or ".." in rel.parts
            or rel.as_posix() != name
        ):
            raise SelectionRefused("A seleção de fotos é inválida.")
        path = root.joinpath(*rel.parts)
        if not path.resolve().is_relative_to(root.resolve()):
            raise SelectionRefused("A seleção de fotos é inválida.")
        parts = [path]
        while parts[-1] != root:
            parts.append(parts[-1].parent)
        if any(inventory.linked(part) for part in parts if part.exists() or part.is_symlink()):
            raise SelectionRefused("A seleção contém um atalho.")
        if name in seen:
            raise SelectionRefused("A seleção contém fotos repetidas.")
        seen.add(name)
        result.append(name)
    return tuple(result)


# NAO-ACEITOS-BEGIN: photos the program does not open are said, never left out in silence
_OTHER_PHOTOS = frozenset(
    "3fr arw avif bmp cr2 cr3 crw dng gif heic heif hif iiq nrw orf pef png psd raf raw "  # noqa: SIM905
    "rw2 sr2 srf srw tif tiff webp".split()
)


def left_out(root):
    """{"CR3": 3} of the other photo formats under `root`; links and hidden ones do not count."""
    found = {}
    try:
        entries = list(root.iterdir())
    except OSError:
        return found
    for path in entries:
        try:
            hidden = getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_HIDDEN
            if path.name.startswith(".") or hidden or inventory.linked(path):
                continue
            if path.is_dir():
                for kind, count in left_out(path).items():
                    found[kind] = found.get(kind, 0) + count
            elif path.suffix[1:].lower() in _OTHER_PHOTOS and path.is_file():
                kind = path.suffix[1:].upper()
                found[kind] = found.get(kind, 0) + 1
        except OSError:
            continue
    return found


def left_out_sentence(found):
    """ "" when nothing was left out."""
    if not found:
        return ""
    parts = [
        f"{n} {'arquivo' if n == 1 else 'arquivos'} {kind}" for kind, n in sorted(found.items())
    ]
    listed = parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} e {parts[-1]}"
    one = sum(found.values()) == 1
    rest = "não é aceito e ficou de fora" if one else "não são aceitos e ficaram de fora"
    return f"{listed} {rest}."


# NAO-ACEITOS-END


# F32-BEGIN

_READS = OrderedDict()
_READ_LOCK = threading.RLock()
_READ_LIMIT = 16 * 1024 * 1024
THUMB_SLOTS = 3  # thumbnails of the choice decoded side by side


def _stamp(path):
    stat = path.stat()
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def _optional_stamp(path):
    try:
        return _stamp(path)
    except OSError:
        return None


def cached_read(path, *, remember=False):
    key = str(path.resolve())
    stamp = _stamp(path)
    with _READ_LOCK:
        hit = _READS.pop(key, None)
        if hit is not None and hit[0] == stamp:
            _READS[key] = hit
            return hit[1]
    data = path.read_bytes()
    if remember and len(data) <= _READ_LIMIT and _stamp(path) == stamp:
        with _READ_LOCK:
            _READS[key] = (stamp, data)
            while sum(len(item[1]) for item in _READS.values()) > _READ_LIMIT:
                _READS.popitem(last=False)
    return data


class SelectionManager:
    """Ephemeral capabilities; selecting never writes a review session."""

    def __init__(self):
        self._lock = threading.RLock()
        self._current = None
        self._stamps = {}
        self._left_out = ""
        self._slots = threading.BoundedSemaphore(THUMB_SLOTS)
        self._emptied = 0  # times a choice started or was cancelled: what was read is dropped

    def start(self, root, members=None, mode="pasta"):
        import secrets

        with _READ_LOCK:
            _READS.clear()
        root = Path(root).resolve(strict=True)
        if mode not in ("pasta", "arquivos"):
            raise SelectionRefused("Escolha uma pasta ou fotos.")
        outside = ""  # NAO-ACEITOS: only a whole folder leaves files out
        if members is None:
            outside = left_out_sentence(left_out(root))
            found, errors = [], {}
            inventory.scan(root, root, found, errors)
            members = sorted({name for _, name in found} | set(errors))
        names = validate_members(root, members)
        if not names:
            if outside:
                raise SelectionRefused(f"{outside} O programa abre fotos JPG e NEF.")
            raise SelectionRefused("Nenhuma foto foi escolhida.")
        token = secrets.token_urlsafe(24)
        ids = {secrets.token_urlsafe(16): name for name in names}
        with self._lock:
            self._emptied += 1
            self._current = (token, root, mode, ids)
            self._left_out = outside
            self._stamps = {name: _optional_stamp(root / name) for name in names}
        return self.page(token)

    def _get(self, token):
        current = self._current
        if current is None or current[0] != token:
            raise SelectionRefused("Esta escolha terminou. Escolha novamente.")
        return current

    def page(self, token, offset=0, limit=60):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise SelectionRefused("Página inválida.")
        with self._lock:
            _, _, mode, ids = self._get(token)
            outside = self._left_out
            items = list(ids.items())[offset : offset + limit]
        return {
            "token": token,
            "modo": mode,
            "total": len(ids),
            "fora": outside,
            "offset": offset,
            "itens": [
                {"id": key, "nome": name, "formato": Path(name).suffix[1:].upper()}
                for key, name in items
            ],
        }

    # F33-BEGIN
    def peek(self, token, selected=None):
        """What `take` would open, without using up the choice."""
        return self.take(token, selected, keep=True)

    # F33-END

    def take(self, token, selected=None, *, keep=False):
        with self._lock:
            _, root, mode, ids = self._get(token)
            if selected is None:
                names = list(ids.values())
            else:
                if (
                    not isinstance(selected, list)
                    or not selected
                    or any(not isinstance(k, str) or k not in ids for k in selected)
                    or len(set(selected)) != len(selected)
                ):
                    raise SelectionRefused("Marque as fotos que deseja abrir.")
                wanted = set(selected)
                names = [name for key, name in ids.items() if key in wanted]
            validate_members(root, names)
            if any(_optional_stamp(root / name) != self._stamps[name] for name in names):
                raise SelectionRefused(
                    "As fotos mudaram desde a escolha. Confira a pasta novamente."
                )
            if len(names) < len(ids):
                mode = "arquivos"
            if not keep:
                self._current = None
            return root, mode, names

    def cancel(self, token):
        with self._lock:
            self._get(token)
            self._current = None
            self._emptied += 1
            with _READ_LOCK:
                _READS.clear()

    def thumbnail(self, token, item_id):
        import io

        from PIL import Image

        # F84: the decoding happens outside the lock, so opening never waits for it
        with self._lock:
            _, root, _, ids = self._get(token)
            if item_id not in ids:
                raise SelectionRefused("Foto inválida.")
            name = ids[item_id]
            emptied = self._emptied
        validate_members(root, [name])
        if Path(name).suffix.lower() not in (".jpg", ".jpeg"):
            return None
        with self._slots:
            with self._lock:
                self._get(token)  # the choice ended while this one waited: nothing is read
            try:
                with Image.open(io.BytesIO(cached_read(root / name, remember=True))) as image:
                    image.thumbnail((240, 180))
                    result = io.BytesIO()
                    image.convert("RGB").save(result, format="JPEG")
                picture = result.getvalue()
            except (OSError, ValueError):
                picture = None
        with self._lock:
            if emptied != self._emptied:  # kept after the clearing: dropped again
                with _READ_LOCK:
                    _READS.pop(str((root / name).resolve()), None)
            self._get(token)
        return picture


# F32-END
