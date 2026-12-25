"""F12 write queue: several rehearsals, one at a time, with a summary for when the user is back.

The queue uses only the existing export path (`export.run_export_multi`): photos not left out, of the
current revision, same safety steps. It has its own SQLite connections on the session database
(the database is opened and migrated by the sessions, never here). Texts for the user are plain
Portuguese without paths; logs carry counts only.
"""

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import contextmanager, suppress
from datetime import datetime
from pathlib import Path

from . import applog, export, power
from .preview import _deepest_existing

THREAD_NAME = "fotolote-queue"
GIB = 1024**3
MIN_FREE_DISK = GIB
MIN_FREE_MEMORY = GIB
MEMORY_WAIT_SECONDS = 30
MEMORY_ATTEMPTS = 10
RETRY_LIMIT = 1
FINISHED_LIMIT = 20
PROGRESS_TTL = 2.0
ACTIVE_STATES = ("aguardando", "gravando")
DONE_STATES = ("pronta", "parou", "cancelada")

REASON_FULL = "O disco de destino ficou cheio."
REASON_GONE = "O pen drive ou o disco de destino foi removido."
REASON_NO_ROOM = "Não há espaço livre suficiente no destino."
REASON_MEMORY = "O computador estava com pouca memória livre."
REASON_BUSY = "Este ensaio estava sendo gravado pela tela."
REASON_UNEXPECTED = "Houve um problema inesperado ao gravar."
REASON_SESSION = "Este ensaio não foi encontrado."
REASON_NO_PHOTOS = "Este ensaio não tem mais fotos para gravar."
PENDENCY = {
    REASON_FULL: ("Libere espaço no destino e clique em Tentar de novo.", "retry"),
    REASON_GONE: ("Reconecte o pen drive ou o disco e clique em Tentar de novo.", "retry"),
    REASON_NO_ROOM: (
        "Libere espaço ou escolha outro destino e clique em Tentar de novo.",
        "retry",
    ),
    REASON_MEMORY: ("Feche outros programas e clique em Tentar de novo.", "retry"),
    REASON_BUSY: ("Termine a gravação na tela e clique em Tentar de novo.", "retry"),
    REASON_UNEXPECTED: (
        "Clique em Tentar de novo. Se continuar, crie o pacote de diagnóstico.",
        "retry",
    ),
    REASON_SESSION: ("Abra o programa de novo e confira se o ensaio ainda existe.", "abrir"),
    REASON_NO_PHOTOS: (
        "Nenhuma foto para gravar. Em 2. Editar as fotos, use Voltar a gravar nas que você quer.",
        "abrir",
    ),
}
DEFAULT_PENDENCY = ("Confira o destino e clique em Tentar de novo.", "retry")
PAUSE_REASONS = {
    export.PAUSE_FULL: REASON_FULL,
    export.PAUSE_GONE: REASON_GONE,
    export.PAUSE_LEASE: REASON_BUSY,
}
NOTICE_DISK = (
    "O espaço livre no disco do programa está acabando. Libere espaço e comece a fila de novo."
)
NOTICE_DB = "Não foi possível acessar o banco de dados do programa. Tente começar a fila de novo."
NOTICE_UNKNOWN = "A fila parou por um problema inesperado. Tente começar a fila de novo."


REASON_NOTHING_WRITTEN = (
    "Nenhuma foto pôde ser gravada nesta pasta. Abra o ensaio para ver o motivo "
    "ou escolha outra pasta."
)


class QueueError(ValueError):
    """Refusal with a plain-Portuguese message that never includes paths."""


class QueueNotFound(QueueError):
    """The entry does not exist (HTTP 404)."""


def _now_iso():
    return datetime.now().isoformat(timespec="seconds")


def _iso(epoch):
    return datetime.fromtimestamp(epoch).isoformat(timespec="seconds")


def _epoch(iso):
    return datetime.fromisoformat(iso).timestamp()


def _plural(count, singular, plural):
    return f"{count} {singular if count == 1 else plural}"


# --------------------------------------------------------------------- system readings


def parse_vm_stat(text):
    """Free + inactive + speculative bytes from `vm_stat` output, or None."""
    size = re.search(r"page size of (\d+) bytes", text or "")
    pages = {}
    for key in ("free", "inactive", "speculative"):
        found = re.search(rf"Pages {key}:\s+(\d+)\.", text or "")
        if found:
            pages[key] = int(found.group(1))
    if not size or "free" not in pages:
        return None
    return sum(pages.values()) * int(size.group(1))


def _run_vm_stat(command):
    return subprocess.run(command, capture_output=True, text=True, timeout=5, check=True).stdout


def _windows_free_memory():
    import ctypes

    class Status(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = Status()
    status.dwLength = ctypes.sizeof(Status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return int(status.ullAvailPhys)


def free_memory(platform=None, *, sysconf=None, run=None, win_status=None):
    """Free physical memory in bytes; None when it cannot be read (the queue then goes on)."""
    platform = sys.platform if platform is None else platform
    try:
        if platform == "win32":
            return (win_status or _windows_free_memory)()
        if platform.startswith("linux"):
            read = sysconf or os.sysconf
            return int(read("SC_AVPHYS_PAGES")) * int(read("SC_PAGE_SIZE"))
        if platform == "darwin":
            return parse_vm_stat((run or _run_vm_stat)(["vm_stat"]))
    except Exception:  # noqa: BLE001 - any failure means "unknown"
        return None
    return None


def free_disk(path):
    """Free bytes of the volume holding `path` (nearest existing folder); None if unknown."""
    try:
        return int(shutil.disk_usage(_deepest_existing(Path(path))).free)
    except OSError:
        return None


# ------------------------------------------------------------------------------- store


class QueueStore:
    """Persistent queue entries and state on the session database (own short connections)."""

    def __init__(self, db_path):
        self.db_path = Path(db_path).absolute()

    @contextmanager
    def _connect(self, write=False):
        if not self.db_path.exists():
            if write:  # no database yet: there is no entry to change
                raise QueueNotFound("Este ensaio não está na fila.")
            yield None
            return
        conn = sqlite3.connect(str(self.db_path), timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 10000")
        try:
            tables = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='queue_entries'"
            ).fetchone()
            if tables is None:
                if write:
                    raise QueueError("O banco do programa ainda não está pronto para a fila.")
                yield None
                return
            if write:
                conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                if write:
                    conn.execute("ROLLBACK")
                raise
            else:
                if write:
                    conn.execute("COMMIT")
        finally:
            conn.close()

    @staticmethod
    def _entry(row):
        entry = dict(row)
        entry["lines"] = json.loads(entry.pop("lines_json"))
        return entry

    # -- reading
    def get(self, entry_id):
        with self._connect() as conn:
            if conn is None:
                return None
            row = conn.execute("SELECT * FROM queue_entries WHERE id = ?", (entry_id,)).fetchone()
            return self._entry(row) if row else None

    def all_entries(self):
        with self._connect() as conn:
            if conn is None:
                return []
            rows = conn.execute("SELECT * FROM queue_entries ORDER BY id ASC").fetchall()
            return [self._entry(r) for r in rows]

    @staticmethod
    def _waiting_order(entries):
        waiting = [e for e in entries if e["state"] == "aguardando"]
        return sorted(waiting, key=lambda e: (-e["priority"], e["position"], e["id"]))

    def list_entries(self):
        """Contract order: running, waiting by priority/position, then the 20 newest finished."""
        entries = self.all_entries()
        running = sorted((e for e in entries if e["state"] == "gravando"), key=lambda e: e["id"])
        done = sorted(
            (e for e in entries if e["state"] in DONE_STATES),
            key=lambda e: (e["finished_at"] or "", e["id"]),
            reverse=True,
        )
        return running + self._waiting_order(entries) + done[:FINISHED_LIMIT]

    def next_waiting(self):
        waiting = self._waiting_order(self.all_entries())
        return waiting[0] if waiting else None

    # -- validation shared by add and retry
    def _check_free(self, conn, session_id, dests, ignore_id=None):
        rows = conn.execute(
            "SELECT id, session_id, lines_json FROM queue_entries WHERE state IN (?, ?)",
            ACTIVE_STATES,
        ).fetchall()
        for row in rows:
            if row["id"] == ignore_id:
                continue
            if row["session_id"] == session_id:
                raise QueueError("Este ensaio já está na fila.")
            for line in json.loads(row["lines_json"]):
                if any(export._related(line["dest"], dest) for dest in dests):
                    raise QueueError(
                        "Uma das pastas já será usada por outro ensaio da fila. "
                        "Escolha outra pasta."
                    )

    # -- writing
    def add(self, rev, lines, copyright=None, creator=None, *, priority=0, disk_usage=None):
        """Validate and enqueue one rehearsal. Returns the stored entry."""
        if not isinstance(lines, list | tuple) or not lines:
            raise export.ExportError(f"Escolha de 1 a {export.MAX_DESTINATIONS} destinos.")
        for line in lines:
            if not os.path.isabs(str(line.get("dest", ""))):
                raise export.ExportError("Informe o caminho completo da pasta de destino.")
        if not export.build_plan(rev)["items"]:
            raise QueueError(
                "Este ensaio não tem foto para gravar: todas ficaram de fora ou não puderam ser lidas."
            )
        copyright_text, creator_text = export._clean_texts(copyright, creator)
        result = export.estimate_multi(
            rev, list(lines), copyright=copyright_text, creator=creator_text, disk_usage=disk_usage
        )
        if result["error"]:
            raise export.ExportError(result["error"])
        stored = [
            {"dest": row["dest"], "profile": line["profile"], "color_space": line["color_space"]}
            for row, line in zip(result["destinos"], lines, strict=True)
        ]
        with self._connect(write=True) as conn:
            self._check_free(conn, rev.session_id, [line["dest"] for line in stored])
            top = conn.execute("SELECT COALESCE(MAX(position), 0) FROM queue_entries").fetchone()[0]
            cur = conn.execute(
                "INSERT INTO queue_entries (session_id, lines_json, copyright, creator, priority, "
                "position, state, attempts, created_at) VALUES (?, ?, ?, ?, ?, ?, 'aguardando', 0, ?)",
                (
                    rev.session_id,
                    json.dumps(stored, ensure_ascii=False),
                    copyright_text,
                    creator_text,
                    int(priority),
                    top + 1,
                    _now_iso(),
                ),
            )
            entry_id = cur.lastrowid
        return self.get(entry_id)

    def _require(self, conn, entry_id):
        row = conn.execute("SELECT * FROM queue_entries WHERE id = ?", (entry_id,)).fetchone()
        if row is None:
            raise QueueNotFound("Este ensaio não está na fila.")
        return row

    @staticmethod
    def _top_position(conn):
        return (
            conn.execute("SELECT COALESCE(MIN(position), 0) FROM queue_entries").fetchone()[0] - 1
        )

    def claim(self, entry_id):
        """Waiting -> running, atomically. None when it is no longer waiting."""
        with self._connect(write=True) as conn:
            row = conn.execute("SELECT * FROM queue_entries WHERE id = ?", (entry_id,)).fetchone()
            if row is None or row["state"] != "aguardando":
                return None
            conn.execute(
                "UPDATE queue_entries SET state = 'gravando', reason = NULL, attempts = 0, "
                "started_at = COALESCE(started_at, ?), finished_at = NULL WHERE id = ?",
                (_now_iso(), entry_id),
            )
        return self.get(entry_id)

    def mark_running(self, entry_id):
        with self._connect(write=True) as conn:
            self._require(conn, entry_id)
            conn.execute(
                "UPDATE queue_entries SET state = 'gravando', "
                "started_at = COALESCE(started_at, ?) WHERE id = ?",
                (_now_iso(), entry_id),
            )

    def bump_attempts(self, entry_id):
        with self._connect(write=True) as conn:
            conn.execute(
                "UPDATE queue_entries SET attempts = attempts + 1 WHERE id = ?", (entry_id,)
            )
            row = conn.execute(
                "SELECT attempts FROM queue_entries WHERE id = ?", (entry_id,)
            ).fetchone()
            return int(row[0]) if row else 0

    def finish(self, entry_id, state, reason=None):
        with self._connect(write=True) as conn:
            self._require(conn, entry_id)
            conn.execute(
                "UPDATE queue_entries SET state = ?, reason = ?, finished_at = ? WHERE id = ?",
                (state, reason, _now_iso(), entry_id),
            )

    def requeue_top(self, entry_id):
        with self._connect(write=True) as conn:
            self._require(conn, entry_id)
            conn.execute(
                "UPDATE queue_entries SET state = 'aguardando', reason = NULL, finished_at = NULL, "
                "position = ? WHERE id = ?",
                (self._top_position(conn), entry_id),
            )

    def move(self, entry_id, direction):
        with self._connect(write=True) as conn:
            row = self._require(conn, entry_id)
            if direction not in ("subir", "descer"):
                raise QueueError("Direção inválida.")
            if row["state"] != "aguardando":
                raise QueueError("Só dá para mudar a ordem de ensaios que estão esperando.")
            rows = conn.execute("SELECT * FROM queue_entries WHERE state = 'aguardando'").fetchall()
            ordered = sorted(rows, key=lambda r: (-r["priority"], r["position"], r["id"]))
            index = next(i for i, r in enumerate(ordered) if r["id"] == entry_id)
            other = index - 1 if direction == "subir" else index + 1
            if not 0 <= other < len(ordered):
                return
            first, second = ordered[index], ordered[other]
            for target, source in ((first, second), (second, first)):
                conn.execute(
                    "UPDATE queue_entries SET priority = ?, position = ? WHERE id = ?",
                    (source["priority"], source["position"], target["id"]),
                )

    def remove(self, entry_id):
        with self._connect(write=True) as conn:
            row = self._require(conn, entry_id)
            if row["state"] == "gravando":
                raise QueueError("Pause a fila antes de tirar este ensaio.")
            conn.execute("DELETE FROM queue_entries WHERE id = ?", (entry_id,))

    def retry(self, entry_id):
        with self._connect(write=True) as conn:
            row = self._require(conn, entry_id)
            if row["state"] not in ("parou", "cancelada"):
                raise QueueError("Só dá para tentar de novo um ensaio que parou ou foi cancelado.")
            dests = [line["dest"] for line in json.loads(row["lines_json"])]
            self._check_free(conn, row["session_id"], dests, ignore_id=entry_id)
            conn.execute(
                "UPDATE queue_entries SET state = 'aguardando', reason = NULL, attempts = 0, "
                "finished_at = NULL, position = ? WHERE id = ?",
                (self._top_position(conn), entry_id),
            )

    def recover(self):
        """After a crash: running entries wait again on top. Returns their ids in order."""
        with self._connect() as probe:
            if probe is None:
                return []
        with self._connect(write=True) as conn:
            rows = conn.execute(
                "SELECT id FROM queue_entries WHERE state = 'gravando' ORDER BY position, id"
            ).fetchall()
            ids = [r["id"] for r in rows]
            for entry_id in reversed(ids):
                conn.execute(
                    "UPDATE queue_entries SET state = 'aguardando', reason = NULL, position = ? "
                    "WHERE id = ?",
                    (self._top_position(conn), entry_id),
                )
            return ids

    # -- queue state (single row)
    def _state_row(self, conn):
        conn.execute("INSERT OR IGNORE INTO queue_state (id, keep_awake) VALUES (1, 0)")
        return conn.execute("SELECT * FROM queue_state WHERE id = 1").fetchone()

    def begin_run(self, keep_awake, started_iso):
        """Remember the user's choice and when this run began (`updated_at` = run start)."""
        with self._connect(write=True) as conn:
            self._state_row(conn)
            conn.execute(
                "UPDATE queue_state SET keep_awake = ?, updated_at = ? WHERE id = 1",
                (1 if keep_awake else 0, started_iso),
            )

    def get_run_started(self):
        with self._connect() as conn:
            row = (
                conn.execute("SELECT updated_at FROM queue_state WHERE id = 1").fetchone()
                if conn
                else None
            )
            return row["updated_at"] if row else None

    def get_keep_awake(self):
        with self._connect() as conn:
            row = (
                conn.execute("SELECT keep_awake FROM queue_state WHERE id = 1").fetchone()
                if conn
                else None
            )
            return bool(row["keep_awake"]) if row else False

    def get_summary(self):
        with self._connect() as conn:
            row = (
                conn.execute("SELECT summary_json FROM queue_state WHERE id = 1").fetchone()
                if conn
                else None
            )
            return json.loads(row["summary_json"]) if row and row["summary_json"] else None

    def set_summary(self, summary):
        if summary is None and not self.db_path.exists():
            return  # nothing to dismiss
        with self._connect(write=True) as conn:
            self._state_row(conn)
            conn.execute(
                "UPDATE queue_state SET summary_json = ? WHERE id = 1",
                (json.dumps(summary, ensure_ascii=False) if summary is not None else None,),
            )


# --------------------------------------------------------------------------- reporting


def _label(profile):
    return export.PROFILES[profile]["label"]


def measure(rev, entry, *, exact):
    """Exclusive photo counts and per-destination progress of one entry."""
    _, plan = export._plan(rev)
    items = plan["items"]
    done_all = {item["source_id"] for item in items}
    failed_any = set()
    destinations = []
    for line in entry["lines"]:
        params = (line["profile"], line["color_space"], entry["copyright"], entry["creator"])
        target = Path(line["dest"])
        job = export._find_job(rev, target, params)
        rows = {}
        if job:
            rows = {(i["source_id"], i["item_key"]): i for i in rev.export_items(job["id"])}
        done, failed = set(), set()
        for item in items:
            row = rows.get((item["source_id"], export._key_for(item, *params)))
            if row is None:
                continue
            if row["state"] == "exportada" and (
                not exact or export._file_matches_cheaply(target / row["output_name"], row)
            ):
                done.add(item["source_id"])
            elif row["state"] == "falha":
                failed.add(item["source_id"])
        done_all &= done
        failed_any |= failed
        destinations.append({"line": line, "job": job, "done": len(done)})
    failed_any -= done_all
    return {
        "approved": len(items),
        "gravadas": len(done_all),
        "com_falha": len(failed_any),
        "faltando": len(items) - len(done_all) - len(failed_any),
        "nao_aprovadas": plan["pending"],
        "destinos": destinations,
    }


def _folder_name(rev):
    try:
        source_dir, _ = rev.export_plan_rows()
        return source_dir.name or "Ensaio"
    except Exception:  # noqa: BLE001 - a name is never worth a failure
        return "Ensaio"


def _pause_text(job):
    if job and job["state"] == "pausada":
        return PAUSE_REASONS.get(job["pause_reason"])
    return None


def _pendencies(entry, numbers):
    state, found = entry["state"], []
    if state in ("parou", "cancelada"):
        if state == "cancelada":
            found.append(
                {
                    "texto": "A gravação foi cancelada. Clique em Tentar de novo para continuar.",
                    "acao": "retry",
                }
            )
        else:
            text, action = PENDENCY.get(entry["reason"], DEFAULT_PENDENCY)
            found.append({"texto": text, "acao": action})
    failed, missing = numbers["com_falha"], numbers["faltando"]
    if failed:
        found.append(
            {
                "texto": (
                    f"{_plural(failed, 'foto não pôde', 'fotos não puderam')} ser gravada"
                    f"{'' if failed == 1 else 's'}. Abra o ensaio para ver "
                    f"{'qual' if failed == 1 else 'quais'}."
                ),
                "acao": "abrir",
            }
        )
    if state == "pronta" and missing:
        found.append(
            {
                "texto": (
                    f"{_plural(missing, 'foto ainda não foi', 'fotos ainda não foram')} "
                    f"gravada{'' if missing == 1 else 's'}. Abra o ensaio e grave de novo."
                ),
                "acao": "abrir",
            }
        )
    return found


def _summary_text(entry, numbers):
    folders = _plural(len(entry["lines"]), "pasta", "pastas")
    if entry["state"] == "pronta":
        verb = "gravada" if numbers["gravadas"] == 1 else "gravadas"
        return f"{_plural(numbers['gravadas'], 'foto', 'fotos')} {verb} em {folders}."
    if entry["state"] == "parou":
        return entry["reason"] or REASON_UNEXPECTED
    if entry["state"] == "cancelada":
        return f"Cancelado: {numbers['gravadas']} de {numbers['approved']} fotos já gravadas."
    return (
        f"Pausado: {numbers['gravadas']} de {numbers['approved']} fotos gravadas; "
        "continua de onde parou."
    )


def _entry_report(entry, rev):
    numbers = measure(rev, entry, exact=True)
    pendencies = _pendencies(entry, numbers)
    destinations = []
    for dest in numbers["destinos"]:
        job = dest["job"]
        destinations.append(
            {
                "rotulo": _label(dest["line"]["profile"]),
                "destino": dest["line"]["dest"],
                "estado": job["state"] if job else None,
                "feitas": dest["done"],
                "total": numbers["approved"],
                "motivo": _pause_text(job),
            }
        )
    return {
        "entrada": entry["id"],
        "sessao": entry["session_id"],
        "nome": _folder_name(rev),
        "estado": entry["state"],
        "texto": _summary_text(entry, numbers),
        "fotos": {
            "gravadas": numbers["gravadas"],
            "nao_aprovadas": numbers["nao_aprovadas"],
            "com_falha": numbers["com_falha"],
            "faltando": numbers["faltando"],
        },
        "destinos": destinations,
        "pendencias": pendencies,
    }


def _general_text(reports, notice, closed):
    ready = sum(1 for r in reports if r["estado"] == "pronta" and not r["pendencias"])
    needs = sum(1 for r in reports if r["pendencias"])
    waiting = sum(1 for r in reports if r["estado"] == "aguardando")
    parts = []
    if ready:
        parts.append(f"{_plural(ready, 'ensaio pronto', 'ensaios prontos')}.")
    if needs:
        verb = "precisa" if needs == 1 else "precisam"
        parts.append(f"{needs} {'ensaio' if needs == 1 else 'ensaios'} {verb} de você.")
    if waiting:
        verb = "ficou" if waiting == 1 else "ficaram"
        parts.append(
            f"{waiting} {'ensaio' if waiting == 1 else 'ensaios'} {verb} esperando para continuar."
        )
    if not parts:
        parts.append("Nenhum ensaio foi gravado desta vez.")
    if notice:
        parts.append(notice)
    if closed:
        parts.append("O programa foi fechado antes do fim; a fila está parada.")
    return " ".join(parts)


def build_summary(entries, get_session, *, started_epoch, now_epoch, notice=None, closed=False):
    """Summary object of the contract for the entries handled in one run."""
    reports = []
    for entry in entries:
        try:
            rev = get_session(entry["session_id"])
            reports.append(_entry_report(entry, rev))
        except Exception as exc:  # noqa: BLE001 - one unreadable entry never hides the others
            applog.log_event("queue_summary_entry_failed", error=type(exc).__name__)
    return {
        "quando": _iso(now_epoch),
        "duracao_segundos": max(0, int(now_epoch - started_epoch)),
        "texto": _general_text(reports, notice, closed),
        "ensaios": reports,
    }


# ------------------------------------------------------------------------------ runner


class QueueRunner:
    """Runs the waiting entries one at a time in a single thread (`fotolote-queue`)."""

    def __init__(
        self,
        store,
        get_session,
        *,
        export_fn=None,
        estimate=None,
        keep_awake=None,
        free_memory=free_memory,
        free_disk=free_disk,
        render=None,
        disk_usage=None,
        min_disk=MIN_FREE_DISK,
        min_memory=MIN_FREE_MEMORY,
        memory_wait_seconds=MEMORY_WAIT_SECONDS,
        memory_attempts=MEMORY_ATTEMPTS,
        retry_limit=RETRY_LIMIT,
        sleep=None,
        clock=None,
        cache_dir=None,
        progress_ttl=PROGRESS_TTL,
    ):
        self.store = store
        self._get_session = get_session
        self._export_fn = export_fn or export.run_export_multi
        self._estimate = estimate or export.estimate_multi
        self._keep = keep_awake if keep_awake is not None else power.KeepAwake()
        self._free_memory = free_memory
        self._free_disk = free_disk
        self._render = render
        self._disk_usage = disk_usage
        self._min_disk = min_disk
        self._min_memory = min_memory
        self._memory_wait = memory_wait_seconds
        self._memory_attempts = memory_attempts
        self._retry_limit = retry_limit
        self._sleep = sleep or self._interruptible_sleep
        self._clock = clock or time.time
        self._cache_dir = None if cache_dir is None else Path(cache_dir)
        self._progress_ttl = progress_ttl
        self._progress = {}
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._phase = "parada"
        self._pause = self._cancel = self._closing = False
        self._notice = None
        self._control = None
        self._current = None
        self._thread = None
        self._run_ids = []
        self._run_started = None

    # ------------------------------------------------------------------ controls
    def _interruptible_sleep(self, seconds):
        self._wake.wait(seconds)

    def start(self, keep_awake):
        with self._lock:
            if self._closing:
                raise QueueError("O programa está sendo fechado.")
            if self._phase in ("rodando", "pausando"):
                return self.snapshot()
            if self.store.next_waiting() is None:
                raise QueueError("Não há ensaios esperando na fila.")
            self._notice = None
            self._pause = self._cancel = False
            self._wake.clear()
            self._run_ids = []
            self._run_started = self._clock()
            self.store.begin_run(bool(keep_awake), _iso(self._run_started))
            self.store.set_summary(None)
            self._phase = "rodando"
            self._thread = threading.Thread(
                target=self._run, args=(bool(keep_awake),), name=THREAD_NAME, daemon=True
            )
            self._thread.start()
        return self.snapshot()

    def pause(self):
        with self._lock:
            if self._phase == "rodando":
                self._phase = "pausando"
            if self._phase == "pausando":
                self._pause = True
                if self._control is not None:
                    self._control.pause()
                self._wake.set()
        return self.snapshot()

    def cancel(self):
        with self._lock:
            if self._phase in ("rodando", "pausando"):
                self._phase = "pausando"
                self._cancel = True
                if self._control is not None:
                    self._control.cancel()
                self._wake.set()
        return self.snapshot()

    def shutdown(self, timeout=20.0):
        """Pause, wait for the thread; returns the session ids still in use (empty when done)."""
        with self._lock:
            self._closing = True
            thread = self._thread
            self._pause = True
            if self._control is not None:
                self._control.pause()
            self._wake.set()
        if thread is not None:
            thread.join(timeout)
            if thread.is_alive():
                with self._lock:
                    current = self._current
                return {current["session_id"]} if current else set()
        return set()

    def move(self, entry_id, direction):
        self.store.move(entry_id, direction)
        return self.snapshot()

    def remove(self, entry_id):
        self.store.remove(entry_id)
        return self.snapshot()

    def retry(self, entry_id):
        self.store.retry(entry_id)
        return self.snapshot()

    def dismiss_summary(self):
        self.store.set_summary(None)
        return self.snapshot()

    def add(self, rev, lines, copyright=None, creator=None):
        entry = self.store.add(rev, lines, copyright, creator, disk_usage=self._disk_usage)
        return entry

    # ------------------------------------------------------------------ recovery
    def recover(self):
        """After a crash the running entry waits again and a summary shows what was done."""
        ids = self.store.recover()
        if not ids:
            return
        started = self.store.get_run_started()
        entries = self.store.all_entries()
        done = [
            e["id"]
            for e in entries
            if e["state"] in DONE_STATES
            and e["finished_at"]
            and started
            and e["finished_at"] >= started
        ]
        self._store_summary([*done, *ids], started, closed=True)
        applog.log_event("queue_recovered", entries=len(ids))

    # ------------------------------------------------------------------ thread
    def _stop_requested(self):
        with self._lock:
            return self._pause or self._cancel

    def _run(self, want_awake):
        awake = False
        try:
            if want_awake and self._keep.available():
                self._keep.acquire()
                awake = True
            self._loop()
        except sqlite3.Error as exc:
            applog.log_event("queue_database_error", error=type(exc).__name__)
            self._notice = NOTICE_DB
        except Exception as exc:  # noqa: BLE001 - the thread must end in a known state
            applog.log_event("queue_thread_error", error=type(exc).__name__)
            self._notice = NOTICE_UNKNOWN
        finally:
            if awake:
                with suppress(Exception):
                    self._keep.release()
            with suppress(Exception):
                self.store.recover()  # nothing may stay `gravando` once this thread is gone
            self._finish_run()

    def _loop(self):
        while not self._stop_requested():
            entry = self.store.next_waiting()
            if entry is None:
                return
            if not self._disk_ok():
                self._notice = NOTICE_DISK
                return
            memory = self._wait_memory()
            if memory == "stop":
                return
            if memory == "low":
                self._remember(entry["id"])
                self.store.finish(entry["id"], "parou", REASON_MEMORY)
                applog.log_event("queue_entry_stopped", reason="memory")
                continue
            claimed = self.store.claim(entry["id"])
            if claimed is None:
                continue
            self._remember(claimed["id"])
            self._process(claimed)

    def _remember(self, entry_id):
        if entry_id not in self._run_ids:
            self._run_ids.append(entry_id)

    def _disk_ok(self):
        paths = [self.store.db_path.parent]
        if self._cache_dir is not None:
            paths.append(self._cache_dir)
        for path in paths:
            try:
                free = self._free_disk(path)
            except Exception:  # noqa: BLE001 - unknown space never blocks the queue
                free = None
            if free is not None and free < self._min_disk:
                return False
        return True

    def _wait_memory(self):
        for attempt in range(self._memory_attempts + 1):
            try:
                free = self._free_memory()
            except Exception:  # noqa: BLE001 - unknown memory never blocks the queue
                free = None
            if free is None or free >= self._min_memory:
                return "ok"
            if attempt == self._memory_attempts:
                return "low"
            applog.log_event("queue_waiting_memory", attempt=attempt + 1)
            self._sleep(self._memory_wait)
            if self._stop_requested():
                return "stop"
        return "low"

    def _guard(self, rev, entry):
        result = self._estimate(
            rev,
            entry["lines"],
            copyright=entry["copyright"],
            creator=entry["creator"],
            disk_usage=self._disk_usage,
        )
        if result["error"]:
            raise export.ExportError(result["error"])
        if not export.build_plan(rev)["items"]:
            raise export.ExportError(REASON_NO_PHOTOS)
        if any(row["photos"] and not row["fits"] for row in result["destinos"]):
            raise export.ExportError(REASON_NO_ROOM)

    def _process(self, entry):
        entry_id = entry["id"]
        try:
            rev = self._get_session(entry["session_id"])
        except Exception:  # noqa: BLE001 - the session may be gone or unreadable
            try:
                self.store.finish(entry_id, "parou", REASON_SESSION)
            except BaseException:
                with suppress(Exception):
                    self._release_claim(entry_id)
                raise
            return
        control = export.ExportControl()
        with self._lock:
            self._control, self._current = control, entry
            if self._pause:
                control.pause()
            if self._cancel:
                control.cancel()
        try:
            result = self._attempts(rev, entry, control)
            if result is not None:
                self._apply(entry_id, rev, entry, result)
        except BaseException:
            # A database error here would leave the entry `gravando` with no way out.
            with suppress(Exception):
                self._release_claim(entry_id)
            raise
        finally:
            with self._lock:
                self._control = self._current = None

    def _release_claim(self, entry_id):
        current = self.store.get(entry_id)
        if current is not None and current["state"] == "gravando":
            self.store.requeue_top(entry_id)

    def _attempts(self, rev, entry, control):
        entry_id = entry["id"]
        while True:
            attempts = self.store.bump_attempts(entry_id)
            try:
                self._guard(rev, entry)
                return self._export_fn(
                    rev,
                    entry["lines"],
                    copyright=entry["copyright"],
                    creator=entry["creator"],
                    control=control,
                    render=self._render,
                    disk_usage=self._disk_usage,
                )
            except export.ExportError as refused:
                text = str(refused)
                if text == export.BUSY_MESSAGE:
                    text = REASON_BUSY
                elif text == export.NO_ROOM:
                    text = REASON_NO_ROOM
                self.store.finish(entry_id, "parou", text)
                applog.log_event("queue_entry_stopped", reason="refused")
                return None
            except Exception as exc:  # noqa: BLE001 - a failing rehearsal never stops the others
                applog.log_event("queue_entry_error", error=type(exc).__name__, attempt=attempts)
                if attempts <= self._retry_limit and not self._stop_requested():
                    continue
                self.store.finish(entry_id, "parou", REASON_UNEXPECTED)
                return None

    def _wrote_nothing(self, rev, entry):
        try:
            numbers = measure(rev, entry, exact=False)
        except Exception:  # noqa: BLE001 - when it cannot be measured, trust the export result
            return False
        return numbers["approved"] > 0 and numbers["gravadas"] == 0 and numbers["com_falha"] > 0

    def _apply(self, entry_id, rev, entry, result):
        state = result.get("state")
        if state == "concluida" and self._wrote_nothing(rev, entry):
            self.store.finish(entry_id, "parou", REASON_NOTHING_WRITTEN)
        elif state == "concluida":
            self.store.finish(entry_id, "pronta")
        elif state == "cancelada":
            self.store.finish(entry_id, "cancelada")
        else:
            reasons = [
                d.get("pause_reason")
                for d in result.get("destinos", [])
                if d.get("state") == "pausada" and d.get("pause_reason") != export.PAUSE_USER
            ]
            if reasons:
                text = PAUSE_REASONS.get(reasons[0], REASON_UNEXPECTED)
                self.store.finish(entry_id, "parou", text)
            else:
                self.store.requeue_top(entry_id)
        applog.log_event("queue_entry_done", state=state or "desconhecido")

    def _store_summary(self, ids, started_iso, *, notice=None, closed=False):
        entries = [e for e in (self.store.get(i) for i in ids) if e is not None]
        now = self._clock()
        started = _epoch(started_iso) if started_iso else now
        summary = build_summary(
            entries,
            self._get_session,
            started_epoch=started,
            now_epoch=now,
            notice=notice,
            closed=closed,
        )
        self.store.set_summary(summary)

    def _finish_run(self):
        try:
            started = _iso(self._run_started) if self._run_started else None
            self._store_summary(self._run_ids, started, notice=self._notice)
        except Exception as exc:  # noqa: BLE001 - the summary is best effort
            applog.log_event("queue_summary_failed", error=type(exc).__name__)
        stopped = self._stop_requested() or self._notice is not None
        try:
            waiting = self.store.next_waiting() is not None
        except sqlite3.Error:
            waiting = True
        with self._lock:
            self._phase = "terminada" if not stopped and not waiting else "parada"
            self._control = self._current = None
        applog.log_event("queue_run_ended", entries=len(self._run_ids), phase=self._phase)

    # ------------------------------------------------------------------ snapshot
    def _numbers(self, entry):
        key = (entry["id"], entry["state"])
        cached = self._progress.get(key)
        if cached and self._progress_ttl > 0 and time.monotonic() - cached[0] < self._progress_ttl:
            return cached[1]
        try:
            rev = self._get_session(entry["session_id"])
            numbers = measure(rev, entry, exact=False)
            numbers["nome"] = _folder_name(rev)
        except Exception:  # noqa: BLE001 - an unreadable rehearsal still gets listed
            numbers = {
                "approved": 0,
                "gravadas": 0,
                "destinos": [{"line": line, "job": None, "done": 0} for line in entry["lines"]],
                "nome": "Ensaio",
            }
        self._progress[key] = (time.monotonic(), numbers)
        return numbers

    @staticmethod
    def _view_text(entry, numbers):
        folders = _plural(len(entry["lines"]), "pasta", "pastas")
        total, done = numbers["approved"], numbers["gravadas"]
        state = entry["state"]
        if state == "gravando":
            return f"Gravando: {done} de {_plural(total, 'foto', 'fotos')} em {folders}."
        if state == "pronta":
            return f"{_plural(done, 'foto gravada', 'fotos gravadas')} em {folders}."
        if state == "parou":
            return entry["reason"] or REASON_UNEXPECTED
        if state == "cancelada":
            return f"Cancelada: {done} de {_plural(total, 'foto', 'fotos')} gravadas."
        if done:
            return (
                f"{done} de {_plural(total, 'foto', 'fotos')} já gravadas; continua de onde parou."
            )
        return f"{_plural(total, 'foto', 'fotos')} para gravar em {folders}."

    def _view(self, entry, rank):
        numbers = self._numbers(entry)
        waiting = entry["state"] == "aguardando"
        destinations = []
        for dest in numbers["destinos"]:
            job = dest["job"]
            destinations.append(
                {
                    "destino": dest["line"]["dest"],
                    "perfil": dest["line"]["profile"],
                    "rotulo": _label(dest["line"]["profile"]),
                    "estado": job["state"] if job and not waiting else None,
                    "feitas": dest["done"],
                    "total": numbers["approved"],
                }
            )
        return {
            "id": entry["id"],
            "sessao": entry["session_id"],
            "nome": numbers["nome"],
            "prioridade": entry["priority"],
            "posicao": rank,
            "estado": entry["state"],
            "motivo": entry["reason"],
            "destinos": destinations,
            "fotos_aprovadas": numbers["approved"],
            "feitas": numbers["gravadas"],
            "total": numbers["approved"],
            "texto": self._view_text(entry, numbers),
        }

    def entry_view(self, entry_id):
        entries = self.store.list_entries()
        rank = 0
        for entry in entries:
            if entry["state"] in ACTIVE_STATES:
                rank += 1
            if entry["id"] == entry_id:
                return self._view(entry, rank if entry["state"] in ACTIVE_STATES else None)
        entry = self.store.get(entry_id)
        return self._view(entry, None) if entry else None

    def snapshot(self):
        # FILA-LEITURA: the state first, then the entries. The run updates the entries before it
        # says "parada", so a stopped queue is never shown with an entry still writing.
        with self._lock:
            phase, notice = self._phase, self._notice
        entries = self.store.list_entries()
        views, rank = [], 0
        for entry in entries:
            active = entry["state"] in ACTIVE_STATES
            rank += 1 if active else 0
            views.append(self._view(entry, rank if active else None))
        if phase == "terminada" and any(e["state"] == "aguardando" for e in entries):
            phase = "parada"
        available = bool(self._keep.available())
        return {
            "estado": phase,
            "manter_acordado": bool(self.store.get_keep_awake() and available),
            "manter_acordado_disponivel": available,
            "aviso": notice,
            "entradas": views,
            "resumo": self.store.get_summary(),
        }
