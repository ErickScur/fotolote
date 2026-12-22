"""Diagnostic package: versions, counts and states only, never photos, paths or names."""

import json
import platform
import shutil
import sqlite3
import zipfile
from contextlib import closing
from datetime import datetime
from importlib import metadata
from pathlib import Path

from fotolote import applog
from fotolote.preview import ProxyCache, validate_outside_source
from fotolote.version import __version__

APP_VERSION = __version__
LOG_LINES = 2000
MAX_REASONS = 20
LIBRARIES = {"rawpy": "rawpy", "Pillow": "Pillow", "numpy": "numpy", "tifffile": "tifffile"}

LEIA_TEXT = """Pacote de diagnóstico do Fotolote

O que este pacote tem:
- resumo.json: versão do programa, do computador e das bibliotecas; quantas sessões,
  fotos, grupos, aprovações e exportações existem e em que situação estão; espaço livre
  no disco; tamanho do banco e das prévias; e só números sobre o que o programa aprendeu.
- registro.txt: as últimas linhas do registro do programa, já sem caminhos, nomes de
  arquivos, e-mails e nome de usuária.

O que este pacote NÃO tem:
- Nenhuma foto, nem prévia, nem o banco de dados.
- Nenhum nome de pasta, de arquivo ou de pessoa, e nenhum dado de câmera além do modelo.
- Nenhum texto de direitos autorais ou assinatura, nenhuma localização e nenhum EXIF.

Nada é enviado pela internet. Você escolhe se quer mandar este arquivo para alguém.
"""


def _now():
    return datetime.now()


def _library_versions():
    versions = {}
    for label, dist in LIBRARIES.items():
        try:
            versions[label] = metadata.version(dist)
        except metadata.PackageNotFoundError:
            versions[label] = "ausente"
    return versions


def _environment():
    return {
        "programa": {"versao": APP_VERSION, "python": platform.python_version()},
        "sistema": {
            "sistema": platform.system(),
            "versao": platform.release(),
            "arquitetura": platform.machine(),
        },
        "bibliotecas": _library_versions(),
    }


def _group_counts(conn, sql):
    try:
        return {applog.sanitize(str(key)): count for key, count in conn.execute(sql).fetchall()}
    except sqlite3.Error:
        return {}


def _scalar(conn, sql):
    try:
        return conn.execute(sql).fetchone()[0]
    except sqlite3.Error:
        return 0


def _reasons(conn):
    try:
        rows = conn.execute(
            "SELECT reason, COUNT(*) FROM export_items WHERE reason IS NOT NULL "
            "GROUP BY reason ORDER BY COUNT(*) DESC LIMIT ?",
            (MAX_REASONS,),
        ).fetchall()
    except sqlite3.Error:
        return {}
    merged = {}
    for reason, count in rows:
        key = applog.sanitize(str(reason))[:160]
        merged[key] = merged.get(key, 0) + count
    return merged


def _counts(conn):
    return {
        "sessoes": _scalar(conn, "SELECT COUNT(*) FROM sessions"),
        "fotos_por_tipo": _group_counts(conn, "SELECT kind, COUNT(*) FROM sources GROUP BY kind"),
        "fotos_por_camera": _group_counts(
            conn,
            "SELECT COALESCE(g.camera_label, 'sem grupo'), COUNT(*) FROM sources s "
            "LEFT JOIN groups g ON g.id = s.group_id GROUP BY 1",
        ),
        "revisoes": _scalar(conn, "SELECT COUNT(*) FROM recipe_revisions"),
        "grupos": _scalar(conn, "SELECT COUNT(*) FROM groups"),
        "aprovacoes_por_estado": _group_counts(
            conn, "SELECT status, COUNT(*) FROM approvals GROUP BY status"
        ),
        "trabalhos_exportacao_por_estado": _group_counts(
            conn, "SELECT state, COUNT(*) FROM export_jobs GROUP BY state"
        ),
        "itens_exportacao_por_estado": _group_counts(
            conn, "SELECT state, COUNT(*) FROM export_items GROUP BY state"
        ),
        "itens_exportacao_por_motivo": _reasons(conn),
    }


def _only_numbers(value):
    """Numbers and the fixed decision words; every other text is dropped."""
    if isinstance(value, dict):
        kept = {str(k): _only_numbers(v) for k, v in value.items()}
        return {k: v for k, v in kept.items() if v is not None}
    if isinstance(value, int | float) or value in ("promover", "manter", "voltar"):
        return value
    return None


def _learning(conn):
    """What was learned, as counts, states and the numbers of the last proof."""
    found = {
        "versoes": _scalar(conn, "SELECT COUNT(*) FROM learning_profiles"),
        "estados": _group_counts(
            conn, "SELECT state, COUNT(*) FROM learning_profiles GROUP BY state"
        ),
        "exemplos": _scalar(conn, "SELECT COUNT(*) FROM learning_bases"),
        "fotos_personalizadas": _scalar(conn, "SELECT COUNT(*) FROM learning_applied"),
        "fotos_vistas": _scalar(conn, "SELECT COUNT(*) FROM photo_views"),
    }
    try:
        row = conn.execute(
            "SELECT metrics_json FROM learning_profiles ORDER BY version DESC LIMIT 1"
        ).fetchone()
        last = json.loads(row[0])
        metrics = _only_numbers(last["metricas"])
    except (sqlite3.Error, TypeError, ValueError, KeyError):
        return found
    return {**found, "ultima_decisao": _only_numbers(last.get("decisao")), "ultima_prova": metrics}


def _source_dirs(conn):
    try:
        return [row[0] for row in conn.execute("SELECT source_dir FROM sessions").fetchall()]
    except sqlite3.Error:
        return []


def _inspect_db(db_path):
    """Read-only look at the database: (summary dict, known source dirs)."""
    db_file = Path(db_path).absolute()
    if not db_file.is_file():
        return {"estado": "ausente"}, []
    info = {"estado": "ok", "bytes": db_file.stat().st_size}
    try:
        with closing(sqlite3.connect(f"{db_file.as_uri()}?mode=ro", uri=True)) as conn:
            info["user_version"] = conn.execute("PRAGMA user_version").fetchone()[0]
            check = conn.execute("PRAGMA quick_check").fetchone()
            info["quick_check"] = "ok" if check and check[0] == "ok" else "falhou"
            info["contagens"] = _counts(conn)
            info["aprendizado"] = _learning(conn)  # F09
            dirs = _source_dirs(conn)
    except sqlite3.Error:
        return {"estado": "ilegivel", "bytes": info["bytes"]}, []
    return info, dirs


def _cache_info(cache_dir, source_dirs):
    try:
        for source in source_dirs:
            validate_outside_source(cache_dir, source)
        stats = ProxyCache(cache_dir).stats()
    except (ValueError, OSError):
        return {"estado": "indisponivel"}
    return {"quantidade": stats["entries"], "bytes": stats["bytes"]}


def _disk_info(db_path):
    probe = Path(db_path).absolute()
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        free = shutil.disk_usage(probe).free
    except OSError:
        return {"estado": "indisponivel"}
    return {"livre_gib": round(free / 1024**3)}


def collect(db_path, cache_dir, log_dir):
    """Aggregate, private-data-free summary used by the diagnostic package."""
    database, source_dirs = _inspect_db(db_path)
    summary = _environment()
    summary["banco"] = database
    learned = database.pop("aprendizado", None)
    if learned is not None:
        summary["aprendizado"] = learned
    summary["cache_previas"] = _cache_info(cache_dir, source_dirs)
    summary["disco"] = _disk_info(db_path)
    summary["registro"] = {"pasta_informada": log_dir is not None}
    summary["gerado_em"] = _now().strftime("%Y-%m-%d %H:%M:%S")
    return summary


def _log_tail(log_dir):
    if log_dir is None:
        return ""
    directory = Path(log_dir)
    lines = []
    for suffix in (".3", ".2", ".1", ""):
        path = directory / f"{applog.LOG_NAME}{suffix}"
        try:
            lines.extend(path.read_text(encoding="utf-8", errors="replace").splitlines())
        except OSError:
            continue
    return "\n".join(applog.sanitize(line) for line in lines[-LOG_LINES:]) + "\n"


def _create_exclusive(out_dir, stamp):
    number = 1
    while True:
        suffix = "" if number == 1 else f"-{number}"
        target = out_dir / f"fotolote-diagnostico-{stamp}{suffix}.zip"
        try:
            return target, open(target, "xb")
        except FileExistsError:
            number += 1


def build_package(*, db_path, cache_dir, log_dir, out_dir):
    """Write a new diagnostic zip into `out_dir` (never over an existing file)."""
    out = Path(out_dir)
    _, source_dirs = _inspect_db(db_path)
    for source in source_dirs:
        if Path(source).exists():
            try:
                validate_outside_source(out, source)
            except ValueError:
                raise ValueError(
                    "Escolha uma pasta fora das pastas de fotos para salvar o diagnóstico."
                ) from None
    summary = collect(db_path, cache_dir, log_dir)
    out.mkdir(parents=True, exist_ok=True)
    target, handle = _create_exclusive(out, _now().strftime("%Y%m%d-%H%M%S"))
    with handle, zipfile.ZipFile(handle, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("resumo.json", json.dumps(summary, ensure_ascii=False, indent=2))
        bundle.writestr("LEIA.txt", LEIA_TEXT)
        bundle.writestr("registro.txt", _log_tail(log_dir))
    return target


__all__ = ["APP_VERSION", "build_package", "collect"]
