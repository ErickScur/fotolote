"""F39 resumable local batch QA over F38 private references."""

# F39-BEGIN
import hashlib
import json
import math
import os
import re
import signal
import statistics
import sys
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from pathlib import Path

from photoqa.adapter import PENDING_REASONS, PendingPair, adapter_signature, compare_adapted
from photoqa.core import MAX_PIXELS, QAError, positive_integer, validate_limit
from photoqa.reference_intake import PARTITIONS, ReferenceStore, neutral

BATCH_SCHEMA_VERSION = 1
TOOL_VERSION = "0.1.3"
BATCH_ID_RE = re.compile(r"^[bl][0-9]{3,12}$")
SHA256_RE = re.compile(r"^[a-f0-9]{64}$")
SAFE_VERSION_RE = re.compile(r"^[0-9A-Za-z._;-]{1,96}$")
BEFORE_SOURCES = ("auto", "jpeg", "nef")
PAIR_STATUSES = frozenset({"not_processed", "ok", "out_of_limits", "pending", "error"})
ERROR_REASONS = frozenset({"erro_execucao", "erro_integridade"})
COLOR_SOURCES = frozenset({"embedded_icc", "exif_declared_srgb", "rawpy_srgb"})
ORIENTATION_MODES = frozenset({"none", "exif_transposed", "libraw"})
_REGISTRY_LOCK = threading.Lock()
MAX_WORKERS = 8
MIN_MEMORY_BUDGET_MB = 64
MAX_MEMORY_BUDGET_MB = 16384
DEFAULT_MEMORY_BUDGET_MB = 1024
NON_AESTHETIC_NOTICE = (
    "Métricas técnicas em sRGB 8 bits; não representam avaliação estética, "
    "estilo, preferência ou aceite visual."
)


def validate_batch_id(value):
    if not isinstance(value, str) or not BATCH_ID_RE.fullmatch(value):
        raise QAError("Identificador neutro de lote inválido.")
    return value


def validate_options(
    *,
    max_pixels=MAX_PIXELS,
    max_mae=None,
    max_rmse=None,
    max_error=None,
    before_source="auto",
    workers=1,
    memory_budget_mb=DEFAULT_MEMORY_BUDGET_MB,
):
    positive_integer(max_pixels, MAX_PIXELS)
    for value in (max_mae, max_rmse, max_error):
        if isinstance(value, bool):
            raise QAError("Limite deve ser finito entre 0 e 255.")
        validate_limit(value)
    if before_source not in BEFORE_SOURCES:
        raise QAError("Preferência de fonte anterior inválida.")
    positive_integer(workers, MAX_WORKERS)
    if (
        not isinstance(memory_budget_mb, int)
        or isinstance(memory_budget_mb, bool)
        or not MIN_MEMORY_BUDGET_MB <= memory_budget_mb <= MAX_MEMORY_BUDGET_MB
    ):
        raise QAError(
            f"Orçamento de memória deve estar entre {MIN_MEMORY_BUDGET_MB} "
            f"e {MAX_MEMORY_BUDGET_MB} MiB."
        )
    return {
        "max_pixels": max_pixels,
        "max_mae": max_mae,
        "max_rmse": max_rmse,
        "max_error": max_error,
        "before_source": before_source,
        "workers": workers,
        "memory_budget_mb": memory_budget_mb,
    }


def _registry_path(repository):
    repo = Path(repository).resolve()
    local_dir = repo / "local"
    qa_dir = local_dir / "photoqa"
    for candidate in (local_dir, qa_dir):
        if os.path.lexists(candidate) and candidate.is_symlink():
            raise QAError("Registro local simbólico recusado.")
    if os.name == "posix" and qa_dir.exists() and (qa_dir.stat().st_mode & 0o077):
        raise QAError("Diretório de registro local exige acesso privado.")
    return qa_dir / "batches.json"


@contextmanager
def _registry_mutex(qa_dir):
    qa_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "posix" and (qa_dir.stat().st_mode & 0o077):
        raise QAError("Diretório de registro local exige acesso privado.")
    lock_path = qa_dir / "batches.lock"
    if os.path.lexists(lock_path) and lock_path.is_symlink():
        raise QAError("Trava do registro local simbólica recusada.")
    with _REGISTRY_LOCK:
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if os.name == "nt":
                import msvcrt

                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield
            finally:
                if os.name == "nt":
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _read_registry(repository):
    path = _registry_path(repository)
    if not os.path.lexists(path):
        return {"version": 1, "batches": {}}
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise QAError("Registro local inválido.")
    if os.name == "posix" and (path.stat().st_mode & 0o077):
        raise QAError("Registro local exige acesso privado.")
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise QAError("Registro local inválido.") from None
    if (
        not isinstance(data, dict)
        or set(data) != {"version", "batches"}
        or type(data["version"]) is not int
        or data["version"] != 1
        or not isinstance(data["batches"], dict)
    ):
        raise QAError("Registro local inválido.")
    for bid, dest_val in data["batches"].items():
        if (
            not isinstance(bid, str)
            or not BATCH_ID_RE.fullmatch(bid)
            or not isinstance(dest_val, str)
            or not dest_val
            or "\x00" in dest_val
        ):
            raise QAError("Registro local inválido.")
    return data


def _check_registry_collision(repository, batch_id, destination_root):
    validate_batch_id(batch_id)
    dest_str = str(Path(destination_root).resolve())
    data = _read_registry(repository)
    existing = data["batches"].get(batch_id)
    if existing is not None and str(Path(existing).resolve()) != dest_str:
        raise QAError("Lote já registrado para outro destino.")


def _register_local_batch(repository, batch_id, destination_root):
    validate_batch_id(batch_id)
    path = _registry_path(repository)
    dest_str = str(Path(destination_root).resolve())
    with _registry_mutex(path.parent):
        data = _read_registry(repository)
        existing = data["batches"].get(batch_id)
        if existing is not None and str(Path(existing).resolve()) != dest_str:
            raise QAError("Lote já registrado para outro destino.")
        data["batches"][batch_id] = dest_str
        payload = json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8")
        temp = path.parent / f"batches-{uuid.uuid4().hex}.tmp"
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            try:
                with os.fdopen(fd, "wb", closefd=False) as stream:
                    stream.write(payload)
                    stream.flush()
                    os.fsync(stream.fileno())
            finally:
                os.close(fd)
            temp.replace(path)
        finally:
            if temp.exists():
                temp.unlink(missing_ok=True)


def resolve_store(destination=None, repository=None, *, batch_id=None):
    repo = (
        repository
        if repository is not None
        else (os.environ.get("PHOTOQA_REPOSITORY") or str(Path.cwd()))
    )
    dest = destination if destination is not None else os.environ.get("PHOTOQA_DESTINATION")
    if not dest and batch_id is not None:
        reg = _read_registry(repo)
        candidate = reg["batches"].get(batch_id)
        if isinstance(candidate, str) and candidate:
            dest = candidate
    if not dest:
        raise QAError("Destino privado não configurado.")
    return ReferenceStore(dest, repo)


@contextmanager
def batch_lock(store, batch_id):
    validate_batch_id(batch_id)
    store.files.check_root()
    lock = store.root / f"batch-{batch_id}.lock"
    if os.path.lexists(lock) and lock.is_symlink():
        raise QAError("Trava simbólica recusada.")
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise QAError("Lote ocupado; verificar interrupção antes de remover trava.") from None
    stat = os.fstat(fd)
    lock_dev, lock_ino = stat.st_dev, stat.st_ino
    os.close(fd)
    try:
        yield
    finally:
        store.files.check_root()
        if os.path.lexists(lock):
            store.files.check_owned(lock, lock_dev, lock_ino)
            lock.unlink()


def _peak_ram_bytes():
    try:
        import resource

        usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if usage <= 0:
            return None
        return int(usage if sys.platform == "darwin" else usage * 1024)
    except (ImportError, OSError, ValueError):
        return None


def _encode_state(state):
    return json.dumps(state, ensure_ascii=False, allow_nan=False, sort_keys=True).encode("utf-8")


def _build_manifest_pairs(arquivos):
    pairs = {}
    for key, row in sorted(arquivos.items()):
        pid = row["pair_id"]
        entry = pairs.setdefault(pid, {"antes": {}, "depois": None})
        if row["role"] == "antes":
            entry["antes"][row["format"]] = (key, row)
        elif row["role"] == "depois":
            entry["depois"] = (key, row)
    if not pairs:
        raise QAError("Ensaio sem pares válidos para lote.")
    for pid, entry in pairs.items():
        if not entry["antes"] or entry["depois"] is None:
            raise QAError("Par incompleto no manifesto do ensaio.")
    return pairs


def _select_before(antes_map, before_source):
    if before_source == "jpeg":
        return antes_map.get("JPEG")
    if before_source == "nef":
        return antes_map.get("NEF")
    return antes_map.get("JPEG") or antes_map.get("NEF")


def _pair_fingerprint(before_item, after_item, adapter_sig):
    payload = {
        "adapter": adapter_sig,
        "before": (
            {
                "logical": before_item[0],
                "sha256": before_item[1]["sha256"],
                "format": before_item[1]["format"],
                "width": before_item[1]["width"],
                "height": before_item[1]["height"],
                "icc": before_item[1]["icc"],
            }
            if before_item is not None
            else None
        ),
        "after": {
            "logical": after_item[0],
            "sha256": after_item[1]["sha256"],
            "format": after_item[1]["format"],
            "width": after_item[1]["width"],
            "height": after_item[1]["height"],
            "icc": after_item[1]["icc"],
        },
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _max_declared_pixels(before_item, after_item):
    pixels = after_item[1]["width"] * after_item[1]["height"]
    if before_item is not None:
        pixels = max(pixels, before_item[1]["width"] * before_item[1]["height"])
    return pixels


def _blank_pair(eid, pid, before_item, after_item, fingerprint):
    return {
        "pair_id": pid,
        "ensaio_id": eid,
        "status": "not_processed",
        "reason": None,
        "input_fingerprint": fingerprint,
        "before_logical": before_item[0] if before_item is not None else None,
        "after_logical": after_item[0],
        "before_sha256": before_item[1]["sha256"] if before_item is not None else None,
        "after_sha256": after_item[1]["sha256"],
        "before_format": before_item[1]["format"] if before_item is not None else None,
        "after_format": after_item[1]["format"],
        "provenance": None,
        "metrics": None,
        "duration_seconds": None,
    }


def _reconcile_pairs(
    eid, existing_pairs, manifest_pairs, options, adapter_sig, *, previous_max_pixels=None
):
    updated = {}
    invalidated = []
    limits = {
        "mae": options["max_mae"],
        "rmse": options["max_rmse"],
        "max_error": options["max_error"],
    }
    for pid, entry in sorted(manifest_pairs.items()):
        before_item = _select_before(entry["antes"], options["before_source"])
        after_item = entry["depois"]
        fingerprint = _pair_fingerprint(before_item, after_item, adapter_sig)
        previous = existing_pairs.get(pid)
        if previous is None:
            updated[pid] = _blank_pair(eid, pid, before_item, after_item, fingerprint)
            continue
        if previous["status"] == "not_processed":
            updated[pid] = _blank_pair(eid, pid, before_item, after_item, fingerprint)
            continue
        if previous["status"] == "error":
            updated[pid] = _blank_pair(eid, pid, before_item, after_item, fingerprint)
            invalidated.append(pid)
            continue
        # Previous status is concluded: ok, out_of_limits, or pending.
        still_valid = previous["input_fingerprint"] == fingerprint
        max_px = _max_declared_pixels(before_item, after_item)
        if still_valid:
            if previous["status"] == "pending" and previous["reason"] == "fonte_antes_ausente":
                pass  # Independent of max_pixels; already bound by input_fingerprint.
            elif (
                previous["status"] == "pending" and previous["reason"] == "dimensao_acima_do_limite"
            ):
                still_valid = max_px > options["max_pixels"] or (
                    previous_max_pixels is not None and options["max_pixels"] <= previous_max_pixels
                )
            else:
                still_valid = max_px <= options["max_pixels"]
        if still_valid and previous["status"] in {"ok", "out_of_limits"}:
            metric_row = previous.get("metrics") or {}
            within = all(v is None or metric_row[k] <= v for k, v in limits.items())
            expected_status = "ok" if within else "out_of_limits"
            if previous["status"] != expected_status:
                still_valid = False
            else:
                preserved = json.loads(json.dumps(previous))
                preserved["metrics"]["limits"] = dict(limits)
                preserved["metrics"]["within_limits"] = within
                updated[pid] = preserved
                continue
        if still_valid:
            updated[pid] = json.loads(json.dumps(previous))
        else:
            invalidated.append(pid)
            updated[pid] = _blank_pair(eid, pid, before_item, after_item, fingerprint)
    return updated, invalidated


def _validate_provenance_side(side):
    if not isinstance(side, dict) or set(side) != {
        "format",
        "adapter",
        "color_source",
        "orientation_applied",
        "width",
        "height",
    }:
        raise ValueError
    if side["format"] not in {"JPEG", "NEF"}:
        raise ValueError
    if not isinstance(side["adapter"], str) or not SAFE_VERSION_RE.fullmatch(side["adapter"]):
        raise ValueError
    if side["color_source"] not in COLOR_SOURCES:
        raise ValueError
    if side["orientation_applied"] not in ORIENTATION_MODES:
        raise ValueError
    for dim in ("width", "height"):
        if type(side[dim]) is not int or side[dim] <= 0:
            raise ValueError


def _validate_provenance(prov):
    if not isinstance(prov, dict) or set(prov) != {"before", "after"}:
        raise ValueError
    _validate_provenance_side(prov["before"])
    _validate_provenance_side(prov["after"])


def _validate_metrics(metric_row, status):
    if not isinstance(metric_row, dict) or set(metric_row) != {
        "mae",
        "rmse",
        "max_error",
        "psnr_db",
        "identical",
        "space",
        "limits",
        "within_limits",
    }:
        raise ValueError
    for key in ("mae", "rmse"):
        val = metric_row[key]
        if (
            not isinstance(val, (int, float))
            or isinstance(val, bool)
            or not math.isfinite(val)
            or not 0 <= val <= 255
        ):
            raise ValueError
    max_err = metric_row["max_error"]
    if type(max_err) is not int or not 0 <= max_err <= 255:
        raise ValueError
    psnr = metric_row["psnr_db"]
    if psnr is not None and (
        not isinstance(psnr, (int, float)) or isinstance(psnr, bool) or not math.isfinite(psnr)
    ):
        raise ValueError
    if type(metric_row["identical"]) is not bool:
        raise ValueError
    if metric_row["space"] != "sRGB encoded 8-bit":
        raise ValueError
    limits = metric_row["limits"]
    if not isinstance(limits, dict) or set(limits) != {"mae", "rmse", "max_error"}:
        raise ValueError
    for val in limits.values():
        if isinstance(val, bool):
            raise TypeError
        validate_limit(val)
    if type(metric_row["within_limits"]) is not bool:
        raise ValueError
    if metric_row["within_limits"] != (status == "ok"):
        raise ValueError


def _validate_last_execution(last_exec):
    expected_keys = {
        "mode",
        "run_id",
        "workers_requested",
        "workers_used",
        "decoded_pairs",
        "cache_hits",
        "total_seconds",
        "pairs_per_minute",
        "p95_seconds",
        "peak_ram_bytes",
        "state_bytes",
        "interrupted",
    }
    if not isinstance(last_exec, dict) or set(last_exec) != expected_keys:
        raise ValueError
    if last_exec["mode"] not in {"run", "resume"}:
        raise ValueError
    if not isinstance(last_exec["run_id"], str) or not re.fullmatch(
        r"[a-f0-9]{32}", last_exec["run_id"]
    ):
        raise ValueError
    positive_integer(last_exec["workers_requested"], MAX_WORKERS)
    positive_integer(last_exec["workers_used"], MAX_WORKERS)
    for int_field in ("decoded_pairs", "cache_hits", "state_bytes"):
        if type(last_exec[int_field]) is not int or last_exec[int_field] < 0:
            raise ValueError
    peak = last_exec["peak_ram_bytes"]
    if peak is not None and (type(peak) is not int or peak < 0):
        raise ValueError
    for float_field in ("total_seconds", "pairs_per_minute"):
        val = last_exec[float_field]
        if (
            not isinstance(val, (int, float))
            or isinstance(val, bool)
            or not math.isfinite(val)
            or val < 0
        ):
            raise ValueError
    p95 = last_exec["p95_seconds"]
    if p95 is not None and (
        not isinstance(p95, (int, float))
        or isinstance(p95, bool)
        or not math.isfinite(p95)
        or p95 < 0
    ):
        raise ValueError
    if type(last_exec["interrupted"]) is not bool:
        raise ValueError


def validate_batch_state(state, batch_id, owner_eid):
    """Strictly validate persisted batch state before trusting or exposing any field."""
    try:
        required_keys = {
            "version",
            "batch_id",
            "run_id",
            "tool_version",
            "adapter_version",
            "ensaio_id",
            "particao",
            "manifest_sha256",
            "options",
            "pairs",
            "last_execution",
        }
        if not isinstance(state, dict) or set(state) != required_keys:
            raise ValueError
        if type(state["version"]) is not int or state["version"] != BATCH_SCHEMA_VERSION:
            raise ValueError
        if state["batch_id"] != batch_id or state["ensaio_id"] != owner_eid:
            raise ValueError
        if state["particao"] not in PARTITIONS:
            raise ValueError
        if not isinstance(state["run_id"], str) or not re.fullmatch(
            r"[a-f0-9]{32}", state["run_id"]
        ):
            raise ValueError
        if not isinstance(state["manifest_sha256"], str) or not SHA256_RE.fullmatch(
            state["manifest_sha256"]
        ):
            raise ValueError
        if (
            not isinstance(state["tool_version"], str)
            or not SAFE_VERSION_RE.fullmatch(state["tool_version"])
            or not isinstance(state["adapter_version"], str)
            or not SAFE_VERSION_RE.fullmatch(state["adapter_version"])
        ):
            raise ValueError
        opts = state["options"]
        if not isinstance(opts, dict) or set(opts) != {
            "max_pixels",
            "max_mae",
            "max_rmse",
            "max_error",
            "before_source",
            "workers",
            "memory_budget_mb",
        }:
            raise ValueError
        validate_options(**opts)
        pairs = state["pairs"]
        if not isinstance(pairs, dict):
            raise TypeError
        pair_keys = {
            "pair_id",
            "ensaio_id",
            "status",
            "reason",
            "input_fingerprint",
            "before_logical",
            "after_logical",
            "before_sha256",
            "after_sha256",
            "before_format",
            "after_format",
            "provenance",
            "metrics",
            "duration_seconds",
        }
        for pid, row in pairs.items():
            neutral(pid)
            if not isinstance(row, dict) or set(row) != pair_keys:
                raise ValueError
            if row["pair_id"] != pid or row["ensaio_id"] != owner_eid:
                raise ValueError
            status = row["status"]
            if status not in PAIR_STATUSES:
                raise ValueError
            if not isinstance(row["input_fingerprint"], str) or not SHA256_RE.fullmatch(
                row["input_fingerprint"]
            ):
                raise ValueError
            if row["after_format"] != "JPEG":
                raise ValueError
            if row["after_logical"] != f"{owner_eid}-{pid}-depois-JPEG":
                raise ValueError
            if not isinstance(row["after_sha256"], str) or not SHA256_RE.fullmatch(
                row["after_sha256"]
            ):
                raise ValueError
            bfmt = row["before_format"]
            if bfmt is None:
                if row["before_logical"] is not None or row["before_sha256"] is not None:
                    raise ValueError
            elif bfmt in {"JPEG", "NEF"}:
                if row["before_logical"] != f"{owner_eid}-{pid}-antes-{bfmt}":
                    raise ValueError
                if not isinstance(row["before_sha256"], str) or not SHA256_RE.fullmatch(
                    row["before_sha256"]
                ):
                    raise ValueError
            else:
                raise ValueError
            if status in {"ok", "out_of_limits"}:
                if row["reason"] is not None:
                    raise ValueError
                _validate_provenance(row["provenance"])
                _validate_metrics(row["metrics"], status)
            elif status == "pending":
                if row["reason"] not in PENDING_REASONS or row["metrics"] is not None:
                    raise ValueError
                if row["provenance"] is not None:
                    _validate_provenance(row["provenance"])
            elif status == "error":
                if (
                    row["reason"] not in ERROR_REASONS
                    or row["provenance"] is not None
                    or row["metrics"] is not None
                ):
                    raise ValueError
            else:  # not_processed
                if (
                    row["reason"] is not None
                    or row["provenance"] is not None
                    or row["metrics"] is not None
                ):
                    raise ValueError
            if row["duration_seconds"] is not None and (
                not isinstance(row["duration_seconds"], (int, float))
                or isinstance(row["duration_seconds"], bool)
                or not math.isfinite(row["duration_seconds"])
                or row["duration_seconds"] < 0
            ):
                raise ValueError
        last_exec = state["last_execution"]
        if last_exec is not None:
            _validate_last_execution(last_exec)
    except (QAError, KeyError, ValueError, TypeError, AttributeError):
        raise QAError("Estado do lote inválido ou corrompido.") from None


def _load_batch_state(store, batch_id, *, cleanup_incomplete=False):
    prefix = f"batch:{batch_id}"
    loaded = store.files.load_managed_snapshot(prefix, cleanup_incomplete=cleanup_incomplete)
    if loaded is None:
        return None
    owner_eid, raw_bytes = loaded
    try:
        state = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise QAError("Estado do lote alterado ou truncado.") from None
    validate_batch_state(state, batch_id, owner_eid)
    return owner_eid, state, len(raw_bytes)


def _effective_workers(requested, memory_budget_mb, manifest_pairs):
    positive_integer(requested, MAX_WORKERS)
    max_pixels = 1
    for entry in manifest_pairs.values():
        after = entry["depois"][1]
        max_pixels = max(max_pixels, after["width"] * after["height"])
        for _, row in entry["antes"].values():
            max_pixels = max(max_pixels, row["width"] * row["height"])
    per_worker_bytes = max(16 * 1024 * 1024, max_pixels * 3 * 8)
    cap = max(1, (memory_budget_mb * 1024 * 1024) // per_worker_bytes)
    return min(requested, cap)


def _counts(pairs):
    counts = {
        "total": len(pairs),
        "ok": 0,
        "out_of_limits": 0,
        "pending": 0,
        "error": 0,
        "not_processed": 0,
    }
    for row in pairs.values():
        counts[row["status"]] += 1
    return counts


def _aggregate_metrics(pairs):
    compared = [
        row["metrics"]
        for row in pairs.values()
        if row["status"] in {"ok", "out_of_limits"} and isinstance(row.get("metrics"), dict)
    ]
    if not compared:
        return None
    summary = {"compared_pairs": len(compared)}
    for key in ("mae", "rmse", "max_error"):
        values = sorted(float(item[key]) for item in compared)
        summary[key] = {
            "min": values[0],
            "median": statistics.median(values),
            "p95": values[math.ceil(0.95 * len(values)) - 1],
            "max": values[-1],
        }
    return summary


def _public_pair(row):
    return {
        "pair_id": row["pair_id"],
        "status": row["status"],
        "reason": row["reason"],
        "before_format": row["before_format"],
        "after_format": row["after_format"],
        "provenance": row["provenance"],
        "metrics": row["metrics"],
        "duration_seconds": row["duration_seconds"],
    }


def _build_report_payload(state, *, invalidated_pairs=None, state_bytes=None):
    counts = _counts(state["pairs"])
    interrupted = bool((state.get("last_execution") or {}).get("interrupted", False))
    complete = counts["not_processed"] == 0 and counts["error"] == 0 and not interrupted
    within_limits = counts["out_of_limits"] == 0 and counts["error"] == 0
    payload = {
        "version": state["version"],
        "batch_id": state["batch_id"],
        "run_id": state["run_id"],
        "tool_version": state["tool_version"],
        "adapter_version": state["adapter_version"],
        "ensaio_id": state["ensaio_id"],
        "particao": state["particao"],
        "manifest_sha256": state["manifest_sha256"],
        "options": dict(state["options"]),
        "complete": complete,
        "within_limits": within_limits,
        "counts": counts,
        "aggregate_metrics": _aggregate_metrics(state["pairs"]),
        "pairs": {pid: _public_pair(row) for pid, row in sorted(state["pairs"].items())},
        "last_execution": state["last_execution"],
        "notice": NON_AESTHETIC_NOTICE,
    }
    if invalidated_pairs is not None:
        payload["invalidated_pairs"] = list(invalidated_pairs)
    if state_bytes is not None:
        payload["state_bytes"] = state_bytes
    return payload


def _exit_code(counts, *, interrupted=False):
    if counts["error"] > 0:
        return 2
    if counts["out_of_limits"] > 0 or interrupted:
        return 1
    return 0


def plan_batch(
    batch_id,
    *,
    destination=None,
    repository=None,
    ensaio=None,
    partition=None,
    before_source="auto",
    max_pixels=MAX_PIXELS,
    max_mae=None,
    max_rmse=None,
    max_error=None,
    workers=1,
    memory_budget_mb=DEFAULT_MEMORY_BUDGET_MB,
    register_local=False,
):
    validate_batch_id(batch_id)
    if partition is not None and partition not in PARTITIONS:
        raise QAError("Partição inválida.")
    options = validate_options(
        max_pixels=max_pixels,
        max_mae=max_mae,
        max_rmse=max_rmse,
        max_error=max_error,
        before_source=before_source,
        workers=workers,
        memory_budget_mb=memory_budget_mb,
    )
    repo = (
        repository
        if repository is not None
        else (os.environ.get("PHOTOQA_REPOSITORY") or str(Path.cwd()))
    )
    store = resolve_store(destination, repo, batch_id=batch_id)
    with batch_lock(store, batch_id):
        existing = _load_batch_state(store, batch_id, cleanup_incomplete=True)
        target_ensaio = ensaio
        if existing is not None:
            owner_eid, existing_state, _ = existing
            if target_ensaio is not None and neutral(target_ensaio) != owner_eid:
                raise QAError("Lote pertence a outro ensaio.")
            target_ensaio = owner_eid
        else:
            existing_state = None
        snapshot = store.ensaio_snapshot(
            target_ensaio, purposes=("inspecionar", "medir"), partition=partition
        )
        eid = snapshot["ensaio_id"]
        manifest_pairs = _build_manifest_pairs(snapshot["arquivos"])
        # Validate every managed object hash and ownership before planning.
        for key, row in sorted(snapshot["arquivos"].items()):
            actual_size = store.files.verify_managed(key, eid, row["sha256"])
            if actual_size != row["size"]:
                raise QAError("Tamanho do objeto gerido diverge do manifesto.")
        adapter_sig = adapter_signature()
        existing_pairs = existing_state["pairs"] if existing_state is not None else {}
        prev_max_px = existing_state["options"]["max_pixels"] if existing_state else None
        reconciled, invalidated = _reconcile_pairs(
            eid,
            existing_pairs,
            manifest_pairs,
            options,
            adapter_sig,
            previous_max_pixels=prev_max_px,
        )
        state = {
            "version": BATCH_SCHEMA_VERSION,
            "batch_id": batch_id,
            "run_id": uuid.uuid4().hex,
            "tool_version": TOOL_VERSION,
            "adapter_version": adapter_sig,
            "ensaio_id": eid,
            "particao": snapshot["particao"],
            "manifest_sha256": snapshot["manifest_sha256"],
            "options": options,
            "pairs": reconciled,
            "last_execution": existing_state["last_execution"] if existing_state else None,
        }
        validate_batch_state(state, batch_id, eid)
        if register_local:
            _check_registry_collision(repo, batch_id, store.root)
        saved = store.files.save_managed_snapshot(f"batch:{batch_id}", eid, _encode_state(state))
        if register_local:
            _register_local_batch(repo, batch_id, store.root)
        data = _build_report_payload(
            state, invalidated_pairs=invalidated, state_bytes=saved["bytes"]
        )
        data["workers_cap"] = _effective_workers(
            options["workers"], options["memory_budget_mb"], manifest_pairs
        )
        return 0, data


def _process_pair_worker(store, pair_row, before_entry, after_entry, options):
    started = time.perf_counter()
    result = dict(pair_row)
    if pair_row["before_logical"] is None:
        result["status"] = "pending"
        result["reason"] = "fonte_antes_ausente"
        result["provenance"] = None
        result["metrics"] = None
        result["duration_seconds"] = time.perf_counter() - started
        return result
    if before_entry is None or after_entry is None:
        result["status"] = "error"
        result["reason"] = "erro_integridade"
        result["provenance"] = None
        result["metrics"] = None
        result["duration_seconds"] = time.perf_counter() - started
        return result
    try:
        before_blob = store.files.read_resolved(before_entry, pair_row["before_sha256"])
        after_blob = store.files.read_resolved(after_entry, pair_row["after_sha256"])
        provenance, metric_row = compare_adapted(
            before_blob,
            pair_row["before_format"],
            after_blob,
            pair_row["after_format"],
            max_pixels=options["max_pixels"],
            max_mae=options["max_mae"],
            max_rmse=options["max_rmse"],
            max_error=options["max_error"],
        )
        result["status"] = "ok" if metric_row["within_limits"] else "out_of_limits"
        result["reason"] = None
        result["provenance"] = provenance
        result["metrics"] = metric_row
    except PendingPair as pending:
        result["status"] = "pending"
        result["reason"] = pending.reason
        result["provenance"] = pending.provenance
        result["metrics"] = None
    except QAError:
        result["status"] = "error"
        result["reason"] = "erro_execucao"
        result["provenance"] = None
        result["metrics"] = None
    result["duration_seconds"] = time.perf_counter() - started
    return result


def _resolve_pair_entries(store, eid, pair_row):
    if pair_row["before_logical"] is None:
        return None, None
    try:
        before_entry = store.files.resolve_managed(
            pair_row["before_logical"], eid, pair_row["before_sha256"]
        )
        after_entry = store.files.resolve_managed(
            pair_row["after_logical"], eid, pair_row["after_sha256"]
        )
        return before_entry, after_entry
    except QAError:
        return None, None


def _verify_cached_pair(store, eid, pair_row):
    if pair_row["before_logical"] is not None:
        store.files.verify_managed(pair_row["before_logical"], eid, pair_row["before_sha256"])
    store.files.verify_managed(pair_row["after_logical"], eid, pair_row["after_sha256"])


def execute_batch(
    batch_id,
    *,
    mode="run",
    destination=None,
    repository=None,
    partition=None,
    workers=None,
    memory_budget_mb=None,
    max_pairs=None,
):
    validate_batch_id(batch_id)
    if partition is not None and partition not in PARTITIONS:
        raise QAError("Partição inválida.")
    if max_pairs is not None:
        positive_integer(max_pairs, 100_000)
    store = resolve_store(destination, repository, batch_id=batch_id)
    with batch_lock(store, batch_id):
        loaded = _load_batch_state(store, batch_id, cleanup_incomplete=True)
        if loaded is None:
            raise QAError("Plano do lote ausente; execute photoqa batch plan antes.")
        owner_eid, state, _ = loaded
        snapshot = store.ensaio_snapshot(
            owner_eid, purposes=("inspecionar", "medir"), partition=partition
        )
        if state["particao"] != snapshot["particao"]:
            raise QAError("Estado do lote diverge da partição do ensaio.")
        eid = snapshot["ensaio_id"]
        options = dict(state["options"])
        prev_max_px = options["max_pixels"]
        if workers is not None:
            options["workers"] = positive_integer(workers, MAX_WORKERS)
        if memory_budget_mb is not None:
            options["memory_budget_mb"] = memory_budget_mb
        options = validate_options(**options)
        manifest_pairs = _build_manifest_pairs(snapshot["arquivos"])
        adapter_sig = adapter_signature()
        reconciled, _ = _reconcile_pairs(
            eid,
            state["pairs"],
            manifest_pairs,
            options,
            adapter_sig,
            previous_max_pixels=prev_max_px,
        )
        run_id = uuid.uuid4().hex
        state["run_id"] = run_id
        state["tool_version"] = TOOL_VERSION
        state["adapter_version"] = adapter_sig
        state["manifest_sha256"] = snapshot["manifest_sha256"]
        state["options"] = options
        state["pairs"] = reconciled

        workers_used = _effective_workers(
            options["workers"], options["memory_budget_mb"], manifest_pairs
        )
        started = time.perf_counter()
        cache_hits = 0
        to_process = []
        dirty = False
        for pid, row in sorted(state["pairs"].items()):
            if row["status"] in {"ok", "out_of_limits", "pending"}:
                try:
                    _verify_cached_pair(store, eid, row)
                    cache_hits += 1
                except QAError:
                    corrupted = dict(row)
                    corrupted["status"] = "error"
                    corrupted["reason"] = "erro_integridade"
                    corrupted["provenance"] = None
                    corrupted["metrics"] = None
                    state["pairs"][pid] = corrupted
                    dirty = True
            else:
                to_process.append(pid)

        if dirty:
            store.files.save_managed_snapshot(f"batch:{batch_id}", eid, _encode_state(state))

        if max_pairs is not None:
            to_process = to_process[:max_pairs]

        cancel_event = threading.Event()
        previous_handlers = {}
        is_main = threading.current_thread() is threading.main_thread()

        def _handle_signal(signum, frame):
            cancel_event.set()

        if is_main:
            for sig_name in ("SIGINT", "SIGTERM"):
                sig = getattr(signal, sig_name, None)
                if sig is not None:
                    previous_handlers[sig] = signal.getsignal(sig)
                    signal.signal(sig, _handle_signal)

        decoded_durations = []
        interrupted = False
        prefix = f"batch:{batch_id}"
        try:
            queue = iter(to_process)
            in_flight = {}
            with ThreadPoolExecutor(max_workers=workers_used) as pool:
                while len(in_flight) < workers_used and not cancel_event.is_set():
                    pid = next(queue, None)
                    if pid is None:
                        break
                    pair_row = state["pairs"][pid]
                    before_entry, after_entry = _resolve_pair_entries(store, eid, pair_row)
                    fut = pool.submit(
                        _process_pair_worker, store, pair_row, before_entry, after_entry, options
                    )
                    in_flight[fut] = pid

                while in_flight:
                    done, _ = wait(in_flight.keys(), return_when=FIRST_COMPLETED)
                    for fut in done:
                        pid = in_flight.pop(fut)
                        pair_result = fut.result()
                        if store.files.is_revoked(eid):
                            raise QAError("Finalidade bloqueada.")
                        store.files.check_root()
                        state["pairs"][pid] = pair_result
                        if pair_result["duration_seconds"] is not None:
                            decoded_durations.append(pair_result["duration_seconds"])
                        # Single writer persists atomically after every confirmed pair.
                        store.files.save_managed_snapshot(prefix, eid, _encode_state(state))
                    while len(in_flight) < workers_used and not cancel_event.is_set():
                        pid = next(queue, None)
                        if pid is None:
                            break
                        pair_row = state["pairs"][pid]
                        before_entry, after_entry = _resolve_pair_entries(store, eid, pair_row)
                        fut = pool.submit(
                            _process_pair_worker,
                            store,
                            pair_row,
                            before_entry,
                            after_entry,
                            options,
                        )
                        in_flight[fut] = pid
                if cancel_event.is_set():
                    interrupted = True
        except KeyboardInterrupt:
            interrupted = True
        finally:
            if is_main:
                for sig, handler in previous_handlers.items():
                    signal.signal(sig, handler)

        total_seconds = time.perf_counter() - started
        decoded_pairs = len(decoded_durations)
        ordered = sorted(decoded_durations)
        p95_seconds = ordered[math.ceil(0.95 * len(ordered)) - 1] if ordered else None
        evaluated = decoded_pairs + cache_hits
        pairs_per_minute = (evaluated / total_seconds * 60.0) if total_seconds > 0 else 0.0
        state["last_execution"] = {
            "mode": mode,
            "run_id": run_id,
            "workers_requested": options["workers"],
            "workers_used": workers_used,
            "decoded_pairs": decoded_pairs,
            "cache_hits": cache_hits,
            "total_seconds": total_seconds,
            "pairs_per_minute": pairs_per_minute,
            "p95_seconds": p95_seconds,
            "peak_ram_bytes": _peak_ram_bytes(),
            "state_bytes": 0,
            "interrupted": interrupted,
        }
        preliminary = _encode_state(state)
        state["last_execution"]["state_bytes"] = len(preliminary)
        saved = store.files.save_managed_snapshot(prefix, eid, _encode_state(state))
        if saved["bytes"] != state["last_execution"]["state_bytes"]:
            state["last_execution"]["state_bytes"] = saved["bytes"]
            saved = store.files.save_managed_snapshot(prefix, eid, _encode_state(state))
        data = _build_report_payload(state, state_bytes=saved["bytes"])
        return _exit_code(data["counts"], interrupted=interrupted), data


def report_batch(batch_id, *, destination=None, repository=None, partition=None):
    validate_batch_id(batch_id)
    if partition is not None and partition not in PARTITIONS:
        raise QAError("Partição inválida.")
    store = resolve_store(destination, repository, batch_id=batch_id)
    with batch_lock(store, batch_id):
        loaded = _load_batch_state(store, batch_id, cleanup_incomplete=False)
        if loaded is None:
            raise QAError("Lote desconhecido.")
        owner_eid, state, state_bytes = loaded
        snapshot = store.ensaio_snapshot(
            owner_eid, purposes=("inspecionar", "medir"), partition=partition
        )
        if state["particao"] != snapshot["particao"]:
            raise QAError("Estado do lote diverge da partição do ensaio.")
        data = _build_report_payload(state, state_bytes=state_bytes)
        interrupted = bool((state.get("last_execution") or {}).get("interrupted", False))
        return _exit_code(data["counts"], interrupted=interrupted), data


# F39-END
