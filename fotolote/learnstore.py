"""F09: what the database keeps to learn from her corrections.

Ids, numbers and the content hash only: never a name, a path, a picture or EXIF text. Camera
and capture time are read from `sources` when the examples are loaded, not copied.
"""

import hashlib
import json
import time
from contextlib import closing
from datetime import UTC, datetime

from . import applog, color, groups, learning, tone
from .even import EVEN_AUTHOR  # F54: revisions written by the program

# Schema 12. No foreign keys: a restore deletes rows of `sources`, and `_drop_decisions_of`
# removes these too.
SCHEMA_SQL = (
    """CREATE TABLE IF NOT EXISTS learning_bases (
    source_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    engine TEXT NOT NULL,
    measures_json TEXT NOT NULL,
    base_json TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS learning_applied (
    revision_id INTEGER PRIMARY KEY,
    source_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    delta_json TEXT NOT NULL,
    version INTEGER,
    kind TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS photo_views (
    source_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    revision_id INTEGER NOT NULL,
    viewed_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS learning_profiles (
    version INTEGER PRIMARY KEY AUTOINCREMENT,
    state TEXT NOT NULL,
    engine TEXT NOT NULL,
    format INTEGER NOT NULL,
    cutoff TEXT NOT NULL,
    model_json TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    created_at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS learning_bases_by_session ON learning_bases (session_id)",
    "CREATE INDEX IF NOT EXISTS learning_applied_by_session ON learning_applied (session_id)",
    "CREATE INDEX IF NOT EXISTS photo_views_by_session ON photo_views (session_id)",
)
# a base `b` of the photo `s` measured as it is measured today; the values are `engines(engine)`
CURRENT_BASE = "b.engine = CASE s.kind WHEN 'nef' THEN ? ELSE ? END"
# tables whose rows belong to one photo
PHOTO_TABLES = ("learning_bases", "learning_applied", "photo_views")

LEFT_OUT = "review"  # approvals.status of a photo she left out (session.LEFT_OUT)
DELIVERED = "exportada"  # export_items.state of a file written and verified
# who wrote the revision -> where the decision came from
ORIGINS = {
    "individual": "individual",
    "individual-auto": "individual",
    "grupo": "copia",
    "grupo-adaptado": "copia",
    "selecao": "copia",
    "correcao-aviso": "correcao",
    "restaurada": "restaurada",
}
PAUSE_EVERY = 500  # records between two pauses
YIELD_SECONDS = 0.002  # given away between two sessions read
OWN = ("individual", "individual-auto")
AUTOMATIC = "automática"
GEOMETRY = "geometria"  # a crop or rotation alone: the tone belongs to an earlier author
MODEL = "modelo"
UNDONE = "desfeito"  # learning_applied.kind of an automatic revision she undid
TREND = 3  # sessions averaged at each end of "she corrects less"


def _now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def _dumps(value):
    return json.dumps(value, sort_keys=True, allow_nan=False)


def engines(engine):
    """What the `engine` column holds for a NEF and for a JPEG: the NEF also names its
    development, so that bases measured with another one are never mixed in."""
    return f"{engine}+{color.NEF_VERSION}", engine


def save_base(conn, source_id, session_id, sha256, engine, measures, base):
    """Measurements and pure automatic proposal of one photo; `measures` already cleaned."""
    found = conn.execute("SELECT kind FROM sources WHERE id = ?", (source_id,)).fetchone()
    nef, jpeg = engines(engine)
    engine = nef if found is not None and found[0] == "nef" else jpeg
    conn.execute(
        "INSERT OR REPLACE INTO learning_bases "
        "(source_id, session_id, sha256, engine, measures_json, base_json) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (source_id, session_id, sha256, engine, _dumps(measures), _dumps(base)),
    )


def record_applied(conn, revision_id, source_id, session_id, delta, version, kind):
    """What the program added to the pure proposal in the revision it wrote."""
    conn.execute(
        "INSERT OR REPLACE INTO learning_applied "
        "(revision_id, source_id, session_id, delta_json, version, kind) VALUES (?, ?, ?, ?, ?, ?)",
        (revision_id, source_id, session_id, _dumps(delta), version, kind),
    )


def forget_undone(conn, session_id, before):
    """After an Undo: an automatic revision she sent back is never what she corrected over.

    `before` maps each photo to the revision it had. Only its mark is kept.
    """
    now = dict(
        conn.execute(
            "SELECT id, current_revision_id FROM sources WHERE session_id = ?", (session_id,)
        ).fetchall()
    )
    for source, revision in before.items():
        if revision is None or now.get(source) == revision:
            continue
        author = conn.execute(
            "SELECT author FROM recipe_revisions WHERE id = ?", (revision,)
        ).fetchone()
        # F76: also what a model or "igualar" wrote: once undone it does not count
        if author is None or author[0] not in (AUTOMATIC, MODEL, EVEN_AUTHOR):
            continue
        changed = conn.execute(
            "UPDATE learning_applied SET kind = ? WHERE revision_id = ?", (UNDONE, revision)
        ).rowcount
        if not changed:
            record_applied(conn, revision, source, session_id, {}, None, UNDONE)


def applied_for(conn, session_id):
    """revision id -> the delta the program added in it."""
    found = conn.execute(
        "SELECT revision_id, delta_json FROM learning_applied WHERE session_id = ?", (session_id,)
    ).fetchall()
    return {row[0]: json.loads(row[1]) for row in found}


def mark_seen(conn, session_id, source_id, revision_id):
    """She opened the photo while this revision was on it."""
    conn.execute(
        "INSERT OR REPLACE INTO photo_views (source_id, session_id, revision_id, viewed_at) "
        "VALUES (?, ?, ?, ?)",
        (source_id, session_id, revision_id, _now()),
    )


# --- examples ----------------------------------------------------------------------------------


def _tone(controls):
    return {k: v for k, v in tone.normalize_controls(controls).items() if k != "geometry"}


def _capture(text):
    moment = groups.moment(text)
    return None if moment is None else (moment - datetime(1970, 1, 1)).total_seconds()


def _column(conn, sql, args=()):
    return {row[0] for row in conn.execute(sql, args).fetchall()}


def _revisions(conn, engine, session_id):
    """(source id -> [(id, author, controls text)] of the photos with a base, oldest first,
    revision id -> the mark of the action that wrote it)."""
    found, actions = {}, {}
    for source, number, rev_id, author, text, created in conn.execute(
        "SELECT r.source_id, r.revision_number, r.id, r.author, r.controls_json, r.created_at "
        "FROM sources s JOIN learning_bases b ON b.source_id = s.id "
        "JOIN recipe_revisions r ON r.source_id = s.id "
        f"WHERE s.session_id = ? AND {CURRENT_BASE}",
        (session_id, *engines(engine)),
    ).fetchall():
        found.setdefault(source, []).append((number, rev_id, author, text))
        actions[rev_id] = f"{author} {created}"
    history = {source: [row[1:] for row in sorted(rows)] for source, rows in found.items()}
    return history, actions


def _decision(history, current):
    """(origin or None for an untouched photo, ids of the revisions that show the same tone).

    None when nothing can be said. A crop goes back to the author of the same tone.
    """
    at = next((i for i, row in enumerate(history) if row[0] == current), None)
    if at is None:
        return None
    rev_id, author, text = history[at]
    same = [rev_id]
    if author == GEOMETRY:
        wanted = _tone(json.loads(text))
        for rev_id, author, earlier in reversed(history[:at]):
            if _tone(json.loads(earlier)) == wanted:
                same.append(rev_id)
                if author != GEOMETRY:
                    break
        else:
            return None
    if author == AUTOMATIC:
        return None, same
    origin = ORIGINS.get(author)
    if origin is None:
        return None
    if origin != "individual":  # the reference of a copy: these values are her own on it
        wanted = _tone(json.loads(text))
        if any(a in OWN and _tone(json.loads(t)) == wanted for _, a, t in history[:at]):
            origin = "individual"
    return origin, same


def from_program(conn, source_id):
    """Whether the photo's current adjustments carry a model or what "igualar" did (F76)."""
    if conn.execute(
        "SELECT 1 FROM preset_applications WHERE source_id = ?", (source_id,)
    ).fetchone():
        return True
    found = conn.execute(
        "SELECT r.author FROM recipe_revisions r "
        "JOIN sources s ON s.id = r.source_id "
        "JOIN recipe_revisions c ON c.id = s.current_revision_id "
        "LEFT JOIN learning_applied a ON a.revision_id = r.id "
        "WHERE r.source_id = ? AND r.revision_number <= c.revision_number "
        "AND COALESCE(a.kind, '') != ? ORDER BY r.revision_number DESC",
        (source_id, UNDONE),
    )
    for (author,) in found.fetchall():
        if author in (MODEL, EVEN_AUTHOR):
            return True
        if author == AUTOMATIC:  # a redone automatic edit starts clean
            break
    return False


def load_records(conn, engine, session_id=None, pause=None):
    """The examples: one Record per photo that says something about what she wants.

    Left out: incomplete sessions, unread or changed files, a base of another engine, photos
    left out, black and white, any model in their history, and untouched photos she neither
    saw nor delivered. `applied` is what the program had added to what she was looking at.
    With `session_id`, only that session. Read one session at a time, each query whole, so
    the database is never held for long; `pause()` is called between two sessions.
    """
    if session_id is not None:
        return _session_records(conn, engine, session_id)
    found = conn.execute("SELECT id FROM sessions ORDER BY created_at, id").fetchall()
    records = []
    for number, row in enumerate(found):
        if number and pause is not None:
            pause()
        records += _session_records(conn, engine, row[0])
    return records


def _session_records(conn, engine, session_id):
    """The records of one session; every query is limited to it."""
    photos = conn.execute(
        "SELECT b.source_id, s.session_id, x.created_at, s.sha256, s.group_id, s.camera, "
        "s.capture, s.current_revision_id, b.measures_json, b.base_json "
        "FROM sources s JOIN learning_bases b ON b.source_id = s.id AND b.sha256 = s.sha256 "
        "JOIN sessions x ON x.id = s.session_id "
        "LEFT JOIN library l ON l.session_id = s.session_id "
        f"WHERE s.session_id = ? AND {CURRENT_BASE} AND s.readable = 1 "
        "AND s.group_id IS NOT NULL AND COALESCE(l.incomplete, 0) = 0 ORDER BY b.source_id",
        (session_id, *engines(engine)),
    ).fetchall()
    if not photos:
        return []
    history, actions = _revisions(conn, engine, session_id)
    excluded = _column(
        conn,
        "SELECT a.source_id FROM sources s JOIN approvals a ON a.source_id = s.id "
        "WHERE s.session_id = ? AND a.status = ?",
        (session_id, LEFT_OUT),
    )
    excluded |= _column(
        conn,
        "SELECT p.source_id FROM sources s JOIN preset_applications p ON p.source_id = s.id "
        "WHERE s.session_id = ?",
        (session_id,),
    )
    delivered = _column(
        conn,
        "SELECT i.recipe_revision_id FROM export_jobs j JOIN export_items i ON i.job_id = j.id "
        "WHERE j.session_id = ? AND i.state = ?",
        (session_id, DELIVERED),
    )
    views = dict(
        conn.execute(
            "SELECT source_id, revision_id FROM photo_views WHERE session_id = ?", (session_id,)
        ).fetchall()
    )
    added, undone = {}, set()
    for revision, delta, kind in conn.execute(
        "SELECT revision_id, delta_json, kind FROM learning_applied WHERE session_id = ?",
        (session_id,),
    ).fetchall():
        added[revision] = delta
        if kind == UNDONE:
            undone.add(revision)
    records = []
    for source, sid, order, sha, group, camera, capture, current, measures, base in photos:
        revisions = history.get(source, [])
        if source in excluded or any(a == MODEL and r not in undone for r, a, _ in revisions):
            continue
        found = _decision(revisions, current)
        if found is None:
            continue
        origin, same = found
        final = json.loads(next(text for rev_id, _, text in revisions if rev_id == current))
        if final.get("bw"):
            continue
        final = learning.controls6(final)
        applied, base, action = None, json.loads(base), ""
        if origin is not None:  # her decision: over the program's last edit she was shown
            at = next(i for i, row in enumerate(revisions) if row[0] == current)
            shown = next(
                (
                    (r, text)
                    for r, a, text in reversed(revisions[:at])
                    if a == AUTOMATIC and r not in undone
                ),
                None,
            )
            if shown is None:
                continue
            start = next(i for i, row in enumerate(revisions) if row[0] == shown[0])
            if any(a == EVEN_AUTHOR and r not in undone for r, a, _ in revisions[start + 1 : at]):
                continue  # F54: she was looking at what "igualar" did
            applied = json.loads(added[shown[0]]) if shown[0] in added else None
            seen = learning.controls6(json.loads(shown[1]))
            if origin == "copia":
                action = actions[same[-1]]
            if all(abs(final[key] - seen[key]) < 1e-4 for key in learning.CONTROLS):
                origin = "vista"  # only detail or framing: the tone is the one she was shown
            else:  # the pure automatic of that day, never of today's engine
                base = {
                    key: round(seen[key] - (applied or {}).get(key, 0.0), 4)
                    for key in learning.CONTROLS
                }
        if origin is None:
            if views.get(source) in same:
                origin = "vista"
            elif any(rev_id in delivered for rev_id in same):
                origin = "entregue"
            else:
                continue
            applied = next((json.loads(added[r]) for r in same if r in added), None)
        records.append(
            learning.Record(
                session=sid,
                order=order,
                source=source,
                sha=sha,
                group=group,
                camera=camera,
                capture=_capture(capture),
                measures=json.loads(measures),
                base=base,
                final=final,
                applied=applied,
                origin=origin,
                operation=action,
            )
        )
    return records


def pending_sessions(conn, engine):
    """Sessions with a readable photo whose base is missing or old, newest first."""
    found = conn.execute(
        "SELECT x.id FROM sessions x LEFT JOIN library l ON l.session_id = x.id "
        "WHERE COALESCE(l.incomplete, 0) = 0 AND EXISTS ("
        "SELECT 1 FROM sources s LEFT JOIN learning_bases b "
        f"ON b.source_id = s.id AND {CURRENT_BASE} AND b.sha256 = s.sha256 "
        "WHERE s.session_id = x.id AND s.readable = 1 AND s.group_id IS NOT NULL "
        "AND b.source_id IS NULL) ORDER BY x.created_at DESC",
        engines(engine),
    ).fetchall()
    return [row[0] for row in found]


def baseline_for(conn, session_id):
    """source id -> what the profile added in the program's last own edit of each photo.

    The change offered inside the open session is left out: it is measured from this, so that
    offering it again never adds it twice.
    """
    found = conn.execute(
        "SELECT r.source_id, a.delta_json FROM recipe_revisions r "
        "JOIN sources s ON s.id = r.source_id "
        "JOIN recipe_revisions c ON c.id = s.current_revision_id "
        "LEFT JOIN learning_applied a ON a.revision_id = r.id "
        "WHERE s.session_id = ? AND r.author = ? AND r.revision_number <= c.revision_number "
        "AND COALESCE(a.kind, '') NOT IN ('ensaio', ?) ORDER BY r.source_id, r.revision_number",
        (session_id, AUTOMATIC, UNDONE),
    ).fetchall()
    return {row[0]: None if row[1] is None else json.loads(row[1]) for row in found}


def stamp(conn, engine):
    """Cheap mark that changes when something the training or the reading uses changes.

    Every decision of hers is counted by the library triggers (Undo included); the rest are
    counts and newest rows. What the training writes is not part of it.
    """
    queries = (
        "SELECT COUNT(*), TOTAL(changes), TOTAL(incomplete) FROM library",
        "SELECT COUNT(*), MAX(rowid) FROM sessions",
        "SELECT COUNT(*), MAX(rowid) FROM learning_bases",
        "SELECT COUNT(*), MAX(rowid) FROM learning_applied",
        "SELECT COUNT(*), MAX(rowid), MAX(viewed_at) FROM photo_views",
        f"SELECT COUNT(*) FROM export_items WHERE state = '{DELIVERED}'",
    )
    return (engine, *(tuple(conn.execute(sql).fetchone()) for sql in queries))


# --- profiles ----------------------------------------------------------------------------------


class OtherVersion(Exception):
    """A profile made for another automatic edit or another format."""


def _load_model(engine, row_engine, row_format, text):
    """The model of a stored profile; None when damaged or made for something else. Only the
    kind of the problem is logged."""
    try:
        if row_engine != engine or row_format != learning.FORMAT:
            raise OtherVersion()
        return learning.Model.from_dict(json.loads(text))
    except (OtherVersion, ValueError, TypeError) as exc:
        applog.log_event("aprendizado_perfil_ilegivel", erro=type(exc).__name__)
        return None


def _active_row(conn):
    return conn.execute(
        "SELECT version, engine, format, model_json, cutoff FROM learning_profiles "
        "WHERE state = 'ativo' ORDER BY version DESC LIMIT 1"
    ).fetchone()


def active_profile(conn, engine):
    """(version, Model) in use, or None."""
    row = _active_row(conn)
    if row is None:
        return None
    model = _load_model(engine, row[1], row[2], row[3])
    return None if model is None else (row[0], model)


def _fingerprint(engine, records, pause):
    """Changes exactly when something the training reads changes. Fed record by record, so
    that the screen is served meanwhile."""
    head = [engine, learning.FORMAT, [name for name, _ in learning.CANDIDATES]]
    digest = hashlib.sha256(_dumps(head).encode("utf-8"))
    ordered = sorted(records, key=lambda r: (r.session, r.source))
    for number, record in enumerate(ordered):
        if number % PAUSE_EVERY == 0:
            pause()
        digest.update(_dumps(list(vars(record).values())).encode("utf-8"))
    return digest.hexdigest()


def _numbers(records, pause):
    """What the screen shows, kept with the training so that reading it costs nothing."""
    sessions = {}
    for record in records:
        sessions.setdefault((record.order, record.session), []).append(record)
    rows = []
    for key in sorted(sessions):
        pause()
        rows += learning.corrections_by_session(sessions[key])
    span = min(TREND, len(rows) // 2)

    def mean(part):
        return round(sum(per100 for _, per100, _ in part) / len(part), 1)

    return {
        "ensaios": len(rows),
        "antes": mean(rows[:span]) if span >= 2 else None,
        "agora": mean(rows[-span:]) if span >= 2 else None,
    }


def _state(conn, version, state):
    conn.execute("UPDATE learning_profiles SET state = ? WHERE version = ?", (state, version))


def _store(conn, engine, decision, model, cutoff, numbers, print_):
    """Inside the writing transaction: the new states and the row of this training."""
    state, text = "reprovado", ""
    active = _active_row(conn)
    if decision == "promover":
        conn.execute("UPDATE learning_profiles SET state = 'retirado' WHERE state = 'anterior'")
        conn.execute("UPDATE learning_profiles SET state = 'anterior' WHERE state = 'ativo'")
        state, text = "ativo", _dumps(model.to_dict())
    elif decision == "voltar" and active is not None:
        _state(conn, active[0], "retirado")
        previous = conn.execute(
            "SELECT version, engine, format, model_json FROM learning_profiles "
            "WHERE state = 'anterior' ORDER BY version DESC LIMIT 1"
        ).fetchone()
        if previous is not None:
            usable = _load_model(engine, previous[1], previous[2], previous[3]) is not None
            _state(conn, previous[0], "ativo" if usable else "retirado")
    conn.execute(
        "INSERT INTO learning_profiles (state, engine, format, cutoff, model_json, "
        "metrics_json, fingerprint, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (state, engine, learning.FORMAT, cutoff, text, _dumps(numbers), print_, _now()),
    )


def _stop_if(cancel):
    if cancel is not None and cancel():
        raise learning.Cancelled()


def train(connect, cancel=None):
    """Load, prove, decide and store. `connect()` opens a connection to an up-to-date database.

    `cancel()` true raises learning.Cancelled and nothing is written. The database is only
    held while the examples are read and while the result is stored, never while computing.
    Returns {"treinado", "decisao", "versao" (in use afterwards), "metricas"}.
    """
    engine = learning.engine_id()
    with closing(connect()) as conn:
        _stop_if(cancel)

        def give_way():
            _stop_if(cancel)
            time.sleep(YIELD_SECONDS)  # the screen saves while this runs

        def asked():  # the model asks between two sessions whether to stop: give way there too
            if cancel is not None and cancel():
                return True
            time.sleep(YIELD_SECONDS)
            return False

        records = load_records(conn, engine, pause=give_way)
        seen = _active_row(conn)
        last = conn.execute(
            "SELECT fingerprint FROM learning_profiles ORDER BY version DESC LIMIT 1"
        ).fetchone()
        conn.commit()

        def unchanged():
            found = active_profile(conn, engine)
            version = None if found is None else found[0]
            return {"treinado": False, "decisao": None, "versao": version, "metricas": None}

        print_ = _fingerprint(engine, records, give_way)
        if not records or (last is not None and last[0] == print_):
            return unchanged()
        _stop_if(cancel)
        blocks = learning.examples(records, cancel=asked)
        if not blocks:
            return unchanged()
        active, cutoff = None, ""
        if seen is not None:
            active = _load_model(engine, seen[1], seen[2], seen[3])
            cutoff = seen[4]
        metrics = learning.evaluate(blocks, active, cutoff, cancel=asked)
        decision = learning.decide(metrics)
        if decision == "promover" and active is not None and metrics["ativo"] is None:
            decision = "manter"  # no session after the active one: the two never met
        model = None
        if decision == "promover":
            fit = learning.CANDIDATES[metrics["modelo"]][1]
            model = fit(blocks, cancel=asked)
        numbers = {"decisao": decision, "resumo": _numbers(records, give_way), "metricas": metrics}
        _stop_if(cancel)
        conn.execute("BEGIN IMMEDIATE")
        try:
            now = _active_row(conn)
            if (None if now is None else now[0]) != (None if seen is None else seen[0]):
                conn.rollback()  # another training finished first
                return unchanged()
            _store(conn, engine, decision, model, blocks[-1].order, numbers, print_)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        found = active_profile(conn, engine)
        return {
            "treinado": True,
            "decisao": decision,
            "versao": None if found is None else found[0],
            "metricas": metrics,
        }


def summary(conn):
    """{"ensaios", "usando", "antes", "agora", "ilegivel"}: corrected photos per 100, first
    and last; `ilegivel` when there is a profile in use that cannot be read."""
    row = conn.execute(
        "SELECT metrics_json FROM learning_profiles ORDER BY version DESC LIMIT 1"
    ).fetchone()
    try:
        numbers = json.loads(row[0])["resumo"]
        found = {key: numbers[key] for key in ("ensaios", "antes", "agora")}
    except (TypeError, ValueError, KeyError):
        found = {"ensaios": 0, "antes": None, "agora": None}
    usando = active_profile(conn, learning.engine_id()) is not None
    unreadable = not usando and _active_row(conn) is not None
    return {**found, "usando": usando, "ilegivel": unreadable}
