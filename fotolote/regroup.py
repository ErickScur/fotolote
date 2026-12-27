"""F31: join light groups that look alike, only after she sees what would be joined.

The light of each photo is not stored, so it is measured again from the files (read only), in the
background and without the session lock. Nothing is written until the preview is applied; applying
is one transaction and one undo step that follows the manual union: only the groups change.
"""

import hashlib
import json
import re
import secrets
import sqlite3
import threading
import time
from collections import Counter
from pathlib import Path

from . import applog, features, groups, inventory, session

NEVER_TEXT = "Ainda não comparei os grupos deste ensaio."
FAILED_TEXT = "Não foi possível comparar os grupos. Nada mudou. Tente de novo."
RUNNING_TEXT = "Os grupos deste ensaio já estão sendo comparados."
STALE_TEXT = "Os grupos mudaram depois desta conferência. Confira de novo antes de juntar."
NOTHING_TEXT = "Não foi possível encontrar grupos vizinhos com a mesma luz para juntar."
NOTHING_DONE_TEXT = "Não havia grupos para juntar. Nada mudou."
ALL_SPLIT_TEXT = "Estes grupos foram separados à mão: mantenho as separações."
CLOSING_TEXT = "O programa está sendo encerrado."
NOT_FOUND_TEXT = "Ensaio não encontrado."
FAILURE_TEXT = "Não foi possível concluir a operação solicitada."
# RELOGIO-BEGIN
PICK_TWO_TEXT = "Marque duas fotos, uma de cada câmera."
SAME_CAMERA_TEXT = "As duas fotos são da mesma câmera. Marque uma foto de cada câmera."
NO_TIME_TEXT = "Uma das fotos não tem a hora em que foi tirada. Marque outra."
UNLINKED_TEXT = (
    "Já há um acerto com outras câmeras. "
    "Antes, marque uma destas fotos junto com a de uma câmera já acertada."
)
# RELOGIO-END
ROUTE = re.compile(r"/api/sessions/([A-Za-z0-9_]+)/regroup(?:/(cancel|apply))?")
# Ids made outside the opening: a split by hand, but also a restored copy or a late photo. The
# database does not tell them apart; what the automatic division would do again does (_by_hand).
MADE_LATER = "g_"


class Running(ValueError):
    """A calculation of this session is already going on (HTTP 409)."""


class Stale(ValueError):
    """The plan no longer describes the groups on screen (HTTP 409); nothing was changed."""


class _Stopped(Exception):
    """The comparison was cancelled, or the program is closing."""


class _Run:
    def __init__(self, total):
        self.state, self.done, self.total = "calculando", 0, total
        self.stop = threading.Event()
        self.thread = None
        self.preview = self.unions = self.fingerprint = None
        self.text = FAILED_TEXT


def _layout(rev, clock=None):
    """Groups in screen order with their photos in order: what a plan is valid for.
    The capture times come corrected by `clock` (the stored one when None)."""
    with rev._lock:
        rev._session_row()
        clock = rev.camera_clock() if clock is None else clock  # RELOGIO
        found = [
            dict(r)
            for r in rev._conn.execute(
                "SELECT id, position, camera_label, reference_source_id FROM groups "
                "WHERE session_id = ? ORDER BY position ASC",
                (rev.session_id,),
            )
        ]
        members = {g["id"]: [] for g in found}
        for row in rev._conn.execute(
            "SELECT id, rel_path, sha256, kind, camera, capture, readable, group_id "
            "FROM sources WHERE session_id = ? AND group_id IS NOT NULL "
            "ORDER BY position ASC, rel_path ASC",
            (rev.session_id,),
        ):
            if row["group_id"] in members:
                capture = session._corrected(row["capture"], row["camera"], clock)  # RELOGIO
                members[row["group_id"]].append({**dict(row), "capture": capture})
    for group in found:
        group["members"] = members[group["id"]]
    return found


def _fingerprint(layout):
    seen = [
        [
            g["id"],
            g["camera_label"],
            g["reference_source_id"],
            [[m["id"], m["sha256"], m["readable"]] for m in g["members"]],
        ]
        for g in layout
    ]
    return hashlib.sha256(json.dumps(seen).encode()).hexdigest()


def _measure(rev, source_dir, row):
    """Light of one photo, or None when it does not open or is no longer the same file."""
    try:
        if not row["readable"]:
            return None
        path = source_dir / row["rel_path"]
        if inventory.digest(path) != row["sha256"]:
            return None
        thumb = rev._thumb_for(source_dir, row)
        return features.measure(path, row["kind"], thumb=thumb)
    except Exception:  # noqa: BLE001 - one bad photo never stops the comparison
        return None


def _unmeasured_text(count):
    if count == 1:
        return "1 foto não pôde ser lida ou mudou; o grupo dela fica como está."
    return f"{count} fotos não puderam ser lidas ou mudaram; os grupos delas ficam como estão."


def _by_hand(layout, items, measured):
    """Ids of the groups whose start only she could have made: a split where the automatic
    division, on the same photos, makes none."""
    known = [{"path": path, **items[path]} for path in measured]
    automatic = set()
    for stream in groups.order(known, measured):
        automatic.update(groups.propose(stream, items, measured)[0])
    return {
        g["id"]
        for g in layout
        if g["id"].startswith(MADE_LATER)
        and g["members"]
        and g["members"][0]["rel_path"] not in automatic
    }


def _plan(layout, measured, cameras, check=None):
    """(preview, unions by photo id) for the measured groups; pure, writes nothing."""
    rows = {m["rel_path"]: m for g in layout for m in g["members"]}
    number = {g["id"]: n for n, g in enumerate(layout, 1)}
    size = {g["id"]: len(g["members"]) for g in layout}
    items = {
        path: {"camera": row["camera"], "capture": row["capture"]} for path, row in rows.items()
    }
    by_hand = _by_hand(layout, items, measured)
    given = [
        {
            "id": g["id"],
            "members": [m["rel_path"] for m in g["members"]],
            "camera": g["camera_label"],
            "fixed_start": g["id"] in by_hand,
        }
        for g in layout
    ]
    found = sorted(
        groups.join_similar(given, items, measured, cameras=cameras, check=check),
        key=lambda u: min(number[i] for i in u["ids"]),
    )
    described, unions = [], []
    for union in found:
        ids = [rows[p]["id"] for p in union["members"]]
        unions.append({"groups": union["ids"], "photos": ids})
        extremes = union["extremes"]
        described.append(
            {
                "fotos": len(ids),
                "de": [
                    {"id": i, "numero": number[i], "fotos": size[i]}
                    for i in sorted(union["ids"], key=number.get)
                ],
                "motivo": union["reason"],
                "tipica": rows[union["typical"]]["id"],
                "escura": rows[extremes["dark"]]["id"] if "dark" in extremes else None,
                "clara": rows[extremes["bright"]]["id"] if "bright" in extremes else None,
                "cameras": sorted({rows[p]["camera"] or "desconhecida" for p in union["members"]}),
            }
        )
    joined = {i for u in unions for i in u["groups"]}
    alone = sum(1 for g in layout if len(g["members"]) == 1)
    preview = {
        "plano": secrets.token_hex(12),
        "grupos_antes": len(layout),
        "grupos_depois": len(layout) - sum(len(u["groups"]) - 1 for u in unions),
        "sozinhas_antes": alone,
        "sozinhas_depois": alone - sum(1 for i in joined if size[i] == 1),
        "sem_medida": len(rows) - len(measured),
        "unioes": described,
    }
    return preview, unions, by_hand


def _kept_text(count):
    if count == 1:
        return "1 separação feita à mão foi mantida."
    return f"{count} separações feitas à mão foram mantidas."


def _ready_text(layout, preview, by_hand):
    before, after = preview["grupos_antes"], preview["grupos_depois"]
    if preview["unioes"]:
        verb = "ficaria" if after == 1 else "ficariam"
        parts = [
            f"É possível juntar os grupos parecidos: de {before} grupos {verb} {after}.",
            "Nada muda até você confirmar.",
        ]
    elif len(layout) > 1 and all(g["id"] in by_hand for g in layout[1:]):
        parts = [ALL_SPLIT_TEXT]
    else:
        parts = [NOTHING_TEXT]
    kept = sum(1 for g in layout[1:] if g["id"] in by_hand)
    if kept and parts != [ALL_SPLIT_TEXT]:
        parts.append(_kept_text(kept))
    if preview["sem_medida"]:
        parts.append(_unmeasured_text(preview["sem_medida"]))
    return " ".join(parts)


def _apply_unions(rev, layout, unions):
    """One transaction, one undo step. Same rule as the manual union: the surviving group keeps
    its id, place and reference photo; no photo decision is touched."""
    seed = int(rev._session_row()["sample_seed"])
    camera_of = {m["id"]: m["camera"] for g in layout for m in g["members"]}
    snapshot = rev._capture_snapshot()
    with rev._conn:
        rev._push_undo("regroup", snapshot)
        for union in unions:
            survivor, *gone = union["groups"]  # the first one carries the start of the union
            for position, source_id in enumerate(union["photos"]):
                rev._conn.execute(
                    "UPDATE sources SET group_id = ?, position = ? WHERE id = ?",
                    (survivor, position, source_id),
                )
            label = session._camera_label_for([camera_of[i] for i in union["photos"]])
            rev._conn.execute("UPDATE groups SET camera_label = ? WHERE id = ?", (label, survivor))
            for group_id in gone:
                rev._conn.execute("DELETE FROM groups WHERE id = ?", (group_id,))
        remaining = rev._conn.execute(
            "SELECT id FROM groups WHERE session_id = ? ORDER BY position ASC", (rev.session_id,)
        ).fetchall()
        for position, row in enumerate(remaining):
            rev._conn.execute("UPDATE groups SET position = ? WHERE id = ?", (position, row["id"]))
        for union in unions:
            rev._refresh_group_sample(union["groups"][0], seed)
    return len(remaining)


# RELOGIO-BEGIN: "Mesmo momento" (F66): one difference per camera, the read time stays
def _in_time(things, when):
    """`things` sorted by `when`; one without time stays after the one before it."""
    keys, last = [], float("-inf")
    for thing in things:
        found = when(thing)
        last = last if found is None else found
        keys.append(last)
    return [things[i] for i in sorted(range(len(things)), key=keys.__getitem__)]


def _reorder(layout, clock):
    """(groups in the new order, {group id: its photos in the new order}); pure."""

    def when(member):
        return session._capture_epoch(
            session._corrected(member["capture"], member["camera"], clock)
        )

    def first(group):
        return min((t for t in map(when, group["members"]) if t is not None), default=None)

    members = {
        g["id"]: _in_time(g["members"], when)
        for g in layout
        if len({m["camera"] for m in g["members"]}) > 1
    }
    return _in_time(layout, first), members


def _span(seconds):
    parts, left = [], abs(seconds)
    for size, unit in ((86400, "d"), (3600, "h"), (60, "min"), (1, "s")):
        count, left = divmod(left, size)
        if count:
            parts.append(f"{count} {unit}")
    return " ".join(parts)


def _clock_text(camera, seconds, moved, inside, applied, changed):
    """`moved` groups change place; `inside` = some group changes the order of its photos."""
    if seconds:
        state = "atrasado" if seconds > 0 else "adiantado"
        first = f"O relógio da {camera} está {_span(seconds)} {state}."
    else:
        first = "Os relógios das duas câmeras marcam a mesma hora."
    if not changed:
        return f"{first} A ordem das fotos não muda. Nada mudou."
    if not moved and not inside:  # only the difference is stored
        if applied:
            return (
                f"{first} A ordem das fotos não mudou na tela. A diferença entre os relógios "
                "foi guardada. Use Desfazer para voltar."
            )
        return (
            f"{first} A ordem das fotos não muda na tela. "
            "Só a diferença entre os relógios fica guardada."
        )
    if applied:
        order = "A ordem" if moved else "A ordem das fotos dentro dos grupos"
        return f"{first} {order} foi acertada. Use Desfazer para voltar."
    if not moved:
        return f"{first} Os grupos ficam no lugar; muda a ordem das fotos dentro deles."
    verb = "grupo muda" if moved == 1 else "grupos mudam"
    return f"{first} {moved} {verb} de lugar."


def clock(rev, photos, apply):
    """The difference between the cameras of two photos of the same moment; with `apply`,
    the order follows it, in one transaction and one undo step."""
    if (
        type(apply) is not bool
        or type(photos) is not list
        or len(photos) != 2
        or not all(isinstance(i, str) for i in photos)
    ):
        raise ValueError(PICK_TWO_TEXT)
    with rev._lock:
        layout = _layout(rev, {})  # the times as read
        rows = {m["id"]: m for g in layout for m in g["members"]}
        if len(set(photos)) != 2 or not all(i in rows for i in photos):
            raise ValueError(PICK_TWO_TEXT)
        pair = [rows[i] for i in photos]
        if pair[0]["camera"] == pair[1]["camera"]:
            raise ValueError(SAME_CAMERA_TEXT)
        if any(session._capture_epoch(row["capture"]) is None for row in pair):
            raise ValueError(NO_TIME_TEXT)
        count = Counter(m["camera"] for m in rows.values())
        # the camera with more photos is the reference; the other one is adjusted
        base, other = sorted(pair, key=lambda r: (-count[r["camera"]], r["camera"]))
        # every camera with a stored difference (the reference keeps a 0) is already in step
        stored = rev.camera_clock()
        if stored and base["camera"] not in stored:
            if other["camera"] not in stored:
                raise ValueError(UNLINKED_TEXT)  # a second set would be mixed with the first
            base, other = other, base  # the one already in step stays where it is
        seconds = int(
            session._capture_epoch(base["capture"])
            + stored.get(base["camera"], 0)
            - session._capture_epoch(other["capture"])
        )
        new = {base["camera"]: 0, **stored, other["camera"]: seconds}
        order, members = _reorder(layout, new)
        moved = sum(1 for old, now in zip(layout, order, strict=True) if old["id"] != now["id"])
        sorted_inside = any(
            [m["id"] for m in members[g["id"]]] != [m["id"] for m in g["members"]]
            for g in layout
            if g["id"] in members
        )
        changed = new != stored or moved > 0 or sorted_inside
        if apply and changed:
            rev._apply_clock(layout, order, members, new)
        label = session._camera_label_for([other["camera"]])
        answer = {
            "camera": label,
            "diferenca": seconds,
            "grupos_mudam": moved,
            "aplicado": apply,
            "texto": _clock_text(label, seconds, moved, sorted_inside, apply, changed),
        }
        if apply:
            answer["state"] = rev.get_state()
    return answer


# RELOGIO-END


class RegroupManager:
    """One background comparison per session; the preview lives in memory only."""

    def __init__(self):
        self._lock = threading.RLock()
        self._runs = {}
        self._threads = set()
        self._closed = False

    def body(self, rev):
        with self._lock:
            run = self._runs.get(rev.session_id)
            if run is None:
                state, done, total, text, preview = "nenhuma", 0, 0, NEVER_TEXT, None
            else:
                state, done, total, preview = run.state, run.done, run.total, run.preview
                text = run.text
                if state == "calculando":
                    text = f"Comparando a luz das fotos: {done} de {total}."
        return {"estado": state, "feitas": done, "total": total, "texto": text, "previa": preview}

    def start(self, rev, cameras=False):
        rev._require_origin()
        with rev._lock:
            source_dir = Path(rev._session_row()["source_dir"])
            layout = _layout(rev)
        with self._lock:
            if self._closed:
                raise ValueError(CLOSING_TEXT)
            current = self._runs.get(rev.session_id)
            if current is not None and current.state == "calculando":
                raise Running(RUNNING_TEXT)
            run = _Run(sum(len(g["members"]) for g in layout))
            run.fingerprint = _fingerprint(layout)
            run.thread = threading.Thread(
                target=self._work,
                args=(rev, run, source_dir, layout, cameras),
                name=f"fotolote-regroup-{rev.session_id}",
                daemon=True,
            )
            self._runs[rev.session_id] = run
            self._threads = {t for t in self._threads if t.is_alive()} | {run.thread}
            run.thread.start()
            return self.body(rev)

    def _work(self, rev, run, source_dir, layout, cameras):
        """Never touches the database: closing the session meanwhile is harmless."""

        def check():
            if run.stop.is_set():
                raise _Stopped

        try:

            def one(row):
                if run.stop.is_set():
                    return None
                found = _measure(rev, source_dir, row)
                with self._lock:
                    run.done += 1
                return row["rel_path"], found

            rows = [m for g in layout for m in g["members"]]
            done = session._parallel(one, rows)  # at most session.WORKERS photos at a time
            if run.stop.is_set():
                return
            measured = {path: found for path, found in done if found is not None}
            preview, unions, by_hand = _plan(layout, measured, cameras, check)
            text = _ready_text(layout, preview, by_hand)
            with self._lock:
                run.preview, run.unions, run.text = preview, unions, text
                run.state = "pronta"
        except _Stopped:
            return
        except Exception as exc:  # noqa: BLE001 - never expose paths or tracebacks
            with self._lock:
                run.state = "falhou"
            applog.log_event("reagrupar_falhou", erro=type(exc).__name__)

    def cancel(self, rev):
        with self._lock:
            run = self._runs.pop(rev.session_id, None)
            if run is not None:
                run.stop.set()
        return self.body(rev)

    def apply(self, rev, plan):
        """{"texto", "state"}; `Stale` (nothing changed) unless `plan` still fits the groups."""
        with self._lock, rev._lock:
            run = self._runs.get(rev.session_id)
            if run is None or run.state != "pronta" or run.preview["plano"] != plan:
                raise Stale(STALE_TEXT)
            layout = _layout(rev)
            if _fingerprint(layout) != run.fingerprint:
                del self._runs[rev.session_id]
                raise Stale(STALE_TEXT)
            count = _apply_unions(rev, layout, run.unions) if run.unions else None
            del self._runs[rev.session_id]
        if count is None:
            text = NOTHING_DONE_TEXT
        else:
            verb = "é" if count == 1 else "são"
            text = f"Grupos juntados: agora {verb} {count}. Use Desfazer para voltar."
        return {"texto": text, "state": rev.get_state()}

    def shutdown(self, timeout=5.0):
        with self._lock:
            self._closed = True
            for run in self._runs.values():
                run.stop.set()
            self._runs.clear()
            threads = list(self._threads)
        limit = time.monotonic() + timeout  # for all of them together
        for thread in threads:
            thread.join(max(limit - time.monotonic(), 0))


def serve(handler, method, path, payload):
    """The four routes; False when `path` is not one of them. Token and host are already
    checked by the server."""
    match = ROUTE.fullmatch(path)
    if not match:
        return False
    session_id, action = match.groups()
    if method == "GET" and action:
        return False
    manager = handler.server.regroups
    try:
        try:
            rev = handler.server.get_session(session_id)
        except ValueError:
            handler._send_json(404, {"erro": NOT_FOUND_TEXT})
            return True
        if method == "GET":
            handler._send_json(200, manager.body(rev))
        elif action == "cancel":
            handler._send_json(200, manager.cancel(rev))
        elif action == "apply":
            plan = payload.get("plano")
            if not isinstance(plan, str):
                raise ValueError(session.BAD_REQUEST_TEXT)
            handler._send_json(200, manager.apply(rev, plan))
        else:
            cameras = payload.get("cameras", False)
            if type(cameras) is not bool:
                raise ValueError(session.BAD_REQUEST_TEXT)
            handler._send_json(202, manager.start(rev, cameras))
    except (Running, Stale) as refused:
        handler._send_json(409, {"erro": str(refused)})
    except ValueError as refused:  # plain messages written for the screen
        handler._send_json(400, {"erro": str(refused)})
    except (TypeError, AttributeError, KeyError, OSError, sqlite3.Error) as failure:
        if not handler._save_failure(path, failure):
            handler._send_json(400, {"erro": FAILURE_TEXT})
    return True
