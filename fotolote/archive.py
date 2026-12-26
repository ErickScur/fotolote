"""F20: reconnect a moved photo folder by content, keep a copy of the decisions, restore it.

Everything here only reads the photo folders. The photo folder of a session changes only in
`apply_relink`, in one database transaction, and only after the content was verified (sha256).
Logs carry counts, never paths or names.
"""

import errno
import hashlib
import json
import os
import secrets
import threading
import unicodedata
from collections import Counter
from pathlib import Path

from . import alerts, applog, opening
from .inventory import linked
from .preview import validate_outside_source

PHOTO_SUFFIXES = {".jpg", ".jpeg", ".mpo", ".nef"}
CHUNK = 1024 * 1024
NOT_FOUND_TEXT = "Essa pasta não foi encontrada. Confira o caminho e tente de novo."
INSIDE_TEXT = "Escolha uma pasta de fotos que não contenha os dados do programa."
RUNNING_TEXT = "Uma pasta deste ensaio já está sendo conferida. Aguarde ou cancele."
NOT_READY_TEXT = "Não há uma conferência pronta para confirmar."
NONE_FOUND_TEXT = "Nenhuma foto deste ensaio foi encontrada nessa pasta."
APPLIED_TEXT = "Pronto. O ensaio agora usa a pasta nova."
FAILED_TEXT = "Não foi possível terminar a conferência desta pasta. Tente de novo."
CANCELLED_TEXT = "Conferência cancelada. Nada foi alterado."
WORKING_TEXT = "Conferindo as fotos desta pasta."


class Cancelled(Exception):
    """The caller asked to stop a long scan."""


class RelinkRefused(ValueError):
    """A request that cannot be accepted; the message is plain Portuguese for the user."""


def count_text(count):
    """Brazilian thousands separator: 1998 -> '1.998'."""
    return f"{int(count):,}".replace(",", ".")


def _plural(count, one, many):
    return one if count == 1 else many


def _file_digest(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while block := stream.read(CHUNK):
            digest.update(block)
    return digest.hexdigest()


def _candidates(folder, should_stop):
    """Photo files under `folder` (relative posix paths), never following links."""
    found = []
    pending = [Path(folder)]
    while pending:
        current = pending.pop()
        if should_stop and should_stop():
            raise Cancelled
        try:
            entries = sorted(os.scandir(current), key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            path = Path(entry.path)
            try:
                if linked(path):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    pending.append(path)
                elif entry.is_file(follow_symlinks=False) and (
                    path.suffix.lower() in PHOTO_SUFFIXES
                ):
                    found.append(path.relative_to(folder).as_posix())
            except OSError:
                continue
    return sorted(found)


def _scan(folder, on_progress=None, should_stop=None):
    names = _candidates(folder, should_stop)
    by_hash, by_path, unreadable = {}, {}, 0
    total = len(names)
    if on_progress:
        on_progress(0, total)
    for done, rel in enumerate(names, 1):
        if should_stop and should_stop():
            raise Cancelled
        try:
            checksum = _file_digest(Path(folder) / rel)
        except OSError:
            unreadable += 1
        else:
            by_hash.setdefault(checksum, []).append(rel)
            by_path[rel] = checksum
        if on_progress:
            on_progress(done, total)
    return by_hash, by_path, unreadable


def scan_folder(folder, *, on_progress=None, should_stop=None, stats=None):
    """sha256 -> relative paths of every photo file under `folder` (read only).

    Links are never followed. A file that cannot be read is skipped and counted in
    `stats["ilegiveis"]`. `should_stop()` returning true raises `Cancelled`.
    """
    by_hash, _, unreadable = _scan(Path(folder), on_progress, should_stop)
    if stats is not None:
        stats["ilegiveis"] = unreadable
    return by_hash


def _choose(paths, wanted):
    """Same relative path first, then same file name, then first in alphabetical order."""
    if wanted in paths:
        return wanted
    name = Path(wanted).name
    same_name = [p for p in sorted(paths) if Path(p).name == name]
    return same_name[0] if same_name else min(paths)


LOST_SHOWN = 5


def _assign(wanted, by_hash, share):
    """key -> file of the same content, from (key, sha256, old path). The old path is taken
    first, then the same name, then any: a file is repeated only with `share`, when no identical
    one is free."""
    mapping, used = {}, set()
    for exact, named in ((True, False), (False, True), (False, False)):
        for key, checksum, rel in wanted:
            free = [p for p in by_hash.get(checksum, ()) if p not in used]
            if exact:
                free = [p for p in free if p == rel]
            elif named:
                free = [p for p in free if Path(p).name == Path(rel).name]
            elif not free and share:
                free = by_hash.get(checksum, [])
            if key not in mapping and free:
                mapping[key] = _choose(free, rel)
                used.add(mapping[key])
    return mapping


def relink_text(found, missing, changed, total):
    if total == 0:
        return "Este ensaio não tem fotos para conferir."
    all_of = f"{count_text(total)} fotos"
    if missing == 0:
        parts = ["A foto está nesta pasta." if total == 1 else f"As {all_of} estão nesta pasta."]
    elif found == 0 and missing == total:
        parts = [
            "A foto não está nesta pasta."
            if total == 1
            else f"Nenhuma das {all_of} está nesta pasta."
        ]
    else:
        there = _plural(found, "está", "estão")
        parts = [f"{count_text(found)} de {all_of} {there} nesta pasta."]
        parts.append(
            f"{count_text(missing)} "
            + _plural(missing, "foto não está aqui.", "fotos não estão aqui.")
        )
    if changed:
        parts.append(_changed_text(changed))
    return " ".join(parts)


def _changed_text(changed):
    return f"{count_text(changed)} " + _plural(
        changed,
        "foto com o mesmo nome tem conteúdo diferente e não foi usada.",
        "fotos com o mesmo nome têm conteúdo diferente e não foram usadas.",
    )


def plan_relink(rev, folder, *, on_progress=None, should_stop=None):
    """Match every photo of the session to a file of identical content under `folder`.

    Returns `encontradas`, `faltando`, `mudaram_de_lugar`, `alteradas`, `exata`, `texto` and
    `mapa` (photo id -> new relative path). Matching is by content only: a file with the same
    relative path but other content is counted in `alteradas` and never used.
    """
    _, rows = rev.relink_rows()
    by_hash, by_path, _ = _scan(Path(folder), on_progress, should_stop)
    mapping = _assign([(r["id"], r["sha256"], r["rel_path"]) for r in rows], by_hash, True)
    moved, changed = 0, 0
    for row in rows:
        if row["id"] in mapping:
            moved += mapping[row["id"]] != row["rel_path"]
        elif row["rel_path"] in by_path:
            changed += 1
    uses = Counter(mapping.values())
    sharing = sum(count for count in uses.values() if count > 1)
    text = relink_text(
        found=len(mapping), missing=len(rows) - len(mapping), changed=changed, total=len(rows)
    )
    if sharing:
        text += (
            f" {count_text(sharing)} fotos iguais usam o mesmo arquivo nesta pasta; "
            "cada uma mantém os próprios ajustes."
        )
    found, total = len(mapping), len(rows)
    missing = total - found
    return {
        "encontradas": found,
        "faltando": missing,
        "mudaram_de_lugar": moved,
        "alteradas": changed,
        "exata": total > 0 and missing == 0,
        "texto": text,
        "mapa": mapping,
    }


def _check_folder(rev, folder, cache_dir=None):
    path = Path(os.path.expanduser(str(folder)))
    if not path.is_absolute() or not path.is_dir() or linked(path):
        raise ValueError(NOT_FOUND_TEXT)
    try:
        validate_outside_source(rev.db_path, path)
        if cache_dir is not None:
            validate_outside_source(Path(cache_dir), path)
    except (ValueError, OSError):
        raise ValueError(INSIDE_TEXT) from None
    return path.resolve(strict=True)


def apply_relink(rev, folder, plan, *, cache_dir=None):
    """Switch the session to `folder` in one transaction; decisions are never touched."""
    target = _check_folder(rev, folder, cache_dir)
    rev.relink_apply(target, plan["mapa"])
    applog.log_event(
        "relink_aplicado",
        encontradas=plan["encontradas"],
        faltando=plan["faltando"],
        mudaram=plan["mudaram_de_lugar"],
    )
    return target


def _public(result):
    return {k: v for k, v in result.items() if k != "mapa"}


class _Check:
    def __init__(self, folder, total):
        self.folder = folder
        self.state = "conferindo"
        self.done = 0
        self.total = total
        self.text = WORKING_TEXT
        self.result = None
        self.plan = None
        self.stop = threading.Event()
        self.thread = None


class RelinkManager:
    """One background content check per session; confirming switches the folder."""

    def __init__(self, is_busy=None, cache_dir=None):
        self._is_busy = is_busy or (lambda rev: None)
        self._cache_dir = None if cache_dir is None else Path(cache_dir)
        self._lock = threading.RLock()
        self._runs = {}

    def _busy(self, rev):
        reason = self._is_busy(rev)
        if reason:
            raise RelinkRefused(reason)

    def status(self, rev):
        with self._lock:
            run = self._runs.get(rev.session_id)
            if run is None:
                return {
                    "estado": "nenhuma",
                    "conferidas": 0,
                    "total": 0,
                    "texto": "",
                    "resultado": None,
                }
            return {
                "estado": run.state,
                "conferidas": run.done,
                "total": run.total,
                "texto": run.text,
                "resultado": None if run.result is None else _public(run.result),
            }

    def start(self, rev, folder):
        try:
            target = _check_folder(rev, folder, self._cache_dir)
        except ValueError as refused:
            raise RelinkRefused(str(refused)) from None
        with self._lock:
            current = self._runs.get(rev.session_id)
            if current is not None and current.state == "conferindo":
                raise RelinkRefused(RUNNING_TEXT)
            self._busy(rev)
            _, rows = rev.relink_rows()
            run = _Check(target, len(rows))
            run.thread = threading.Thread(
                target=self._work, args=(rev, run), name=f"fotolote-relink-{rev.session_id}"
            )
            self._runs[rev.session_id] = run
            run.thread.start()
        return self.status(rev)

    def _progress(self, run):
        def update(done, total):
            with self._lock:
                run.done, run.total = done, total

        return update

    def _work(self, rev, run):
        try:
            plan = plan_relink(
                rev, run.folder, on_progress=self._progress(run), should_stop=run.stop.is_set
            )
        except Cancelled:
            return
        except Exception as exc:  # noqa: BLE001 - never expose paths or tracebacks
            with self._lock:
                if not run.stop.is_set():
                    run.state, run.text = "falhou", FAILED_TEXT
            applog.log_event("relink_falhou", erro=type(exc).__name__)
            return
        with self._lock:
            if run.stop.is_set():
                return
            run.plan, run.result = plan, plan
            run.state, run.text = "pronta", plan["texto"]
            run.done = run.total

    def cancel(self, rev):
        with self._lock:
            run = self._runs.get(rev.session_id)
            if run is not None and run.state in {"conferindo", "pronta"}:
                run.stop.set()
                run.state, run.text, run.result = "cancelada", CANCELLED_TEXT, None
        return self.status(rev)

    def apply(self, rev):
        with self._lock:
            run = self._runs.get(rev.session_id)
            if run is None or run.state != "pronta" or run.plan is None:
                raise RelinkRefused(NOT_READY_TEXT)
            if run.plan["encontradas"] < 1:
                raise RelinkRefused(NONE_FOUND_TEXT)
            self._busy(rev)
            try:
                apply_relink(rev, run.folder, run.plan, cache_dir=self._cache_dir)
            except ValueError as refused:
                raise RelinkRefused(str(refused)) from None
            run.state, run.text = "aplicada", APPLIED_TEXT
        return {"texto": APPLIED_TEXT}

    def shutdown(self, timeout=5.0):
        with self._lock:
            runs = list(self._runs.values())
            for run in runs:
                run.stop.set()
        for run in runs:
            if run.thread is not None:
                run.thread.join(timeout)


# ---------------------------------------------------------------- decision copy and restore

SCHEMA_NAME = "fotolote-arquivo"
SCHEMA_VERSION = 2
DETAIL_SCHEMA_VERSION = 3  # DETALHE: only when some photo has manual detail
COLOR_SCHEMA_VERSION = 4  # F56: only when some photo has Contraste, Matiz or Vibração
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
MAX_PHOTOS = 200_000
MAX_GROUPS = 100_000
MAX_CAMERAS = 100  # RELOGIO
MAX_CLOCK_SECONDS = 10**10  # about three centuries: a camera with the wrong date
MAX_DISMISSED = 64  # dismissed alert names accepted per photo
DISMISSABLE = tuple(a for a in alerts.NOMINAL_ALERTS if a != alerts.ALERT_READ_FAILURE)
NOT_AN_ARCHIVE_TEXT = "Este arquivo não é uma cópia dos ajustes feita por este programa."
OTHER_VERSION_TEXT = (
    "Esta cópia dos ajustes foi feita por outra versão do programa e não pode ser lida aqui."
)
TOO_BIG_TEXT = "Este arquivo é grande demais para ser uma cópia dos ajustes."
SAVED_TEXT = "A cópia dos ajustes deste ensaio foi criada. As fotos não foram copiadas."
ENGINE_WARNING = (
    "Esta cópia dos ajustes foi feita por outra versão do programa. "
    "O resultado pode ficar um pouco diferente."
)
# F34-BEGIN: nothing is called done before the file was read back
NOT_CREATED_TEXT = "Nenhum arquivo foi criado."
LEFTOVER_TEXT = "Ficou um arquivo incompleto nessa pasta: {}. Pode apagá-lo."
COPY_FULL_TEXT = "Não há espaço livre nessa pasta para a cópia dos ajustes. Libere espaço."
COPY_FAILED_TEXT = "Não foi possível criar a cópia dos ajustes nessa pasta. Confira a pasta."
COPY_DAMAGED_TEXT = "A cópia dos ajustes não passou na conferência depois de gravada."
# F34-END
CONTROL_KEYS = {
    "geometry",
    "exposure_ev",
    "shadows",
    "highlights",
    "whites",
    "blacks",
    "temperature",
    "bw",
    "wb",
    "denoise",
    "sharpen",
    "detail",
    "contrast",
    "tint",
    "vibrance",
}
HEX64 = frozenset("0123456789abcdef")


def _safe_name(name):
    cleaned = "".join(c if (c.isalnum() or c in " _-.") else "_" for c in name)
    return cleaned.strip(" ._")[:60] or "ensaio"


# F34-BEGIN
_NEW_FILE = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)


class CopyFailed(ValueError):
    """The copy was not made; the message is plain Portuguese for the user."""


def _verify_written(target, data):
    """Read the file back from disk: same bytes, and an archive this program accepts."""
    try:
        read_document(target)
        same = target.read_bytes() == data
    except (OSError, ValueError):
        same = False
    if not same:
        raise CopyFailed(COPY_DAMAGED_TEXT)


def _failure(failure, tmp, removed):
    if isinstance(failure, CopyFailed):
        text = str(failure)
    else:
        full = getattr(failure, "errno", None) == errno.ENOSPC
        text = COPY_FULL_TEXT if full else COPY_FAILED_TEXT
    leftover = getattr(failure, "leftover", None) or (None if removed else tmp.name)
    after = LEFTOVER_TEXT.format(leftover) if leftover else NOT_CREATED_TEXT
    return CopyFailed(f"{text} {after}")


def _promote_new(tmp, directory, stem):
    """Give the finished temporary a free name, the way the export does (no hard links)."""
    from . import export

    for attempt in range(1, 1000):
        name = f"{stem}.json" if attempt == 1 else f"{stem}-{attempt}.json"
        final = directory / name
        own = None
        try:
            if export._promote_exclusive(tmp, final):
                return final
            try:  # this volume cannot rename without replacing: reserve the name first
                descriptor = os.open(final, _NEW_FILE, 0o600)
            except FileExistsError:
                continue
            try:
                own = export._ident(os.fstat(descriptor))
            finally:
                os.close(descriptor)
            if not export._is_our_reservation(final, own):  # someone else's by now
                continue
            export._promote(tmp, final)
        except BaseException as failure:
            removed = own is None or export._remove_own_reservation(final, own)
            if not isinstance(failure, export._ItemFailure | export._JobPause):
                raise
            if own is None and getattr(failure, "reason", None) == export.REASON_EXISTS:
                continue
            refused = CopyFailed(COPY_FAILED_TEXT)
            refused.leftover = None if removed else final.name
            raise refused from None
        return final
    raise CopyFailed(COPY_FAILED_TEXT)


def _write_new(directory, stem, data, verify=None):
    """Create `stem.json` without ever overwriting; add a counter on a name clash.

    Written under a temporary name, synced and, with `verify`, read back before it gets the
    final name. Any failure removes only what this call created.
    """
    from . import export

    tmp = directory / f".fotolote-copia-{secrets.token_hex(8)}.part"
    try:
        descriptor = os.open(tmp, _NEW_FILE, 0o600)
    except OSError as failure:
        raise _failure(failure, tmp, True) from None
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if verify:
            verify(tmp, data)
        return _promote_new(tmp, directory, stem)
    except (OSError, CopyFailed) as failure:
        raise _failure(failure, tmp, export._unlink_quietly(tmp)) from None
    except BaseException:
        export._unlink_quietly(tmp)
        raise


# F34-END


# F34-BEGIN: only the photo folder itself and what is inside it are refused
def _inside(path, folder):
    """True when `path` is `folder` or lies in it, however it is written; True if unsure."""
    try:
        target, root = path.resolve(strict=True), folder.resolve(strict=True)
        if Path(os.path.normcase(target)).is_relative_to(os.path.normcase(root)):
            return True
        return any(os.path.samefile(part, root) for part in (target, *target.parents))
    except OSError:
        return True


# F34-END


def _check_destination(rev, folder):
    path = Path(os.path.expanduser(str(folder)))
    if not path.is_absolute() or not path.is_dir() or linked(path):
        raise ValueError("Escolha uma pasta que já exista para a cópia dos ajustes.")
    source_dir, _, _ = rev.decisions_snapshot()
    if ".." in path.parts or (source_dir.is_dir() and _inside(path, source_dir)):
        raise ValueError("Crie a cópia dos ajustes fora da pasta das fotos originais.")
    return path


def build_document(rev):
    return _build(rev)[0]


def _build(rev):
    """The decisions of a session as a plain dict: no absolute paths, no complete EXIF."""
    from datetime import datetime

    from . import color, export

    with rev.consistent_read():  # F34: decisions, scope and counter of the same instant
        source_dir, groups, rows = rev.decisions_snapshot()
        scope = rev.source_scope()
        changes = rev.saved_info()["mudancas"]
        clock = rev.camera_clock()  # RELOGIO
    # photos that shared one file and then got their own may be missing from the recorded list
    listed = set(scope["membros"])
    scope["membros"] += [p for p in dict.fromkeys(r["rel_path"] for r in rows) if p not in listed]
    order = {g["id"]: g["position"] for g in groups}
    rows.sort(key=lambda r: (order.get(r["group_id"], 10**9), r["position"], r["rel_path"]))
    index_of = {r["id"]: i for i, r in enumerate(rows)}
    group_index = {g["id"]: i for i, g in enumerate(groups)}
    photos = []
    for r in rows:
        photos.append(
            {
                "rel_path": r["rel_path"],
                "sha256": r["sha256"],
                "tipo": r["kind"],
                "camera": r["camera"],
                "captura": r["capture"],
                "iso": r["iso"],
                "grupo": group_index.get(r["group_id"]),
                "controles": json.loads(r["controls_json"]),
                "revisao": r["revision_number"],
                "excecao": bool(r["is_exception"]),
                "motivo_excecao": r["exception_reason"],
                # F26: there is no approval any more; only "left out of the export" travels
                "aprovacao": "review" if r["approval_status"] == "review" else None,
                "avisos_dispensados": list(r.get("dismissed", ())),  # F24: "Está bom assim"
                "modelo": None
                if r["preset_id"] is None
                else {
                    "id": r["preset_id"],
                    "revisao": r["preset_revision"],
                    "intensidade": r["intensity"],
                },
            }
        )
    document = {
        "escopo": scope,
        "esquema": SCHEMA_NAME,
        "versao": _document_version(photos),
        "criado_em": datetime.now().astimezone().isoformat(timespec="seconds"),
        "motor": {
            "nome": "fotolote-export",
            "versao": export.ENGINE_VERSION,
            "versao_nef": color.NEF_VERSION,
        },
        "ensaio": {"nome": source_dir.name},
        "fotos": photos,
        "grupos": [
            {"rotulo": g["camera_label"], "referencia": index_of.get(g["reference_source_id"])}
            for g in groups
        ],
    }
    if clock:  # RELOGIO: optional, older programs ignore it
        document["relogios"] = clock
    return document, changes


def _document_version(photos):
    """The oldest version that can hold what these photos have."""
    from . import tone

    keys = {key for photo in photos for key in photo["controles"]}
    if keys & set(tone.OPTIONAL):
        return COLOR_SCHEMA_VERSION
    return DETAIL_SCHEMA_VERSION if "detail" in keys else SCHEMA_VERSION


def export_archive(rev, folder):
    """Write the decisions of `rev` as a JSON file in `folder`; the photos are not copied."""
    return create_copy(rev, folder)[0]


def create_copy(rev, folder):
    """(verified file, change counter of the decisions written in it)."""
    from datetime import datetime

    destination = _check_destination(rev, folder)
    document, changes = _build(rev)
    stem = "fotolote-ajustes-{}-{}".format(
        _safe_name(document["ensaio"]["nome"]), datetime.now().strftime("%Y%m%d-%H%M%S")
    )
    data = json.dumps(document, ensure_ascii=False, indent=1, allow_nan=False).encode("utf-8")
    target = _write_new(destination, stem, data, _verify_written)
    applog.log_event("decisoes_guardadas", fotos=len(document["fotos"]))
    return target, changes


def _number(value, low, high, label):
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(label)  # noqa: TRY004 - one error type for every invalid archive
    if not low <= value <= high:
        raise ValueError(label)
    return value


# DETALHE-BEGIN
def _strict_detail(raw):
    """The stored block as written by the program: only manual families, all in range."""
    from . import tone

    if type(raw) is not dict or raw.get("v") != 1 or type(raw.get("v")) is not int:
        raise ValueError(NOT_AN_ARCHIVE_TEXT)
    families = {key: value for key, value in raw.items() if key != "v"}
    if not families or set(families) - set(tone.DETAIL_DEFAULTS):
        raise ValueError(NOT_AN_ARCHIVE_TEXT)
    for family, params in families.items():
        if type(params) is not dict or set(params) - set(tone.DETAIL_DEFAULTS[family]):
            raise ValueError(NOT_AN_ARCHIVE_TEXT)
        for key, value in params.items():
            _number(value, *tone.DETAIL_LIMITS[key], NOT_AN_ARCHIVE_TEXT)


# DETALHE-END


def _strict_controls(raw):
    from . import tone

    if type(raw) is not dict or set(raw) - CONTROL_KEYS:
        raise ValueError(NOT_AN_ARCHIVE_TEXT)
    limits = {
        "exposure_ev": (-tone.MANUAL_EV_LIMIT, tone.MANUAL_EV_LIMIT),
        "shadows": (-1.0, 1.0),
        "highlights": (-1.0, 1.0),
        "whites": (-1.0, 1.0),
        "blacks": (-1.0, 1.0),
        "temperature": (-1.0, 1.0),
        **dict.fromkeys(tone.OPTIONAL, (-1.0, 1.0)),
        "denoise": (0.0, tone.DENOISE_MAX),
        "sharpen": (0.0, 1.0),
    }
    for key, (low, high) in limits.items():
        if key in raw:
            _number(raw[key], low, high, NOT_AN_ARCHIVE_TEXT)
    if "detail" in raw:
        _strict_detail(raw["detail"])
    if "bw" in raw and type(raw["bw"]) is not bool:
        raise ValueError(NOT_AN_ARCHIVE_TEXT)
    wb = raw.get("wb")
    if wb is not None:
        if type(wb) is not dict or not isinstance(wb.get("gains", [1, 1, 1]), list):
            raise ValueError(NOT_AN_ARCHIVE_TEXT)
        gains = wb.get("gains", [1, 1, 1])
        if len(gains) != 3:
            raise ValueError(NOT_AN_ARCHIVE_TEXT)
        for gain in gains:
            _number(gain, 0.25, 4.0, NOT_AN_ARCHIVE_TEXT)
        if "mode" in wb:
            if not isinstance(wb["mode"], str):
                raise ValueError(NOT_AN_ARCHIVE_TEXT)
            raw = {**raw, "wb": {**wb, "mode": _clean_text(wb["mode"])}}
    return tone.normalize_controls(raw)


def _versioned_controls(raw, version):
    from . import tone

    if version < COLOR_SCHEMA_VERSION and type(raw) is dict and set(raw) & set(tone.OPTIONAL):
        raise ValueError(NOT_AN_ARCHIVE_TEXT)  # F56: older versions never carried them
    if version < DETAIL_SCHEMA_VERSION and type(raw) is dict and "detail" in raw:
        raise ValueError(NOT_AN_ARCHIVE_TEXT)  # DETALHE: older versions never carried it
    return _strict_controls(raw)


def _clean_text(value):
    """Text from the file without control characters or broken (surrogate) ones."""
    return "".join(c for c in value if unicodedata.category(c) not in ("Cc", "Cs"))


def _safe_rel(value):
    if not isinstance(value, str) or not value or len(value) > 1024:
        raise ValueError(NOT_AN_ARCHIVE_TEXT)
    if (
        any(ord(c) < 32 or unicodedata.category(c) == "Cs" for c in value)
        or value.startswith(("/", "\\"))
        or ":" in value[:2]
    ):
        raise ValueError(NOT_AN_ARCHIVE_TEXT)
    parts = value.replace("\\", "/").split("/")
    if any(p in {"", ".", ".."} for p in parts):
        raise ValueError(NOT_AN_ARCHIVE_TEXT)
    return value


def _text(value, limit, *, optional=False):
    if value is None and optional:
        return None
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(NOT_AN_ARCHIVE_TEXT)
    return _clean_text(value)


# RELOGIO-BEGIN
def _strict_clock(raw):
    if type(raw) is not dict or len(raw) > MAX_CAMERAS:
        raise ValueError(NOT_AN_ARCHIVE_TEXT)
    for camera, seconds in raw.items():
        if len(camera) > 200 or type(seconds) is not int or abs(seconds) > MAX_CLOCK_SECONDS:
            raise ValueError(NOT_AN_ARCHIVE_TEXT)
    return {_clean_text(camera): seconds for camera, seconds in raw.items()}


# RELOGIO-END


def validate_document(document):
    """Strictly check a decoded archive; unknown extra fields are ignored, never trusted."""
    if type(document) is not dict or document.get("esquema") != SCHEMA_NAME:
        raise ValueError(NOT_AN_ARCHIVE_TEXT)
    version = document.get("versao")
    if type(version) is not int:
        raise ValueError(NOT_AN_ARCHIVE_TEXT)
    if version not in (1, SCHEMA_VERSION, DETAIL_SCHEMA_VERSION, COLOR_SCHEMA_VERSION):
        raise ValueError(OTHER_VERSION_TEXT)
    motor = document.get("motor")
    if type(motor) is not dict:
        raise ValueError(NOT_AN_ARCHIVE_TEXT)
    engine = _text(motor.get("versao"), 64)
    nef_engine = _text(motor.get("versao_nef"), 64, optional=True)  # absent before F48
    raw_photos, raw_groups = document.get("fotos"), document.get("grupos")
    if type(raw_photos) is not list or type(raw_groups) is not list:
        raise ValueError(NOT_AN_ARCHIVE_TEXT)
    if len(raw_photos) > MAX_PHOTOS or len(raw_groups) > MAX_GROUPS:
        raise ValueError(TOO_BIG_TEXT)
    photos = []
    for raw in raw_photos:
        if type(raw) is not dict:
            raise ValueError(NOT_AN_ARCHIVE_TEXT)
        checksum = raw.get("sha256")
        if not isinstance(checksum, str) or len(checksum) != 64 or set(checksum) - HEX64:
            raise ValueError(NOT_AN_ARCHIVE_TEXT)
        if raw.get("tipo") not in {"jpeg", "nef"}:
            raise ValueError(NOT_AN_ARCHIVE_TEXT)
        group = raw.get("grupo")
        if group is not None and (type(group) is not int or not 0 <= group < len(raw_groups)):
            raise ValueError(NOT_AN_ARCHIVE_TEXT)
        revision = raw.get("revisao")
        if type(revision) is not int or not 1 <= revision <= 1_000_000:
            raise ValueError(NOT_AN_ARCHIVE_TEXT)
        if type(raw.get("excecao")) is not bool:
            raise ValueError(NOT_AN_ARCHIVE_TEXT)
        approval = raw.get("aprovacao")
        if approval not in {None, "approved", "review"}:
            raise ValueError(NOT_AN_ARCHIVE_TEXT)
        iso = raw.get("iso")
        if iso is not None:
            _number(iso, 0, 10_000_000, NOT_AN_ARCHIVE_TEXT)
        dismissed = raw.get("avisos_dispensados", [])  # absent in copies made before F24
        if (
            type(dismissed) is not list
            or len(dismissed) > MAX_DISMISSED
            or any(type(name) is not str for name in dismissed)
        ):
            raise ValueError(NOT_AN_ARCHIVE_TEXT)
        photos.append(
            {
                "rel_path": _safe_rel(raw.get("rel_path")),
                "sha256": checksum,
                "tipo": raw["tipo"],
                "grupo": group,
                "controles": _versioned_controls(raw.get("controles"), version),
                "revisao": revision,
                "excecao": raw["excecao"],
                "motivo": _text(raw.get("motivo_excecao"), 200, optional=True),
                "aprovacao": approval,
                # only alerts this program knows and lets her dismiss; the rest is ignored
                "dispensados": [name for name in DISMISSABLE if name in dismissed],
            }
        )
    groups = []
    for raw in raw_groups:
        if type(raw) is not dict:
            raise ValueError(NOT_AN_ARCHIVE_TEXT)
        reference = raw.get("referencia")
        if reference is not None and (
            type(reference) is not int or not 0 <= reference < len(photos)
        ):
            raise ValueError(NOT_AN_ARCHIVE_TEXT)
        groups.append({"rotulo": _text(raw.get("rotulo"), 200), "referencia": reference})
    # F32-BEGIN: legacy archives freeze only recorded sources.
    if version == 1:
        scope = {"modo": "pasta", "membros": [p["rel_path"] for p in photos]}
    else:
        scope = document.get("escopo")
        if (
            not isinstance(scope, dict)
            or scope.get("modo") not in ("pasta", "arquivos")
            or not isinstance(scope.get("membros"), list)
        ):
            raise ValueError(NOT_AN_ARCHIVE_TEXT)
        names = [_safe_rel(name) for name in scope["membros"]]
        if len(names) != len(set(names)) or any(p["rel_path"] not in names for p in photos):
            raise ValueError(NOT_AN_ARCHIVE_TEXT)
        scope = {"modo": scope["modo"], "membros": names}
    return {
        "motor": engine,
        "motor_nef": nef_engine,
        "fotos": photos,
        "grupos": groups,
        "escopo": scope,
        "relogios": _strict_clock(document.get("relogios", {})),  # RELOGIO
        "nome": _shown_name(document.get("ensaio")),
        "criado_em": _shown_date(document.get("criado_em")),
    }
    # F32-END


# F34-BEGIN: what she is told before restoring
def _shown_name(raw):
    """The folder name written in the copy, never a path; None when there is none."""
    name = raw.get("nome") if isinstance(raw, dict) else None
    if not isinstance(name, str):
        return None
    name = _clean_text(name.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1])
    return name[:200] or None


def _shown_date(raw):
    from datetime import datetime

    try:
        return datetime.fromisoformat(raw).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return None


def engine_warning(document):
    from . import color, export

    same = document["motor"] == export.ENGINE_VERSION and (
        document["motor_nef"] == color.NEF_VERSION
        or all(photo["tipo"] != "nef" for photo in document["fotos"])
    )
    return None if same else ENGINE_WARNING


def scope_warning(document):
    """None unless the session was made of chosen photos, not of the whole folder."""
    if document["escopo"]["modo"] != "arquivos":
        return None
    count = len(document["escopo"]["membros"])
    chosen = _plural(count, "a foto escolhida", f"as {count_text(count)} fotos escolhidas")
    return f"Esta cópia vale só para {chosen}, não para a pasta inteira."


def inspect_archive(path):
    """Read and validate a copy; creates nothing."""
    document = read_document(path)
    return {
        "nome": document["nome"],
        "criado_em": document["criado_em"],
        "fotos": len(document["fotos"]),
        "aviso_motor": engine_warning(document),
        "aviso_escopo": scope_warning(document),
    }


# F34-END


def read_document(path):
    """Read and validate an archive file; refuses anything over 32 MiB before reading it."""
    file = Path(os.path.expanduser(str(path)))
    try:
        if not file.is_absolute() or not file.is_file():
            raise ValueError(NOT_AN_ARCHIVE_TEXT)
        if file.stat().st_size > MAX_ARCHIVE_BYTES:
            raise ValueError(TOO_BIG_TEXT)
        with file.open("rb") as stream:
            raw = stream.read(MAX_ARCHIVE_BYTES + 1)
    except OSError:
        raise ValueError(NOT_AN_ARCHIVE_TEXT) from None
    if len(raw) > MAX_ARCHIVE_BYTES:
        raise ValueError(TOO_BIG_TEXT)
    try:
        decoded = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise ValueError(NOT_AN_ARCHIVE_TEXT) from None
    try:
        return validate_document(decoded)
    except (TypeError, AttributeError, KeyError, OverflowError, RecursionError):
        raise ValueError(NOT_AN_ARCHIVE_TEXT) from None


def plan_restore(document, folder, *, on_progress=None, should_stop=None):
    """Match the archived photos to files of identical content under `folder`."""
    by_hash, by_path, _ = _scan(Path(folder), on_progress, should_stop)
    photos = document["fotos"]
    mapping = _assign(_with_a_file(photos, by_hash), by_hash, False)
    changed, lost = 0, []
    for index, photo in enumerate(photos):
        if index in mapping:
            continue
        if photo["sha256"] in by_hash:  # every identical file already has its photo
            lost.append(Path(photo["rel_path"]).name)
        elif photo["rel_path"] in by_path:
            changed += 1
    found, total, repeated = len(mapping), len(photos), len(lost)
    missing = total - found - repeated
    return {
        "encontradas": found,
        "faltando": missing,
        "alteradas": changed,
        "repetidas": repeated,
        "sem_ajustes": lost,
        "exata": total > 0 and found == total,
        "texto": _restore_text(found, missing, changed, lost, total),
        "aviso_motor": engine_warning(document),
        "mapa": mapping,
    }


def _with_a_file(photos, by_hash):
    """(index, sha256, old path) of the photos that get a file. With fewer identical files than
    photos, those she did not leave out go first, then those with their own adjustment."""

    def rank(pair):
        _, photo = pair
        return (
            photo["aprovacao"] == "review",
            not (photo["excecao"] or photo["revisao"] > 1),
            photo["rel_path"] not in by_hash.get(photo["sha256"], ()),
        )

    free = {checksum: len(paths) for checksum, paths in by_hash.items()}
    chosen = []
    for index, photo in sorted(enumerate(photos), key=rank):
        checksum = photo["sha256"]
        if free.get(checksum, 1):
            chosen.append((index, checksum, photo["rel_path"]))
            if checksum in free:
                free[checksum] -= 1
    return chosen


def _restore_text(found, missing, changed, lost, total):
    if not lost:
        return relink_text(found, missing, changed, total)
    parts = [f"Esta pasta tem arquivo para {count_text(found)} de {count_text(total)} fotos."]
    if missing:
        parts.append(
            f"{count_text(missing)} "
            + _plural(missing, "foto não está aqui.", "fotos não estão aqui.")
        )
    if changed:
        parts.append(_changed_text(changed))
    names = ", ".join(lost[:LOST_SHOWN])
    if len(lost) > LOST_SHOWN:
        names += f" e mais {count_text(len(lost) - LOST_SHOWN)}"
    what = _plural(
        len(lost),
        "1 foto é igual a outra e ficou sem os ajustes",
        f"{count_text(len(lost))} fotos são iguais a outras e ficaram sem os ajustes",
    )
    parts.append(f"{what}: {names}.")
    return " ".join(parts)


def apply_restore(rev, document, plan, new_paths):
    """Overlay the stored decisions on a session created from the folder (see RestoreManager)."""
    _, _, rows = rev.decisions_snapshot()
    by_path = {r["rel_path"]: r for r in rows}
    photos, members = {}, {}
    index_to_id = {}
    for index, rel in sorted(new_paths.items()):  # the order of the copy is the order kept
        row = by_path.get(rel)
        photo = document["fotos"][index]
        if row is None or row["sha256"] != photo["sha256"]:
            continue
        source_id = row["id"]
        index_to_id[index] = source_id
        photos[source_id] = {
            "controls": photo["controles"],
            "revision": photo["revisao"],
            "exception": photo["excecao"],
            "reason": photo["motivo"],
            "approval": photo["aprovacao"],
            "dismissed": photo.get("dispensados", []),
        }
        members.setdefault(photo["grupo"], []).append(source_id)
    groups = []
    for number, raw in enumerate(document["grupos"]):
        ids = members.get(number, [])
        if not ids:
            continue
        reference = index_to_id.get(raw["referencia"])
        groups.append(
            {
                "label": raw["rotulo"],
                "reference": reference if reference in ids else ids[0],
                "members": ids,
            }
        )
    orphans = members.get(None, [])
    if orphans:
        groups.append({"label": "Fotos sem grupo", "reference": orphans[0], "members": orphans})
    pending = {
        new_paths.get(i, p["rel_path"]): p["sha256"] for i, p in enumerate(document["fotos"])
    }
    rev.restore_overlay(
        {"groups": groups, "photos": photos, "clock": document["relogios"]},
        approvals=plan["aviso_motor"] is None,
        pending=pending,
        complete=True,  # F34: it enters the list in the same transaction as the decisions
    )
    return len(new_paths) - len(photos)


PREPARING_TEXT = "Preparando as fotos para o ensaio restaurado."
COMMITTING_TEXT = "A restauração dos ajustes já está terminando. Aguarde um instante."


class RestoreManager:
    """Reads an archive and creates a new session with the decisions, in the background.

    `create_session` must create it incomplete (hidden); `publish` receives it only once the
    decisions are in, and never makes it the open one.
    """

    def __init__(self, create_session, cache_dir=None, publish=None):
        self._create = create_session
        self._publish = publish
        self._lock = threading.RLock()
        self._run = None
        self._cache_dir = None if cache_dir is None else Path(cache_dir)

    def _empty(self):
        return {
            "estado": "nenhuma",
            "conferidas": 0,
            "total": 0,
            "texto": "",
            "resultado": None,
            "sessao": None,
        }

    def status(self, _rev=None):
        with self._lock:
            run = self._run
            if run is None:
                return self._empty()
            return {
                "estado": run.state,
                "conferidas": run.done,
                "total": run.total,
                "texto": run.text,
                "resultado": None if run.result is None else _public(run.result),
                "sessao": run.session,
            }

    def start(self, archive_path, folder):
        try:
            document = read_document(archive_path)
            target = Path(os.path.expanduser(str(folder)))
            if not target.is_absolute() or not target.is_dir() or linked(target):
                raise ValueError(NOT_FOUND_TEXT)
            target = target.resolve(strict=True)
            if self._cache_dir is not None:
                validate_outside_source(self._cache_dir, target)
        except ValueError as refused:
            raise RelinkRefused(str(refused)) from None
        with self._lock:
            if self._run is not None and self._run.state == "conferindo":
                raise RelinkRefused(RUNNING_TEXT)
            run = _Check(target, len(document["fotos"]))
            run.session = None
            run.thread = threading.Thread(
                target=self._work, args=(run, document), name="fotolote-restore"
            )
            self._run = run
            run.thread.start()
        return self.status()

    def _preparing(self, run, total):
        """Progress of the creation: half reading, half editing; never goes back."""
        parts = {"lendo": 0.0, "editando": 0.0}

        def report(stage, done, count, _name=None):
            if stage in parts and count:
                parts[stage] = done / count
                with self._lock:
                    if not run.stop.is_set():
                        run.done = max(run.done, int(total * sum(parts.values()) / 2))

        return report

    def _work(self, run, document):
        def update(done, total):
            with self._lock:
                run.done, run.total = done, total

        rev = None
        try:
            plan = plan_restore(
                document, run.folder, on_progress=update, should_stop=run.stop.is_set
            )
            if plan["encontradas"] < 1:
                with self._lock:
                    if not run.stop.is_set():
                        run.state, run.text, run.result = "falhou", NONE_FOUND_TEXT, None
                return
            renamed = {}  # old path -> files; photos that shared one may get one each
            for i, name in plan["mapa"].items():
                renamed.setdefault(document["fotos"][i]["rel_path"], []).append(name)
            # an identical photo without a file leaves its name to the one that took the file
            taken = set(plan["mapa"].values())
            lost = {
                p["rel_path"]
                for i, p in enumerate(document["fotos"])
                if i not in plan["mapa"]
                and p["rel_path"] in taken
                and p["sha256"] in {document["fotos"][j]["sha256"] for j in plan["mapa"]}
            }
            frozen = [
                new
                for name in document["escopo"]["membros"]
                for new in renamed.get(name, [] if name in lost else [name])
            ]
            with self._lock:
                if run.stop.is_set():
                    return
                if len(frozen) != len(set(frozen)):
                    run.state = "falhou"
                    run.text = (
                        "Duas fotos ficaram com o mesmo caminho nesta pasta. "
                        "Confira os nomes e tente novamente. Nenhuma sessão foi criada."
                    )
                    return
                run.text, run.done, run.total = PREPARING_TEXT, 0, len(frozen)
            rev = self._create(  # the long part: hidden, so it can be cancelled
                run.folder,
                members=frozen,
                mode=document["escopo"]["modo"],
                incomplete=True,
                progress=self._preparing(run, len(frozen)),
                cancel=run.stop,
            )
            with self._lock:
                opening.stop_if(run.stop)
                run.committing = True  # from here the decisions are being written
                run.text = COMMITTING_TEXT
            changed = apply_restore(rev, document, plan, plan["mapa"])
            if changed:
                plan["encontradas"] -= changed
                plan["faltando"] += changed
                plan["alteradas"] += changed
                plan["exata"] = False
                plan["texto"] = _restore_text(
                    plan["encontradas"],
                    plan["faltando"],
                    plan["alteradas"],
                    plan["sem_ajustes"],
                    len(document["fotos"]),
                )
            session_id = rev.session_id
            if self._publish is not None:
                self._publish(rev)
        except (Cancelled, opening.OpenCancelled):
            if rev is not None:  # hidden: closing is all that is left to do
                rev.close()
            return
        except Exception as exc:  # noqa: BLE001 - never expose paths or tracebacks
            with self._lock:
                if not run.stop.is_set() or getattr(run, "committing", False):
                    run.state, run.text = "falhou", FAILED_TEXT
            applog.log_event("restauracao_falhou", erro=type(exc).__name__)
            if rev is not None:  # F34: it stays incomplete: in no list, never the open one
                rev.close()
            return
        with self._lock:
            run.result, run.session = plan, session_id
            run.state, run.text = "aplicada", plan["texto"]
            run.done = run.total
        applog.log_event(
            "decisoes_restauradas", encontradas=plan["encontradas"], faltando=plan["faltando"]
        )

    def cancel(self, _rev=None):
        with self._lock:
            run = self._run
            if (
                run is not None
                and run.state == "conferindo"
                and not getattr(run, "committing", False)
            ):
                run.stop.set()
                run.state, run.text, run.result = "cancelada", CANCELLED_TEXT, None
        return self.status()

    def shutdown(self, timeout=5.0):
        with self._lock:
            run = self._run
            if run is not None and not getattr(run, "committing", False):
                run.stop.set()
        if run is not None and run.thread is not None:
            run.thread.join(timeout)
