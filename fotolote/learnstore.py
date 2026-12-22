"""F09: what the database keeps to learn from her corrections.

Ids, numbers and the content hash only: never a name, a path, a picture or EXIF text. Camera
and capture time are read from `sources` when the examples are loaded, not copied.
"""

import hashlib
import json
from contextlib import closing
from datetime import UTC, datetime

from . import groups, learning, tone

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
OWN = ("individual", "individual-auto")
AUTOMATIC = "automática"
GEOMETRY = "geometria"  # a crop or rotation alone: the tone belongs to an earlier author
MODEL = "modelo"
TREND = 3  # sessions averaged at each end of "she corrects less"


def _now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def _dumps(value):
    return json.dumps(value, sort_keys=True, allow_nan=False)


def save_base(conn, source_id, session_id, sha256, engine, measures, base):
    """Measurements and pure automatic proposal of one photo; `measures` already cleaned."""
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


def _revisions(conn, engine, session_id=None):
    """source id -> [(id, author, controls text)] of the photos with a base, oldest first."""
    found = {}
    for source, number, rev_id, author, text in conn.execute(
        "SELECT r.source_id, r.revision_number, r.id, r.author, r.controls_json "
        "FROM learning_bases b JOIN recipe_revisions r ON r.source_id = b.source_id "
        "WHERE b.engine = ? AND (? IS NULL OR b.session_id = ?)",
        (engine, session_id, session_id),
    ).fetchall():
        found.setdefault(source, []).append((number, rev_id, author, text))
    return {source: [row[1:] for row in sorted(rows)] for source, rows in found.items()}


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


def load_records(conn, engine, session_id=None):
    """The examples: one Record per photo that says something about what she wants.

    Left out: incomplete sessions, unread or changed files, a base of another engine, photos
    left out, black and white, any model in their history, and untouched photos she neither
    saw nor delivered. `applied` is what the program had added to what she was looking at.
    With `session_id`, only that session. Each query is read whole, so the database is never
    held for long.
    """
    photos = conn.execute(
        "SELECT b.source_id, s.session_id, x.created_at, s.sha256, s.group_id, s.camera, "
        "s.capture, s.current_revision_id, b.measures_json, b.base_json "
        "FROM learning_bases b JOIN sources s ON s.id = b.source_id AND s.sha256 = b.sha256 "
        "JOIN sessions x ON x.id = s.session_id "
        "LEFT JOIN library l ON l.session_id = s.session_id "
        "WHERE b.engine = ? AND s.readable = 1 AND s.group_id IS NOT NULL "
        "AND (? IS NULL OR s.session_id = ?) "
        "AND COALESCE(l.incomplete, 0) = 0 ORDER BY x.created_at, s.session_id, b.source_id",
        (engine, session_id, session_id),
    ).fetchall()
    if not photos:
        return []
    history = _revisions(conn, engine, session_id)
    excluded = _column(conn, "SELECT source_id FROM approvals WHERE status = ?", (LEFT_OUT,))
    excluded |= _column(conn, "SELECT source_id FROM preset_applications")
    delivered = _column(
        conn, "SELECT recipe_revision_id FROM export_items WHERE state = ?", (DELIVERED,)
    )
    views = dict(conn.execute("SELECT source_id, revision_id FROM photo_views").fetchall())
    added = dict(conn.execute("SELECT revision_id, delta_json FROM learning_applied").fetchall())
    records = []
    for source, sid, order, sha, group, camera, capture, current, measures, base in photos:
        revisions = history.get(source, [])
        if source in excluded or any(author == MODEL for _, author, _ in revisions):
            continue
        found = _decision(revisions, current)
        if found is None:
            continue
        origin, same = found
        final = json.loads(next(text for rev_id, _, text in revisions if rev_id == current))
        if final.get("bw"):
            continue
        applied = None
        if origin is not None:  # her decision: over the program's last edit before it
            at = next(i for i, row in enumerate(revisions) if row[0] == current)
            shown = next((r for r, a, _ in reversed(revisions[:at]) if a == AUTOMATIC), None)
            applied = json.loads(added[shown]) if shown in added else None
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
                base=json.loads(base),
                final=learning.controls6(final),
                applied=applied,
                origin=origin,
            )
        )
    return records


def pending_sessions(conn, engine):
    """Sessions with a readable photo whose base is missing or old, newest first."""
    found = conn.execute(
        "SELECT x.id FROM sessions x LEFT JOIN library l ON l.session_id = x.id "
        "WHERE COALESCE(l.incomplete, 0) = 0 AND EXISTS ("
        "SELECT 1 FROM sources s LEFT JOIN learning_bases b "
        "ON b.source_id = s.id AND b.engine = ? AND b.sha256 = s.sha256 "
        "WHERE s.session_id = x.id AND s.readable = 1 AND s.group_id IS NOT NULL "
        "AND b.source_id IS NULL) ORDER BY x.created_at DESC",
        (engine,),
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
        "WHERE r.session_id = ? AND r.author = ? AND r.revision_number <= c.revision_number "
        "AND COALESCE(a.kind, '') != 'ensaio' ORDER BY r.source_id, r.revision_number",
        (session_id, AUTOMATIC),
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


def _load_model(engine, row_engine, row_format, text):
    """The model of a stored profile; None when damaged or made for something else."""
    if row_engine != engine or row_format != learning.FORMAT:
        return None
    try:
        return learning.Model.from_dict(json.loads(text))
    except (ValueError, TypeError):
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


def _fingerprint(engine, records):
    """Changes exactly when something the training reads changes."""
    text = _dumps(
        [
            engine,
            learning.FORMAT,
            [name for name, _ in learning.CANDIDATES],
            sorted((list(vars(r).values()) for r in records), key=lambda v: (v[0], v[2])),
        ]
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _numbers(records):
    """What the screen shows, kept with the training so that reading it costs nothing."""
    rows = learning.corrections_by_session(records)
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
        records = load_records(conn, engine)
        seen = _active_row(conn)
        last = conn.execute(
            "SELECT fingerprint FROM learning_profiles ORDER BY version DESC LIMIT 1"
        ).fetchone()
        conn.commit()

        def unchanged():
            found = active_profile(conn, engine)
            version = None if found is None else found[0]
            return {"treinado": False, "decisao": None, "versao": version, "metricas": None}

        print_ = _fingerprint(engine, records)
        if not records or (last is not None and last[0] == print_):
            return unchanged()
        _stop_if(cancel)
        blocks = learning.examples(records, cancel=cancel)
        if not blocks:
            return unchanged()
        active, cutoff = None, ""
        if seen is not None:
            active = _load_model(engine, seen[1], seen[2], seen[3])
            cutoff = seen[4]
        metrics = learning.evaluate(blocks, active, cutoff, cancel=cancel)
        decision = learning.decide(metrics)
        model = None
        if decision == "promover":
            fit = learning.CANDIDATES[metrics["modelo"]][1]
            model = fit(blocks, cancel=cancel)
        numbers = {"decisao": decision, "resumo": _numbers(records), "metricas": metrics}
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
    """{"ensaios", "usando", "antes", "agora"}: corrected photos per 100, first and last."""
    row = conn.execute(
        "SELECT metrics_json FROM learning_profiles ORDER BY version DESC LIMIT 1"
    ).fetchone()
    try:
        numbers = json.loads(row[0])["resumo"]
        found = {key: numbers[key] for key in ("ensaios", "antes", "agora")}
    except (TypeError, ValueError, KeyError):
        found = {"ensaios": 0, "antes": None, "agora": None}
    usando = active_profile(conn, learning.engine_id()) is not None
    return {**found, "usando": usando}
