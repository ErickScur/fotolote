"""F09: learning in the background, in one low priority thread.

First the sessions without measurements (made before the program kept them) are read, group by
group, and their pure automatic proposal is kept; then the profile is trained. Its own database
connection, never under the lock of a session, cancellable at any point, and closing the
program never waits for it.
"""

import hashlib
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

from . import alerts, applog, learning, learnstore, opening, session, tone

SHUTDOWN_SECONDS = 0.2
POLL_SECONDS = 0.05
YIELD_SECONDS = 0.002  # given away between two photos
_BELOW_NORMAL = -1


def _lower_priority():
    """Only this thread; where it cannot be done, nothing happens."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentThread.restype = wintypes.HANDLE
        kernel.SetThreadPriority.argtypes = [wintypes.HANDLE, ctypes.c_int]
        kernel.SetThreadPriority(kernel.GetCurrentThread(), _BELOW_NORMAL)
    except (OSError, AttributeError):
        pass


class Learner:
    """`request()` asks for one more pass; `wait()` also waits for it."""

    def __init__(self, db_path, *, detector=None):
        self.db_path = Path(db_path).absolute()
        self._detector = detector
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._passed = threading.Event()  # wakes who waits, as soon as a pass ends
        self._thread = None
        self._asked = 0  # passes asked for
        self._done = 0  # asks covered by a finished pass
        self._unreadable = set()  # photos not to read again while the program runs
        self._stamp = None  # what the last training saw

    def request(self):
        """Ask for one more pass; returns its number. Never blocks."""
        with self._lock:
            if self._stop.is_set():
                return self._asked
            self._asked += 1
            self._passed.clear()
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._run, name="fotolote-aprender", daemon=True
                )
                self._thread.start()
            return self._asked

    def wait(self, timeout, cancel=None):
        """True when a pass asked now has finished within `timeout` seconds."""
        number = self.request()
        deadline = time.monotonic() + timeout
        while self._done < number:
            if self._stop.is_set() or (cancel is not None and cancel.is_set()):
                return False
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            self._passed.wait(min(left, POLL_SECONDS))
        return True

    def join(self, timeout):
        """True when nothing is running any more."""
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout)
            return not thread.is_alive()
        return True

    def cancel(self):
        """Stop for good; returns at once."""
        self._stop.set()
        self._passed.set()

    def shutdown(self):
        self.cancel()
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(SHUTDOWN_SECONDS)

    def _run(self):
        _lower_priority()
        while True:
            with self._lock:
                if self._stop.is_set() or self._done >= self._asked:
                    self._thread = None
                    return
                number = self._asked
            try:
                self._pass()
            except learning.Cancelled:
                pass
            except Exception as exc:  # noqa: BLE001 - learning never disturbs the program
                applog.log_event("aprendizado_falhou", erro=type(exc).__name__)
            with self._lock:
                if not self._stop.is_set():
                    self._done = number
                    self._passed.set()

    def _check(self):
        if self._stop.is_set():
            raise learning.Cancelled()

    def _connect(self):
        return session._open_db(self.db_path)

    def _pass(self):
        if not self.db_path.is_file():  # nothing to learn from; never create it
            return
        engine = learning.engine_id()
        self._read_old(engine)
        self._check()
        with closing(self._connect()) as conn:
            stamp = learnstore.stamp(conn, engine)
        if stamp != self._stamp:
            learnstore.train(self._connect, cancel=self._stop.is_set)
            self._stamp = stamp

    # -- old sessions

    def _read_old(self, engine):
        with closing(self._connect()) as conn:
            for session_id in learnstore.pending_sessions(conn, engine):
                self._check()
                self._read_session(conn, engine, session_id)

    def _read_session(self, conn, engine, session_id):
        found = conn.execute(
            "SELECT source_dir FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if found is None or not Path(found[0]).is_dir():
            return  # asked again next pass: the folder may come back, and this costs nothing
        root = Path(found[0])
        rows = conn.execute(
            "SELECT id, rel_path, sha256, kind, capture, group_id FROM sources "
            "WHERE session_id = ? AND readable = 1 AND group_id IS NOT NULL "
            "ORDER BY group_id, position",
            (session_id,),
        ).fetchall()
        kept = {
            (row[0], row[1])
            for row in conn.execute(
                "SELECT source_id, sha256 FROM learning_bases WHERE session_id = ? AND engine = ?",
                (session_id, engine),
            )
        }
        members = {}
        for row in rows:
            members.setdefault(row["group_id"], []).append(row)
        for group in members.values():
            missing = [
                row
                for row in group
                if (row["id"], row["sha256"]) not in kept and row["id"] not in self._unreadable
            ]
            if missing:
                self._read_group(conn, engine, session_id, root, group, missing)

    def _read_photo(self, path, row):
        """(thumbnail, measurements) as at the opening; None when not the same file."""
        try:
            data = opening.read_file(path)
            if hashlib.sha256(data).hexdigest() != row["sha256"]:
                return None
            return opening.thumbnail_and_measure(data, {"reference": False, "kind": row["kind"]})
        except Exception:  # noqa: BLE001 - an unreadable photo is skipped, never fatal
            return None

    def _read_group(self, conn, engine, session_id, root, group, missing):
        """The whole group is measured, so the proposal is the one the creation would make."""
        entries = {}
        for row in group:
            self._check()
            entry = self._read_photo(root / row["rel_path"], row)
            if entry is None:
                self._unreadable.add(row["id"])
            else:
                entries[row["id"]] = entry
            self._stop.wait(YIELD_SECONDS)
        read = [row for row in group if row["id"] in entries]
        if not read:
            return
        if self._detector is None:
            self._detector = alerts.YuNetFaceDetector()
        measured = {}
        proposals = session._automatic_proposals(
            entries, session._isolated_frames(read, entries), self._detector, measured
        )
        with conn:
            for row in missing:
                if row["id"] in proposals:
                    learnstore.save_base(
                        conn,
                        row["id"],
                        session_id,
                        row["sha256"],
                        engine,
                        learning.clean_measures(measured[row["id"]]),
                        learning.controls6(
                            tone.normalize_controls(proposals[row["id"]]["controls"])
                        ),
                    )
