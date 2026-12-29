"""Local loopback-only HTTP review server (`127.0.0.1`) with per-process token protection."""

import argparse
import errno
import http.cookies
import io
import json
import math
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import unicodedata
import webbrowser
from contextlib import closing, contextmanager, suppress
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer
from urllib.parse import parse_qs, urlparse

from . import (
    alerts,
    applog,
    archive,
    closeup,
    export,
    folderpicker,
    frozen,
    geometry,
    learner,
    learnstore,
    opening,
    power,
    presets,
    preview,
    # F31-BEGIN
    regroup,
    # F31-END
    session,
    tone,
    update,
    vez,
)
from . import queue as fila
from .color import SRGB
from .selection import SelectionRefused

STATIC_DIR = frozen.static_dir()
# SCREEN-PARTS-BEGIN: the script and the sheet of the screen are kept in parts and served whole.
# The order is the order of the code and of the cascade. A new part is listed here too.
SCREEN_PARTS = {
    "app.js": (
        "js",
        (
            "04-base.js",
            "08-aprendizado.js",
            "12-salvamento.js",
            "16-imagens.js",
            "18-motor-grafico.js",
            "20-grupos-e-foto.js",
            "24-tira-e-paineis.js",
            "28-ajuste-guardado.js",
            "32-visao-geral.js",
            "36-grade.js",
            "40-gravar.js",
            "44-fila.js",
            "48-pasta-movida.js",
            "52-copia-e-restauracao.js",
            "56-parecidas.js",
            "60-meus-ensaios.js",
            "64-abrir-pasta.js",
            "68-controles-e-modelos.js",
            "70-meus-modelos.js",
            "72-cortar.js",
            "76-juntar-grupos.js",
            "80-zoom.js",
            "84-detalhe.js",
            "86-ajuste-por-tecla.js",
            "88-teclado-e-inicio.js",
        ),
    ),
    "styles.css": (
        "css",
        (
            "10-base.css",
            "20-cartoes-e-gravar.css",
            "30-fila-e-parecidas.css",
            "40-bancada.css",
            "50-visao-geral.css",
            "60-passos-1-e-4.css",
            "70-zoom-e-corte.css",
            "80-abrir-e-ensaios.css",
            "90-detalhe-e-janelas.css",
        ),
    ),
}


def static_asset(asset):
    """One file of the screen: the listed parts, never half of them; other files do not count."""
    folder, names = SCREEN_PARTS[asset]
    missing = [name for name in names if not (STATIC_DIR / folder / name).is_file()]
    if missing:
        raise RuntimeError(
            f"A tela do programa está incompleta ({', '.join(missing)}). "
            "Instale o Fotolote de novo."
        )
    return b"".join((STATIC_DIR / folder / name).read_bytes() for name in names)


# SCREEN-PARTS-END
ALLOWED_HOST_NAMES = {"127.0.0.1", "localhost"}
COOKIE_NAME = "fotolote_local"
HANDLED_API_ERRORS = (ValueError, FileNotFoundError, OSError, sqlite3.Error)


EXPORT_THREAD_PREFIX = "fotolote-export"
EXPORT_JOIN_SECONDS = 20.0
EXPORT_GENERIC_ERROR = (
    "A gravação foi interrompida por um problema inesperado. "
    "Confira o destino e clique em Continuar para tentar de novo."
)
EXPORT_NO_SPACE = (
    "Não há espaço livre suficiente no destino para esta gravação. "
    "Libere espaço ou escolha outro destino."
)
EXPORT_NO_APPROVED = "Não há fotos para gravar: todas ficaram de fora ou não puderam ser lidas."
PAUSE_TEXTS = {
    export.PAUSE_FULL: "O disco está cheio. Libere espaço e clique em Continuar.",
    export.PAUSE_GONE: (
        "Não foi possível encontrar o destino. Reconecte o pen drive ou o disco e clique em Continuar."
    ),
    export.PAUSE_USER: "Gravação pausada. Clique em Continuar quando quiser.",
    export.PAUSE_LEASE: "Outra janela do programa assumiu esta gravação. Clique em Continuar para retomar.",
}
PAUSE_INTERRUPTED = (
    "A gravação foi interrompida antes de terminar. Clique em Continuar para seguir de onde parou."
)
INTERNAL_REASONS = {export.RESERVING, export.RESERVED}
FAILURE_FALLBACK = "não foi possível gravar esta foto"


class ExportBusy(Exception):
    """Request conflicts with the current export state (HTTP 409); message is user-facing."""


def format_bytes(count):
    """Human-readable size in Brazilian Portuguese (decimal comma)."""
    value, unit = float(max(0, int(count))), 0
    units = ("B", "KB", "MB", "GB", "TB")
    while value >= 1024 and unit < len(units) - 1:
        value /= 1024
        unit += 1
    if unit == 0:
        return f"{int(value)} B"
    text = f"{value:.1f}" if value < 10 else f"{value:.0f}"
    return f"{text.replace('.', ',')} {units[unit]}"


BUSY_RECORDING_TEXT = "Há uma gravação em andamento. Espere terminar e tente de novo."
BUSY_QUEUE_TEXT = (
    "Há ensaios na fila de gravação. Espere a fila terminar ou tire o ensaio dela e tente de novo."
)
ARCHIVE_GENERIC_TEXT = "Não foi possível concluir esta operação. Confira a pasta e tente de novo."
# F34-BEGIN
COPY_FILE_TEXT = "Escolha o arquivo da cópia dos ajustes."
COPY_BUSY_TEXT = (
    "Não foi possível ler os ajustes para a cópia. Feche outras janelas do programa e "
    "tente de novo. Nenhum arquivo foi criado."
)
COPY_NOT_NOTED_TEXT = (
    "A cópia dos ajustes foi criada e conferida, mas não consegui anotar isso no programa. "
    "O arquivo está na pasta que você escolheu."
)
CACHE_UNKNOWN_TEXT = "Não foi possível medir o espaço das prévias agora."
CACHE_CLOSED_TEXT = "Não foi possível abrir a pasta das prévias. Nada foi apagado."
# F34-END
FOLDER_TEXT = "Informe o caminho completo da pasta."
UNEXPECTED = (TypeError, AttributeError, KeyError)
CROP_MIN_SIDE, CROP_MAX_SIDE = 64, 1600  # DETALHE: the piece shown at 100%
CROP_REFUSED_TEXT = "Pedido de visualização a 100% inválido."
CROP_FAILED_TEXT = "Não foi possível mostrar esta foto a 100%."
BAD_BODY_TEXT = "Dados enviados são inválidos."
REQUEST_DIGITS = 18  # F50: longer whole numbers only come from a malformed request


def _request_int(text):
    if len(text) > REQUEST_DIGITS:
        raise ValueError(BAD_BODY_TEXT)
    return int(text)


def _request_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(BAD_BODY_TEXT)
    return value


PREVIEW_FAILED_TEXT = "Não foi possível montar a prévia desta foto."
UNREACHABLE_TEXT = (
    "Não foi possível ler esta foto na pasta. Confira se o disco continua ligado e tente de novo."
)
PROGRAM_FOLDER_TEXT = "Esta pasta guarda os dados do Fotolote. Escolha a pasta onde estão as fotos."


@contextmanager
def _saying_why(failed):
    """F50: a picture that cannot be shown says why, never with a path or a trace."""
    try:
        yield
    except (SelectionRefused, geometry.GeometryError):
        raise
    except OSError:
        raise SelectionRefused(UNREACHABLE_TEXT) from None
    except Exception:  # noqa: BLE001 - any decoder error (rawpy's are not ValueError)
        raise SelectionRefused(failed) from None


PROFILE_CHOICES = "Escolha Pen Drive, Banlek, Prova com marca ou Impressão."
PASSAGE_LIMIT = f"Escolha de 1 a {export.MAX_DESTINATIONS} destinos para a gravação."
SUMMARY_KEYS = ("total", "exportadas", "a_exportar", "pendentes", "falhas", "versoes_anteriores")
# L05 (F24 + F25): overview, selection, approve the ready ones, autosave, thumbnail, alerts
L05_ROUTE = re.compile(
    r"/api/sessions/([A-Za-z0-9_]+)/(overview|approve-ready|left-out|retry-read|"
    r"(?:selection|all)/(?:preview-apply|apply)|"
    r"photos/([A-Za-z0-9_]+)/(thumb|autosave|retry-read))"
)
# F33-BEGIN: actions on a session whose failed write is told as "not saved"
SAVE_ROUTE = re.compile(
    r"/api/sessions/[A-Za-z0-9_]+/(?:"
    r"photos/[A-Za-z0-9_]+/(?:controls|autosave|left-out|follow-group|approval|geometry|"
    r"retry-read)|"
    r"left-out|approve-ready|retry-read|(?:selection|all)/apply|undo|redo-automatic|"
    r"relink/apply|groups/(?:merge|split|[A-Za-z0-9_]+/(?:apply|geometry/accept-safe))|"
    r"learning/offer/apply|"  # F09
    r"clock|"  # RELOGIO
    # F31-BEGIN
    r"regroup/apply|"
    # F31-END
    r"stacks/[A-Za-z0-9_]+/(?:choose|keep-all)|"
    r"presets(?:/(?:import|retirar)|/[A-Za-z0-9_]+/(?:duplicate|favorite|remove|apply|photo|update))?"
    r")|/api/library/[A-Za-z0-9_]+/(?:hide|place)"
)
LIBRARY_ROUTE = re.compile(r"/api/library/([A-Za-z0-9_]+)/(open|hide|place)")
SAVE_FAILED_TEXT = (
    "Não foi possível salvar. Feche outras janelas do programa e clique em Tentar novamente."
)
ALREADY_SAVED_TEXT = "A mudança foi salva, mas não consegui atualizar a tela. Recarregue a página."
SAVE_FULL_TEXT = (
    "Não foi possível salvar: o disco deste computador está cheio. "
    "Libere espaço e clique em Tentar novamente."
)
# F33-END
THUMB_SITES = ("same-origin", "none")  # Sec-Fetch-Site values a thumbnail is served to
THUMB_FAILED_TEXT = "Não foi possível montar a miniatura desta foto."
L05_THUMB_ROUTE = re.compile(r"/api/sessions/[A-Za-z0-9_]+/photos/[A-Za-z0-9_]+/thumb")


# F09-BEGIN: what was learned from her corrections
LEARNING_ROUTE = re.compile(
    r"/api/sessions/([A-Za-z0-9_]+)/(?:photos/([A-Za-z0-9_]+)/seen|"
    r"learning/offer(/preview|/apply)?)"
)
LEARNING_WAIT_SECONDS = 5.0  # before editing a new folder; the training goes on after it
LEARNING_STALE_TEXT = "Alguma foto mudou desde a prévia. Veja como fica de novo."
LEARNING_UNKNOWN_TEXT = "Ainda não dá para saber se você tem corrigido menos."


LEARNING_UNREADABLE_TEXT = (
    "O que o programa tinha aprendido não pôde ser lido. A edição automática segue como "
    "sempre até ele aprender de novo."
)


def learning_text(sessions, using, unreadable=False):
    if unreadable:
        return LEARNING_UNREADABLE_TEXT
    if not sessions:
        return (
            "O programa ainda não aprendeu com nenhum ensaio. Conforme você corrige as fotos, "
            "ele vai aprendendo o seu jeito."
        )
    seen = "1 ensaio" if sessions == 1 else f"{sessions} ensaios"
    if using:
        return (
            f"O programa já aprendeu com {seen}. A edição automática de ensaios novos usa o "
            "que ele aprendeu."
        )
    return (
        f"O programa já acompanhou {seen}, mas ainda não encontrou um padrão seguro para usar. "
        "A edição automática segue como sempre."
    )


def learning_corrections_text(before, now):
    """Corrected photos per 100, in the first and in the most recent sessions."""
    if before is None or now is None:
        return LEARNING_UNKNOWN_TEXT
    old, new = round(before), round(now)
    if abs(new - old) <= 1:
        return f"Você tem corrigido mais ou menos a mesma quantidade: {new} em cada 100 fotos que você viu ou gravou."
    trend = "menos" if new < old else "mais"
    return (
        f"Nos ensaios mais recentes você tem corrigido {trend} fotos: {new} em cada 100 "
        f"que você viu ou gravou, "
        f"contra {old} nos primeiros."
    )


def learning_status(db_path):
    """The read-only screen: never creates or changes the database."""
    found = {"ensaios": 0, "usando": False, "antes": None, "agora": None, "ilegivel": False}
    db_file = Path(db_path).absolute()
    if db_file.is_file():
        with closing(sqlite3.connect(f"{db_file.as_uri()}?mode=ro", uri=True)) as conn:
            if conn.execute("PRAGMA user_version").fetchone()[0] == session.SCHEMA_VERSION:
                found = learnstore.summary(conn)
    return {
        "ensaios": found["ensaios"],
        "usando": found["usando"],
        "texto": learning_text(found["ensaios"], found["usando"], found["ilegivel"]),
        "correcoes": learning_corrections_text(found["antes"], found["agora"]),
    }


# F09-END


def _parse_line(raw):
    dest = raw.get("destino")
    if not isinstance(dest, str) or not dest.strip():
        raise export.ExportError("Informe a pasta onde as fotos prontas serão gravadas.")
    if any(unicodedata.category(c) == "Cc" for c in dest):
        raise export.ExportError("Destino inválido: o caminho tem caracteres não permitidos.")
    dest = os.path.expanduser(dest.strip())
    if not os.path.isabs(dest):
        raise export.ExportError("Informe o caminho completo da pasta de destino.")
    profile = raw.get("perfil", "pen_drive")
    if not isinstance(profile, str) or profile not in export.PROFILES:
        raise export.ExportError(PROFILE_CHOICES)
    printing = raw.get("impressao", False)
    if not isinstance(printing, bool):
        raise export.ExportError("A opção de impressão em laboratório é inválida.")
    if printing and profile == export.PROVA:
        raise export.ExportError(export.PROVA_SRGB)
    return {"dest": dest, "profile": profile, "color_space": "adobe_rgb" if printing else "srgb"}


def parse_export_options(payload):
    """Validate the request body (old single form or new `destinos` list).

    Returns {"lines": [{"dest", "profile", "color_space"}], "multi": bool, "copyright",
    "creator"} plus the old flat keys (`dest`, `profile`, `color_space`) of the first line.
    Every refusal is an ExportError with a plain message.
    """
    if "destinos" in payload:
        raw_lines = payload["destinos"]
        if not isinstance(raw_lines, list) or not 1 <= len(raw_lines) <= export.MAX_DESTINATIONS:
            raise export.ExportError(PASSAGE_LIMIT)
        if not all(isinstance(raw, dict) for raw in raw_lines):
            raise export.ExportError("Uma das linhas de destino está inválida.")
        lines, multi = [_parse_line(raw) for raw in raw_lines], True
    else:
        lines, multi = [_parse_line(payload)], False
    texts = {}
    for key in ("copyright", "creator"):
        value = payload.get(key)
        if value is not None and not isinstance(value, str):
            raise export.ExportError("O texto informado é inválido.")
        texts[key] = value
    return {**lines[0], "lines": lines, "multi": multi, **texts}


def estimate_text(photos, approved, needed, free, fits):
    if approved == 0:
        return "Nenhuma foto para gravar: todas ficaram de fora ou não puderam ser lidas."
    if photos == 0:
        return "Todas as fotos já estão gravadas neste destino."
    count = f"{photos} foto" if photos == 1 else f"{photos} fotos"
    if not fits:
        return (
            f"Não há espaço suficiente: são necessários cerca de {format_bytes(needed)} "
            f"e há só {format_bytes(free)} livres. Libere espaço ou escolha outro destino."
        )
    verb = "Será gravada" if photos == 1 else "Serão gravadas"
    return f"{verb} {count}, cerca de {format_bytes(needed)}. Há {format_bytes(free)} livres."


def _row_text(row, approved):
    if row["error"]:
        return row["error"]
    if not row["fits"] and row["bytes_estimated"] <= row["bytes_free"]:
        return (
            "Este destino divide o disco com outro destino e, somados, precisam de mais "
            f"espaço do que os {format_bytes(row['bytes_free'])} livres. "
            "Libere espaço ou escolha outro disco."
        )
    return estimate_text(
        row["photos"], approved, row["bytes_estimated"], row["bytes_free"], row["fits"]
    )


def _plural_pt(count, singular, plural):
    return f"{count} {singular if count == 1 else plural}"


def _label(profile):
    return export.PROFILES[profile]["label"]


def _empty_estimate(text):
    return {
        "fotos": 0,
        "aprovadas": 0,
        "bytes_estimados": 0,
        "bytes_livres": 0,
        "cabe": False,
        "texto": text,
        "erro": text,
        "destinos": [],
    }


class _Run:
    def __init__(self, base_batch=0, batch_id=None, lines=()):
        self.control = export.ExportControl()
        self.thread = None
        self.message = None
        self.base_batch = base_batch  # newest pass number before this run started
        self.batch_id = batch_id  # set when resuming a pass that already exists
        self.lines = list(lines)


class ExportManager:
    """Runs at most one export pass per session in a background thread; state lives in SQLite."""

    def __init__(self, render=None, disk_usage=None, join_seconds=EXPORT_JOIN_SECONDS):
        self.render = render
        self.disk_usage = disk_usage
        self.join_seconds = join_seconds
        self.diagnostics = {}  # session id -> exception type name only (for the diagnostic pack)
        self.finished = None  # F09: called when a recording ends
        self._lock = threading.Lock()
        self._runs = {}
        self._closing = False
        self.in_queue = lambda session_id: False  # the server tells: F50

    # -- checks shared by estimate / start / resume
    def _estimate(self, rev, opts):
        result = export.estimate(
            rev,
            opts["dest"],
            profile=opts["profile"],
            color_space=opts["color_space"],
            copyright=opts["copyright"],
            creator=opts["creator"],
            disk_usage=self.disk_usage,
        )
        approved = len(export.build_plan(rev)["items"])
        return result, approved

    def _estimate_many(self, rev, opts):
        result = export.estimate_multi(
            rev,
            opts["lines"],
            copyright=opts["copyright"],
            creator=opts["creator"],
            disk_usage=self.disk_usage,
        )
        return result, len(export.build_plan(rev)["items"])

    def estimate(self, rev, opts):
        if opts["multi"]:
            return self._estimate_response_many(rev, opts)
        result, approved = self._estimate(rev, opts)
        text = estimate_text(
            result["photos"],
            approved,
            result["bytes_estimated"],
            result["bytes_free"],
            result["fits"],
        )
        row = {
            "destino": opts["dest"],
            "perfil": opts["profile"],
            "rotulo": _label(opts["profile"]),
            "bytes_estimados": result["bytes_estimated"],
            "bytes_livres": result["bytes_free"],
            "cabe": result["fits"],
            "texto": text,
            "erro": None,
        }
        return {
            "fotos": result["photos"],
            "aprovadas": approved,
            "bytes_estimados": result["bytes_estimated"],
            "bytes_livres": result["bytes_free"],
            "cabe": result["fits"],
            "texto": text,
            "destinos": [row],
        }

    def _estimate_response_many(self, rev, opts):
        result, approved = self._estimate_many(rev, opts)
        rows = []
        for row, line in zip(result["destinos"], opts["lines"], strict=True):
            rows.append(
                {
                    "destino": row["dest"],
                    "perfil": line["profile"],
                    "rotulo": _label(line["profile"]),
                    "bytes_estimados": row["bytes_estimated"],
                    "bytes_livres": row["bytes_free"],
                    "cabe": row["fits"],
                    "texto": _row_text(row, approved),
                    "erro": row["error"],
                }
            )
        needed = result["bytes_estimated"]
        if result["error"]:
            text = result["error"]
        elif approved == 0:
            text = estimate_text(0, 0, 0, 0, True)
        elif result["photos"] == 0:
            text = "Todas as fotos já estão gravadas nestes destinos."
        elif not result["fits"]:
            text = next(r["texto"] for r in rows if not r["cabe"])
        else:
            count = _plural_pt(result["photos"], "foto", "fotos")
            places = _plural_pt(len(rows), "destino", "destinos")
            verb = "Será gravada" if result["photos"] == 1 else "Serão gravadas"
            text = f"{verb} {count} em {places}, cerca de {format_bytes(needed)} no total."
        response = {
            "fotos": result["photos"],
            "aprovadas": approved,
            "bytes_estimados": needed,
            "bytes_livres": min((r["bytes_livres"] for r in rows), default=0),
            "cabe": result["fits"],
            "texto": text,
            "destinos": rows,
        }
        if result["error"]:
            response["erro"] = result["error"]
        return response

    def _check(self, rev, opts):
        if opts["multi"] or len(opts["lines"]) > 1:
            result, approved = self._estimate_many(rev, opts)
            if approved == 0:
                raise export.ExportError(EXPORT_NO_APPROVED)
            if result["error"]:
                raise export.ExportError(result["error"])
            if any(row["photos"] and not row["fits"] for row in result["destinos"]):
                raise export.ExportError(EXPORT_NO_SPACE)
            return
        result, approved = self._estimate(rev, opts)
        if approved == 0:
            raise export.ExportError(EXPORT_NO_APPROVED)
        if result["photos"] and not result["fits"]:
            raise export.ExportError(EXPORT_NO_SPACE)

    # -- lifecycle
    def _is_alive(self, run):
        return run is not None and run.thread is not None and run.thread.is_alive()

    def _refuse_if_lease_alive(self, rev, resuming=False):
        wait = export.busy_wait_seconds(rev)
        if wait > 0:
            ending = "clique em Continuar" if resuming else "tente de novo"
            raise ExportBusy(
                "A gravação anterior foi interrompida há pouco. "
                f"Aguarde cerca de {wait} segundos e {ending}."
            )

    def _launch(self, rev, lines, texts, *, resuming=False, batch_id=None):
        sid = rev.session_id
        with self._lock:
            if self._closing:
                raise ExportBusy("O programa está sendo fechado.")
            if self._is_alive(self._runs.get(sid)):
                raise ExportBusy("Já há uma gravação em andamento para esta sessão.")
            self._refuse_if_lease_alive(rev, resuming)
            run = _Run(rev.export_new_batch() - 1, batch_id, lines)
            run.thread = threading.Thread(
                target=self._work,
                args=(rev, run, lines, texts, resuming),
                name=f"{EXPORT_THREAD_PREFIX}-{sid}",
            )
            self._runs[sid] = run
            run.thread.start()

    def _work(self, rev, run, lines, texts, resuming):
        try:
            if len(lines) == 1 and not resuming:
                line = lines[0]
                export.run_export(
                    rev,
                    line["dest"],
                    profile=line["profile"],
                    color_space=line["color_space"],
                    control=run.control,
                    render=self.render,
                    disk_usage=self.disk_usage,
                    **texts,
                )
            else:
                export.run_export_multi(
                    rev,
                    lines,
                    control=run.control,
                    render=self.render,
                    disk_usage=self.disk_usage,
                    **texts,
                )
            with suppress(Exception):  # F50: the count is only for the log
                jobs = rev.export_batch_jobs()
                applog.log_event(
                    "gravacao_terminada",
                    destinos=len(lines),
                    concluidos=sum(job["state"] == "concluida" for job in jobs[: len(lines)]),
                )
        except export.ExportError as exc:
            run.message = str(exc)  # includes BUSY_MESSAGE when another process holds the session
        except Exception as exc:  # noqa: BLE001 - never expose paths or tracebacks
            run.message = EXPORT_GENERIC_ERROR
            self.diagnostics[rev.session_id] = type(exc).__name__
        finally:
            if self.finished is not None:  # F09
                self.finished()

    def start(self, rev, opts):
        self._check(rev, opts)
        texts = {"copyright": opts["copyright"], "creator": opts["creator"]}
        self._launch(rev, opts["lines"], texts)
        return self.status(rev, started=True)

    def _leave_to_the_queue(self, rev):
        if self.in_queue(rev.session_id):
            raise ExportBusy("Esta gravação é da fila: use a fila para pausar ou cancelar.")

    def pause(self, rev):
        self._leave_to_the_queue(rev)
        with self._lock:
            run = self._runs.get(rev.session_id)
            if not self._is_alive(run):
                raise ExportBusy("Não há gravação em andamento para pausar.")
            run.control.pause()
        return self.status(rev)

    def resume(self, rev):
        self._leave_to_the_queue(rev)
        with self._lock:
            if self._is_alive(self._runs.get(rev.session_id)):
                raise ExportBusy("A gravação ainda está em andamento.")
        jobs = [j for j in rev.export_batch_jobs() if j["state"] in {"pausada", "em_andamento"}]
        if not jobs:
            raise ExportBusy("Não há gravação pausada para continuar.")
        lines = [
            {
                "dest": job["destination"],
                "profile": job["profile"],
                "color_space": job["color_space"],
                "job_id": job["id"],
                "batch_id": job["batch_id"],
                "batch_pos": job["batch_pos"],
            }
            for job in jobs
        ]
        opts = {
            "lines": lines,
            "multi": True,
            "copyright": jobs[0]["copyright"],
            "creator": jobs[0]["creator"],
        }
        self._check(rev, opts)
        self._launch(rev, lines, {}, resuming=True, batch_id=jobs[0]["batch_id"])
        return self.status(rev, started=True)

    def cancel(self, rev):
        self._leave_to_the_queue(rev)
        with self._lock:
            run = self._runs.get(rev.session_id)
            if self._is_alive(run):
                run.control.cancel()
            else:
                jobs = [
                    j for j in rev.export_batch_jobs() if j["state"] in {"pausada", "em_andamento"}
                ]
                if not jobs:
                    raise ExportBusy("Não há gravação para cancelar.")
                for job in jobs:
                    rev.export_set_job_state(job["id"], "cancelada", None)
        return self.status(rev)

    def shutdown(self, timeout=None):
        """Ask running exports to pause and wait; returns session ids whose thread is still alive."""
        timeout = self.join_seconds if timeout is None else timeout
        with self._lock:
            self._closing = True
            running = []
            for sid, run in self._runs.items():
                if self._is_alive(run):
                    run.control.pause()  # resumable: the job ends as paused, never cancelled
                    running.append((sid, run.thread))
        deadline = time.monotonic() + timeout
        for _sid, thread in running:
            thread.join(max(0.0, deadline - time.monotonic()))
        return {sid for sid, thread in running if thread.is_alive()}

    # -- reporting
    def _failures(self, rev, job):
        params = (job["profile"], job["color_space"], job["copyright"], job["creator"])
        _, rows = rev.export_plan_rows()
        current = {
            row["id"]: export.item_key(
                row["sha256"],
                row["current_revision_id"],
                export.engine_version(row["kind"]),
                *params,
            )
            for row in rows
            if row["readable"] and row["approval_status"] != "review"
        }
        failures = []
        for item in export.list_items(rev, job["id"]):
            if item["state"] != "falha" or current.get(item["source_id"]) != item["item_key"]:
                continue
            failures.append(self._failure(job, item))
        return failures

    @staticmethod
    def _failure(job, item):
        reason = item["reason"] or ""
        if reason in INTERNAL_REASONS or reason.startswith("erro inesperado"):
            reason = FAILURE_FALLBACK
        reason = reason or FAILURE_FALLBACK
        return {
            "nome": item["output_name"],
            "motivo": reason[:1].upper() + reason[1:],
            "rotulo": _label(job["profile"]),
        }

    @staticmethod
    def _resume_dict(summary):
        return {
            "total": summary["total"],
            "exportadas": summary["exported"],
            "a_exportar": summary["to_export"],
            "pendentes": summary["pending"],
            "falhas": summary["failed"],
            "versoes_anteriores": summary.get("obsolete", 0),
            "na_pasta_texto": summary.get("left_behind_text", ""),
            "texto": summary["text"],
        }

    def _destination_row(self, rev, job, alive, behind):
        estado, reason = job["state"], None
        if estado in {"em_andamento", "pausada"} and (estado == "pausada" or not alive):
            estado = "pausada"
            reason = PAUSE_TEXTS.get(job["pause_reason"], PAUSE_INTERRUPTED)
        elif estado not in {"em_andamento", "concluida", "cancelada"}:
            estado = "nenhuma"
        summary = self._resume_dict(export.summarize(rev, job["id"], behind))
        failures = self._failures(rev, job)
        changed = set()
        if not alive and estado in {"concluida", "cancelada"}:
            summary, failures, changed = self._delivered(rev, job, summary)
        return {
            "job": job["id"],
            "destino": job["destination"],
            "perfil": job["profile"],
            "rotulo": _label(job["profile"]),
            "impressao": job["color_space"] == "adobe_rgb",
            "estado": estado,
            "motivo_pausa": reason,
            "resumo": summary,
            "falhas": failures,
            "_mudaram": changed,  # taken out by `status`, which counts each photo once
        }

    def _delivered(self, rev, job, summary):
        """F50: what this finished recording did, told the same after any later adjustment.

        What became old since is said apart (`na_pasta_texto`) and what is left to record, by
        the button. A photo left out before the recording ended was not part of it.
        """
        latest, sent, written = {}, set(), set()
        for item in export.list_items(rev, job["id"]):  # oldest first
            latest[item["source_id"]] = item
            if item["state"] == "exportada":
                sent.add(item["source_id"])
                written.add((item["source_id"], item["item_key"]))
        params = (job["profile"], job["color_space"], job["copyright"], job["creator"])
        changed = set()  # delivered, and recording again would write something else
        _, rows = rev.export_plan_rows()
        counts = {"exportadas": 0, "a_exportar": 0, "pendentes": 0, "falhas": 0}
        failures = []
        for row in rows:
            item = latest.get(row["id"])
            left_out_then = (
                row["approval_status"] == "review"
                and row["approval_at"][:25] < job["updated_at"][:25]
            )
            if not row["readable"]:
                counts["falhas"] += 1
            elif item is None or left_out_then:
                counts["pendentes"] += 1
            elif item["state"] == "falha":
                counts["falhas"] += 1
                failures.append(self._failure(job, item))
            elif row["id"] in sent:
                counts["exportadas"] += 1
                if row["approval_status"] != "review":
                    version = export.engine_version(row["kind"])
                    key = export.item_key(
                        row["sha256"], row["current_revision_id"], version, *params
                    )
                    if (row["id"], key) not in written:
                        changed.add(row["id"])
            else:
                counts["a_exportar"] += 1
        total = len(rows)
        noun = "foto exportada" if total == 1 else "fotos exportadas"
        out = "deixada de fora" if counts["pendentes"] == 1 else "deixadas de fora"
        text = (
            f"{counts['exportadas']} de {total} {noun}; {counts['a_exportar']} ainda a gravar; "
            f"{counts['pendentes']} {out}; {counts['falhas']} com falha."
        )
        text = " ".join(filter(None, [text, summary["na_pasta_texto"]]))
        return {**summary, **counts, "texto": text}, failures, changed

    @staticmethod
    def _placeholder_rows(run):
        return [
            {
                "job": None,
                "destino": line["dest"],
                "perfil": line["profile"],
                "rotulo": _label(line["profile"]),
                "impressao": line["color_space"] == "adobe_rgb",
                "estado": "em_andamento",
                "motivo_pausa": None,
                "resumo": None,
                "falhas": [],
            }
            for line in run.lines
        ]

    @staticmethod
    def _passage_text(rows, phase, unreadable=0):
        done = [r for r in rows if r["estado"] == "concluida"]
        stopped = [r for r in rows if r["estado"] == "pausada"]
        failed = len({f["nome"] for r in rows for f in r["falhas"]})  # each photo once
        if phase == "concluida":
            text = f"Pronto! {_plural_pt(len(done), 'entrega gravada', 'entregas gravadas')}."
            if failed:
                text += f" {_plural_pt(failed, 'foto com falha', 'fotos com falha')}; veja abaixo."
            if unreadable:
                many = "fotos não puderam ser lidas"
                text += f" {_plural_pt(unreadable, 'foto não pôde ser lida', many)}."
            return text
        if phase == "pausada" and stopped:
            text = f"{_plural_pt(len(done), 'entrega pronta', 'entregas prontas')}. "
            verb = "parou" if len(stopped) == 1 else "pararam"
            text += f"{_plural_pt(len(stopped), 'entrega', 'entregas')} {verb}. "
            return text + (stopped[0]["motivo_pausa"] or PAUSE_INTERRUPTED)
        exported = sum(r["resumo"]["exportadas"] for r in rows)
        todo = sum(r["resumo"]["a_exportar"] for r in rows)
        places = _plural_pt(len(rows), "destino", "destinos")
        photos = "foto gravada" if exported + todo == 1 else "fotos gravadas"
        return f"{exported} de {exported + todo} {photos} em {places}."

    def status(self, rev, started=False):
        with self._lock:
            run = self._runs.get(rev.session_id)
            alive = self._is_alive(run)
        queued = not alive and self.in_queue(rev.session_id)
        jobs = rev.export_batch_jobs()
        pending_start = False
        if alive and run is not None:
            batch = jobs[0]["batch_id"] if jobs else None
            ours = batch is not None and (batch > run.base_batch or batch == run.batch_id)
            pending_start = not ours
        elif started and not jobs:
            pending_start = True
        behind = export.left_behind(rev)  # the same for every row: looked up once
        if pending_start and run is not None:
            rows = self._placeholder_rows(run)
        else:
            busy = alive or started or queued
            rows = [self._destination_row(rev, job, busy, behind) for job in jobs]
        if queued:  # F50: the queue is writing: nothing here is paused
            for row in rows:
                if row["estado"] == "pausada":
                    row.update(estado="em_andamento", motivo_pausa=None)
        if alive or started or queued:
            phase = "em_andamento"
        elif not rows:
            phase = "nenhuma"
        elif all(r["estado"] == "concluida" for r in rows):
            phase = "concluida"
        elif any(r["estado"] == "pausada" for r in rows):
            phase = "pausada"
        elif any(r["estado"] == "cancelada" for r in rows):
            phase = "cancelada"
        else:
            phase = "nenhuma"
        known = [r for r in rows if r["resumo"] is not None]
        if len(known) <= 1:
            summary = (
                known[0]["resumo"]
                if known
                else self._resume_dict(
                    export.summarize(rev, jobs[0]["id"] if jobs else None, behind)
                )
            )
        else:
            # F50: a photo that does not open counts once; a failed recording, per destination
            unreadable = max(0, min(r["resumo"]["falhas"] - len(r["falhas"]) for r in known))
            summary = {
                "total": known[0]["resumo"]["total"],
                "exportadas": sum(r["resumo"]["exportadas"] for r in known),
                "a_exportar": sum(r["resumo"]["a_exportar"] for r in known),
                "pendentes": known[0]["resumo"]["pendentes"],
                "falhas": unreadable + sum(len(r["falhas"]) for r in known),
                "versoes_anteriores": known[0]["resumo"]["versoes_anteriores"],
                "na_pasta_texto": known[0]["resumo"].get("na_pasta_texto", ""),
                "texto": self._passage_text(known, phase, unreadable),
            }
        # F50: what stopped in an earlier pass is only told, where the screen already writes
        stopped = [] if alive or started or queued else self._stopped_before(rev)
        if stopped:
            told = " ".join(filter(None, [summary.get("na_pasta_texto"), _stopped_text(stopped)]))
            summary = {**summary, "na_pasta_texto": told}
        changed = set().union(*(row.pop("_mudaram", set()) for row in rows))
        if changed:
            summary = {**summary, "mudaram": len(changed), "mudaram_texto": _changed_text(changed)}
        first = rows[0] if rows else None
        pause_reason = next(
            (r["motivo_pausa"] for r in rows if r["motivo_pausa"] and phase == "pausada"), None
        )
        return {
            "estado": phase,
            "pausando": bool(alive and run.control.pause_requested),
            "espera_segundos": 0 if alive or queued else export.busy_wait_seconds(rev),
            "na_fila": queued,
            "motivo_pausa": pause_reason,
            "mensagem": run.message if run and not alive else None,
            "job": first["job"] if first else None,
            "destino": first["destino"] if first else None,
            "perfil": first["perfil"] if first else None,
            "impressao": bool(first and first["impressao"]),
            "resumo": summary,
            "falhas": [f for r in rows for f in r["falhas"]],
            "destinos": rows,
            "paradas_antes": stopped,
        }

    @staticmethod
    def _stopped_before(rev):
        """Folder name (never the way to it) and profile of each one, without repeats."""
        found = []
        for job in rev.export_stopped_before():
            folder = Path(job["destination"])
            name = folder.name or folder.drive or "destino"
            item = {"destino": name, "rotulo": _label(job["profile"])}
            if item not in found:
                found.append(item)
        return found


def _changed_text(changed):
    count = _plural_pt(len(changed), "foto mudou", "fotos mudaram")
    return f"{count} depois desta gravação. Grave de novo para atualizar a entrega."


def _stopped_text(stopped):
    told = [f"A gravação em “{s['destino']}” ({s['rotulo']}) parou antes do fim." for s in stopped]
    again = "essa pasta" if len(stopped) == 1 else "cada pasta"
    return " ".join([*told, f"Para terminar, escolha {again} e grave de novo."])


# SERVIDOR-RAPIDO-BEGIN: opening a folder in the background (C4), newest draft wins (C5)
OPEN_STAGES = ("procurando", "lendo", "separando", "editando")
CHECK_STAGE = "conferindo"  # F33: continuing a session: the photos are checked
OPEN_WEIGHTS = {"procurando": 0.02, "lendo": 0.55, "separando": 0.08, "editando": 0.35}
OPEN_ENDED = ("concluido", "parado", "falhou")
OPEN_BUSY_TEXT = "Uma pasta já está sendo aberta. Aguarde terminar."
OPEN_CLOSING_TEXT = "O programa está sendo fechado."
OPEN_STOPPING_TEXT = "Parando…"
OPEN_STOPPED_TEXT = "Abertura cancelada. Nenhuma foto foi alterada."
OPEN_FAILED_TEXT = (
    "Não foi possível abrir esta pasta. Confira se as fotos continuam lá e tente de novo."
)
CHECK_FAILED_TEXT = "Não foi possível abrir este ensaio. Tente de novo."  # F33
OPEN_ESTIMATE_SECONDS = 15  # no time left is shown before this much time...
OPEN_ESTIMATE_PHOTOS = 10  # ...and this many photos read
OPEN_JOIN_SECONDS = 5.0
OPEN_KEEP_JOBS = 20
DRAFT_REPLACED_TEXT = "Prévia substituída."


class OpenBusy(Exception):
    """Another folder is being opened (HTTP 409); the message is user-facing."""


def _count(value):
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return None


class OpenJob:
    """State of one folder opening; changed only under the manager's lock."""

    def __init__(self, job_id, started, stage="procurando"):
        self.id = job_id
        self.started = started
        self.ended = None
        self.state = self.stage = stage
        self.done = self.total = self.read = self.photos = 0
        self.name = None
        self.session_id = None
        self.error = None
        self.cancel = threading.Event()
        self.thread = None

    def progress(self, stage, done, total, name):
        done, total = _count(done), _count(total)
        if (
            (stage not in OPEN_WEIGHTS and stage != CHECK_STAGE)
            or done is None
            or total is None
            or self.state in OPEN_ENDED
        ):
            return
        self.stage, self.done, self.total = stage, done, total
        self.name = None
        if isinstance(name, str):  # the file name only, never its folder
            self.name = re.split(r"[\\/]", name)[-1] or None
        if stage in ("lendo", CHECK_STAGE):
            self.read = max(self.read, done)
        elif stage != "procurando":
            self.read = max(self.read, total)  # past reading, every photo was read
        if self.state != "parando":
            self.state = stage

    def finish(self, state, now, *, session_id=None, photos=0, error=None):
        self.state, self.ended = state, now
        self.session_id, self.photos, self.error = session_id, photos, error
        self.name = None

    def fraction(self):
        if self.state == "concluido":
            return 1.0
        if self.stage == CHECK_STAGE:  # F33
            return round(min(1.0, self.done / self.total), 4) if self.total else 0.0
        index = OPEN_STAGES.index(self.stage)
        part = min(1.0, self.done / self.total) if self.total else 0.0
        before = sum(OPEN_WEIGHTS[stage] for stage in OPEN_STAGES[:index])
        return round(min(1.0, before + OPEN_WEIGHTS[self.stage] * part), 4)

    def text(self):
        if self.state == "procurando":
            return "Procurando as fotos na pasta…"
        if self.state == "lendo":
            return f"Lendo as fotos: {self.done} de {self.total}"
        if self.state == "separando":
            return "Separando por luz parecida…"
        if self.state == "editando":
            return f"Editando: {self.done} de {self.total}"
        if self.state == CHECK_STAGE:  # F33
            if not self.total:
                return "Conferindo as fotos do ensaio…"
            return f"Conferindo as fotos: {self.done} de {self.total}"
        if self.state == "concluido":
            if self.photos == 1:
                return "Pronto! 1 foto aberta."
            return f"Pronto! {self.photos} fotos abertas."
        if self.state == "parando":
            return OPEN_STOPPING_TEXT
        if self.state == "parado":
            return OPEN_STOPPED_TEXT
        return self.error or OPEN_FAILED_TEXT

    def view(self, now):
        elapsed = max(0.0, (self.ended if self.ended is not None else now) - self.started)
        fraction = self.fraction()
        left = None
        if self.state == "concluido":
            left = 0
        elif (
            self.state in (*OPEN_STAGES, CHECK_STAGE)
            and elapsed >= OPEN_ESTIMATE_SECONDS
            and self.read >= OPEN_ESTIMATE_PHOTOS
            and 0 < fraction < 1
        ):
            left = round(elapsed * (1 - fraction) / fraction)
        return {
            "trabalho": self.id,
            "estado": self.state,
            "texto": self.text(),
            "feitas": self.done,
            "total": self.total,
            "fracao": fraction,
            "segundos_passados": int(elapsed),
            "segundos_restantes": left,
            "foto_atual": self.name,
            "session_id": self.session_id,
            "erro": self.error,
        }


class OpenJobManager:
    """Opens one folder at a time in its own thread, never under the server lock."""

    def __init__(self, server, clock=time.monotonic, join_seconds=OPEN_JOIN_SECONDS):
        self.server = server
        self.clock = clock
        self.join_seconds = join_seconds
        self._lock = threading.Lock()
        self._jobs = {}
        self._current = None
        self._closing = False

    def start(self, source_dir, *, members=None, mode="pasta"):
        """Quick checks here (ValueError/OSError become a 400); the slow part in a thread."""
        src_path = self.server.check_source(source_dir)
        with self._lock:
            self._refuse_busy()
            job = self._new_job()
            return self._launch(job, self._work, (job, src_path, members, mode))

    # F33-BEGIN: "Continuar": one opening at a time, the same bar and the same cancel
    def _refuse_busy(self):
        if self._closing:
            raise OpenBusy(OPEN_CLOSING_TEXT)
        if self._current is not None and self._current.state not in OPEN_ENDED:
            raise OpenBusy(OPEN_BUSY_TEXT)

    def _new_job(self, stage="procurando"):
        job = OpenJob("a_" + secrets.token_hex(8), self.clock(), stage)
        for old in list(self._jobs)[: max(0, len(self._jobs) - OPEN_KEEP_JOBS + 1)]:
            if self._jobs[old] is not self._current:
                del self._jobs[old]
        self._jobs[job.id] = job
        return job

    def _launch(self, job, target, args):
        self._current = job
        job.thread = threading.Thread(target=target, args=args, name=f"fotolote-abrir-{job.id}")
        job.thread.daemon = True  # a stuck decoder never keeps the program from closing
        job.thread.start()
        return job.view(self.clock())

    def start_library(self, session_id):
        """(HTTP status, job view): 200 when the session is already open, 202 otherwise."""
        rev = self.server.loaded_session(session_id)
        if rev is not None:
            photos = rev.photo_count()
            self.server.make_current(rev)
            with self._lock:
                job = self._new_job(CHECK_STAGE)
                job.done = job.total = photos
                job.finish("concluido", self.clock(), session_id=session_id, photos=photos)
                return 200, job.view(self.clock())
        session.check_session(self.server.db_path, session_id)
        with self._lock:
            self._refuse_busy()
            job = self._new_job(CHECK_STAGE)
            return 202, self._launch(job, self._check, (job, session_id))

    def _check(self, job, session_id):
        def progress(stage, done, total, name):
            with self._lock:
                job.progress(stage, done, total, name)

        try:
            rev = self.server.get_session(session_id, progress=progress, cancel=job.cancel)
            photos = rev.photo_count()
            with self._lock:
                opening.stop_if(job.cancel)  # cancelled at the very end: not the open one
                self.server.set_current(rev)
            self.server.make_current(rev)
        except session.OpenCancelled:
            with self._lock:
                job.finish("parado", self.clock())
            return
        except Exception as exc:  # noqa: BLE001 - never expose paths or tracebacks
            applog.log_event("abertura_falhou", erro=type(exc).__name__)
            text = str(exc) if isinstance(exc, session.DatabaseTooNew) else CHECK_FAILED_TEXT
            with self._lock:
                job.finish("falhou", self.clock(), error=text)
            return
        applog.log_event("ensaio_aberto", fotos=photos)
        with self._lock:
            job.finish("concluido", self.clock(), session_id=session_id, photos=photos)

    # F33-END

    def _work(self, job, src_path, members=None, mode="pasta"):
        def progress(stage, done, total, name):
            with self._lock:
                job.progress(stage, done, total, name)

        try:
            # F09: learn from what is already there before editing; never more than this,
            # and the reading of old sessions stands still while this one opens
            with self.server.learner.hold():
                self.server.learner.wait(
                    LEARNING_WAIT_SECONDS, cancel=job.cancel, trained_only=True
                )
                created = session.create_session(
                    self.server.db_path,
                    src_path,
                    detector=self.server.detector,
                    progress=progress,
                    cancel=job.cancel,
                    members=members,
                    mode=mode,
                )
        except session.OpenCancelled:
            with self._lock:
                job.finish("parado", self.clock())
            return
        except Exception as exc:  # noqa: BLE001 - never expose paths or tracebacks
            applog.log_event("abertura_falhou", erro=type(exc).__name__)
            written = (session.DatabaseTooNew, SelectionRefused)  # sentences made for her
            text = str(exc) if isinstance(exc, written) else OPEN_FAILED_TEXT
            with self._lock:
                job.finish("falhou", self.clock(), error=text)
            return
        if not self.server.register_session(created):  # the program closed meanwhile
            with suppress(Exception):
                created.close()
            with self._lock:
                job.finish("parado", self.clock())
            return
        try:
            photos = len(created.get_state()["photos"])
        except Exception:  # noqa: BLE001 - the count is only for the sentence
            photos = job.total
        applog.log_event("ensaio_aberto", fotos=photos)
        with self._lock:
            job.finish("concluido", self.clock(), session_id=created.session_id, photos=photos)

    def status(self, job_id=None):
        """C4 state of a job (None if unknown); without an id, the current or last one."""
        with self._lock:
            job = self._current if job_id is None else self._jobs.get(job_id)
            return None if job is None else job.view(self.clock())

    def cancel(self, job_id):
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if job.state not in OPEN_ENDED:
                job.cancel.set()
                job.state = "parando"
            return job.view(self.clock())

    def shutdown(self, timeout=None):
        with self._lock:
            self._closing = True
            job = self._current
            if job is not None and job.state not in OPEN_ENDED:
                job.cancel.set()
                job.state = "parando"
        if job is not None and job.thread is not None:
            job.thread.join(self.join_seconds if timeout is None else timeout)


class DraftTurns:
    """Drafts of one photo are drawn one at a time; when her turn comes, an older one that
    a newer draft has replaced is answered without drawing anything."""

    def __init__(self):
        self._lock = threading.Lock()
        self._latest = {}
        self._turns = {}

    def latest(self, key):
        with self._lock:
            return self._latest.get(key, 0)

    def take(self, key):
        with self._lock:
            number = self._latest[key] = self._latest.get(key, 0) + 1
            return number, self._turns.setdefault(key, threading.Lock())


# SERVIDOR-RAPIDO-END


class FotoloteHTTPServer(ThreadingHTTPServer):
    # The overview asks for dozens of thumbnails at once: the default backlog of 5 pending
    # connections would refuse some of them while the others are being answered.
    request_queue_size = 128

    def server_bind(self):
        # HTTPServer asks the network for this computer's name, which nobody uses and may take
        # many seconds: the program would seem stuck while opening.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def __init__(
        self,
        server_address,
        handler_cls,
        *,
        db_path,
        cache_dir,
        token,
        detector=None,
        export_render=None,
        export_disk_usage=None,
        export_join_seconds=EXPORT_JOIN_SECONDS,
        folder_picker=None,
        archive_picker=None,
        diagnostics_builder=None,
        log_dir=None,
        diagnostics_dir=None,
        queue_options=None,
        listener=None,
    ):
        super().__init__(server_address, handler_cls, bind_and_activate=listener is None)
        if listener is not None:  # F85: the socket the launcher already has listening
            self.socket.close()
            self.socket = listener
            self.server_address = listener.getsockname()
            self.server_name, self.server_port = self.server_address[:2]
        from .selection import SelectionManager

        self.selections = SelectionManager()
        self.files_picker = folderpicker.pick_files
        self.folder_picker = folder_picker or folderpicker.pick_folder
        self.archive_picker = archive_picker or folderpicker.pick_archive  # F34
        self.picker_lock = threading.Lock()
        self.diagnostics_builder = diagnostics_builder
        self.log_dir = None if log_dir is None else Path(log_dir)
        self.exports = ExportManager(
            render=export_render, disk_usage=export_disk_usage, join_seconds=export_join_seconds
        )
        self.db_path = Path(db_path).absolute()
        self.cache_dir = Path(cache_dir).absolute()
        self.diagnostics_dir = (
            Path(diagnostics_dir) if diagnostics_dir else self.db_path.parent / "diagnosticos"
        )
        self.cache = preview.ProxyCache(cache_dir)
        self.cache.expire()  # F46: previews unused for 30 days leave by themselves
        self.token = token
        self.detector = alerts.YuNetFaceDetector() if detector is None else detector
        self._lock = threading.RLock()
        self._sessions = {}
        self._latest_session_id = None
        self._load_locks = {}  # F33: one load per session at a time
        # SERVIDOR-RAPIDO-BEGIN
        self._closed = False
        self.open_jobs = OpenJobManager(self)
        self.drafts = DraftTurns()
        self.crops = DraftTurns()  # DETALHE: the 100% view has a queue of its own
        # SERVIDOR-RAPIDO-END
        options = {
            "render": export_render,
            "disk_usage": export_disk_usage,
            "cache_dir": self.cache_dir,
            "keep_awake": power.KeepAwake(),
            **(queue_options or {}),
        }
        self.queue_timeout = export_join_seconds
        self.relinks = archive.RelinkManager(is_busy=self.busy_reason, cache_dir=self.cache_dir)
        self.stacks = session.StackManager(busy=self.recording)
        # F31-BEGIN
        self.regroups = regroup.RegroupManager()
        # F31-END
        self.restores = archive.RestoreManager(  # F34: never the open one by itself
            self.create_hidden_session, cache_dir=self.cache_dir, publish=self.publish_restored
        )
        # F09-BEGIN: learning in the background; a finished recording asks for it
        self.learner = learner.Learner(self.db_path, detector=self.detector)
        self.exports.finished = self._learn
        record = options.get("export_fn") or export.run_export_multi

        def record_then_learn(*args, **kwargs):
            try:
                return record(*args, **kwargs)
            finally:
                self._learn()

        options["export_fn"] = record_then_learn
        # F09-END
        self.queue = fila.QueueRunner(fila.QueueStore(self.db_path), self.get_session, **options)
        with suppress(Exception):  # a damaged queue never keeps the program from opening
            self.queue.recover()
        self.exports.in_queue = self._queue_records
        if self.db_path.is_file():  # F09
            self._learn()

    def _learn(self):  # F09
        self.learner.request()

    @property
    def base_url(self):
        return f"http://127.0.0.1:{self.server_port}"

    def handle_error(self, request, client_address):
        """Never print stack traces or local file paths to stderr on client/request errors."""
        return

    # F33-BEGIN: a session is read from disk without holding the server lock
    def loaded_session(self, session_id):
        with self._lock:
            return self._sessions.get(session_id)

    def set_current(self, rev):
        with self._lock:
            self._latest_session_id = rev.session_id

    def make_current(self, rev):
        """The session she is working on; also the most recently used one of the list."""
        self.set_current(rev)
        try:
            rev.touch()
        except sqlite3.Error as exc:  # opening never fails because of the date of last use
            applog.log_event("ultimo_uso_falhou", erro=type(exc).__name__)
        self.stacks.prepare(rev)  # F49: look-alikes ready without a click
        self._find_faces(rev)  # FACES: a session made before them

    def _find_faces(self, rev):  # FACES: then the look-alikes are measured with the boxes
        rev.start_face_search(busy=self.recording, after=lambda: self.stacks.refresh(rev))

    def current_session_id(self):
        with self._lock:
            latest = self._latest_session_id
            return latest if latest in self._sessions else None

    def get_session(self, session_id=None, *, progress=None, cancel=None):
        """Reading a session never changes which one is open, except with no id at all."""
        with self._lock:
            target = session_id or self._latest_session_id
            if target and target in self._sessions:
                return self._sessions[target]
        if session_id is None:
            target = session.latest_session_id(self.db_path)
        with self._lock:
            turn = self._load_locks.setdefault(target, threading.Lock())
        while not turn.acquire(timeout=0.1):
            opening.stop_if(cancel)
        try:
            rev = self.loaded_session(target)
            if rev is None:
                rev = session.load_session(
                    self.db_path, target, detector=self.detector, progress=progress, cancel=cancel
                )
                if not self.register_session(rev, current=False):
                    rev.close()
                    raise ValueError(OPEN_CLOSING_TEXT)
        finally:
            turn.release()
        if session_id is None:
            with self._lock:
                if self._latest_session_id not in self._sessions:
                    self._latest_session_id = rev.session_id
        return rev

    # F33-END

    # SERVIDOR-RAPIDO-BEGIN: the slow part of opening never holds the server lock
    def check_source(self, source_dir):
        """Quick refusals before any photo is read (ValueError/OSError, plain 400)."""
        src_path = Path(source_dir)
        try:
            preview.validate_outside_source(self.cache.cache_dir, src_path)
            preview.validate_outside_source(self.db_path, src_path)
        except ValueError as refused:
            if str(refused) != preview.OVERLAP_TEXT:
                raise
            raise SelectionRefused(PROGRAM_FOLDER_TEXT) from None
        return src_path

    def register_session(self, created, *, current=True):
        """Keep an opened session (`current`: it is the one open); False once closed."""
        with self._lock:
            if self._closed:
                return False
            self._sessions[created.session_id] = created
            if current:
                self._latest_session_id = created.session_id
        if current:
            self.stacks.prepare(created)  # F49: look-alikes ready without a click
        self._find_faces(created)  # FACES
        return True

    # F34-BEGIN: a restored session enters the server only once it is whole
    def create_hidden_session(self, source_dir, **scope):
        src_path = self.check_source(source_dir)
        return session.create_session(  # F09: the copy of the adjustments rules
            self.db_path, src_path, detector=self.detector, learn=False, **scope
        )

    def publish_restored(self, rev):
        if not self.register_session(rev, current=False):  # the program is closing
            rev.close()
            return
        self._learn()  # F58: the restore kept no automatic edit; measure it again

    # F34-END

    def open_new_session(self, source_dir, *, members=None, mode="pasta"):
        src_path = self.check_source(source_dir)
        with self.learner.hold():  # F09
            self.learner.wait(LEARNING_WAIT_SECONDS, trained_only=True)
            created = session.create_session(
                self.db_path, src_path, detector=self.detector, members=members, mode=mode
            )
        if not self.register_session(created):
            created.close()
            raise ValueError(OPEN_CLOSING_TEXT)
        return created

    # SERVIDOR-RAPIDO-END

    def _queue_records(self, session_id):
        try:
            entries = self.queue.store.all_entries()
        except (sqlite3.Error, OSError):
            return False
        return any(e["state"] == "gravando" and e["session_id"] == session_id for e in entries)

    def recording(self):
        """True while photos are being recorded: the look-alike preparation waits (F49)."""
        with self.exports._lock:
            runs = list(self.exports._runs.values())
        if any(self.exports._is_alive(run) for run in runs):
            return True
        try:
            return any(e["state"] == "gravando" for e in self.queue.store.all_entries())
        except (OSError, sqlite3.Error):
            return False

    def busy_reason(self, rev=None):
        """Plain text when a recording runs or waits (for `rev`, or anywhere when None)."""
        with self.exports._lock:
            runs = dict(self.exports._runs)
        for sid, run in runs.items():
            if (rev is None or sid == rev.session_id) and self.exports._is_alive(run):
                return BUSY_RECORDING_TEXT
        if rev is not None and export.busy_wait_seconds(rev) > 0:
            return BUSY_RECORDING_TEXT
        try:
            entries = self.queue.store.all_entries()
        except (OSError, sqlite3.Error):
            entries = []
        for entry in entries:
            if entry["state"] in {"gravando", "aguardando"} and (
                rev is None or entry["session_id"] == rev.session_id
            ):
                return BUSY_QUEUE_TEXT
        return None

    def server_close(self):
        self.learner.cancel()  # F09: first, so that nothing waits for it
        self.open_jobs.shutdown()  # SERVIDOR-RAPIDO: stop an opening before anything else
        self.stacks.shutdown()  # stop the look-alike search before any session is closed
        # F31-BEGIN
        self.regroups.shutdown()
        # F31-END
        self.relinks.shutdown()
        self.restores.shutdown()
        self.learner.shutdown()  # F09: never waits for the work
        self.cache.close()  # F84: no more bases made in the background
        busy = self.queue.shutdown(self.queue_timeout)
        busy = busy | self.exports.shutdown()
        with self._lock:
            self._closed = True  # SERVIDOR-RAPIDO: a late opening is closed, not registered
            for sid, rev in self._sessions.items():
                if sid not in busy:  # never close a connection under a still-running export
                    rev.close()
            self._sessions.clear()
        super().server_close()


class ReviewRequestHandler(BaseHTTPRequestHandler):
    server_version = "FotoloteLocal/1.0"

    def log_message(self, fmt, *args):
        return

    def _valid_host(self):
        host_header = (self.headers.get("Host") or "").strip()
        if not host_header:
            return False
        host_only = host_header.split(":", 1)[0].strip().lower()
        return host_only in ALLOWED_HOST_NAMES

    def _valid_origin(self):
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return True
        parsed = urlparse(origin)
        return (
            parsed.scheme in {"http", "https"}
            and (parsed.hostname or "").lower() in ALLOWED_HOST_NAMES
        )

    def _has_valid_header_token(self):
        provided = self.headers.get("X-Fotolote-Token", "")
        return bool(provided) and secrets.compare_digest(provided, self.server.token)

    def _has_valid_cookie_or_query_token(self, query_params):
        q_tok = (query_params.get("token") or [""])[0]
        if q_tok and secrets.compare_digest(q_tok, self.server.token):
            return True
        raw_cookie = self.headers.get("Cookie", "")
        if raw_cookie:
            jar = http.cookies.SimpleCookie()
            try:
                jar.load(raw_cookie)
            except http.cookies.CookieError:
                return False
            morsel = jar.get(COOKIE_NAME)
            if morsel and secrets.compare_digest(morsel.value, self.server.token):
                return True
        return False

    def _send_json(self, status_code, payload):
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, status_code, content_type, data, extra_headers=None):
        self.send_response(status_code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _send_open_job(self, view):  # SERVIDOR-RAPIDO
        if view is None:
            self._send_json(404, {"erro": "Não foi possível encontrar esta abertura de pasta."})
        else:
            self._send_json(200, view)

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length < 0 or length > 1_000_000:
            raise ValueError("Conteúdo da requisição fora do limite")
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(
                raw.decode("utf-8"),
                parse_int=_request_int,
                parse_float=_request_float,
                parse_constant=_request_float,
            )
        except RecursionError:  # F50: nested far deeper than any screen request
            raise ValueError("Formato de dados inválido") from None
        if type(data) is not dict:
            raise ValueError("Formato de dados inválido")
        return data

    def do_GET(self):
        self._discard_body()  # no GET uses one; left unread it may abort the connection
        if not self._valid_host():
            self._send_json(403, {"erro": "Origem local inválida."})
            return

        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path == "/favicon.ico":
            # The program icon for the window and the taskbar; nothing private, no token.
            self._send_bytes(
                200,
                "image/x-icon",
                (STATIC_DIR / "icone.ico").read_bytes(),
                extra_headers={"Cache-Control": "max-age=86400"},
            )
            return

        if path == "/":
            if not self._has_valid_cookie_or_query_token(query):
                self._send_json(403, {"erro": "Acesso local não autorizado."})
                return
            html_template = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
            rendered = html_template.replace("__CHAVE_SESSAO__", self.server.token)
            cookie = f"{COOKIE_NAME}={self.server.token}; HttpOnly; SameSite=Strict; Path=/"
            self._send_bytes(
                200,
                "text/html; charset=utf-8",
                rendered.encode("utf-8"),
                extra_headers={"Set-Cookie": cookie, "Cache-Control": "no-store"},
            )
            return

        if path in {"/static/styles.css", "/static/app.js"}:
            filename = path.rsplit("/", 1)[-1]
            ctype = (
                "text/css; charset=utf-8"
                if filename.endswith(".css")
                else "application/javascript; charset=utf-8"
            )
            content = static_asset(filename)
            self._send_bytes(200, ctype, content, extra_headers={"Cache-Control": "no-store"})
            return

        if path.startswith("/api/"):
            # the thumbnail alone also accepts the page cookie, so <img src> can load it
            by_cookie = L05_THUMB_ROUTE.fullmatch(path) and self._has_valid_cookie_or_query_token(
                {}
            )
            selection_image = re.fullmatch(r"/api/selection/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+", path)
            by_cookie = by_cookie or (
                selection_image and self._has_valid_cookie_or_query_token(query)
            )
            if not self._has_valid_header_token() and not by_cookie:
                self._send_json(403, {"erro": "Acesso local não autorizado."})
                return
            self._handle_api_get(path, query)
            return

        self._send_json(404, {"erro": "Endereço não encontrado."})

    def _discard_body(self):
        """Read and drop the body of a refused request: if it stays unread, Windows may drop
        the connection before the answer arrives (WinError 10053). Bodies over the limit are
        left alone and the connection is closed anyway."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return
        if 0 < length <= 1_000_000:
            self.rfile.read(length)

    def do_POST(self):
        if not self._valid_host() or not self._valid_origin():
            self._discard_body()
            self._send_json(403, {"erro": "Origem local inválida."})
            return

        parsed = urlparse(self.path)
        path = parsed.path
        if not path.startswith("/api/") or not self._has_valid_header_token():
            self._discard_body()
            self._send_json(403, {"erro": "Acesso local não autorizado."})
            return

        try:
            payload = self._read_json_body()
        except (ValueError, UnicodeDecodeError):
            self._send_json(400, {"erro": BAD_BODY_TEXT})
            return

        self._handle_api_post(path, payload)

    def _handle_api_get(self, path, query):
        try:
            match = re.fullmatch(r"/api/selection/([A-Za-z0-9_-]+)/([A-Za-z0-9_-]+)", path)
            if match:
                thumb = self.server.selections.thumbnail(*match.groups())
                if thumb is None:
                    self._send_json(404, {"erro": "Prévia indisponível."})
                else:
                    self._send_bytes(200, "image/jpeg", thumb)
                return
            if path == "/api/library":  # F33
                try:
                    items = session.list_library(self.server.db_path)
                except session.DatabaseTooNew as refused:
                    self._send_json(400, {"erro": str(refused)})
                    return
                self._send_json(200, {"aberta": self.server.current_session_id(), "ensaios": items})
                return
            if path == "/api/sessions/latest":
                try:
                    rev = self.server.get_session(None)
                except HANDLED_API_ERRORS:
                    self._send_json(200, {"session_id": None})
                    return
                self._send_json(200, rev.get_state())
                return

            if path == "/api/queue":
                self._send_json(200, self.server.queue.snapshot())
                return

            if path == "/api/learning":  # F09
                self._send_json(200, learning_status(self.server.db_path))
                return

            if self._handle_learning("GET", path, {}):  # F09
                return

            if path == "/api/presenca":  # PRESENCA: the page is still open
                self.server.last_page_seen = time.monotonic()
                self._send_json(200, {})
                return

            m_job = re.fullmatch(r"/api/open-jobs/([A-Za-z0-9_]+)", path)
            if m_job:  # SERVIDOR-RAPIDO: state of the folder being opened
                if m_job.group(1) == "atual":
                    self._send_json(200, self.server.open_jobs.status() or {"trabalho": None})
                else:
                    self._send_open_job(self.server.open_jobs.status(m_job.group(1)))
                return

            m_work = re.fullmatch(r"/api/sessions/([A-Za-z0-9_]+)/progress", path)
            if m_work:  # F47: the redo or adapt under way, in the shape of the opening's
                rev = self.server.get_session(m_work.group(1))
                self._send_json(200, rev.work_view() or {"estado": None})
                return

            if self._handle_update("GET", path, {}):  # F27
                return

            if self._handle_f20("GET", path, {}):
                return

            if self._handle_geometry("GET", path, {}):
                return

            if self._handle_stacks("GET", path, {}):
                return
            # F31-BEGIN
            if regroup.serve(self, "GET", path, {}):
                return
            # F31-END

            if self._handle_l05("GET", path, query, {}):
                return

            m_sess = re.fullmatch(r"/api/sessions/([A-Za-z0-9_]+)", path)
            if m_sess:
                rev = self.server.get_session(m_sess.group(1))
                self._send_json(200, rev.get_state())
                return

            m_size = re.fullmatch(
                r"/api/sessions/([A-Za-z0-9_]+)/photos/([A-Za-z0-9_]+)/tamanho", path
            )
            if m_size:
                self._handle_size(*m_size.groups())
                return

            m_prev = re.fullmatch(r"/api/sessions/([A-Za-z0-9_]+)/preview/([A-Za-z0-9_]+)", path)
            if m_prev:
                sid, source_id = m_prev.group(1), m_prev.group(2)
                vez.marcar()  # F84: the screen goes first
                variant = (query.get("variant") or ["after"])[0]
                asked_size = (query.get("size") or [None])[0]
                if asked_size not in (None, "detalhe"):
                    self._send_json(400, {"erro": "Tamanho de prévia inválido."})
                    return
                rev = self.server.get_session(sid)
                info = rev.get_source_for_preview(source_id)
                if "rev" in query and query["rev"] != [str(info["recipe_revision_id"])]:
                    self._send_json(409, {"erro": "A foto mudou. Recarregue a página."})
                    return
                # SERVIDOR-RAPIDO: every preview is decoded outside the server lock (the cache
                # has one short lock per file and limits the decodings), like the thumbnails,
                # so the before and after of a photo are made side by side.
                with _saying_why(PREVIEW_FAILED_TEXT):
                    self._check_unchanged(info)
                    _, jpeg_bytes = self.server.cache.read_preview(
                        info["source_dir"],
                        info["rel_path"],
                        info["kind"],
                        info["sha256"],
                        controls=info["controls"],
                        variant=variant,
                        size=None if asked_size is None else preview.DETAIL_SIZE,
                        prepare=True,
                    )
                self._send_bytes(
                    200,
                    "image/jpeg",
                    jpeg_bytes,
                    extra_headers={"Cache-Control": "no-store"},
                )
                return

            m_export = re.fullmatch(r"/api/sessions/([A-Za-z0-9_]+)/export", path)
            if m_export:
                rev = self.server.get_session(m_export.group(1))
                self._send_json(200, self.server.exports.status(rev))
                return

            m_presets = re.fullmatch(r"/api/sessions/([A-Za-z0-9_]+)/presets", path)
            if m_presets:
                rev = self.server.get_session(m_presets.group(1))
                self._send_json(200, rev.list_presets())
                return

            m_preset_export = re.fullmatch(
                r"/api/sessions/([A-Za-z0-9_]+)/presets/([A-Za-z0-9_]+)/export", path
            )
            if m_preset_export:
                rev = self.server.get_session(m_preset_export.group(1))
                self._send_json(200, rev.export_preset(m_preset_export.group(2)))
                return

            self._send_json(404, {"erro": "Recurso não encontrado."})
        except presets.PresetNotFound as missing:
            self._send_json(404, {"erro": str(missing)})
        except presets.PresetError as refused:
            self._send_json(400, {"erro": str(refused)})
        except fila.QueueNotFound as missing:
            self._send_json(404, {"erro": str(missing)})
        except SelectionRefused as refused:  # written for her, never with a path
            self._send_json(400, {"erro": str(refused)})
        except HANDLED_API_ERRORS:
            self._send_json(400, {"erro": "Não foi possível carregar os dados solicitados."})

    def _handle_api_post(self, path, payload):
        self._committed_before = session.decisions_committed()  # F33
        try:
            # F32-BEGIN
            if path == "/api/selection":
                root = self.server.check_source(payload.get("source_dir", ""))
                self._send_json(200, self.server.selections.start(root))
                return
            if path == "/api/selection/files":
                with self.server.picker_lock:
                    files = self.server.files_picker()
                if not files:
                    self._send_json(200, {"cancelado": True})
                    return
                roots = {Path(p).parent.resolve() for p in files}
                if len(roots) != 1:
                    raise SelectionRefused("Escolha fotos de uma única pasta.")
                root = roots.pop()
                self.server.check_source(root)
                view = self.server.selections.start(root, [Path(p).name for p in files], "arquivos")
                self._send_json(200, view)
                return
            if path == "/api/selection/page":
                self._send_json(
                    200,
                    self.server.selections.page(
                        payload.get("token"), payload.get("offset", 0), payload.get("limit", 60)
                    ),
                )
                return
            if path == "/api/selection/cancel":
                self.server.selections.cancel(payload.get("token"))
                self._send_json(200, {"cancelado": True})
                return
            if path == "/api/selection/open":
                # F33-BEGIN: the same folder and photos: offer to continue instead
                fresh = payload.get("novo", False)
                if type(fresh) is not bool:
                    raise session.ReviewRefused(session.BAD_REQUEST_TEXT)
                if not fresh:
                    root, _, members = self.server.selections.peek(
                        payload.get("token"), payload.get("ids")
                    )
                    item = session.find_same_scope(self.server.db_path, root, members)
                    if item is not None:
                        self._send_json(200, {"ja_existe": item})
                        return
                # F33-END
                root, mode, members = self.server.selections.take(
                    payload.get("token"), payload.get("ids")
                )
                self._send_json(202, self.server.open_jobs.start(root, members=members, mode=mode))
                return
            # F32-END
            if path == "/api/sessions":
                source_dir = str(payload.get("source_dir") or "").strip()
                if not source_dir:
                    self._send_json(400, {"erro": "Informe o caminho da pasta de fotos."})
                    return
                if payload.get("esperar") is True:  # old synchronous answer (tests, CLI)
                    rev = self.server.open_new_session(source_dir)
                    self._send_json(201, rev.get_state())
                    return
                # SERVIDOR-RAPIDO: quick refusals here, the opening itself in the background
                try:
                    self._send_json(202, self.server.open_jobs.start(source_dir))
                except OpenBusy as busy:
                    self._send_json(409, {"erro": str(busy)})
                return

            m_job = re.fullmatch(r"/api/open-jobs/([A-Za-z0-9_]+)/cancel", path)
            if m_job:  # SERVIDOR-RAPIDO
                self._send_open_job(self.server.open_jobs.cancel(m_job.group(1)))
                return

            if path == "/api/pick-folder":
                self._handle_pick_folder()
                return
            if path == "/api/pick-archive":  # F34
                self._handle_pick(
                    self.server.archive_picker,
                    "Não foi possível abrir a janela de escolha. "
                    "Digite ou cole o caminho do arquivo no campo.",
                )
                return

            m_library = LIBRARY_ROUTE.fullmatch(path)
            if m_library:  # F33
                self._handle_library_post(*m_library.groups(), payload)
                return

            if self._handle_update("POST", path, payload):  # F27
                return

            if self._handle_f20("POST", path, payload):
                return

            if self._handle_geometry("POST", path, payload):
                return

            if self._handle_stacks("POST", path, payload):
                return
            # F31-BEGIN
            if regroup.serve(self, "POST", path, payload):
                return
            # F31-END

            if self._handle_learning("POST", path, payload):  # F09
                return

            if self._handle_l05("POST", path, {}, payload):
                return

            m_queue = re.fullmatch(
                r"/api/queue(?:/(start|pause|cancel|summary/dismiss)|/(\d{1,9})/(move|remove|retry))?",
                path,
            )
            if m_queue:
                self._handle_queue_post(
                    m_queue.group(1) or m_queue.group(3), m_queue.group(2), payload
                )
                return

            if path == "/api/shutdown":
                self._send_json(200, {"texto": "Programa encerrado. Pode fechar esta janela."})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return

            if path == "/api/diagnostics":
                self._handle_diagnostics()
                return

            m_white = re.fullmatch(  # CONTA-GOTAS
                r"/api/sessions/([A-Za-z0-9_]+)/photos/([A-Za-z0-9_]+)/white-point", path
            )
            if m_white:
                self._handle_white_point(m_white.group(1), m_white.group(2), payload)
                return

            m_face = re.fullmatch(  # CONTA-GOTAS
                r"/api/sessions/([A-Za-z0-9_]+)/photos/([A-Za-z0-9_]+)/face-light", path
            )
            if m_face:
                self._handle_face_light(m_face.group(1), m_face.group(2), payload)
                return

            m_crop = re.fullmatch(
                r"/api/sessions/([A-Za-z0-9_]+)/photos/([A-Za-z0-9_]+)/recorte", path
            )
            if m_crop:
                vez.marcar()
                self._handle_crop(m_crop.group(1), m_crop.group(2), payload)
                return

            m_close = re.fullmatch(  # DETALHE (F59)
                r"/api/sessions/([A-Za-z0-9_]+)/photos/([A-Za-z0-9_]+)/de-perto", path
            )
            if m_close:
                vez.marcar()  # asked when she compares
                self._handle_closeup(m_close.group(1), m_close.group(2), payload)
                return

            m_base = re.fullmatch(r"/api/sessions/([A-Za-z0-9_]+)/base/([A-Za-z0-9_]+)", path)
            if m_base:
                vez.marcar()
                self._handle_base(m_base.group(1), m_base.group(2), payload)
                return

            m_draft_prev = re.fullmatch(
                r"/api/sessions/([A-Za-z0-9_]+)/preview/([A-Za-z0-9_]+)", path
            )
            if m_draft_prev:
                sid, source_id = m_draft_prev.group(1), m_draft_prev.group(2)
                vez.marcar()
                rev = self.server.get_session(sid)
                info = rev.get_source_for_preview(
                    source_id, draft_controls=payload.get("controls") or {}
                )

                # SERVIDOR-RAPIDO: outside the server lock. Slider drafts (`ultimo_vale`) of a
                # photo go one at a time and, when her turn comes, an older draft a newer one
                # replaced is not drawn. Other previews on this route (the crop picture, the
                # preview of an alert fix) are always drawn (REPARO-RASCUNHO).
                light = payload.get("ultimo_vale") is True  # F46: the slider draft
                asked_size = payload.get("tamanho")
                if asked_size not in (None, "detalhe"):
                    self._send_json(400, {"erro": "Tamanho de prévia inválido."})
                    return

                def draw():
                    with _saying_why(PREVIEW_FAILED_TEXT):
                        self._check_unchanged(info)
                        return self.server.cache.read_preview(
                            info["source_dir"],
                            info["rel_path"],
                            info["kind"],
                            info["sha256"],
                            controls=info["controls"],
                            variant="after",
                            size=None if asked_size is None else preview.DETAIL_SIZE,
                            draft=light,
                        )[1]

                if light:
                    number, turn = self.server.drafts.take((sid, source_id))
                    with turn:
                        if number != self.server.drafts.latest((sid, source_id)):
                            self._send_json(409, {"erro": DRAFT_REPLACED_TEXT})
                            return
                        jpeg_bytes = draw()
                else:
                    jpeg_bytes = draw()
                self._send_bytes(
                    200,
                    "image/jpeg",
                    jpeg_bytes,
                    extra_headers={"Cache-Control": "no-store"},
                )
                return

            m_export = re.fullmatch(
                r"/api/sessions/([A-Za-z0-9_]+)/export(?:/(estimate|pause|resume|cancel))?", path
            )
            if m_export:
                self._handle_export_post(m_export.group(1), m_export.group(2), payload)
                return

            m_photo_ctrl = re.fullmatch(
                r"/api/sessions/([A-Za-z0-9_]+)/photos/([A-Za-z0-9_]+)/controls", path
            )
            if m_photo_ctrl:
                vez.marcar()
                rev = self.server.get_session(m_photo_ctrl.group(1))
                updated = rev.apply_individual_controls(
                    m_photo_ctrl.group(2), payload.get("controls") or {}
                )
                self._send_json(200, updated)
                return

            # F26: leave a photo out of the export / let an exception follow its group again
            m_f26 = re.fullmatch(
                r"/api/sessions/([A-Za-z0-9_]+)/photos/([A-Za-z0-9_]+)/(left-out|follow-group)",
                path,
            )
            if m_f26:
                rev = self.server.get_session(m_f26.group(1))
                revision = payload.get("recipe_revision_id")
                if revision is not None and (type(revision) is not int or revision <= 0):
                    raise session.ReviewRefused("Revisão inválida.")
                try:
                    if m_f26.group(3) == "left-out":
                        result = rev.set_left_out(
                            m_f26.group(2), payload.get("fora"), expected_revision=revision
                        )
                    else:
                        result = rev.follow_group_again(m_f26.group(2), expected_revision=revision)
                except session.RevisionConflict:
                    self._send_json(409, {"erro": "A foto mudou. Recarregue a página."})
                    return
                self._send_json(200, result)
                return

            m_photo_app = re.fullmatch(
                r"/api/sessions/([A-Za-z0-9_]+)/photos/([A-Za-z0-9_]+)/approval", path
            )
            if m_photo_app:
                rev = self.server.get_session(m_photo_app.group(1))
                revision = payload.get("recipe_revision_id")
                if type(revision) is not int or revision <= 0:
                    raise ValueError("Revisão inválida")
                try:
                    updated = rev.set_approval(
                        m_photo_app.group(2), payload.get("status"), expected_revision=revision
                    )
                except session.RevisionConflict:
                    self._send_json(409, {"erro": "A foto mudou. Recarregue a página."})
                    return
                self._send_json(200, updated)
                return

            m_grp_prev = re.fullmatch(
                r"/api/sessions/([A-Za-z0-9_]+)/groups/([A-Za-z0-9_]+)/preview-apply", path
            )
            if m_grp_prev:
                rev = self.server.get_session(m_grp_prev.group(1))
                mode, reference = self._group_apply_options(payload)
                reach = rev.preview_group_apply(
                    m_grp_prev.group(2),
                    payload.get("controls"),
                    mode=mode,
                    reference_source_id=reference,
                )
                self._send_json(200, reach)
                return

            m_grp_apply = re.fullmatch(
                r"/api/sessions/([A-Za-z0-9_]+)/groups/([A-Za-z0-9_]+)/apply", path
            )
            if m_grp_apply:
                rev = self.server.get_session(m_grp_apply.group(1))
                mode, reference = self._group_apply_options(payload)
                result = rev.apply_group_controls(
                    m_grp_apply.group(2),
                    payload.get("controls") if mode == "adaptar" else payload.get("controls") or {},
                    mode=mode,
                    reference_source_id=reference,
                )
                # copy mode keeps the exact old answer (the state); adapt mode wraps it
                self._send_json(200, result["state"] if mode == "copiar" else result)
                return

            m_merge = re.fullmatch(r"/api/sessions/([A-Za-z0-9_]+)/groups/merge", path)
            if m_merge:
                rev = self.server.get_session(m_merge.group(1))
                updated = rev.merge_groups(
                    str(payload.get("first_group_id") or ""),
                    str(payload.get("second_group_id") or ""),
                )
                self._send_json(200, updated)
                return

            m_split = re.fullmatch(r"/api/sessions/([A-Za-z0-9_]+)/groups/split", path)
            if m_split:
                rev = self.server.get_session(m_split.group(1))
                updated = rev.split_group(
                    str(payload.get("group_id") or ""),
                    str(payload.get("at_source_id") or ""),
                )
                self._send_json(200, updated)
                return

            m_preset = re.fullmatch(
                r"/api/sessions/([A-Za-z0-9_]+)/presets(?:/(import|retirar)|/([A-Za-z0-9_]+)/"
                r"(duplicate|favorite|remove|preview|apply|photo|update))?",
                path,
            )
            if m_preset:
                self._handle_preset_post(
                    m_preset.group(1),
                    m_preset.group(2) or m_preset.group(4),
                    m_preset.group(3),
                    payload,
                )
                return

            # RELOGIO-BEGIN
            m_clock = re.fullmatch(r"/api/sessions/([A-Za-z0-9_]+)/clock", path)
            if m_clock:  # F66: preview and apply "Mesmo momento"
                rev = self.server.get_session(m_clock.group(1))
                try:
                    found = regroup.clock(rev, payload.get("fotos"), payload.get("aplicar", False))
                except ValueError as refused:  # plain message written for the screen
                    self._send_json(400, {"erro": str(refused)})
                else:
                    self._send_json(200, found)
                return
            # RELOGIO-END

            m_undo = re.fullmatch(r"/api/sessions/([A-Za-z0-9_]+)/undo", path)
            if m_undo:
                rev = self.server.get_session(m_undo.group(1))
                self._send_json(200, rev.undo())
                return

            m_work = re.fullmatch(r"/api/sessions/([A-Za-z0-9_]+)/progress/cancel", path)
            if m_work:  # F47
                rev = self.server.get_session(m_work.group(1))
                self._send_json(200, rev.work_cancel() or {"estado": None})
                return

            m_redo = re.fullmatch(r"/api/sessions/([A-Za-z0-9_]+)/redo-automatic", path)
            if m_redo:  # F22: redo the first automatic edit on the photos nobody touched
                rev = self.server.get_session(m_redo.group(1))
                try:
                    self._send_json(200, rev.redo_automatic())
                except ValueError as refused:  # plain message written for the screen
                    self._send_json(400, {"erro": str(refused)})
                return

            m_timer = re.fullmatch(r"/api/sessions/([A-Za-z0-9_]+)/timer", path)
            if m_timer:
                rev = self.server.get_session(m_timer.group(1))
                active = rev.record_active_time(payload.get("step"), payload.get("seconds"))
                self._send_json(200, {"active_seconds": active})
                return

            self._send_json(404, {"erro": "Operação não encontrada."})
        except geometry.GeometryError as refused:
            self._send_json(400, {"erro": str(refused)})
        except presets.PresetNotFound as missing:
            self._send_json(404, {"erro": str(missing)})
        except presets.PresetError as refused:
            self._send_json(400, {"erro": str(refused)})
        except ExportBusy as busy:
            self._send_json(409, {"erro": str(busy)})
        except fila.QueueNotFound as missing:
            self._send_json(404, {"erro": str(missing)})
        except fila.QueueError as refused:
            self._send_json(400, {"erro": str(refused)})
        except export.ExportError as refused:
            code = 409 if str(refused) == export.BUSY_MESSAGE else 400
            self._send_json(code, {"erro": str(refused)})
        except session.OriginMissing as refused:  # L05: the photo folder is out of reach
            self._send_json(400, {"erro": str(refused)})
        except session.DatabaseTooNew as refused:  # F33
            self._send_json(400, {"erro": str(refused)})
        except SelectionRefused as refused:  # written for her, never with a path
            self._send_json(400, {"erro": str(refused)})
        except (OverflowError, RecursionError):  # F50: a value no screen would send
            self._send_json(400, {"erro": BAD_BODY_TEXT})
        except HANDLED_API_ERRORS as failure:
            if not self._save_failure(path, failure):
                self._send_json(400, {"erro": "Não foi possível concluir a operação solicitada."})

    # F33-BEGIN
    def _save_failure(self, path, failure):
        """503 "not saved" when an action on a session could not be written; False otherwise."""
        full = getattr(failure, "errno", None) == errno.ENOSPC or (
            getattr(failure, "sqlite_errorname", "") == "SQLITE_FULL"
        )
        if self.command != "POST" or not SAVE_ROUTE.fullmatch(path):
            return False
        disk = isinstance(failure, (sqlite3.Error, OSError))
        if disk and session.decisions_committed() > self._committed_before:
            # only the answer failed: "try again" would do it twice (two undos)
            applog.log_event("resposta_falhou_apos_gravar", erro=type(failure).__name__)
            self._send_json(500, {"erro": ALREADY_SAVED_TEXT, "ja_salvo": True})
            return True
        if not (isinstance(failure, sqlite3.Error) or full):
            return False
        applog.log_event("gravacao_falhou", erro=type(failure).__name__)
        text = SAVE_FULL_TEXT if full else SAVE_FAILED_TEXT
        self._send_json(503, {"erro": text, "nao_salvo": True})
        return True

    def _handle_library_post(self, sid, action, payload):
        db_path = self.server.db_path
        try:
            if action == "open":
                try:
                    status, view = self.server.open_jobs.start_library(sid)
                except OpenBusy as busy:
                    self._send_json(409, {"erro": str(busy)})
                    return
                self._send_json(status, view)
            elif action == "hide":
                session.set_library_hidden(db_path, sid, payload.get("oculto"))
                self._send_json(200, {"ensaios": session.list_library(db_path)})
            else:
                step, photo = payload.get("etapa"), payload.get("foto")
                rev = self.server.loaded_session(sid)
                if rev is None:
                    session.set_library_place(db_path, sid, step, photo)
                elif step is None:
                    raise session.ReviewRefused(session.BAD_PLACE_TEXT)
                else:
                    rev.touch(step, photo)
                self._send_json(200, {})
        except session.SessionNotFound as missing:
            self._send_json(404, {"erro": str(missing)})
        except (session.ReviewRefused, session.DatabaseTooNew) as refused:
            self._send_json(400, {"erro": str(refused)})

    # F33-END

    # ----------------------------------------------------- F07: straighten and crop

    @staticmethod
    def _geometry_args(payload):
        """Validated keyword arguments for `set_geometry`; plain Portuguese errors."""
        for key in ("usar_proposta", "limpar"):
            if key in payload and type(payload[key]) is not bool:
                raise ValueError("Pedido inválido: use verdadeiro ou falso.")
        rotate = payload.get("rotate_deg")
        if rotate is not None and (type(rotate) not in (int, float) or not math.isfinite(rotate)):
            raise ValueError("O giro deve ser um número.")
        crop = payload.get("crop")
        if crop is not None and (not isinstance(crop, list) or len(crop) != 4):
            raise ValueError("O corte deve ter quatro valores.")
        revision = payload.get("expected_revision")
        if revision is not None and (type(revision) is not int or revision <= 0):
            raise ValueError("Revisão inválida.")
        return {
            "usar_proposta": payload.get("usar_proposta", False),
            "limpar": payload.get("limpar", False),
            "rotate_deg": rotate,
            "crop": crop,
            "expected_revision": revision,
        }

    # F27-UPDATE-BEGIN
    def _handle_update(self, method, path, payload):
        """Serve /api/update*; returns False when `path` is not one of them."""
        self.server.last_page_seen = time.monotonic()  # heartbeat for the no-Edge idle exit
        answer = update.handle(getattr(self.server, "updater", None), method, path, payload)
        if answer is None:
            return False
        self._send_json(*answer)
        return True

    # F27-UPDATE-END

    def _handle_geometry(self, method, path, payload):
        """Serve the F07 routes; returns False when `path` is not one of them."""
        m_photo = re.fullmatch(
            r"/api/sessions/([A-Za-z0-9_]+)/photos/([A-Za-z0-9_]+)/geometry", path
        )
        m_group = re.fullmatch(
            r"/api/sessions/([A-Za-z0-9_]+)/groups/([A-Za-z0-9_]+)/geometry/"
            r"(preview-safe|accept-safe)",
            path,
        )
        if not (m_photo and method in {"GET", "POST"}) and not (m_group and method == "POST"):
            return False
        try:
            if m_photo and method == "GET":
                rev = self.server.get_session(m_photo.group(1))
                self._send_json(200, rev.get_geometry(m_photo.group(2)))
            elif m_photo:
                rev = self.server.get_session(m_photo.group(1))
                args = self._geometry_args(payload)
                self._send_json(200, rev.set_geometry(m_photo.group(2), **args))
            else:
                rev = self.server.get_session(m_group.group(1))
                if m_group.group(3) == "preview-safe":
                    self._send_json(200, rev.preview_safe_geometry(m_group.group(2)))
                else:
                    self._send_json(200, rev.accept_safe_geometry(m_group.group(2)))
        except session.RevisionConflict:
            self._send_json(409, {"erro": "A foto mudou. Recarregue a página."})
        except ValueError as refused:  # plain messages written for the screen
            self._send_json(400, {"erro": str(refused)})
        except (FileNotFoundError, OSError, sqlite3.Error) as failure:
            if not self._save_failure(path, failure):  # F33
                self._send_json(400, {"erro": "Não foi possível concluir a operação solicitada."})
        return True

    # ---------------------------------------------------- F11: stacks of look-alikes
    def _handle_stacks(self, method, path, payload):
        """Serve the F11 routes; returns False when `path` is not one of them."""
        base = r"/api/sessions/([A-Za-z0-9_]+)/stacks"
        m_list = re.fullmatch(base, path)
        m_build = re.fullmatch(base + "/build", path)
        m_act = re.fullmatch(base + r"/([A-Za-z0-9_]+)/(choose|keep-all)", path)
        if not (
            (m_list and method == "GET")
            or (m_build and method == "POST")
            or (m_act and method == "POST")
        ):
            return False
        try:
            rev = self.server.get_session((m_list or m_build or m_act).group(1))
            manager = self.server.stacks
            if m_list:
                self._send_json(200, manager.body(rev))
            elif m_build:
                manager.build(rev, payload.get("criterios"))
                self._send_json(202, manager.body(rev))
            else:
                stack_id, action = m_act.group(2), m_act.group(3)
                if action == "choose":
                    rev.choose_in_stack(stack_id, payload.get("source_id"))
                else:
                    rev.set_stack_keep_all(stack_id, payload.get("manter"))
                self._send_json(200, manager.body(rev))
        except session.StackNotFound as missing:
            self._send_json(404, {"erro": str(missing)})
        except ValueError as refused:  # plain messages written for the screen
            self._send_json(400, {"erro": str(refused)})
        except (*UNEXPECTED, OSError, sqlite3.Error) as failure:
            if not self._save_failure(path, failure):  # F33
                self._send_json(400, {"erro": "Não foi possível concluir a operação solicitada."})
        return True

    # ------------------------------------------- L05: F24 alerts + F25 whole shoot (routes)
    @staticmethod
    def _l05_revision(payload):
        revision = payload.get("recipe_revision_id")
        if revision is not None and (type(revision) is not int or revision <= 0):
            raise session.ReviewRefused("Revisão inválida.")
        return revision

    @staticmethod
    def _l05_short(payload):
        """True for `"resposta": "curta"`; checked before anything is written."""
        wanted = payload.get("resposta", "completa")
        if wanted not in ("curta", "completa"):
            raise session.ReviewRefused(session.BAD_REQUEST_TEXT)
        return wanted == "curta"

    @staticmethod
    def _l05_reply(result, source_id, short):
        """Full state by default; the short answer sends only the photo and the counts."""
        if not short:
            return result
        state = result.pop("state")
        photo = next((p for p in state["photos"] if p["id"] == source_id), None)
        return {**result, "photo": photo, "summary": state["summary"], "groups": state["groups"]}

    @staticmethod
    def _l05_flag(payload, key):
        value = payload.get(key, False)
        if not isinstance(value, bool):
            raise session.ReviewRefused(session.BAD_REQUEST_TEXT)
        return value

    def _check_unchanged(self, info):  # F50
        self.server.cache.check_unchanged(
            info["source_dir"], info["rel_path"], info["sha256"], info["stamp"]
        )

    def _l05_thumb(self, rev, source_id, query):
        # An image address can be put in a page of any site: only this page may load it.
        if self.headers.get("Sec-Fetch-Site", "none").strip().lower() not in THUMB_SITES:
            self._send_json(403, {"erro": "Acesso local não autorizado."})
            return
        info = rev.thumb_source(source_id)
        cache = self.server.cache
        asked = query.get("rev")
        current = asked is None or asked == [str(info["recipe_revision_id"])]
        # a stale page gets the current picture, never stored under the old address
        policy = {
            "Cache-Control": ("no-cache" if asked is None else "private, no-cache")
            if current
            else "no-store",
            "Cross-Origin-Resource-Policy": "same-origin",
        }
        with _saying_why(THUMB_FAILED_TEXT):
            self._check_unchanged(info)
            tag = cache.thumbnail_tag(info["sha256"], info["controls"], kind=info["kind"])
            etag = f'"{tag}"'
            if current and self.headers.get("If-None-Match", "").strip() == etag:
                self.send_response(304)
                self.send_header("ETag", etag)
                for name, value in policy.items():
                    self.send_header(name, value)
                self.end_headers()
                return
            # Never under the server lock: the cache has its own short locks, so the listing
            # and every other route keep answering while thumbnails are decoded.
            _, data = cache.read_thumbnail(
                info["source_dir"],
                info["rel_path"],
                info["kind"],
                info["sha256"],
                controls=info["controls"],
            )
        self._send_bytes(200, "image/jpeg", data, extra_headers={**policy, "ETag": etag})

    def _l05_overview(self, rev, query):
        def one(key, default):
            return (query.get(key) or [default])[0]

        numbers = {}
        for key, default in (("offset", "0"), ("limit", str(session.OVERVIEW_LIMIT))):
            text = one(key, default)
            if not re.fullmatch(r"\d{1,6}", text):
                raise session.ReviewRefused("Página inválida.")
            numbers[key] = int(text)
        only_ids = one("so_ids", "0")
        if only_ids not in ("0", "1"):
            raise session.ReviewRefused(session.BAD_REQUEST_TEXT)
        self._send_json(
            200,
            rev.overview(
                filtro=one("filtro", "todas") if "filtro" in query else "todas",
                grupo=query["grupo"][0] if "grupo" in query else None,
                so_ids=only_ids == "1",
                **numbers,
            ),
        )

    def _l05_selection(self, rev, action, payload):
        method = (
            rev.preview_selection_apply
            if action == "preview-apply"
            else rev.apply_selection_controls
        )
        self._send_json(
            200,
            method(
                payload.get("source_ids"),
                payload.get("controls"),
                mode=payload.get("modo", "copiar"),
                reference_source_id=payload.get("reference_source_id"),
                include_exceptions=self._l05_flag(payload, "incluir_excecoes"),
                **({"plan_token": self._l05_plan(payload)} if action == "apply" else {}),
            ),
        )

    @staticmethod
    def _l05_plan(payload):
        """The `plano` a preview handed out (optional); anything but a text is a bad request."""
        token = payload.get("plano")
        if token is not None and not isinstance(token, str):
            raise session.ReviewRefused(session.BAD_REQUEST_TEXT)
        return token

    def _handle_l05(self, method, path, query, payload):
        """Serve the L05 routes; returns False when `path` is not one of them."""
        m_route = L05_ROUTE.fullmatch(path)
        if not m_route:
            return False
        sid, what, pid, part = m_route.groups()
        gets = what == "overview" or part == "thumb"
        if (method == "GET") != gets:
            return False
        try:
            try:
                rev = self.server.get_session(sid)
            except HANDLED_API_ERRORS as failure:
                if not self._save_failure(path, failure):  # F33
                    self._send_json(404, {"erro": "Ensaio não encontrado."})
                return True
            if part == "thumb":
                self._l05_thumb(rev, pid, query)
            elif what == "overview":
                self._l05_overview(rev, query)
            elif what == "approve-ready":
                self._send_json(
                    200,
                    rev.approve_ready(
                        payload.get("source_ids"), simulate=self._l05_flag(payload, "simular")
                    ),
                )
            elif what == "left-out":  # F26: several photos at once, one undo step
                self._send_json(
                    200, rev.set_left_out_many(payload.get("source_ids"), payload.get("fora"))
                )
            # F36-BEGIN
            elif what.startswith("all/"):
                if what.endswith("preview-apply"):
                    result = rev.preview_all_apply(
                        payload.get("controls"),
                        mode=payload.get("modo", "copiar"),
                        reference_source_id=payload.get("reference_source_id"),
                        include_exceptions=self._l05_flag(payload, "incluir_excecoes"),
                        include_left_out=self._l05_flag(payload, "incluir_fora"),
                        preset_id=payload.get("preset_id"),
                        intensity=payload.get("intensidade", 1.0),
                    )
                else:
                    result = rev.apply_all_controls(payload.get("plano"))
                self._send_json(200, result)
            # F36-END
            elif what.startswith("selection/"):
                self._l05_selection(rev, what.split("/", 1)[1], payload)
            elif what == "retry-read":  # every read failure of the shoot
                self._send_json(200, rev.retry_read())
            else:  # the routes that change one photo
                short = self._l05_short(payload)
                if part == "autosave":
                    result = rev.autosave_controls(
                        pid,
                        payload.get("controls"),
                        key=payload.get("chave"),
                        expected_revision=self._l05_revision(payload),
                    )
                else:  # retry-read is the only other per-photo command
                    result = rev.retry_read(pid)
                reply = self._l05_reply(result, pid, short)
                if short:  # F33: the screen shows "Salvo ... às HH:MM" from the database
                    reply["salvo_em"] = rev.saved_info()["salvo_em"]
                self._send_json(200, reply)
        except session.RevisionConflict:
            self._send_json(409, {"erro": "A foto mudou. Recarregue a página."})
        except (session.PhotoNotFound, session.GroupNotFound) as missing:
            self._send_json(404, {"erro": str(missing)})
        except (session.ReviewRefused, SelectionRefused) as refused:  # written for the screen
            self._send_json(400, {"erro": str(refused)})
        except (ValueError, *UNEXPECTED, OSError, sqlite3.Error) as failure:
            if not self._save_failure(path, failure):  # F33
                self._send_json(400, {"erro": "Não foi possível concluir a operação solicitada."})
        return True

    # F09-BEGIN: photo seen, and the offer of the open session
    def _handle_learning(self, method, path, payload):
        """Serve the F09 session routes; returns False when `path` is not one of them."""
        m_route = LEARNING_ROUTE.fullmatch(path)
        if not m_route:
            return False
        sid, photo, action = m_route.groups()
        gets = photo is None and action is None
        if (method == "GET") != gets:
            return False
        try:
            try:
                rev = self.server.get_session(sid)
            except HANDLED_API_ERRORS as failure:
                if not self._save_failure(path, failure):
                    self._send_json(404, {"erro": "Ensaio não encontrado."})
                return True
            if gets:
                self._send_json(200, rev.adaptation_status())
            elif photo is not None:
                rev.mark_seen(photo, payload.get("revision"))
                self._send_json(200, {"ok": True})
            elif action == "/preview":
                self._send_json(200, rev.adaptation_preview())
            else:
                self._send_json(200, rev.adaptation_apply(payload.get("plano")))
        except session.RevisionConflict:
            text = LEARNING_STALE_TEXT if photo is None else "A foto mudou. Recarregue a página."
            self._send_json(409, {"erro": text})
        except session.PhotoNotFound as missing:
            self._send_json(404, {"erro": str(missing)})
        except session.ReviewRefused as refused:  # plain sentences written for the screen
            self._send_json(400, {"erro": str(refused)})
        except (ValueError, *UNEXPECTED, OSError, sqlite3.Error) as failure:
            if not self._save_failure(path, failure):
                self._send_json(400, {"erro": "Não foi possível concluir a operação solicitada."})
        return True

    # F09-END

    # CONTA-GOTAS-BEGIN: proposes Temperatura and Matiz from a white point; saves nothing
    def _handle_white_point(self, session_id, source_id, payload):
        point = [payload.get("x"), payload.get("y")]
        if any(type(v) not in (int, float) or not 0 <= v <= 1 for v in point):  # NaN too
            self._send_json(400, {"erro": tone.WHITE_POINT_BAD})
            return
        try:
            rev = self.server.get_session(session_id)
            info = rev.get_source_for_preview(source_id)
            with _saying_why(PREVIEW_FAILED_TEXT):
                self._check_unchanged(info)
                rgb = self.server.cache.point_colour(
                    info["source_dir"],
                    info["rel_path"],
                    info["kind"],
                    info["sha256"],
                    info["controls"].get("geometry"),
                    *point,
                )
            gains = tone.normalize_controls(info["controls"])["wb"]["gains"]
            self._send_json(200, tone.white_point(rgb, gains))
        except ValueError as refused:  # plain sentences written for the screen
            self._send_json(400, {"erro": str(refused)})

    def _handle_face_light(self, session_id, source_id, payload):  # F58: saves nothing
        point = [payload.get("x"), payload.get("y")]
        if any(type(v) not in (int, float) or not 0 <= v <= 1 for v in point):  # NaN too
            self._send_json(400, {"erro": tone.WHITE_POINT_BAD})
            return
        try:
            rev = self.server.get_session(session_id)
            info = rev.get_source_for_preview(source_id)
            with _saying_why(PREVIEW_FAILED_TEXT):
                self._check_unchanged(info)
                level = self.server.cache.point_light(
                    info["source_dir"],
                    info["rel_path"],
                    info["kind"],
                    info["sha256"],
                    info["controls"].get("geometry"),
                    *point,
                )
            current = tone.normalize_controls(info["controls"])["exposure_ev"]
            automatic = rev.automatic_exposure(source_id)
            self._send_json(200, tone.face_light(level, automatic, current))
        except ValueError as refused:  # plain sentences written for the screen
            self._send_json(400, {"erro": str(refused)})

    # CONTA-GOTAS-END

    # BASE-PLACA-BEGIN: what the window's graphics card starts from, and the size of the photo
    def _handle_base(self, session_id, source_id, payload):
        asked, controls = payload.get("tamanho"), payload.get("controls")
        if asked not in (None, "detalhe") or not (controls is None or type(controls) is dict):
            self._send_json(400, {"erro": BAD_BODY_TEXT})
            return
        rev = self.server.get_session(session_id)
        info = rev.get_source_for_preview(source_id, draft_controls=controls or {})
        gains = (info["controls"].get("wb") or {}).get("gains") or [1.0, 1.0, 1.0]
        with _saying_why(PREVIEW_FAILED_TEXT):
            data, width, height = self.server.cache.gpu_base(
                info["source_dir"],
                info["rel_path"],
                info["kind"],
                info["sha256"],
                info["controls"].get("geometry"),
                None if asked is None else preview.DETAIL_SIZE,
            )
        meta = {"v": 1, "formato": "rgb16f", "largura": width, "altura": height}
        meta["ganhos"] = [float(gain) for gain in gains]
        self._send_bytes(
            200,
            "application/octet-stream",
            data,
            extra_headers={"Cache-Control": "no-store", "X-Fotolote-Base": json.dumps(meta)},
        )

    def _handle_size(self, session_id, source_id):
        """Size of the recorded photo, after crop and turn; reads only the file's header."""
        rev = self.server.get_session(session_id)
        info = rev.get_source_for_preview(source_id)
        with _saying_why(PREVIEW_FAILED_TEXT):
            self._check_unchanged(info)
            width, height = session.ReviewSession._frame_size(
                info["source_dir"] / info["rel_path"], info["kind"]
            )
            width, height = preview.shaped_size(width, height, info["controls"].get("geometry"))
        self._send_json(200, {"largura": width, "altura": height})

    # BASE-PLACA-END

    # DETALHE-BEGIN: a piece of the photo at 100%, never under the server lock
    def _handle_crop(self, session_id, source_id, payload):
        try:
            x, y, width, height, mode = self._crop_request(payload)
            rev = self.server.get_session(session_id)
            info = rev.get_source_for_preview(source_id, draft_controls=payload.get("controls"))

            def draw():
                image, box = self.server.cache.native_crop(
                    info["source_dir"],
                    info["rel_path"],
                    info["kind"],
                    info["sha256"],
                    info["controls"],
                    x,
                    y,
                    width,
                    height,
                    mode=mode,
                )
                buffer = io.BytesIO()
                image.save(buffer, "PNG", compress_level=0, icc_profile=SRGB.tobytes())
                return buffer.getvalue(), box

            if payload.get("ultimo_vale") is True:
                key = (session_id, source_id)
                number, turn = self.server.crops.take(key)
                with turn:
                    if number != self.server.crops.latest(key):
                        self._send_json(409, {"erro": DRAFT_REPLACED_TEXT})
                        return
                    data, box = draw()
            else:
                data, box = draw()
        except session.SessionNotFound as missing:
            self._send_json(404, {"erro": str(missing)})
            return
        except ValueError as refused:  # plain messages written for the screen
            self._send_json(400, {"erro": str(refused)})
            return
        except Exception:  # noqa: BLE001 - decoder errors carry paths: never shown
            self._send_json(400, {"erro": CROP_FAILED_TEXT})
            return
        self._send_bytes(
            200,
            "image/png",
            data,
            extra_headers={"Cache-Control": "no-store", "X-Fotolote-Recorte": json.dumps(box)},
        )

    @staticmethod
    def _crop_request(payload):
        def number(key):
            value = payload.get(key)
            if type(value) not in (int, float) or not 0 <= value <= 1:  # NaN fails too
                raise ValueError(CROP_REFUSED_TEXT)
            return float(value)

        def side(key):
            value = payload.get(key)
            if type(value) is not int or not CROP_MIN_SIDE <= value <= CROP_MAX_SIDE:
                raise ValueError(CROP_REFUSED_TEXT)
            return value

        mode = payload.get("modo", "com")
        controls = payload.get("controls")
        if (
            mode not in preview.CROP_MODES
            or (controls is not None and type(controls) is not dict)
            or type(payload.get("ultimo_vale", False)) is not bool
        ):
            raise ValueError(CROP_REFUSED_TEXT)
        return number("x"), number("y"), side("largura"), side("altura"), mode

    def _handle_closeup(self, session_id, source_id, payload):
        """F59: the piece of this photo that matches a point of `referencia`; only reads.

        F79: `rosto: n` in place of x and y is that face of `referencia`, left to right;
        `rosto: "maior"` is the largest one that shows.
        """
        try:
            number = payload.get("rosto")
            sent = {key: payload.get(key) for key in ("x", "y", "largura", "altura")}
            if number is not None:
                known = number == "maior" or (type(number) is int and number >= 0)
                if not known or (sent["x"], sent["y"]) != (None, None):
                    raise ValueError(CROP_REFUSED_TEXT)
                sent.update(x=0, y=0)  # the face gives the point
            x, y, width, height, _ = self._crop_request(sent)
            reference_id = payload.get("referencia")
            if not isinstance(reference_id, str) or not re.fullmatch(r"\w+", reference_id):
                raise ValueError(CROP_REFUSED_TEXT)
            rev = self.server.get_session(session_id)
            info = rev.get_source_for_preview(source_id)
            other = info if reference_id == source_id else rev.get_source_for_preview(reference_id)
            searched = rev.face_boxes(reference_id)
            faces = searched["caixas"]
            points, largest = self._face_points(other, faces) if faces else ([], 0)
            if number == "maior":
                number = largest
            if number is not None:
                if number >= len(points):
                    text = closeup.NO_SUCH_FACE_TEXT
                    if not points:
                        text = closeup.no_face_text(searched["estado"])
                    self._send_json(400, {"erro": text, "rostos": len(points)})
                    return
                x, y = points[number]
            ref_x, ref_y, found = x, y, True
            if reference_id != source_id:
                x, y, found = closeup.relocate(
                    self._reduced(other),
                    self._reduced(info),
                    (x, y),
                    other["controls"].get("geometry"),
                    info["controls"].get("geometry"),
                    faces,
                    rev.face_boxes(source_id)["caixas"],
                )
            image, box = self.server.cache.native_crop(
                info["source_dir"],
                info["rel_path"],
                info["kind"],
                info["sha256"],
                info["controls"],
                x,
                y,
                width,
                height,
            )
            buffer = io.BytesIO()
            image.save(buffer, "PNG", compress_level=0, icc_profile=SRGB.tobytes())
        except session.SessionNotFound as missing:
            self._send_json(404, {"erro": str(missing)})
            return
        except ValueError as refused:  # plain messages written for the screen
            self._send_json(400, {"erro": str(refused)})
            return
        except Exception:  # noqa: BLE001 - decoder errors carry paths: never shown
            self._send_json(400, {"erro": CROP_FAILED_TEXT})
            return
        box.update(x=x, y=y, achou=found)
        box.update(rostos=len(points), rosto=number, ref_x=ref_x, ref_y=ref_y)
        self._send_bytes(
            200,
            "image/png",
            buffer.getvalue(),
            extra_headers={"Cache-Control": "no-store", "X-Fotolote-Recorte": json.dumps(box)},
        )

    def _face_points(self, info, boxes):
        """F79: where each face of this photo is as shown, and which one is the largest."""
        height, width = self._reduced(info).shape[:2]
        return closeup.face_points(boxes, width, height, info["controls"].get("geometry"))

    def _reduced(self, info):
        """The reduced linear picture of the preview, before crop, turn and adjustments."""
        cache = self.server.cache
        preview.validate_outside_source(cache.cache_dir, info["source_dir"])
        path = info["source_dir"] / info["rel_path"]
        cache._check_source(path, info["sha256"])
        return cache._linear_base(path, info["kind"], info["sha256"], None)

    # DETALHE-END

    # ---------------------------------------------------- F20: relink, previews, decisions
    @staticmethod
    def _folder_arg(payload, key="pasta"):
        value = payload.get(key)
        text = COPY_FILE_TEXT if key == "arquivo" else FOLDER_TEXT  # F34
        if not isinstance(value, str) or not value.strip():
            raise archive.RelinkRefused(text)
        if any(unicodedata.category(c) == "Cc" for c in value):
            raise archive.RelinkRefused(text)
        return value.strip()

    def _handle_f20(self, method, path, payload):
        """Serve the F20 routes; returns False when `path` is not one of them."""
        m_relink = re.fullmatch(r"/api/sessions/([A-Za-z0-9_]+)/relink(?:/(apply|cancel))?", path)
        m_archive = re.fullmatch(r"/api/sessions/([A-Za-z0-9_]+)/archive", path)
        m_restore = re.fullmatch(r"/api/archive/restore(?:/(cancel))?", path)
        inspect = path == "/api/archive/inspect"  # F34
        cache = path in {"/api/cache", "/api/cache/clear"}
        allowed = (
            (method == "GET" and (m_relink and not m_relink.group(2)))
            or (method == "GET" and m_restore and not m_restore.group(1))
            or (method == "GET" and path == "/api/cache")
            or (method == "GET" and m_archive)  # F34
            or (method == "POST" and inspect)
            or (method == "POST" and (m_relink or m_archive or m_restore))
            or (method == "POST" and path == "/api/cache/clear")
        )
        if not (m_relink or m_archive or m_restore or inspect or cache) or not allowed:
            return False
        try:
            if m_relink:
                self._relink_route(method, m_relink.group(1), m_relink.group(2), payload)
            elif m_archive:
                self._archive_route(method, m_archive.group(1), payload)
            elif inspect:
                self._inspect_route(payload)
            elif m_restore:
                self._restore_route(method, m_restore.group(1), payload)
            else:
                self._cache_route(path)
        except (archive.RelinkRefused, SelectionRefused) as refused:
            self._send_json(400, {"erro": str(refused)})
        except (ValueError, *UNEXPECTED, OSError, sqlite3.Error) as failure:
            if not self._save_failure(path, failure):  # F33
                self._send_json(400, {"erro": ARCHIVE_GENERIC_TEXT})
        return True

    def _relink_route(self, method, sid, action, payload):
        rev = self.server.get_session(sid)
        manager = self.server.relinks
        if method == "GET":
            self._send_json(200, manager.status(rev))
        elif action == "apply":
            result = manager.apply(rev)
            self._send_json(200, {"texto": result["texto"], "state": rev.get_state()})
        elif action == "cancel":
            self._send_json(200, manager.cancel(rev))
        else:
            self._send_json(202, manager.start(rev, self._folder_arg(payload)))

    # F34-BEGIN
    def _archive_route(self, method, sid, payload):
        if method == "GET":
            try:
                copy = session.copy_info(self.server.db_path, sid)
            except session.SessionNotFound as missing:
                self._send_json(404, {"erro": str(missing)})
                return
            except sqlite3.Error:
                self._send_json(
                    503, {"erro": "Não foi possível ler a última cópia. Tente de novo."}
                )
                return
            self._send_json(200, {"copia": copy})
            return
        try:
            rev = self.server.get_session(sid)
            folder = self._folder_arg(payload)
            target, changes = archive.create_copy(rev, folder)
        except sqlite3.Error as failure:
            applog.log_event("copia_falhou", erro=type(failure).__name__)
            self._send_json(503, {"erro": COPY_BUSY_TEXT})
            return
        except OSError:
            raise archive.RelinkRefused(ARCHIVE_GENERIC_TEXT) from None
        except ValueError as refused:
            raise archive.RelinkRefused(str(refused)) from None
        where = str(target.parent)
        noted, text = True, archive.SAVED_TEXT
        try:
            at = rev.record_copy(target.name, where, changes)
        except sqlite3.Error as failure:  # the file exists and is good: say so, keep it
            applog.log_event("copia_nao_anotada", erro=type(failure).__name__)
            noted, text = False, COPY_NOT_NOTED_TEXT
            at = datetime.now().astimezone().isoformat(timespec="seconds")
        try:
            changed = rev.saved_info()["mudancas"] > changes
        except sqlite3.Error:
            changed = True  # unknown: never claim the copy is up to date
        copy = {"em": at, "arquivo": target.name, "pasta": where, "mudou_depois": changed}
        self._send_json(
            200,
            {
                "arquivo": target.name,
                "pasta": where,
                "texto": text,
                "copia": copy,
                **({} if noted else {"anotada": False}),
            },
        )

    def _inspect_route(self, payload):
        try:
            found = archive.inspect_archive(self._folder_arg(payload, "arquivo"))
        except ValueError as refused:
            raise archive.RelinkRefused(str(refused)) from None
        self._send_json(200, found)

    # F34-END

    def _restore_route(self, method, action, payload):
        manager = self.server.restores
        if method == "GET":
            self._send_json(200, manager.status())
        elif action == "cancel":
            self._send_json(200, manager.cancel())
        else:
            file = self._folder_arg(payload, "arquivo")
            self._send_json(202, manager.start(file, self._folder_arg(payload)))

    def _cache_route(self, path):
        cache = self.server.cache
        if path == "/api/cache":
            try:
                stats = cache.stats()
            except OSError:  # F34: unknown is never shown as zero
                self._send_json(200, {"arquivos": None, "bytes": None, "texto": CACHE_UNKNOWN_TEXT})
                return
            if stats["entries"] == 0:
                text = "Não há prévias guardadas neste computador."
            else:
                text = f"As prévias ocupam {format_bytes(stats['bytes'])} neste computador."
            self._send_json(
                200, {"arquivos": stats["entries"], "bytes": stats["bytes"], "texto": text}
            )
            return
        reason = self.server.busy_reason()
        if reason:
            raise archive.RelinkRefused(reason)
        try:
            with self.server._lock:
                result = cache.clear()
        except OSError:
            raise archive.RelinkRefused(CACHE_CLOSED_TEXT) from None
        text = f"Liberei {format_bytes(result['bytes_liberados'])}. "
        kept = result["nao_removidos"]  # F34
        if kept:
            text += (
                f"{kept} prévia não pôde ser removida"
                if kept == 1
                else f"{kept} prévias não puderam ser removidas"
            ) + f" ({format_bytes(result['bytes_nao_removidos'])}), talvez por estar em uso. "
        text += "As prévias são refeitas quando você abrir as fotos."
        self._send_json(200, {**result, "texto": text})

    @staticmethod
    def _group_apply_options(payload):
        """`modo` (absent means copy) and the reference photo, which copy mode ignores."""
        mode = payload.get("modo", "copiar")
        if mode not in ("copiar", "adaptar"):
            raise ValueError("Modo de aplicação inválido.")
        return mode, (payload.get("reference_source_id") if mode == "adaptar" else None)

    def _handle_preset_post(self, session_id, action, preset_id, payload):
        rev = self.server.get_session(session_id)
        if action is None:
            controls = payload.get("controles")
            if type(controls) is not dict:
                raise presets.PresetError("Os ajustes do modelo são inválidos.")
            model = rev.save_preset(
                payload.get("nome"),
                payload.get("cena") or "",
                controls,
                payload.get("source_id"),  # F76: keeps only what she changed on this photo
            )
            self._send_json(200, {"modelo": model, "modelos": rev.list_presets()["modelos"]})
        elif action == "update":
            model = rev.update_preset(
                preset_id,
                payload.get("nome"),
                payload.get("cena"),
                payload.get("controles"),
                payload.get("source_id"),
            )
            self._send_json(200, {"modelo": model, "modelos": rev.list_presets()["modelos"]})
        elif action == "photo":  # PRESETS-SIMPLE: one click on a model, on the open photo
            self._send_json(200, rev.apply_preset_to_photo(preset_id, payload.get("source_id")))
        elif action == "retirar":
            self._send_json(200, rev.remove_preset_from_photo(payload.get("source_id")))
        elif action == "import":
            model = rev.import_preset(payload.get("conteudo"))
            self._send_json(200, {"modelo": model, "modelos": rev.list_presets()["modelos"]})
        elif action == "duplicate":
            model = rev.duplicate_preset(preset_id, payload.get("nome"))
            self._send_json(200, {"modelo": model, "modelos": rev.list_presets()["modelos"]})
        elif action == "favorite":
            rev.set_preset_favorite(preset_id, payload.get("favorito"))
            self._send_json(200, {"modelos": rev.list_presets()["modelos"]})
        elif action == "remove":
            rev.remove_preset(preset_id)
            self._send_json(200, {"modelos": rev.list_presets()["modelos"]})
        else:
            scope = {
                "source_id": payload.get("source_id"),
                "group_id": payload.get("group_id"),
                "source_ids": payload.get("source_ids"),
            }
            method = rev.preview_preset if action == "preview" else rev.apply_preset
            result = method(preset_id, payload.get("intensidade"), payload.get("alcance"), **scope)
            self._send_json(200, result)

    def _handle_pick_folder(self):
        self._handle_pick(
            self.server.folder_picker,
            "Não foi possível abrir a janela de escolha. Digite ou cole o caminho da pasta no campo.",
        )

    def _handle_pick(self, picker, unavailable):  # F34: one window at a time, of either kind
        if not self.server.picker_lock.acquire(blocking=False):
            self._send_json(409, {"erro": "Já existe uma janela de escolha de pasta aberta."})
            return
        try:
            try:
                chosen = picker()
            except folderpicker.PickerUnavailable:
                self._send_json(200, {"indisponivel": True, "texto": unavailable})
                return
        finally:
            self.server.picker_lock.release()
        if chosen:
            self._send_json(200, {"caminho": chosen})
        else:
            self._send_json(200, {"caminho": None, "cancelado": True})

    def _handle_diagnostics(self):
        builder = self.server.diagnostics_builder
        if builder is None:
            from . import diagnostics

            builder = diagnostics.build_package
        out_dir = self.server.diagnostics_dir
        try:
            target = Path(
                builder(
                    db_path=self.server.db_path,
                    cache_dir=self.server.cache_dir,
                    log_dir=self.server.log_dir,
                    out_dir=out_dir,
                )
            )
        except Exception:  # noqa: BLE001 - never expose a trace or local paths to the page
            self._send_json(500, {"erro": "Não foi possível criar o pacote de diagnóstico agora."})
            return
        self._send_json(
            200,
            {
                "texto": "Pacote criado. Envie este arquivo a quem está ajudando você.",
                "arquivo": target.name,
                "pasta": target.parent.name,  # F50: never the full way to it
            },
        )

    def _handle_queue_post(self, action, entry_id, payload):
        runner = self.server.queue
        if action is None:
            sid = payload.get("sessao")
            if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,80}", sid):
                raise fila.QueueError("Escolha o ensaio que vai para a fila.")
            opts = parse_export_options(payload)
            try:
                rev = self.server.get_session(sid)
            except HANDLED_API_ERRORS:
                raise fila.QueueNotFound("Este ensaio não foi encontrado.") from None
            entry = runner.add(rev, opts["lines"], opts["copyright"], opts["creator"])
            self._send_json(200, {"entrada": runner.entry_view(entry["id"]), **runner.snapshot()})
        elif action == "start":
            keep = payload.get("manter_acordado", False)
            if not isinstance(keep, bool):
                raise fila.QueueError("A opção de manter o computador acordado é inválida.")
            self._send_json(202, runner.start(keep))
        elif action == "pause":
            self._send_json(200, runner.pause())
        elif action == "cancel":
            self._send_json(200, runner.cancel())
        elif action == "summary/dismiss":
            self._send_json(200, runner.dismiss_summary())
        elif action == "move":
            self._send_json(200, runner.move(int(entry_id), payload.get("direcao")))
        elif action == "remove":
            self._send_json(200, runner.remove(int(entry_id)))
        else:
            self._send_json(200, runner.retry(int(entry_id)))

    def _handle_export_post(self, session_id, action, payload):
        rev = self.server.get_session(session_id)
        manager = self.server.exports
        if action in {"pause", "resume", "cancel"}:
            result = getattr(manager, action)(rev)
            self._send_json(202 if action == "resume" else 200, result)
        elif action == "estimate":
            try:
                result = manager.estimate(rev, parse_export_options(payload))
            except export.ExportError as refused:  # expected validation: not an HTTP error
                result = _empty_estimate(str(refused))
            self._send_json(200, result)
        else:
            self._send_json(202, manager.start(rev, parse_export_options(payload)))


def create_server(
    db_path,
    cache_dir,
    host="127.0.0.1",
    port=0,
    *,
    token=None,
    detector=None,
    export_render=None,
    export_disk_usage=None,
    export_join_seconds=EXPORT_JOIN_SECONDS,
    folder_picker=None,
    archive_picker=None,
    diagnostics_builder=None,
    log_dir=None,
    diagnostics_dir=None,
    queue_options=None,
    listener=None,
):
    """`listener`: a socket already bound to 127.0.0.1 and listening, used instead of a new
    one (`host` and `port` are then ignored)."""
    if listener is not None:
        host, port = listener.getsockname()[:2]
    if host != "127.0.0.1":
        raise ValueError("O servidor local só pode escutar em 127.0.0.1")
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
        raise ValueError("Porta inválida")
    active_token = (
        token if (isinstance(token, str) and len(token) >= 16) else secrets.token_urlsafe(24)
    )
    for asset in SCREEN_PARTS:
        static_asset(asset)  # SCREEN-PARTS: a missing part stops the start
    return FotoloteHTTPServer(
        (host, port),
        ReviewRequestHandler,
        db_path=db_path,
        cache_dir=cache_dir,
        token=active_token,
        detector=detector,
        export_render=export_render,
        export_disk_usage=export_disk_usage,
        export_join_seconds=export_join_seconds,
        folder_picker=folder_picker,
        archive_picker=archive_picker,
        diagnostics_builder=diagnostics_builder,
        log_dir=log_dir,
        diagnostics_dir=diagnostics_dir,
        queue_options=queue_options,
        listener=listener,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(prog="fotolote.web")
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    try:
        server = create_server(args.db, args.cache, host="127.0.0.1", port=args.port)
    except Exception:  # noqa: BLE001 - generic failure message without leaking local paths
        print("Erro: não foi possível iniciar o estúdio local.", file=sys.stderr)
        return 1
    url = f"{server.base_url}/?token={server.token}"
    print(url, flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
