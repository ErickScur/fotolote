"""F32: validated, ordered source membership; never expands an explicit selection."""

import threading
from collections import OrderedDict
from pathlib import Path, PurePosixPath, PureWindowsPath

from . import inventory


def validate_members(root, members):
    root = Path(root)
    if not isinstance(members, (list, tuple)) or len(members) > 200_000:
        raise ValueError("A seleção de fotos é inválida.")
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
            raise ValueError("A seleção de fotos é inválida.")
        rel = PurePosixPath(name)
        if (
            rel.is_absolute()
            or PureWindowsPath(name).drive
            or ".." in rel.parts
            or rel.as_posix() != name
        ):
            raise ValueError("A seleção de fotos é inválida.")
        path = root.joinpath(*rel.parts)
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("A seleção de fotos é inválida.")
        parts = [path]
        while parts[-1] != root:
            parts.append(parts[-1].parent)
        if any(inventory.linked(part) for part in parts if part.exists() or part.is_symlink()):
            raise ValueError("A seleção contém um atalho.")
        if name in seen:
            raise ValueError("A seleção contém fotos repetidas.")
        seen.add(name)
        result.append(name)
    return tuple(result)


# F32-BEGIN

_READS = OrderedDict()
_READ_LOCK = threading.RLock()
_READ_LIMIT = 16 * 1024 * 1024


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

    def start(self, root, members=None, mode="pasta"):
        import secrets

        with _READ_LOCK:
            _READS.clear()
        root = Path(root).resolve(strict=True)
        if mode not in ("pasta", "arquivos"):
            raise ValueError("Escolha uma pasta ou fotos.")
        if members is None:
            found, errors = [], {}
            inventory.scan(root, root, found, errors)
            members = sorted({name for _, name in found} | set(errors))
        names = validate_members(root, members)
        if not names:
            raise ValueError("Nenhuma foto foi escolhida.")
        token = secrets.token_urlsafe(24)
        ids = {secrets.token_urlsafe(16): name for name in names}
        with self._lock:
            self._current = (token, root, mode, ids)
            self._stamps = {name: _optional_stamp(root / name) for name in names}
        return self.page(token)

    def _get(self, token):
        current = self._current
        if current is None or current[0] != token:
            raise ValueError("Esta escolha terminou. Escolha novamente.")
        return current

    def page(self, token, offset=0, limit=60):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Página inválida.")
        with self._lock:
            _, _, mode, ids = self._get(token)
            items = list(ids.items())[offset : offset + limit]
        return {
            "token": token,
            "modo": mode,
            "total": len(ids),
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
                    raise ValueError("Marque as fotos que deseja abrir.")
                wanted = set(selected)
                names = [name for key, name in ids.items() if key in wanted]
            validate_members(root, names)
            if any(_optional_stamp(root / name) != self._stamps[name] for name in names):
                raise ValueError("As fotos mudaram desde a escolha. Confira a pasta novamente.")
            if len(names) < len(ids):
                mode = "arquivos"
            if not keep:
                self._current = None
            return root, mode, names

    def cancel(self, token):
        with self._lock:
            self._get(token)
            self._current = None
            with _READ_LOCK:
                _READS.clear()

    def thumbnail(self, token, item_id):
        import io

        from PIL import Image

        with self._lock:
            _, root, _, ids = self._get(token)
            if item_id not in ids:
                raise ValueError("Foto inválida.")
            name = ids[item_id]
            validate_members(root, [name])
            if Path(name).suffix.lower() not in (".jpg", ".jpeg"):
                return None
            try:
                with Image.open(io.BytesIO(cached_read(root / name, remember=True))) as image:
                    image.thumbnail((240, 180))
                    result = io.BytesIO()
                    image.convert("RGB").save(result, format="JPEG")
                return result.getvalue()
            except (OSError, ValueError):
                return None


# F32-END
