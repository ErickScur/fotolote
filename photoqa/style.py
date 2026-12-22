"""F40 private style map: resumable per-pair measures and an in-memory report."""

# F40-BEGIN
import functools
import hashlib
import json
import math
import os
import random
import re
import signal
import statistics
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from photoqa import engine, pairing
from photoqa.adapter import PendingPair
from photoqa.batch import BEFORE_SOURCES, _build_manifest_pairs, _select_before, resolve_store
from photoqa.core import MAX_PIXELS, QAError, positive_integer
from photoqa.reference_intake import neutral

STATE_VERSION = 1
REPORT_VERSION = 1
PURPOSES = ("inspecionar", "medir")
ALLOWED_PARTITIONS = ("desenvolvimento", "calibracao")
STATUSES = ("ok", "pendente", "erro")
ERROR_REASONS = ("erro_execucao", "erro_integridade")
CODE_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")
CONTROL_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")
HEX_RE = re.compile(r"[a-f0-9]{64}")
NUMBER_RE = re.compile(r"-?\d{1,6}(\.\d{1,6})?")
XMP_NAMES = frozenset(
    {
        "Exposure2012",
        "Contrast2012",
        "Temperature",
        "Tint",
        "Highlights2012",
        "Shadows2012",
        "Whites2012",
        "Blacks2012",
    }
)

# Change smaller than this is "no change"; also the spread accepted as "the same change".
TOLERANCE_EXPOSURE_EV = 0.15
TOLERANCE_SHADOWS_EV = 0.2
TOLERANCE_HIGHLIGHTS_EV = 0.2
TOLERANCE_CONTRAST_EV = 0.15
TOLERANCE_WARMTH_LAB = 2.0
TOLERANCE_TINT_LAB = 1.5
TOLERANCE_SATURATION_LOG2 = 0.15
TOLERANCE_CLIPPING_SHARE = 0.005
TOLERANCE_NOISE_LOG2 = 0.25
TOLERANCE_EDGE_LOG2 = 0.25
TOLERANCE_CROP_SHARE = 0.03
TOLERANCES = {
    "exposicao": TOLERANCE_EXPOSURE_EV,
    "sombras": TOLERANCE_SHADOWS_EV,
    "realces": TOLERANCE_HIGHLIGHTS_EV,
    "contraste": TOLERANCE_CONTRAST_EV,
    "calor": TOLERANCE_WARMTH_LAB,
    "matiz": TOLERANCE_TINT_LAB,
    "saturacao": TOLERANCE_SATURATION_LOG2,
    "estouro": TOLERANCE_CLIPPING_SHARE,
    "ruido": TOLERANCE_NOISE_LOG2,
    "borda": TOLERANCE_EDGE_LOG2,
    "recorte": TOLERANCE_CROP_SHARE,
}
NEUTRAL_VALUES = {"recorte": 1.0}  # every other axis is a difference: no change is zero

BURST_SECONDS = 2.0  # gap between consecutive shots; a burst chains these gaps
BURST_DHASH_BITS = 25
FLAT_DHASH_BITS = 8  # almost all equal bits carry no structure to compare
BOOTSTRAP_ENSAIOS = 5
BOOTSTRAP_ROUNDS = 2000
BOOTSTRAP_SEED = 20261221
ADAPT_MIN_UNITS = 8
ADAPT_MIN_RHO = 0.6
ADAPT_Z = 1.96  # |rho| must also pass z / sqrt(n - 1): small ensaios need more
PROPOSAL_MIN_ENSAIOS = 2  # a proposal needs this many ensaios ...
PROPOSAL_MIN_UNITS = 3  # ... each with this many bursts or single shots
TOLERANCE_CONTROL_EXPOSURE_EV = 0.15
TOLERANCE_CONTROL_TONE = 0.2  # shadows, highlights, whites, blacks
TOLERANCE_CONTROL_TEMPERATURE = 0.2
EQUIVALENT_TOLERANCES = {
    "exposure_ev": TOLERANCE_CONTROL_EXPOSURE_EV,
    "shadows": TOLERANCE_CONTROL_TONE,
    "highlights": TOLERANCE_CONTROL_TONE,
    "whites": TOLERANCE_CONTROL_TONE,
    "blacks": TOLERANCE_CONTROL_TONE,
    "temperature": TOLERANCE_CONTROL_TEMPERATURE,
}
ADAPT_VARIABLES = ("assunto", "escuro", "contraluz", "estouro", "contraste", "iso")
MAX_EXCEPTIONS = 5
SUMMARY_METHOD = "mediana_por_rajada_ensaio_celula"

TRABALHOS = ("gestante", "retrato", "palco", "padel", "festa", "outro", "desconhecido")
AMBIENTES = ("externa", "interna", "estudio", "quadra", "misto", "desconhecido")
LUZES = ("sol", "sombra", "contraluz", "flash", "refletor_colorido", "baixa_luz")
LABEL_FIELDS = ("trabalho", "ambiente", "luz", "incertos")
UNCERTAIN_FIELDS = ("trabalho", "ambiente", "luz")
MAX_LABEL_BYTES = 1024 * 1024

# Suggestions only: a measure never becomes a label by itself.
SUGGEST_BACKLIGHT = (0.05, 0.15, 0.3)  # bright-background share: low, medium, high confidence
SUGGEST_DARK = (0.3, 0.5, 0.7)  # black share of the frame
SUGGEST_CAST = (0.6, 0.9, 1.3)  # length of the (log2 r/g, log2 b/g) cast
SUGGEST_ISO = 3200  # a high ISO alone is weak evidence of low light

MEASURE_NOTICE = "Medidas técnicas locais; não representam qualidade nem preferência."
AUTOMATIC_NOTICE = "Medida técnica, não qualidade nem preferência."
AUTOMATIC_LIMITS = ("sem_suavizacao_de_grupo", "sem_detector_de_rosto")
XMP_NOTICE = "Valores documentados no motor da Adobe; não são controles do Fotolote."


# ---------------------------------------------------------------- persisted measures


def _finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError
    return value


def _optional(value):
    return None if value is None else _finite(value)


def _code(value):
    if value is not None and not (isinstance(value, str) and CODE_RE.fullmatch(value)):
        raise ValueError
    return value


def _keys(value, *names):
    if not isinstance(value, dict) or set(value) != set(names):
        raise ValueError
    return value


def _numbers(value, size):
    if not isinstance(value, list) or len(value) != size:
        raise ValueError
    for item in value:
        _finite(item)


def _plain(value, depth=0):
    """Engine controls: a small JSON tree of finite numbers, booleans and short codes."""
    if depth > 4:
        raise ValueError
    if isinstance(value, dict):
        for key, item in value.items():
            if not CONTROL_RE.fullmatch(key):
                raise ValueError
            _plain(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _plain(item, depth + 1)
    elif isinstance(value, str):
        if len(value) > 32:
            raise ValueError
    elif value is not None and not isinstance(value, bool):
        _finite(value)


def _validate_record(record):
    _keys(
        record,
        *("metodo", "base", "pb", "geometria", "entrada", "privado", "comparacoes", "canais"),
        *("percentis", "distancia_lab", "fracao_valida", "fracao_local", "controles_auto"),
        "equivalente",
    )
    if record["base"] not in ("jpeg_camera", "nef_neutro") or type(record["pb"]) is not bool:
        raise ValueError
    geometry = _keys(record["geometria"], "estado", "motivo", "correlacao", "caixa")
    if geometry["estado"] not in ("identica", "recorte", "incomparavel"):
        raise ValueError
    _code(geometry["motivo"])
    _optional(geometry["correlacao"])
    if geometry["caixa"] is not None:
        _numbers(geometry["caixa"], 4)
    entry = _keys(
        record["entrada"],
        *("familia_camera", "iso", "faixa_iso", "escuro", "contraluz", "assunto"),
        *("assunto_parcela", "estouro", "dominante", "contraste"),
    )
    if entry["familia_camera"] not in ("D7000", "D750", "outra", "desconhecida"):
        raise ValueError
    if entry["iso"] is not None and (type(entry["iso"]) is not int or entry["iso"] < 0):
        raise ValueError
    if entry["faixa_iso"] not in (
        "ate_400",
        "401_1600",
        "1601_6400",
        "acima_6400",
        "desconhecida",
    ):
        raise ValueError
    for name in ("escuro", "contraluz", "assunto_parcela", "estouro", "contraste"):
        _finite(entry[name])
    _optional(entry["assunto"])
    _numbers(entry["dominante"], 2)
    private = _keys(record["privado"], "captura", "dhash")
    _optional(private["captura"])
    if not HEX_RE.fullmatch(private["dhash"]):
        raise ValueError
    for comparison in _keys(
        record["comparacoes"], "final_vs_base", "auto_vs_base", "final_vs_auto"
    ).values():
        for cell in _keys(comparison, *pairing.AXES).values():
            _keys(cell, "valor", "motivo")
            _optional(cell["valor"])
            _code(cell["motivo"])
    if record["canais"] is not None:
        for by_comparison in record["canais"].values():
            for channels in by_comparison.values():
                _numbers(channels, 3)
    if record["percentis"] is not None:
        for region in _keys(record["percentis"], "assunto", "quadro").values():
            for values in _keys(region, "base", "auto", "final").values():
                _numbers(values, 3)
    if record["distancia_lab"] is not None:
        for value in _keys(record["distancia_lab"], "base", "auto").values():
            _finite(value)
    _optional(record["fracao_valida"])
    _optional(record["fracao_local"])
    if not isinstance(record["controles_auto"], dict):
        raise TypeError
    _plain(record["controles_auto"])
    if record["equivalente"] is not None:
        equivalent = _keys(record["equivalente"], "controles", "residuo_ev")
        _finite(equivalent["residuo_ev"])
        for name, item in equivalent["controles"].items():
            if not CONTROL_RE.fullmatch(name):
                raise ValueError
            _finite(_keys(item, "valor", "faixa", "no_limite")["valor"])
            _numbers(item["faixa"], 2)
            if type(item["no_limite"]) is not bool:
                raise ValueError


def _validate_entry(pid, row):
    _keys(
        row,
        *("pair_id", "status", "reason", "fingerprint", "metodo", "motor", "max_pixels"),
        *("before_source", "before_format", "before_sha256", "after_sha256", "xmp", "registro"),
    )
    neutral(pid)
    if row["pair_id"] != pid or row["status"] not in STATUSES:
        raise ValueError
    for name in ("fingerprint", "motor", "after_sha256"):
        if not HEX_RE.fullmatch(row[name]):
            raise ValueError
    if not re.fullmatch(r"[a-z0-9-]{1,64}", row["metodo"]):
        raise ValueError
    positive_integer(row["max_pixels"], MAX_PIXELS)
    if row["before_source"] not in BEFORE_SOURCES:
        raise ValueError
    if row["before_format"] is None:
        if row["before_sha256"] is not None:
            raise ValueError
    elif row["before_format"] not in ("JPEG", "NEF") or not HEX_RE.fullmatch(row["before_sha256"]):
        raise ValueError
    for name, value in row["xmp"].items():
        if name not in XMP_NAMES or not NUMBER_RE.fullmatch(value):
            raise ValueError
    if row["status"] == "ok":
        if row["reason"] is not None or not isinstance(row["registro"], dict):
            raise ValueError
        # A record written by another method is only ever discarded, never read.
        if row["metodo"] == pairing.METHOD_VERSION:
            if row["registro"].get("metodo") != row["metodo"]:
                raise ValueError
            _validate_record(row["registro"])
    elif row["registro"] is not None or _code(row["reason"]) is None:
        raise ValueError
    if row["status"] == "erro" and row["reason"] not in ERROR_REASONS:
        raise ValueError


def _load_state(store, eid, *, cleanup_incomplete=False):
    loaded = store.files.load_managed_snapshot(
        f"style:{eid}", cleanup_incomplete=cleanup_incomplete
    )
    if loaded is None:
        return None
    owner, raw = loaded
    try:
        state = json.loads(raw.decode("utf-8"))
        _keys(state, "version", "ensaio_id", "particao", "pairs")
        if (
            owner != eid
            or type(state["version"]) is not int
            or state["version"] != STATE_VERSION
            or state["ensaio_id"] != eid
            or state["particao"] not in ALLOWED_PARTITIONS
        ):
            raise ValueError
        for pid, row in state["pairs"].items():
            _validate_entry(pid, row)
    except (
        QAError,
        KeyError,
        ValueError,
        TypeError,
        AttributeError,
        ArithmeticError,
        RecursionError,
    ):
        raise QAError("Estado das medidas inválido ou corrompido.") from None
    return state


def _save_state(store, state):
    content = json.dumps(state, ensure_ascii=False, allow_nan=False, sort_keys=True)
    eid = state["ensaio_id"]
    return store.files.save_managed_snapshot(f"style:{eid}", eid, content.encode("utf-8"))


def _side(item):
    if item is None:
        return None
    return {name: item[1][name] for name in ("sha256", "format", "width", "height")}


def _fingerprint(before, after, *, metodo, motor, max_pixels, before_source):
    payload = {
        "antes": _side(before),
        "depois": _side(after),
        "metodo": metodo,
        "motor": motor,
        "max_pixels": max_pixels,
        "before_source": before_source,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _xmp_fields(before, after):
    for item in (after, before):
        side = item[1]["xmp"] if item is not None else {}
        if side.get("status") == "fornecido":
            return dict(side["fields"])
    return {}


# ---------------------------------------------------------------- measure


@contextmanager
def _style_lock(store, eid):
    store.files.check_root()
    lock = store.root / f"style-{eid}.lock"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise QAError("Ensaio ocupado; verificar interrupção antes de remover trava.") from None
    stat = os.fstat(fd)
    os.close(fd)
    try:
        yield
    finally:
        store.files.check_root()
        if os.path.lexists(lock):
            store.files.check_owned(lock, stat.st_dev, stat.st_ino)
            lock.unlink()


def _refuse_revoked(store, eid):
    if store.files.is_revoked(eid):
        raise QAError("Finalidade bloqueada.")


def _measure_one(store, eid, row, before, after):
    """Fill status, reason and record of a fresh row; one bad pair never stops the others."""
    if before is None:
        row.update(status="pendente", reason="fonte_antes_ausente")
        return
    try:
        blobs = [
            store.files.read_managed(item[0], eid, item[1]["sha256"]) for item in (before, after)
        ]
    except QAError:
        row.update(status="erro", reason="erro_integridade")
        return
    try:
        record = pairing.measure_pair(
            blobs[0], before[1]["format"], blobs[1], max_pixels=row["max_pixels"]
        )
        record = json.loads(json.dumps(record, allow_nan=False))
        if record.get("metodo") != row["metodo"]:
            raise ValueError
        _validate_record(record)
        row.update(status="ok", reason=None, registro=record)
    except PendingPair as pending:
        row.update(status="pendente", reason=pending.reason)
    except Exception:  # noqa: BLE001 - whatever one pair raises stays with that pair
        row.update(status="erro", reason="erro_execucao")


@contextmanager
def _graceful_signals():
    cancel = threading.Event()
    previous = {}
    if threading.current_thread() is threading.main_thread():
        for name in ("SIGINT", "SIGTERM"):
            signum = getattr(signal, name, None)
            if signum is not None:
                previous[signum] = signal.getsignal(signum)
                signal.signal(signum, lambda *_: cancel.set())
    try:
        yield cancel
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def measure(
    ensaio,
    *,
    destination=None,
    repository=None,
    before_source="auto",
    max_pixels=MAX_PIXELS,
    max_pairs=None,
):
    eid = neutral(ensaio)
    if before_source not in BEFORE_SOURCES:
        raise QAError("Preferência de fonte anterior inválida.")
    positive_integer(max_pixels, MAX_PIXELS)
    if max_pairs is not None:
        positive_integer(max_pairs, 100_000)
    store = resolve_store(destination, repository)
    # Partition comes first: nothing of a blind reserve is read or described.
    particao = store.require(eid, "inspecionar")["particao"]
    if particao not in ALLOWED_PARTITIONS:
        raise QAError("Reserva cega não entra no mapa de estilo.")
    store.require(eid, "medir")
    started = time.perf_counter()
    with _style_lock(store, eid):
        state = _load_state(store, eid, cleanup_incomplete=True)
        snapshot = store.ensaio_snapshot(eid, purposes=PURPOSES)
        manifest = _build_manifest_pairs(snapshot["arquivos"])
        motor = engine.signature()["assinatura"]
        old = state["pairs"] if state else {}
        pairs = {pid: row for pid, row in old.items() if pid in manifest}
        changed = state is None or len(pairs) != len(old)
        state = {
            "version": STATE_VERSION,
            "ensaio_id": eid,
            "particao": snapshot["particao"],
            "pairs": pairs,
        }
        todo, cache_hits = [], 0
        for pid, entry in sorted(manifest.items()):
            before, after = _select_before(entry["antes"], before_source), entry["depois"]
            options = {
                "metodo": pairing.METHOD_VERSION,
                "motor": motor,
                "max_pixels": max_pixels,
                "before_source": before_source,
            }
            fingerprint = _fingerprint(before, after, **options)
            previous = pairs.get(pid)
            fresh = {
                "pair_id": pid,
                "status": "erro",
                "reason": "erro_execucao",
                "fingerprint": fingerprint,
                **options,
                "before_format": before[1]["format"] if before else None,
                "before_sha256": before[1]["sha256"] if before else None,
                "after_sha256": after[1]["sha256"],
                "xmp": _xmp_fields(before, after),
                "registro": None,
            }
            if (
                previous
                and (previous["fingerprint"], previous["metodo"]) == (fingerprint, fresh["metodo"])
                and previous["status"] != "erro"
            ):
                _refuse_revoked(store, eid)
                try:
                    for item in (before, after):
                        if item is not None:
                            store.files.verify_managed(item[0], eid, item[1]["sha256"])
                    cache_hits += 1
                except QAError:
                    fresh["reason"] = "erro_integridade"
                    pairs[pid] = fresh
                    changed = True
                continue
            todo.append((fresh, before, after))
        # Never measured pairs go first: one that always fails must not starve them.
        todo.sort(key=lambda item: pairs.get(item[0]["pair_id"], {}).get("status") == "erro")

        decoded = 0
        interrupted = False
        with _graceful_signals() as cancel:
            try:
                for row, before, after in todo[:max_pairs]:
                    if cancel.is_set():
                        break
                    _refuse_revoked(store, eid)
                    _measure_one(store, eid, row, before, after)
                    _refuse_revoked(store, eid)
                    pairs[row["pair_id"]] = row
                    _save_state(store, state)
                    changed = False
                    decoded += 1
            except KeyboardInterrupt:
                interrupted = True
            interrupted = interrupted or cancel.is_set()
        if changed:
            _save_state(store, state)
        remaining = len(todo) - decoded

    stale = {  # kept in the state until measured again, but not counted as measured
        row["pair_id"]
        for row, _, _ in todo[decoded:]
        if pairs.get(row["pair_id"], {}).get("fingerprint") != row["fingerprint"]
    }
    measured = {pid: row for pid, row in pairs.items() if pid not in stale}
    counts = {
        "total": len(manifest),
        "ok": 0,
        "pendente": 0,
        "erro": 0,
        "nao_medido": len(manifest) - len(measured),
    }
    for row in measured.values():
        counts[row["status"]] += 1
    data = {
        "ensaio_id": eid,
        "particao": state["particao"],
        "metodo": pairing.METHOD_VERSION,
        "motor": motor,
        "counts": counts,
        "pendentes": {p: r["reason"] for p, r in sorted(measured.items()) if r["reason"]},
        "decoded_pairs": decoded,
        "cache_hits": cache_hits,
        "interrupted": interrupted,
        "complete": remaining == 0 and counts["erro"] == 0 and not interrupted,
        "total_seconds": round(time.perf_counter() - started, 4),
        "aviso": MEASURE_NOTICE,
    }
    code = 2 if counts["erro"] else 1 if remaining or interrupted else 0
    return code, data


# ---------------------------------------------------------------- labels


def _no_duplicates(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError
    return result


def _reject_constant(_):
    raise ValueError


def _label_fields(value, extra=()):
    if not isinstance(value, dict) or not set(value) <= {*LABEL_FIELDS, *extra}:
        raise ValueError
    for name, allowed in (("trabalho", TRABALHOS), ("ambiente", AMBIENTES)):
        if name in value and value[name] not in allowed:
            raise ValueError
    for name, allowed in (("luz", LUZES), ("incertos", UNCERTAIN_FIELDS)):
        if name in value:
            items = value[name]
            if (
                not isinstance(items, list)
                or not all(isinstance(item, str) and item in allowed for item in items)
                or len(set(items)) != len(items)
            ):
                raise ValueError
    return {name: value[name] for name in LABEL_FIELDS if name in value}


def load_labels(path, repository):
    """Private label file of the responsible person: read, validated, never copied."""
    source = Path(path)
    if source.resolve().is_relative_to(Path(repository).resolve()):
        raise QAError("Arquivo de rótulos deve ficar fora do repositório.")
    try:
        if source.is_symlink() or not source.is_file():
            raise ValueError
        with source.open("rb") as stream:
            raw = stream.read(MAX_LABEL_BYTES + 1)
        if len(raw) > MAX_LABEL_BYTES:
            raise ValueError
        document = json.loads(
            raw.decode("utf-8-sig"),
            object_pairs_hook=_no_duplicates,
            parse_constant=_reject_constant,
        )
        _keys(document, "version", "ensaios")
        if type(document["version"]) is not int or document["version"] != 1:
            raise ValueError
        result = {}
        for eid, value in document["ensaios"].items():
            neutral(eid)
            base = _label_fields(value, extra=("pares",))
            pairs = {}
            for pid, item in value.get("pares", {}).items():
                neutral(pid)
                pairs[pid] = _label_fields(item)
            result[eid] = (base, pairs)
        return result
    except (QAError, OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise QAError("Arquivo de rótulos inválido.") from None


def _labels_for(labels, eid, pid):
    base, pairs = labels.get(eid, ({}, {}))
    merged = {**base, **pairs.get(pid, {})}
    return {
        "trabalho": merged.get("trabalho", "desconhecido"),
        "ambiente": merged.get("ambiente", "desconhecido"),
        "luz": tuple(sorted(merged.get("luz", []))) or ("desconhecido",),
        "incertos": tuple(merged.get("incertos", [])),
    }


# ---------------------------------------------------------------- statistics


def _round(value):
    return None if value is None else round(float(value), 4) + 0.0


def _quartiles(values):
    if len(values) < 2:
        return values[0], values[0]
    q1, _, q3 = statistics.quantiles(values, n=4, method="inclusive")
    return q1, q3


def _spread(values):
    if len(values) < 2:
        return None
    q1, q3 = _quartiles(values)
    return q3 - q1


@functools.lru_cache(maxsize=64)
def _draws(count):
    """Resampled ensaio positions, the same for every conclusion with `count` ensaios."""
    rng = random.Random(BOOTSTRAP_SEED)
    return tuple(tuple(rng.choices(range(count), k=count)) for _ in range(BOOTSTRAP_ROUNDS))


def _uncertainty(medians):
    """Uncertainty between ensaios: whole ensaios are removed or resampled, never pairs."""
    count = len(medians)
    if count < 2:
        return {"metodo": "nenhuma", "intervalo": None}
    if count < BOOTSTRAP_ENSAIOS:
        left = [statistics.median(medians[:i] + medians[i + 1 :]) for i in range(count)]
        return {
            "metodo": "deixar_um_ensaio_de_fora",
            "intervalo": [_round(min(left)), _round(max(left))],
        }
    draws = sorted(statistics.median([medians[i] for i in picked]) for picked in _draws(count))
    edge = int(BOOTSTRAP_ROUNDS * 0.025)
    return {
        "metodo": "reamostragem_de_ensaios",
        "intervalo": [_round(draws[edge]), _round(draws[-edge - 1])],
    }


def _hierarchy(pairs, extract):
    """Pair values -> burst medians -> ensaio medians. Also counts exclusions by reason."""
    units, excluded, used = {}, {}, []
    for pair in pairs:
        value, reason = extract(pair)
        if value is None:
            reason = reason or "sem_medida"
            excluded[reason] = excluded.get(reason, 0) + 1
            continue
        used.append((pair, value))
        units.setdefault(pair["eid"], {}).setdefault(pair["unit"], []).append(value)
    ensaios = {
        eid: [statistics.median(units[eid][unit]) for unit in sorted(units[eid])]
        for eid in sorted(units)
    }
    medians = {eid: statistics.median(values) for eid, values in ensaios.items()}
    return ensaios, medians, excluded, used


def _summary(pairs, extract, *, neutral_value=0.0, tolerance=None):
    ensaios, medians, excluded, used = _hierarchy(pairs, extract)
    values = list(medians.values())
    reasons = []
    if not values:
        reasons.append("sem_dados")
    elif len(values) == 1:
        reasons.append("um_ensaio")
    enough = sum(len(v) >= PROPOSAL_MIN_UNITS for v in ensaios.values())
    if values and enough < PROPOSAL_MIN_ENSAIOS:
        reasons.append("poucos_dados")
    if tolerance is not None and values:
        above, below = max(values) - neutral_value, min(values) - neutral_value
        reasons += ["sentidos_opostos"] * (above > tolerance and below < -tolerance)
    q1, q3 = _quartiles(values) if values else (None, None)
    within = [s for s in (_spread(v) for v in ensaios.values()) if s is not None]
    data = {
        "mediana": _round(statistics.median(values)) if values else None,
        "q1": _round(q1),
        "q3": _round(q3),
        "n_ensaios": len(values),
        "n_pares": len(used),
        "n_unidades": sum(len(v) for v in ensaios.values()),
        "denominador": len(pairs),
        "excluidos": dict(sorted(excluded.items())),
        "metodo": SUMMARY_METHOD,
        "incerteza": _uncertainty(values),
        "variacao_entre": _round(_spread(values)),
        "variacao_dentro": _round(statistics.median(within)) if within else None,
        "estado": "exploratoria" if reasons else "proposta",
        "motivos": reasons,
    }
    return data, medians, used


def _ranks(values):
    order = sorted(range(len(values)), key=values.__getitem__)
    ranks = [0.0] * len(values)
    start = 0
    while start < len(order):
        end = start
        while end + 1 < len(order) and values[order[end + 1]] == values[order[start]]:
            end += 1
        for position in range(start, end + 1):
            ranks[order[position]] = (start + end) / 2
        start = end + 1
    return ranks


def _spearman(first, second):
    a, b = _ranks(first), _ranks(second)
    mean = (len(a) - 1) / 2
    top = sum((x - mean) * (y - mean) for x, y in zip(a, b, strict=True))
    bottom = math.sqrt(sum((x - mean) ** 2 for x in a) * sum((y - mean) ** 2 for y in b))
    return top / bottom if bottom else None


def _adapting_variable(used):
    """Input variable that moves with the measure in the same direction inside every ensaio."""
    ensaios = {}
    for pair, value in used:
        ensaios.setdefault(pair["eid"], {}).setdefault(pair["unit"], []).append((pair, value))
    if len(ensaios) < 2:
        return None
    best = None
    for variable in ADAPT_VARIABLES:
        rhos = []
        for units in ensaios.values():
            points = []
            for members in units.values():
                inputs = [
                    p["registro"]["entrada"][variable]
                    for p, _ in members
                    if p["registro"]["entrada"][variable] is not None
                ]
                if inputs:
                    points.append(
                        (statistics.median(inputs), statistics.median(v for _, v in members))
                    )
            if len(points) < ADAPT_MIN_UNITS:
                break
            rho = _spearman([x for x, _ in points], [y for _, y in points])
            needed = max(ADAPT_MIN_RHO, ADAPT_Z / math.sqrt(len(points) - 1))
            if rho is None or abs(rho) < needed:
                break
            rhos.append(rho)
        if len(rhos) != len(ensaios) or (min(rhos) < 0 < max(rhos)):
            continue
        strength = min(abs(r) for r in rhos)
        if best is None or strength > best[0]:
            best = (strength, variable, "cresce" if rhos[0] > 0 else "diminui")
    return None if best is None else {"nome": best[1], "sentido": best[2]}


def _prediction_error(medians, pool):
    """Median error of guessing each ensaio from the median of the other ensaios in `pool`."""
    errors = []
    for eid, value in medians.items():
        others = [v for other, v in pool.items() if other != eid]
        if others:
            errors.append(abs(value - statistics.median(others)))
    return _round(statistics.median(errors)) if errors else None


def _axis(pairs, comparison, axis, *, label_reasons=(), total=None):
    def extract(pair):
        cell = pair["registro"]["comparacoes"][comparison][axis]
        return cell["valor"], cell["motivo"]

    neutral_value = NEUTRAL_VALUES.get(axis, 0.0)
    tolerance = TOLERANCES[axis]
    data, medians, used = _summary(pairs, extract, neutral_value=neutral_value, tolerance=tolerance)
    data["motivos"] += list(label_reasons)
    data["estado"] = "exploratoria" if data["motivos"] else "proposta"
    data["politica"], data["variavel"], data["excecoes"] = None, None, []
    if total is not None:
        data["contra_global"] = {
            "celula": _prediction_error(medians, medians),
            "global": _prediction_error(medians, _hierarchy(total, extract)[1]),
        }
    if not used:
        return data
    center = statistics.median(medians.values())
    if data["estado"] == "proposta":
        dentro = data["variacao_dentro"]
        if all(abs(v - center) <= tolerance for v in medians.values()) and (
            dentro is not None and dentro <= tolerance
        ):
            same = abs(center - neutral_value) <= tolerance
            data["politica"] = "preservar" if same else "fixar"
        else:
            data["variavel"] = _adapting_variable(used)
            data["politica"] = "adaptar" if data["variavel"] else "deixar_manual"
    far = sorted(
        ((abs(v - center), p["eid"], p["pid"], v) for p, v in used if abs(v - center) > tolerance),
        key=lambda item: (-item[0], item[1], item[2]),
    )
    data["excecoes"] = [
        {"ensaio_id": eid, "pair_id": pid, "valor": _round(value)}
        for _, eid, pid, value in far[:MAX_EXCEPTIONS]
    ]
    return data


# ---------------------------------------------------------------- report


def _is_burst(first, second):
    a, b = first["registro"], second["registro"]
    if a["entrada"]["familia_camera"] != b["entrada"]["familia_camera"]:
        return False
    one, two = a["privado"]["captura"], b["privado"]["captura"]
    if one is not None and two is not None:
        return abs(one - two) <= BURST_SECONDS
    if one is not None or two is not None:
        return False
    hashes = [int(a["privado"]["dhash"], 16), int(b["privado"]["dhash"], 16)]
    if any(min(h.bit_count(), 256 - h.bit_count()) <= FLAT_DHASH_BITS for h in hashes):
        return False
    return (hashes[0] ^ hashes[1]).bit_count() <= BURST_DHASH_BITS


def _assign_units(pairs):
    """Chain shots of one ensaio into bursts; the unit is named by its first pair.

    Each link is a gap of up to BURST_SECONDS (or a near picture without capture time), so a
    long chain can span much more than one gap.
    """
    parent = list(range(len(pairs)))

    def root(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for i, first in enumerate(pairs):
        for j in range(i + 1, len(pairs)):
            if _is_burst(first, pairs[j]):
                a, b = sorted((root(i), root(j)))
                parent[b] = a
    for i, pair in enumerate(pairs):
        pair["unit"] = pairs[root(i)]["pid"]


def _grants(store):
    """Partition and availability per ensaio, without building any manifest row."""
    with store.files._journal_mutex():
        if os.path.lexists(store.root / "lock"):
            raise QAError("Destino ocupado; verificar interrupção antes de remover trava.")
        state = store._load()
    result = {}
    for eid, grant in sorted(state["ensaios"].items()):
        if grant["particao"] not in ALLOWED_PARTITIONS:
            blocked = "reserva_cega"
        elif eid in state["revoked"] or store.files.is_revoked(eid):
            blocked = "revogado"
        elif not set(PURPOSES) <= set(grant["permissions"]):
            blocked = "sem_permissao"
        else:
            blocked = None
        result[eid] = blocked
    return result


def _ensaio_pairs(store, eid, state, motor):
    """Eligible pairs of one ensaio plus why the other manifest pairs stayed out."""
    manifest = _build_manifest_pairs(store.ensaio_snapshot(eid, purposes=PURPOSES)["arquivos"])
    pairs, excluded = [], {}
    for pid, entry in sorted(manifest.items()):
        row = state["pairs"].get(pid)
        if row is None:
            reason = "nao_medido"
        elif (row["metodo"], row["motor"]) != (pairing.METHOD_VERSION, motor) or row[
            "fingerprint"
        ] != _fingerprint(
            _select_before(entry["antes"], row["before_source"]),
            entry["depois"],
            metodo=pairing.METHOD_VERSION,
            motor=motor,
            max_pixels=row["max_pixels"],
            before_source=row["before_source"],
        ):
            reason = "medida_desatualizada"
        elif row["status"] != "ok":
            reason = row["status"]
        else:
            pairs.append({"eid": eid, "pid": pid, "registro": row["registro"], "xmp": row["xmp"]})
            continue
        excluded[reason] = excluded.get(reason, 0) + 1
    _assign_units(pairs)
    return pairs, excluded, len(manifest)


def _start(pair):
    record = pair["registro"]
    return record["base"], "pb" if record["pb"] else "cor"


def _group(pairs, key):
    groups = {}
    for pair in pairs:
        for value in key(pair):
            groups.setdefault(value, []).append(pair)
    return sorted(groups.items())


def _label_reasons(pairs, key_values, fields):
    reasons = []
    if "desconhecido" in key_values or "desconhecida" in key_values:
        reasons.append("rotulo_desconhecido")
    if any(set(fields) & set(p["labels"]["incertos"]) for p in pairs):
        reasons.append("rotulo_incerto")
    return reasons


def _axes(pairs, **options):
    return {axis: _axis(pairs, "final_vs_base", axis, **options) for axis in pairing.AXES}


def _with_labels(summary, label_reasons):
    summary["motivos"] += list(label_reasons)
    summary["estado"] = "exploratoria" if summary["motivos"] else "proposta"
    return summary


def _equivalent(pairs, label_reasons):
    names = sorted(
        {
            name
            for p in pairs
            if p["registro"]["equivalente"]
            for name in p["registro"]["equivalente"]["controles"]
        }
    )
    result = {}
    for name in names:

        def value(pair, name=name):
            found = (pair["registro"]["equivalente"] or {}).get("controles", {}).get(name)
            return (found["valor"], None) if found else (None, "sem_equivalente")

        def difference(pair, name=name, value=value):
            own, reason = value(pair)
            auto = pair["registro"]["controles_auto"].get(name)
            if own is None:
                return None, reason
            if isinstance(auto, bool) or not isinstance(auto, (int, float)):
                return None, "sem_controle_auto"
            return own - auto, None

        tolerance = EQUIVALENT_TOLERANCES.get(name, TOLERANCE_CONTROL_TONE)
        summary, medians, used = _summary(pairs, value, tolerance=tolerance)
        delta, deltas, _ = _summary(pairs, difference, tolerance=tolerance)
        result[name] = {
            "valor": _with_labels(summary, label_reasons),
            "diferenca_para_auto": _with_labels(delta, label_reasons),
            "n_no_limite": sum(
                p["registro"]["equivalente"]["controles"][name]["no_limite"] for p, _ in used
            ),
            "por_ensaio": [
                {
                    "ensaio_id": eid,
                    "valor": _round(medians[eid]),
                    "diferenca_para_auto": _round(deltas.get(eid)),
                }
                for eid in medians
            ],
        }
    return result


def _documented_xmp(pairs):
    names = sorted({name for p in pairs for name in p["xmp"]})
    fields = {}
    for name in names:

        def value(pair, name=name):
            found = pair["xmp"].get(name)
            return (None, "sem_xmp") if found is None else (float(found), None)

        data, _, _ = _summary(pairs, value)
        fields[name] = {
            key: data[key] for key in ("mediana", "n_pares", "n_ensaios", "denominador")
        }
    return {"aviso": XMP_NOTICE, "campos": fields}


def _cells(pairs, totals):
    def key(pair):
        labels = pair["labels"]
        return [(labels["trabalho"], labels["ambiente"], labels["luz"], *_start(pair))]

    cells = []
    for (trabalho, ambiente, luz, base, color), members in _group(pairs, key):
        reasons = _label_reasons(members, (trabalho, ambiente, *luz), UNCERTAIN_FIELDS)
        cells.append(
            {
                "trabalho": trabalho,
                "ambiente": ambiente,
                "luz": list(luz),
                "ponto_de_partida": base,
                "cor": color,
                "n_pares": len(members),
                "n_ensaios": len({p["eid"] for p in members}),
                "eixos": _axes(members, label_reasons=reasons, total=totals[(base, color)]),
                "equivalente": _equivalent(members, reasons),
                "documentado_xmp": _documented_xmp(members),
            }
        )
    return cells


def _marginals(pairs):
    dimensions = (
        ("trabalho", lambda p: [p["labels"]["trabalho"]], ("trabalho",)),
        ("ambiente", lambda p: [p["labels"]["ambiente"]], ("ambiente",)),
        ("luz", lambda p: p["labels"]["luz"], ("luz",)),
        ("familia_camera", lambda p: [p["registro"]["entrada"]["familia_camera"]], ()),
        ("faixa_iso", lambda p: [p["registro"]["entrada"]["faixa_iso"]], ()),
    )
    result = []
    for name, values, fields in dimensions:
        groups = _group(pairs, lambda p, values=values: [(v, *_start(p)) for v in values(p)])
        for (value, base, color), members in groups:
            result.append(
                {
                    "dimensao": name,
                    "valor": value,
                    "ponto_de_partida": base,
                    "cor": color,
                    "eixos": _axes(
                        members, label_reasons=_label_reasons(members, (value,), fields)
                    ),
                }
            )
    return result


def _automatic(totals):
    groups = []
    for (base, color), members in sorted(totals.items()):
        group = {"ponto_de_partida": base, "cor": color}
        for comparison in ("auto_vs_base", "final_vs_auto"):
            group[comparison] = {}
            for axis in pairing.AXES:

                def extract(pair, comparison=comparison, axis=axis):
                    cell = pair["registro"]["comparacoes"][comparison][axis]
                    return cell["valor"], cell["motivo"]

                group[comparison][axis] = _summary(
                    members,
                    extract,
                    neutral_value=NEUTRAL_VALUES.get(axis, 0.0),
                    tolerance=TOLERANCES[axis],
                )[0]
        group["distancia_lab"] = {}
        for side in ("base", "auto"):

            def distance(pair, side=side):
                found = pair["registro"]["distancia_lab"]
                if found is None:
                    return None, pair["registro"]["geometria"]["motivo"]
                return found[side], None

            group["distancia_lab"][side] = _summary(members, distance)[0]
        groups.append(group)
    return {"aviso": AUTOMATIC_NOTICE, "limites": list(AUTOMATIC_LIMITS), "grupos": groups}


def _confidence(value, levels):
    for level, name in zip(reversed(levels), ("alta", "media", "baixa"), strict=True):
        if value >= level:
            return name
    return None


def _pending_labels(pairs):
    result = []
    for pair in pairs:
        labels = pair["labels"]
        missing = labels["luz"] == ("desconhecido",)
        if not missing and "luz" not in labels["incertos"]:
            continue
        entry = pair["registro"]["entrada"]
        measures = (
            ("contraluz", entry["contraluz"], SUGGEST_BACKLIGHT),
            ("baixa_luz", entry["escuro"], SUGGEST_DARK),
            ("refletor_colorido", math.hypot(*entry["dominante"]), SUGGEST_CAST),
        )
        suggestions = {
            light: _confidence(value, levels)
            for light, value, levels in measures
            if _confidence(value, levels)
        }
        if (entry["iso"] or 0) >= SUGGEST_ISO:
            suggestions.setdefault("baixa_luz", "baixa")
        result.append(
            {
                "ensaio_id": pair["eid"],
                "pair_id": pair["pid"],
                "motivo": "luz_ausente" if missing else "luz_incerta",
                "sugestoes": [{"luz": k, "confianca": v} for k, v in suggestions.items()],
            }
        )
    return result


def _share(count, total):
    return {"n": count, "denominador": total, "fracao": _round(count / total) if total else None}


def _ensaio_scope(eid, pairs, excluded, total):
    comparable = [p for p in pairs if p["registro"]["geometria"]["estado"] != "incomparavel"]
    cropped = sum(p["registro"]["geometria"]["estado"] == "recorte" for p in comparable)
    return {
        "ensaio_id": eid,
        "pares": total,
        "elegiveis": len(pairs),
        "excluidos": dict(sorted(excluded.items())),
        "pb": _share(sum(p["registro"]["pb"] for p in pairs), len(pairs)),
        "recorte": _share(cropped, len(comparable)),
    }


def report(*, destination=None, repository=None, ensaios=None, labels=None):
    repo = (
        repository
        if repository is not None
        else (os.environ.get("PHOTOQA_REPOSITORY") or str(Path.cwd()))
    )
    store = resolve_store(destination, repo)
    requested = sorted({neutral(e) for e in ensaios or []})
    grants = _grants(store)
    for eid in requested:
        if eid not in grants:
            raise QAError("Ensaio desconhecido.")
        if grants[eid] == "reserva_cega":
            raise QAError("Reserva cega não entra no mapa de estilo.")
        if grants[eid] is not None:
            raise QAError("Finalidade bloqueada.")
    names = load_labels(labels, repo) if labels is not None else {}
    motor = engine.signature()["assinatura"]
    excluded_ensaios, scope, pairs = {}, [], []
    measured = 0
    for eid in requested or sorted(grants):
        reason = grants[eid]
        state = None if reason else _load_state(store, eid)
        if reason is None and (state is None or not state["pairs"]):
            reason = "sem_medida"
        if reason is None:
            measured += 1
            members, excluded, total = _ensaio_pairs(store, eid, state, motor)
            if not members and set(excluded) <= {"medida_desatualizada", "nao_medido"}:
                reason = "medida_desatualizada"
            scope.append(_ensaio_scope(eid, members, excluded, total))
            pairs += members
        if reason:
            excluded_ensaios[reason] = excluded_ensaios.get(reason, 0) + 1
    if not measured:
        raise QAError("Nenhum ensaio permitido foi medido; execute photoqa style measure.")
    for pair in pairs:
        pair["labels"] = _labels_for(names, pair["eid"], pair["pid"])
    used = {s["ensaio_id"]: s for s in scope}
    ignored = sum(eid not in used for eid in names)
    known = {(p["eid"], p["pid"]) for p in pairs}
    ignored += sum(
        (eid, pid) not in known for eid, (_, items) in names.items() if eid in used for pid in items
    )
    totals = dict(_group(pairs, lambda p: [_start(p)]))
    excluded_pairs = {}
    for item in scope:
        for reason, count in item["excluidos"].items():
            excluded_pairs[reason] = excluded_pairs.get(reason, 0) + count
    notices = [MEASURE_NOTICE]
    if "medida_desatualizada" in excluded_pairs:
        notices.append("Há medidas desatualizadas fora do mapa; execute nova medição.")
    data = {
        "versao": REPORT_VERSION,
        "metodo": pairing.METHOD_VERSION,
        "motor": motor,
        "avisos": notices,
        "alcance": {
            "ensaios": scope,
            "ensaios_excluidos": dict(sorted(excluded_ensaios.items())),
            "pares": {
                "total": sum(s["pares"] for s in scope),
                "elegiveis": len(pairs),
                "excluidos": dict(sorted(excluded_pairs.items())),
            },
            "rotulos_ignorados": ignored,
        },
        "global": [
            {"ponto_de_partida": base, "cor": color, "eixos": _axes(members)}
            for (base, color), members in sorted(totals.items())
        ],
        "celulas": _cells(pairs, totals),
        "eixos": _marginals(pairs),
        "automatico_atual": _automatic(totals),
        "rotulos_pendentes": _pending_labels(pairs),
        "tolerancias": {**TOLERANCES, "equivalente": dict(EQUIVALENT_TOLERANCES)},
    }
    for eid in used:  # revoked while computing: nothing of it leaves
        _refuse_revoked(store, eid)
    return 0, data


# F40-END
