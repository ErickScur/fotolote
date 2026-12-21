"""F12 queue: one rehearsal at a time, failure isolation, pause/cancel, summary and recovery."""

import hashlib
import json
import shutil
import sqlite3
import threading
import time
from contextlib import closing, suppress
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from fotolote import export, queue, session

GIB = 1024**3


class NoFaces:
    available = True

    def detect(self, linear):
        return []


def write_source(path, shift=0):
    path.parent.mkdir(parents=True, exist_ok=True)
    xs, ys = np.meshgrid(np.arange(120), np.arange(90))
    pixels = np.stack([60 + xs // 2 + shift, 90 + ys // 2 + shift, 150 - xs // 3], axis=-1)
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON CORPORATION", "NIKON D750"
    exif.get_ifd(34665).update({36867: "2026:06:15 18:00:00", 34855: 400, 40961: 1})
    image = Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8), "RGB")
    image.save(path, "JPEG", exif=exif, quality=94)


def tree_hashes(root):
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(Path(root).rglob("*"))
        if p.is_file()
    }


def wait_for(predicate, timeout=30.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.01)
    raise AssertionError("tempo esgotado esperando a condição")


class FakeKeep:
    def __init__(self, available=True):
        self._available = available
        self.events = []

    def available(self):
        return self._available

    def acquire(self):
        self.events.append(("acquire", threading.current_thread().name))

    def release(self):
        self.events.append(("release", threading.current_thread().name))


class Gate:
    """Holds the first photo in progress until the test lets it go."""

    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()
        self.calls = 0

    def __call__(self, path, kind, controls):
        self.calls += 1
        if self.calls == 1:
            self.entered.set()
            assert self.release.wait(20), "gate nunca liberado"
        return export.render_linear(path, kind, controls)


class Counting:
    def __init__(self):
        self.calls = []

    def __call__(self, path, kind, controls):
        self.calls.append(Path(path).name)
        return export.render_linear(path, kind, controls)


class World:
    def __init__(self, root):
        self.root = Path(root)
        self.db = self.root / "estado" / "revisao.sqlite"
        self.sessions = {}
        self.runners = []

    def ensaio(self, name, photos=3, approve=True, corrupt=True):
        source = self.root / name
        for i in range(photos):
            write_source(source / f"{name}_{i}.jpg", shift=i * 7)
        if corrupt:
            (source / "QUEBRADA.jpg").write_bytes(b"corrupt")
        rev = session.create_session(self.db, source, detector=NoFaces())
        if approve:
            for photo in rev.get_state()["photos"]:
                if photo["readable"]:
                    rev.set_approval(photo["id"], "approved")
        self.sessions[rev.session_id] = rev
        return rev

    def get_session(self, session_id):
        if session_id not in self.sessions:
            raise ValueError("Sessão não encontrada")
        return self.sessions[session_id]

    def dest(self, name):
        path = self.root / "saidas" / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    @staticmethod
    def lines(*dests, profile="pen_drive"):
        return [{"dest": str(d), "profile": profile, "color_space": "srgb"} for d in dests]

    def runner(self, **kw):
        store = queue.QueueStore(self.db)
        opts = {
            "get_session": self.get_session,
            "keep_awake": FakeKeep(),
            "free_memory": lambda: None,
            "free_disk": lambda path: 100 * GIB,
            "sleep": lambda seconds: None,
            "progress_ttl": 0,
            "cache_dir": self.root / "cache",
        }
        opts.update(kw)
        runner = queue.QueueRunner(store, **opts)
        self.runners.append(runner)
        return runner

    def enqueue(self, runner, rev, *dests, **kw):
        return runner.store.add(rev, self.lines(*dests), **kw)


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    yield w
    for runner in w.runners:
        with suppress(Exception):
            runner.shutdown(10)
    for rev in w.sessions.values():
        with suppress(Exception):
            rev.close()


def finished(runner, *states):
    states = states or ("terminada", "parada")
    return wait_for(lambda: runner.snapshot()["estado"] in states and runner.snapshot())


def by_name(snapshot_or_summary, key="entradas"):
    return {e["nome"]: e for e in snapshot_or_summary[key]}


def assert_sum(ensaio, readable):
    assert sum(ensaio["fotos"].values()) == readable, ensaio["fotos"]


# ------------------------------------------------------------------- order and isolation


def test_two_entries_run_one_after_another_in_order_and_originals_stay_intact(world):
    a, b = world.ensaio("ensA"), world.ensaio("ensB")
    hashes = {n: tree_hashes(world.root / n) for n in ("ensA", "ensB")}
    events = []

    def tracked(rev, lines, **kw):
        events.append(("start", rev.session_id))
        time.sleep(0.05)
        result = export.run_export_multi(rev, lines, **kw)
        events.append(("end", rev.session_id))
        return result

    runner = world.runner(export_fn=tracked)
    world.enqueue(runner, a, world.dest("ensA"))
    world.enqueue(runner, b, world.dest("ensB"))
    runner.start(False)
    snap = finished(runner)
    assert snap["estado"] == "terminada"
    assert events == [
        ("start", a.session_id),
        ("end", a.session_id),
        ("start", b.session_id),
        ("end", b.session_id),
    ]
    assert [e["estado"] for e in snap["entradas"]] == ["pronta", "pronta"]
    assert len(list(world.dest("ensA").glob("*.jpg"))) == 3
    assert len(list(world.dest("ensB").glob("*.jpg"))) == 3
    assert {n: tree_hashes(world.root / n) for n in hashes} == hashes
    summary = snap["resumo"]
    assert summary["texto"].startswith("2 ensaios prontos")
    assert {e["sessao"] for e in summary["ensaios"]} == {a.session_id, b.session_id}
    for ensaio in summary["ensaios"]:
        assert set(ensaio) == {
            "entrada",
            "sessao",
            "nome",
            "estado",
            "texto",
            "fotos",
            "destinos",
            "pendencias",
        }
        assert ensaio["estado"] == "pronta" and ensaio["pendencias"] == []
        assert_sum(ensaio, 3)
        assert ensaio["fotos"] == {"gravadas": 3, "nao_aprovadas": 0, "com_falha": 0, "faltando": 0}
    assert {"quando", "duracao_segundos", "texto", "ensaios"} == set(summary)


def test_move_changes_the_run_order(world):
    a, b = world.ensaio("ensA"), world.ensaio("ensB")
    order = []

    def tracked(rev, lines, **kw):
        order.append(rev.session_id)
        return export.run_export_multi(rev, lines, **kw)

    runner = world.runner(export_fn=tracked)
    world.enqueue(runner, a, world.dest("ensA"))
    entry_b = world.enqueue(runner, b, world.dest("ensB"))
    snap = runner.move(entry_b["id"], "subir")
    assert [e["nome"] for e in snap["entradas"]] == ["ensB", "ensA"]
    assert [e["posicao"] for e in snap["entradas"]] == [1, 2]
    runner.move(entry_b["id"], "subir")  # already first: nothing happens, no error
    runner.start(False)
    finished(runner)
    assert order == [b.session_id, a.session_id]


def test_no_space_for_the_first_stops_only_it_and_the_second_is_written(world):
    a, b = world.ensaio("ensA"), world.ensaio("ensB")

    def disk_usage(path):
        return SimpleNamespace(free=10 if "ensA" in str(path) else 10**12)

    runner = world.runner(disk_usage=disk_usage)
    world.enqueue(runner, a, world.dest("ensA"))
    world.enqueue(runner, b, world.dest("ensB"))
    runner.start(False)
    snap = finished(runner, "terminada")
    ens = by_name(snap)
    assert ens["ensA"]["estado"] == "parou" and "espaço" in ens["ensA"]["motivo"]
    assert ens["ensB"]["estado"] == "pronta"
    assert list(world.dest("ensA").iterdir()) == []
    summary = by_name(snap["resumo"], "ensaios")
    assert summary["ensA"]["pendencias"][0]["acao"] == "retry"
    assert_sum(summary["ensA"], 3)
    assert summary["ensA"]["fotos"]["faltando"] == 3
    assert snap["resumo"]["texto"] == "1 ensaio pronto. 1 ensaio precisa de você."


def test_destination_vanishing_stops_the_first_and_retry_finishes_it(world):
    a, b = world.ensaio("ensA", photos=4), world.ensaio("ensB")
    dest_a = world.dest("ensA")
    calls = []

    def vanish(path, kind, controls):
        calls.append(Path(path).name)
        if len(calls) == 3:
            shutil.rmtree(dest_a)
        return export.render_linear(path, kind, controls)

    runner = world.runner(render=vanish)
    entry_a = world.enqueue(runner, a, dest_a)
    world.enqueue(runner, b, world.dest("ensB"))
    runner.start(False)
    snap = finished(runner, "terminada")
    ens = by_name(snap)
    assert ens["ensA"]["estado"] == "parou"
    assert "removido" in ens["ensA"]["motivo"] and str(world.root) not in ens["ensA"]["motivo"]
    assert ens["ensB"]["estado"] == "pronta"
    resumo_a = by_name(snap["resumo"], "ensaios")["ensA"]
    assert [p["acao"] for p in resumo_a["pendencias"]] == ["retry"]
    assert_sum(resumo_a, 4)

    dest_a.mkdir()
    runner.retry(entry_a["id"])
    runner.start(False)
    finished(runner, "terminada")
    assert len(list(dest_a.glob("*.jpg"))) == 4

    # a retry of finished work rewrites nothing: same bytes, same modification time
    before = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in dest_a.glob("*.jpg")}
    again = Counting()
    runner._render = again
    runner.store.finish(entry_a["id"], "parou", "teste")
    runner.retry(entry_a["id"])
    runner.start(False)
    finished(runner, "terminada")
    assert again.calls == []
    after = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in dest_a.glob("*.jpg")}
    assert after == before


def test_pause_then_start_keeps_what_was_written_and_renders_each_photo_once(world):
    a = world.ensaio("ensA", photos=4)
    dest = world.dest("ensA")
    gate = Gate()
    counting = Counting()

    def render(path, kind, controls):
        counting.calls.append(Path(path).name)
        return gate(path, kind, controls)

    runner = world.runner(render=render)
    entry = world.enqueue(runner, a, dest)
    runner.start(False)
    assert gate.entered.wait(20)
    assert runner.pause()["estado"] == "pausando"
    gate.release.set()
    snap = finished(runner, "parada")
    assert by_name(snap)["ensA"]["estado"] == "aguardando"
    written = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in dest.glob("*.jpg")}
    assert 1 <= len(written) < 4
    runner.start(False)
    finished(runner, "terminada")
    final = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in dest.glob("*.jpg")}
    assert len(final) == 4
    for name, stamp in written.items():
        assert final[name] == stamp
    assert len(counting.calls) == 4
    assert runner.store.get(entry["id"])["state"] == "pronta"


def test_pause_in_the_middle_puts_the_running_entry_back_on_top_and_stops_the_queue(world):
    a, b = world.ensaio("ensA", photos=4), world.ensaio("ensB")
    gate = Gate()
    runner = world.runner(render=gate)
    world.enqueue(runner, a, world.dest("ensA"))
    world.enqueue(runner, b, world.dest("ensB"))
    runner.start(False)
    assert gate.entered.wait(20)
    assert runner.snapshot()["entradas"][0]["estado"] == "gravando"
    runner.pause()
    gate.release.set()
    snap = finished(runner, "parada")
    states = [(e["nome"], e["estado"]) for e in snap["entradas"]]
    assert states == [("ensA", "aguardando"), ("ensB", "aguardando")]
    assert 0 < snap["entradas"][0]["feitas"] < 4
    assert snap["resumo"] is not None
    assert list(world.dest("ensB").iterdir()) == []


def test_cancel_marks_the_running_entry_and_leaves_the_others_waiting(world):
    a, b = world.ensaio("ensA", photos=4), world.ensaio("ensB")
    gate = Gate()
    runner = world.runner(render=gate)
    world.enqueue(runner, a, world.dest("ensA"))
    world.enqueue(runner, b, world.dest("ensB"))
    runner.start(False)
    assert gate.entered.wait(20)
    runner.cancel()
    gate.release.set()
    snap = finished(runner, "parada")
    ens = by_name(snap)
    assert ens["ensA"]["estado"] == "cancelada" and ens["ensB"]["estado"] == "aguardando"
    resumo = by_name(snap["resumo"], "ensaios")["ensA"]
    assert [p["acao"] for p in resumo["pendencias"]] == ["retry"]
    assert list(world.dest("ensB").iterdir()) == []
    runner.cancel()  # nothing running: harmless
    runner.pause()


def test_unexpected_error_is_repeated_once_then_the_entry_stops_and_the_queue_goes_on(world):
    a, b = world.ensaio("ensA"), world.ensaio("ensB")
    seen = []

    def flaky(rev, lines, **kw):
        seen.append(rev.session_id)
        if rev.session_id == a.session_id:
            raise RuntimeError("falha em /Users/alguem/foto.nef")
        return export.run_export_multi(rev, lines, **kw)

    runner = world.runner(export_fn=flaky)
    entry = world.enqueue(runner, a, world.dest("ensA"))
    world.enqueue(runner, b, world.dest("ensB"))
    runner.start(False)
    snap = finished(runner, "terminada")
    ens = by_name(snap)
    assert seen.count(a.session_id) == 2
    assert ens["ensA"]["estado"] == "parou" and ens["ensB"]["estado"] == "pronta"
    assert "alguem" not in json.dumps(snap) and "RuntimeError" not in json.dumps(snap)
    assert runner.store.get(entry["id"])["attempts"] == 2


def test_unexpected_error_that_goes_away_on_the_second_try_finishes_the_entry(world):
    a = world.ensaio("ensA")
    attempts = []

    def once(rev, lines, **kw):
        attempts.append(1)
        if len(attempts) == 1:
            raise OSError("travou")
        return export.run_export_multi(rev, lines, **kw)

    runner = world.runner(export_fn=once)
    world.enqueue(runner, a, world.dest("ensA"))
    runner.start(False)
    snap = finished(runner, "terminada")
    assert snap["entradas"][0]["estado"] == "pronta" and len(attempts) == 2


def test_export_already_running_for_that_session_stops_the_entry_without_repeating(world):
    a, b = world.ensaio("ensA"), world.ensaio("ensB")
    calls = []

    def busy(rev, lines, **kw):
        calls.append(rev.session_id)
        if rev.session_id == a.session_id:
            raise export.ExportError(export.BUSY_MESSAGE)
        return export.run_export_multi(rev, lines, **kw)

    runner = world.runner(export_fn=busy)
    world.enqueue(runner, a, world.dest("ensA"))
    world.enqueue(runner, b, world.dest("ensB"))
    runner.start(False)
    snap = finished(runner, "terminada")
    ens = by_name(snap)
    assert calls.count(a.session_id) == 1
    assert ens["ensA"]["estado"] == "parou" and "tela" in ens["ensA"]["motivo"]
    assert ens["ensB"]["estado"] == "pronta"


def test_low_memory_waits_the_configured_times_then_stops_the_entry_and_goes_on(world):
    a, b = world.ensaio("ensA"), world.ensaio("ensB")
    sleeps = []
    readings = {"free": 100 * 1024**2}

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 4:  # memory recovers while the second entry waits
            readings["free"] = 8 * GIB

    runner = world.runner(
        free_memory=lambda: readings["free"],
        sleep=sleep,
        memory_attempts=3,
        memory_wait_seconds=30,
    )
    world.enqueue(runner, a, world.dest("ensA"))
    world.enqueue(runner, b, world.dest("ensB"))
    runner.start(False)
    snap = finished(runner, "terminada")
    ens = by_name(snap)
    assert sleeps == [30, 30, 30, 30]
    assert ens["ensA"]["estado"] == "parou" and "memória" in ens["ensA"]["motivo"]
    assert ens["ensB"]["estado"] == "pronta"


def test_unknown_memory_never_blocks(world):
    a = world.ensaio("ensA")
    runner = world.runner(free_memory=lambda: None)
    world.enqueue(runner, a, world.dest("ensA"))
    runner.start(False)
    assert finished(runner, "terminada")["entradas"][0]["estado"] == "pronta"


def test_low_disk_for_database_or_previews_stops_the_queue_with_a_notice(world):
    a = world.ensaio("ensA")
    asked = []

    def free_disk(path):
        asked.append(Path(path))
        return 10 * 1024**2

    export_calls = []
    runner = world.runner(
        free_disk=free_disk, export_fn=lambda *a, **k: export_calls.append(1) or {}
    )
    world.enqueue(runner, a, world.dest("ensA"))
    runner.start(False)
    snap = finished(runner, "parada")
    assert snap["aviso"] and "espaço" in snap["aviso"] and str(world.root) not in snap["aviso"]
    assert snap["entradas"][0]["estado"] == "aguardando" and export_calls == []
    assert world.db.parent in asked
    assert snap["resumo"] is not None and snap["resumo"]["ensaios"] == []
    before = len(asked)
    runner.start(False)  # starting again clears the old notice and tries again
    finished(runner, "parada")
    assert len(asked) > before


def test_keep_awake_is_taken_in_the_queue_thread_and_released_on_every_ending(world):
    a, b = world.ensaio("ensA", photos=4), world.ensaio("ensB")
    keep = FakeKeep()
    gate = Gate()
    runner = world.runner(keep_awake=keep, render=gate)
    world.enqueue(runner, a, world.dest("ensA"))
    runner.start(True)
    assert gate.entered.wait(20)
    assert keep.events == [("acquire", queue.THREAD_NAME)]
    runner.pause()
    gate.release.set()
    finished(runner, "parada")
    assert keep.events[-1] == ("release", queue.THREAD_NAME) and len(keep.events) == 2

    runner.start(True)  # finishes normally
    finished(runner, "terminada")
    assert [e[0] for e in keep.events] == ["acquire", "release", "acquire", "release"]
    assert {e[1] for e in keep.events} == {queue.THREAD_NAME}

    world.enqueue(runner, b, world.dest("ensB"))  # cancel
    gate2 = Gate()
    runner._render = gate2
    runner.start(True)
    assert gate2.entered.wait(20)
    runner.cancel()
    gate2.release.set()
    finished(runner, "parada")
    assert [e[0] for e in keep.events][-2:] == ["acquire", "release"]


def test_keep_awake_released_when_the_export_raises(world):
    a = world.ensaio("ensA")
    keep = FakeKeep()

    def boom(rev, lines, **kw):
        raise RuntimeError("x")

    runner = world.runner(keep_awake=keep, export_fn=boom)
    world.enqueue(runner, a, world.dest("ensA"))
    runner.start(True)
    finished(runner, "terminada")
    assert [e[0] for e in keep.events] == ["acquire", "release"]


def test_keep_awake_not_taken_when_not_asked_or_not_available(world):
    a = world.ensaio("ensA")
    keep = FakeKeep(available=False)
    runner = world.runner(keep_awake=keep)
    world.enqueue(runner, a, world.dest("ensA"))
    snap = runner.snapshot()
    assert snap["manter_acordado_disponivel"] is False and snap["manter_acordado"] is False
    runner.start(True)
    snap = finished(runner, "terminada")
    assert keep.events == [] and snap["manter_acordado"] is False
    ok = FakeKeep()
    runner2 = world.runner(keep_awake=ok)
    assert runner2.snapshot()["manter_acordado_disponivel"] is True
    runner2.store.add(world.ensaio("ensB"), world.lines(world.dest("ensB")))
    runner2.start(False)
    finished(runner2, "terminada")
    assert ok.events == []


def test_keep_awake_is_released_when_the_queue_thread_itself_fails(world, monkeypatch):
    a = world.ensaio("ensA")
    keep = FakeKeep()
    runner = world.runner(keep_awake=keep)
    world.enqueue(runner, a, world.dest("ensA"))

    def boom(*args, **kwargs):
        raise sqlite3.OperationalError("banco travado")

    monkeypatch.setattr(runner.store, "claim", boom)
    runner.start(True)
    snap = finished(runner, "parada")
    assert [e[0] for e in keep.events] == ["acquire", "release"]
    assert snap["aviso"] and "banco" in snap["aviso"]


# ------------------------------------------------------------------------ photo accounting


def test_photo_with_approval_withdrawn_before_the_start_is_not_written(world):
    a = world.ensaio("ensA", photos=4)
    runner = world.runner()
    world.enqueue(runner, a, world.dest("ensA"))
    victim = next(p for p in a.get_state()["photos"] if p["readable"])
    a.set_approval(victim["id"], "review")
    runner.start(False)
    snap = finished(runner, "terminada")
    assert len(list(world.dest("ensA").glob("*.jpg"))) == 3
    resumo = snap["resumo"]["ensaios"][0]
    assert resumo["fotos"] == {"gravadas": 3, "nao_aprovadas": 1, "com_falha": 0, "faltando": 0}
    assert_sum(resumo, 4)
    assert resumo["pendencias"] == []  # unapproved photos are only a number


def test_failed_photo_is_counted_and_asks_the_user_to_open_the_rehearsal(world):
    a, b = world.ensaio("ensA"), world.ensaio("ensB")

    def render(path, kind, controls):
        if Path(path).name == "ensA_1.jpg":
            raise ValueError("não revela")
        return export.render_linear(path, kind, controls)

    runner = world.runner(render=render)
    world.enqueue(runner, a, world.dest("ensA"))
    world.enqueue(runner, b, world.dest("ensB"))
    runner.start(False)
    snap = finished(runner, "terminada")
    resumo = by_name(snap["resumo"], "ensaios")
    assert resumo["ensA"]["fotos"] == {
        "gravadas": 2,
        "nao_aprovadas": 0,
        "com_falha": 1,
        "faltando": 0,
    }
    assert_sum(resumo["ensA"], 3)
    pend = resumo["ensA"]["pendencias"]
    assert [p["acao"] for p in pend] == ["abrir"] and "1 foto" in pend[0]["texto"]
    assert snap["resumo"]["texto"] == "1 ensaio pronto. 1 ensaio precisa de você."


def test_two_destinations_report_each_one(world):
    a = world.ensaio("ensA")
    runner = world.runner()
    lines = [
        *world.lines(world.dest("ensA1")),
        *world.lines(world.dest("ensA2"), profile="banlek"),
    ]
    runner.store.add(a, lines)
    runner.start(False)
    snap = finished(runner, "terminada")
    ensaio = snap["resumo"]["ensaios"][0]
    assert ensaio["fotos"]["gravadas"] == 3 and len(ensaio["destinos"]) == 2
    assert {d["rotulo"] for d in ensaio["destinos"]} == {"Pen Drive", "Banlek"}
    for d in ensaio["destinos"]:
        assert d["estado"] == "concluida" and d["feitas"] == d["total"] == 3
        assert d["motivo"] is None
    assert "2 pastas" in ensaio["texto"]


# --------------------------------------------------------------------------- snapshot


def test_snapshot_shape_names_without_full_path_and_ordering(world):
    a, b, c = world.ensaio("ensA"), world.ensaio("ensB"), world.ensaio("ensC")
    runner = world.runner()
    first = world.enqueue(runner, a, world.dest("ensA"))
    world.enqueue(runner, b, world.dest("ensB"))
    snap = runner.snapshot()
    assert set(snap) == {
        "estado",
        "manter_acordado",
        "manter_acordado_disponivel",
        "aviso",
        "entradas",
        "resumo",
    }
    assert snap["estado"] == "parada" and snap["aviso"] is None and snap["resumo"] is None
    entry = snap["entradas"][0]
    assert set(entry) == {
        "id",
        "sessao",
        "nome",
        "prioridade",
        "posicao",
        "estado",
        "motivo",
        "destinos",
        "fotos_aprovadas",
        "feitas",
        "total",
        "texto",
    }
    assert entry["id"] == first["id"] and entry["sessao"] == a.session_id
    assert entry["nome"] == "ensA" and "/" not in entry["nome"] and "\\" not in entry["nome"]
    assert entry["estado"] == "aguardando" and entry["motivo"] is None
    assert (entry["fotos_aprovadas"], entry["feitas"], entry["total"]) == (3, 0, 3)
    assert entry["texto"] == "3 fotos para gravar em 1 pasta."
    assert set(entry["destinos"][0]) == {"destino", "perfil", "rotulo", "estado", "feitas", "total"}
    assert entry["destinos"][0]["rotulo"] == "Pen Drive" and entry["destinos"][0]["estado"] is None
    third = world.enqueue(runner, c, world.dest("ensC"))
    runner.store.finish(first["id"], "pronta")
    order = [e["nome"] for e in runner.snapshot()["entradas"]]
    assert order == ["ensB", "ensC", "ensA"]  # waiting first, finished ones after
    runner.store.mark_running(third["id"])
    assert next(e["nome"] for e in runner.snapshot()["entradas"]) == "ensC"


def test_finished_list_is_limited_to_twenty_newest_first(world):
    runner = world.runner()
    rev = world.ensaio("ensA")
    ids = []
    for index in range(23):
        entry = runner.store.add(rev, world.lines(world.dest(f"d{index}")))
        runner.store.finish(entry["id"], "pronta")
        ids.append(entry["id"])
    listed = [e["id"] for e in runner.snapshot()["entradas"]]
    assert listed == ids[::-1][:20]


# --------------------------------------------------------------------- store: add and edit


def test_add_refusals_each_has_a_plain_message(world):
    a, b = world.ensaio("ensA"), world.ensaio("ensB")
    (world.root / "vazio").mkdir()
    empty = world.ensaio("vazio", photos=0, approve=False)  # only an unreadable file
    runner = world.runner()
    store = runner.store
    with pytest.raises(queue.QueueError, match="para gravar"):
        store.add(empty, world.lines(world.dest("vazio")))
    first = world.enqueue(runner, a, world.dest("ensA"))
    with pytest.raises(queue.QueueError, match="já está na fila"):
        store.add(a, world.lines(world.dest("ensA2")))
    with pytest.raises(queue.QueueError, match="outro ensaio"):
        store.add(b, world.lines(world.dest("ensA")))  # same folder
    with pytest.raises(queue.QueueError, match="outro ensaio"):
        store.add(b, world.lines(world.dest("ensA") / "dentro"))  # nested inside
    with pytest.raises(queue.QueueError, match="outro ensaio"):
        store.add(b, world.lines(world.dest("ensA").parent))  # contains it
    with pytest.raises(export.ExportError):
        store.add(b, [{"dest": "relativa", "profile": "pen_drive", "color_space": "srgb"}])
    with pytest.raises(export.ExportError):
        store.add(b, world.lines(world.root / "ensB"))  # inside the originals
    with pytest.raises(export.ExportError):
        store.add(b, [])
    assert len(store.list_entries()) == 1
    # a finished entry no longer blocks the same ensaio or its folders
    store.finish(first["id"], "pronta")
    again = store.add(a, world.lines(world.dest("ensA")))
    assert again["state"] == "aguardando"
    store.finish(again["id"], "parou", "x")
    assert store.add(b, world.lines(world.dest("ensA")))["state"] == "aguardando"


def test_remove_retry_and_move_rules(world):
    a, b = world.ensaio("ensA"), world.ensaio("ensB")
    runner = world.runner()
    one = world.enqueue(runner, a, world.dest("ensA"))
    two = world.enqueue(runner, b, world.dest("ensB"))
    store = runner.store
    store.mark_running(one["id"])
    with pytest.raises(queue.QueueError, match="Pause a fila"):
        runner.remove(one["id"])
    with pytest.raises(queue.QueueError):
        runner.move(one["id"], "subir")  # only waiting entries move
    with pytest.raises(queue.QueueError):
        runner.retry(two["id"])  # waiting entries do not need it
    with pytest.raises(queue.QueueError):
        runner.move(two["id"], "de lado")
    with pytest.raises(queue.QueueNotFound):
        runner.remove(9999)
    with pytest.raises(queue.QueueNotFound):
        runner.move(9999, "subir")
    with pytest.raises(queue.QueueNotFound):
        runner.retry(9999)
    store.finish(one["id"], "parou", "motivo")
    store.add(a, world.lines(world.dest("ensA3")))  # same ensaio waits again
    with pytest.raises(queue.QueueError, match="já está na fila"):
        runner.retry(one["id"])
    snap = runner.remove(two["id"])
    assert two["id"] not in [e["id"] for e in snap["entradas"]]
    assert world.dest("ensB").is_dir()  # no folder was deleted


def test_retry_puts_a_stopped_entry_back_waiting_on_top(world):
    a, b = world.ensaio("ensA"), world.ensaio("ensB")
    runner = world.runner()
    one = world.enqueue(runner, a, world.dest("ensA"))
    world.enqueue(runner, b, world.dest("ensB"))
    runner.store.finish(one["id"], "parou", "motivo")
    snap = runner.retry(one["id"])
    assert [(e["nome"], e["estado"]) for e in snap["entradas"]] == [
        ("ensA", "aguardando"),
        ("ensB", "aguardando"),
    ]
    assert snap["entradas"][0]["motivo"] is None


def test_start_needs_a_waiting_entry_and_is_idempotent_while_running(world):
    a = world.ensaio("ensA", photos=4)
    runner = world.runner()
    with pytest.raises(queue.QueueError, match="Não há"):
        runner.start(False)
    gate = Gate()
    runner._render = gate
    world.enqueue(runner, a, world.dest("ensA"))
    first = runner.start(False)
    assert first["estado"] == "rodando"
    assert gate.entered.wait(20)
    assert runner.start(False)["estado"] == "rodando"
    assert len([t for t in threading.enumerate() if t.name == queue.THREAD_NAME]) == 1
    gate.release.set()
    finished(runner, "terminada")


def test_dismissing_the_summary_and_starting_again_clears_it(world):
    a, b = world.ensaio("ensA"), world.ensaio("ensB")
    runner = world.runner()
    world.enqueue(runner, a, world.dest("ensA"))
    runner.start(False)
    assert finished(runner, "terminada")["resumo"] is not None
    assert runner.dismiss_summary()["resumo"] is None
    assert runner.snapshot()["resumo"] is None
    world.enqueue(runner, b, world.dest("ensB"))
    runner.start(False)
    snap = finished(runner, "terminada")
    assert snap["resumo"]["texto"] == "1 ensaio pronto."  # only this run
    assert len(snap["resumo"]["ensaios"]) == 1


def test_summary_survives_a_new_runner_until_dismissed(world):
    a = world.ensaio("ensA")
    runner = world.runner()
    world.enqueue(runner, a, world.dest("ensA"))
    runner.start(False)
    finished(runner, "terminada")
    reopened = world.runner()
    assert reopened.snapshot()["resumo"]["texto"].startswith("1 ensaio pronto")


# -------------------------------------------------------------------------------- recovery


def test_recovery_after_a_crash_requeues_the_running_entry_and_summarises(world):
    a, b = world.ensaio("ensA"), world.ensaio("ensB")
    runner = world.runner()
    done = world.enqueue(runner, a, world.dest("ensA"))
    cut = world.enqueue(runner, b, world.dest("ensB"))
    runner.store.begin_run(False, "2000-01-01T00:00:00")
    runner.store.mark_running(done["id"])
    runner.store.finish(done["id"], "pronta")
    runner.store.mark_running(cut["id"])
    # the process died here: reopen on the same database
    reopened = world.runner()
    reopened.recover()
    snap = reopened.snapshot()
    assert snap["estado"] == "parada"
    assert [(e["nome"], e["estado"]) for e in snap["entradas"]] == [
        ("ensB", "aguardando"),
        ("ensA", "pronta"),
    ]
    assert snap["resumo"] is not None
    kinds = {e["nome"]: e["estado"] for e in snap["resumo"]["ensaios"]}
    assert kinds == {"ensA": "pronta", "ensB": "aguardando"}
    reopened.recover()  # idempotent
    assert reopened.snapshot()["resumo"]["ensaios"] == snap["resumo"]["ensaios"]


def test_recovery_without_anything_processed_makes_no_summary(world):
    a = world.ensaio("ensA")
    runner = world.runner()
    entry = world.enqueue(runner, a, world.dest("ensA"))
    runner.recover()
    assert runner.snapshot()["resumo"] is None
    assert runner.store.get(entry["id"])["state"] == "aguardando"


def test_recovered_entry_continues_where_it_stopped(world):
    a = world.ensaio("ensA", photos=4)
    gate = Gate()
    runner = world.runner(render=gate)
    entry = world.enqueue(runner, a, world.dest("ensA"))
    runner.start(False)
    assert gate.entered.wait(20)
    runner.pause()
    gate.release.set()
    finished(runner, "parada")
    runner.store.mark_running(entry["id"])  # as if the program had died mid-photo
    calls = Counting()
    reopened = world.runner(render=calls)
    reopened.recover()
    reopened.start(False)
    finished(reopened, "terminada")
    assert len(list(world.dest("ensA").glob("*.jpg"))) == 4
    assert len(calls.calls) < 4


def test_shutdown_pauses_waits_and_leaves_the_entry_waiting(world):
    a = world.ensaio("ensA", photos=4)
    gate = Gate()
    runner = world.runner(render=gate)
    entry = world.enqueue(runner, a, world.dest("ensA"))
    runner.start(False)
    assert gate.entered.wait(20)
    threading.Timer(0.2, gate.release.set).start()
    assert runner.shutdown(15) == set()
    assert runner.store.get(entry["id"])["state"] == "aguardando"
    assert not [t for t in threading.enumerate() if t.name == queue.THREAD_NAME]


def test_shutdown_reports_the_session_still_in_use_when_the_thread_will_not_stop(world):
    a = world.ensaio("ensA", photos=4)
    gate = Gate()
    runner = world.runner(render=gate)
    world.enqueue(runner, a, world.dest("ensA"))
    runner.start(False)
    assert gate.entered.wait(20)
    assert runner.shutdown(0.1) == {a.session_id}
    gate.release.set()
    finished(runner, "parada", "terminada")


# ------------------------------------------------------------------------ memory reading


MAC_VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                               10000.
Pages active:                            200000.
Pages inactive:                           20000.
Pages speculative:                         5000.
"""


def test_vm_stat_text_is_read_as_free_plus_inactive_plus_speculative():
    assert queue.parse_vm_stat(MAC_VM_STAT) == (10000 + 20000 + 5000) * 16384
    assert queue.parse_vm_stat("nada útil") is None
    assert queue.parse_vm_stat("") is None


def test_free_memory_readers_per_system_and_any_failure_means_unknown():
    sysconf = {"SC_AVPHYS_PAGES": 1000, "SC_PAGE_SIZE": 4096}
    assert queue.free_memory(platform="linux", sysconf=lambda name: sysconf[name]) == 4096000

    def broken(name):
        raise ValueError(name)

    assert queue.free_memory(platform="linux", sysconf=broken) is None
    assert queue.free_memory(platform="darwin", run=lambda cmd: MAC_VM_STAT) == 35000 * 16384
    assert queue.free_memory(platform="darwin", run=lambda cmd: "lixo") is None

    def fails(cmd):
        raise OSError("sem vm_stat")

    assert queue.free_memory(platform="darwin", run=fails) is None
    assert queue.free_memory(platform="win32", win_status=lambda: 5 * GIB) == 5 * GIB
    assert queue.free_memory(platform="win32", win_status=lambda: None) is None
    assert queue.free_memory(platform="plan9") is None


def test_default_free_disk_looks_at_the_nearest_existing_folder(tmp_path):
    assert queue.free_disk(tmp_path / "nao" / "existe") > 0


def test_store_survives_a_database_without_the_queue_tables(tmp_path):
    db = tmp_path / "vazio.sqlite"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE sessions (id TEXT)")
        conn.commit()
    store = queue.QueueStore(db)
    assert store.list_entries() == [] and store.get_summary() is None
    assert store.recover() == []
    missing = queue.QueueStore(tmp_path / "nada.sqlite")
    assert missing.list_entries() == []
    assert not (tmp_path / "nada.sqlite").exists()


@pytest.mark.parametrize("method", ["bump_attempts", "finish"])
def test_database_error_while_processing_never_leaves_an_entry_stuck_as_running(
    world, monkeypatch, method
):
    """Review finding: a sqlite error outside the inner try left the entry `gravando` forever."""
    a, b = world.ensaio("ensA"), world.ensaio("ensB")
    runner = world.runner()
    first = world.enqueue(runner, a, world.dest("ensA"))
    world.enqueue(runner, b, world.dest("ensB"))
    original = getattr(runner.store, method)
    fired = []

    def failing(*args, **kwargs):
        if not fired:
            fired.append(1)
            raise sqlite3.OperationalError("database is locked")
        return original(*args, **kwargs)

    monkeypatch.setattr(runner.store, method, failing)
    runner.start(False)
    wait_for(lambda: runner.snapshot()["estado"] != "rodando")
    assert fired
    assert runner.store.get(first["id"])["state"] != "gravando"
    assert all(e["estado"] != "gravando" for e in runner.snapshot()["entradas"])
    runner.start(False)
    snap = finished(runner, "terminada")
    assert {e["estado"] for e in snap["entradas"]} == {"pronta"}


def test_entry_that_wrote_nothing_because_files_exist_is_not_called_ready(world):
    """Review finding: reusing a folder with same-named files ended as `pronta` with 0 written."""
    a = world.ensaio("ensA")
    twin = world.root / "outro" / "ensA"
    for i in range(3):
        write_source(twin / f"ensA_{i}.jpg", shift=40 + i * 5)
    b = session.create_session(world.db, twin, detector=NoFaces())
    for photo in b.get_state()["photos"]:
        b.set_approval(photo["id"], "approved")
    world.sessions[b.session_id] = b
    shared = world.dest("mesma")
    runner = world.runner()
    world.enqueue(runner, a, shared)
    runner.start(False)
    finished(runner, "terminada")
    before = tree_hashes(shared)
    second = world.enqueue(runner, b, shared)
    runner.start(False)
    wait_for(lambda: runner.store.get(second["id"])["state"] not in ("aguardando", "gravando"))
    wait_for(lambda: runner.snapshot()["estado"] != "rodando")
    entry = runner.store.get(second["id"])
    assert tree_hashes(shared) == before
    assert entry["state"] == "parou"
    view = runner.entry_view(second["id"])
    assert "gravada" not in view["texto"] or "Nenhuma" in view["texto"]
    assert view["motivo"] and "/" not in view["motivo"]


def test_f26_queue_records_everything_not_left_out_without_any_approval(world):
    rev = world.ensaio("ensZ", photos=4, approve=False)  # nobody approved anything
    left = next(p for p in rev.get_state()["photos"] if p["readable"])
    rev.set_left_out(left["id"], True)
    runner = world.runner()
    world.enqueue(runner, rev, world.dest("ensZ"))
    runner.start(False)
    snap = finished(runner)
    assert snap["estado"] == "terminada"
    assert len(list(world.dest("ensZ").glob("*.jpg"))) == 3  # 4 readable minus the one left out
    fotos = snap["resumo"]["ensaios"][0]["fotos"]
    assert fotos["gravadas"] == 3 and fotos["com_falha"] == 0


# FILA-LEITURA-BEGIN
def test_a_stopped_queue_is_never_shown_with_an_entry_still_writing(world, monkeypatch):
    """The run may end between the two reads of the answer: the queue state and the entries
    must come from the same moment, never "parada" with an entry still "gravando"."""
    a = world.ensaio("ensA")
    runner = world.runner()
    world.enqueue(runner, a, world.dest("ensA"))
    real = runner.store.list_entries

    def entries_then_the_run_ends():
        out = real()
        out = [{**e, "state": "gravando"} for e in out]  # read while it was still writing
        with runner._lock:
            runner._phase = "parada"  # ... and the run ends right after
        return out

    with runner._lock:
        runner._phase = "rodando"
    monkeypatch.setattr(runner.store, "list_entries", entries_then_the_run_ends)
    snap = runner.snapshot()
    assert not (
        snap["estado"] == "parada" and any(e["estado"] == "gravando" for e in snap["entradas"])
    )


# FILA-LEITURA-END
