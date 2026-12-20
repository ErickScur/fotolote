"""Diário local de um lote. Os registros não concedem aprovação."""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

STEPS = ("plan", "red", "build", "verify", "review", "docs")


DELIVERED = ("Aceita", "Em validação")


def check_order(ids, items, before=()):
    """Dependencies count once technically delivered; human acceptance never gates a lot."""
    if not ids or len(set(ids)) != len(ids) or set(ids) & set(before):
        raise ValueError("lote vazio ou repetido")
    accepted = {k for k, item in items.items() if item["state"] == "Aceita"}
    ready = {k for k, item in items.items() if item["state"] in DELIVERED} | set(before)
    for key in ids:
        if key not in items or key in accepted:
            raise ValueError(f"feature desconhecida ou já aceita: {key}")
        missing = set(items[key]["deps"]) - ready
        if missing:
            raise ValueError(f"{key} depende de {sorted(missing)}")
        ready.add(key)


def new_run(ids, items):
    check_order(ids, items)
    return {"ids": ids, "current": ids[0], "next": "plan", "blocked": False, "history": []}


def extend(run, ids, items):
    """Append features to a lot without touching its history."""
    check_order(ids, items, before=run["ids"])
    longer = dict(run, ids=[*run["ids"], *ids])
    if run["next"] == "done":
        longer.update(current=ids[0], next="plan")
    return longer


def advance(run, event, note):
    if not note.strip() or len(note) > 500 or run["next"] == "done":
        raise ValueError("evidência inválida ou lote encerrado")
    if run["blocked"]:
        allowed = {"resume"}
    else:
        allowed = {run["next"], "block", "skip"}
        if run["next"] in ("verify", "review", "docs"):
            allowed.add("repair")
    if event not in allowed:
        raise ValueError(f"esperado: {sorted(allowed)}")
    current, step = run["current"], run["next"]
    entry = {"feature": current, "event": event, "note": note, "at": datetime.now(UTC).isoformat()}
    if event == "repair":
        step = "red"
    elif event in ("docs", "skip"):
        pos = run["ids"].index(current) + 1
        current = run["ids"][pos] if pos < len(run["ids"]) else None
        step = "plan" if current else "done"
    elif event in STEPS:
        step = STEPS[STEPS.index(event) + 1]
    return dict(
        run, blocked=event == "block", current=current, next=step, history=[*run["history"], entry]
    )


def folder(root: Path):
    path = root / "local" / "harness"
    if path.resolve() != root.resolve() / "local" / "harness":
        raise ValueError("atalho no diretório do diário")
    return path


def read_run(root):
    path = folder(root) / "run.json"
    if path.is_symlink():
        raise ValueError("diário não pode ser link")
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf8"))
    ids = data["ids"]
    if not isinstance(ids, list) or not all(isinstance(k, str) for k in ids):
        raise ValueError("IDs inválidos")
    check = new_run(ids, {k: {"state": "Proposta", "deps": []} for k in ids})
    for entry in data["history"]:
        if check["current"] != entry["feature"]:
            raise ValueError("histórico incompatível")
        check = advance(check, entry["event"], entry["note"])
    if dict(check, history=data["history"]) != data:
        raise ValueError("diário inconsistente")
    return data


def write_atomic(path, data):
    with NamedTemporaryFile("w", encoding="utf8", dir=path.parent, delete=False) as temp:
        json.dump(data, temp, ensure_ascii=False, indent=2)
    source = Path(temp.name)
    try:
        source.replace(path)
    finally:
        source.unlink(missing_ok=True)


def archive(directory, previous):
    stamp = datetime.fromisoformat(previous["history"][-1]["at"])
    path = directory / stamp.strftime("run-%Y%m%dT%H%M%S%f.json")
    if path.is_symlink():
        raise ValueError("arquivo histórico inválido")
    if path.exists():
        if json.loads(path.read_text(encoding="utf8")) != previous:
            raise ValueError("histórico divergente")
        return
    write_atomic(path, previous)


def save(root, run, *, expected=None):
    directory = folder(root)
    directory.mkdir(parents=True, exist_ok=True)
    lock = directory / "writer.sqlite"
    if lock.is_symlink():
        raise ValueError("trava inválida")
    # SQLite releases the cross-process writer lock even if a process crashes.
    try:
        with closing(sqlite3.connect(lock, timeout=5)) as db:
            db.execute("BEGIN IMMEDIATE")
            if read_run(root) != expected:
                raise ValueError("diário obsoleto, consulte brief")
            if expected and expected["next"] == "done":
                archive(directory, expected)
            write_atomic(directory / "run.json", run)
    except sqlite3.Error as exc:
        raise ValueError("diário ocupado ou indisponível") from exc
