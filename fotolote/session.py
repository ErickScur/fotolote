"""Versioned SQLite persistence for review sessions, immutable recipes, approvals, and undo."""

import hashlib
import io
import json
import math
import os
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
import weakref
from collections import OrderedDict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor
from concurrent.futures import wait as futures_wait
from contextlib import closing, contextmanager, nullcontext
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath, PureWindowsPath

import numpy as np

from . import (
    alerts,
    applog,
    autoadjust,
    even,
    features,
    geometry,
    groups,
    inventory,
    learning,
    learnstore,
    opening,
    presets,
    stacks,
    tone,
    vez,
)
from .preview import validate_outside_source
from .selection import SelectionRefused

SCHEMA_VERSION = 14
LENS_NOTE = {
    "ligada": False,
    "texto": "Correção de lente desligada: não há perfil confiável para esta lente.",
}
GEOMETRY_THUMB = 512  # long side, in pixels, of the thumbnail the proposal is computed from
ORIGIN_SAMPLE = 20  # files looked up when checking that the photo folder is still there
ORIGIN_MISSING_TEXT = (
    "Não foi possível encontrar a pasta das fotos deste ensaio. Ela pode ter mudado de lugar."
)
STEPS = ("1", "2", "3", "4")
UNDO_LIMIT = 500  # small undo steps (one photo) kept per session; older ones are pruned
UNDO_MASS_LIMIT = 100  # whole-session undo steps kept; small steps never push one of these out
# Steps whose snapshot holds one photo (or one stack). Everything else is a mass step: it
# carries a copy of the whole session, so those are the ones that make the file grow.
UNDO_SMALL_ACTIONS = (
    "approval",
    "autosave",
    "alert_fix",
    "alert_dismiss",
    "alert_restore",
    "stack",
    "preset_photo",
    "photo_follow",
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    source_dir TEXT NOT NULL,
    sample_seed INTEGER NOT NULL,
    active_seconds_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS groups (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    camera_label TEXT NOT NULL,
    reference_source_id TEXT,
    FOREIGN KEY(session_id) REFERENCES sessions(id)
);

CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    kind TEXT NOT NULL,
    camera TEXT NOT NULL,
    capture TEXT NOT NULL,
    iso INTEGER,
    readable INTEGER NOT NULL,
    error_reason TEXT,
    group_id TEXT,
    position INTEGER NOT NULL,
    is_exception INTEGER NOT NULL DEFAULT 0,
    exception_reason TEXT,
    in_sample INTEGER NOT NULL DEFAULT 0,
    alerts_json TEXT NOT NULL,
    detector_status TEXT NOT NULL,
    current_revision_id INTEGER,
    FOREIGN KEY(session_id) REFERENCES sessions(id)
);

CREATE TABLE IF NOT EXISTS recipe_revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    revision_number INTEGER NOT NULL,
    controls_json TEXT NOT NULL,
    author TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(session_id) REFERENCES sessions(id),
    FOREIGN KEY(source_id) REFERENCES sources(id)
);

CREATE TABLE IF NOT EXISTS approvals (
    source_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    status TEXT NOT NULL,
    recipe_revision_id INTEGER NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(source_id) REFERENCES sources(id),
    FOREIGN KEY(session_id) REFERENCES sessions(id),
    FOREIGN KEY(recipe_revision_id) REFERENCES recipe_revisions(id)
);

CREATE TABLE IF NOT EXISTS undo_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    action_type TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(session_id) REFERENCES sessions(id)
);
"""

EXPORT_SCHEMA_SQL = (
    """
CREATE TABLE export_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    destination TEXT NOT NULL,
    profile TEXT NOT NULL,
    color_space TEXT NOT NULL,
    copyright TEXT,
    creator TEXT,
    state TEXT NOT NULL,
    pause_reason TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(session_id) REFERENCES sessions(id)
)
""",
    """
CREATE TABLE export_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL,
    source_id TEXT NOT NULL,
    recipe_revision_id INTEGER NOT NULL,
    item_key TEXT NOT NULL,
    output_name TEXT NOT NULL,
    state TEXT NOT NULL,
    bytes INTEGER,
    output_sha256 TEXT,
    reason TEXT,
    reservation_state TEXT,
    reservation_ident TEXT,
    temp_name TEXT,
    pending_bytes INTEGER,
    pending_sha256 TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE(job_id, source_id, item_key),
    FOREIGN KEY(job_id) REFERENCES export_jobs(id),
    FOREIGN KEY(source_id) REFERENCES sources(id)
)
""",
    """
CREATE TABLE export_leases (
    session_id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    renewed_at REAL NOT NULL,
    FOREIGN KEY(session_id) REFERENCES sessions(id)
)
""",
)


PRESET_SCHEMA_SQL = (
    """
CREATE TABLE presets (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    scene TEXT NOT NULL,
    favorite INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 1,
    model_json TEXT NOT NULL,
    created_at TEXT NOT NULL
)
""",
    """
CREATE TABLE preset_applications (
    source_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    preset_id TEXT NOT NULL,
    preset_revision INTEGER NOT NULL,
    intensity REAL NOT NULL,
    base_revision_id INTEGER NOT NULL,
    result_revision_id INTEGER NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(source_id) REFERENCES sources(id),
    FOREIGN KEY(session_id) REFERENCES sessions(id)
)
""",
)

GEOMETRY_SCHEMA_SQL = (
    """
CREATE TABLE geometry_proposals (
    source_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    proposal_json TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL
)
""",
)

QUEUE_SCHEMA_SQL = (
    """
CREATE TABLE queue_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    lines_json TEXT NOT NULL,
    copyright TEXT,
    creator TEXT,
    priority INTEGER NOT NULL DEFAULT 0,
    position INTEGER NOT NULL,
    state TEXT NOT NULL,
    reason TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
)
""",
    """
CREATE TABLE queue_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    summary_json TEXT,
    keep_awake INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT
)
""",
)


AUTO_ADJUST_SCHEMA_SQL = (
    """
CREATE TABLE auto_adjustments (
    source_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    revision_id INTEGER NOT NULL,
    medida TEXT NOT NULL,
    no_limite INTEGER NOT NULL,
    exposicao REAL NOT NULL,
    updated_at TEXT NOT NULL
)
""",
)

STACK_SCHEMA_SQL = (
    """
CREATE TABLE stacks (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    group_id TEXT,
    position INTEGER NOT NULL,
    keep_all INTEGER NOT NULL DEFAULT 0
)
""",
    """
CREATE TABLE stack_members (
    stack_id TEXT NOT NULL,
    source_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    sharpness REAL NOT NULL,
    exposure TEXT NOT NULL,
    eyes TEXT NOT NULL,
    suggested INTEGER NOT NULL,
    chosen INTEGER NOT NULL,
    reason TEXT NOT NULL
)
""",
    "CREATE INDEX idx_stack_members_stack ON stack_members (stack_id)",
    """
CREATE TABLE stack_state (
    session_id TEXT PRIMARY KEY,
    criteria_json TEXT NOT NULL,
    built_at TEXT NOT NULL
)
""",
)

STACK_EXPOSURES = ("boa", "clara", "escura")
STACK_EYES = ("abertos", "fechados", stacks.EYES_UNAVAILABLE)
STACK_NOT_FOUND_TEXT = "Não foi possível encontrar este grupo de fotos parecidas."
STACK_FOREIGN_TEXT = "Esta foto não está neste grupo de fotos parecidas."
STACK_CRITERIA_TEXT = "Os critérios precisam ser ligados ou desligados."
DEFAULT_STACK_CRITERIA = {"nitidez": True, "exposicao": True, "olhos": False}
APPLY_MODES = ("copiar", "adaptar")
ADAPT_AUTHOR = "grupo-adaptado"
REDO_AUTHOR = "automática"  # F22: a redone automatic edit is still the program's own first edit

# ---- L05 (F24 + F25): dismissed alerts, overview, selection, autosave
DISMISSAL_SCHEMA_SQL = (
    """
CREATE TABLE IF NOT EXISTS alert_dismissals (
    source_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    alert TEXT NOT NULL,
    revision_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (source_id, alert)
)
""",
)
OVERVIEW_FILTERS = ("todas", "atencao", "falhas", "prontas", "aprovadas", "nao_aprovadas", "fora")
LEFT_OUT_MARK = "|f26"  # written after the time of a "left out" mark made by this version
LEFT_OUT = "review"  # F26: the old "marked to review" state now means "left out of the export"
DROP_APPROVAL = "DELETE FROM approvals WHERE source_id = ? AND status = 'approved'"
DROP_MODEL_MARK = "DELETE FROM preset_applications WHERE source_id = ?"
OVERVIEW_LIMIT = 200  # default page size of the overview listing
OVERVIEW_MAX_LIMIT = 500
SELECTION_MAX = 5000  # photo ids accepted in one selection request
AUTOMATIC_AUTHOR = "automática"  # revisions written by the program alone start with this
AUTOSAVE_AUTHOR = "individual-auto"
AUTOSAVE_WINDOW = 10.0  # seconds between saves of one photo that still merge into one undo step
AUTOSAVE_KEY_MAX = 40
SELECTION_AUTHOR = "selecao"
PLANNED_MODES = ("somar", "igualar")  # selection modes that only apply a previewed plan
EVEN_COUNTS = ("sequencias", "sem_sequencia", "luz_diferente", "fora")  # F54
# F52: the controls "somar" may move, each with the end of its range on both sides
SUM_LIMITS = {
    "exposure_ev": tone.MANUAL_EV_LIMIT,
    **dict.fromkeys(("highlights", "shadows", "whites", "blacks", "temperature"), 1.0),
    **dict.fromkeys(tone.OPTIONAL, 1.0),  # F56
}
FIX_AUTHOR = "correcao-aviso"
THUMB_MEMORY = 6  # linear thumbnails kept in memory for the photo being worked on
SCOPED_UNDO = ("photo", "approvals", "dismissal")
PHOTO_NOT_FOUND_TEXT = "Foto não encontrada."
SEEN_OLD_TEXT = "Esta foto mudou desde que foi aberta."  # F09
BAD_CONTROLS_TEXT = "Os valores dos ajustes são inválidos."
BAD_REQUEST_TEXT = "O pedido é inválido."
FOREIGN_IDS_TEXT = "Há fotos na seleção que não são deste ensaio."
TOO_MANY_TEXT = f"Selecione no máximo {SELECTION_MAX} fotos de cada vez."
BAD_REFERENCE_TEXT = "A foto de referência precisa ser uma foto legível deste ensaio."
NO_SUCH_ALERT_TEXT = "Esta foto não tem este aviso."
UNREADABLE_NOW_TEXT = (
    "Não foi possível ler esta foto agora, então nada foi guardado. "
    "Confira se o arquivo continua na pasta das fotos."
)
FIX_WOULD_ALERT_TEXT = (
    "Esta correção criaria outro aviso nesta foto, então não foi aplicada. "
    'Ajuste à mão ou clique em "Está bom assim".'
)
NOT_FAILING_TEXT = "Esta foto não está com falha de leitura."
RETRY_ON_OPEN_MAX = 50  # failures read again when the session opens; more waits for the button
PLAN_TTL = 120.0  # seconds a previewed plan may be reused by the apply that follows it
PLAN_MEMORY = 2  # previewed plans kept at a time
STOPPED_ACTION = {"parado": True, "texto": "Parado. Nenhuma foto mudou."}  # F47

# SESSAO-RAPIDA-BEGIN: thumbnails kept in memory and photos measured side by side
# F47: room for 2,000 thumbnails up to 4:3 in float32. Half precision was tried and left out:
# the steps of `tone.fit` turn its rounding into differences of up to 0.5 EV.
THUMB_STORE_BYTES = 1152 * 1024 * 1024  # linear 256 px thumbnails kept for the whole program
WORKERS = max(1, min(6, os.cpu_count() or 1))  # photos read and measured at the same time


class _ThumbStore:
    """Linear thumbnails by key, the least recently used dropped first beyond `limit` bytes.

    Each entry carries the stamp (path, size, modification time) of the file it came from:
    a lookup with another stamp finds nothing, so a moved, rewritten or missing file is read
    again as before. The arrays are read-only: several threads use the same one.
    """

    def __init__(self, limit):
        self.limit = int(limit)
        self.used = 0
        self._items = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def stamp(path):
        info = os.stat(path)
        return (str(path), info.st_size, info.st_mtime_ns)

    def get(self, key, stamp):
        with self._lock:
            found = self._items.get(key)
            if found is None or found[1] != stamp:
                return None
            self._items.move_to_end(key)
            return found[0]

    def put(self, key, stamp, thumb):
        """Keep `thumb`; returns the read-only array kept, or None when it does not fit."""
        kept = np.asarray(thumb, dtype=np.float32).view()
        kept.flags.writeable = False
        with self._lock:
            old = self._items.pop(key, None)
            if old is not None:
                self.used -= old[0].nbytes
            if kept.nbytes > self.limit:
                return None
            while self.used + kept.nbytes > self.limit:
                _, (gone, _) = self._items.popitem(last=False)
                self.used -= gone.nbytes
            self._items[key] = (kept, stamp)
            self.used += kept.nbytes
        return kept

    def clear(self):
        with self._lock:
            self._items.clear()
            self.used = 0


_THUMBS = _ThumbStore(THUMB_STORE_BYTES)


def _parallel(work, items):
    """`[work(item) for item in items]`, computed by up to WORKERS threads, in order."""
    items = list(items)
    if len(items) < 2 or WORKERS < 2:
        return [work(item) for item in items]
    with ThreadPoolExecutor(max_workers=min(WORKERS, len(items))) as pool:
        return list(pool.map(work, items))


WORK_TEXTS = {"lendo": "Lendo as fotos", "editando": "Editando"}
WORK_PLAIN = {"preparando": "Preparando…", "gravando": "Gravando as mudanças…"}
WORK_KINDS = {  # what the screen calls it, and why another long work is refused
    "refazer": ("Refazendo a edição automática", "O programa está refazendo a edição automática"),
    "adaptar": ("Ajustando as fotos selecionadas", "O programa está adaptando fotos"),
    "igualar": ("Igualando as fotos selecionadas", "O programa está igualando fotos"),
    "todas": ("Aplicando a todas as fotos", "O programa está aplicando ajustes às fotos"),
}


class _Work:
    """One long action of a session (redo, adapt): what the screen shows and its Stop (F47)."""

    def __init__(self, kind=None):
        self.kind = kind
        self.cancel = threading.Event()
        self.stage, self.done, self.total = "preparando", 0, 0
        self._lock = threading.Lock()

    def begin(self, stage, total):
        with self._lock:
            self.stage, self.done, self.total = stage, 0, total

    def stop_if(self):
        opening.stop_if(self.cancel)

    def stop(self):
        with self._lock:
            if self.stage != "gravando":  # too late: it would promise what will not happen
                self.cancel.set()

    def commit(self):
        """The last moment a Stop still means nothing changes; from here on it writes."""
        with self._lock:
            opening.stop_if(self.cancel)
            self.stage, self.done, self.total = "gravando", 0, 0

    def each(self, work):
        """`work` for one photo: not started once stopped, counted once done."""

        def one(item):
            self.stop_if()
            found = work(item)
            with self._lock:
                self.done += 1
            return found

        return one

    def view(self):
        with self._lock:
            stage, done, total = self.stage, self.done, self.total
        stopping = self.cancel.is_set()
        if stopping:
            text = "Parando…"
        elif stage in WORK_PLAIN:
            text = WORK_PLAIN[stage]
        else:
            text = f"{WORK_TEXTS[stage]}: {done} de {total}"
        part = round(done / total, 4) if total else 0.0
        return {
            "estado": "parando" if stopping else stage,
            "titulo": WORK_KINDS[self.kind][0] if self.kind else "",
            "texto": text,
            "feitas": done,
            "total": total,
            "fracao": 1.0 if stage == "gravando" else part,
        }


# SESSAO-RAPIDA-END


def _autosave_clock():
    return time.time()


def _plan_clock():
    return time.monotonic()


def _count_pt(count):
    """1234 -> '1.234', the way numbers are written in Brazil."""
    return f"{int(count):,}".replace(",", ".")


def _photos_pt(count, singular="foto", plural="fotos"):
    return f"{_count_pt(count)} {singular if count == 1 else plural}"


def _now_iso():
    return datetime.now(UTC).isoformat(timespec="seconds")


def _camera_label_for(cameras):
    ordered = []
    for cam in cameras:
        label = (cam or "").strip() or "Câmera sem identificação"
        if label not in ordered:
            ordered.append(label)
    return " + ".join(ordered) if ordered else "Câmera sem identificação"


def _integrity_ok(path):
    conn = sqlite3.connect(str(path))
    try:
        rows = conn.execute("PRAGMA integrity_check").fetchall()
    finally:
        conn.close()
    return rows == [("ok",)]


def _backup_database(conn, db_file, version=1):
    """Copy the database with the SQLite backup API to a brand-new sibling file."""
    for attempt in range(1, 1000):
        suffix = f".v{version}.bak" if attempt == 1 else f".v{version}.{attempt}.bak"
        target = db_file.with_name(db_file.name + suffix)
        try:
            os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            continue
        break
    else:
        raise ValueError("Não foi possível criar a cópia de segurança do banco")
    # `conn` holds the write lock; a separate reader connection copies the committed state.
    reader = sqlite3.connect(str(db_file))
    dest = sqlite3.connect(str(target))
    try:
        reader.backup(dest)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    finally:
        dest.close()
        reader.close()
    return target


class DatabaseTooNew(ValueError):
    """The database was saved by a newer program version; it is never touched."""


TOO_NEW_MESSAGE = (
    "Este ensaio foi salvo por uma versão mais nova do programa. Atualize o programa para abrir."
)


def _step_v1_to_v2(conn):
    for statement in EXPORT_SCHEMA_SQL:
        conn.execute(statement)


def _step_v2_to_v3(conn):
    for statement in PRESET_SCHEMA_SQL:
        conn.execute(statement)


def _step_v3_to_v4(conn):
    for statement in QUEUE_SCHEMA_SQL:
        conn.execute(statement)


def _step_v4_to_v5(conn):
    for statement in GEOMETRY_SCHEMA_SQL:
        conn.execute(statement)


def _step_v5_to_v6(conn):
    for statement in AUTO_ADJUST_SCHEMA_SQL:
        conn.execute(statement)


def _step_v6_to_v7(conn):
    for statement in STACK_SCHEMA_SQL:
        conn.execute(statement)


def _step_v7_to_v8(conn):
    for statement in DISMISSAL_SCHEMA_SQL:
        conn.execute(statement)


# SESSAO-RAPIDA-BEGIN: v9 finds a photo's last revision by index instead of reading them all
REVISION_INDEX_SQL = (
    """
CREATE INDEX IF NOT EXISTS recipe_revisions_by_source
ON recipe_revisions (source_id, revision_number)
""",
)


def _step_v8_to_v9(conn):
    for statement in REVISION_INDEX_SQL:
        conn.execute(statement)


# SESSAO-RAPIDA-END


# F32-BEGIN
MEMBERS_SQL = """CREATE TABLE IF NOT EXISTS session_members (
    session_id TEXT NOT NULL REFERENCES sessions(id),
    position INTEGER NOT NULL, rel_path TEXT NOT NULL,
    PRIMARY KEY(session_id, position), UNIQUE(session_id, rel_path))"""


def _step_v9_to_v10(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(sessions)")}
    if "source_mode" not in cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN source_mode TEXT NOT NULL DEFAULT 'pasta'")
    conn.execute(MEMBERS_SQL)
    for row in conn.execute("SELECT id FROM sessions").fetchall():
        names = conn.execute(
            "SELECT rel_path FROM sources WHERE session_id = ? ORDER BY position, rel_path",
            (row[0],),
        ).fetchall()
        conn.executemany(
            "INSERT OR IGNORE INTO session_members VALUES (?, ?, ?)",
            [(row[0], i, name[0]) for i, name in enumerate(names)],
        )


# F32-END


# F33-BEGIN: the library of sessions, kept up to date by the database itself
LIBRARY_SQL = """CREATE TABLE IF NOT EXISTS library (
    session_id TEXT PRIMARY KEY REFERENCES sessions(id),
    last_used_at TEXT NOT NULL,
    saved_at TEXT NOT NULL,
    changes INTEGER NOT NULL DEFAULT 0,
    step TEXT,
    photo_id TEXT,
    hidden INTEGER NOT NULL DEFAULT 0,
    incomplete INTEGER NOT NULL DEFAULT 0,
    copy_at TEXT,
    copy_name TEXT,
    copy_dir TEXT,
    copy_changes INTEGER
)"""
# last_used_at always has microseconds, so that the text order is the time order
_USED_SQL = "COALESCE(strftime('%Y-%m-%dT%H:%M:%S', {0}) || '.000000+00:00', {0})"
_MARK_SQL = (
    "UPDATE library SET changes = changes + 1, "
    "saved_at = strftime('%Y-%m-%dT%H:%M:%f+00:00','now') WHERE session_id = {0}"
)
# (table, event, WHEN clause or None): each one is a decision of hers being written
_DECISIONS = (
    ("recipe_revisions", "INSERT", None),
    ("approvals", "INSERT", None),
    ("approvals", "UPDATE", None),
    ("approvals", "DELETE", None),
    ("groups", "INSERT", None),
    ("groups", "UPDATE", ("position", "camera_label", "reference_source_id")),
    ("groups", "DELETE", None),
    (
        "sources",
        "UPDATE OF group_id, is_exception, current_revision_id, rel_path",
        ("group_id", "is_exception", "current_revision_id", "rel_path"),
    ),
    ("alert_dismissals", "INSERT", None),
    ("alert_dismissals", "UPDATE", None),
    ("alert_dismissals", "DELETE", None),
    ("preset_applications", "INSERT", None),
    ("preset_applications", "UPDATE", None),
    ("preset_applications", "DELETE", None),
    ("stacks", "UPDATE OF keep_all", ("keep_all",)),
    ("stack_members", "UPDATE OF chosen", ("chosen",)),
    ("sessions", "UPDATE OF source_dir", ("source_dir",)),
)


def _library_triggers():
    yield (
        "CREATE TRIGGER IF NOT EXISTS library_new_session AFTER INSERT ON sessions BEGIN "
        "INSERT OR IGNORE INTO library (session_id, last_used_at, saved_at) "
        f"VALUES (NEW.id, {_USED_SQL.format('NEW.created_at')}, NEW.created_at); END"
    )
    for table, event, columns in _DECISIONS:
        row = "OLD" if event == "DELETE" else "NEW"
        key = f"{row}.id" if table == "sessions" else f"{row}.session_id"
        when = ""
        if columns:
            when = "WHEN " + " OR ".join(f"OLD.{c} IS NOT NEW.{c}" for c in columns) + " "
        name = f"library_{table}_{event.split()[0].lower()}"
        yield (
            f"CREATE TRIGGER IF NOT EXISTS {name} AFTER {event} ON {table} {when}"
            f"BEGIN {_MARK_SQL.format(key)}; END"
        )


def _step_v10_to_v11(conn):
    conn.execute(LIBRARY_SQL)
    conn.execute("CREATE INDEX IF NOT EXISTS sources_by_session ON sources (session_id, rel_path)")
    columns = {r[1] for r in conn.execute("PRAGMA table_info(sources)")}
    for column in ("check_size", "check_mtime_ns"):
        if column not in columns:
            conn.execute(f"ALTER TABLE sources ADD COLUMN {column} INTEGER")
    conn.execute(
        "INSERT OR IGNORE INTO library (session_id, last_used_at, saved_at) "
        f"SELECT s.id, {_USED_SQL.format('s.created_at')}, COALESCE((SELECT MAX(r.created_at) "
        "FROM recipe_revisions r WHERE r.session_id = s.id), s.created_at) FROM sessions s"
    )
    for statement in _library_triggers():
        conn.execute(statement)


# F33-END


# F09-BEGIN: what is learned from her corrections
def _step_v11_to_v12(conn):
    for statement in learnstore.SCHEMA_SQL:
        conn.execute(statement)


# F09-END


# AVISO-JPG-BEGIN: what opening the session found that she has to know before delivering
ENTRY_NOTICES_SQL = """CREATE TABLE IF NOT EXISTS entry_notices (
    session_id TEXT PRIMARY KEY REFERENCES sessions(id), small_jpegs INTEGER NOT NULL)"""


def _step_v12_to_v13(conn):
    conn.execute(ENTRY_NOTICES_SQL)


# AVISO-JPG-END


# FACES-BEGIN: where the faces are (F77) and the clock of each camera (F66, born empty)
FACES_SCHEMA_SQL = (
    """CREATE TABLE IF NOT EXISTS photo_faces (
        source_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, sha256 TEXT NOT NULL,
        detector TEXT NOT NULL, estado TEXT NOT NULL, caixas_json TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS camera_clock (
        session_id TEXT NOT NULL, camera TEXT NOT NULL, seconds INTEGER NOT NULL,
        PRIMARY KEY (session_id, camera))""",
)
FACE_STOP_SECONDS = 5.0
FACE_PAUSE_SECONDS = 0.5  # while photos are being recorded


def _step_v13_to_v14(conn):
    for statement in FACES_SCHEMA_SQL:
        conn.execute(statement)


# FACES-END


# Each step upgrades the schema from `key` to `key + 1`; add one step per new SCHEMA_VERSION.
MIGRATIONS = {
    1: _step_v1_to_v2,
    2: _step_v2_to_v3,
    3: _step_v3_to_v4,
    4: _step_v4_to_v5,
    5: _step_v5_to_v6,
    6: _step_v6_to_v7,
    7: _step_v7_to_v8,
    8: _step_v8_to_v9,
    9: _step_v9_to_v10,
    10: _step_v10_to_v11,  # F33
    11: _step_v11_to_v12,  # F09
    12: _step_v12_to_v13,  # F48
    13: _step_v13_to_v14,  # F77
}


def _migrate(conn, db_file):
    """Back up once, then run every pending step in one transaction (all or nothing)."""
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError:
        raise ValueError("O banco da sessão está em uso por outra janela; tente de novo.") from None
    backup = None
    try:
        # Re-read under the write lock so concurrent openers migrate only once.
        start = conn.execute("PRAGMA user_version").fetchone()[0]
        if start == SCHEMA_VERSION:
            conn.rollback()
            return
        if start > SCHEMA_VERSION:
            raise DatabaseTooNew(TOO_NEW_MESSAGE)
        if any(step not in MIGRATIONS for step in range(start, SCHEMA_VERSION)):
            raise ValueError("Versão do banco incompatível")
        try:
            backup = _backup_database(conn, db_file, start)
        except (sqlite3.Error, OSError) as exc:
            raise ValueError("Não foi possível criar a cópia de segurança do banco") from exc
        if not _integrity_ok(backup):
            raise ValueError("A cópia de segurança do banco não passou na verificação")
        for step in range(start, SCHEMA_VERSION):
            MIGRATIONS[step](conn)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
    except BaseException:
        conn.rollback()
        if backup is not None:
            backup.unlink(missing_ok=True)
        raise


def _add_column(conn, table, column):
    try:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} INTEGER")
    except sqlite3.OperationalError as exc:  # F33: another opener added it just now
        if "duplicate column" not in str(exc):
            raise
    conn.commit()


# F33-BEGIN: did this thread commit a decision? (tells "not saved" from "saved, not shown")
_COMMITS = threading.local()


def decisions_committed():
    return getattr(_COMMITS, "count", 0)


class _Connection(sqlite3.Connection):
    decided = False

    def _finish(self, commit):
        decided, self.decided = self.decided, False
        result = commit()  # raises when nothing was committed
        if decided:
            _COMMITS.count = decisions_committed() + 1
        return result

    def commit(self):
        return self._finish(super().commit)

    def rollback(self):
        self.decided = False
        super().rollback()

    def __exit__(self, kind, value, trace):
        leave = super().__exit__
        if kind is None:
            return self._finish(lambda: leave(kind, value, trace))
        self.decided = False
        return leave(kind, value, trace)


def _watch_decisions(conn):
    """Temporary triggers of this connection only: nothing is added to the file."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'library'").fetchone():
        return
    # F43: a weak reference, or the connection holds itself in a cycle the collector cannot see
    mine = weakref.ref(conn)
    conn.create_function("f33_decided", 0, lambda: setattr(mine(), "decided", True))
    events = ("UPDATE OF changes, hidden, step ON library", "INSERT ON presets",
              "UPDATE ON presets", "DELETE ON presets")  # fmt: skip
    for number, event in enumerate(events):
        conn.execute(
            f"CREATE TEMP TRIGGER f33_watch_{number} AFTER {event} BEGIN SELECT f33_decided(); END"
        )


# F33-END


# F33-BEGIN: a new database is created whole or not at all
UNFINISHED_TEXT = (
    "O banco dos ensaios está incompleto e não pode ser aberto. Nada foi alterado. "
    "Peça ajuda a quem cuida do programa."
)


class DatabaseUnfinished(DatabaseTooNew):
    """No version but sessions inside: never touched (shown like the other refusals)."""


def _create_database(conn):
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError:
        raise ValueError("O banco da sessão está em uso por outra janela; tente de novo.") from None
    try:
        if conn.execute("PRAGMA user_version").fetchone()[0]:  # another opener was first
            conn.rollback()
            return
        known = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'sessions'").fetchone()
        if known and conn.execute("SELECT 1 FROM sessions LIMIT 1").fetchone():
            raise DatabaseUnfinished(UNFINISHED_TEXT)
        for statement in (
            *SCHEMA_SQL.split(";"),
            *EXPORT_SCHEMA_SQL,
            *PRESET_SCHEMA_SQL,
            *QUEUE_SCHEMA_SQL,
            *GEOMETRY_SCHEMA_SQL,
            *AUTO_ADJUST_SCHEMA_SQL,
            *STACK_SCHEMA_SQL,
            *DISMISSAL_SCHEMA_SQL,
            *REVISION_INDEX_SQL,  # SESSAO-RAPIDA
        ):
            # a half-created file (no session in it) is completed; nothing is dropped
            statement = re.sub(
                r"^\s*CREATE (TABLE|INDEX) (?!IF NOT EXISTS)",
                r"CREATE \1 IF NOT EXISTS ",
                statement,
            )
            if statement.strip():
                conn.execute(statement)
        if SCHEMA_VERSION >= 10:
            _step_v9_to_v10(conn)
        if SCHEMA_VERSION >= 11:
            _step_v10_to_v11(conn)
        if SCHEMA_VERSION >= 12:
            _step_v11_to_v12(conn)
        if SCHEMA_VERSION >= 13:
            _step_v12_to_v13(conn)
        if SCHEMA_VERSION >= 14:
            _step_v13_to_v14(conn)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


# F33-END


def _open_db(db_path):
    db_file = Path(db_path).absolute()
    db_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    conn = sqlite3.connect(str(db_file), check_same_thread=False, factory=_Connection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            _create_database(conn)
            version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise DatabaseTooNew(TOO_NEW_MESSAGE)
        if version < SCHEMA_VERSION:
            _migrate(conn, db_file)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(sources)").fetchall()}
        if "iso" not in cols:
            _add_column(conn, "sources", "iso")
        job_cols = {r[1] for r in conn.execute("PRAGMA table_info(export_jobs)").fetchall()}
        for column in ("batch_id", "batch_pos"):  # F13: groups the jobs of one pass
            if job_cols and column not in job_cols:
                _add_column(conn, "export_jobs", column)
        _watch_decisions(conn)  # F33
    except BaseException:
        conn.close()
        raise
    return conn


def _tone_changed(before, after):
    """True when light, colour or detail differ; a crop or rotation alone is not a tone change."""

    def tone_part(controls):
        return {k: v for k, v in tone.normalize_controls(controls).items() if k != "geometry"}

    return tone_part(before) != tone_part(after)


def _merge_controls_for_photo(existing_controls, incoming, iso, *, allow_geometry=False):
    """Light and colour merge. Geometry is per photo: it comes only from the photo itself,
    or from an explicit individual adjustment (`allow_geometry`); None never clears it."""
    if type(incoming) is not dict:
        raise ValueError("Controles devem ser um dicionário")
    base = tone.normalize_controls(existing_controls or tone.neutral())
    candidate = {**base, **incoming}
    if not allow_geometry or incoming.get("geometry") is None:
        candidate.pop("geometry", None)
        if "geometry" in base:
            candidate["geometry"] = base["geometry"]
    if incoming.get("wb") is None:
        candidate["wb"] = base["wb"]
    if "detail" in incoming:  # DETALHE: by family; object is manual, None is automatic
        candidate["detail"] = _merge_detail(base.get("detail"), incoming["detail"])
    normalized = tone.normalize_controls(candidate)
    only_detail = set(incoming) == {"detail"}  # DETALHE: nothing else was asked to change
    if not only_detail and ("denoise" not in incoming or "sharpen" not in incoming):
        if iso is not None and int(iso) > 0:
            auto_denoise, auto_sharpen = tone.noise(int(iso), normalized["exposure_ev"])
        else:
            auto_denoise, auto_sharpen = base["denoise"], base["sharpen"]
        if "denoise" not in incoming:
            normalized["denoise"] = auto_denoise
        if "sharpen" not in incoming:
            normalized["sharpen"] = auto_sharpen
    return normalized


# DETALHE-BEGIN
def _merge_detail(existing, incoming):
    """The families sent replace the stored ones; the others stay. None clears them all."""
    if incoming is None:
        return None
    return {**(existing or {}), **tone.check_detail(incoming)}


# DETALHE-END


class StackNotFound(ValueError):
    """The stack id does not exist in this session."""


def _split_alerts(all_alerts, dismissed):
    """(pending, dismissed) of one photo. "Falha de leitura" can never be dismissed."""
    gone = [a for a in all_alerts if a in dismissed and a != alerts.ALERT_READ_FAILURE]
    return [a for a in all_alerts if a not in gone], gone


def clean_stack_criteria(raw):
    """Validated criteria; the eye criterion is accepted but ignored (no detector with eyes)."""
    if raw is None:
        return dict(DEFAULT_STACK_CRITERIA)
    if not isinstance(raw, dict):
        raise ValueError(STACK_CRITERIA_TEXT)  # noqa: TRY004 - plain text for the screen
    out = dict(DEFAULT_STACK_CRITERIA)
    for key in DEFAULT_STACK_CRITERIA:
        if key in raw:
            if not isinstance(raw[key], bool):
                raise ValueError(STACK_CRITERIA_TEXT)
            out[key] = raw[key]
    out["olhos"] = False
    return out


def stack_id_for(session_id, source_ids):
    """Stable id: the same set of photos always yields the same stack id."""
    digest = hashlib.sha1(f"{session_id}|{','.join(sorted(source_ids))}".encode()).hexdigest()
    return "k" + digest[:12]


def _capture_epoch(text):
    moment = groups.moment(text)
    return None if moment is None else (moment - datetime(1970, 1, 1)).total_seconds()


# RELOGIO-BEGIN
def _corrected(capture, camera, clock):
    """The time read from the file plus the difference of its camera (F66)."""
    moment = groups.moment(capture)
    if moment is None or not clock.get(camera):
        return capture
    try:
        return (moment + timedelta(seconds=clock[camera])).strftime("%Y:%m:%d %H:%M:%S")
    except OverflowError:
        return capture


# RELOGIO-END


class RevisionConflict(ValueError):
    """The visible recipe was replaced before the decision was saved."""


class ReviewRefused(ValueError):
    """A request refused with a plain Portuguese sentence that the screen may show as is."""


class PhotoNotFound(ReviewRefused):
    """The photo id does not exist in this session."""


class GroupNotFound(ReviewRefused):
    """The group id does not exist in this session."""


class OriginMissing(ReviewRefused):
    """The photo folder cannot be reached right now: nothing may be computed or written."""


# REPARO-ESTADO-BEGIN
def _state_copy(value):
    """Copy of the plain JSON-like state (dicts, lists, scalars): far cheaper than deepcopy."""
    if type(value) is dict:
        return {key: _state_copy(item) for key, item in value.items()}
    if type(value) is list:
        return [_state_copy(item) for item in value]
    return value


# REPARO-ESTADO-END


class ReviewSession:
    """Thread-safe persistent review session backed by versioned SQLite."""

    def __init__(self, conn, db_path, session_id, detector=None):
        self._conn = conn
        self.db_path = Path(db_path).absolute()
        self.session_id = session_id
        self._detector = alerts.YuNetFaceDetector() if detector is None else detector
        self._lock = threading.RLock()
        self._unmarked = set()  # F33: changed photos whose mark could not be written yet
        # FACES-BEGIN
        self._faces_stop = threading.Event()
        self._faces_thread = None
        self._faces_searching = False
        # FACES-END

    def close(self):
        self.stop_face_search()  # FACES
        with self._lock:
            self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    # FACES-BEGIN (C1): the faces kept, and the search of a session made before them
    def _can_find_faces(self):
        return bool(getattr(self._detector, "available", True))

    def face_boxes(self, source_id):
        """{"estado", "caixas"} of one photo, on the original upright frame (no crop or turn).

        `estado`: "ok", "sem_rosto" or "falha" when searched; else "pendente", or
        "indisponivel" without a detector. Boxes: {"x", "y", "w", "h", "score"}, 0..1.
        `alerts.faces_as_shown` puts them on the photo as it is shown.
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT f.estado, f.caixas_json FROM photo_faces f "
                "JOIN sources s ON s.id = f.source_id AND s.sha256 = f.sha256 "
                "WHERE s.session_id = ? AND s.id = ? AND f.detector = ?",
                (self.session_id, source_id, alerts.DETECTOR_VERSION),
            ).fetchone()
        if row is None:
            estado = "pendente" if self._can_find_faces() else "indisponivel"
            return {"estado": estado, "caixas": []}
        return {"estado": row["estado"], "caixas": json.loads(row["caixas_json"])}

    def _faces_for_frame(self, source_id, controls, sess, row):
        """The kept boxes on the photo as it is shown, in the form `detect_faces` answers."""
        found = self.face_boxes(source_id)
        boxes = found["caixas"]
        change = (controls or {}).get("geometry")
        if boxes and change:
            thumb = self._linear_thumb(sess, row)
            if thumb is None:
                boxes = []
            else:
                boxes = alerts.faces_as_shown(boxes, change, thumb.shape[1], thumb.shape[0])
        status = found["estado"] if found["estado"] != "pendente" else "indisponivel"
        return {"boxes": boxes, "status": status}

    def _save_faces(self, source_id, sha256, found):
        self._conn.execute(
            "INSERT OR REPLACE INTO photo_faces "
            "(source_id, session_id, sha256, detector, estado, caixas_json) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                source_id,
                self.session_id,
                sha256,
                alerts.DETECTOR_VERSION,
                found["estado"],
                json.dumps(found["caixas"]),
            ),
        )

    def _faces_searched(self):
        """{(photo, content hash): estado} of what the detector of this version looked at."""
        return {
            (r["source_id"], r["sha256"]): r["estado"]
            for r in self._conn.execute(
                "SELECT source_id, sha256, estado FROM photo_faces "
                "WHERE session_id = ? AND detector = ?",
                (self.session_id, alerts.DETECTOR_VERSION),
            )
        }

    def _faces_progress(self, photos):
        """C2: {"estado", "feitas", "total"} over the readable rows of the session.

        `feitas` counts only photos really examined; one that could not be read stays pending.
        A detector that failed on everything it looked at is "indisponivel".
        """
        readable = [r for r in photos if r["readable"]]
        total = len(readable)
        if not self._can_find_faces():
            return {"estado": "indisponivel", "feitas": 0, "total": total}
        searched = self._faces_searched()
        found = [searched.get((r["id"], r["sha256"])) for r in readable]
        failed = found.count("falha")
        done = sum(1 for estado in found if estado in ("ok", "sem_rosto"))
        complete = done + failed >= total
        if failed and not done and (complete or not self._faces_searching):
            estado = "indisponivel"
        else:
            estado = "ok" if complete else "procurando"
        return {"estado": estado, "feitas": done, "total": total}

    def start_face_search(self, busy=None, after=None):
        """Search, in the background, the photos without boxes and those that failed. Never
        changes recipe, revision or choice. `busy()` true makes it wait (recording); `after()`
        is called when a search that found some face ends."""
        with self._lock:
            running = self._faces_thread
            if self._faces_stop.is_set() or (running is not None and running.is_alive()):
                return
            if not self._can_find_faces():
                return
            searched = self._faces_searched()
            folder = Path(self._session_row()["source_dir"])
            pending = [
                dict(r)
                for r in self._conn.execute(
                    "SELECT id, rel_path, sha256, kind FROM sources "
                    "WHERE session_id = ? AND readable = 1 AND sha256 != ''",
                    (self.session_id,),
                )
                if searched.get((r["id"], r["sha256"])) not in ("ok", "sem_rosto")
            ]
            if not pending:
                return
            self._faces_searching = True
            self._faces_thread = threading.Thread(
                target=self._search_faces,
                args=(folder, pending, busy, after),
                name="fotolote-rostos",
                daemon=True,
            )
            self._faces_thread.start()

    def _search_faces(self, folder, pending, busy, after):
        boxes = False
        for row in pending:
            vez.esperar(self._faces_stop.is_set)  # F84: the screen goes first
            while busy is not None and busy() and not self._faces_stop.is_set():
                self._faces_stop.wait(FACE_PAUSE_SECONDS)
            if self._faces_stop.is_set():
                return
            try:
                found = self._find_in_file(folder / row["rel_path"], row)
                if found is None:
                    continue
                with self._lock:
                    if self._faces_stop.is_set():
                        return
                    with self._conn:
                        self._save_faces(row["id"], row["sha256"], found)
                        if found["caixas"]:
                            self._mark_stacks_stale()
                    boxes = boxes or bool(found["caixas"])
            except Exception as exc:  # noqa: BLE001 - the search never disturbs the program
                applog.log_event("rostos_falhou", erro=type(exc).__name__)
        with self._lock:
            self._faces_searching = False
            self._kept_state = None  # "procurando" may have become something else
        if boxes and after is not None and not self._faces_stop.is_set():
            try:
                after()
            except Exception as exc:  # noqa: BLE001
                applog.log_event("rostos_falhou", erro=type(exc).__name__)

    def _find_in_file(self, path, row):
        """Faces of the file the session knows; None when it cannot be read as it was."""
        try:
            data = opening.read_file(path)
            if hashlib.sha256(data).hexdigest() != row["sha256"]:
                return None
            with features.face_views() as views:
                features.linear_thumbnail(io.BytesIO(data), row["kind"])
        except Exception:  # noqa: BLE001 - an unreadable photo is left for another time
            return None
        return alerts.find_faces(views[0], self._detector) if views else None

    def wait_face_search(self, timeout):
        """True when no search is running any more."""
        thread = self._faces_thread
        if thread is not None:
            thread.join(timeout)
            return not thread.is_alive()
        return True

    def stop_face_search(self):
        self._faces_stop.set()
        self.wait_face_search(FACE_STOP_SECONDS)

    # FACES-END

    # F33-BEGIN: what the library says about this session
    def _library_row(self):
        return self._conn.execute(
            "SELECT * FROM library WHERE session_id = ?", (self.session_id,)
        ).fetchone()

    def _library_block(self):
        row = self._library_row()
        return {
            "nome": _folder_names(self._session_row()["source_dir"])[0],
            "salvo_em": row and row["saved_at"],
            "etapa": row and row["step"],
            "foto": row and row["photo_id"],
        }

    def saved_info(self):
        """When the last decision was committed, and how many decisions were written."""
        with self._lock:
            row = self._library_row()
        return {"salvo_em": row and row["saved_at"], "mudancas": row["changes"] if row else 0}

    # F34-BEGIN: the copy of the adjustments
    @contextmanager
    def consistent_read(self):
        """Reads inside see one picture of the database; writers wait for the end."""
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                yield
            finally:
                self._conn.rollback()  # nothing was written

    def record_copy(self, name, directory, changes):
        """Note a finished copy; not a decision. Returns when it was made."""
        at = datetime.now().astimezone().isoformat(timespec="seconds")
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE library SET copy_at = ?, copy_name = ?, copy_dir = ?, copy_changes = ? "
                "WHERE session_id = ?",
                (at, name, str(directory), changes, self.session_id),
            )
        return at

    # F34-END

    def photo_count(self):
        with self._lock:
            return self._conn.execute(
                "SELECT COUNT(*) FROM sources WHERE session_id = ?", (self.session_id,)
            ).fetchone()[0]

    def touch(self, step=None, photo_id=None):
        """Used now; with `step`, also where she stopped. Never counts as a decision."""
        with self._lock:
            before = self._write_mark()
            with self._conn:
                _write_place(self._conn, self.session_id, step, photo_id)
            kept = self.__dict__.get("_kept_state")
            if kept is not None and kept[0] == before:  # only the library block changed
                block = self._library_block()
                self._kept_state = (self._write_mark(), {**kept[1], "biblioteca": block})

    # F33-END

    # F32-BEGIN
    def source_scope(self):
        with self._lock:
            mode = self._session_row()["source_mode"]
            rows = self._conn.execute(
                "SELECT rel_path FROM session_members WHERE session_id = ? ORDER BY position",
                (self.session_id,),
            ).fetchall()
        return {"modo": mode, "membros": [r[0] for r in rows]}

    # F32-END

    def _session_row(self):
        row = self._conn.execute(
            "SELECT * FROM sessions WHERE id = ?", (self.session_id,)
        ).fetchone()
        if row is None:
            raise ValueError("Sessão não encontrada")
        return row

    def _capture_snapshot(self):
        grp_rows = [
            dict(r)
            for r in self._conn.execute(
                "SELECT id, position, camera_label, reference_source_id "
                "FROM groups WHERE session_id = ? ORDER BY position ASC",
                (self.session_id,),
            ).fetchall()
        ]
        src_rows = [
            dict(r)
            for r in self._conn.execute(
                "SELECT id, group_id, position, is_exception, exception_reason, "
                "in_sample, alerts_json, detector_status, current_revision_id "
                "FROM sources WHERE session_id = ? ORDER BY id ASC",
                (self.session_id,),
            ).fetchall()
        ]
        app_rows = [
            dict(r)
            for r in self._conn.execute(
                "SELECT source_id, status, recipe_revision_id, updated_at "
                "FROM approvals WHERE session_id = ? ORDER BY source_id ASC",
                (self.session_id,),
            ).fetchall()
        ]
        preset_rows = [
            dict(r)
            for r in self._conn.execute(
                "SELECT source_id, preset_id, preset_revision, intensity, base_revision_id, "
                "result_revision_id, updated_at FROM preset_applications "
                "WHERE session_id = ? ORDER BY source_id ASC",
                (self.session_id,),
            ).fetchall()
        ]
        auto_rows = [
            dict(r)
            for r in self._conn.execute(
                "SELECT source_id, revision_id, medida, no_limite, exposicao, updated_at "
                "FROM auto_adjustments WHERE session_id = ? ORDER BY source_id ASC",
                (self.session_id,),
            ).fetchall()
        ]
        return {
            "groups": grp_rows,
            "sources": src_rows,
            "approvals": app_rows,
            "preset_applications": preset_rows,
            "auto_adjustments": auto_rows,
        }

    # RELOGIO-BEGIN
    def camera_clock(self):
        """{camera: seconds to add to its time}; empty until she uses "Mesmo momento"."""
        with self._lock:
            return dict(
                self._conn.execute(
                    "SELECT camera, seconds FROM camera_clock WHERE session_id = ?",
                    (self.session_id,),
                ).fetchall()
            )

    def _write_clock(self, clock):
        self._conn.execute("DELETE FROM camera_clock WHERE session_id = ?", (self.session_id,))
        self._conn.executemany(
            "INSERT INTO camera_clock VALUES (?, ?, ?)",
            [(self.session_id, camera, seconds) for camera, seconds in clock.items()],
        )
        # no trigger on this table: the saved copy of the session goes out of date too
        self._conn.execute(_MARK_SQL.format("?"), (self.session_id,))

    def _write_order(self, groups_at, sources_at, clock):
        """Only places and the clock, never a choice: `*_at` = [(position, id)]."""
        self._conn.executemany("UPDATE groups SET position = ? WHERE id = ?", groups_at)
        self._conn.executemany("UPDATE sources SET position = ? WHERE id = ?", sources_at)
        self._write_clock(clock)

    def _apply_clock(self, layout, order, members, clock):
        """One transaction and one undo step; called under the lock by `regroup.clock`."""
        now = [m for g in layout if g["id"] in members for m in g["members"]]
        places = dict(
            self._conn.execute(
                "SELECT id, position FROM sources WHERE session_id = ?", (self.session_id,)
            ).fetchall()
        )
        snapshot = {
            "scope": "clock",
            "groups": [[g["position"], g["id"]] for g in layout],
            "sources": [[places[m["id"]], m["id"]] for m in now],
            "camera_clock": self.camera_clock(),
        }
        with self._conn:
            self._push_undo("clock", snapshot)
            self._write_order(
                [(position, g["id"]) for position, g in enumerate(order)],
                [(i, m["id"]) for found in members.values() for i, m in enumerate(found)],
                clock,
            )

    # RELOGIO-END

    def _push_undo(self, action_type, snapshot):
        self._conn.execute(
            "INSERT INTO undo_entries (session_id, action_type, snapshot_json, created_at) "
            "VALUES (?, ?, ?, ?)",
            (self.session_id, action_type, json.dumps(snapshot, sort_keys=True), _now_iso()),
        )
        # Each kind has its own limit, so a run of small steps never prunes a mass step.
        small = action_type in UNDO_SMALL_ACTIONS
        kind = (
            f"action_type {'' if small else 'NOT '}IN ({','.join('?' * len(UNDO_SMALL_ACTIONS))})"
        )
        self._conn.execute(
            f"DELETE FROM undo_entries WHERE session_id = ? AND {kind} AND id NOT IN ("
            f"SELECT id FROM undo_entries WHERE session_id = ? AND {kind} "
            "ORDER BY id DESC LIMIT ?)",
            (
                self.session_id,
                *UNDO_SMALL_ACTIONS,
                self.session_id,
                *UNDO_SMALL_ACTIONS,
                UNDO_LIMIT if small else UNDO_MASS_LIMIT,
            ),
        )

    def _approval_snapshot(self, source_id):
        """One photo's approval only: a full-session snapshot per approval grows quadratically."""
        row = self._conn.execute(
            "SELECT source_id, status, recipe_revision_id, updated_at "
            "FROM approvals WHERE session_id = ? AND source_id = ?",
            (self.session_id, source_id),
        ).fetchone()
        return {"scope": "approval", "source_id": source_id, "approval": row and dict(row)}

    def _restore_approval(self, snapshot):
        self._conn.execute(
            "DELETE FROM approvals WHERE session_id = ? AND source_id = ?",
            (self.session_id, snapshot["source_id"]),
        )
        previous = snapshot["approval"]
        if previous:
            self._conn.execute(
                "INSERT INTO approvals "
                "(source_id, session_id, status, recipe_revision_id, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    previous["source_id"],
                    self.session_id,
                    previous["status"],
                    previous["recipe_revision_id"],
                    previous["updated_at"],
                ),
            )

    def _insert_revision(self, source_id, controls, author):
        max_rev = self._conn.execute(
            "SELECT COALESCE(MAX(revision_number), 0) FROM recipe_revisions WHERE source_id = ?",
            (source_id,),
        ).fetchone()[0]
        next_num = int(max_rev) + 1
        cur = self._conn.execute(
            "INSERT INTO recipe_revisions "
            "(session_id, source_id, revision_number, controls_json, author, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                self.session_id,
                source_id,
                next_num,
                json.dumps(controls, sort_keys=True),
                author,
                _now_iso(),
            ),
        )
        return int(cur.lastrowid)

    def _drop_model_mark(self, row, new_controls):
        """Light or colour changed by a path other than a model: the model is part of the
        adjustments now, so the photo stops being marked with it (Undo gives the mark back).
        A crop or rotation alone keeps it."""
        existing = json.loads(row["controls_json"]) if row["controls_json"] else tone.neutral()
        if _tone_changed(existing, new_controls):
            self._conn.execute(DROP_MODEL_MARK, (row["id"],))

    def _evaluate_photo_alerts(self, source_dir, rel_path, kind, controls, row=None):
        try:
            if row is None:  # SESSAO-RAPIDA: with the photo's row the kept thumbnail is used
                thumb = features.linear_thumbnail(Path(source_dir) / rel_path, kind)
            else:
                thumb = self._thumb_for(source_dir, row)
        except Exception:  # noqa: BLE001 - safe fallback if source became unreadable
            return {"alerts": [alerts.ALERT_READ_FAILURE], "detector_status": "not_evaluated"}
        thumb = geometry.apply(thumb, (controls or {}).get("geometry"))  # "Corte próximo" is
        return {"alerts": [], "detector_status": "not_evaluated"}

    # SESSAO-RAPIDA-BEGIN: one way in to the photo's linear thumbnail (C3)

    def _thumb_key(self, row):
        """Key of the kept thumbnail, or None when the photo's content is not known."""
        sha = row["sha256"]
        return (self.session_id, row["id"], sha) if sha else None

    def _thumb_for(self, source_dir, row):
        """Linear 256 px thumbnail (read-only), from memory when the file is unchanged.

        Reads the file with `features.linear_thumbnail` otherwise, and raises as it does.
        """
        path = Path(source_dir) / row["rel_path"]
        key = self._thumb_key(row)
        try:
            stamp = None if key is None else _ThumbStore.stamp(path)
        except OSError:
            stamp = None
        if stamp is not None:
            kept = _THUMBS.get(key, stamp)
            if kept is not None:
                return kept
        thumb = features.linear_thumbnail(path, row["kind"])
        if stamp is not None:
            kept = _THUMBS.put(key, stamp, thumb)
            if kept is not None:
                return kept
        return thumb

    def remember_thumbnails(self, mapping):
        """C3: keep thumbnails already computed, {photo id: linear 256 px}; returns how many.

        Unknown, unreadable or missing photos are ignored. A kept thumbnail is used only while
        the photo's content hash and its file (path, size and date) stay the same.
        """
        with self._lock:
            folder = Path(self._session_row()["source_dir"])
            rows = {
                r["id"]: r
                for r in self._conn.execute(
                    "SELECT id, rel_path, sha256 FROM sources "
                    "WHERE session_id = ? AND readable = 1 AND sha256 != ''",
                    (self.session_id,),
                )
            }
        kept = 0
        for source_id, thumb in mapping.items():
            row = rows.get(source_id)
            if row is None or thumb is None:
                continue
            try:
                stamp = _ThumbStore.stamp(folder / row["rel_path"])
            except OSError:
                continue
            if _THUMBS.put(self._thumb_key(row), stamp, thumb) is not None:
                kept += 1
        return kept

    @staticmethod
    def _job_key(source_dir, row, controls):
        return (
            str(source_dir),
            row["id"],
            row["sha256"],
            row["rel_path"],
            json.dumps(controls, sort_keys=True),
        )

    def _early_alerts(self, source_dir, jobs):
        """Outside the lock, side by side: the alerts of each (row, controls) job, by key."""
        found = _parallel(
            lambda job: self._evaluate_photo_alerts(
                source_dir, job[0]["rel_path"], job[0]["kind"], job[1], job[0]
            ),
            jobs,
        )
        return {
            self._job_key(source_dir, row, controls): ev
            for (row, controls), ev in zip(jobs, found, strict=True)
        }

    def _alerts_from(self, early, source_dir, row, controls):
        """The alerts computed early for this very photo and controls, else computed now."""
        found = early.get(self._job_key(source_dir, row, controls))
        if found is not None:
            return found
        return self._evaluate_photo_alerts(source_dir, row["rel_path"], row["kind"], controls, row)

    def _one_photo_snapshot(self, row):
        """Undo snapshot of one photo with its adaptation record: what a geometry or an
        individual adjustment can change, instead of a copy of the whole session."""
        found = self._conn.execute(
            "SELECT * FROM auto_adjustments WHERE source_id = ?", (row["id"],)
        ).fetchone()
        return {**self._photo_snapshot(row), "auto_adjustment": dict(found) if found else None}

    def _warm_thumbs(self, source_ids):
        """Read the photos' thumbnails into memory WITHOUT the lock, so the locked work that
        follows finds them there. A failure is ignored: the locked path reads and answers."""
        ids = [i for i in source_ids if isinstance(i, str)]
        if not ids:
            return
        with self._lock:
            folder = self._session_row()["source_dir"]
            rows = self._conn.execute(
                "SELECT id, rel_path, kind, sha256 FROM sources "
                "WHERE session_id = ? AND readable = 1 AND sha256 != '' "
                f"AND id IN ({','.join('?' * len(ids))})",
                (self.session_id, *ids),
            ).fetchall()

        def warm(row):
            try:
                self._thumb_for(folder, row)
            except Exception:  # noqa: BLE001, S110 - the locked path reports it
                pass

        _parallel(warm, rows)

    # SESSAO-RAPIDA-END

    def _refresh_group_sample(self, group_id, sample_seed):
        rows = self._conn.execute(
            "SELECT s.id, s.alerts_json, a.no_limite AS off_reference FROM sources s "
            "LEFT JOIN auto_adjustments a ON a.source_id = s.id "
            "AND a.revision_id = s.current_revision_id "
            "WHERE s.session_id = ? AND s.group_id = ? AND s.readable = 1 "
            "ORDER BY s.position ASC",
            (self.session_id, group_id),
        ).fetchall()
        member_ids = [r["id"] for r in rows]
        alerted_ids = {r["id"] for r in rows if json.loads(r["alerts_json"]) or r["off_reference"]}
        sampled = set(
            alerts.select_random_sample(
                member_ids, alerted_ids, ratio=0.10, minimum=5, seed=sample_seed
            )
        )
        for mid in member_ids:
            self._conn.execute(
                "UPDATE sources SET in_sample = ? WHERE id = ?",
                (1 if mid in sampled else 0, mid),
            )

    def get_source_for_preview(self, source_id, draft_controls=None):
        """Internal source details for proxy rendering; never exposed directly in public API."""
        with self._lock:
            sess = self._session_row()
            row = self._conn.execute(
                "SELECT s.rel_path, s.sha256, s.kind, s.iso, s.readable, s.current_revision_id, "
                "s.check_size, s.check_mtime_ns, r.controls_json "
                "FROM sources s LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id "
                "WHERE s.session_id = ? AND s.id = ?",
                (self.session_id, source_id),
            ).fetchone()
            if row is None or not row["readable"]:
                raise SelectionRefused("Esta foto não pôde ser lida, então não tem prévia.")
            saved_controls = (
                json.loads(row["controls_json"]) if row["controls_json"] else tone.neutral()
            )
            controls = (
                _merge_controls_for_photo(
                    saved_controls, draft_controls, row["iso"], allow_geometry=True
                )
                if draft_controls is not None
                else saved_controls
            )
            return {
                "source_dir": Path(sess["source_dir"]),
                "recipe_revision_id": row["current_revision_id"],
                "rel_path": row["rel_path"],
                "sha256": row["sha256"],
                "kind": row["kind"],
                "controls": controls,
                "stamp": (row["check_size"], row["check_mtime_ns"]),
            }

    def get_revision_history(self, source_id):
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, revision_number, controls_json, author, created_at "
                "FROM recipe_revisions WHERE session_id = ? AND source_id = ? "
                "ORDER BY revision_number ASC",
                (self.session_id, source_id),
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "revision_number": r["revision_number"],
                    "controls": json.loads(r["controls_json"]),
                    "author": r["author"],
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    # SESSAO-RAPIDA-BEGIN: the state is built again only after something was written

    def _write_mark(self):
        """Changes as soon as anything is written to the database, by this connection
        (committed or not) or by another one (committed), or when the schema changes."""
        return (
            self._conn.total_changes,
            self._conn.execute("PRAGMA data_version").fetchone()[0],
            self._conn.execute("PRAGMA schema_version").fetchone()[0],
        )

    def get_state(self):
        """The whole session for the screen. Kept until the next write; the folder check is
        done on every call. Every caller gets its own copy: the kept one is never handed out."""
        with self._lock:
            self._flush_unmarked()
            if self._conn.in_transaction:  # F33: what is not committed yet is never kept
                return self._build_state()
            mark = self._write_mark()
            kept = self.__dict__.get("_kept_state")
            if kept is None or kept[0] != mark:
                kept = (mark, self._build_state())
                self._kept_state = kept
                return _state_copy(kept[1])
            return {**_state_copy(kept[1]), "origem": self.source_status()}

    # SESSAO-RAPIDA-END

    def _build_state(self):
        with self._lock:
            sess = self._session_row()
            by_step = json.loads(sess["active_seconds_json"])
            active_seconds = {
                "by_step": {k: round(float(by_step.get(k, 0.0)), 3) for k in STEPS},
                "total": round(sum(float(by_step.get(k, 0.0)) for k in STEPS), 3),
            }
            grp_rows = self._conn.execute(
                "SELECT * FROM groups WHERE session_id = ? ORDER BY position ASC",
                (self.session_id,),
            ).fetchall()
            src_rows = self._conn.execute(
                "SELECT s.*, r.revision_number, r.controls_json, "
                "a.status AS approval_status, a.recipe_revision_id AS approval_rev_id, "
                "a.updated_at AS approval_at, "
                "x.medida AS adapt_medida, x.no_limite AS adapt_limit, "
                "x.exposicao AS adapt_ev, pm.preset_id AS model_id "
                "FROM sources s "
                "LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id "
                "LEFT JOIN approvals a ON a.source_id = s.id "
                "LEFT JOIN preset_applications pm ON pm.source_id = s.id "
                "LEFT JOIN auto_adjustments x ON x.source_id = s.id "
                "AND x.revision_id = s.current_revision_id "
                "WHERE s.session_id = ? "
                "ORDER BY CASE WHEN s.group_id IS NULL THEN 1 ELSE 0 END ASC, s.position ASC",
                (self.session_id,),
            ).fetchall()
            notice = self._conn.execute(  # AVISO-JPG
                "SELECT small_jpegs FROM entry_notices WHERE session_id = ?", (self.session_id,)
            ).fetchone()
            undo_count = self._conn.execute(
                "SELECT COUNT(*) FROM undo_entries WHERE session_id = ?",
                (self.session_id,),
            ).fetchone()[0]
            stored = {
                r["source_id"]: (r["source_sha256"], r["proposal_json"])
                for r in self._conn.execute(
                    "SELECT source_id, source_sha256, proposal_json FROM geometry_proposals "
                    "WHERE session_id = ?",
                    (self.session_id,),
                ).fetchall()
            }

            piles = {
                r["source_id"]: {
                    "id": r["stack_id"],
                    "escolhida": bool(r["chosen"]) and not r["keep_all"],
                    "tamanho": r["size"],
                }
                for r in self._conn.execute(
                    "SELECT m.source_id, m.stack_id, m.chosen, k.keep_all, "
                    "(SELECT COUNT(*) FROM stack_members n WHERE n.stack_id = m.stack_id) "
                    "AS size FROM stack_members m JOIN stacks k ON k.id = m.stack_id "
                    "WHERE m.session_id = ?",
                    (self.session_id,),
                ).fetchall()
            }
            group_order = {g["id"]: g["position"] for g in grp_rows}
            ref_by_group = {g["id"]: g["reference_source_id"] for g in grp_rows}
            dismissed_by = self._dismissed_map()  # F24
            sorted_sources = sorted(
                src_rows,
                key=lambda r: (
                    0 if r["group_id"] in group_order else 1,
                    group_order.get(r["group_id"], 999999),
                    r["position"],
                    r["rel_path"],
                ),
            )
            readable_ids = [r["id"] for r in sorted_sources if r["readable"]]
            neighbor_map = {}
            for idx, rid in enumerate(readable_ids):
                neighbor_map[rid] = {
                    "prev_id": readable_ids[idx - 1] if idx > 0 else None,
                    "next_id": readable_ids[idx + 1] if idx + 1 < len(readable_ids) else None,
                }

            photos = []
            by_group_members = {g["id"]: [] for g in grp_rows}
            by_group_exceptions = {g["id"]: [] for g in grp_rows}
            by_group_samples = {g["id"]: [] for g in grp_rows}
            by_group_alerts = {g["id"]: 0 for g in grp_rows}

            for r in sorted_sources:
                photo_alerts = self._row_alerts_now(r["id"], json.loads(r["alerts_json"]))
                adaptacao = None
                if r["adapt_medida"] is not None:
                    adaptacao = {
                        "modo": "adaptar",
                        "medida": r["adapt_medida"],
                        "no_limite": bool(r["adapt_limit"]),
                        "exposicao": r["adapt_ev"],
                    }
                    if adaptacao["no_limite"]:
                        photo_alerts = [*photo_alerts, alerts.ALERT_OFF_REFERENCE]
                controls = json.loads(r["controls_json"]) if r["controls_json"] else None
                pending, dismissed = _split_alerts(photo_alerts, dismissed_by.get(r["id"], ()))
                approval = None
                if (
                    r["approval_status"] is not None
                    and r["approval_rev_id"] == r["current_revision_id"]
                ):
                    approval = {
                        "status": r["approval_status"],
                        "recipe_revision_id": r["approval_rev_id"],
                    }
                gid = r["group_id"]
                if gid in by_group_members:
                    by_group_members[gid].append(r["id"])
                    if r["is_exception"]:
                        by_group_exceptions[gid].append(r["id"])
                    if r["in_sample"]:
                        by_group_samples[gid].append(r["id"])
                    if photo_alerts:
                        by_group_alerts[gid] += 1

                photos.append(
                    {
                        "id": r["id"],
                        "rel_path": r["rel_path"],
                        "filename": Path(r["rel_path"]).name,
                        "camera": r["camera"],
                        "capture": r["capture"],
                        "kind": r["kind"],
                        "readable": bool(r["readable"]),
                        "group_id": gid,
                        "position": r["position"],
                        "is_reference": bool(gid and ref_by_group.get(gid) == r["id"]),
                        "is_exception": bool(r["is_exception"]),
                        "in_sample": bool(r["in_sample"]),
                        "alerts": photo_alerts,
                        "avisos_pendentes": pending,
                        "avisos_dispensados": dismissed,
                        "detector_status": r["detector_status"],
                        "recipe_revision_id": r["current_revision_id"],
                        "revision_number": r["revision_number"],
                        "controls": controls,
                        "geometria": (controls or {}).get("geometry"),
                        "proposta_geometria": self._proposal_kind(stored.get(r["id"]), r["sha256"]),
                        "adaptacao": adaptacao,
                        "modelo": r["model_id"],
                        "approval": approval,
                        "left_out": r["approval_status"] == LEFT_OUT,
                        "left_out_old": r["approval_status"] == LEFT_OUT
                        and not str(r["approval_at"]).endswith(LEFT_OUT_MARK),
                        "pilha": piles.get(r["id"]),
                        "neighbors": neighbor_map.get(r["id"], {"prev_id": None, "next_id": None}),
                    }
                )

            groups_out = [
                {
                    "id": g["id"],
                    "position": g["position"],
                    "camera_label": g["camera_label"],
                    "reference_source_id": g["reference_source_id"],
                    "member_ids": by_group_members[g["id"]],
                    "exception_ids": by_group_exceptions[g["id"]],
                    "sample_ids": by_group_samples[g["id"]],
                    "alerted_count": by_group_alerts[g["id"]],
                }
                for g in grp_rows
            ]

            summary = {
                "total_photos": len(photos),
                "source_scope": self.source_scope(),
                "readable_photos": sum(1 for p in photos if p["readable"]),
                "read_failures": sum(1 for p in photos if not p["readable"]),
                "groups_count": len(groups_out),
                "alerted_photos": sum(1 for p in photos if p["alerts"]),
                "pending_alert_photos": sum(1 for p in photos if p["avisos_pendentes"]),
                "sampled_photos": sum(1 for p in photos if p["in_sample"]),
                "approved_photos": sum(
                    1 for p in photos if p["approval"] and p["approval"]["status"] == "approved"
                ),
                "review_photos": sum(
                    1 for p in photos if p["approval"] and p["approval"]["status"] == "review"
                ),
                "left_out_photos": sum(1 for p in photos if p["left_out"]),
                "left_out_old_photos": sum(1 for p in photos if p["left_out_old"]),
                "to_record_photos": sum(1 for p in photos if p["readable"] and not p["left_out"]),
                "exceptions_count": sum(1 for p in photos if p["is_exception"]),
                "can_undo": undo_count > 0,
            }

            return {
                "session_id": self.session_id,
                "summary": summary,
                "origem": self.source_status(),
                "biblioteca": self._library_block(),  # F33
                "active_seconds": active_seconds,
                "rostos": self._faces_progress(src_rows),  # FACES (C2)
                "groups": groups_out,
                "photos": photos,
                **({"jpg_pequenos": notice[0]} if notice else {}),  # AVISO-JPG
            }

    def source_status(self):
        """Cheap check that the photo folder is reachable: no hashing, at most 20 lookups."""
        with self._lock:
            folder = Path(self._session_row()["source_dir"])
            names = [
                r["rel_path"]
                for r in self._conn.execute(
                    "SELECT rel_path FROM sources WHERE session_id = ? AND readable = 1 "
                    "ORDER BY rel_path ASC LIMIT ?",
                    (self.session_id, ORIGIN_SAMPLE),
                ).fetchall()
            ]
        try:
            # Any sampled photo is enough: after a partial relink the missing ones keep
            # their old path, and they must not make the whole session look unreachable.
            ok = os.path.isdir(folder) and (
                not names or any(os.path.isfile(folder / name) for name in names)
            )
        except (OSError, ValueError):
            ok = False
        return {"disponivel": ok, "texto": None if ok else ORIGIN_MISSING_TEXT}

    def decisions_snapshot(self):
        """Folder, groups and per-photo decisions (readable photos only)."""
        with self._lock:
            sess = self._session_row()
            groups_rows = self._conn.execute(
                "SELECT id, position, camera_label, reference_source_id FROM groups "
                "WHERE session_id = ? ORDER BY position ASC",
                (self.session_id,),
            ).fetchall()
            rows = self._conn.execute(
                "SELECT s.id, s.rel_path, s.sha256, s.kind, s.camera, s.capture, s.iso, "
                "s.group_id, s.position, s.is_exception, s.exception_reason, "
                "s.current_revision_id, r.controls_json, r.revision_number, "
                "a.status AS approval_status, a.recipe_revision_id AS approval_rev_id, "
                "p.preset_id, p.preset_revision, p.intensity "
                "FROM sources s "
                "LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id "
                "LEFT JOIN approvals a ON a.source_id = s.id "
                "LEFT JOIN preset_applications p ON p.source_id = s.id "
                "WHERE s.session_id = ? AND s.readable = 1 AND s.sha256 != '' "
                "AND s.group_id IS NOT NULL",
                (self.session_id,),
            ).fetchall()
            dismissed = self._dismissed_map()  # F24: "Está bom assim" on the current revision
            photos = [{**dict(r), "dismissed": sorted(dismissed.get(r["id"], ()))} for r in rows]
            return Path(sess["source_dir"]), [dict(g) for g in groups_rows], photos

    # F09-BEGIN
    def mark_seen(self, source_id, revision_id):
        """She opened this photo and saw `revision_id` on it. Not a decision: nothing to undo,
        and "Salvo" does not change."""
        with self._lock:
            before = self._write_mark()
            with self._conn:
                row = self._conn.execute(
                    "SELECT current_revision_id FROM sources "
                    "WHERE session_id = ? AND id = ? AND readable = 1",
                    (self.session_id, source_id),
                ).fetchone()
                if row is None:
                    raise PhotoNotFound(PHOTO_NOT_FOUND_TEXT)
                if type(revision_id) is not int or revision_id != row[0]:
                    raise RevisionConflict(SEEN_OLD_TEXT)
                learnstore.mark_seen(self._conn, self.session_id, source_id, revision_id)
            kept = self.__dict__.get("_kept_state")
            if kept is not None and kept[0] == before:  # nothing the screen shows changed
                self._kept_state = (self._write_mark(), kept[1])

    # ---------------------------------------- the layer of the open session: offered, never alone

    def _delivered(self):
        """Photos with a file recorded and verified, whatever the revision."""
        return {
            r[0]
            for r in self._conn.execute(
                "SELECT i.source_id FROM export_jobs j JOIN export_items i ON i.job_id = j.id "
                "WHERE j.session_id = ? AND i.state = ?",
                (self.session_id, learnstore.DELIVERED),
            )
        }

    def _adaptation(self):
        """(her decisions here, [(photo row, total change, shown change)] that would change).

        Database only. A photo can change while it still has the program's own edit and she
        neither opened, adjusted, copied onto, modelled, left out nor marked it.
        """
        engine = learning.engine_id()
        # cheap first: nothing to learn here before she decided enough photos
        possible = self._conn.execute(
            "SELECT COUNT(*) FROM sources s JOIN recipe_revisions r "
            "ON r.id = s.current_revision_id WHERE s.session_id = ? AND s.readable = 1 "
            "AND r.author NOT IN (?, ?)",
            (self.session_id, REDO_AUTHOR, learnstore.MODEL),
        ).fetchone()[0]
        if possible < learning.DECISIONS:
            return possible, []
        records = learnstore.load_records(self._conn, engine, self.session_id)
        baseline = learnstore.baseline_for(self._conn, self.session_id)
        records = [
            replace(r, applied=baseline.get(r.source)) if r.origin in learning.ACTED else r
            for r in records
        ]
        decided = _decisions(records)
        found = self._conn.execute(
            "SELECT b.source_id, b.sha256, b.measures_json FROM learning_bases b "
            "JOIN sources s ON s.id = b.source_id "
            f"WHERE b.session_id = ? AND {learnstore.CURRENT_BASE}",
            (self.session_id, *learnstore.engines(engine)),
        ).fetchall()
        bases = {r["source_id"]: r for r in found}
        seen = {
            r[0]
            for r in self._conn.execute(
                "SELECT source_id FROM photo_views WHERE session_id = ?", (self.session_id,)
            )
        }
        delivered = self._delivered()  # a file already recorded is never left behind
        rows = [
            row
            for row in self._redo_rows()
            if self._redo_untouched(row)
            and row["id"] not in seen
            and row["id"] not in delivered
            and row["id"] in bases
            and bases[row["id"]]["sha256"] == row["sha256"]
            and not json.loads(row["controls_json"]).get("bw")
        ]
        if not rows:
            return decided, []
        totals = learning.session_adaptation(
            records,
            [json.loads(bases[row["id"]]["measures_json"]) for row in rows],
            [row["camera"] for row in rows],
            [baseline.get(row["id"]) for row in rows],
        )
        if totals is None:
            return decided, []
        applied = learnstore.applied_for(self._conn, self.session_id)
        targets = []
        for row, total in zip(rows, totals, strict=True):
            shown = applied.get(row["current_revision_id"]) or {}
            moved = total - [shown.get(key, 0.0) for key in learning.CONTROLS]
            if (abs(moved) >= learning.TINY).any():
                targets.append((row, total))
        return decided, targets

    def adaptation_status(self):
        """Whether there is something to offer; no photo is read."""
        with self._lock:
            decided, targets = self._adaptation()
        text = ""
        if targets:
            count = len(targets)
            photos = (
                "foto que você ainda não abriu" if count == 1 else "fotos que você ainda não abriu"
            )
            text = (
                f"Pelas suas {_count_pt(decided)} correções neste ensaio, o programa pode "
                f"ajustar {_count_pt(count)} {photos}."
            )
        return {"disponivel": bool(targets), "correcoes": decided, "texto": text}

    def _offer_fingerprint(self):
        tables = ("photo_views", "alert_dismissals")
        state = [
            [
                tuple(r)
                for r in self._conn.execute(
                    f"SELECT * FROM {table} WHERE session_id = ? ORDER BY 1, 2", (self.session_id,)
                )
            ]
            for table in tables
        ]
        return self._all_fingerprint() + repr(state) + repr(sorted(self._delivered()))

    def adaptation_preview(self):
        """What applying the offer would do; nothing is written."""
        with self._lock:
            self._require_origin()
            source_root = Path(self._session_row()["source_dir"])
            fingerprint = self._offer_fingerprint()
            _, targets = self._adaptation()
            bases = dict(
                self._conn.execute(
                    "SELECT source_id, base_json FROM learning_bases WHERE session_id = ?",
                    (self.session_id,),
                ).fetchall()
            )

        def one(target):  # None when the photo cannot be read as it was
            row, total = target
            try:
                if inventory.digest(source_root / row["rel_path"]) != row["sha256"]:
                    return None
                thumb = self._thumb_for(source_root, row)
            except Exception:  # noqa: BLE001 - an unreadable photo is left as it is
                return None
            current = tone.normalize_controls(json.loads(row["controls_json"]))
            pure = {**current, **json.loads(bases[row["id"]])}  # the six of the pure automatic
            if pure["exposure_ev"] != current["exposure_ev"] and row["iso"]:
                pure["denoise"], pure["sharpen"] = tone.noise(row["iso"], pure["exposure_ev"])
            controls, added = _with_change(thumb, pure, total, row["iso"])
            before, after = learning.controls6(current), learning.controls6(controls)
            if all(abs(after[k] - before[k]) < 0.02 for k in learning.CONTROLS):
                return None
            return row, controls, added

        plan = [item for item in _parallel(one, targets) if item is not None]
        with self._lock:
            if fingerprint != self._offer_fingerprint():
                raise RevisionConflict
            token = self._keep_plan(
                {"signature": LEARN_PLAN, "fingerprint": fingerprint, "targets": plan}
            )
        examples, later, groups_shown = [], [], set()
        for row, controls, _ in plan:
            entry = {"id": row["id"], "controls": controls}
            (later if row["group_id"] in groups_shown else examples).append(entry)
            groups_shown.add(row["group_id"])
        if not plan:
            text = "Nenhuma foto precisa mudar."
        elif len(plan) == 1:
            text = "1 foto que você ainda não abriu vai mudar."
        else:
            text = f"{_count_pt(len(plan))} fotos que você ainda não abriu vão mudar."
        return {
            "plano": token,
            "fotos": len(plan),
            "texto": text,
            "exemplos": (examples + later)[:LEARN_OFFER_EXAMPLES],
        }

    def adaptation_apply(self, token):
        """Write the previewed change in one undo step; refused if anything changed since."""
        if not isinstance(token, str):
            raise ReviewRefused(BAD_REQUEST_TEXT)
        with self._lock:
            found = self.__dict__.get("_plans", {}).get(token)
            plan = self._take_plan(token, LEARN_PLAN)
            if plan is None or plan["fingerprint"] != self._offer_fingerprint():
                raise RevisionConflict
            targets = plan["targets"]
            if targets:
                sess = self._session_row()
                profile = learnstore.active_profile(self._conn, learning.engine_id())
                snapshot = self._capture_snapshot()
                try:
                    with self._conn:
                        self._push_undo("adaptation", snapshot)
                        for row, controls, added in targets:
                            rev_id = self._insert_revision(row["id"], controls, REDO_AUTHOR)
                            learnstore.record_applied(
                                self._conn,
                                rev_id,
                                row["id"],
                                self.session_id,
                                added,
                                None if profile is None else profile[0],
                                "ensaio",
                            )
                            self._conn.execute(
                                "UPDATE sources SET current_revision_id = ? WHERE id = ?",
                                (rev_id, row["id"]),
                            )
                        for group_id in {row["group_id"] for row, _, _ in targets}:
                            self._refresh_group_sample(group_id, int(sess["sample_seed"]))
                except sqlite3.Error:  # nothing was written: the same plan can be tried again
                    self.__dict__["_plans"][token] = found
                    raise
            count = len(targets)
            if not count:
                text = "Nenhuma foto precisou mudar."
            elif count == 1:
                text = "1 foto ajustada. Use Desfazer para voltar."
            else:
                text = f"{_count_pt(count)} fotos ajustadas. Use Desfazer para voltar."
            return {"mudadas": count, "texto": text, "state": self.get_state()}

    # F09-END

    def _drop_decisions_of(self, source_id):
        for table in (
            "approvals",
            "preset_applications",
            "auto_adjustments",
            "alert_dismissals",
            "recipe_revisions",
            "geometry_proposals",
            *learnstore.PHOTO_TABLES,  # F09
        ):
            self._conn.execute(f"DELETE FROM {table} WHERE source_id = ?", (source_id,))

    def restore_overlay(self, spec, approvals=True, pending=None, complete=False):
        """Replace a freshly created session's decisions by stored ones, in one transaction.

        `spec` = {"groups": [{"label", "reference", "members": [source ids in order]}],
        "photos": {source id: {"controls", "revision", "exception", "reason", "approval"}},
        "clock": {camera: seconds}}.
        Photos that are not in `spec["photos"]` are dropped from the session.
        """
        with self._lock:
            sess = self._session_row()
            current = {
                r["id"]: r
                for r in self._conn.execute(
                    "SELECT s.id, s.rel_path, s.kind, s.iso, s.sha256, r.controls_json "
                    "FROM sources s "
                    "LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id "
                    "WHERE s.session_id = ?",
                    (self.session_id,),
                ).fetchall()
            }
            redo = []
            for source_id, item in spec["photos"].items():
                row = current[source_id]
                before = json.loads(row["controls_json"]) if row["controls_json"] else None
                if before != item["controls"]:
                    redo.append((source_id, row, item["controls"]))
            fresh = dict(  # SESSAO-RAPIDA: side by side, from the kept thumbnails
                zip(
                    (source_id for source_id, _, _ in redo),
                    _parallel(
                        lambda job: self._evaluate_photo_alerts(
                            sess["source_dir"], job[1]["rel_path"], job[1]["kind"], job[2], job[1]
                        ),
                        redo,
                    ),
                    strict=True,
                )
            )
            with self._conn:
                sid = self.session_id
                for source_id, row in current.items():
                    self._drop_decisions_of(source_id)
                    if source_id not in spec["photos"]:
                        if (
                            pending is not None
                            and row["rel_path"] in self.source_scope()["membros"]
                        ):
                            checksum = pending.get(row["rel_path"], row["sha256"])
                            self._conn.execute(
                                "UPDATE sources SET readable = 0, group_id = NULL, current_revision_id = NULL, "
                                "sha256 = ?, error_reason = 'Fonte ausente ou alterada', alerts_json = ? WHERE id = ?",
                                (checksum, json.dumps([alerts.ALERT_READ_FAILURE]), source_id),
                            )
                        else:
                            self._conn.execute("DELETE FROM sources WHERE id = ?", (source_id,))
                            self._conn.execute(  # FACES
                                "DELETE FROM photo_faces WHERE source_id = ?", (source_id,)
                            )
                for table in ("undo_entries", "groups"):
                    self._conn.execute(f"DELETE FROM {table} WHERE session_id = ?", (sid,))
                self._write_clock(spec.get("clock", {}))  # RELOGIO
                now = _now_iso()
                for position, group in enumerate(spec["groups"]):
                    group_id = "g_" + secrets.token_hex(5)
                    self._conn.execute(
                        "INSERT INTO groups (id, session_id, position, camera_label, "
                        "reference_source_id) VALUES (?, ?, ?, ?, ?)",
                        (group_id, sid, position, group["label"], group["reference"]),
                    )
                    for index, source_id in enumerate(group["members"]):
                        item = spec["photos"][source_id]
                        cur = self._conn.execute(
                            "INSERT INTO recipe_revisions (session_id, source_id, "
                            "revision_number, controls_json, author, created_at) "
                            "VALUES (?, ?, ?, ?, 'restaurada', ?)",
                            (
                                sid,
                                source_id,
                                item["revision"],
                                json.dumps(item["controls"], sort_keys=True),
                                now,
                            ),
                        )
                        revision_id = int(cur.lastrowid)
                        self._conn.execute(
                            "UPDATE sources SET group_id = ?, position = ?, is_exception = ?, "
                            "exception_reason = ?, current_revision_id = ? WHERE id = ?",
                            (
                                group_id,
                                index,
                                1 if item["exception"] else 0,
                                item["reason"],
                                revision_id,
                                source_id,
                            ),
                        )
                        if source_id in fresh:
                            self._conn.execute(
                                "UPDATE sources SET alerts_json = ?, detector_status = ? "
                                "WHERE id = ?",
                                (
                                    json.dumps(fresh[source_id]["alerts"], ensure_ascii=False),
                                    fresh[source_id]["detector_status"],
                                    source_id,
                                ),
                            )
                        if (
                            item["approval"] == LEFT_OUT
                        ):  # F26: kept whatever the engine; approvals are ignored
                            self._conn.execute(
                                "INSERT INTO approvals (source_id, session_id, status, "
                                "recipe_revision_id, updated_at) VALUES (?, ?, ?, ?, ?)",
                                (
                                    source_id,
                                    sid,
                                    item["approval"],
                                    revision_id,
                                    now + LEFT_OUT_MARK,
                                ),
                            )
                        # like approvals, a dismissal is only kept when the picture is the same
                        for alert in item.get("dismissed", ()) if approvals else ():
                            self._conn.execute(
                                "INSERT OR REPLACE INTO alert_dismissals (source_id, "
                                "session_id, alert, revision_id, created_at) "
                                "VALUES (?, ?, ?, ?, ?)",
                                (source_id, sid, alert, revision_id, now),
                            )
                    self._refresh_group_sample(group_id, int(sess["sample_seed"]))
                if complete:  # F34: visible only with every decision in
                    self._conn.execute(
                        "UPDATE library SET incomplete = 0, last_used_at = ? WHERE session_id = ?",
                        (_now_exact(), sid),
                    )

    def relink_rows(self):
        """Folder and photo identities (id, path, content hash) for matching a moved folder."""
        with self._lock:
            sess = self._session_row()
            rows = self._conn.execute(
                "SELECT id, rel_path, sha256 FROM sources "
                "WHERE session_id = ? AND readable = 1 AND sha256 != '' ORDER BY rel_path ASC",
                (self.session_id,),
            ).fetchall()
            return Path(sess["source_dir"]), [dict(r) for r in rows]

    def relink_apply(self, new_dir, new_paths):
        """Point the session at `new_dir` and the given photos at new relative paths, atomically."""
        with self._lock, self._conn:
            self._session_row()
            self._conn.execute(
                "UPDATE sessions SET source_dir = ? WHERE id = ?", (str(new_dir), self.session_id)
            )
            scope = self.source_scope()["membros"]
            names_now = {}  # old name -> the new one of each photo that used it (F50)
            for r in self._conn.execute(
                "SELECT id, rel_path FROM sources WHERE session_id = ?", (self.session_id,)
            ):
                new_name = new_paths.get(r["id"], r["rel_path"])
                names_now.setdefault(r["rel_path"], []).append(new_name)
            frozen = list(
                dict.fromkeys(new for name in scope for new in names_now.get(name, [name]))
            )
            self._conn.execute(
                "DELETE FROM session_members WHERE session_id = ?", (self.session_id,)
            )
            self._conn.executemany(
                "INSERT INTO session_members VALUES (?, ?, ?)",
                [(self.session_id, i, name) for i, name in enumerate(frozen)],
            )
            for source_id, rel_path in new_paths.items():
                self._conn.execute(
                    "UPDATE sources SET rel_path = ? WHERE session_id = ? AND id = ?",
                    (rel_path, self.session_id, source_id),
                )
            self._conn.execute(  # F33: another folder: every photo is checked again
                "UPDATE sources SET check_size = NULL, check_mtime_ns = NULL WHERE session_id = ?",
                (self.session_id,),
            )

    def apply_individual_controls(self, source_id, controls):
        tone.normalize_controls(controls)
        self._warm_thumbs([source_id])  # SESSAO-RAPIDA: the file is read outside the lock
        with self._lock:
            sess = self._session_row()
            row = self._conn.execute(
                "SELECT s.*, r.controls_json FROM sources s "
                "LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id "
                "WHERE s.session_id = ? AND s.id = ?",
                (self.session_id, source_id),
            ).fetchone()
            if row is None or not row["readable"]:
                raise ValueError("Foto inválida para ajuste")
            existing = json.loads(row["controls_json"]) if row["controls_json"] else tone.neutral()
            normalized = _merge_controls_for_photo(
                existing, controls, row["iso"], allow_geometry=True
            )
            snapshot = self._one_photo_snapshot(row)  # SESSAO-RAPIDA: this photo only
            alert_res = self._evaluate_photo_alerts(
                sess["source_dir"], row["rel_path"], row["kind"], normalized, row
            )
            with self._conn:
                self._push_undo("individual_controls", snapshot)
                rev_id = self._insert_revision(source_id, normalized, "individual")
                self._conn.execute(
                    "UPDATE sources SET current_revision_id = ?, is_exception = 1, "
                    "exception_reason = 'ajuste individual', alerts_json = ?, detector_status = ? "
                    "WHERE id = ?",
                    (
                        rev_id,
                        json.dumps(alert_res["alerts"], ensure_ascii=False),
                        alert_res["detector_status"],
                        source_id,
                    ),
                )
                self._conn.execute(DROP_APPROVAL, (source_id,))
                self._drop_model_mark(row, normalized)
                if row["group_id"]:
                    self._refresh_group_sample(row["group_id"], int(sess["sample_seed"]))
            return self.get_state()

    def preview_group_apply(
        self, group_id, controls=None, *, mode="copiar", reference_source_id=None
    ):
        if mode not in APPLY_MODES:
            raise ValueError("Modo de aplicação inválido.")
        if mode == "adaptar":
            with self._tracked("adaptar") as work:  # F50
                try:
                    with self._lock:
                        prep = self._adapt_prepare(group_id, controls, reference_source_id)
                    plan = self._adapt_plan(prep, work)  # reads the photos: never under the lock
                    work.stop_if()
                except opening.OpenCancelled:
                    return dict(STOPPED_ACTION)
            return {**self._adapt_reach(plan), **self._adapt_summary(plan)}
        if controls is not None:
            tone.normalize_controls(controls)
        with self._lock:
            grp = self._conn.execute(
                "SELECT id FROM groups WHERE session_id = ? AND id = ?",
                (self.session_id, group_id),
            ).fetchone()
            if grp is None:
                raise ValueError("Grupo não encontrado")
            rows = self._conn.execute(
                "SELECT id, is_exception FROM sources "
                "WHERE session_id = ? AND group_id = ? AND readable = 1 ORDER BY position ASC",
                (self.session_id, group_id),
            ).fetchall()
            target_ids = [r["id"] for r in rows if not r["is_exception"]]
            exc_ids = [r["id"] for r in rows if r["is_exception"]]
            return {
                "group_id": group_id,
                "total_in_group": len(rows),
                "will_update": len(target_ids),
                "preserved_exceptions": len(exc_ids),
                "target_source_ids": target_ids,
                "exception_source_ids": exc_ids,
            }

    # --------------------------------------------- adapt each photo to the reference (F21)

    def _read_for_adapt(self, source_dir, row, existing):
        """One thumbnail read per photo, with its own geometry applied."""
        try:
            thumb = self._thumb_for(source_dir, row)  # SESSAO-RAPIDA: kept in memory
            thumb = geometry.apply(thumb, existing.get("geometry"))
        except Exception:  # noqa: BLE001 - an unreadable photo is skipped, never fatal
            return None
        return thumb

    def _require_origin(self):
        """Refuse to compute or write anything while the photo folder cannot be reached."""
        if not self.source_status()["disponivel"]:
            raise OriginMissing(ORIGIN_MISSING_TEXT)

    def _adapt_prepare(self, group_id, controls, reference_source_id):
        """Under the lock: check the request and copy the rows the calculation will read."""
        if type(controls) is not dict:
            raise ValueError("Informe os valores da foto de referência.")
        tone.normalize_controls(controls)
        sess = self._session_row()
        grp = self._conn.execute(
            "SELECT id, reference_source_id FROM groups WHERE session_id = ? AND id = ?",
            (self.session_id, group_id),
        ).fetchone()
        if grp is None:
            raise ValueError("Grupo não encontrado")
        rows = self._conn.execute(
            "SELECT s.*, r.controls_json FROM sources s "
            "LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id "
            "WHERE s.session_id = ? AND s.group_id = ? AND s.readable = 1 "
            "ORDER BY s.position ASC",
            (self.session_id, group_id),
        ).fetchall()
        ref_id = grp["reference_source_id"] if reference_source_id is None else reference_source_id
        by_id = {r["id"]: r for r in rows}
        if type(ref_id) is not str or ref_id not in by_id:
            raise ValueError("A foto de referência precisa ser uma foto legível deste grupo.")
        self._require_origin()
        return {
            "group_id": group_id,
            "sess": sess,
            "rows": rows,
            "ref_row": by_id[ref_id],
            "controls": controls,
        }

    def _adapt_plan(self, prep, work=None):
        """Outside the lock: what adapting the group to its reference would do; writes nothing."""
        rows = prep["rows"]
        return {
            "group_id": prep["group_id"],
            "rows": rows,
            "targets": self._adapt_targets(
                prep["sess"], rows, prep["ref_row"], prep["controls"], work=work
            ),
            "exceptions": [r["id"] for r in rows if r["is_exception"]],
        }

    def _unchanged_since(self, rows, group_id=None):
        """Under the lock: ids of `rows` whose revision, exception mark and group are as read."""
        now = {
            r["id"]: r
            for r in self._conn.execute(
                "SELECT id, current_revision_id, is_exception, group_id, readable FROM sources "
                "WHERE session_id = ?",
                (self.session_id,),
            )
        }
        same = set()
        for row in rows:
            seen = now.get(row["id"])
            if (
                seen is not None
                and seen["readable"]
                and seen["current_revision_id"] == row["current_revision_id"]
                and bool(seen["is_exception"]) == bool(row["is_exception"])
                and (group_id is None or seen["group_id"] == group_id)
            ):
                same.add(row["id"])
        return same

    @staticmethod
    def _moved_text(moved):
        if moved == 1:
            return " 1 foto mudou enquanto o programa calculava e ficou como está."
        if moved:
            return f" {_count_pt(moved)} fotos mudaram enquanto o programa calculava e ficaram como estão."
        return ""

    def _adapt_targets(self, sess, rows, ref_row, controls, *, include_exceptions=False, work=None):
        """Adapt each row to the adjusted reference (the F21 calculation); writes nothing."""
        ref_id = ref_row["id"]
        existing_of = {
            r["id"]: json.loads(r["controls_json"]) if r["controls_json"] else tone.neutral()
            for r in (*rows, ref_row)
        }
        source_dir = sess["source_dir"]

        def read(row):  # nothing but the reference is kept: 2 000 thumbnails would be 1 GB
            return self._read_for_adapt(source_dir, row, existing_of[row["id"]])

        wanted = [r for r in rows if include_exceptions or not r["is_exception"]]
        work = _Work() if work is None else work
        work.begin("editando", len(wanted))
        ref_read = read(ref_row)
        if ref_read is None:
            raise ValueError("Não foi possível ler a foto de referência.")
        ref_controls = _merge_controls_for_photo(existing_of[ref_id], controls, ref_row["iso"])
        # DETALHE: thumbnails are measured without the manual filters, real only at full size
        reference = autoadjust.measure_reference(ref_read, tone.without_detail(ref_controls))

        def target(row):  # SESSAO-RAPIDA: one photo, computed side by side with the others
            existing = tone.normalize_controls(existing_of[row["id"]])
            if row["id"] == ref_id:
                got = ref_read
                merged = ref_controls
                medida, limit = reference["medida"], False
            else:
                got = read(row)
                if got is None:
                    return None
                solve_in = {**tone.without_detail(ref_controls), "wb": existing["wb"]}
                result = autoadjust.adapt(got, reference, solve_in)
                incoming = {
                    **controls,
                    "exposure_ev": result["exposicao"],
                    "temperature": result["controls"]["temperature"],
                }
                merged = _merge_controls_for_photo(existing_of[row["id"]], incoming, row["iso"])
                medida, limit = result["medida"], result["no_limite"]
            changed = merged != existing
            ev = None
            if changed:
                ev = {"alerts": [], "detector_status": "not_evaluated"}
            return {
                "row": row,
                "merged": merged,
                "changed": changed,
                "medida": medida,
                "no_limite": limit,
                "alerts": ev,
            }

        return [t for t in _parallel(work.each(target), wanted) if t is not None]

    @staticmethod
    def _adapt_reach(plan):
        changed = [t["row"]["id"] for t in plan["targets"] if t["changed"]]
        return {
            "group_id": plan["group_id"],
            "total_in_group": len(plan["rows"]),
            "will_update": len(changed),
            "preserved_exceptions": len(plan["exceptions"]),
            "target_source_ids": changed,
            "exception_source_ids": plan["exceptions"],
        }

    @staticmethod
    def _adapt_summary(plan):
        targets = plan["targets"]
        measures = {t["medida"] for t in targets}
        medida = measures.pop() if len(measures) == 1 else ("mista" if measures else "centro")
        limit = sum(1 for t in targets if t["no_limite"])
        count = len(targets)
        if count == 0:
            text = "Nenhuma foto para ajustar neste grupo."
        else:
            text = (
                "A foto será ajustada para ficar com a luz da foto de referência."
                if count == 1
                else f"Cada uma das {count} fotos será ajustada para ficar com a luz "
                "da foto de referência."
            )
        return {"modo": "adaptar", "medida": medida, "no_limite": limit, "texto": text}

    def apply_group_controls(self, group_id, controls, *, mode="copiar", reference_source_id=None):
        if mode not in APPLY_MODES:
            raise ValueError("Modo de aplicação inválido.")
        tone.normalize_controls(controls)
        if mode == "adaptar":
            return self._apply_adapted(group_id, controls, reference_source_id)
        with self._lock:
            sess = self._session_row()
            reach = self.preview_group_apply(group_id, controls)
            self._require_origin()
            rows = self._conn.execute(
                "SELECT s.*, r.controls_json FROM sources s "
                "LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id "
                "WHERE s.session_id = ? AND s.group_id = ? AND s.readable = 1 "
                "ORDER BY s.position ASC",
                (self.session_id, group_id),
            ).fetchall()
            targets = [r for r in rows if not r["is_exception"]]
            merged_by_id = {
                r["id"]: _merge_controls_for_photo(
                    json.loads(r["controls_json"]) if r["controls_json"] else tone.neutral(),
                    controls,
                    r["iso"],
                )
                for r in targets
            }
        # reads every photo: outside the lock, so the rest of the program answers
        evaluated = dict(
            zip(
                (r["id"] for r in targets),
                _parallel(  # SESSAO-RAPIDA: side by side, from the kept thumbnails
                    lambda r: self._evaluate_photo_alerts(
                        sess["source_dir"], r["rel_path"], r["kind"], merged_by_id[r["id"]], r
                    ),
                    targets,
                ),
                strict=True,
            )
        )
        with self._lock:
            same = self._unchanged_since(targets, group_id)
            # a photo that cannot be read right now gets no revision (never a false failure)
            readable = [
                r for r in targets if alerts.ALERT_READ_FAILURE not in evaluated[r["id"]]["alerts"]
            ]
            writable = [r for r in readable if r["id"] in same]
            if writable or not targets:
                snapshot = self._capture_snapshot()
                with self._conn:
                    self._push_undo("group_controls", snapshot)
                    for r in writable:
                        rev_id = self._insert_revision(r["id"], merged_by_id[r["id"]], "grupo")
                        ev = evaluated[r["id"]]
                        self._conn.execute(
                            "UPDATE sources SET current_revision_id = ?, alerts_json = ?, "
                            "detector_status = ? WHERE id = ?",
                            (
                                rev_id,
                                json.dumps(ev["alerts"], ensure_ascii=False),
                                ev["detector_status"],
                                r["id"],
                            ),
                        )
                        self._conn.execute(DROP_APPROVAL, (r["id"],))
                        self._drop_model_mark(r, merged_by_id[r["id"]])
                    self._refresh_group_sample(group_id, int(sess["sample_seed"]))
            written = [r["id"] for r in writable]
            return {
                **reach,
                "will_update": len(written),
                "target_source_ids": written,
                "sem_leitura": len(targets) - len(readable),
                "mudaram_no_meio": len(readable) - len(writable),
                "state": self.get_state(),
            }

    def _apply_adapted(self, group_id, controls, reference_source_id):
        with self._tracked("adaptar") as work:  # F50: the same slot and progress as the others
            try:
                with self._lock:
                    prep = self._adapt_prepare(group_id, controls, reference_source_id)
                plan = self._adapt_plan(prep, work)  # reads the photos: never under the lock
                return self._write_adapted(group_id, plan, work)
            except opening.OpenCancelled:
                stopped = {"modo": "adaptar", "ajustadas": 0, "no_limite": 0}
                return {**stopped, **STOPPED_ACTION, "state": self.get_state()}

    def _write_adapted(self, group_id, plan, work):
        with self._lock:
            work.commit()
            sess = self._session_row()
            same = self._unchanged_since([t["row"] for t in plan["targets"]], group_id)
            moved = len(plan["targets"]) - len(same)
            plan = {**plan, "targets": [t for t in plan["targets"] if t["row"]["id"] in same]}
            summary = self._adapt_summary(plan)
            changed = [t for t in plan["targets"] if t["changed"]]
            if changed:
                snapshot = self._capture_snapshot()
                now = _now_iso()
                with self._conn:
                    self._push_undo("group_adapt", snapshot)
                    for t in changed:
                        sid, ev = t["row"]["id"], t["alerts"]
                        rev_id = self._insert_revision(sid, t["merged"], ADAPT_AUTHOR)
                        self._conn.execute(
                            "UPDATE sources SET current_revision_id = ?, alerts_json = ?, "
                            "detector_status = ? WHERE id = ?",
                            (
                                rev_id,
                                json.dumps(ev["alerts"], ensure_ascii=False),
                                ev["detector_status"],
                                sid,
                            ),
                        )
                        self._conn.execute(DROP_APPROVAL, (sid,))
                        self._drop_model_mark(t["row"], t["merged"])

                        self._conn.execute(
                            "INSERT OR REPLACE INTO auto_adjustments (source_id, session_id, "
                            "revision_id, medida, no_limite, exposicao, updated_at) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (
                                sid,
                                self.session_id,
                                rev_id,
                                t["medida"],
                                1 if t["no_limite"] else 0,
                                t["merged"]["exposure_ev"],
                                now,
                            ),
                        )
                    self._refresh_group_sample(group_id, int(sess["sample_seed"]))
            limit = summary["no_limite"]
            count = len(changed)
            if count == 0:
                text = "Nenhuma foto precisou de ajuste."
            elif count == 1:
                text = "1 foto ajustada pela referência."
            else:
                text = f"{count} fotos ajustadas pela referência."
            if limit == 1:
                text += " 1 ficou no limite e foi para a revisão."
            elif limit:
                text += f" {limit} ficaram no limite e foram para a revisão."
            return {
                **self._adapt_reach(plan),
                "modo": "adaptar",
                "medida": summary["medida"],
                "ajustadas": count,
                "no_limite": limit,
                "mudaram_no_meio": moved,
                "texto": text + self._moved_text(moved),
                "state": self.get_state(),
            }

    def set_approval(self, source_id, status, *, expected_revision=None):
        if status not in {"approved", "review"}:
            raise ValueError("Estado de aprovação inválido")
        with self._lock:
            row = self._conn.execute(
                "SELECT id, readable, current_revision_id FROM sources "
                "WHERE session_id = ? AND id = ?",
                (self.session_id, source_id),
            ).fetchone()
            if row is None or not row["readable"] or row["current_revision_id"] is None:
                raise ValueError("Foto não pode ser aprovada")
            if expected_revision is not None and expected_revision != row["current_revision_id"]:
                raise RevisionConflict
            snapshot = self._approval_snapshot(source_id)
            with self._conn:
                self._push_undo("approval", snapshot)
                self._conn.execute(
                    "INSERT INTO approvals "
                    "(source_id, session_id, status, recipe_revision_id, updated_at) "
                    "VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(source_id) DO UPDATE SET "
                    "status = excluded.status, "
                    "recipe_revision_id = excluded.recipe_revision_id, "
                    "updated_at = excluded.updated_at",
                    (
                        source_id,
                        self.session_id,
                        status,
                        row["current_revision_id"],
                        _now_iso(),
                    ),
                )
            return self.get_state()

    # F26-BEGIN: leave one photo out of the export, and let an exception follow its group again

    def set_left_out(self, source_id, left_out, *, expected_revision=None):
        """Leave a photo out of the export ("Não gravar") or put it back; one undo step."""
        if type(left_out) is not bool:
            raise ReviewRefused("O pedido é inválido.")
        with self._lock:
            row = self._photo_row(source_id)
            if not row["readable"] or row["current_revision_id"] is None:
                raise ReviewRefused("Esta foto não foi lida, então não entra na gravação.")
            if expected_revision is not None and expected_revision != row["current_revision_id"]:
                raise RevisionConflict
            snapshot = self._approval_snapshot(source_id)
            current = snapshot["approval"] and snapshot["approval"]["status"] == LEFT_OUT
            if bool(current) == left_out:
                return {"mudou": False, **self._marked_reply(())}
            with self._conn:
                self._push_undo("approval", snapshot)
                if left_out:
                    self._conn.execute(
                        "INSERT INTO approvals "
                        "(source_id, session_id, status, recipe_revision_id, updated_at) "
                        "VALUES (?, ?, ?, ?, ?) ON CONFLICT(source_id) DO UPDATE SET "
                        "status = excluded.status, "
                        "recipe_revision_id = excluded.recipe_revision_id, "
                        "updated_at = excluded.updated_at",
                        (
                            source_id,
                            self.session_id,
                            LEFT_OUT,
                            row["current_revision_id"],
                            _now_iso() + LEFT_OUT_MARK,
                        ),
                    )
                else:
                    self._conn.execute("DELETE FROM approvals WHERE source_id = ?", (source_id,))
            return {"mudou": True, **self._marked_reply({source_id})}

    def _marked_reply(self, changed):
        """F46: only the photos that changed, plus the summary and groups of `get_state`."""
        state = self.get_state()
        return {
            "fotos": [p for p in state["photos"] if p["id"] in changed],
            "summary": state["summary"],
            "groups": state["groups"],
        }

    def set_left_out_many(self, source_ids, left_out):
        """Leave several photos out (or put them back) in one undo step."""
        if type(left_out) is not bool:
            raise ReviewRefused(BAD_REQUEST_TEXT)
        with self._lock:
            self._session_row()
            rows = {
                r["id"]: r
                for r in self._conn.execute(
                    "SELECT id, readable, current_revision_id FROM sources WHERE session_id = ?",
                    (self.session_id,),
                )
            }
            wanted = self._checked_ids(source_ids, set(rows), "A lista de fotos é inválida.")
            stored = {
                r["source_id"]: dict(r)
                for r in self._conn.execute(
                    "SELECT source_id, status, recipe_revision_id, updated_at FROM approvals "
                    "WHERE session_id = ?",
                    (self.session_id,),
                )
            }
            targets = [
                sid
                for sid in wanted
                if rows[sid]["readable"]
                and rows[sid]["current_revision_id"] is not None
                and (stored.get(sid, {}).get("status") == LEFT_OUT) != left_out
            ]
            unread = sum(1 for sid in wanted if not rows[sid]["readable"])
            if targets:
                snapshot = {
                    "scope": "approvals",
                    "approvals": [{"source_id": sid, "row": stored.get(sid)} for sid in targets],
                }
                now = _now_iso() + LEFT_OUT_MARK
                with self._conn:
                    self._push_undo("approve_ready", snapshot)
                    for sid in targets:
                        if left_out:
                            self._conn.execute(
                                "INSERT INTO approvals "
                                "(source_id, session_id, status, recipe_revision_id, updated_at) "
                                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(source_id) DO UPDATE SET "
                                "status = excluded.status, "
                                "recipe_revision_id = excluded.recipe_revision_id, "
                                "updated_at = excluded.updated_at",
                                (
                                    sid,
                                    self.session_id,
                                    LEFT_OUT,
                                    rows[sid]["current_revision_id"],
                                    now,
                                ),
                            )
                        else:
                            self._conn.execute("DELETE FROM approvals WHERE source_id = ?", (sid,))
            return {
                "mudaram": len(targets),
                "sem_leitura": unread,
                **self._marked_reply(set(targets)),
            }

    def follow_group_again(self, source_id, *, expected_revision=None):
        """Turn the "only this photo" mark off; the adjustments stay as they are."""
        with self._lock:
            row = self._photo_row(source_id)
            if expected_revision is not None and expected_revision != row["current_revision_id"]:
                raise RevisionConflict
            if not row["is_exception"]:
                return {"mudou": False, "state": self.get_state()}
            snapshot = self._photo_snapshot(row)
            with self._conn:
                self._push_undo("photo_follow", snapshot)
                self._conn.execute(
                    "UPDATE sources SET is_exception = 0, exception_reason = NULL WHERE id = ?",
                    (source_id,),
                )
            return {"mudou": True, "state": self.get_state()}

    # F26-END

    # F47-BEGIN: the long action under way, told to the screen without the session lock

    @contextmanager
    def _tracked(self, kind=None):
        """One long work per session: with a `kind`, a second one is refused, untouched."""
        work = _Work(kind)
        if kind:
            other = self.__dict__.setdefault("_work", work)  # atomic: one of two wins
            if other is not work:
                why = WORK_KINDS[other.kind][1]
                raise ReviewRefused(f"{why} deste ensaio. Espere terminar ou clique em Parar.")
        try:
            yield work
        finally:
            if self.__dict__.get("_work") is work:
                self.__dict__.pop("_work", None)

    def work_view(self):
        work = self.__dict__.get("_work")
        return None if work is None else work.view()

    def work_cancel(self):
        work = self.__dict__.get("_work")
        if work is None:
            return None
        work.stop()
        return work.view()

    # F47-END

    # ------------------------------------------------ F22: redo the first automatic edit

    def _redo_rows(self):
        """Readable photos in group order, with what tells a human touched each one."""
        has_dismissals = self._conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'alert_dismissals'"
        ).fetchone()
        dismissed = (
            "(SELECT COUNT(*) FROM alert_dismissals d WHERE d.source_id = s.id)"
            if has_dismissals
            else "0"
        )
        return self._conn.execute(
            "SELECT s.id, s.rel_path, s.kind, s.group_id, s.is_exception, "
            "s.sha256, s.capture, s.camera, s.iso, s.current_revision_id, r.controls_json, "
            "r.author, "
            "(SELECT COUNT(*) FROM approvals a WHERE a.source_id = s.id) AS approved, "
            "(SELECT COUNT(*) FROM preset_applications p WHERE p.source_id = s.id) AS modeled, "
            f"{dismissed} AS dismissed "
            "FROM sources s JOIN groups g ON g.id = s.group_id "
            "LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id "
            "WHERE s.session_id = ? AND s.readable = 1 "
            "ORDER BY g.position ASC, s.position ASC",
            (self.session_id,),
        ).fetchall()

    @staticmethod
    def _redo_untouched(row):
        """True when the photo still carries the program's own first edit and nothing else."""
        return (
            row["author"] == REDO_AUTHOR
            and not row["is_exception"]
            and not row["approved"]
            and not row["modeled"]
            and not row["dismissed"]
        )

    @staticmethod
    def _redo_text(changed, preserved, unread):
        if changed == 0:
            text = "Nenhuma foto precisou mudar: a edição automática já está atualizada."
        elif changed == 1:
            text = "A edição automática foi refeita em 1 foto."
        else:
            text = f"A edição automática foi refeita em {changed} fotos."
        if preserved == 1:
            text += " 1 foto que você já ajustou ou deixou de fora ficou como estava."
        elif preserved:
            text += (
                f" {preserved} fotos que você já ajustou ou deixou de fora ficaram como estavam."
            )
        if unread == 1:
            text += " Não foi possível ler 1 foto; ela ficou como estava."
        elif unread:
            text += f" Não foi possível ler {unread} fotos; elas ficaram como estavam."
        return text

    def _redo_plan(self, source_root, rows, work):
        """Read, measure and propose WITHOUT the session lock: (plan, photos not read, bases,
        profile version). `work` counts the photos and raises OpenCancelled once stopped.

        The whole group is measured so neighbours stay even and the frames the grouper set
        apart at creation are set apart again. A file whose content is no longer the one the
        session knows is not used at all. Each file is read once, and the edit comes from the
        exact thumbnail of those bytes, as at opening.
        """
        by_group = {}
        for row in rows:
            by_group.setdefault(row["group_id"], []).append(row)
        unread = 0
        wanted = [  # SESSAO-RAPIDA: every photo of every group measured side by side
            row
            for members in by_group.values()
            if any(self._redo_untouched(row) for row in members)
            for row in members
        ]
        gate = threading.Semaphore(opening.READERS)

        def measured(row):  # None when it cannot be read
            path = source_root / row["rel_path"]
            try:
                with gate:
                    stamp = _ThumbStore.stamp(path)
                    data = opening.read_file(path)
                if hashlib.sha256(data).hexdigest() != row["sha256"]:
                    raise ValueError("fonte alterada")
                thumb = features.linear_thumbnail(io.BytesIO(data), row["kind"])
                measures = features.measure(io.BytesIO(data), row["kind"], thumb=thumb)
                _THUMBS.put(self._thumb_key(row), stamp, thumb)
                return thumb, *_first_proposal(thumb, measures, self._detector)
            except Exception:  # noqa: BLE001 - an unreadable photo is skipped, never fatal
                return None

        work.begin("lendo", len(wanted))
        entries = {}
        for row, entry in zip(wanted, _parallel(work.each(measured), wanted), strict=True):
            if entry is None:
                unread += 1 if self._redo_untouched(row) else 0
            else:
                entries[row["id"]] = entry
        proposals, untouched, measured_by = {}, [], {}
        work.begin("editando", len(entries))
        for members in by_group.values():
            read = [row for row in members if row["id"] in entries]
            if not read or not any(self._redo_untouched(row) for row in members):
                continue
            mine = {row["id"]: entries[row["id"]] for row in read}
            # `_automatic_proposals` with its first half already done beside the reading
            measured_by.update({key: value[1] for key, value in mine.items()})
            resolved = tone.resolve(
                {key: value[2] for key, value in mine.items()},
                _isolated_frames(read, {key: value[:2] for key, value in mine.items()}),
                features={key: value[1] for key, value in mine.items()},
            )

            def final(key, mine=mine, resolved=resolved):
                return tone.fit(mine[key][0], resolved[key], measured_by[key].get("iso"))

            keys = list(resolved)
            proposals.update(zip(keys, _parallel(work.each(final), keys), strict=True))
            untouched.extend(row for row in read if self._redo_untouched(row))

        read_groups = [  # F09: only the groups that were proposed
            [row["id"] for row in members if row["id"] in proposals]
            for members in by_group.values()
        ]
        version, learned = _learned_edits(
            self.db_path,
            read_groups,
            {
                row["id"]: (
                    entries[row["id"]][0],
                    measured_by[row["id"]],
                    tone.normalize_controls(proposals[row["id"]]["controls"]),
                    row["camera"],
                )
                for row in wanted
                if row["id"] in proposals
            },
            work.cancel,
        )
        work.stop_if()

        def proposed(row):
            proposal = proposals[row["id"]]
            pure = tone.normalize_controls(proposal["controls"])
            controls, added = learned.get(row["id"], (pure, None))
            if controls == tone.normalize_controls(json.loads(row["controls_json"])):
                return None
            found = {"detector_status": "not_evaluated"}
            names = []
            return (row, controls, names, found["detector_status"], added)

        plan = [item for item in _parallel(proposed, untouched) if item is not None]
        bases = {  # F09: every photo measured, with the pure proposal it gets today
            row["id"]: (
                row["sha256"],
                learning.clean_measures(measured_by[row["id"]]),
                learning.controls6(tone.normalize_controls(proposals[row["id"]]["controls"])),
            )
            for row in wanted
            if row["id"] in proposals
        }
        return plan, unread, bases, version

    def redo_automatic(self):
        """Recompute the first automatic edit on the photos nobody touched; one undo step.

        A photo is left alone when its current edit is not the program's own, when it is a
        "Só esta foto" exception, when it was approved or marked, had a model applied or an
        alert dismissed. The whole group is measured so neighbours stay even, but only the
        untouched photos are written. The photos are read and measured outside the session
        lock; under it, a photo whose revision changed meanwhile is dropped and kept as it is.
        """
        with self._tracked("refazer") as work:
            with self._lock:
                sess = self._session_row()
                source_root = Path(sess["source_dir"])
                if not source_root.is_dir():
                    raise ValueError(ORIGIN_MISSING_TEXT)
                rows = self._redo_rows()
            try:
                return self._redo_write(sess, self._redo_plan(source_root, rows, work), work)
            except opening.OpenCancelled:
                stopped = {"mudadas": 0, "preservadas": 0, "sem_leitura": 0}
                return {**stopped, **STOPPED_ACTION}

    def _redo_write(self, sess, planned, work):
        """Under the lock: write the plan in one undo step, unless stopped before this."""
        plan, unread, bases, version = planned
        engine = learning.engine_id()  # F09
        with self._lock:
            work.commit()
            current = {row["id"]: row for row in self._redo_rows()}
            preserved = sum(1 for row in current.values() if not self._redo_untouched(row))
            fresh = []
            for item in plan:
                now = current.get(item[0]["id"])
                if now is None:
                    continue
                if now["current_revision_id"] != item[0]["current_revision_id"]:
                    preserved += 1 if self._redo_untouched(now) else 0
                elif self._redo_untouched(now):
                    fresh.append(item)
            with self._conn:  # F09: not a decision of hers, nothing to undo
                for source_id, (sha256, measures, base) in bases.items():
                    now = current.get(source_id)
                    if now is not None and now["sha256"] == sha256:
                        learnstore.save_base(
                            self._conn, source_id, self.session_id, sha256, engine, measures, base
                        )
            if fresh:
                snapshot = self._capture_snapshot()
                with self._conn:
                    self._push_undo("redo_automatic", snapshot)
                    for row, controls, names, detector_status, added in fresh:
                        rev_id = self._insert_revision(row["id"], controls, REDO_AUTHOR)
                        if added:  # F09
                            learnstore.record_applied(
                                self._conn,
                                rev_id,
                                row["id"],
                                self.session_id,
                                added,
                                version,
                                "perfil",
                            )
                        self._conn.execute(
                            "UPDATE sources SET current_revision_id = ?, alerts_json = ?, "
                            "detector_status = ? WHERE id = ?",
                            (
                                rev_id,
                                json.dumps(names, ensure_ascii=False),
                                detector_status,
                                row["id"],
                            ),
                        )
                    for group_id in {item[0]["group_id"] for item in fresh}:
                        self._refresh_group_sample(group_id, int(sess["sample_seed"]))
            return {
                "mudadas": len(fresh),
                "preservadas": preserved,
                "sem_leitura": unread,
                "texto": self._redo_text(len(fresh), preserved, unread),
                "state": self.get_state(),
            }

    # ===================================================== L05: F24 (alerts) + F25 (whole shoot)
    # One rule for the whole program: an alert is PENDING unless it was dismissed on the
    # photo's current revision; a photo is READY when it is readable and has no pending alert.

    def _dismissed_map(self):
        """source id -> alerts dismissed on that photo's CURRENT revision."""
        found = {}
        for r in self._conn.execute(
            "SELECT d.source_id, d.alert FROM alert_dismissals d "
            "JOIN sources s ON s.id = d.source_id AND s.current_revision_id = d.revision_id "
            "WHERE d.session_id = ?",
            (self.session_id,),
        ):
            found.setdefault(r["source_id"], set()).add(r["alert"])
        return found

    def _photo_row(self, source_id):
        row = None
        if isinstance(source_id, str) and source_id:
            row = self._conn.execute(
                "SELECT s.*, r.controls_json, x.no_limite AS off_reference FROM sources s "
                "LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id "
                "LEFT JOIN auto_adjustments x ON x.source_id = s.id "
                "AND x.revision_id = s.current_revision_id "
                "WHERE s.session_id = ? AND s.id = ?",
                (self.session_id, source_id),
            ).fetchone()
        if row is None:
            raise PhotoNotFound(PHOTO_NOT_FOUND_TEXT)
        return row

    @staticmethod
    def _row_alerts(row):
        found = json.loads(row["alerts_json"]) if row["alerts_json"] != "[]" else []
        if row["off_reference"]:
            found = [*found, alerts.ALERT_OFF_REFERENCE]
        return found

    def thumb_source(self, source_id):
        """What the thumbnail route needs to render the photo's current revision."""
        with self._lock:
            sess = self._session_row()
            row = self._photo_row(source_id)
            if not row["readable"] or row["current_revision_id"] is None:
                raise ReviewRefused("Esta foto não pôde ser lida, então não tem miniatura.")
            return {
                "source_dir": Path(sess["source_dir"]),
                "rel_path": row["rel_path"],
                "sha256": row["sha256"],
                "kind": row["kind"],
                "controls": json.loads(row["controls_json"])
                if row["controls_json"]
                else tone.neutral(),
                "recipe_revision_id": row["current_revision_id"],
                "stamp": self._check_stamp(source_id),
            }

    def _check_stamp(self, source_id):
        """(size, mtime_ns) saved when the content was last checked (None, None if never)."""
        found = self._conn.execute(
            "SELECT check_size, check_mtime_ns FROM sources WHERE id = ?", (source_id,)
        ).fetchone()
        return tuple(found)

    # ------------------------------------------------------------------ overview listing

    def _overview_rows(self):
        """Every photo in the order of the state, with its alert, approval and ready status."""
        rows = self._conn.execute(
            "SELECT s.id, s.rel_path, s.readable, s.group_id, s.is_exception, s.in_sample, "
            "s.alerts_json, s.current_revision_id, g.id AS known_group, "
            "g.position AS group_position, g.camera_label, g.reference_source_id, "
            "r.revision_number, r.author, a.status AS approval_status, "
            "a.recipe_revision_id AS approval_rev_id, x.no_limite AS off_reference "
            "FROM sources s "
            "LEFT JOIN groups g ON g.id = s.group_id AND g.session_id = s.session_id "
            "LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id "
            "LEFT JOIN approvals a ON a.source_id = s.id "
            "LEFT JOIN auto_adjustments x ON x.source_id = s.id "
            "AND x.revision_id = s.current_revision_id "
            "WHERE s.session_id = ? "
            "ORDER BY CASE WHEN g.id IS NULL THEN 1 ELSE 0 END ASC, g.position ASC, "
            "s.position ASC, s.rel_path ASC",
            (self.session_id,),
        ).fetchall()
        dismissed_by = self._dismissed_map()
        out = []
        for r in rows:
            found = self._row_alerts_now(r["id"], self._row_alerts(r))
            pending, dismissed = _split_alerts(found, dismissed_by.get(r["id"], ()))
            readable = bool(r["readable"])
            approval = None
            if (
                r["approval_status"] is not None
                and r["approval_rev_id"] == r["current_revision_id"]
            ):
                approval = r["approval_status"]
            out.append(
                {
                    "row": r,
                    "pending": pending,
                    "dismissed": dismissed,
                    "failed": not readable or alerts.ALERT_READ_FAILURE in found,
                    "approval": approval,
                    "left_out": r["approval_status"] == LEFT_OUT,
                    "ready": (
                        readable
                        and alerts.ALERT_READ_FAILURE not in found
                        and r["current_revision_id"] is not None
                    ),
                }
            )
        return out

    def _overview_item(self, entry):
        r = entry["row"]
        revision = r["current_revision_id"]
        readable = bool(r["readable"])
        thumb = None
        if readable and revision is not None:
            thumb = f"/api/sessions/{self.session_id}/photos/{r['id']}/thumb?rev={revision}"
        return {
            "id": r["id"],
            "nome": Path(r["rel_path"]).name,
            "legivel": readable,
            "grupo_id": r["group_id"],
            "grupo_posicao": None if r["known_group"] is None else r["group_position"] + 1,
            "grupo_rotulo": r["camera_label"],
            "referencia": bool(r["known_group"] and r["reference_source_id"] == r["id"]),
            "avisos_pendentes": entry["pending"],
            "avisos_dispensados": entry["dismissed"],
            "excecao": bool(r["is_exception"]),
            "aprovacao": entry["approval"],
            "fora_da_gravacao": entry["left_out"],
            "pronta": entry["ready"],
            "revisao": revision,
            "numero_revisao": r["revision_number"],
            "automatica": bool(r["author"] and r["author"].startswith(AUTOMATIC_AUTHOR)),
            "miniatura": thumb,
        }

    @staticmethod
    def _overview_text(total, ready, attention, approved):
        if total == 0:
            return "Este ensaio não tem fotos."
        text = "1 foto pronta." if ready == 1 else f"{_count_pt(ready)} fotos prontas."
        if attention == 0:
            text += " Nenhuma falha de leitura."
        elif attention == 1:
            text += " 1 falha de leitura."
        else:
            text += f" {_count_pt(attention)} falhas de leitura."
        return text

    def _overview_summary(self, entries):
        total = len(entries)
        ready = sum(1 for e in entries if e["ready"])
        approved = sum(1 for e in entries if e["approval"] == "approved")
        left_out = sum(1 for e in entries if e["left_out"])
        sample = [e for e in entries if e["row"]["in_sample"]]
        undo_count = self._conn.execute(
            "SELECT COUNT(*) FROM undo_entries WHERE session_id = ?", (self.session_id,)
        ).fetchone()[0]
        return {
            "total": total,
            "prontas": ready,
            "precisam_atencao": sum(1 for e in entries if e["failed"]),
            "aprovadas": approved,
            "falhas_leitura": sum(1 for e in entries if e["failed"]),
            "fora_da_gravacao": left_out,
            "a_gravar": sum(1 for e in entries if e["row"]["readable"] and not e["left_out"]),
            "prontas_para_aprovar": sum(1 for e in entries if e["ready"] and not e["approval"]),
            "marcadas_revisar": sum(1 for e in entries if e["approval"] == "review"),
            "amostra": {
                "total": len(sample),
                "aprovadas": sum(1 for e in sample if e["approval"] == "approved"),
            },
            "pode_desfazer": undo_count > 0,
            "passos_desfazer": undo_count,
            "texto": self._overview_text(
                total, ready, sum(1 for e in entries if e["failed"]), approved
            ),
        }

    def overview(self, filtro="todas", grupo=None, offset=0, limit=OVERVIEW_LIMIT, so_ids=False):
        """Paged, filterable listing of every photo plus whole-shoot counts; reads no pixels."""
        if filtro == "atencao":  # F35: migrate the retired aesthetic filter.
            filtro = "todas"
        if not isinstance(filtro, str) or filtro not in OVERVIEW_FILTERS:
            raise ReviewRefused("Filtro desconhecido.")
        for number, low, high in ((offset, 0, None), (limit, 1, OVERVIEW_MAX_LIMIT)):
            if type(number) is not int or number < low or (high is not None and number > high):
                raise ReviewRefused("Página inválida.")
        with self._lock:
            self._session_row()
            entries = self._overview_rows()
            groups_out = {}
            for g in self._conn.execute(
                "SELECT id, position, camera_label, reference_source_id FROM groups "
                "WHERE session_id = ? ORDER BY position ASC",
                (self.session_id,),
            ):
                groups_out[g["id"]] = {
                    "id": g["id"],
                    "posicao": g["position"] + 1,
                    "rotulo": g["camera_label"],
                    "total": 0,
                    "precisam_atencao": 0,
                    "aprovadas": 0,
                    "referencia": g["reference_source_id"],
                }
            if grupo is not None and (not isinstance(grupo, str) or grupo not in groups_out):
                raise GroupNotFound("Grupo não encontrado.")
            for e in entries:
                group = groups_out.get(e["row"]["group_id"])
                if group is not None:
                    group["total"] += 1
                    group["precisam_atencao"] += 1 if e["failed"] else 0
                    group["aprovadas"] += 1 if e["approval"] == "approved" else 0
            keep = {
                "todas": lambda e: True,
                # Compatibility for older clients: this filter now means operational failures.
                "falhas": lambda e: e["failed"],
                "prontas": lambda e: e["ready"],
                "aprovadas": lambda e: e["approval"] == "approved",
                "nao_aprovadas": lambda e: e["approval"] != "approved",
                "fora": lambda e: e["left_out"],
            }[filtro]
            chosen = [
                e for e in entries if keep(e) and (grupo is None or e["row"]["group_id"] == grupo)
            ]
            body = {
                "filtro": filtro,
                "grupo": grupo,
                "offset": offset,
                "limit": limit,
                "total_filtrado": len(chosen),
            }
            if so_ids:
                body["ids"] = [e["row"]["id"] for e in chosen]
            else:
                page = chosen[offset : offset + limit]
                more = offset + limit < len(chosen)
                body["proximo_offset"] = offset + limit if more else None
                body["itens"] = [self._overview_item(e) for e in page]
            body["resumo"] = self._overview_summary(entries)
            body["grupos"] = list(groups_out.values())
            return body

    # ------------------------------------------------------------------ small undo steps

    def _photo_snapshot(self, row):
        """One photo's own state (and its group's sample), never the whole session."""
        source = {
            key: row[key]
            for key in (
                "id",
                "is_exception",
                "exception_reason",
                "in_sample",
                "alerts_json",
                "detector_status",
                "current_revision_id",
            )
        }
        sample = None
        if row["group_id"]:
            sample = [
                r[0]
                for r in self._conn.execute(
                    "SELECT id FROM sources WHERE session_id = ? AND group_id = ? "
                    "AND in_sample = 1 ORDER BY id ASC",
                    (self.session_id, row["group_id"]),
                )
            ]
        approval = self._approval_snapshot(row["id"])["approval"]
        stored = self._conn.execute(
            "SELECT * FROM preset_applications WHERE source_id = ?", (row["id"],)
        ).fetchone()
        return {
            "scope": "photo",
            "source": source,
            "group_id": row["group_id"],
            "sample_ids": sample,
            "approval": approval,
            "preset_application": dict(stored) if stored else None,
        }

    def _restore_scoped(self, snapshot):
        scope = snapshot["scope"]
        if scope == "approvals":
            for item in snapshot["approvals"]:
                self._restore_approval({"source_id": item["source_id"], "approval": item["row"]})
            return
        if scope == "dismissal":
            self._conn.execute(
                "DELETE FROM alert_dismissals WHERE session_id = ? AND source_id = ? AND alert = ?",
                (self.session_id, snapshot["source_id"], snapshot["alert"]),
            )
            previous = snapshot["row"]
            if previous:
                self._conn.execute(
                    "INSERT INTO alert_dismissals (source_id, session_id, alert, revision_id, "
                    "created_at) VALUES (?, ?, ?, ?, ?)",
                    (
                        snapshot["source_id"],
                        self.session_id,
                        snapshot["alert"],
                        previous["revision_id"],
                        previous["created_at"],
                    ),
                )
            if snapshot.get("approval"):  # the approval the restore took back
                self._restore_approval(
                    {"source_id": snapshot["source_id"], "approval": snapshot["approval"]}
                )
            return
        source = snapshot["source"]
        self._conn.execute(
            "UPDATE sources SET is_exception = ?, exception_reason = ?, in_sample = ?, "
            "alerts_json = ?, detector_status = ?, current_revision_id = ? "
            "WHERE session_id = ? AND id = ?",
            (
                source["is_exception"],
                source["exception_reason"],
                source["in_sample"],
                source["alerts_json"],
                source["detector_status"],
                source["current_revision_id"],
                self.session_id,
                source["id"],
            ),
        )
        self._restore_approval({"source_id": source["id"], "approval": snapshot["approval"]})
        if "preset_application" in snapshot:  # PRESETS-SIMPLE: the model marked on the photo
            self._restore_photo_preset(source["id"], snapshot["preset_application"])
        if "auto_adjustment" in snapshot:  # SESSAO-RAPIDA: the photo's adaptation record
            self._conn.execute("DELETE FROM auto_adjustments WHERE source_id = ?", (source["id"],))
            kept = snapshot["auto_adjustment"]
            if kept:
                self._conn.execute(
                    "INSERT INTO auto_adjustments (source_id, session_id, revision_id, medida, "
                    "no_limite, exposicao, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        kept["source_id"],
                        self.session_id,
                        kept["revision_id"],
                        kept["medida"],
                        kept["no_limite"],
                        kept["exposicao"],
                        kept["updated_at"],
                    ),
                )
        if snapshot["sample_ids"] is not None:
            members = self._conn.execute(
                "SELECT id FROM sources WHERE session_id = ? AND group_id = ?",
                (self.session_id, snapshot["group_id"]),
            ).fetchall()
            sampled = set(snapshot["sample_ids"])
            for member in members:
                self._conn.execute(
                    "UPDATE sources SET in_sample = ? WHERE id = ?",
                    (1 if member["id"] in sampled else 0, member["id"]),
                )

    # ------------------------------------------------------------------ one photo: save

    def _linear_thumb(self, sess, row):
        """The photo's small linear thumbnail (before geometry), kept in memory (SESSAO-RAPIDA)."""
        try:
            return self._thumb_for(sess["source_dir"], row)
        except Exception:  # noqa: BLE001 - unreadable right now: the caller degrades
            return None

    def _photo_frame(self, sess, row, controls):
        """Thumbnail with the photo's own geometry and its face boxes, or None if unreadable."""
        thumb = self._linear_thumb(sess, row)
        if thumb is None:
            return None
        try:
            frame = geometry.apply(thumb, (controls or {}).get("geometry"))
        except Exception:  # noqa: BLE001 - a geometry that cannot be drawn is a read failure
            return None
        return frame

    def _evaluate_cached(self, sess, row, controls):
        frame = self._photo_frame(sess, row, controls)
        if frame is None:
            return {"alerts": [alerts.ALERT_READ_FAILURE], "detector_status": "not_evaluated"}
        return {"alerts": [], "detector_status": "not_evaluated"}

    def _merge_request(self, row, key):
        """The undo entry a new autosave of this photo may join, or None."""
        entry = self._conn.execute(
            "SELECT id, action_type, snapshot_json FROM undo_entries "
            "WHERE session_id = ? ORDER BY id DESC LIMIT 1",
            (self.session_id,),
        ).fetchone()
        if entry is None or entry["action_type"] != "autosave":
            return None
        snapshot = json.loads(entry["snapshot_json"])
        mark = snapshot.get("autosave") or {}
        age = _autosave_clock() - float(mark.get("at", 0.0))
        if (
            snapshot.get("scope") != "photo"
            or snapshot["source"]["id"] != row["id"]
            or mark.get("key") != key
            or mark.get("revision_id") != row["current_revision_id"]
            or not 0.0 <= age <= AUTOSAVE_WINDOW
        ):
            return None
        return entry["id"], snapshot

    def _revision_in_use(self, revision_id):
        for table, column in (
            ("approvals", "recipe_revision_id"),
            ("preset_applications", "base_revision_id"),
            ("preset_applications", "result_revision_id"),
            ("auto_adjustments", "revision_id"),
            ("alert_dismissals", "revision_id"),
            ("export_items", "recipe_revision_id"),
        ):
            used = self._conn.execute(
                f"SELECT 1 FROM {table} WHERE {column} = ? LIMIT 1", (revision_id,)
            ).fetchone()
            if used is not None:
                return True
        return False

    def _write_photo_revision(
        self, sess, row, normalized, author, action, *, merge_key=False, alert_res=None
    ):
        """New revision of one photo as an individual adjustment, with a small undo step.

        With `merge_key` (None or a text; False means "never merge") the save joins the
        previous autosave of the same photo and key: one undo step, one revision.
        `alert_res` is the evaluation of `normalized` when the caller already has it.
        Returns True when it joined.
        """
        if alert_res is None:
            alert_res = self._evaluate_cached(sess, row, normalized)
        joined = None if merge_key is False else self._merge_request(row, merge_key)
        snapshot = joined[1] if joined else self._photo_snapshot(row)
        with self._conn:
            self._conn.execute(DROP_APPROVAL, (row["id"],))
            self._drop_model_mark(row, normalized)
            if joined and not self._revision_in_use(row["current_revision_id"]):
                self._conn.execute(  # the in-between revision of the run is replaced
                    "DELETE FROM recipe_revisions WHERE id = ? AND source_id = ?",
                    (row["current_revision_id"], row["id"]),
                )
            rev_id = self._insert_revision(row["id"], normalized, author)
            if merge_key is not False:
                snapshot["autosave"] = {
                    "key": merge_key,
                    "revision_id": rev_id,
                    "at": _autosave_clock(),
                }
            if joined:
                self._conn.execute(
                    "UPDATE undo_entries SET snapshot_json = ? WHERE id = ?",
                    (json.dumps(snapshot, sort_keys=True), joined[0]),
                )
            else:
                self._push_undo(action, snapshot)
            # F26: cropping or rotating is always just this photo, so it never makes an exception
            mark = (
                ", is_exception = 1, exception_reason = 'ajuste individual'"
                if _tone_changed(self._existing_controls(row), normalized)
                else ""
            )
            self._conn.execute(
                f"UPDATE sources SET current_revision_id = ?{mark}, alerts_json = ?, "
                "detector_status = ? WHERE id = ?",
                (
                    rev_id,
                    json.dumps(alert_res["alerts"], ensure_ascii=False),
                    alert_res["detector_status"],
                    row["id"],
                ),
            )
            if row["group_id"]:
                self._refresh_group_sample(row["group_id"], int(sess["sample_seed"]))
        return bool(joined)

    @staticmethod
    def _existing_controls(row):
        return json.loads(row["controls_json"]) if row["controls_json"] else tone.neutral()

    def autosave_controls(self, source_id, controls, *, key=None, expected_revision=None):
        """Save one photo's controls as the screen changes them (F25).

        Consecutive saves of the same photo with the same `key`, less than AUTOSAVE_WINDOW
        seconds apart and with nothing else in between, are one undo step and one revision;
        the revision before the run is kept and is where Undo goes back to.
        """
        if key is not None and (not isinstance(key, str) or len(key) > AUTOSAVE_KEY_MAX):
            raise ReviewRefused(BAD_CONTROLS_TEXT)
        self._warm_thumbs([source_id])  # SESSAO-RAPIDA: the file is read outside the lock
        with self._lock:
            sess = self._session_row()
            row = self._photo_row(source_id)
            if not row["readable"]:
                raise ReviewRefused("Esta foto não pôde ser lida e não aceita ajustes.")
            if expected_revision is not None and expected_revision != row["current_revision_id"]:
                raise RevisionConflict
            existing = self._existing_controls(row)
            try:
                normalized = _merge_controls_for_photo(
                    existing, controls, row["iso"], allow_geometry=True
                )
            except (ValueError, TypeError, AttributeError):
                raise ReviewRefused(BAD_CONTROLS_TEXT) from None
            if normalized == tone.normalize_controls(existing):
                return {"gravou": False, "fundiu": False, "state": self.get_state()}
            self._require_origin()
            alert_res = self._evaluate_cached(sess, row, normalized)
            if alerts.ALERT_READ_FAILURE in alert_res["alerts"]:
                raise ReviewRefused(UNREADABLE_NOW_TEXT)  # never a revision marked as failed
            joined = self._write_photo_revision(
                sess,
                row,
                normalized,
                AUTOSAVE_AUTHOR,
                "autosave",
                merge_key=key,
                alert_res=alert_res,
            )
            return {"gravou": True, "fundiu": joined, "state": self.get_state()}

    # ------------------------------------------------------------------ alerts of one photo

    def _reference_controls(self, row):
        """Current controls of the group's reference photo; None for the reference itself."""
        ref = self._conn.execute(
            "SELECT s.id, r.controls_json FROM groups g "
            "JOIN sources s ON s.id = g.reference_source_id AND s.readable = 1 "
            "LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id "
            "WHERE g.session_id = ? AND g.id = ?",
            (self.session_id, row["group_id"]),
        ).fetchone()
        if ref is None or ref["id"] == row["id"] or not ref["controls_json"]:
            return None
        return json.loads(ref["controls_json"])

    def _alerts_body(self, sess, row):
        found = self._row_alerts(row)
        gone = self._conn.execute(
            "SELECT alert FROM alert_dismissals WHERE session_id = ? AND source_id = ? "
            "AND revision_id IS ?",
            (self.session_id, row["id"], row["current_revision_id"]),
        ).fetchall()
        pending, dismissed = _split_alerts(found, {r["alert"] for r in gone})
        existing = tone.normalize_controls(self._existing_controls(row))
        frame, details, faces, reference = None, {}, None, None
        if found and row["readable"]:
            frame = self._photo_frame(sess, row, existing)
            reference = self._reference_controls(row)
            reference = reference and tone.without_detail(reference)
        if frame is not None:
            shown = tone.without_detail(existing)  # DETALHE: the frame is a thumbnail
            kept = self._faces_for_frame(row["id"], existing, sess, row)  # FACES
            measured = alerts.alert_details(frame, controls=shown, face_result=kept)
            details = measured["detalhes"]
            faces = {"boxes": measured["faces"], "status": measured["detector_status"]}
        cards = []
        for name in found:
            try:
                card = alerts.describe(name)
            except ValueError:  # a name this version does not know: shown, never fatal
                card = {
                    "aviso": name,
                    "titulo": name,
                    "explicacao": "O programa marcou esta foto para você conferir.",
                    "o_que_fazer": "Confira a foto.",
                    "botao": None,
                    "pode_dispensar": True,
                }
            label = card.pop("botao")
            fix = None
            if label and frame is not None:

                def as_saved(candidate):  # the controls a save of this candidate would store
                    delta = {
                        key: candidate.get(key, 0.0)
                        for key in alerts.LIGHT_KEYS
                        if candidate.get(key, 0.0) != existing.get(key, 0.0)
                    }
                    return _merge_controls_for_photo(existing, delta, row["iso"])

                suggested = alerts.suggest_fix(
                    name,
                    frame,
                    shown,
                    face_result=faces,
                    reference_controls=reference,
                    finalize=as_saved,
                )
                if suggested is not None:
                    result = suggested["controls"]
                    lines = alerts.describe_changes(existing, result)
                    fix = {
                        "rotulo": label,
                        "resolve": suggested["resolve"],
                        "controles": result,
                        "mudancas": lines,
                        "texto": alerts.changes_text(lines),
                    }
            cards.append(
                {
                    **card,
                    "estado": "dispensado" if name in dismissed else "pendente",
                    "regiao": details.get(name, {}).get("regiao"),
                    "correcao": fix,
                }
            )
        return {
            "source_id": row["id"],
            "recipe_revision_id": row["current_revision_id"],
            "pendentes": len(pending),
            "dispensados": len(dismissed),
            "avisos": cards,
        }

    def photo_alerts(self, source_id):
        """Every alert of the photo with its texts, place, state and suggested fix (F24)."""
        with self._lock:
            return self._alerts_body(self._session_row(), self._photo_row(source_id))

    @staticmethod
    def _known_alert(alert):
        if not isinstance(alert, str) or alert not in alerts.ALERT_TEXTS:
            raise ReviewRefused(alerts.UNKNOWN_ALERT_TEXT)
        return alert

    def fix_alert(self, source_id, alert, *, expected_revision=None):
        """Apply the suggested fix as a normal individual revision: one small undo step."""
        self._known_alert(alert)
        self._warm_thumbs([source_id])  # SESSAO-RAPIDA: the file is read outside the lock
        with self._lock:
            sess = self._session_row()
            row = self._photo_row(source_id)
            if expected_revision is not None and expected_revision != row["current_revision_id"]:
                raise RevisionConflict
            self._require_origin()
            body = self._alerts_body(sess, row)
            card = next((c for c in body["avisos"] if c["aviso"] == alert), None)
            if card is None:
                raise ReviewRefused(NO_SUCH_ALERT_TEXT)
            fix = card["correcao"]
            if fix is None:
                raise ReviewRefused("Não há correção automática para este aviso nesta foto.")
            # checked once more by the very evaluation that is stored with the revision
            alert_res = self._evaluate_cached(sess, row, fix["controles"])
            if set(alert_res["alerts"]) - set(self._row_alerts(row)):
                raise ReviewRefused(FIX_WOULD_ALERT_TEXT)
            self._write_photo_revision(
                sess, row, fix["controles"], FIX_AUTHOR, "alert_fix", alert_res=alert_res
            )
            resolved = alert not in alert_res["alerts"]
            lead = alerts.fixed_text(alert)
            if not resolved:  # it helped as far as it was safe; the alert stays for her to decide
                lead = alerts.partial_text(alert) or lead
            text = " ".join(t for t in (lead, fix["texto"]) if t)
            return {
                "texto": text,
                "resolveu": resolved,
                "avisos": self._alerts_body(sess, self._photo_row(source_id)),
                "state": self.get_state(),
            }

    def _dismissal_change(self, source_id, alert, dismiss):
        self._known_alert(alert)
        with self._lock:
            sess = self._session_row()
            row = self._photo_row(source_id)
            if alert not in self._row_alerts(row):
                raise ReviewRefused(NO_SUCH_ALERT_TEXT)
            if alert == alerts.ALERT_READ_FAILURE or row["current_revision_id"] is None:
                raise ReviewRefused(
                    "Este aviso não pode ser dispensado: a foto não pôde ser lida e "
                    "não entra na gravação."
                )
            previous = self._conn.execute(
                "SELECT revision_id, created_at FROM alert_dismissals "
                "WHERE session_id = ? AND source_id = ? AND alert = ?",
                (self.session_id, source_id, alert),
            ).fetchone()
            active = previous is not None and previous["revision_id"] == row["current_revision_id"]
            if dismiss and active:
                raise ReviewRefused("Este aviso já foi dispensado.")
            if not dismiss and not active:
                raise ReviewRefused("Este aviso não está dispensado.")
            snapshot = {
                "scope": "dismissal",
                "source_id": source_id,
                "alert": alert,
                "row": previous and dict(previous),
            }
            # A pending alert and an approval cannot live together: bringing the alert back
            # on an approved photo takes the approval away, in this same undo step.
            approval = None if dismiss else self._approval_snapshot(source_id)["approval"]
            unapprove = bool(
                approval
                and approval["status"] == "approved"
                and approval["recipe_revision_id"] == row["current_revision_id"]
            )
            if unapprove:
                snapshot["approval"] = approval
            with self._conn:
                self._push_undo("alert_dismiss" if dismiss else "alert_restore", snapshot)
                if unapprove:
                    self._conn.execute(DROP_APPROVAL, (source_id,))
                self._conn.execute(
                    "DELETE FROM alert_dismissals WHERE session_id = ? AND source_id = ? "
                    "AND alert = ?",
                    (self.session_id, source_id, alert),
                )
                if dismiss:
                    self._conn.execute(
                        "INSERT INTO alert_dismissals (source_id, session_id, alert, "
                        "revision_id, created_at) VALUES (?, ?, ?, ?, ?)",
                        (source_id, self.session_id, alert, row["current_revision_id"], _now_iso()),
                    )
            text = "Aviso dispensado nesta foto." if dismiss else "O aviso voltou para esta foto."
            if unapprove:
                text += " Como ela estava aprovada, a aprovação foi retirada."
            return {
                "texto": text,
                "aprovacao_retirada": unapprove,
                "avisos": self._alerts_body(sess, self._photo_row(source_id)),
                "state": self.get_state(),
            }

    def dismiss_alert(self, source_id, alert):
        """ "Está bom assim": the alert stops counting while this revision is the current one."""
        return self._dismissal_change(source_id, alert, True)

    def restore_alert(self, source_id, alert):
        return self._dismissal_change(source_id, alert, False)

    # ------------------------------------------------------------------ approve the ready ones

    def _checked_ids(self, source_ids, known, empty_text):
        if not isinstance(source_ids, list) or not source_ids:
            raise ReviewRefused(empty_text)
        if len(source_ids) > SELECTION_MAX:
            raise ReviewRefused(TOO_MANY_TEXT)
        if any(not isinstance(i, str) or i not in known for i in source_ids):
            raise ReviewRefused(FOREIGN_IDS_TEXT)
        return list(dict.fromkeys(source_ids))

    @staticmethod
    def _approve_text(done, alerted, failed, marked, simulate):
        if done == 0:
            text = "Nenhuma foto nova para aprovar."
        elif simulate:
            text = (
                "1 foto será aprovada."
                if done == 1
                else f"{_count_pt(done)} fotos serão aprovadas."
            )
        else:
            text = "1 foto aprovada." if done == 1 else f"{_count_pt(done)} fotos aprovadas."
        parts = []
        if alerted:
            parts.append(f"{_count_pt(alerted)} {'tem' if alerted == 1 else 'têm'} aviso")
        if failed:
            parts.append(
                "1 não pôde ser lida"
                if failed == 1
                else f"{_count_pt(failed)} não puderam ser lidas"
            )
        if parts:
            one = alerted + failed == 1
            if simulate:
                tail = "essa fica para você olhar" if one else "essas ficam para você olhar"
            else:
                tail = "essa ficou para você olhar" if one else "essas ficaram para você olhar"
            text += f" {' e '.join(parts)}: {tail}."
        if marked:
            text += (
                " 1 marcada para revisar fica como está."
                if marked == 1
                else f" {_count_pt(marked)} marcadas para revisar ficam como estão."
            )
        return text

    def approve_ready(self, source_ids=None, *, simulate=False):
        """Approve, in one undo step, every READY photo not yet approved nor marked to review."""
        if not isinstance(simulate, bool):
            raise ReviewRefused(BAD_REQUEST_TEXT)
        with self._lock:
            self._session_row()
            entries = self._overview_rows()
            if source_ids is not None:
                wanted = set(
                    self._checked_ids(
                        source_ids,
                        {e["row"]["id"] for e in entries},
                        "A lista de fotos é inválida.",
                    )
                )
                entries = [e for e in entries if e["row"]["id"] in wanted]
            targets = [e["row"] for e in entries if e["ready"] and not e["approval"]]
            failed = sum(1 for e in entries if e["failed"])
            alerted = sum(1 for e in entries if not e["ready"] and not e["failed"])
            marked = sum(1 for e in entries if e["ready"] and e["approval"] == "review")
            outcome = {
                "aprovadas": len(targets),
                "ja_aprovadas": sum(
                    1 for e in entries if e["ready"] and e["approval"] == "approved"
                ),
                "com_aviso": alerted,
                "falhas_leitura": failed,
                "marcadas_revisar": marked,
                "simulado": simulate,
                "texto": self._approve_text(len(targets), alerted, failed, marked, simulate),
            }
            if simulate:
                return outcome
            if targets:
                stored = {
                    r["source_id"]: dict(r)
                    for r in self._conn.execute(
                        "SELECT source_id, status, recipe_revision_id, updated_at FROM approvals "
                        "WHERE session_id = ?",
                        (self.session_id,),
                    )
                }
                snapshot = {
                    "scope": "approvals",
                    "approvals": [
                        {"source_id": t["id"], "row": stored.get(t["id"])} for t in targets
                    ],
                }
                now = _now_iso()
                with self._conn:
                    self._push_undo("approve_ready", snapshot)
                    self._conn.executemany(
                        "INSERT INTO approvals "
                        "(source_id, session_id, status, recipe_revision_id, updated_at) "
                        "VALUES (?, ?, 'approved', ?, ?) "
                        "ON CONFLICT(source_id) DO UPDATE SET status = excluded.status, "
                        "recipe_revision_id = excluded.recipe_revision_id, "
                        "updated_at = excluded.updated_at",
                        [
                            (t["id"], self.session_id, t["current_revision_id"], now)
                            for t in targets
                        ],
                    )
            return {**outcome, "state": self.get_state()}

    # ------------------------------------------------------------------ apply to a selection

    @staticmethod
    def _selection_sum(controls):
        """The differences of a "somar" request, checked; those that round to zero are dropped."""
        if type(controls) is not dict or not controls:
            raise ReviewRefused("Escolha o que somar antes de continuar.")
        if set(controls) - set(SUM_LIMITS):
            raise ReviewRefused(
                "Somar só vale para Exposição, Realces, Sombras, Brancos, Pretos, Temperatura, "
                "Contraste, Matiz e Vibração."
            )
        for key, value in controls.items():
            if type(value) not in (int, float) or (
                type(value) is float and not math.isfinite(value)
            ):
                raise ReviewRefused(BAD_CONTROLS_TEXT)
            if abs(value) > SUM_LIMITS[key]:
                raise ReviewRefused("A mudança pedida passa da faixa do controle.")
        deltas = {key: tone.r4(value) for key, value in controls.items() if tone.r4(value)}
        if not deltas:
            raise ReviewRefused("Nada para somar: a mudança está em zero.")
        return deltas

    def _selection_prepare(
        self, source_ids, controls, mode, reference_source_id, include_exceptions, *, sums=False
    ):
        """Under the lock: check the request and copy the rows the calculation will read.

        `sums` also accepts "somar" (F52) and "igualar" (F54), which only the selection routes
        offer.
        """
        if not isinstance(source_ids, list) or not source_ids:
            raise ReviewRefused("Selecione ao menos uma foto.")
        adding = sums and mode == "somar"
        evening = sums and mode == "igualar"
        referenced = not (adding or evening)
        if referenced and mode not in APPLY_MODES:
            raise ReviewRefused("Modo de aplicação inválido.")
        if adding:  # no reference; "Só esta foto" is included and keeps its mark (I7)
            controls = self._selection_sum(controls)
            reference_source_id, include_exceptions = None, True
        if evening:  # nothing to choose: "Só esta foto" counts in the median and stays
            if controls is not None or reference_source_id is not None:
                raise ReviewRefused(BAD_REQUEST_TEXT)
            controls, include_exceptions = {}, False
        if not isinstance(include_exceptions, bool):
            raise ReviewRefused(BAD_REQUEST_TEXT)
        if controls is not None and referenced:
            try:
                if type(controls) is not dict:
                    raise ValueError
                tone.normalize_controls(controls)
            except (ValueError, TypeError, AttributeError):
                raise ReviewRefused(BAD_CONTROLS_TEXT) from None
        sess = self._session_row()
        by_id = {
            r["id"]: r
            for r in self._conn.execute(
                "SELECT s.*, r.controls_json FROM sources s "
                "LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id "
                "WHERE s.session_id = ?",
                (self.session_id,),
            )
        }
        ids = self._checked_ids(source_ids, by_id, "Selecione ao menos uma foto.")
        ref_row = by_id.get(reference_source_id) if isinstance(reference_source_id, str) else None
        if referenced and (ref_row is None or not ref_row["readable"]):
            raise ReviewRefused(BAD_REFERENCE_TEXT)
        if controls is None:  # the reference as it is saved: its light, never its geometry
            saved = tone.normalize_controls(self._existing_controls(ref_row))
            controls = {key: saved.get(key, 0.0) for key in alerts.LIGHT_KEYS if key != "wb"}
        self._require_origin()
        rows = [by_id[i] for i in ids if by_id[i]["readable"]]
        unreadable = len(ids) - len(rows)
        even_prep, state = {}, []
        if evening:
            even_prep = self._even_prepare([by_id[i] for i in ids])
            rows = [r for r in rows if r["id"] not in even_prep["left_out"]]
            # any change in a marked photo moves the median: the previewed plan is then old
            state = [
                [by_id[i]["current_revision_id"], by_id[i]["is_exception"]] for i in sorted(ids)
            ] + [sorted(even_prep["left_out"])]
        return {
            "sess": sess,
            "mode": mode,
            "controls": controls,
            "ref_row": ref_row,
            "rows": rows,
            "include": include_exceptions,
            "selected": len(ids),
            "ignored": unreadable,
            **even_prep,
            "kept": [] if include_exceptions else [r["id"] for r in rows if r["is_exception"]],
            # what makes a previewed plan reusable: the same request on the same reference
            "signature": json.dumps(
                [
                    ids,
                    controls,
                    mode,
                    ref_row and ref_row["id"],
                    ref_row and ref_row["current_revision_id"],
                    include_exceptions,
                    state,
                ],
                sort_keys=True,
            ),
        }

    def _selection_compute(self, prep, work=None):
        """Outside the lock: read the photos and work out every target. Writes nothing."""
        rows, controls, include = prep["rows"], prep["controls"], prep["include"]
        unread, extra = 0, {}
        if prep["mode"] == "igualar":
            targets, unread, extra = self._even_targets(prep, work)
        elif prep["mode"] == "adaptar":
            try:
                targets = self._adapt_targets(
                    prep["sess"],
                    rows,
                    prep["ref_row"],
                    controls,
                    include_exceptions=include,
                    work=work,
                )
            except ValueError as refused:
                raise ReviewRefused(str(refused)) from None
            unread = len(rows) - len(prep["kept"]) - len(targets)  # could not be read right now
        else:
            targets = []
            for row in rows:
                if row["is_exception"] and not include:
                    continue
                existing = self._existing_controls(row)
                before = tone.normalize_controls(existing)
                wanted, clipped = controls, False
                if prep["mode"] == "somar":
                    raw = {k: tone.r4(before.get(k, 0.0) + v) for k, v in controls.items()}
                    wanted = {
                        k: tone.clamp(v, -SUM_LIMITS[k], SUM_LIMITS[k]) for k, v in raw.items()
                    }
                    clipped = wanted != raw
                if prep["mode"] == "somar" and all(
                    before.get(k, 0.0) == v for k, v in wanted.items()
                ):
                    merged = before  # already at the end of the range: nothing to write
                else:
                    merged = _merge_controls_for_photo(existing, wanted, row["iso"])
                targets.append(
                    {
                        "row": row,
                        "merged": merged,
                        "changed": merged != before,
                        "medida": None,
                        "no_limite": clipped,
                        "alerts": None,
                    }
                )
        return {
            "sess": prep["sess"],
            "mode": prep["mode"],
            "selected": prep["selected"],
            "kept": prep["kept"],
            "signature": prep["signature"],
            "targets": targets,
            "ignored": prep["ignored"] + unread,
            **extra,
        }

    # IGUALAR-BEGIN: F54
    def _even_prepare(self, marked):
        """Under the lock: what "igualar" reads besides the rows."""
        left = {
            r[0]
            for r in self._conn.execute(
                "SELECT source_id FROM approvals WHERE session_id = ? AND status = ?",
                (self.session_id, LEFT_OUT),
            )
        }
        return {"marked": marked, "left_out": left}

    def _even_targets(self, prep, work=None):
        """Outside the lock: (targets, photos not read now, counts) of "igualar"."""
        source_dir = prep["sess"]["source_dir"]
        eligible = {r["id"] for r in prep["rows"]}
        runs = even.sequences(
            [
                {
                    "row": r,
                    "camera": r["camera"],
                    "capture_epoch": _capture_epoch(r["capture"]),
                    "rel_path": r["rel_path"],
                }
                for r in prep["marked"]
            ]
        )
        runs = [[m["row"] for m in run if m["row"]["id"] in eligible] for run in runs]
        work = _Work() if work is None else work
        long = [r for run in runs if len(run) >= even.MIN_SEQUENCE for r in run]
        work.begin("editando", len(long) + sum(not r["is_exception"] for r in long))

        def picture(row):
            """(thumbnail as framed, controls without the manual filters), or None."""
            existing = self._existing_controls(row)
            try:
                thumb = self._thumb_for(source_dir, row)
                thumb = geometry.apply(thumb, existing.get("geometry"))
            except Exception:  # noqa: BLE001 - an unreadable photo is skipped, never fatal
                return None
            return thumb, tone.without_detail(tone.normalize_controls(existing))

        def read(row):
            got = picture(row)
            return None if got is None else even.measure(*got)

        def target(item):
            row, medida, wanted = item
            existing = self._existing_controls(row)
            before = tone.normalize_controls(existing)
            merged, limit = before, False
            if wanted is not None and wanted["segment"] is not None:
                got = picture(row)
                if got is None:
                    return None
                ev, temperature, limit = even.solve(*got, medida, wanted)
                incoming = {"exposure_ev": ev, "temperature": temperature}
                if any(before[k] != v for k, v in incoming.items()):
                    merged = _merge_controls_for_photo(existing, incoming, row["iso"])
            return {
                "row": row,
                "merged": merged,
                "changed": merged != before,
                "medida": None,
                "no_limite": limit,
                "alerts": None,
            }

        jobs, unread, found, short, odd = [], 0, 0, 0, 0
        for run in runs:
            if len(run) < even.MIN_SEQUENCE:
                wanted = [None] * len(run)
                short += len(run)
                jobs += [(r, None, None) for r in run if not r["is_exception"]]
                continue
            read_run = [
                (r, m) for r, m in zip(run, _parallel(work.each(read), run), strict=True) if m
            ]
            unread += len(run) - len(read_run)
            wanted = even.targets([m for _, m in read_run])
            segments = set()
            for (row, medida), goal in zip(read_run, wanted, strict=True):
                if goal is None:
                    odd += 1
                elif goal["segment"] is None:
                    short += 1
                else:
                    segments.add(goal["segment"])
                if not row["is_exception"]:
                    jobs.append((row, medida, goal))
            found += len(segments)
        solved = work.each(target)  # Stop holds here too
        done = _parallel(lambda job: target(job) if job[1] is None else solved(job), jobs)
        unread += sum(1 for t in done if t is None)
        counts = {
            "sequencias": found,
            "sem_sequencia": short,
            "luz_diferente": odd,
            "fora": len(prep["left_out"] & {r["id"] for r in prep["marked"]}),
        }
        return [t for t in done if t is not None], unread, counts

    @staticmethod
    def _even_short(plan, applied):
        """Those that move and still will not match the others."""
        short = sum(1 for t in plan["targets"] if t["changed"] and t["no_limite"])
        if not short:
            return ""
        if short == 1:
            if applied:
                return " 1 foto melhorou, mas não ficou totalmente igual."
            return " 1 foto vai melhorar, mas não vai ficar totalmente igual."
        if applied:
            return f" {_count_pt(short)} fotos melhoraram, mas não ficaram totalmente iguais."
        return f" {_count_pt(short)} fotos vão melhorar, mas não vão ficar totalmente iguais."

    @staticmethod
    def _even_text(plan):
        text = ""
        if plan["sem_sequencia"] == 1:
            text += " 1 foto ficou de fora porque não está numa rajada de 3 ou mais."
        elif plan["sem_sequencia"]:
            alone = _count_pt(plan["sem_sequencia"])
            text += f" {alone} fotos ficaram de fora porque não estão numa rajada de 3 ou mais."
        if plan["luz_diferente"] == 1:
            text += " 1 foto com luz ou enquadramento diferente ficou de fora."
        elif plan["luz_diferente"]:
            odd = _count_pt(plan["luz_diferente"])
            text += f" {odd} fotos com luz ou enquadramento diferente ficaram de fora."
        if plan["fora"] == 1:
            text += " 1 foto fora da entrega não entra."
        elif plan["fora"]:
            text += f" {_count_pt(plan['fora'])} fotos fora da entrega não entram."
        return text

    # IGUALAR-END

    def _selection_alerts(self, plan, work=None):
        """Outside the lock: alerts of what a copy will change; unreadable photos leave the plan."""
        sess, kept, unread = plan["sess"], [], 0

        def evaluate(target):  # SESSAO-RAPIDA: side by side, from the kept thumbnails
            if not target["changed"] or target["alerts"] is not None:
                return None
            row = target["row"]
            return self._evaluate_photo_alerts(
                sess["source_dir"], row["rel_path"], row["kind"], target["merged"], row
            )

        if work is not None:
            work.begin("editando", len(plan["targets"]))
            evaluate = work.each(evaluate)
        for target, found in zip(
            plan["targets"], _parallel(evaluate, plan["targets"]), strict=True
        ):
            if found is not None:
                if alerts.ALERT_READ_FAILURE in found["alerts"]:
                    unread += 1  # no revision for a photo that cannot be read right now
                    continue
                target = {**target, "alerts": found}
            kept.append(target)
        return {**plan, "targets": kept, "ignored": plan["ignored"] + unread}

    def _selection_current(self, plan):
        """Under the lock: the plan without the photos that changed since it was computed."""
        same = self._unchanged_since([t["row"] for t in plan["targets"]])
        fresh = [t for t in plan["targets"] if t["row"]["id"] in same]
        approved = {
            r["source_id"]
            for r in self._conn.execute(
                "SELECT a.source_id FROM approvals a JOIN sources s ON s.id = a.source_id "
                "AND s.current_revision_id = a.recipe_revision_id "
                "WHERE a.session_id = ? AND a.status = 'approved'",
                (self.session_id,),
            )
        }
        return {
            **plan,
            "targets": fresh,
            "moved": len(plan["targets"]) - len(fresh),
            "losing": sum(1 for t in fresh if t["changed"] and t["row"]["id"] in approved),
        }

    def _keep_plan(self, plan):
        """Remember a previewed plan for the apply that follows; returns its one-use token."""
        plans = self.__dict__.setdefault("_plans", {})
        token = secrets.token_urlsafe(16)
        plans[token] = (plan, _plan_clock())
        while len(plans) > PLAN_MEMORY:
            plans.pop(next(iter(plans)))
        return token

    def _take_plan(self, token, signature):
        """The previewed plan of this very request, if it is still fresh; else None."""
        found = self.__dict__.get("_plans", {}).pop(token, None)
        if found is None or found[0]["signature"] != signature:
            return None
        return found[0] if _plan_clock() - found[1] <= PLAN_TTL else None

    @staticmethod
    def _selection_text(plan, limit, applied):
        count, kept, losing, ignored = (
            sum(1 for t in plan["targets"] if t["changed"]),
            len(plan["kept"]),
            plan["losing"],
            plan["ignored"],
        )
        clipped = 0
        if plan["mode"] in PLANNED_MODES:
            clipped = sum(1 for t in plan["targets"] if t["no_limite"])
        if applied:
            if count == 0:
                text = "Nenhuma foto precisou mudar."
            else:
                text = "1 foto ajustada." if count == 1 else f"{_count_pt(count)} fotos ajustadas."
        elif count == 0:
            text = "Nenhuma foto vai mudar."
        else:
            text = "1 foto vai mudar." if count == 1 else f"{_count_pt(count)} fotos vão mudar."
        if plan["mode"] == "igualar":
            text += ReviewSession._even_short(plan, applied)
        elif clipped == 1:
            text += " 1 foto chegou ao limite do controle."
        elif clipped:
            text += f" {_count_pt(clipped)} fotos chegaram ao limite do controle."
        if kept == 1:
            text += " 1 foto com ajuste próprio " + (
                "ficou como estava." if applied else "fica como está."
            )
        elif kept:
            text += f" {_count_pt(kept)} fotos com ajuste próprio " + (
                "ficaram como estavam." if applied else "ficam como estão."
            )
        if losing == 1:
            text += " 1 aprovada " + ("voltou" if applied else "volta") + " a ficar sem aprovação."
        elif losing:
            text += (
                f" {_count_pt(losing)} aprovadas "
                + ("voltaram" if applied else "voltam")
                + " a ficar sem aprovação."
            )
        if plan["mode"] == "igualar":
            text += ReviewSession._even_text(plan)
        if ignored == 1:
            text += " 1 foto não pôde ser lida e ficou de fora."
        elif ignored:
            text += f" {_count_pt(ignored)} fotos não puderam ser lidas e ficaram de fora."
        return text + ReviewSession._moved_text(plan["moved"])

    def _selection_reach(self, plan, applied):
        changed = [t for t in plan["targets"] if t["changed"]]
        body = {
            "modo": plan["mode"],
            "selecionadas": plan["selected"],
            "alteradas" if applied else "vao_mudar": len(changed),
            "sem_mudanca": len(plan["targets"]) - len(changed),
            "excecoes_preservadas": len(plan["kept"]),
            "aprovadas_que_perdem": plan["losing"],
            "ignoradas": plan["ignored"],
            "mudaram_no_meio": plan["moved"],
            "alvo_ids": [t["row"]["id"] for t in changed],
            "excecao_ids": plan["kept"],
        }
        limit = 0
        if plan["mode"] == "adaptar":
            measures = {t["medida"] for t in plan["targets"]}
            limit = sum(1 for t in plan["targets"] if t["no_limite"])
            body["medida"] = (
                measures.pop() if len(measures) == 1 else ("mista" if measures else "centro")
            )
            body["no_limite"] = limit
        elif plan["mode"] in PLANNED_MODES:
            body["no_limite"] = sum(1 for t in plan["targets"] if t["no_limite"])
        if plan["mode"] == "igualar":
            body.update({k: plan[k] for k in EVEN_COUNTS})
        body["texto"] = self._selection_text(plan, limit, applied)
        return body

    def preview_selection_apply(
        self,
        source_ids,
        controls=None,
        *,
        mode="copiar",
        reference_source_id=None,
        include_exceptions=False,
    ):
        """Reach of applying the reference photo's adjustments to a selection; writes nothing.

        The answer carries `plano`: hand it to `apply_selection_controls` (same request) and
        the photos are not read a second time.
        """
        with self._tracked(mode if mode in ("adaptar", "igualar") else None) as work:
            with self._lock:
                prep = self._selection_prepare(
                    source_ids, controls, mode, reference_source_id, include_exceptions, sums=True
                )
            try:
                plan = self._selection_compute(prep, work)  # reads the photos: never under the lock
                work.stop_if()
            except opening.OpenCancelled:
                return dict(STOPPED_ACTION)
        with self._lock:
            body = self._selection_reach(self._selection_current(plan), False)
            return {**body, "plano": self._keep_plan(plan)}

    def apply_selection_controls(
        self,
        source_ids,
        controls=None,
        *,
        mode="copiar",
        reference_source_id=None,
        include_exceptions=False,
        plan_token=None,
        _all_plan=None,
        _work=None,
    ):
        """Copy or adapt (F21) the reference photo's adjustments to a selection: one undo step.

        Same rules as the group route: "Só esta foto" photos are preserved unless
        `include_exceptions`; only photos that really change get a revision and lose approval.
        The photos are read outside the lock; one that changed meanwhile, or that cannot be
        read right now, is left exactly as it is and counted. `plan_token` (the `plano` of a
        preview of this same request) reuses that calculation.

        Mode "somar" (F52) adds differences to each photo instead: no reference, "Só esta foto"
        included, and the plan is required, since adding twice is not the same as once.
        Mode "igualar" (F54) brings each burst to its own median and also requires the plan.
        """
        if plan_token is not None and not isinstance(plan_token, str):
            raise ReviewRefused(BAD_REQUEST_TEXT)
        long = not _all_plan and mode in ("adaptar", "igualar")
        slot = nullcontext(_work) if _work else self._tracked(mode if long else None)
        with slot as work:  # taken before the plan is spent
            with self._lock:
                prep = (
                    _all_plan["request"]
                    if _all_plan
                    else self._selection_prepare(
                        source_ids,
                        controls,
                        mode,
                        reference_source_id,
                        include_exceptions,
                        sums=True,
                    )
                )
                planned = prep["mode"] in PLANNED_MODES
                verb = prep["mode"]
                if planned and plan_token is None:
                    raise ReviewRefused(f"Confira o alcance antes de {verb}.")
                saved = self.__dict__.get("_plans", {}).get(plan_token)
                plan = _all_plan or (
                    None if plan_token is None else self._take_plan(plan_token, prep["signature"])
                )
                if planned and plan is None:
                    raise ReviewRefused(
                        f"Esse alcance não vale mais. Confira de novo antes de {verb}."
                    )
            try:
                return self._selection_write(prep, plan, _all_plan, work)
            except opening.OpenCancelled:
                return dict(STOPPED_ACTION)
            except sqlite3.Error:  # F33: nothing was written: trying again uses the same plan
                if planned:
                    with self._lock:
                        self.__dict__["_plans"][plan_token] = saved
                raise

    def _selection_write(self, prep, plan, _all_plan, work):
        """The calculation, when not previewed, and the writing of `apply_selection_controls`."""
        if plan is None:
            plan = self._selection_compute(prep, work)
        if not _all_plan:
            plan = self._selection_alerts(plan)
        with self._lock:
            work.commit()  # F47
            sess = self._session_row()
            if _all_plan and plan["all_fingerprint"] != self._all_fingerprint():
                raise RevisionConflict
            plan = self._selection_current(plan)
            changed = [t for t in plan["targets"] if t["changed"]]
            adapting = plan["mode"] == "adaptar"
            # F76: read before writing, since the reference may be one of the targets
            ref = prep.get("ref_row")
            from_program = "model" in plan or (
                ref is not None and learnstore.from_program(self._conn, ref["id"])
            )
            if changed:
                snapshot = self._capture_snapshot()
                now = _now_iso()
                with self._conn:
                    self._push_undo(
                        "selection_adapt" if adapting else "selection_controls", snapshot
                    )
                    for t in changed:
                        sid, ev = t["row"]["id"], t["alerts"]
                        if "model" in plan and t["model_base"] is None:
                            t = {
                                **t,
                                "model_base": self._insert_revision(
                                    sid, tone.neutral(), "modelo_base"
                                ),
                            }
                        author = ADAPT_AUTHOR if adapting else SELECTION_AUTHOR
                        if plan["mode"] == "igualar":
                            author = even.EVEN_AUTHOR
                        elif from_program:
                            author = learnstore.MODEL  # never learned as her own choice
                        rev_id = self._insert_revision(sid, t["merged"], author)
                        self._conn.execute(
                            "UPDATE sources SET current_revision_id = ?, alerts_json = ?, "
                            "detector_status = ? WHERE id = ?",
                            (
                                rev_id,
                                json.dumps(ev["alerts"], ensure_ascii=False),
                                ev["detector_status"],
                                sid,
                            ),
                        )
                        self._conn.execute(DROP_APPROVAL, (sid,))
                        self._drop_model_mark(t["row"], t["merged"])
                        if "model" in plan:
                            model = plan["model"]
                            self._conn.execute(
                                "INSERT OR REPLACE INTO preset_applications "
                                "(source_id, session_id, preset_id, preset_revision, intensity, "
                                "base_revision_id, result_revision_id, updated_at) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                (
                                    sid,
                                    self.session_id,
                                    model["id"],
                                    model["revisao"],
                                    plan["strength"],
                                    t["model_base"],
                                    rev_id,
                                    now,
                                ),
                            )
                        if adapting:
                            self._conn.execute(
                                "INSERT OR REPLACE INTO auto_adjustments (source_id, session_id, "
                                "revision_id, medida, no_limite, exposicao, updated_at) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                                (
                                    sid,
                                    self.session_id,
                                    rev_id,
                                    t["medida"],
                                    1 if t["no_limite"] else 0,
                                    t["merged"]["exposure_ev"],
                                    now,
                                ),
                            )
                    for gid in dict.fromkeys(
                        t["row"]["group_id"] for t in changed if t["row"]["group_id"]
                    ):
                        self._refresh_group_sample(gid, int(sess["sample_seed"]))
                    if _all_plan:
                        for approval in plan["left_out"]:
                            self._conn.execute(
                                "INSERT OR REPLACE INTO approvals "
                                "(source_id, session_id, status, recipe_revision_id, updated_at) "
                                "VALUES (?, ?, ?, ?, ?)",
                                tuple(
                                    approval[k]
                                    for k in (
                                        "source_id",
                                        "session_id",
                                        "status",
                                        "recipe_revision_id",
                                        "updated_at",
                                    )
                                ),
                            )
            return {**self._selection_reach(plan, True), "state": self.get_state()}

    # F36-BEGIN: frozen whole-session plans, independent of pages and filters
    def _all_fingerprint(self):
        tables = ("sources", "approvals", "preset_applications")
        state = [
            [
                tuple(r)
                for r in self._conn.execute(
                    f"SELECT * FROM {table} WHERE session_id = ? ORDER BY 1", (self.session_id,)
                )
            ]
            for table in tables
        ]
        state.append(
            [tuple(r) for r in self._conn.execute("SELECT id, revision FROM presets ORDER BY id")]
        )
        return repr(state)

    def preview_all_apply(
        self,
        controls=None,
        *,
        mode="copiar",
        reference_source_id=None,
        include_exceptions=False,
        include_left_out=False,
        preset_id=None,
        intensity=1.0,
    ):
        options = {
            "mode": mode,
            "reference_source_id": reference_source_id,
            "include_exceptions": include_exceptions,
            "include_left_out": include_left_out,
            "preset_id": preset_id,
            "intensity": intensity,
        }
        with self._tracked("todas") as work:  # F50
            try:
                return self._preview_all(work, controls, **options)
            except opening.OpenCancelled:
                return dict(STOPPED_ACTION)

    def _preview_all(
        self,
        work,
        controls,
        *,
        mode,
        reference_source_id,
        include_exceptions,
        include_left_out,
        preset_id,
        intensity,
    ):
        if type(include_left_out) is not bool:
            raise ReviewRefused(BAD_REQUEST_TEXT)
        allowed = set(alerts.LIGHT_KEYS) - {"wb"} | {"denoise", "sharpen", "detail"}
        if preset_id is None and (
            type(controls) is not dict or not controls or set(controls) - allowed
        ):
            raise ReviewRefused("Marque ao menos um ajuste permitido.")
        with self._lock:
            fingerprint = self._all_fingerprint()
            rows = self._conn.execute(
                "SELECT s.*, a.status AS approval_status FROM sources s "
                "LEFT JOIN approvals a ON a.source_id = s.id WHERE s.session_id = ? "
                "ORDER BY s.position, s.id",
                (self.session_id,),
            ).fetchall()
            failures = [
                r
                for r in rows
                if not r["readable"]
                or alerts.ALERT_READ_FAILURE in json.loads(r["alerts_json"] or "[]")
            ]
            outside = [
                r
                for r in rows
                if r not in failures and r["approval_status"] == LEFT_OUT and not include_left_out
            ]
            ids = [r["id"] for r in rows if r not in outside and r not in failures]
            # The reference may be the only eligible photo; empty plans still have a preview.
            prep_ids = ids or [reference_source_id]
            prep = self._selection_prepare(
                prep_ids, controls, mode, reference_source_id, include_exceptions
            )
            prep = {
                **prep,
                "rows": [r for r in prep["rows"] if r["id"] in ids],
                "kept": [sid for sid in prep["kept"] if sid in ids],
                "ignored": len(failures),
            }
            model_plan = None
            if preset_id is not None:
                model_plan = self._preset_plan(
                    preset_id,
                    intensity,
                    "selecao" if prep["rows"] else "ensaio",
                    None,
                    None,
                    [r["id"] for r in prep["rows"]],
                )
        if model_plan is None:
            plan = self._selection_compute(prep, work)
        else:
            kept = prep["kept"]
            targets = [
                {
                    "row": t["row"],
                    "merged": t["new"],
                    "changed": t["changed"],
                    "medida": None,
                    "no_limite": False,
                    "alerts": None,
                    "model_base": t["base_id"],
                }
                for t in model_plan["targets"]
                if t["row"]["id"] in ids and t["row"]["id"] not in kept
            ]
            plan = {
                "sess": prep["sess"],
                "mode": "copiar",
                "selected": len(rows),
                "kept": kept,
                "signature": prep["signature"],
                "targets": targets,
                "ignored": prep["ignored"],
                "model": model_plan["model"],
                "strength": model_plan["strength"],
            }
        if model_plan is None:
            for target in plan["targets"]:
                existing = tone.normalize_controls(self._existing_controls(target["row"]))
                for key in existing:
                    if key not in controls:
                        target["merged"][key] = existing[key]
                target["changed"] = target["merged"] != existing
        plan = self._selection_alerts(plan, work)
        with self._lock:
            work.stop_if()
            if fingerprint != self._all_fingerprint():
                raise RevisionConflict
            plan = self._selection_current(plan)
            plan.update(
                all_fingerprint=fingerprint,
                selected=len(rows),
                outside=len(outside),
                request=prep,
                left_out=[
                    dict(r)
                    for r in self._conn.execute(
                        "SELECT * FROM approvals WHERE session_id = ? AND status = ?",
                        (self.session_id, LEFT_OUT),
                    )
                ],
            )
            body = self._selection_reach(plan, False)
            examples = []
            groups = set()
            for t in plan["targets"]:
                group = t["row"]["group_id"]
                if examples and group in groups:
                    continue
                groups.add(group)
                examples.append({"source_id": t["row"]["id"], "controles": t["merged"]})
                if len(examples) == 2:
                    break
            return {
                **body,
                "fora": len(outside),
                "exemplos": examples,
                "plano": self._keep_plan(plan),
            }

    def apply_all_controls(self, plan_token):
        if not isinstance(plan_token, str):
            raise ReviewRefused(BAD_REQUEST_TEXT)
        with self._tracked("todas") as work:  # F50: taken before the plan is spent
            try:
                return self._apply_all(plan_token, work)
            except opening.OpenCancelled:
                return dict(STOPPED_ACTION)

    def _apply_all(self, plan_token, work):
        with self._lock:
            found = self.__dict__.get("_plans", {}).get(plan_token)
            if not found or "all_fingerprint" not in found[0]:
                raise RevisionConflict
            plan = self._take_plan(plan_token, found[0]["signature"])
            if plan is None or plan["all_fingerprint"] != self._all_fingerprint():
                raise RevisionConflict
        plan = self._selection_alerts(plan, work)
        with self._lock:
            if plan["all_fingerprint"] != self._all_fingerprint():
                raise RevisionConflict
        # Reuse the established writer with this exact plan, never recalculate a stale preview.
        prep = plan["request"]
        try:
            return self.apply_selection_controls(
                [r["id"] for r in prep["rows"]],
                prep["controls"],
                mode=prep["mode"],
                reference_source_id=prep["ref_row"]["id"],
                include_exceptions=prep["include"],
                _all_plan=plan,
                _work=work,
            )
        except sqlite3.Error:  # F33: nothing was written: "Tentar novamente" uses the same plan
            with self._lock:
                self.__dict__["_plans"][plan_token] = found
            raise

    # F36-END

    # ------------------------------------------------------------------ read failures again

    def _failed_rows(self, source_id=None):
        """Photos that count as a read failure, in file order (one photo when an id is given)."""
        rows = self._conn.execute(
            "SELECT s.*, r.controls_json FROM sources s "
            "LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id "
            "WHERE s.session_id = ? AND (s.readable = 0 OR s.alerts_json LIKE ?) "
            "ORDER BY s.rel_path ASC",
            (self.session_id, f"%{alerts.ALERT_READ_FAILURE}%"),
        ).fetchall()
        return [r for r in rows if source_id is None or r["id"] == source_id]

    def _place_adopted(self, item, source_id):
        """(group id, position) for a photo taken in late: the nearest shot of the same camera."""
        clock = self.camera_clock()  # RELOGIO
        moment = _capture_epoch(_corrected(item["capture"], item["camera"], clock))
        best = None
        for other in self._conn.execute(
            "SELECT group_id, camera, capture FROM sources "
            "WHERE session_id = ? AND readable = 1 AND group_id IS NOT NULL",
            (self.session_id,),
        ):
            when = _capture_epoch(_corrected(other["capture"], other["camera"], clock))
            gap = math.inf if moment is None or when is None else abs(moment - when)
            rank = (other["camera"] != item["camera"], gap)
            if best is None or rank < best[0]:
                best = (rank, other["group_id"])
        if best is None:  # no photo of the session could be read until now
            group_id = "g_" + secrets.token_hex(5)
            position = self._conn.execute(
                "SELECT COALESCE(MAX(position), -1) + 1 FROM groups WHERE session_id = ?",
                (self.session_id,),
            ).fetchone()[0]
            self._conn.execute(
                "INSERT INTO groups (id, session_id, position, camera_label, "
                "reference_source_id) VALUES (?, ?, ?, ?, ?)",
                (
                    group_id,
                    self.session_id,
                    position,
                    _camera_label_for([item["camera"]]),
                    source_id,
                ),
            )
            return group_id, 0
        position = self._conn.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 FROM sources "
            "WHERE session_id = ? AND group_id = ?",
            (self.session_id, best[1]),
        ).fetchone()[0]
        return best[1], position

    def _adopt_repaired(self, sess, row):
        """Take in a file that did not open when the session was created and opens now.

        It gets what every photo got then: its place in a group, the automatic edit and its
        alerts. The file is read outside the lock. True when the photo became readable.
        """
        rel = Path(row["rel_path"])
        path = Path(sess["source_dir"]) / rel
        try:
            from .selection import validate_members

            validate_members(Path(sess["source_dir"]), [row["rel_path"]])
            if rel.is_absolute() or ".." in rel.parts or inventory.linked(path):
                return False
            item = inventory.inspect(path, row["rel_path"], self.session_id)
            if row["sha256"] and item["sha256"] != row["sha256"]:
                return False
            if item["reference"]:  # a finished copy kept beside the originals: never edited
                return False
            with features.face_views() as views:  # FACES
                thumb = features.linear_thumbnail(path, item["kind"])
            faces = None
            if views and self._can_find_faces():
                faces = alerts.find_faces(views[0], self._detector)
            measured = features.measure(path, item["kind"], thumb=thumb)
            proposal = _automatic_proposals({row["id"]: (thumb, measured)}, (), self._detector)
            controls = tone.normalize_controls(proposal[row["id"]]["controls"])
            found = {"alerts": [], "detector_status": "not_evaluated"}
        except Exception:  # noqa: BLE001 - it still does not open: it stays a read failure
            return False
        with self._lock, self._conn:
            now = self._conn.execute(
                "SELECT readable FROM sources WHERE session_id = ? AND id = ?",
                (self.session_id, row["id"]),
            ).fetchone()
            if now is None or now["readable"]:
                return False
            group_id, position = self._place_adopted(item, row["id"])
            if faces is not None:  # FACES
                self._save_faces(row["id"], item["sha256"], faces)
            rev_id = self._insert_revision(row["id"], controls, AUTOMATIC_AUTHOR)
            self._conn.execute(
                "UPDATE sources SET sha256 = ?, kind = ?, camera = ?, capture = ?, iso = ?, "
                "readable = 1, error_reason = NULL, group_id = ?, position = ?, "
                "is_exception = 0, exception_reason = NULL, alerts_json = ?, "
                "detector_status = ?, current_revision_id = ? WHERE id = ?",
                (
                    item["sha256"],
                    item["kind"],
                    item["camera"] or "",
                    item["capture"] or "",
                    measured.get("iso"),
                    group_id,
                    position,
                    json.dumps(found["alerts"], ensure_ascii=False),
                    found["detector_status"],
                    rev_id,
                    row["id"],
                ),
            )
            self._refresh_group_sample(group_id, int(sess["sample_seed"]))
        return True

    # F32-BEGIN
    def _source_unchanged(self, sess, row):
        from .archive import _file_digest
        from .selection import validate_members

        try:
            root = Path(sess["source_dir"])
            validate_members(root, [row["rel_path"]])
            return _file_digest(root / row["rel_path"]) == row["sha256"]
        except (OSError, ValueError):
            return False

    def verify_sources(self, *, progress=None, cancel=None):
        """Mark as read failure the photos whose content changed.

        F33: the files are read outside the lock; one already checked whose size and date did
        not change is not read again (read failures always are). `cancel` stops between photos.
        """
        report = opening.reporter(progress)
        with self._lock:
            sess = self._session_row()
            rows = self._conn.execute(
                "SELECT id, rel_path, sha256, alerts_json, check_size, check_mtime_ns "
                "FROM sources WHERE session_id = ? AND readable = 1 ORDER BY position, rel_path",
                (self.session_id,),
            ).fetchall()
        if not Path(sess["source_dir"]).is_dir():
            return
        total = len(rows)
        report("conferindo", 0, total, None)
        stamps, failed = [], []
        try:
            for done, row in enumerate(rows, 1):
                opening.stop_if(cancel)
                before = self._source_stamp(sess, row)
                marked = alerts.ALERT_READ_FAILURE in json.loads(row["alerts_json"])
                if marked or before is None or before != (row["check_size"], row["check_mtime_ns"]):
                    if not self._source_unchanged(sess, row):
                        failed.append(row["id"])
                    elif before is not None and self._source_stamp(sess, row) == before:
                        stamps.append((*before, self.session_id, row["id"]))
                report("conferindo", done, total, PurePosixPath(row["rel_path"]).name)
        finally:
            self._record_checks(stamps, failed)

    def _source_stamp(self, sess, row):
        """(size, mtime_ns) of the photo, or None when it cannot be looked at safely."""
        from .selection import validate_members

        try:
            root = Path(sess["source_dir"])
            validate_members(root, [row["rel_path"]])
            found = os.stat(root / row["rel_path"])
        except (OSError, ValueError):
            return None
        return found.st_size, found.st_mtime_ns

    def _record_checks(self, stamps, failed):
        """Two tries; then the failures are kept in memory so the screen still shows them."""
        if not stamps and not failed:
            return
        for _ in range(2):
            try:
                self._write_checks(stamps, failed)
                return
            except sqlite3.Error as exc:
                applog.log_event("conferencia_nao_gravada", erro=type(exc).__name__)
        with self._lock:
            self._unmarked.update(failed)
            self._kept_state = None

    def _flush_unmarked(self):
        """Try again, without waiting, to write the marks kept in memory."""
        with self._lock:
            if not self._unmarked or self._conn.in_transaction:
                return
            wait = self._conn.execute("PRAGMA busy_timeout").fetchone()[0]
            self._conn.execute("PRAGMA busy_timeout = 0")
            try:
                self._write_checks([], list(self._unmarked))
                self._unmarked.clear()
            except sqlite3.Error:
                pass  # still shown from memory
            finally:
                self._conn.execute(f"PRAGMA busy_timeout = {int(wait)}")

    def _row_alerts_now(self, source_id, found):
        if source_id not in self._unmarked or alerts.ALERT_READ_FAILURE in found:
            return found
        return [*found, alerts.ALERT_READ_FAILURE]

    def _write_checks(self, stamps, failed):
        with self._lock, self._conn:
            self._conn.executemany(
                "UPDATE sources SET check_size = ?, check_mtime_ns = ? "
                "WHERE session_id = ? AND id = ?",
                stamps,
            )
            for source_id in failed:
                row = self._conn.execute(
                    "SELECT alerts_json FROM sources WHERE id = ?", (source_id,)
                ).fetchone()
                if row is None:  # gone meanwhile: the other marks are still written
                    continue
                names = list(
                    dict.fromkeys(json.loads(row["alerts_json"]) + [alerts.ALERT_READ_FAILURE])
                )
                self._conn.execute(
                    "UPDATE sources SET alerts_json = ?, check_size = NULL, "
                    "check_mtime_ns = NULL WHERE id = ?",
                    (json.dumps(names), source_id),
                )

    # F32-END

    def _reread(self, sess, row):
        """Evaluate again a readable photo marked as a read failure; no new revision."""
        if not self._source_unchanged(sess, row):
            return False
        found = self._evaluate_photo_alerts(
            sess["source_dir"], row["rel_path"], row["kind"], self._existing_controls(row)
        )
        if alerts.ALERT_READ_FAILURE in found["alerts"]:
            return False
        # same revision, same edit: the session alert that spoke of it is not measured again
        names = alerts.carry_session_alerts(json.loads(row["alerts_json"]), found["alerts"])
        with self._lock, self._conn:
            done = self._conn.execute(
                "UPDATE sources SET alerts_json = ?, detector_status = ? WHERE session_id = ? "
                "AND id = ? AND readable = 1 AND current_revision_id IS ?",
                (
                    json.dumps(names, ensure_ascii=False),
                    found["detector_status"],
                    self.session_id,
                    row["id"],
                    row["current_revision_id"],
                ),
            ).rowcount
            if done and row["group_id"]:
                self._refresh_group_sample(row["group_id"], int(sess["sample_seed"]))
        return bool(done)

    def _retry_read(self, source_id=None, limit=None, cancel=None):
        """(read again, still failing) over the read failures; files are read outside the lock."""
        with self._lock:
            self._flush_unmarked()
            sess = self._session_row()
            rows = self._failed_rows(source_id)
        read = 0
        for row in rows if limit is None else rows[:limit]:
            opening.stop_if(cancel)  # F33
            done = self._reread(sess, row) if row["readable"] else self._adopt_repaired(sess, row)
            read += 1 if done else 0
        return read, len(rows) - read

    def _retry_on_open(self, cancel=None):
        """Opening the session: quietly read again a few failures, if the folder is there."""
        if self.source_status()["disponivel"]:
            self._retry_read(limit=RETRY_ON_OPEN_MAX, cancel=cancel)

    @staticmethod
    def _retry_text(read, still):
        parts = []
        if read:
            parts.append(
                "1 foto voltou a ser lida."
                if read == 1
                else f"{_count_pt(read)} fotos voltaram a ser lidas."
            )
        if still == 1:
            parts.append("1 foto continua sem leitura: confira se o arquivo abre no computador.")
        elif still:
            parts.append(
                f"{_count_pt(still)} fotos continuam sem leitura: "
                "confira se os arquivos abrem no computador."
            )
        return " ".join(parts) or "Nenhuma foto está com falha de leitura."

    def retry_read(self, source_id=None):
        """ "Tentar ler de novo": one photo, or every read failure of the session.

        A photo whose file opens again has its alerts recomputed on the revision it already
        has (no new revision, no undo step); a file that never opened is taken into the
        session with the automatic edit.
        """
        if source_id is not None and (not isinstance(source_id, str) or not source_id):
            raise ReviewRefused(BAD_REQUEST_TEXT)
        with self._lock:
            self._session_row()
            if source_id is not None:
                row = self._photo_row(source_id)
                if row["readable"] and alerts.ALERT_READ_FAILURE not in self._row_alerts(row):
                    raise ReviewRefused(NOT_FAILING_TEXT)
            self._require_origin()
        read, still = self._retry_read(source_id)
        return {
            "lidas": read,
            "continuam": still,
            "texto": self._retry_text(read, still),
            "state": self.get_state(),
        }

    # ------------------------------------------------------------ F11: stacks of look-alikes
    # Stacks only group and suggest: they never touch approvals, controls, groups or exports.
    # A stack keeps the `group_id` it was built with; merging or splitting groups does not
    # rebuild stacks (they stay listed as they were until the next build).

    def stack_inputs(self):
        """Readable photos ordered by camera and capture time, for the stacking computation."""
        with self._lock:
            sess = self._session_row()
            rows = self._conn.execute(
                "SELECT id, group_id, camera, capture, rel_path, kind, sha256 FROM sources "
                "WHERE session_id = ? AND readable = 1",
                (self.session_id,),
            ).fetchall()
        items = [
            {
                "id": r["id"],
                "group_id": r["group_id"],
                "camera": r["camera"],
                "capture_epoch": _capture_epoch(r["capture"]),
                "rel_path": r["rel_path"],
                "kind": r["kind"],
                "sha256": r["sha256"],  # SESSAO-RAPIDA: finds the thumbnail kept in memory
            }
            for r in rows
        ]
        items.sort(
            key=lambda i: (
                i["camera"] or "",
                i["capture_epoch"] is None,
                i["capture_epoch"] or 0.0,
                i["rel_path"],
            )
        )
        return {"source_dir": Path(sess["source_dir"]), "rows": items}

    @staticmethod
    def _stack_text(count, photos):
        if count == 0:
            return "Nenhuma foto parecida neste ensaio."
        noun, found = ("grupo", "encontrado") if count == 1 else ("grupos", "encontrados")
        return f"{count} {noun} de fotos parecidas {found} ({photos} fotos)."

    def stack_outdated(self):
        """True while no search of this measure (STACK_MEASURE) was ever stored, or faces were
        found after the stored one (FACES)."""
        stored = self._stack_stored()
        return stored.get("medida") != STACK_MEASURE or bool(stored.get("rostos_novos"))

    def _stack_stored(self):
        with self._lock:
            row = self._conn.execute(
                "SELECT criteria_json FROM stack_state WHERE session_id = ?", (self.session_id,)
            ).fetchone()
        return {} if row is None else json.loads(row[0])

    def _mark_stacks_stale(self):
        """Kept in the database: closed before measuring again, the next opening does it."""
        stored = self._stack_stored()
        if stored and not stored.get("rostos_novos"):
            self._conn.execute(
                "UPDATE stack_state SET criteria_json = ? WHERE session_id = ?",
                (json.dumps({**stored, "rostos_novos": True}, sort_keys=True), self.session_id),
            )

    def chosen_by_her(self):
        """Ids whose place in a stack holds a decision of hers (a pick, or "manter todas")."""
        with self._lock:
            out = set()
            for members, keep_all, hers in self._stack_choices():
                out |= members if keep_all else hers
            return out

    def _stack_choices(self):
        """[(members, keep_all, hers)] of the stored stacks. "hers" is what she picked herself:
        chosen = 2, a choice other than the suggestion, or (stored by the older programme, which
        wrote 1 for everything) a stack she clicked, as told by the undo history.
        """
        clicked = set()
        if (self._stack_stored().get("medida") or 0) < STACK_MEASURE_CONFIRMS:
            clicked = {
                json.loads(r[0]).get("stack_id")
                for r in self._conn.execute(
                    "SELECT snapshot_json FROM undo_entries "
                    "WHERE session_id = ? AND action_type = 'stack'",
                    (self.session_id,),
                )
            }
        old = {}
        for row in self._conn.execute(
            "SELECT m.stack_id, m.source_id, m.chosen, m.suggested, k.keep_all "
            "FROM stack_members m JOIN stacks k ON k.id = m.stack_id "
            "WHERE m.session_id = ?",
            (self.session_id,),
        ):
            members, _, hers = old.setdefault(row["stack_id"], (set(), row["keep_all"], set()))
            members.add(row["source_id"])
            if row["chosen"] and (
                row["chosen"] != 1 or not row["suggested"] or row["stack_id"] in clicked
            ):
                hers.add(row["source_id"])
        return list(old.values())

    @contextmanager
    def _no_waiting(self, wait):
        """With `wait` False, a database locked elsewhere fails at once instead of waiting."""
        if wait:
            yield
            return
        before = self._conn.execute("PRAGMA busy_timeout").fetchone()[0]
        self._conn.execute("PRAGMA busy_timeout = 0")
        try:
            yield
        finally:
            self._conn.execute(f"PRAGMA busy_timeout = {int(before)}")

    def replace_stacks(self, result, criteria, *, wait=True):
        """Replace every stack in one transaction; what she chose follows the photos."""
        clean = clean_stack_criteria(criteria)
        with self._lock, self._no_waiting(wait), self._conn:
            self._session_row()
            known = {
                r[0]
                for r in self._conn.execute(
                    "SELECT id FROM sources WHERE session_id = ?", (self.session_id,)
                )
            }
            old = self._stack_choices()
            planned, seen = [], set()
            for item in result:
                members = item["members"]
                ids = [m["id"] for m in members]
                if len(ids) < 2 or len(set(ids)) != len(ids) or not set(ids) <= known:
                    raise ValueError("Resultado de fotos parecidas inválido")
                if seen & set(ids):
                    raise ValueError("Resultado de fotos parecidas inválido")
                seen |= set(ids)
                planned.append(item)
            self._conn.execute("DELETE FROM stacks WHERE session_id = ?", (self.session_id,))
            self._conn.execute("DELETE FROM stack_members WHERE session_id = ?", (self.session_id,))
            for position, item in enumerate(planned):
                ids = [m["id"] for m in item["members"]]
                stack_id = stack_id_for(self.session_id, ids)
                suggested = next((m["id"] for m in item["members"] if m.get("sugerida")), None)
                keep_all = int(any(keep and members & set(ids) for members, keep, _ in old))
                hers = {i for _, _, picked in old for i in picked} & set(ids)
                chosen = dict.fromkeys(hers, STACK_CONFIRMED) or {suggested: 1}
                self._conn.execute(
                    "INSERT INTO stacks (id, session_id, group_id, position, keep_all) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (stack_id, self.session_id, item.get("group_id"), position, keep_all),
                )
                for order, m in enumerate(item["members"]):
                    exposure = (
                        m.get("exposicao") if m.get("exposicao") in STACK_EXPOSURES else "boa"
                    )
                    eyes = m.get("olhos") if m.get("olhos") in STACK_EYES else STACK_EYES[-1]
                    self._conn.execute(
                        "INSERT INTO stack_members (stack_id, source_id, session_id, position, "
                        "sharpness, exposure, eyes, suggested, chosen, reason) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            stack_id,
                            m["id"],
                            self.session_id,
                            order,
                            float(min(max(m.get("nitidez", 0), 0), 100)),
                            exposure,
                            eyes,
                            int(m["id"] == suggested),
                            chosen.get(m["id"], 0),
                            str(m.get("motivo") or "")[:200],
                        ),
                    )
            self._conn.execute(
                "INSERT INTO stack_state (session_id, criteria_json, built_at) VALUES (?, ?, ?) "
                "ON CONFLICT(session_id) DO UPDATE SET criteria_json = excluded.criteria_json, "
                "built_at = excluded.built_at",
                (
                    self.session_id,
                    json.dumps({**clean, "medida": STACK_MEASURE}, sort_keys=True),
                    _now_iso(),
                ),
            )

    def get_stacks(self):
        """Stacks, criteria and the plain-language text; progress is added by the manager."""
        with self._lock:
            self._session_row()
            state = self._conn.execute(
                "SELECT criteria_json FROM stack_state WHERE session_id = ?", (self.session_id,)
            ).fetchone()
            criteria = (
                clean_stack_criteria(json.loads(state["criteria_json"]))
                if state
                else dict(DEFAULT_STACK_CRITERIA)
            )
            piles = self._conn.execute(
                "SELECT id, group_id, keep_all FROM stacks WHERE session_id = ? "
                "ORDER BY position ASC",
                (self.session_id,),
            ).fetchall()
            members = {}
            for r in self._conn.execute(
                "SELECT stack_id, source_id, sharpness, exposure, eyes, suggested, chosen, reason "
                "FROM stack_members WHERE session_id = ? ORDER BY stack_id, position ASC",
                (self.session_id,),
            ):
                members.setdefault(r["stack_id"], []).append(r)
        out, photos = [], 0
        for pile in piles:
            keep = bool(pile["keep_all"])
            rows = members.get(pile["id"], [])
            photos += len(rows)
            out.append(
                {
                    "id": pile["id"],
                    "group_id": pile["group_id"],
                    "manter_todas": keep,
                    "fotos": [
                        {
                            "id": r["source_id"],
                            "nitidez": int(r["sharpness"]),
                            "exposicao": r["exposure"],
                            "olhos": r["eyes"],
                            "sugerida": bool(r["suggested"]),
                            "escolhida": bool(r["chosen"]) and not keep,
                            "confirmada": r["chosen"] == STACK_CONFIRMED and not keep,
                            "motivo": r["reason"],
                        }
                        for r in rows
                    ],
                }
            )
        return {
            "construida": state is not None,
            "criterios": {**criteria, "olhos_disponivel": False},
            "texto": self._stack_text(len(out), photos),
            "pilhas": out,
        }

    def _stack_snapshot(self, stack_id):
        """One stack's keep-all flag and chosen photo only; never the whole review state."""
        row = self._conn.execute(
            "SELECT keep_all FROM stacks WHERE session_id = ? AND id = ?",
            (self.session_id, stack_id),
        ).fetchone()
        if row is None:
            raise StackNotFound(STACK_NOT_FOUND_TEXT)
        chosen = dict(
            self._conn.execute(
                "SELECT source_id, chosen FROM stack_members WHERE stack_id = ? AND chosen != 0",
                (stack_id,),
            ).fetchall()
        )
        return {
            "scope": "stack",
            "stack_id": stack_id,
            "keep_all": int(row["keep_all"]),
            "chosen": list(chosen),
            "confirmed": [i for i, value in chosen.items() if value == STACK_CONFIRMED],
        }

    def _restore_stack(self, snapshot):
        stack_id = snapshot["stack_id"]
        exists = self._conn.execute(
            "SELECT 1 FROM stacks WHERE session_id = ? AND id = ?", (self.session_id, stack_id)
        ).fetchone()
        if exists is None:  # a later rebuild removed this stack: nothing left to restore
            return
        self._conn.execute(
            "UPDATE stacks SET keep_all = ? WHERE id = ?", (snapshot["keep_all"], stack_id)
        )
        self._conn.execute("UPDATE stack_members SET chosen = 0 WHERE stack_id = ?", (stack_id,))
        for source_id in snapshot["chosen"]:
            value = STACK_CONFIRMED if source_id in snapshot.get("confirmed", ()) else 1
            self._conn.execute(
                "UPDATE stack_members SET chosen = ? WHERE stack_id = ? AND source_id = ?",
                (value, stack_id, source_id),
            )

    def choose_in_stack(self, stack_id, source_id):
        if not isinstance(stack_id, str) or not stack_id:
            raise StackNotFound(STACK_NOT_FOUND_TEXT)
        if not isinstance(source_id, str) or not source_id:
            raise ValueError(STACK_FOREIGN_TEXT)
        with self._lock:
            snapshot = self._stack_snapshot(stack_id)
            member = self._conn.execute(
                "SELECT 1 FROM stack_members WHERE stack_id = ? AND source_id = ?",
                (stack_id, source_id),
            ).fetchone()
            if member is None:
                raise ValueError(STACK_FOREIGN_TEXT)
            already = snapshot["chosen"] == snapshot["confirmed"] == [source_id]
            if not already or snapshot["keep_all"]:
                with self._conn:
                    self._push_undo("stack", snapshot)
                    self._conn.execute(
                        "UPDATE stack_members SET chosen = ? * (source_id = ?) WHERE stack_id = ?",
                        (STACK_CONFIRMED, source_id, stack_id),
                    )
                    self._conn.execute("UPDATE stacks SET keep_all = 0 WHERE id = ?", (stack_id,))
            return self.get_stacks()

    def set_stack_keep_all(self, stack_id, manter):
        if not isinstance(stack_id, str) or not stack_id:
            raise StackNotFound(STACK_NOT_FOUND_TEXT)
        if not isinstance(manter, bool):
            raise ValueError("Informe se quer manter todas as fotos do grupo.")  # noqa: TRY004
        with self._lock:
            snapshot = self._stack_snapshot(stack_id)
            if bool(snapshot["keep_all"]) != manter:
                with self._conn:
                    self._push_undo("stack", snapshot)
                    self._conn.execute(
                        "UPDATE stacks SET keep_all = ? WHERE id = ?", (int(manter), stack_id)
                    )
            return self.get_stacks()

    def merge_groups(self, first_group_id, second_group_id):
        if first_group_id == second_group_id:
            raise ValueError("Escolha dois grupos diferentes para unir")
        with self._lock:
            sess = self._session_row()
            g1 = self._conn.execute(
                "SELECT * FROM groups WHERE session_id = ? AND id = ?",
                (self.session_id, first_group_id),
            ).fetchone()
            g2 = self._conn.execute(
                "SELECT * FROM groups WHERE session_id = ? AND id = ?",
                (self.session_id, second_group_id),
            ).fetchone()
            if g1 is None or g2 is None:
                raise ValueError("Grupos não encontrados")
            m1 = self._conn.execute(
                "SELECT id, camera FROM sources "
                "WHERE session_id = ? AND group_id = ? ORDER BY position ASC",
                (self.session_id, first_group_id),
            ).fetchall()
            m2 = self._conn.execute(
                "SELECT id, camera FROM sources "
                "WHERE session_id = ? AND group_id = ? ORDER BY position ASC",
                (self.session_id, second_group_id),
            ).fetchall()
            combined = [*m1, *m2]
            new_label = _camera_label_for([r["camera"] for r in combined])
            snapshot = self._capture_snapshot()
            with self._conn:
                self._push_undo("merge_groups", snapshot)
                for idx, row in enumerate(combined):
                    self._conn.execute(
                        "UPDATE sources SET group_id = ?, position = ? WHERE id = ?",
                        (first_group_id, idx, row["id"]),
                    )
                self._conn.execute(
                    "UPDATE groups SET camera_label = ? WHERE id = ?",
                    (new_label, first_group_id),
                )
                self._conn.execute("DELETE FROM groups WHERE id = ?", (second_group_id,))
                remaining = self._conn.execute(
                    "SELECT id FROM groups WHERE session_id = ? ORDER BY position ASC",
                    (self.session_id,),
                ).fetchall()
                for pos, grp in enumerate(remaining):
                    self._conn.execute(
                        "UPDATE groups SET position = ? WHERE id = ?", (pos, grp["id"])
                    )
                self._refresh_group_sample(first_group_id, int(sess["sample_seed"]))
            return self.get_state()

    def split_group(self, group_id, at_source_id):
        with self._lock:
            sess = self._session_row()
            grp = self._conn.execute(
                "SELECT * FROM groups WHERE session_id = ? AND id = ?",
                (self.session_id, group_id),
            ).fetchone()
            if grp is None:
                raise ValueError("Grupo não encontrado")
            members = self._conn.execute(
                "SELECT id, camera FROM sources "
                "WHERE session_id = ? AND group_id = ? ORDER BY position ASC",
                (self.session_id, group_id),
            ).fetchall()
            ids = [r["id"] for r in members]
            if at_source_id not in ids:
                raise ValueError("Foto não pertence ao grupo")
            split_idx = ids.index(at_source_id)
            if split_idx == 0:
                raise ValueError("Não é possível dividir na primeira foto do grupo")

            left = members[:split_idx]
            right = members[split_idx:]
            left_ids = {r["id"] for r in left}
            left_ref = (
                grp["reference_source_id"]
                if grp["reference_source_id"] in left_ids
                else left[0]["id"]
            )
            right_ref = (
                grp["reference_source_id"]
                if grp["reference_source_id"] not in left_ids and grp["reference_source_id"]
                else right[0]["id"]
            )
            new_gid = "g_" + secrets.token_hex(5)
            snapshot = self._capture_snapshot()
            with self._conn:
                self._push_undo("split_group", snapshot)
                self._conn.execute(
                    "UPDATE groups SET position = position + 1 "
                    "WHERE session_id = ? AND position > ?",
                    (self.session_id, grp["position"]),
                )
                self._conn.execute(
                    "UPDATE groups SET camera_label = ?, reference_source_id = ? WHERE id = ?",
                    (_camera_label_for([r["camera"] for r in left]), left_ref, group_id),
                )
                self._conn.execute(
                    "INSERT INTO groups "
                    "(id, session_id, position, camera_label, reference_source_id) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        new_gid,
                        self.session_id,
                        grp["position"] + 1,
                        _camera_label_for([r["camera"] for r in right]),
                        right_ref,
                    ),
                )
                for idx, row in enumerate(left):
                    self._conn.execute(
                        "UPDATE sources SET group_id = ?, position = ? WHERE id = ?",
                        (group_id, idx, row["id"]),
                    )
                for idx, row in enumerate(right):
                    self._conn.execute(
                        "UPDATE sources SET group_id = ?, position = ? WHERE id = ?",
                        (new_gid, idx, row["id"]),
                    )
                self._refresh_group_sample(group_id, int(sess["sample_seed"]))
                self._refresh_group_sample(new_gid, int(sess["sample_seed"]))
            return self.get_state()

    def undo(self):
        with self._lock:
            entry = self._conn.execute(
                "SELECT id, snapshot_json FROM undo_entries "
                "WHERE session_id = ? ORDER BY id DESC LIMIT 1",
                (self.session_id,),
            ).fetchone()
            if entry is None:
                raise ValueError("Não há ação para desfazer")
            snapshot = json.loads(entry["snapshot_json"])
            before = dict(  # F09: what each photo had, to mark what is sent back
                self._conn.execute(
                    "SELECT id, current_revision_id FROM sources WHERE session_id = ?",
                    (self.session_id,),
                ).fetchall()
            )
            self._seal_autosave_below(entry["id"])  # commits with the restore below
            if snapshot.get("scope") == "approval":
                with self._conn:
                    self._restore_approval(snapshot)
                    self._close_undo(entry["id"], before)
                return self.get_state()
            if snapshot.get("scope") == "clock":  # RELOGIO
                with self._conn:
                    self._write_order(
                        snapshot["groups"], snapshot["sources"], snapshot["camera_clock"]
                    )
                    self._close_undo(entry["id"], before)
                return self.get_state()
            if snapshot.get("scope") == "stack":
                with self._conn:
                    self._restore_stack(snapshot)
                    self._close_undo(entry["id"], before)
                return self.get_state()
            if snapshot.get("scope") in SCOPED_UNDO:  # L05: one photo, approvals, dismissal
                with self._conn:
                    self._restore_scoped(snapshot)
                    self._close_undo(entry["id"], before)
                return self.get_state()
            with self._conn:
                self._conn.execute("DELETE FROM groups WHERE session_id = ?", (self.session_id,))
                for g in snapshot["groups"]:
                    self._conn.execute(
                        "INSERT INTO groups "
                        "(id, session_id, position, camera_label, reference_source_id) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (
                            g["id"],
                            self.session_id,
                            g["position"],
                            g["camera_label"],
                            g["reference_source_id"],
                        ),
                    )
                for s in snapshot["sources"]:
                    self._conn.execute(
                        "UPDATE sources SET group_id = ?, position = ?, is_exception = ?, "
                        "exception_reason = ?, in_sample = ?, alerts_json = ?, "
                        "detector_status = ?, current_revision_id = ? WHERE id = ?",
                        (
                            s["group_id"],
                            s["position"],
                            s["is_exception"],
                            s["exception_reason"],
                            s["in_sample"],
                            s["alerts_json"],
                            s["detector_status"],
                            s["current_revision_id"],
                            s["id"],
                        ),
                    )
                # A file taken in after this snapshot ("Tentar ler de novo") has no revision
                # here: it goes back to being a read failure and can be read again.
                self._conn.execute(
                    "UPDATE sources SET readable = 0, sha256 = '', "
                    "error_reason = 'falha de leitura', detector_status = 'indisponivel' "
                    "WHERE session_id = ? AND readable = 1 AND current_revision_id IS NULL",
                    (self.session_id,),
                )
                self._conn.execute("DELETE FROM approvals WHERE session_id = ?", (self.session_id,))
                for a in snapshot["approvals"]:
                    self._conn.execute(
                        "INSERT INTO approvals "
                        "(source_id, session_id, status, recipe_revision_id, updated_at) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (
                            a["source_id"],
                            self.session_id,
                            a["status"],
                            a["recipe_revision_id"],
                            a["updated_at"],
                        ),
                    )
                if "preset_applications" in snapshot:  # older entries carry no such records
                    self._restore_preset_applications(snapshot["preset_applications"])
                if "auto_adjustments" in snapshot:
                    self._restore_auto_adjustments(snapshot["auto_adjustments"])
                self._close_undo(entry["id"], before)
            return self.get_state()

    def _close_undo(self, entry_id, before):
        """Inside the transaction of the Undo: the step is used up, and F09 keeps which
        automatic revisions she sent back."""
        learnstore.forget_undone(self._conn, self.session_id, before)
        self._conn.execute("DELETE FROM undo_entries WHERE id = ?", (entry_id,))

    def _seal_autosave_below(self, entry_id):
        """The step that becomes the top of the stack stops accepting merged autosaves."""
        below = self._conn.execute(
            "SELECT id, action_type, snapshot_json FROM undo_entries "
            "WHERE session_id = ? AND id < ? ORDER BY id DESC LIMIT 1",
            (self.session_id, entry_id),
        ).fetchone()
        if below is None or below["action_type"] != "autosave":
            return
        snapshot = json.loads(below["snapshot_json"])
        if snapshot.pop("autosave", None) is not None:
            self._conn.execute(
                "UPDATE undo_entries SET snapshot_json = ? WHERE id = ?",
                (json.dumps(snapshot, sort_keys=True), below["id"]),
            )

    def _restore_auto_adjustments(self, rows):
        self._conn.execute("DELETE FROM auto_adjustments WHERE session_id = ?", (self.session_id,))
        for r in rows:
            self._conn.execute(
                "INSERT INTO auto_adjustments (source_id, session_id, revision_id, medida, "
                "no_limite, exposicao, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    r["source_id"],
                    self.session_id,
                    r["revision_id"],
                    r["medida"],
                    r["no_limite"],
                    r["exposicao"],
                    r["updated_at"],
                ),
            )

    def _restore_preset_applications(self, rows):
        self._conn.execute(
            "DELETE FROM preset_applications WHERE session_id = ?", (self.session_id,)
        )
        for r in rows:
            self._conn.execute(
                "INSERT INTO preset_applications (source_id, session_id, preset_id, "
                "preset_revision, intensity, base_revision_id, result_revision_id, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    r["source_id"],
                    self.session_id,
                    r["preset_id"],
                    r["preset_revision"],
                    r["intensity"],
                    r["base_revision_id"],
                    r["result_revision_id"],
                    r["updated_at"],
                ),
            )

    # ------------------------------------------------------- ready-made models (F10)

    def _models(self):
        """Every model in display order: favorites, factory ones, then the user's by name."""
        rows = {
            r["id"]: r
            for r in self._conn.execute(
                "SELECT id, name, scene, favorite, revision, model_json FROM presets"
            ).fetchall()
        }
        factory_ids = [m["id"] for m in presets.BUILTIN]
        models = [
            {**m, "favorito": bool(rows[m["id"]]["favorite"]) if m["id"] in rows else False}
            for m in presets.BUILTIN
        ]
        for row in rows.values():
            if row["id"] in factory_ids:
                continue
            try:
                stored = json.loads(row["model_json"])
                models.append(
                    presets.validate(
                        {
                            **stored,
                            "id": row["id"],
                            "nome": row["name"],
                            "cena": row["scene"],
                            "favorito": bool(row["favorite"]),
                            "revisao": row["revision"],
                        }
                    )
                )
            except (ValueError, TypeError):
                continue  # a damaged row is left out instead of breaking the whole list

        def order(model):
            if model["de_fabrica"]:
                return (not model["favorito"], 0, factory_ids.index(model["id"]), "")
            return (not model["favorito"], 1, 0, model["nome"].casefold())

        return sorted(models, key=order)

    def _model(self, preset_id):
        for model in self._models():
            if model["id"] == preset_id:
                return model
        raise presets.PresetNotFound("Modelo não encontrado.")

    def _insert_model(self, model, models):
        taken = {m["nome"].casefold() for m in models}
        if model["nome"].casefold() in taken:
            raise presets.PresetError("Já existe um modelo com esse nome.")
        ident = "m_" + secrets.token_hex(5)
        stored = {key: model[key] for key in ("controles", "sugestao")}
        with self._conn:
            self._conn.execute(
                "INSERT INTO presets (id, name, scene, favorite, revision, model_json, created_at) "
                "VALUES (?, ?, ?, 0, 1, ?, ?)",
                (
                    ident,
                    model["nome"],
                    model["cena"],
                    json.dumps(stored, sort_keys=True, ensure_ascii=False),
                    _now_iso(),
                ),
            )
        return self._model(ident)

    def list_presets(self):
        """Models in display order plus the suggested model id for every group."""
        with self._lock:
            self._session_row()
            models = self._models()
            labels = self._conn.execute(
                "SELECT id, camera_label FROM groups WHERE session_id = ? ORDER BY position ASC",
                (self.session_id,),
            ).fetchall()
            isos = {}
            for r in self._conn.execute(
                "SELECT group_id, iso FROM sources "
                "WHERE session_id = ? AND readable = 1 AND group_id IS NOT NULL",
                (self.session_id,),
            ).fetchall():
                isos.setdefault(r["group_id"], []).append(r["iso"])
            suggestions = {
                g["id"]: presets.suggest(models, g["camera_label"], isos.get(g["id"], []))
                for g in labels
            }
            return {"modelos": models, "sugestoes": suggestions}

    def save_preset(self, nome, cena, controles, source_id=None):
        """Save the controls on screen as a new user model. With the photo they are on
        (`source_id`), only what differs from its automatic edit is kept (F76)."""
        with self._lock:
            if source_id is None:
                model = presets.from_controls(nome, cena, controles)
            else:
                automatic, iso = self._automatic_controls(source_id)
                model = presets.from_changes(nome, cena, automatic, controles, iso)
            return self._insert_model(model, self._models())

    def automatic_exposure(self, source_id):
        """F58: the Exposure the program gave the photo on its own."""
        with self._lock:
            return self._automatic_controls(source_id)[0]["exposure_ev"]

    def _automatic_controls(self, source_id):
        """(what the program alone gave the photo, its ISO): the latest automatic or "igualar"
        revision not undone; after a restore, which keeps none, the automatic measured again."""
        row = None
        if isinstance(source_id, str):
            row = self._conn.execute(
                "SELECT s.iso, c.revision_number FROM sources s "
                "JOIN recipe_revisions c ON c.id = s.current_revision_id "
                "WHERE s.session_id = ? AND s.id = ? AND s.readable = 1",
                (self.session_id, source_id),
            ).fetchone()
        if row is None:
            raise presets.PresetError("Escolha uma foto válida para salvar o modelo.")
        found = self._conn.execute(
            "SELECT r.controls_json FROM recipe_revisions r "
            "LEFT JOIN learning_applied a ON a.revision_id = r.id "
            "WHERE r.source_id = ? AND r.author IN (?, ?) AND r.revision_number <= ? "
            "AND COALESCE(a.kind, '') != ? ORDER BY r.revision_number DESC LIMIT 1",
            (
                source_id,
                AUTOMATIC_AUTHOR,
                even.EVEN_AUTHOR,
                row["revision_number"],
                learnstore.UNDONE,
            ),
        ).fetchone()
        if found is not None:
            return json.loads(found[0]), row["iso"]
        base = self._conn.execute(
            "SELECT base_json FROM learning_bases WHERE source_id = ?", (source_id,)
        ).fetchone()
        if base is None:
            raise presets.PresetError(
                "O ajuste automático desta foto ainda está sendo calculado. Tente daqui a pouco."
            )
        values = json.loads(base[0])
        denoise, sharpen = tone.noise(row["iso"], values["exposure_ev"])
        values = {**tone.neutral(), **values, "denoise": denoise, "sharpen": sharpen}
        return values, row["iso"]

    def update_preset(self, preset_id, nome=None, cena=None, controles=None, source_id=None):
        """Rename or redo one of her models; photos already adjusted by it stay as they are.
        `controles` are the ones on screen for the photo `source_id`, as in `save_preset`."""
        with self._lock:
            model = self._model(preset_id)
            if model["de_fabrica"]:
                raise presets.PresetError("Os modelos de fábrica não podem ser mudados.")
            if nome is None and cena is None and controles is None:
                raise presets.PresetError("Nada para mudar neste modelo.")
            changes = {
                "nome": model["nome"] if nome is None else nome,
                "cena": model["cena"] if cena is None else cena,
                "revisao": model["revisao"] + 1,
            }
            if controles is not None:
                automatic, iso = self._automatic_controls(source_id)
                made = presets.from_changes(
                    changes["nome"], changes["cena"], automatic, controles, iso
                )["controles"]
                for name, item in model["controles"].items():  # what adapts keeps adapting
                    if item["op"] == "adaptar" and made.get(name, {}).get("op") != "definir":
                        made[name] = item
                changes["controles"] = made
            new = presets.validate({**model, **changes})
            taken = {m["nome"].casefold() for m in self._models() if m["id"] != preset_id}
            if new["nome"].casefold() in taken:
                raise presets.PresetError("Já existe um modelo com esse nome.")
            stored = {key: new[key] for key in ("controles", "sugestao")}
            with self._conn:
                self._conn.execute(
                    "UPDATE presets SET name = ?, scene = ?, revision = ?, model_json = ? "
                    "WHERE id = ?",
                    (
                        new["nome"],
                        new["cena"],
                        new["revisao"],
                        json.dumps(stored, sort_keys=True, ensure_ascii=False),
                        preset_id,
                    ),
                )
            return self._model(preset_id)

    def duplicate_preset(self, preset_id, nome):
        with self._lock:
            models = self._models()
            source = self._model(preset_id)
            model = presets.validate(
                {
                    "nome": nome,
                    "cena": source["cena"],
                    "controles": source["controles"],
                    "sugestao": source["sugestao"],
                }
            )
            return self._insert_model(model, models)

    def set_preset_favorite(self, preset_id, favorito):
        if type(favorito) is not bool:
            raise presets.PresetError("Indique se o modelo é favorito.")
        with self._lock:
            model = self._model(preset_id)
            with self._conn:
                self._conn.execute(
                    "INSERT INTO presets (id, name, scene, favorite, revision, model_json, "
                    "created_at) VALUES (?, ?, ?, ?, ?, '{}', ?) "
                    "ON CONFLICT(id) DO UPDATE SET favorite = excluded.favorite",
                    (
                        model["id"],
                        model["nome"],
                        model["cena"],
                        int(favorito),
                        model["revisao"],
                        _now_iso(),
                    ),
                )
            return self._model(preset_id)

    def remove_preset(self, preset_id):
        """Delete a user model; photos already adjusted by it are left as they are."""
        with self._lock:
            if self._model(preset_id)["de_fabrica"]:
                raise presets.PresetError("Os modelos de fábrica não podem ser removidos.")
            with self._conn:
                self._conn.execute("DELETE FROM presets WHERE id = ?", (preset_id,))

    def export_preset(self, preset_id):
        with self._lock:
            model = self._model(preset_id)
        slug = unicodedata.normalize("NFKD", model["nome"]).encode("ascii", "ignore").decode()
        slug = re.sub(r"[^a-z0-9]+", "-", slug.lower()).strip("-")[:40] or "modelo"
        return {"arquivo": f"modelo-{slug}.json", "conteudo": presets.export_document(model)}

    def import_preset(self, document):
        """Add a model from an exported file; a repeated name gets a numeric suffix."""
        model = presets.import_document(document)
        with self._lock:
            models = self._models()
            taken = {m["nome"].casefold() for m in models}
            base, number = model["nome"], 1
            while model["nome"].casefold() in taken:
                number += 1
                suffix = f" ({number})"
                model = {**model, "nome": base[: presets.MAX_NAME - len(suffix)] + suffix}
            return self._insert_model(model, models)

    def _preset_plan(self, preset_id, intensity, scope, source_id, group_id, source_ids):
        """Resolve every photo in reach from its registered base; touches nothing."""
        model = self._model(preset_id)
        strength = presets.check_intensity(intensity)
        rows = self._conn.execute(
            "SELECT s.id, s.rel_path, s.kind, s.iso, s.group_id, s.is_exception, s.sha256, "
            "s.current_revision_id, r.controls_json, pa.result_revision_id, "
            "pa.base_revision_id, rb.controls_json AS base_json "
            "FROM sources s "
            "LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id "
            "LEFT JOIN preset_applications pa ON pa.source_id = s.id "
            "LEFT JOIN recipe_revisions rb ON rb.id = pa.base_revision_id "
            "WHERE s.session_id = ? AND s.readable = 1 ORDER BY s.position ASC, s.id ASC",
            (self.session_id,),
        ).fetchall()
        by_id = {r["id"]: r for r in rows}
        if scope == "foto":
            if not isinstance(source_id, str) or source_id not in by_id:
                raise presets.PresetError("Escolha uma foto válida para aplicar o modelo.")
            scoped, individual = [by_id[source_id]], True
        elif scope == "selecao":
            ids = source_ids
            if not isinstance(ids, list) or not ids or any(i not in by_id for i in ids):
                raise presets.PresetError("Escolha fotos válidas para aplicar o modelo.")
            scoped, individual = [by_id[i] for i in dict.fromkeys(ids)], True
        elif scope == "grupo":
            known = self._conn.execute(
                "SELECT 1 FROM groups WHERE session_id = ? AND id = ?",
                (self.session_id, group_id),
            ).fetchone()
            if not isinstance(group_id, str) or known is None:
                raise presets.PresetError("Grupo não encontrado.")
            scoped, individual = [r for r in rows if r["group_id"] == group_id], False
        elif scope == "ensaio":
            scoped, individual = list(rows), False
        else:
            raise presets.PresetError("Escolha onde aplicar o modelo.")

        def resolved(row):
            current = tone.normalize_controls(
                json.loads(row["controls_json"]) if row["controls_json"] else tone.neutral()
            )
            # F36: the model mark survives geometry-only edits; resolve from its saved base.
            from_model = row["result_revision_id"] is not None and row["base_json"]
            base = tone.normalize_controls(json.loads(row["base_json"])) if from_model else current
            base_id = row["base_revision_id"] if from_model else row["current_revision_id"]
            base = {key: value for key, value in base.items() if key != "geometry"}
            if "geometry" in current:
                base["geometry"] = current["geometry"]
            new = presets.resolve(base, model, strength, row["iso"])
            return {"row": row, "base_id": base_id, "new": new, "changed": new != current}

        targets = [resolved(r) for r in scoped if individual or not r["is_exception"]]
        preserved = 0 if individual else sum(1 for r in scoped if r["is_exception"])
        if source_id is not None and scope != "foto":
            if not isinstance(source_id, str) or source_id not in by_id:
                raise presets.PresetError("Escolha uma foto válida para a prévia.")
            example_row = by_id[source_id]
        else:
            example_row = scoped[0] if scoped else None
        example = None
        if example_row is not None:
            example = next(
                (t for t in targets if t["row"]["id"] == example_row["id"]), None
            ) or resolved(example_row)
        return {
            "model": model,
            "strength": strength,
            "individual": individual,
            "targets": targets,
            "preserved": preserved,
            "example": example,
        }

    @staticmethod
    def _preset_text(scope, changed, preserved):
        where = {"selecao": "da seleção", "grupo": "deste grupo", "ensaio": "deste ensaio"}
        if scope == "foto":
            text = "Vai mudar esta foto." if changed else "Esta foto já está assim. Nada vai mudar."
        elif changed:
            text = f"Vai mudar {changed} {'foto' if changed == 1 else 'fotos'} {where[scope]}."
        else:
            text = f"Nenhuma foto {where[scope]} vai mudar."
        if preserved:
            text += (
                " 1 foto com ajuste próprio fica como está."
                if preserved == 1
                else f" {preserved} fotos com ajuste próprio ficam como estão."
            )
        return text

    def preview_preset(
        self, preset_id, intensity, scope, *, source_id=None, group_id=None, source_ids=None
    ):
        """What applying would do, in plain words; reads the database and writes nothing."""
        with self._lock:
            plan = self._preset_plan(preset_id, intensity, scope, source_id, group_id, source_ids)
            changed = sum(1 for t in plan["targets"] if t["changed"])
            return {
                "fotos_afetadas": changed,
                "excecoes_preservadas": plan["preserved"],
                "texto": self._preset_text(scope, changed, plan["preserved"]),
                "mudancas": presets.describe(plan["model"], plan["strength"]),
                "controles_exemplo": plan["example"]["new"] if plan["example"] else None,
            }

    def apply_preset(
        self, preset_id, intensity, scope, *, source_id=None, group_id=None, source_ids=None
    ):
        """Apply a model in one transaction and one undo step.

        `fotos_afetadas` counts only photos whose controls really change; a repeated
        application with the same model and intensity changes nothing and writes nothing.
        """
        args = (preset_id, intensity, scope, source_id, group_id, source_ids)
        with self._lock:  # SESSAO-RAPIDA: the photos are measured outside the lock, side by side
            sess = self._session_row()
            plan = self._preset_plan(*args)
            jobs = [(t["row"], t["new"]) for t in plan["targets"] if t["changed"]]
        early = self._early_alerts(sess["source_dir"], jobs)
        with self._lock:  # planned again: what is written is what the database says now
            sess = self._session_row()
            plan = self._preset_plan(*args)
            changed = [t for t in plan["targets"] if t["changed"]]
            outcome = {"fotos_afetadas": len(changed), "excecoes_preservadas": plan["preserved"]}
            if not changed:
                return {**outcome, "state": self.get_state()}
            evaluated = {
                t["row"]["id"]: self._alerts_from(early, sess["source_dir"], t["row"], t["new"])
                for t in changed
            }
            snapshot = self._capture_snapshot()
            now = _now_iso()
            model = plan["model"]
            mark = ", is_exception = 1, exception_reason = 'ajuste individual'"
            with self._conn:
                self._push_undo("preset_apply", snapshot)
                for t in changed:
                    sid = t["row"]["id"]
                    rev_id = self._insert_revision(sid, t["new"], "modelo")
                    ev = evaluated[sid]
                    self._conn.execute(
                        "UPDATE sources SET current_revision_id = ?, alerts_json = ?, "
                        f"detector_status = ?{mark if plan['individual'] else ''} WHERE id = ?",
                        (
                            rev_id,
                            json.dumps(ev["alerts"], ensure_ascii=False),
                            ev["detector_status"],
                            sid,
                        ),
                    )
                    self._conn.execute(DROP_APPROVAL, (sid,))
                    self._conn.execute(
                        "INSERT INTO preset_applications (source_id, session_id, preset_id, "
                        "preset_revision, intensity, base_revision_id, result_revision_id, "
                        "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT(source_id) DO UPDATE SET preset_id = excluded.preset_id, "
                        "preset_revision = excluded.preset_revision, "
                        "intensity = excluded.intensity, "
                        "base_revision_id = excluded.base_revision_id, "
                        "result_revision_id = excluded.result_revision_id, "
                        "updated_at = excluded.updated_at",
                        (
                            sid,
                            self.session_id,
                            model["id"],
                            model["revisao"],
                            plan["strength"],
                            t["base_id"],
                            rev_id,
                            now,
                        ),
                    )
                for gid in dict.fromkeys(
                    t["row"]["group_id"] for t in changed if t["row"]["group_id"]
                ):
                    self._refresh_group_sample(gid, int(sess["sample_seed"]))
            return {**outcome, "state": self.get_state()}

    # PRESETS-SIMPLE-BEGIN: one model on one open photo, taken off by restoring what it had

    def _restore_photo_preset(self, source_id, row):
        self._conn.execute("DELETE FROM preset_applications WHERE source_id = ?", (source_id,))
        if row:
            self._conn.execute(
                "INSERT INTO preset_applications (source_id, session_id, preset_id, "
                "preset_revision, intensity, base_revision_id, result_revision_id, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    source_id,
                    self.session_id,
                    row["preset_id"],
                    row["preset_revision"],
                    row["intensity"],
                    row["base_revision_id"],
                    row["result_revision_id"],
                    row["updated_at"],
                ),
            )

    def _model_photo(self, source_id):
        """The photo row with its current controls, its model record and the controls before it."""
        row = None
        if isinstance(source_id, str):
            row = self._conn.execute(
                "SELECT s.*, r.controls_json, pa.preset_id AS pa_preset, "
                "pa.preset_revision AS pa_revision, pa.base_revision_id AS pa_base, "
                "rb.controls_json AS base_json "
                "FROM sources s "
                "LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id "
                "LEFT JOIN preset_applications pa ON pa.source_id = s.id "
                "LEFT JOIN recipe_revisions rb ON rb.id = pa.base_revision_id "
                "WHERE s.session_id = ? AND s.id = ?",
                (self.session_id, source_id),
            ).fetchone()
        if row is None or not row["readable"]:
            raise presets.PresetError("Escolha uma foto válida para aplicar o modelo.")
        return row

    @staticmethod
    def _controls_before_model(row):
        """Controls the photo had before its model; the crop and turn made since are kept."""
        current = tone.normalize_controls(
            json.loads(row["controls_json"]) if row["controls_json"] else tone.neutral()
        )
        if not row["pa_preset"] or not row["base_json"]:
            return current, row["current_revision_id"]
        base = {k: v for k, v in json.loads(row["base_json"]).items() if k != "geometry"}
        if current.get("geometry") is not None:
            base["geometry"] = current["geometry"]
        return tone.normalize_controls(base), row["pa_base"]

    def _write_model_state(self, sess, row, new_controls, application, action):
        """One revision (when the controls change), the model record and one small undo step."""
        current = tone.normalize_controls(
            json.loads(row["controls_json"]) if row["controls_json"] else tone.neutral()
        )
        stored = self._conn.execute(
            "SELECT * FROM preset_applications WHERE source_id = ?", (row["id"],)
        ).fetchone()
        snapshot = {
            **self._photo_snapshot(row),
            "preset_application": dict(stored) if stored else None,
        }
        evaluated = None
        if new_controls != current:
            evaluated = self._evaluate_photo_alerts(
                sess["source_dir"], row["rel_path"], row["kind"], new_controls, row
            )
        with self._conn:
            self._push_undo(action, snapshot)
            rev_id = row["current_revision_id"]
            if evaluated is not None:
                rev_id = self._insert_revision(row["id"], new_controls, "modelo")
                self._conn.execute(
                    "UPDATE sources SET current_revision_id = ?, alerts_json = ?, "
                    "detector_status = ? WHERE id = ?",
                    (
                        rev_id,
                        json.dumps(evaluated["alerts"], ensure_ascii=False),
                        evaluated["detector_status"],
                        row["id"],
                    ),
                )
                self._conn.execute(DROP_APPROVAL, (row["id"],))
            if application is None:
                self._conn.execute(
                    "DELETE FROM preset_applications WHERE source_id = ?", (row["id"],)
                )
            else:
                self._restore_photo_preset(
                    row["id"],
                    {**application, "result_revision_id": rev_id, "updated_at": _now_iso()},
                )
            if evaluated is not None and row["group_id"]:
                self._refresh_group_sample(row["group_id"], int(sess["sample_seed"]))

    def apply_preset_to_photo(self, preset_id, source_id):
        """Put a model on one photo, always starting from what it had before any model.

        A second click on another model replaces the first instead of adding to it.
        """
        self._warm_thumbs([source_id])  # SESSAO-RAPIDA: the file is read outside the lock
        with self._lock:
            sess = self._session_row()
            model = self._model(preset_id)
            row = self._model_photo(source_id)
            base, base_id = self._controls_before_model(row)
            new = presets.resolve(base, model, 1.0, row["iso"])
            current = tone.normalize_controls(
                json.loads(row["controls_json"]) if row["controls_json"] else tone.neutral()
            )
            if (
                row["pa_preset"] == model["id"]
                and row["pa_revision"] == model["revisao"]
                and new == current
            ):
                return {"fotos_afetadas": 0, "state": self.get_state()}
            application = {
                "preset_id": model["id"],
                "preset_revision": model["revisao"],
                "intensity": 1.0,
                "base_revision_id": base_id,
            }
            self._write_model_state(sess, row, new, application, "preset_photo")
            return {"fotos_afetadas": 1, "state": self.get_state()}

    def remove_preset_from_photo(self, source_id):
        """Take the model off one photo: it goes back to the controls it had before the model."""
        self._warm_thumbs([source_id])  # SESSAO-RAPIDA: the file is read outside the lock
        with self._lock:
            sess = self._session_row()
            row = self._model_photo(source_id)
            if not row["pa_preset"]:
                return {"fotos_afetadas": 0, "state": self.get_state()}
            base, _ = self._controls_before_model(row)
            self._write_model_state(sess, row, base, None, "preset_photo")
            return {"fotos_afetadas": 1, "state": self.get_state()}

    # PRESETS-SIMPLE-END

    # ------------------------------------------------------- straighten and crop (F07)

    @staticmethod
    def _proposal_kind(stored, sha256):
        """'segura' / 'olhar' from a stored proposal; None when absent, stale or "nothing"."""
        if stored is None or stored[0] != sha256:
            return None
        proposal = json.loads(stored[1])
        if proposal is None:
            return None
        return "olhar" if proposal["exige_aceite"] else "segura"

    def _geometry_row(self, source_id):
        row = self._conn.execute(
            "SELECT s.*, r.controls_json FROM sources s "
            "LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id "
            "WHERE s.session_id = ? AND s.id = ?",
            (self.session_id, source_id),
        ).fetchone()
        if row is None or not row["readable"]:
            raise ValueError("Esta foto não pode ser endireitada.")
        return row

    @staticmethod
    def _frame_size(path, kind):
        """Width and height of the upright frame, from the file header only."""
        try:
            if kind == "nef":
                import rawpy

                with rawpy.imread(str(path)) as raw:
                    width, height = raw.sizes.width, raw.sizes.height
                    swap = raw.sizes.flip in (5, 6)
            else:
                from PIL import Image

                with Image.open(path) as image:
                    width, height = image.size
                    swap = image.getexif().get(274, 1) in (5, 6, 7, 8)
        except Exception:  # noqa: BLE001 - any read failure is one plain message
            raise ValueError("Não foi possível ler esta foto.") from None
        return (height, width) if swap else (width, height)

    def _proposal_for(self, row, sess, *, store=True):
        """Stored proposal (or None), computed from a 512 px thumbnail the first time only."""
        stored = self._conn.execute(
            "SELECT source_sha256, proposal_json FROM geometry_proposals WHERE source_id = ?",
            (row["id"],),
        ).fetchone()
        if stored is not None and stored["source_sha256"] == row["sha256"]:
            return json.loads(stored["proposal_json"])
        proposal = self._compute_proposal(Path(sess["source_dir"]) / row["rel_path"], row["kind"])
        with self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO geometry_proposals "
                "(source_id, session_id, proposal_json, source_sha256, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (row["id"], self.session_id, json.dumps(proposal), row["sha256"], _now_iso()),
            )
        return proposal

    # SESSAO-RAPIDA-BEGIN: proposals and their alerts computed outside the session lock

    def _compute_proposal(self, path, kind):
        """The proposal (or None) of one file, from a 512 px thumbnail; writes nothing."""
        try:
            thumb = features.linear_thumbnail(path, kind, GEOMETRY_THUMB)
        except Exception:  # noqa: BLE001 - unreadable now: plain message, nothing is stored
            raise ValueError("Não foi possível ler esta foto.") from None
        width, height = self._frame_size(path, kind)
        if (thumb.shape[1] >= thumb.shape[0]) != (width >= height):
            width, height = height, width
        return geometry.propose(thumb, width, height)

    def _warm_proposals(self, source_ids=(), group_id=None):
        """Compute and store the missing proposals side by side, without holding the lock.

        With `group_id`, the group's photos that have no geometry yet (the ones the group
        plan asks for). A photo that cannot be read, or that changed meanwhile, is left for
        the locked path, which answers exactly as before.
        """
        with self._lock:
            sess = self._session_row()
            if group_id is not None:
                found = self._conn.execute(
                    "SELECT s.*, r.controls_json, gp.source_sha256 AS proposal_sha "
                    "FROM sources s "
                    "LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id "
                    "LEFT JOIN geometry_proposals gp ON gp.source_id = s.id "
                    "WHERE s.session_id = ? AND s.group_id = ? AND s.readable = 1",
                    (self.session_id, group_id),
                ).fetchall()
                found = [
                    r for r in found if not json.loads(r["controls_json"] or "{}").get("geometry")
                ]
            else:
                ids = [i for i in source_ids if isinstance(i, str)]
                found = self._conn.execute(
                    "SELECT s.*, gp.source_sha256 AS proposal_sha FROM sources s "
                    "LEFT JOIN geometry_proposals gp ON gp.source_id = s.id "
                    "WHERE s.session_id = ? AND s.readable = 1 "
                    f"AND s.id IN ({','.join('?' * len(ids))})",
                    (self.session_id, *ids),
                ).fetchall()
            todo = [r for r in found if r["proposal_sha"] != r["sha256"]]
        if not todo:
            return
        missing = object()

        def compute(row):
            try:
                return self._compute_proposal(
                    Path(sess["source_dir"]) / row["rel_path"], row["kind"]
                )
            except ValueError:
                return missing

        computed = _parallel(compute, todo)
        with self._lock, self._conn:
            now = {
                r["id"]: r
                for r in self._conn.execute(
                    "SELECT s.id, s.sha256, gp.source_sha256 AS proposal_sha FROM sources s "
                    "LEFT JOIN geometry_proposals gp ON gp.source_id = s.id "
                    "WHERE s.session_id = ?",
                    (self.session_id,),
                )
            }
            for row, proposal in zip(todo, computed, strict=True):
                seen = now.get(row["id"])
                if (
                    proposal is missing
                    or seen is None
                    or seen["sha256"] != row["sha256"]
                    or seen["proposal_sha"] == row["sha256"]
                ):
                    continue
                self._conn.execute(
                    "INSERT OR REPLACE INTO geometry_proposals "
                    "(source_id, session_id, proposal_json, source_sha256, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (row["id"], self.session_id, json.dumps(proposal), row["sha256"], _now_iso()),
                )

    @staticmethod
    def _geometry_controls(row, new_geometry):
        """The photo's controls with the same light and `new_geometry`."""
        existing = json.loads(row["controls_json"]) if row["controls_json"] else tone.neutral()
        controls = {k: v for k, v in tone.normalize_controls(existing).items() if k != "geometry"}
        if new_geometry is not None:
            controls["geometry"] = new_geometry
        return tone.normalize_controls(controls)

    # SESSAO-RAPIDA-END

    def get_geometry(self, source_id):
        """Current geometry, the (stored) proposal, the lens note and the frame size."""
        self._warm_proposals([source_id])  # SESSAO-RAPIDA: the first proposal outside the lock
        with self._lock:
            sess = self._session_row()
            row = self._geometry_row(source_id)
            controls = json.loads(row["controls_json"]) if row["controls_json"] else {}
            proposal = self._proposal_for(row, sess)
            width, height = self._frame_size(
                Path(sess["source_dir"]) / row["rel_path"], row["kind"]
            )
            return {
                "atual": controls.get("geometry"),
                "proposta": proposal,
                "lente": dict(LENS_NOTE),
                "quadro": {"largura": int(width), "altura": int(height)},
            }

    def _new_geometry_revision(self, row, new_geometry, sess, snapshot_kind=None):
        """Insert a revision with the same light and a new geometry; no exception mark."""
        normalized = self._geometry_controls(row, new_geometry)
        alert_res = self._evaluate_photo_alerts(
            sess["source_dir"], row["rel_path"], row["kind"], normalized, row
        )
        return normalized, alert_res

    def _store_geometry(self, row, normalized, alert_res):
        rev_id = self._insert_revision(row["id"], normalized, "geometria")
        self._conn.execute(
            "UPDATE sources SET current_revision_id = ?, alerts_json = ?, detector_status = ? "
            "WHERE id = ?",
            (
                rev_id,
                json.dumps(alert_res["alerts"], ensure_ascii=False),
                alert_res["detector_status"],
                row["id"],
            ),
        )
        self._conn.execute(DROP_APPROVAL, (row["id"],))
        # same light, new geometry: the adaptation record (and its warning) follows the photo
        self._conn.execute(
            "UPDATE auto_adjustments SET revision_id = ? WHERE source_id = ? AND revision_id = ?",
            (rev_id, row["id"], row["current_revision_id"]),
        )

    def set_geometry(
        self,
        source_id,
        *,
        usar_proposta=False,
        rotate_deg=None,
        crop=None,
        limpar=False,
        expected_revision=None,
    ):
        """Use the proposal, set a manual turn/crop, or clear it: one revision, one undo step."""
        manual = rotate_deg is not None or crop is not None
        if [bool(usar_proposta), manual, bool(limpar)].count(True) != 1:
            raise ValueError("Escolha uma só forma de endireitar: sugestão, manual ou limpar.")
        if usar_proposta:  # SESSAO-RAPIDA: files read outside the lock
            self._warm_proposals([source_id])
        self._warm_thumbs([source_id])
        with self._lock:
            sess = self._session_row()
            row = self._geometry_row(source_id)
            if expected_revision is not None and expected_revision != row["current_revision_id"]:
                raise RevisionConflict
            current = tone.normalize_controls(
                json.loads(row["controls_json"]) if row["controls_json"] else tone.neutral()
            ).get("geometry")
            if limpar:
                new, text = None, "Voltou ao quadro inteiro."
            elif usar_proposta:
                proposal = self._proposal_for(row, sess)
                if proposal is None:
                    raise ValueError("Não há sugestão para esta foto.")
                new = geometry.normalize(
                    {
                        "rotate_deg": proposal["rotate_deg"],
                        "crop": proposal["crop"],
                        "origem": "proposta",
                    }
                )
                text = "Sugestão aplicada. " + proposal["texto"]
            else:
                new = geometry.normalize(
                    {"rotate_deg": 0.0 if rotate_deg is None else rotate_deg, "crop": crop}
                )
                text = "Giro e corte aplicados." if new else "Voltou ao quadro inteiro."
            if new == current:
                return {"texto": "Nada mudou nesta foto.", "state": self.get_state()}
            normalized, alert_res = self._new_geometry_revision(row, new, sess)
            snapshot = self._one_photo_snapshot(row)  # SESSAO-RAPIDA: this photo only
            with self._conn:
                self._push_undo("geometry", snapshot)
                self._store_geometry(row, normalized, alert_res)
                if row["group_id"]:
                    self._refresh_group_sample(row["group_id"], int(sess["sample_seed"]))
            return {"texto": text, "state": self.get_state()}

    def _group_geometry_plan(self, group_id, sess):
        known = self._conn.execute(
            "SELECT 1 FROM groups WHERE session_id = ? AND id = ?", (self.session_id, group_id)
        ).fetchone()
        if known is None:
            raise ValueError("Grupo não encontrado")
        rows = self._conn.execute(
            "SELECT s.*, r.controls_json FROM sources s "
            "LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id "
            "WHERE s.session_id = ? AND s.group_id = ? AND s.readable = 1 "
            "ORDER BY s.position ASC",
            (self.session_id, group_id),
        ).fetchall()
        plan = {"seguras": [], "exigem": 0, "sem": 0, "ja": 0}
        for row in rows:
            controls = json.loads(row["controls_json"]) if row["controls_json"] else {}
            if controls.get("geometry"):
                plan["ja"] += 1
                continue
            try:
                proposal = self._proposal_for(row, sess)
            except ValueError:
                plan["sem"] += 1
                continue
            if proposal is None:
                plan["sem"] += 1
            elif proposal["exige_aceite"]:
                plan["exigem"] += 1
            else:
                plan["seguras"].append((row, proposal))
        return plan

    @staticmethod
    def _safe_text(safe, look):
        if safe == 0:
            text = "Nenhuma foto deste grupo tem sugestão segura para endireitar."
        elif safe == 1:
            text = "1 foto deste grupo pode ser endireitada com segurança."
        else:
            text = f"{safe} fotos deste grupo podem ser endireitadas com segurança."
        if look == 1:
            text += " 1 precisa que você olhe uma a uma."
        elif look > 1:
            text += f" {look} precisam que você olhe uma a uma."
        return text

    def preview_safe_geometry(self, group_id):
        """Count what could be accepted at once; writes no revision (proposals are cached)."""
        self._warm_proposals(group_id=group_id)  # SESSAO-RAPIDA: computed outside the lock
        with self._lock:
            plan = self._group_geometry_plan(group_id, self._session_row())
            safe = len(plan["seguras"])
            return {
                "seguras": safe,
                "exigem_aceite": plan["exigem"],
                "sem_proposta": plan["sem"],
                "ja_ajustadas": plan["ja"],
                "texto": self._safe_text(safe, plan["exigem"]),
            }

    @staticmethod
    def _safe_jobs(plan):
        """(row, controls with the proposal) of every safe proposal of a group plan."""
        jobs = []
        for row, proposal in plan["seguras"]:
            new = geometry.normalize(
                {
                    "rotate_deg": proposal["rotate_deg"],
                    "crop": proposal["crop"],
                    "origem": "proposta",
                }
            )
            jobs.append((row, ReviewSession._geometry_controls(row, new)))
        return jobs

    def accept_safe_geometry(self, group_id):
        """Accept every safe proposal of the group (photos without geometry): one undo step."""
        # SESSAO-RAPIDA: proposals and alerts are computed outside the lock, side by side
        self._warm_proposals(group_id=group_id)
        with self._lock:
            sess = self._session_row()
            jobs = self._safe_jobs(self._group_geometry_plan(group_id, sess))
        early = self._early_alerts(sess["source_dir"], jobs)
        with self._lock:  # planned again: what is written is what the database says now
            sess = self._session_row()
            plan = self._group_geometry_plan(group_id, sess)
            prepared = [
                (row, normalized, self._alerts_from(early, sess["source_dir"], row, normalized))
                for row, normalized in self._safe_jobs(plan)
            ]
            if prepared:
                snapshot = self._capture_snapshot()
                with self._conn:
                    self._push_undo("geometry_group", snapshot)
                    for row, normalized, alert_res in prepared:
                        self._store_geometry(row, normalized, alert_res)
                    self._refresh_group_sample(group_id, int(sess["sample_seed"]))
            applied = len(prepared)
            if applied:
                text = f"{applied} {'foto endireitada' if applied == 1 else 'fotos endireitadas'}."
            else:
                text = "Nenhuma foto com sugestão segura para endireitar."
            return {
                "aplicadas": applied,
                "exigem_aceite": plan["exigem"],
                "texto": text,
                "state": self.get_state(),
            }

    # ----------------------------------------------------------------- export (F06)

    def export_plan_rows(self):
        """All sources with current recipe and approval, ordered by relative path."""
        with self._lock:
            sess = self._session_row()
            rows = self._conn.execute(
                "SELECT s.id, s.rel_path, s.sha256, s.kind, s.capture, s.readable, "
                "s.current_revision_id, r.controls_json, "
                "a.status AS approval_status, a.recipe_revision_id AS approval_rev_id, "
                "a.updated_at AS approval_at FROM sources s "
                "LEFT JOIN recipe_revisions r ON r.id = s.current_revision_id "
                "LEFT JOIN approvals a ON a.source_id = s.id "
                "WHERE s.session_id = ? ORDER BY s.rel_path ASC",
                (self.session_id,),
            ).fetchall()
            return Path(sess["source_dir"]), [dict(r) for r in rows]

    def export_find_job(self, destination, profile, color_space, copyright_text, creator):
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM export_jobs WHERE session_id = ? AND destination = ? "
                "AND profile = ? AND color_space = ? AND copyright IS ? AND creator IS ? "
                "ORDER BY id DESC LIMIT 1",
                (self.session_id, str(destination), profile, color_space, copyright_text, creator),
            ).fetchone()
            return dict(row) if row else None

    def export_all_jobs(self):
        """Every export job of this session, oldest first."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM export_jobs WHERE session_id = ? ORDER BY id ASC",
                (self.session_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def export_known_destinations(self):
        """Profile and folder of every export job in this database, across all sessions."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT profile, destination FROM export_jobs ORDER BY id ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def export_new_batch(self):
        """Next pass number (a pass is the set of jobs that ran together)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(batch_id), 0) AS top FROM export_jobs WHERE session_id = ?",
                (self.session_id,),
            ).fetchone()
            return int(row["top"]) + 1

    def export_set_batch(self, job_id, batch_id, position):
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE export_jobs SET batch_id = ?, batch_pos = ? WHERE id = ? AND session_id = ?",
                (batch_id, position, job_id, self.session_id),
            )

    def export_batch_jobs(self):
        """Jobs of the latest pass in the order they were sent (the latest job alone if legacy)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT MAX(batch_id) AS top FROM export_jobs WHERE session_id = ?",
                (self.session_id,),
            ).fetchone()
            if row["top"] is None:
                legacy = self._conn.execute(
                    "SELECT * FROM export_jobs WHERE session_id = ? ORDER BY id DESC LIMIT 1",
                    (self.session_id,),
                ).fetchall()
                return [dict(r) for r in legacy]
            rows = self._conn.execute(
                "SELECT * FROM export_jobs WHERE session_id = ? AND batch_id = ? "
                "ORDER BY batch_pos ASC, id ASC",
                (self.session_id, row["top"]),
            ).fetchall()
            return [dict(r) for r in rows]

    def export_stopped_before(self):
        """F50: jobs of earlier passes that stopped half way, only to be told: nothing resumes
        or cancels them. A later job of the same folder and profile takes their place."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT j.destination, j.profile FROM export_jobs j WHERE j.session_id = ? "
                "AND j.state IN ('pausada', 'em_andamento') "
                "AND COALESCE(j.batch_id, 0) < (SELECT COALESCE(MAX(batch_id), 0) "
                "FROM export_jobs WHERE session_id = j.session_id) "
                "AND NOT EXISTS (SELECT 1 FROM export_jobs k WHERE k.session_id = j.session_id "
                "AND k.destination = j.destination AND k.profile = j.profile "
                "AND (COALESCE(k.batch_id, 0) > COALESCE(j.batch_id, 0) "
                "OR (COALESCE(k.batch_id, 0) = COALESCE(j.batch_id, 0) AND k.id > j.id))) "
                "ORDER BY j.id",
                (self.session_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def export_get_job(self, job_id):
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM export_jobs WHERE session_id = ? AND id = ?",
                (self.session_id, job_id),
            ).fetchone()
            return dict(row) if row else None

    def export_latest_job(self):
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM export_jobs WHERE session_id = ? ORDER BY id DESC LIMIT 1",
                (self.session_id,),
            ).fetchone()
            return dict(row) if row else None

    def export_create_job(self, destination, profile, color_space, copyright_text, creator):
        with self._lock, self._conn:
            now = _now_iso()
            cur = self._conn.execute(
                "INSERT INTO export_jobs (session_id, destination, profile, color_space, "
                "copyright, creator, state, pause_reason, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'em_andamento', NULL, ?, ?)",
                (
                    self.session_id,
                    str(destination),
                    profile,
                    color_space,
                    copyright_text,
                    creator,
                    now,
                    now,
                ),
            )
            return int(cur.lastrowid)

    def export_set_job_state(self, job_id, state, pause_reason=None):
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE export_jobs SET state = ?, pause_reason = ?, updated_at = ? "
                "WHERE id = ? AND session_id = ?",
                (state, pause_reason, _now_iso(), job_id, self.session_id),
            )

    def export_items(self, job_id):
        with self._lock:
            rows = self._conn.execute(
                "SELECT i.id, i.source_id, s.rel_path, i.recipe_revision_id, i.item_key, "
                "i.output_name, i.state, i.bytes, i.output_sha256, i.reason "
                "FROM export_items i JOIN export_jobs j ON j.id = i.job_id "
                "JOIN sources s ON s.id = i.source_id "
                "WHERE j.session_id = ? AND i.job_id = ? ORDER BY i.id ASC",
                (self.session_id, job_id),
            ).fetchall()
            return [dict(r) for r in rows]

    def export_destination_owned(self, destinations):
        """Output names (casefolded) already exported by this session to these destinations."""
        if isinstance(destinations, str | Path):
            destinations = [destinations]
        wanted = [str(d) for d in destinations]
        with self._lock:
            rows = self._conn.execute(
                "SELECT i.output_name, j.destination FROM export_items i "
                "JOIN export_jobs j ON j.id = i.job_id "
                "WHERE j.session_id = ? AND i.output_sha256 IS NOT NULL",
                (self.session_id,),
            ).fetchall()
            return {r["output_name"].casefold() for r in rows if r["destination"] in wanted}

    def export_reservations(self, destinations):
        """Names this session reserved in these destinations and never finished."""
        wanted = {str(d) for d in destinations}
        with self._lock:
            rows = self._conn.execute(
                "SELECT i.id, i.output_name, i.reservation_ident, j.destination "
                "FROM export_items i JOIN export_jobs j ON j.id = i.job_id "
                "WHERE j.session_id = ? AND i.reservation_state IS NOT NULL "
                "AND i.reservation_ident IS NOT NULL AND i.output_sha256 IS NULL",
                (self.session_id,),
            ).fetchall()
            return [dict(r) for r in rows if r["destination"] in wanted]

    def export_take_reservation(self, from_id, to_id):
        """The item `to_id` inherits the reserved name of `from_id`, which leaves."""
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE export_items SET (output_name, reservation_state, reservation_ident, "
                "temp_name) = (SELECT o.output_name, o.reservation_state, o.reservation_ident, "
                "COALESCE(export_items.temp_name, o.temp_name) FROM export_items o "
                "WHERE o.id = ?) WHERE id = ?",
                (from_id, to_id),
            )
            self._conn.execute("DELETE FROM export_items WHERE id = ?", (from_id,))

    def export_drop_reservation(self, item_id):
        """Forget a reservation that was taken back; the item leaves unless a temporary of it
        is still to be removed."""
        self.export_set_reservation(item_id, None)
        with self._lock, self._conn:
            self._conn.execute(
                "DELETE FROM export_items WHERE id = ? AND temp_name IS NULL "
                "AND output_sha256 IS NULL",
                (item_id,),
            )

    def export_check_current(self, source_id):
        """Fresh approval/revision of a source, for re-checking just before promotion."""
        with self._lock:
            row = self._conn.execute(
                "SELECT s.current_revision_id, a.status, a.recipe_revision_id "
                "FROM sources s LEFT JOIN approvals a ON a.source_id = s.id "
                "WHERE s.session_id = ? AND s.id = ?",
                (self.session_id, source_id),
            ).fetchone()
            if row is None:
                return {"approved": False, "revision_id": None}
            return {
                "approved": row["status"] != LEFT_OUT,  # F26: "approved" = still to be recorded
                "revision_id": row["current_revision_id"],
            }

    def export_acquire_lease(self, owner, ttl):
        """Take (or renew/steal an expired) per-session export lease; False if alive elsewhere."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    "SELECT owner, renewed_at FROM export_leases WHERE session_id = ?",
                    (self.session_id,),
                ).fetchone()
                now = time.time()
                stamped_ahead = row is not None and row["renewed_at"] > now + 5.0  # clock went back
                if (
                    row is not None
                    and row["owner"] != owner
                    and not stamped_ahead
                    and now - row["renewed_at"] <= ttl
                ):
                    self._conn.rollback()
                    return False
                self._conn.execute(
                    "INSERT INTO export_leases (session_id, owner, renewed_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(session_id) DO UPDATE SET owner = excluded.owner, "
                    "renewed_at = excluded.renewed_at",
                    (self.session_id, owner, now),
                )
                self._conn.commit()
                return True
            except BaseException:
                self._conn.rollback()
                raise

    def export_lease_info(self):
        with self._lock:
            row = self._conn.execute(
                "SELECT owner, renewed_at FROM export_leases WHERE session_id = ?",
                (self.session_id,),
            ).fetchone()
            return dict(row) if row else None

    def export_find_jobs(self, profile, color_space, copyright_text, creator):
        """Jobs of this session with the same options, newest first (any destination)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM export_jobs WHERE session_id = ? AND profile = ? "
                "AND color_space = ? AND copyright IS ? AND creator IS ? ORDER BY id DESC",
                (self.session_id, profile, color_space, copyright_text, creator),
            ).fetchall()
            return [dict(r) for r in rows]

    def export_destinations(self):
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT destination FROM export_jobs WHERE session_id = ?",
                (self.session_id,),
            ).fetchall()
            return [r["destination"] for r in rows]

    def export_renew_lease(self, owner):
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE export_leases SET renewed_at = ? WHERE session_id = ? AND owner = ?",
                (time.time(), self.session_id, owner),
            )
            return cur.rowcount == 1

    def export_release_lease(self, owner):
        with self._lock, self._conn:
            self._conn.execute(
                "DELETE FROM export_leases WHERE session_id = ? AND owner = ?",
                (self.session_id, owner),
            )

    def export_set_temp(self, item_id, temp_name):
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE export_items SET temp_name = ? WHERE id = ?", (temp_name, item_id)
            )

    def export_set_reservation(
        self, item_id, marker, pending_bytes=None, pending_sha256=None, ident=None
    ):
        """Structured reservation marker (never the free-text reason); None clears everything."""
        with self._lock, self._conn:
            if marker is None:
                self._conn.execute(
                    "UPDATE export_items SET reservation_state = NULL, reservation_ident = NULL, "
                    "pending_bytes = NULL, pending_sha256 = NULL WHERE id = ?",
                    (item_id,),
                )
            else:
                self._conn.execute(
                    "UPDATE export_items SET reservation_state = ?, "
                    "reservation_ident = COALESCE(?, reservation_ident), "
                    "pending_bytes = COALESCE(?, pending_bytes), "
                    "pending_sha256 = COALESCE(?, pending_sha256) WHERE id = ?",
                    (marker, ident, pending_bytes, pending_sha256, item_id),
                )

    def export_temp_items(self, job_id):
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, temp_name FROM export_items WHERE job_id = ? AND temp_name IS NOT NULL",
                (job_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def export_pending_items(self, job_id):
        """Items that may have been published but never confirmed (expected size and hash)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, output_name, pending_bytes, pending_sha256 FROM export_items "
                "WHERE job_id = ? AND pending_sha256 IS NOT NULL AND output_sha256 IS NULL",
                (job_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def export_ensure_item(self, job_id, source_id, revision_id, key, output_name):
        """Return the item row for (job, source, key), creating it as pending when new."""
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR IGNORE INTO export_items (job_id, source_id, recipe_revision_id, "
                "item_key, output_name, state, updated_at) VALUES (?, ?, ?, ?, ?, 'pendente', ?)",
                (job_id, source_id, revision_id, key, output_name, _now_iso()),
            )
            row = self._conn.execute(
                "SELECT id, output_name, state, bytes, output_sha256, reason, reservation_state, "
                "reservation_ident, "
                "temp_name, pending_bytes, pending_sha256 FROM export_items "
                "WHERE job_id = ? AND source_id = ? AND item_key = ?",
                (job_id, source_id, key),
            ).fetchone()
            return dict(row)

    def export_update_item(self, item_id, state, reason=None, size=None, sha256=None):
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE export_items SET state = ?, reason = ?, "
                "bytes = COALESCE(?, bytes), output_sha256 = COALESCE(?, output_sha256), "
                "updated_at = ? WHERE id = ?",
                (state, reason, size, sha256, _now_iso(), item_id),
            )
            if state == "exportada":
                self._conn.execute(
                    "UPDATE export_items SET reservation_state = NULL, reservation_ident = NULL, "
                    "pending_bytes = NULL, pending_sha256 = NULL WHERE id = ?",
                    (item_id,),
                )

    def record_active_time(self, step, seconds):
        step_key = str(step)
        if step_key not in STEPS:
            raise ValueError("Passo inválido")
        if (
            isinstance(seconds, bool)
            or not isinstance(seconds, int | float)
            or not math.isfinite(seconds)
            or seconds < 0
        ):
            raise ValueError("Tempo inválido")
        with self._lock:
            sess = self._session_row()
            by_step = json.loads(sess["active_seconds_json"])
            by_step[step_key] = round(float(by_step.get(step_key, 0.0)) + float(seconds), 4)
            with self._conn:
                self._conn.execute(
                    "UPDATE sessions SET active_seconds_json = ? WHERE id = ?",
                    (json.dumps(by_step, sort_keys=True), self.session_id),
                )
            return self.get_state()["active_seconds"]


STACKS_FAILED_TEXT = "Não foi possível procurar fotos parecidas. Tente de novo."
STACKS_RUNNING_TEXT = "A procura de fotos parecidas ainda está em andamento. Aguarde terminar."
STACKS_SEARCHING_TEXT = "Procurando fotos parecidas..."
STACKS_NEVER_TEXT = "As fotos parecidas ainda não foram procuradas."
STACKS_FOLDER_TEXT = "Não foi possível encontrar a pasta das fotos. Ligue o disco ou devolva a pasta e tente de novo."
STACK_UNSURE = {"sugerida": False, "motivo": stacks.REASON_TIE}
STACK_THUMB = 256  # long side of the one thumbnail read per photo
STACK_READERS = 1  # photos read at once, by all the searches together (F49: memory)
STACK_PAUSE_SECONDS = 0.5  # how often a search waiting for a recording looks again
STACK_MEASURE = 4  # stored with the stacks: an older search is redone when the session opens
STACK_MEASURE_CONFIRMS = 3  # first measure that told her picks apart from the suggestion
STACK_CONFIRMED = 2  # stack_members.chosen of a photo she picked; 1 is the mere suggestion


class _StackRun:
    def __init__(self, total, auto=False):
        self.auto = auto  # started by the programme: pauses while recording
        self.state, self.done, self.total = "calculando", 0, total
        self.away = False  # the photo folder left during the search
        self.again = False  # FACES: faces arrived meanwhile: measure once more when done
        self.stop = threading.Event()
        self.thread = None


class StackManager:
    """One background look-alike search per session; reads files outside the session lock."""

    def __init__(self, reader=None, busy=None):
        self._reader = reader
        self._busy = busy  # True while something is being recorded
        self._lock = threading.RLock()
        self._runs = {}
        self._slots = threading.Semaphore(STACK_READERS)
        self._notes = {}  # numbers of each photo (a few KB), never the pictures

    def status(self, rev):
        with self._lock:
            run = self._runs.get(rev.session_id)
            if run is None:
                state = "pronta" if rev.get_stacks()["construida"] else "nenhuma"
                return {"estado": state, "feitas": 0, "total": 0}
            return {"estado": run.state, "feitas": run.done, "total": run.total}

    def body(self, rev):
        """Contract body: progress plus the stored stacks."""
        # PILHAS-LEITURA: state first, then the stacks, both under the lock the search takes to
        # store its result and say "pronta": never "ready" with the stacks of before.
        with self._lock:
            info = self.status(rev)
            stored = rev.get_stacks()
        text = stored["texto"]
        if info["estado"] == "calculando":
            text = STACKS_SEARCHING_TEXT
        elif info["estado"] == "falhou":
            run = self._runs.get(rev.session_id)
            text = STACKS_FOLDER_TEXT if run is not None and run.away else STACKS_FAILED_TEXT
        elif info["estado"] == "nenhuma":
            text = STACKS_NEVER_TEXT
        stored.pop("construida")
        return {**info, "criterios": stored["criterios"], "texto": text, "pilhas": stored["pilhas"]}

    def build(self, rev, criteria=None):
        clean = clean_stack_criteria(criteria)
        data = rev.stack_inputs()
        with self._lock:
            current = self._runs.get(rev.session_id)
            if current is not None and current.state == "calculando":
                if not current.auto:
                    raise ValueError(STACKS_RUNNING_TEXT)
                current.stop.set()  # what she asks for takes the place of the preparation
            self._start(rev, data, clean)
        return self.status(rev)

    def refresh(self, rev):
        """FACES: the face search ended: measure again with the boxes. What she chose stays
        (`_store` of a search nobody asked for); her own running search is not cut short."""
        with self._lock:
            current = self._runs.get(rev.session_id)
            if current is not None and current.state == "calculando":
                if not current.auto:
                    current.again = True
                    return
                current.stop.set()
                del self._runs[rev.session_id]
        self._prepare_one(rev, force=True)

    def prepare(self, rev):
        """Search in the background when the session opens, unless already done. Never raises."""
        try:
            with self._lock:
                for sid, run in list(self._runs.items()):  # the other session was left
                    if sid != rev.session_id and run.auto and run.state == "calculando":
                        run.stop.set()
                        del self._runs[sid]
                current = self._runs.get(rev.session_id)
                if current is not None and current.state == "calculando":
                    return
        except Exception as exc:  # noqa: BLE001 - opening never fails because of this
            applog.log_event("pilhas_falhou", erro=type(exc).__name__)
            return
        self._prepare_one(rev)

    def _prepare_one(self, rev, force=False):
        try:
            if not force and not rev.stack_outdated():
                return
            criteria = clean_stack_criteria(rev.get_stacks()["criterios"])
            data = rev.stack_inputs()
            with self._lock:
                current = self._runs.get(rev.session_id)
                if current is None or current.state != "calculando":
                    self._start(rev, data, criteria, auto=True)
        except Exception as exc:  # noqa: BLE001 - opening never fails because of this
            applog.log_event("pilhas_falhou", erro=type(exc).__name__)

    def _start(self, rev, data, criteria, auto=False):
        run = _StackRun(len(data["rows"]), auto)
        run.thread = threading.Thread(
            target=self._work,
            args=(rev, run, data, criteria),
            name=f"fotolote-stacks-{rev.session_id}",
            daemon=True,
        )
        self._runs[rev.session_id] = run
        run.thread.start()

    def _turn(self, run):
        """Wait for one of the reading slots; False when the search was stopped."""
        while not run.stop.is_set():
            if run.auto and vez.ativa():  # F84: hers never waits; the preparation does
                vez.esperar(run.stop.is_set)
            elif run.auto and self._busy is not None and self._busy():
                run.stop.wait(STACK_PAUSE_SECONDS)
            elif self._slots.acquire(timeout=0.1):
                return True
        return False

    def _read(self, path, kind, size=STACK_THUMB):
        reader = self._reader or features.linear_thumbnail
        return reader(path, kind, size)

    def _key(self, rev, row, source_dir):
        try:
            stamp = _ThumbStore.stamp(source_dir / row["rel_path"])
        except OSError:
            return None
        return (rev.session_id, row["id"], row["sha256"], stamp)

    def _heard(self, run, source_dir):
        """A read failed: only a folder that left stops the search, never damaged files."""
        if not source_dir.is_dir():
            with self._lock:
                run.away = True

    def _measure(self, rev, run, row, source_dir):
        """Numbers of the 256 px thumbnail, kept; None when stopped or the photo does not open."""
        found = rev.face_boxes(row["id"])["caixas"]  # FACES: kept, never searched here
        box = max(found, key=lambda b: b["w"] * b["h"]) if found else None
        key = self._key(rev, row, source_dir)
        key = key and (*key, box and (box["x"], box["y"], box["w"], box["h"]))
        notes = self._notes.get(key)
        if notes is None:
            if run.away or not self._turn(run):
                return None
            try:
                if self._reader is None:  # SESSAO-RAPIDA: kept in memory
                    thumb = rev._thumb_for(source_dir, row)
                else:
                    thumb = self._read(source_dir / row["rel_path"], row["kind"])
                notes = {"box": box, "large": None, "small": stacks.measure(thumb, box)}
            except Exception:  # noqa: BLE001 - a photo that does not open is simply not stacked
                self._heard(run, source_dir)
                return None
            finally:
                self._slots.release()
            if key is not None:
                self._notes[key] = notes
        return {
            "id": row["id"],
            "group_id": row["group_id"],
            "camera": row["camera"],
            "capture_epoch": row["capture_epoch"],
            "eyes": stacks.EYES_UNAVAILABLE,  # no detector with eye points: never invented
            "notes": notes,
            **notes["small"],
        }

    def _closer(self, run, row, source_dir, item, region=None):
        """F49: a photo of a sequence, read again in half size; False when it does not open.

        F79: `region` is the photo's own face, or the one borrowed from a neighbour.
        """
        notes = item["notes"]
        if notes["large"] is None or notes["large"][0] != region:
            if run.away or not self._turn(run):
                return False
            try:
                path = source_dir / row["rel_path"]
                half = max((max(inventory.dimensions(path)) + 1) // 2, STACK_THUMB)
                large = stacks.focus(self._read(path, row["kind"], half), region)
                notes["large"] = (region, large)
            except Exception:  # noqa: BLE001 - same as a photo that does not open
                self._heard(run, source_dir)
                return False
            finally:
                self._slots.release()
        item.update(notes["large"][1])
        return True

    def _photos(self, rev, run, data):
        """(measured photos, ids of the ones that did not open). Progress: half each pass.

        A photo that opened only as a thumbnail is in both: its burst is grouped, not judged.
        """
        rows, source_dir = data["rows"], data["source_dir"]
        total, seen = len(rows), [0]

        def step(start, share, count):
            with self._lock:
                seen[0] += 1
                run.done = start + share * seen[0] // count

        def one(row):
            item = self._measure(rev, run, row, source_dir)
            step(0, total // 2, total)
            return item

        with ThreadPoolExecutor(max_workers=STACK_READERS) as pool:
            measured = list(pool.map(one, rows))
            photos = {item["id"]: item for item in measured if item is not None}
            by_id = {row["id"]: row for row in rows}
            again, region = [], {}
            for ids in stacks.sequences(photos.values()):
                own = [photos[i]["notes"]["box"] for i in ids]
                boxed = [n for n, box in enumerate(own) if box]
                for n, i in enumerate(ids):
                    # F79: a frame without a box borrows the nearest one, so equal frames tie
                    near = min(boxed, key=lambda m: abs(m - n), default=None)
                    region[i] = own[n] or (None if near is None else own[near])
                    photos[i]["borrowed"] = not own[n] and near is not None
                again += ids
            seen[0] = 0

            def two(source_id):
                ok = self._closer(
                    run, by_id[source_id], source_dir, photos[source_id], region[source_id]
                )
                step(total // 2, total - total // 2, len(again))
                return None if ok else source_id

            failed = {i for i in pool.map(two, again) if i is not None}
        with self._lock:
            run.done = total
        failed |= {row["id"] for row in rows if row["id"] not in photos}
        return list(photos.values()), failed

    @staticmethod
    def _kept(rev, result, need, order):
        """`result`, but the stored stacks holding a photo of `need` stay, without suggestion."""
        if not need:
            return result
        held = [
            {"group_id": s["group_id"], "members": [{**f, **STACK_UNSURE} for f in s["fotos"]]}
            for s in rev.get_stacks()["pilhas"]
            if any(f["id"] in need for f in s["fotos"])
        ]
        taken = {m["id"] for item in held for m in item["members"]}
        for item in result:
            left = [m for m in item["members"] if m["id"] not in taken]
            if len(left) < len(item["members"]):
                left = [{**m, **STACK_UNSURE} for m in left]
            if len(left) >= 2:
                held.append({**item, "members": left})
        return sorted(held, key=lambda item: min(order.get(m["id"], 0) for m in item["members"]))

    def _store(self, rev, run, result, criteria, failed, order):
        while True:
            with self._lock, rev._lock:
                if run.stop.is_set():
                    return
                need = set(failed)  # a photo that does not open: its burst is not compared
                if run.auto:  # nobody asked for this search: it never drops what she chose
                    stacked = {m["id"] for item in result for m in item["members"]}
                    need |= rev.chosen_by_her() - stacked
                try:  # the preparation never keeps the session waiting for the database
                    kept = self._kept(rev, result, need, order)
                    rev.replace_stacks(kept, criteria, wait=not run.auto)
                except sqlite3.OperationalError as exc:
                    if not run.auto or "locked" not in str(exc):
                        raise
                else:
                    run.state = "pronta"
                    return
            run.stop.wait(STACK_PAUSE_SECONDS)

    def _work(self, rev, run, data, criteria):
        try:
            photos, failed = self._photos(rev, run, data)
            if run.stop.is_set():
                return
            if run.away or (failed and not photos):  # not one opened: nothing to compare
                # a partial result is never stored: the next opening redoes it
                with self._lock:
                    run.state = "falhou"
                return
            order = {row["id"]: n for n, row in enumerate(data["rows"])}
            result = stacks.build(photos, criteria)
            unsure = set(failed)
            if (criteria or {}).get("nitidez"):  # F79: a borrowed place may show something else
                unsure |= {p["id"] for p in photos if p.get("borrowed")}
            for item in result:  # a burst with a photo not read again is not judged
                if any(m["id"] in unsure for m in item["members"]):
                    item["members"] = [{**m, **STACK_UNSURE} for m in item["members"]]
            self._store(rev, run, result, criteria, failed, order)
            if run.again and not run.stop.is_set():  # FACES
                self._prepare_one(rev, force=True)
        except Exception as exc:  # noqa: BLE001 - never expose paths or tracebacks
            with self._lock:
                if not run.stop.is_set():
                    run.state = "falhou"
            applog.log_event("pilhas_falhou", erro=type(exc).__name__)

    def cancel(self, rev):
        with self._lock:
            run = self._runs.pop(rev.session_id, None)
            if run is not None:
                run.stop.set()
        return self.status(rev)

    def shutdown(self, timeout=5.0):
        with self._lock:
            runs = list(self._runs.values())
            for run in runs:
                run.stop.set()
        for run in runs:
            if run.thread is not None:
                run.thread.join(timeout)


# ------------------------------------------------- F22: first automatic edit of a light group


def _automatic_proposals(entries, isolated, detector, measured_out=None):
    """Proposal per photo of one light group; `entries` maps a key to (thumbnail, measurements).

    The subject is the central measure already in the measurements. Exposure is smoothed inside the group and the highlight
    protection runs again on the smoothed result. Pure: same input, same output.
    `measured_out`, when given, receives the measurements each proposal was made from (F09).
    """
    proposals, measured_by = {}, {}
    for key, (thumb, measured) in entries.items():
        measured_by[key], proposals[key] = _first_proposal(thumb, measured, detector)
    if measured_out is not None:
        measured_out.update(measured_by)
    resolved = tone.resolve(proposals, isolated, features=measured_by)
    return {
        key: tone.fit(entries[key][0], result, measured_by[key].get("iso"))
        for key, result in resolved.items()
    }


# ABERTURA-BEGIN: the per-photo halves of `_automatic_proposals`, run in parallel at opening
def _first_proposal(thumb, measured, detector):
    """(measurements, first fitted proposal). Faces do not change the light yet (F77): F78
    passes the kept boxes to `features.subject`; `detector` is not used."""
    return measured, tone.fit(thumb, tone.propose(measured), measured.get("iso"))


def _photo_outcome(thumb, resolved, measured, detector):
    """(controls, alert names, detector status) of one photo once its group was smoothed."""
    fitted = tone.fit(thumb, resolved, measured.get("iso"))
    controls = tone.normalize_controls(fitted["controls"])
    found = {"detector_status": "not_evaluated"}
    names = []
    return controls, names, found["detector_status"]


# ABERTURA-END


def _isolated_frames(rows, entries):
    """Frames the grouper sets apart inside one stored group, as it did at creation.

    `rows` are the group's photos in order (id and capture time) and `entries` their
    (thumbnail, measurements). Inside a group the grouper's choice depends on its members
    alone, so running it again on them gives the same isolated frames. Deterministic.
    """
    items = {row["id"]: {"capture": row["capture"]} for row in rows}
    measured_by = {row["id"]: entries[row["id"]][1] for row in rows}
    _, odd = groups.propose({"order": [row["id"] for row in rows]}, items, measured_by)
    return list(odd)


# F09-BEGIN: the learned style on top of the automatic edit
LEARN_OFFER_EXAMPLES = 4
LEARN_PLAN = "adaptacao"


def _decisions(records):
    """Her independent decisions: one action of copying and a burst count once each, as in
    `learning.session_adaptation`."""
    photos = [r for r in records if r.origin in learning.ACTED]
    return len(set(learning.units(photos, bursts=True)))


def _learned_model(db_path):
    """(version, Model) in use, or None. A short read that never creates or upgrades a file."""
    db_file = Path(db_path).absolute()
    if not db_file.is_file():
        return None
    with closing(sqlite3.connect(f"{db_file.as_uri()}?mode=ro", uri=True)) as conn:
        if conn.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
            return None
        return learnstore.active_profile(conn, learning.engine_id())


def _with_change(thumb, pure, delta, iso):
    """(controls, what was really added) of one change over the pure automatic controls."""
    controls, added = learning.personalize(thumb, pure, delta, iso)
    wanted = dict(zip(learning.CONTROLS, delta, strict=True))
    if any(abs(added[key] - wanted[key]) > 1e-3 for key in learning.CONTROLS):
        # only a proposal already at the highlight limit is judged differently: ask only then
        review = tone.fit(thumb, {"controls": pure, "review": []}, iso)["review"]
        if tone.REVIEW_FIT_LIMIT in review:
            controls, added = learning.personalize(thumb, pure, delta, iso, review)
    return tone.normalize_controls(controls), added


def _learned_edits(db_path, groups_keys, entries, cancel=None):
    """(profile version, {key: (controls, added)}) for the photos the profile changes.

    `entries` maps a key to (thumbnail, measurements, pure controls, camera). Any failure
    means the pure automatic: learning never keeps a session from opening.
    """
    try:
        found = _learned_model(db_path)
        keys = [key for members in groups_keys for key in members if key in entries]
        if found is None or not keys:
            return None, {}
        version, model = found
        measures = [learning.clean_measures(entries[k][1]) for k in keys]
        deltas = model.predict(measures, [entries[k][3] or "" for k in keys])
        row_of = {key: row for row, key in enumerate(keys)}
        lit = [bool(m.get("subject") or m.get("lit50")) for m in measures]
        for members in groups_keys:
            rows = [row_of[k] for k in members if k in row_of and lit[row_of[k]]]
            if rows:
                deltas[rows] = learning.coherent(deltas[rows], [measures[i] for i in rows])

        def one(key):
            thumb, measured, pure, _ = entries[key]
            if cancel is not None and cancel.is_set():  # F47: the caller stops right after
                return pure, {}
            return _with_change(thumb, pure, deltas[row_of[key]], measured.get("iso"))

        changed = [k for k in keys if deltas[row_of[k]].any()]
        return version, {
            key: (controls, added)
            for key, (controls, added) in zip(changed, _parallel(one, changed), strict=True)
            if any(added.values())
        }
    except Exception as exc:  # noqa: BLE001 - the pure automatic is always good enough
        applog.log_event("aprendizado_falhou", erro=type(exc).__name__)
        return None, {}


# F09-END


def create_session(
    db_path,
    source_dir,
    *,
    detector=None,
    sample_seed=42,
    prefer_raw=False,
    members=None,
    mode="pasta",
    progress=None,
    cancel=None,
    incomplete=False,
    learn=True,
):
    """C2 (ABERTURA): `progress(etapa, feitas, total, nome)`; `cancel` stops with OpenCancelled.

    Every file used is read once; thumbnails, measures, groups, proposals and alerts are all
    computed before the database is touched, and the writing transaction only inserts.
    With `learn` (F09) the learned change goes on top of the automatic edit; the base kept
    stays the pure one.
    """
    # ABERTURA-BEGIN
    validate_outside_source(db_path, source_dir)
    source_root = Path(source_dir).resolve(strict=True)
    from .selection import validate_members

    if mode not in ("pasta", "arquivos"):
        raise ValueError("Escolha uma pasta ou fotos.")
    if members is not None:
        members = validate_members(source_root, members)
        if not members:
            raise opening.OpenCancelled()
    session_id = "s_" + secrets.token_hex(8)
    report = opening.reporter(progress)
    _THUMBS.clear()  # F47: what another session kept never adds to this opening's memory
    # FACES-BEGIN: searched on the picture of the one reading each photo already has
    active_detector = alerts.YuNetFaceDetector() if detector is None else detector
    faces_by = {}

    def read_photo(data, item):
        def find(picture):
            faces_by[item["path"]] = alerts.find_faces(picture, active_detector)

        if not getattr(active_detector, "available", True):
            return opening.thumbnail_and_measure(data, item)
        return opening.thumbnail_and_measure(data, item, find)

    # FACES-END
    checked = {}  # F84: (size, mtime_ns) of what was read for its checksum
    manifest, values = opening.gather(
        source_root,
        session_id,
        prefer_raw,
        read_photo,
        progress=report,
        cancel=cancel,
        members=members,
        stamps=checked,
    )
    used = {n: values[n] for n in manifest["selected"] if values.get(n) is not None}
    report("separando", 0, 1, None)
    gdoc = groups.build(manifest, source_root, measured={n: v[1] for n, v in used.items()})
    report("separando", 1, 1, None)
    opening.stop_if(cancel)
    known = {item["path"]: item for item in manifest["items"]}
    all_errors = {**manifest["errors"], **gdoc["errors"]}
    thumbs = {n: v[0] for n, v in used.items()}
    measured_by = {}  # F09: what each proposal was made from
    edited = _edit_all(gdoc, thumbs, active_detector, report, cancel, measured_by)
    engine = learning.engine_id()  # F09
    version, learned = None, {}
    if learn:
        feats = gdoc["features"]
        version, learned = _learned_edits(
            db_path,
            [[m for m in grp["members"] if m in edited] for grp in gdoc["groups"]],
            {
                name: (thumbs[name], measured_by[name], edited[name][0], known[name].get("camera"))
                for name in edited
                if name in feats and name in known
            },
            cancel,
        )
    small_jpegs = opening.count_small_jpegs(source_root, manifest["pairs"], edited, cancel)
    opening.stop_if(cancel)

    conn = _open_db(db_path)
    rev_session = ReviewSession(conn, db_path, session_id, detector=active_detector)
    # ABERTURA-END
    now = _now_iso()
    initial_timer = dict.fromkeys(STEPS, 0.0)

    try:
        with conn:
            conn.execute(
                "INSERT INTO sessions "
                "(id, source_dir, sample_seed, active_seconds_json, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    session_id,
                    str(source_root),
                    int(sample_seed),
                    json.dumps(initial_timer, sort_keys=True),
                    now,
                ),
            )

            conn.execute("UPDATE sessions SET source_mode = ? WHERE id = ?", (mode, session_id))
            if small_jpegs:  # AVISO-JPG
                conn.execute("INSERT INTO entry_notices VALUES (?, ?)", (session_id, small_jpegs))
            _write_place(conn, session_id)  # F33: a new session is the last one used
            if incomplete:  # F34: hidden until a restore puts its decisions in
                conn.execute(
                    "UPDATE library SET incomplete = 1 WHERE session_id = ?", (session_id,)
                )
            frozen = (
                members
                if members is not None
                else sorted({item["path"] for item in manifest["items"]} | set(manifest["errors"]))
            )
            conn.executemany(
                "INSERT INTO session_members VALUES (?, ?, ?)",
                [(session_id, i, name) for i, name in enumerate(frozen)],
            )

            for g_pos, grp in enumerate(gdoc["groups"]):
                gid = grp["id"]
                valid_members = []  # ABERTURA: everything was computed before the transaction
                for rel_path in grp["members"]:
                    if rel_path in known and rel_path in edited:
                        valid_members.append(known[rel_path])
                    else:
                        all_errors[rel_path] = "falha de leitura"

                if not valid_members:
                    continue

                ref_item = next(
                    (it for it in valid_members if it["path"] == grp["typical"]),
                    valid_members[0],
                )
                conn.execute(
                    "INSERT INTO groups "
                    "(id, session_id, position, camera_label, reference_source_id) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        gid,
                        session_id,
                        g_pos,
                        _camera_label_for([it.get("camera") for it in valid_members]),
                        ref_item["id"],
                    ),
                )

                for m_pos, item in enumerate(valid_members):
                    rel_path = item["path"]
                    photo_iso = gdoc["features"][rel_path].get("iso")
                    norm_controls, alert_names, detector_status = edited[rel_path]  # ABERTURA
                    conn.execute(
                        "INSERT INTO sources "
                        "(id, session_id, rel_path, sha256, kind, camera, capture, iso, readable, "
                        "error_reason, group_id, position, is_exception, exception_reason, "
                        "in_sample, alerts_json, detector_status, current_revision_id, "
                        "check_size, check_mtime_ns) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, NULL, ?, ?, 0, NULL, 0, ?, ?, NULL, "
                        "?, ?)",
                        (
                            item["id"],
                            session_id,
                            rel_path,
                            item["sha256"],
                            item["kind"],
                            item.get("camera") or "",
                            item.get("capture") or "",
                            photo_iso,
                            gid,
                            m_pos,
                            json.dumps(alert_names, ensure_ascii=False),
                            detector_status,
                            *checked.get(rel_path, (None, None)),
                        ),
                    )
                    pure_controls = norm_controls  # F09
                    norm_controls, added = learned.get(rel_path, (pure_controls, None))
                    rev_id = rev_session._insert_revision(item["id"], norm_controls, "automática")
                    if added:
                        learnstore.record_applied(
                            conn, rev_id, item["id"], session_id, added, version, "perfil"
                        )
                    conn.execute(
                        "UPDATE sources SET current_revision_id = ? WHERE id = ?",
                        (rev_id, item["id"]),
                    )
                    learnstore.save_base(  # F09: all or nothing, with the session
                        conn,
                        item["id"],
                        session_id,
                        item["sha256"],
                        engine,
                        learning.clean_measures(measured_by[rel_path]),
                        learning.controls6(pure_controls),
                    )

                rev_session._refresh_group_sample(gid, int(sample_seed))

            for rel_path, found in faces_by.items():  # FACES
                if rel_path in edited and rel_path in known:
                    item = known[rel_path]
                    rev_session._save_faces(item["id"], item["sha256"], found)

            for e_pos, (rel_path, reason) in enumerate(sorted(all_errors.items())):
                err_hash = hashlib.sha256(
                    json.dumps([session_id, rel_path, "err"]).encode("utf-8")
                ).hexdigest()
                err_id = f"err_{err_hash[:16]}"
                suffix = Path(rel_path).suffix.lower()
                kind = "nef" if suffix == ".nef" else "jpeg"
                conn.execute(
                    "INSERT INTO sources "
                    "(id, session_id, rel_path, sha256, kind, camera, capture, readable, "
                    "error_reason, group_id, position, is_exception, exception_reason, "
                    "in_sample, alerts_json, detector_status, current_revision_id) "
                    "VALUES (?, ?, ?, '', ?, '', '', 0, ?, NULL, ?, 0, NULL, 0, ?, 'indisponivel', NULL)",
                    (
                        err_id,
                        session_id,
                        rel_path,
                        kind,
                        reason,
                        e_pos,
                        json.dumps([alerts.ALERT_READ_FAILURE], ensure_ascii=False),
                    ),
                )
            opening.stop_if(cancel)  # F47: stopped here, the whole session is rolled back
    except Exception:
        conn.close()
        raise

    # ABERTURA-BEGIN: C3, the thumbnails just computed serve the first alerts and proposals
    rev_session.remember_thumbnails(
        {known[n]["id"]: thumbs[n] for n in edited if n in known and n in thumbs}
    )
    # ABERTURA-END
    return rev_session


# ABERTURA-BEGIN
OpenCancelled = opening.OpenCancelled


def _edit_all(gdoc, thumbs, detector, report, cancel, measured_out=None):
    """'editando': {name: (controls, alert names, detector status)} of every measured photo.

    The same steps as `_automatic_proposals` plus the alerts, spread over a pool of threads:
    the first proposal of each photo, then, once its whole group has one, the smoothing of the
    group and the final fit and alerts of each photo. Pure functions: any order gives the same.
    """
    feats = gdoc["features"]
    members = {g["id"]: [m for m in g["members"] if m in thumbs] for g in gdoc["groups"]}
    total = sum(len(ms) for ms in members.values())
    first, edited, left, halves = {}, {}, {gid: len(ms) for gid, ms in members.items()}, 0
    report("editando", 0, total, None)
    with ThreadPoolExecutor(opening.workers(), thread_name_prefix="abertura") as pool:
        running = {}
        for grp in gdoc["groups"]:
            for name in members[grp["id"]]:
                job = pool.submit(_first_proposal, thumbs[name], feats[name], detector)
                running[job] = (grp, name, True)
        try:
            while running:
                finished, _ = futures_wait(running, return_when=FIRST_COMPLETED)
                for job in finished:
                    opening.stop_if(cancel)
                    grp, name, is_first = running.pop(job)
                    if not is_first:
                        edited[name] = job.result()
                    else:
                        first[name] = job.result()
                        left[grp["id"]] -= 1
                        if not left[grp["id"]]:
                            running.update(
                                _smooth_group(pool, grp, members, first, thumbs, detector)
                            )
                    halves += 1
                    report("editando", halves // 2, total, PurePosixPath(name).name)
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    if measured_out is not None:  # F09
        measured_out.update({name: value[0] for name, value in first.items()})
    return edited


def _smooth_group(pool, grp, members, first, thumbs, detector):
    """Smooth one light group (F22) and start the final fit and alerts of its photos."""
    names = members[grp["id"]]
    isolated = [n for n in grp["exceptions"] if n in names]
    proposals = {n: first[n][1] for n in names}
    resolved = tone.resolve(proposals, isolated, features={n: first[n][0] for n in names})
    return {
        pool.submit(_photo_outcome, thumbs[n], resolved[n], first[n][0], detector): (grp, n, False)
        for n in names
    }


# ABERTURA-END


def load_session(db_path, session_id=None, *, detector=None, progress=None, cancel=None):
    db_file = Path(db_path).absolute()
    if not db_file.exists() or inventory.linked(db_file):
        raise ValueError("Banco de sessão inválido")
    conn = _open_db(db_file)
    try:
        if session_id is None:
            row = conn.execute(LATEST_SQL).fetchone()  # F33: last used, never an incomplete one
        else:
            row = conn.execute("SELECT id FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if row is not None and _is_incomplete(conn, session_id):  # F34
                row = None
        if row is None:
            raise ValueError("Sessão não encontrada")
        opened = ReviewSession(conn, db_file, row["id"], detector=detector)
    except Exception:
        conn.close()
        raise
    try:  # L05: photos that failed to read get another chance; never a reason not to open
        opening.stop_if(cancel)
        try:
            opened.verify_sources(progress=progress, cancel=cancel)
            opened._retry_on_open(cancel=cancel)
        except OpenCancelled:
            raise
        except Exception:  # noqa: BLE001, S110 - the session opens as it was
            pass
        opening.stop_if(cancel)
    except BaseException:  # F33: cancelled: nothing stays open
        opened.close()
        raise
    return opened


# F33-BEGIN: the list of sessions, without opening any of them or reading a photo
LATEST_SQL = (
    "SELECT s.id FROM sessions s LEFT JOIN library l ON l.session_id = s.id "
    "WHERE COALESCE(l.incomplete, 0) = 0 "
    "ORDER BY COALESCE(l.last_used_at, s.created_at) DESC, s.created_at DESC, s.rowid DESC "
    "LIMIT 1"
)
SESSION_NOT_FOUND_TEXT = "Este ensaio não foi encontrado."
BAD_PLACE_TEXT = "Não foi possível guardar onde você parou."
SITUATION_DEADLINE = 2.0  # seconds, for the whole list: a disk that does not answer waits no more
_PROBES = {}  # folder -> (thread, names asked, answer): one pending question per folder
_PROBE_LOCK = threading.Lock()


class SessionNotFound(ValueError):
    pass


def _now_exact():
    return datetime.now(UTC).isoformat(timespec="microseconds")


def _write_place(conn, session_id, step=None, photo_id=None):
    """Mark the session as used now and, with `step`, where she stopped (inside a transaction)."""
    if step is None:
        conn.execute(
            "UPDATE library SET last_used_at = ? WHERE session_id = ?", (_now_exact(), session_id)
        )
        return
    if step not in STEPS or not (photo_id is None or isinstance(photo_id, str)):
        raise ReviewRefused(BAD_PLACE_TEXT)
    if photo_id is not None:
        found = conn.execute(
            "SELECT 1 FROM sources WHERE session_id = ? AND id = ?", (session_id, photo_id)
        ).fetchone()
        if found is None:
            raise ReviewRefused(FOREIGN_IDS_TEXT)
    conn.execute(
        "UPDATE library SET last_used_at = ?, step = ?, photo_id = ? WHERE session_id = ?",
        (_now_exact(), step, photo_id, session_id),
    )


@contextmanager
def _library_db(db_path):
    """A short connection of its own; None when there is no database (none is created)."""
    db_file = Path(db_path).absolute()
    if not db_file.exists():
        yield None
        return
    if inventory.linked(db_file):
        raise ValueError("Banco de sessão inválido")
    conn = _open_db(db_file)
    try:
        yield conn
    finally:
        conn.close()


def _known_session(conn, session_id):
    found = (
        conn is not None
        and conn.execute(
            "SELECT 1 FROM library WHERE session_id = ? AND incomplete = 0", (session_id,)
        ).fetchone()
    )
    if not found:
        raise SessionNotFound(SESSION_NOT_FOUND_TEXT)


def check_session(db_path, session_id):
    """SessionNotFound unless this session is in the list (an incomplete one is not)."""
    with _library_db(db_path) as conn:
        _known_session(conn, session_id)


def latest_session_id(db_path):
    with _library_db(db_path) as conn:
        row = None if conn is None else conn.execute(LATEST_SQL).fetchone()
    if row is None:
        raise SessionNotFound(SESSION_NOT_FOUND_TEXT)
    return row["id"]


# F34-BEGIN
def _is_incomplete(conn, session_id):
    """True while a restore has not put the decisions in: not to be opened."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'library'").fetchone():
        return False
    return bool(
        conn.execute(
            "SELECT 1 FROM library WHERE session_id = ? AND incomplete = 1", (session_id,)
        ).fetchone()
    )


def _copy_block(row):
    if row is None or row["copy_at"] is None:
        return None
    return {
        "em": row["copy_at"],
        "arquivo": row["copy_name"],
        "pasta": row["copy_dir"],
        "mudou_depois": row["changes"] > row["copy_changes"],
    }


def copy_info(db_path, session_id):
    """The last finished copy of a listed session, or None; opens no photo."""
    with _library_db(db_path) as conn:
        _known_session(conn, session_id)
        row = conn.execute("SELECT * FROM library WHERE session_id = ?", (session_id,)).fetchone()
    return _copy_block(row)


# F34-END


def set_library_hidden(db_path, session_id, hidden):
    if not isinstance(hidden, bool):
        raise ReviewRefused(BAD_REQUEST_TEXT)
    with _library_db(db_path) as conn:
        _known_session(conn, session_id)
        with conn:
            conn.execute(
                "UPDATE library SET hidden = ? WHERE session_id = ?", (int(hidden), session_id)
            )


def set_library_place(db_path, session_id, step, photo_id):
    """Where she stopped, for a session that is not open."""
    if step is None:
        raise ReviewRefused(BAD_PLACE_TEXT)
    with _library_db(db_path) as conn:
        _known_session(conn, session_id)
        with conn:
            _write_place(conn, session_id, step, photo_id)


def _folder_names(source_dir):
    """(name of the folder, name of the folder that holds it): never the whole path."""
    network = str(source_dir).startswith(("\\\\", "//"))
    folder = PureWindowsPath(source_dir) if network else Path(source_dir)
    parent = folder.parent
    if not network:
        return folder.name or folder.drive, parent.name or parent.drive
    share = folder.drive.rsplit("\\", 1)[-1]  # never the server
    if not folder.name:
        return share, ""
    return folder.name, parent.name or share


def _library_entries(conn, wanted=None):
    """[(item without situation, folder, sample of file names)], last used first.

    `wanted(folder, total)` picks the sessions before anything of theirs is read (no sample).
    """
    entries = []
    rows = conn.execute(
        "SELECT s.id, s.source_dir, s.source_mode, l.*, "
        "(SELECT COUNT(*) FROM session_members m WHERE m.session_id = s.id) AS total "
        "FROM library l JOIN sessions s ON s.id = l.session_id WHERE l.incomplete = 0 "
        "ORDER BY l.last_used_at DESC, s.created_at DESC, s.rowid DESC"
    ).fetchall()
    for row in rows:
        if wanted is not None and not wanted(row["source_dir"], row["total"]):
            continue
        name, place = _folder_names(row["source_dir"])
        sample = (
            []
            if wanted is not None
            else [
                r[0]
                for r in conn.execute(
                    "SELECT rel_path FROM sources WHERE session_id = ? AND readable = 1 "
                    "ORDER BY rel_path ASC LIMIT ?",
                    (row["id"], ORIGIN_SAMPLE),
                )
            ]
        )
        item = {
            "id": row["id"],
            "nome": name,
            "local": place,
            "total": row["total"],
            "modo": row["source_mode"],
            "ultimo_uso": row["last_used_at"],
            "salvo_em": row["saved_at"],
            "etapa": row["step"],
            "foto": row["photo_id"],
            "oculto": bool(row["hidden"]),
        }
        entries.append((item, row["source_dir"], sample))
    return entries


def _folder_answer(folder, names):
    """The names of the sample that are files, or None when the folder is not there."""
    try:
        if not os.path.isdir(folder):
            return None
        return frozenset(n for n in names if os.path.isfile(os.path.join(folder, n)))
    except (OSError, ValueError):
        return None


def _probe(folder, names, answer):
    try:
        answer.append(_folder_answer(folder, names))
    finally:
        with _PROBE_LOCK:
            pending = _PROBES.get(folder)
            if pending is not None and pending[2] is answer:
                del _PROBES[folder]


def _situations(entries):
    """disponivel / localizar / sem_resposta of each entry, in SITUATION_DEADLINE in all."""
    wanted = {}
    for _, folder, sample in entries:
        wanted.setdefault(folder, set()).update(sample)
    asked = {}
    with _PROBE_LOCK:
        for folder, names in wanted.items():
            pending = _PROBES.get(folder)
            if pending is None:
                answer = []
                thread = threading.Thread(
                    target=_probe, args=(folder, frozenset(names), answer), daemon=True
                )
                pending = _PROBES[folder] = (thread, frozenset(names), answer)
                thread.start()
            asked[folder] = pending
    deadline = time.monotonic() + SITUATION_DEADLINE
    # hidden ones are waited for last: they never take the time of the ones on the screen
    for item, folder, _ in sorted(entries, key=lambda e: e[0]["oculto"]):
        asked[folder][0].join(max(0.0, deadline - time.monotonic()))
    result = []
    for item, folder, sample in entries:
        _, names, answer = asked[folder]
        if not answer or (answer[0] is not None and not set(sample) <= names):
            situation = "sem_resposta"
        elif answer[0] is not None and (not sample or answer[0].intersection(sample)):
            situation = "disponivel"
        else:
            situation = "localizar"
        result.append({**item, "situacao": situation})
    return result


def list_library(db_path):
    """Every session, last used first; opens none, reads no photo, shows no path."""
    with _library_db(db_path) as conn:
        entries = [] if conn is None else _library_entries(conn)
    return _situations(entries)  # the disks are asked with the database already closed


def find_same_scope(db_path, root, members):
    """The last used session of this very folder and this very set of photos, or None."""
    wanted_root = os.path.normcase(str(Path(root).resolve()))
    wanted = set(members)
    with _library_db(db_path) as conn:
        if conn is None:
            return None

        def same(folder, total):
            return os.path.normcase(folder) == wanted_root and total == len(wanted)

        for item, _, _ in _library_entries(conn, same):
            names = {
                r[0]
                for r in conn.execute(
                    "SELECT rel_path FROM session_members WHERE session_id = ?", (item["id"],)
                )
            }
            if names == wanted:  # the folder was just chosen: it is there
                return {**item, "situacao": "disponivel"}
    return None


# F33-END
