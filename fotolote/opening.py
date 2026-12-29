"""Opening a folder: each used file is read once and measured from the bytes in memory.

Headers decide everything they can (pairs, references, failures) before any content is read.
Then every used file is read once, at most `READERS` at a time (a spinning disk gains nothing
from more), and its bytes give the checksum, the validation and, when asked, the thumbnail and
the measurements, in a pool of threads (Pillow, libraw and numpy release the interpreter). The
file of a pair that is not used is listed with its size and an empty checksum, never read.
"""

import hashlib
import io
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import nullcontext
from pathlib import PurePosixPath

from . import features, inventory

READERS = 2
STAGES = ("procurando", "lendo", "separando", "editando")


class OpenCancelled(Exception):
    """The person stopped the opening; nothing was recorded."""


def workers():
    return max(1, min(6, os.cpu_count() or 1))


def read_file(path):
    from .selection import cached_read

    return cached_read(path)


def stop_if(cancel):
    if cancel is not None and cancel.is_set():
        raise OpenCancelled


class Progress:
    """`callback(stage, done, total, name)` at most every `interval` seconds.

    The first report of a stage and the one that ends it always pass. A failing callback never
    stops the opening. Safe to call from several threads.
    """

    def __init__(self, callback, interval=0.1, clock=time.monotonic):
        self._callback, self._interval, self._clock = callback, interval, clock
        self._stage, self._last = None, 0.0
        self._lock = threading.Lock()

    def __call__(self, stage, done, total, name=None):
        if self._callback is None:
            return
        with self._lock:
            now = self._clock()
            due = stage != self._stage or done >= total or now - self._last >= self._interval
            if not due:
                return
            self._stage, self._last = stage, now
        try:
            self._callback(stage, done, total, name)
        except Exception:  # noqa: BLE001, S110 - the screen going away never stops the opening
            pass


def reporter(progress):
    return progress if isinstance(progress, Progress) else Progress(progress)


def survey(source, report, cancel, members=None):
    """'procurando': the photo files and what their headers tell; failures by name."""
    found, errors = [], {}
    if members is None:
        inventory.scan(source, source, found, errors)
    else:
        from .selection import validate_members

        found = [(source / name, name) for name in validate_members(source, members)]
    described = []
    report("procurando", 0, len(found), None)
    for done, (path, name) in enumerate(found, 1):
        stop_if(cancel)
        try:
            described.append(inventory.describe(path, name))
        except inventory.READ_ERRORS:
            errors[name] = "falha de leitura"
        report("procurando", done, len(found), path.name)
    return described, errors


# AVISO-JPG-BEGIN: the JPG used is much smaller than the NEF beside it
def count_small_jpegs(source, pairs, used, cancel=None):
    """Pairs whose used JPG has a long side under 90% of the NEF's, by the headers alone.

    A header that cannot be read counts nothing: the photo opens as before.
    """
    count = 0
    for pair in pairs:
        nef, jpeg = sorted(pair, key=lambda name: not name.lower().endswith(".nef"))
        if jpeg not in used:
            continue
        stop_if(cancel)
        try:
            small = max(inventory.dimensions(source / jpeg))
            count += small * 10 < max(inventory.dimensions(source / nef)) * 9
        except inventory.READ_ERRORS:
            continue
    return count


# AVISO-JPG-END


def validate_only(data, item):
    inventory.validate(data, item["kind"])


def thumbnail_and_measure(data, item, find=None):
    """(linear thumbnail, measurements) of a photo from its bytes; a reference is validated.

    `find`, when given, receives the picture to search faces on, made by the same reading.
    """
    if item["reference"]:
        return validate_only(data, item)
    with features.face_views() if find else nullcontext([]) as views:
        thumb = features.linear_thumbnail(io.BytesIO(data), item["kind"])
    if views:  # searched here and dropped: 2 000 of these pictures would not fit
        find(views[0])
    return thumb, features.measure(io.BytesIO(data), item["kind"], thumb=thumb)


BROKEN, UNMEASURED = object(), object()


def _stamp(path):
    """(size, mtime_ns), as `verify_sources` keeps it; None when it cannot be looked at."""
    try:
        found = os.stat(path)
    except OSError:
        return None
    return found.st_size, found.st_mtime_ns


def _read_one(source, item, work, gate, cancel, stamps):
    """(checksum, value): BROKEN when the file does not open, UNMEASURED when only `work` fails.

    F84: `stamps` gets the file's (size, mtime_ns) when it did not change while it was read.
    """
    if cancel is not None and cancel.is_set():
        return None, BROKEN
    try:
        with gate:
            before = _stamp(source / item["path"])
            data = read_file(source / item["path"])
        checksum = hashlib.sha256(data).hexdigest()
        if before is not None and _stamp(source / item["path"]) == before:
            stamps[item["path"]] = before
    except inventory.READ_ERRORS:
        return None, BROKEN
    try:
        return checksum, work(data, item)
    except inventory.READ_ERRORS + (KeyError,):  # what the grouper counted as a read failure
        try:  # the file itself, or only the measurement?
            inventory.validate(data, item["kind"])
        except inventory.READ_ERRORS:
            return None, BROKEN
        return checksum, UNMEASURED


def _read_round(source, wanted, work, report, cancel, counts, stamps):
    gate, results = threading.Semaphore(READERS), {}
    with ThreadPoolExecutor(workers(), thread_name_prefix="abertura") as pool:
        futures = {pool.submit(_read_one, source, d, work, gate, cancel, stamps): d for d in wanted}
        try:
            for future in as_completed(futures):
                stop_if(cancel)
                item = futures[future]
                results[item["path"]] = future.result()
                counts[0] += 1
                report("lendo", counts[0], counts[1], PurePosixPath(item["path"]).name)
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    return results


def gather(
    source,
    session,
    prefer_raw=False,
    work=None,
    *,
    progress=None,
    cancel=None,
    members=None,
    stamps=None,
):
    """The inventory document and, per file read, what `work(bytes, item)` gave.

    A used file that turns out broken leaves the pair: the other file is read and used, as when
    the broken file was never listed. Raises `OpenCancelled` when `cancel` is set.
    `stamps`, a dict, receives {name: (size, mtime_ns)} of the files read unchanged.
    """
    if inventory.linked(source) or not session.strip() or len(session) > 128:
        raise ValueError("Sessão ou origem inválida")
    report, work = reporter(progress), work or validate_only
    stop_if(cancel)
    described, errors = survey(source, report, cancel, members)
    done, counts = {}, [0, 0]
    stamps = {} if stamps is None else stamps
    while True:
        alive = [d for d in described if d["path"] not in errors]
        picked, _ = inventory.select([d for d in alive if not d["reference"]], prefer_raw)
        used = {d["path"] for d in picked} | {d["path"] for d in alive if d["reference"]}
        wanted = [d for d in alive if d["path"] in used and d["path"] not in done]
        if not wanted:
            break
        counts[1] += len(wanted)
        report("lendo", counts[0], counts[1], None)
        for name, (checksum, value) in _read_round(
            source, wanted, work, report, cancel, counts, stamps
        ).items():
            if value is BROKEN:
                errors[name] = "falha de leitura"
            else:
                done[name] = (checksum, value)
    items = [inventory.identify(d, session, done.get(d["path"], ("",))[0]) for d in alive]
    values = {n: v for n, (_, v) in done.items() if v is not UNMEASURED}
    return inventory.manifest(session, items, errors, prefer_raw), values
