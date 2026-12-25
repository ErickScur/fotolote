"""F47: the kept thumbnails fit 2,000 photos; redo and adapt tell their progress and stop;
cancelling an opening leaves either no session or a whole one."""

import io
import json
import threading
import urllib.request

import numpy as np
import pytest
from PIL import Image

from fotolote import features, learnstore, opening, session, tone, web

NEUTRAL_EDIT = {**tone.neutral(), "exposure_ev": 1.234}


def photo(path, i, level=60):
    rng = np.random.default_rng(i)
    data = (rng.normal(level, 12, (96, 144, 3))).clip(0, 255).astype(np.uint8)
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON CORPORATION", "NIKON D750"
    sub = exif.get_ifd(34665)
    sub[40961] = 1
    sub[34855] = 400
    sub[36867] = f"2026:01:01 10:00:{i:02d}"
    Image.fromarray(data).save(path, "JPEG", quality=92, exif=exif)


class NoFaces:
    available = False


@pytest.fixture
def shoot(tmp_path):
    folder = tmp_path / "fotos"
    folder.mkdir()
    for i in range(8):
        photo(folder / f"f{i}.jpg", i)
    return folder


def open_shoot(tmp_path, shoot, **extra):
    return session.create_session(
        tmp_path / "banco.db", shoot, detector=NoFaces(), learn=False, **extra
    )


def touch_edits(rev):
    """The program's own edit, but no longer what it would propose: redo has work to do."""
    with rev._conn:
        rev._conn.execute(
            "UPDATE recipe_revisions SET controls_json = ?", (json.dumps(NEUTRAL_EDIT),)
        )


def written(rev):
    return tuple(
        rev._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in ("recipe_revisions", "undo_entries")
    )


@pytest.mark.parametrize("shape", [(171, 256, 3), (192, 256, 3), (256, 192, 3)])
def test_store_holds_two_thousand_thumbnails(shape):
    store = session._ThumbStore(session.THUMB_STORE_BYTES)
    thumb = np.broadcast_to(np.float32(0.5), shape)
    for i in range(2000):
        assert store.put(i, "s", thumb) is not None
    assert store.get(0, "s") is not None


def noisy_scene(seed):
    """A JPEG whose automatic edit sits on a decision edge (found by search)."""
    r = np.random.default_rng(seed)
    w, h = 1536, 1024
    base = np.zeros((h, w, 3), np.float32)
    yy, xx = np.mgrid[0:h, 0:w] / np.float32(h)
    a, b = r.uniform(0, 200), r.uniform(0, 255)
    g = xx / 1.5 if r.random() < 0.5 else yy
    base[:] = (a + (b - a) * g)[..., None] * r.uniform(0.6, 1.1, 3)
    for _ in range(int(r.integers(3, 30))):
        x, y = r.integers(0, w), r.integers(0, h)
        s = int(r.integers(20, 500))
        base[y : y + s, x : x + s] = r.uniform(0, 300, 3) if r.random() < 0.7 else 255
    base += r.normal(0, r.uniform(1, 30), (h, w, 1))
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON CORPORATION", "NIKON D750"
    exif.get_ifd(34665)[40961] = 1
    out = io.BytesIO()
    Image.fromarray(base.clip(0, 255).astype(np.uint8)).save(out, "JPEG", quality=90, exif=exif)
    return out.getvalue()


@pytest.mark.parametrize("seed", [9, 184])
def test_proposal_from_a_kept_thumbnail_is_within_one_hundredth(seed):
    data = noisy_scene(seed)
    thumb = features.linear_thumbnail(io.BytesIO(data), "jpeg")
    measured = {**features.measure(io.BytesIO(data), "jpeg", thumb=thumb), "iso": 400}
    store = session._ThumbStore(1 << 24)
    store.put("k", "s", thumb)
    kept = store.get("k", "s")
    assert kept.dtype == np.float32

    def proposal(pixels):
        entries = {"k": (pixels, measured)}
        return session._automatic_proposals(entries, (), NoFaces())["k"]["controls"]

    exact, back = proposal(thumb), proposal(kept)
    for key in ("exposure_ev", "shadows", "highlights", "temperature"):
        assert abs(exact.get(key, 0) - back.get(key, 0)) <= 0.01, key


def test_redo_reads_each_file_once_and_changes_nothing_right_after_opening(
    tmp_path, shoot, monkeypatch
):
    rev = open_shoot(tmp_path, shoot)
    reads = []
    real = opening.read_file
    monkeypatch.setattr(opening, "read_file", lambda p: reads.append(p.name) or real(p))
    thumbs = []
    real_thumb = features.linear_thumbnail

    def counting(path, kind, size=256):
        thumbs.append(path)
        return real_thumb(path, kind, size)

    monkeypatch.setattr(features, "linear_thumbnail", counting)
    assert rev.redo_automatic()["mudadas"] == 0
    assert sorted(reads) == [f"f{i}.jpg" for i in range(8)]
    assert len(thumbs) == 8
    assert all(hasattr(t, "read") for t in thumbs)  # from the bytes read, never from disk again
    rev.close()


def test_redo_tells_n_of_m_and_stop_leaves_no_revision_nor_undo(tmp_path, shoot, monkeypatch):
    rev = open_shoot(tmp_path, shoot)
    touch_edits(rev)
    before = written(rev)
    seen = []
    real = opening.read_file

    def reading(path):
        seen.append(rev.work_view())
        if len(seen) == 3:
            assert rev.work_cancel()["estado"] == "parando"
        return real(path)

    monkeypatch.setattr(opening, "read_file", reading)
    result = rev.redo_automatic()
    assert result["parado"] is True
    assert result["mudadas"] == 0
    assert result["texto"] == "Parado. Nenhuma foto mudou."
    assert seen[0]["total"] == 8
    assert seen[0]["texto"].startswith("Lendo as fotos: ")
    assert seen[0]["texto"].endswith(" de 8")
    assert len(seen) < 8, "the files after the stop are not read"
    assert written(rev) == before
    assert rev.work_view() is None
    monkeypatch.setattr(opening, "read_file", real)
    assert rev.redo_automatic()["mudadas"] == 8  # nothing was left half done
    rev.close()


@pytest.mark.parametrize("where", ["editing", "learning", "before the write"])
def test_redo_stopped_after_reading_writes_nothing(tmp_path, shoot, monkeypatch, where):
    rev = open_shoot(tmp_path, shoot)
    touch_edits(rev)
    before = written(rev)
    if where == "editing":
        real = tone.resolve

        def stopping(*args, **kwargs):
            rev.work_cancel()
            return real(*args, **kwargs)

        monkeypatch.setattr(tone, "resolve", stopping)
    else:
        owner, name = (session, "_learned_edits") if where == "learning" else (rev, "_redo_plan")
        real = getattr(owner, name)

        def stopping(*args, **kwargs):
            out = real(*args, **kwargs)
            rev.work_cancel()
            return out

        monkeypatch.setattr(owner, name, stopping)
    assert rev.redo_automatic()["parado"] is True
    assert written(rev) == before
    rev.close()


def selection_of(rev):
    photos = rev.get_state()["photos"]
    ids = [p["id"] for p in photos]
    return ids, ids[0]


@pytest.mark.parametrize("step", ["preview", "apply"])
def test_adapting_a_selection_tells_progress_and_stops(tmp_path, shoot, monkeypatch, step):
    rev = open_shoot(tmp_path, shoot)
    ids, reference = selection_of(rev)
    asked = {
        "source_ids": ids,
        "controls": {"exposure_ev": 1.5},
        "mode": "adaptar",
        "reference_source_id": reference,
    }
    before = written(rev)
    seen = []
    real = rev._read_for_adapt

    def reading(*args):
        seen.append(rev.work_view())
        if len(seen) == 3:
            rev.work_cancel()
        return real(*args)

    monkeypatch.setattr(rev, "_read_for_adapt", reading)
    method = rev.preview_selection_apply if step == "preview" else rev.apply_selection_controls
    result = method(**asked)
    assert result == {"parado": True, "texto": "Parado. Nenhuma foto mudou."}
    assert seen[0]["total"] == 8
    assert " de 8" in seen[0]["texto"]
    assert written(rev) == before
    assert rev.work_view() is None
    rev.close()


@pytest.mark.parametrize("point", ["before the database", "inside the transaction"])
def test_cancel_at_the_end_of_the_opening_leaves_no_session(tmp_path, shoot, monkeypatch, point):
    cancel = threading.Event()
    if point == "before the database":
        real_open = session._open_db

        def opening_db(path):
            cancel.set()
            return real_open(path)

        monkeypatch.setattr(session, "_open_db", opening_db)
    else:
        real_save = learnstore.save_base

        def saving(*args):
            cancel.set()
            return real_save(*args)

        monkeypatch.setattr(learnstore, "save_base", saving)
    with pytest.raises(session.OpenCancelled):
        open_shoot(tmp_path, shoot, cancel=cancel)
    assert session.list_library(tmp_path / "banco.db") == []
    conn = session._open_db(tmp_path / "banco.db")
    assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 0
    conn.close()


def test_opening_another_shoot_drops_the_kept_thumbnails_first(tmp_path, shoot, monkeypatch):
    open_shoot(tmp_path, shoot).close()
    assert session._THUMBS.used > 0
    held = []
    real = opening.gather

    def gathering(*args, **kwargs):
        held.append(session._THUMBS.used)
        return real(*args, **kwargs)

    monkeypatch.setattr(opening, "gather", gathering)
    open_shoot(tmp_path, shoot).close()
    assert held == [0]


def test_progress_routes_of_the_session(tmp_path, shoot, monkeypatch):
    rev = open_shoot(tmp_path, shoot)
    release = threading.Event()
    server = web.create_server(
        tmp_path / "banco.db", tmp_path / "cache", detector=NoFaces(), token="t" * 32
    )
    server.register_session(rev)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}/api/sessions/{rev.session_id}"

    def ask(path, method="GET"):
        headers = {"X-Fotolote-Token": server.token, "Content-Type": "application/json"}
        data = b"{}" if method == "POST" else None
        request = urllib.request.Request(base + path, data=data, headers=headers, method=method)
        with urllib.request.urlopen(request, timeout=30) as answer:
            return json.load(answer)

    try:
        assert ask("/progress") == {"estado": None}
        assert ask("/progress/cancel", "POST") == {"estado": None}
        started = threading.Event()
        real = opening.read_file

        def reading(path):
            started.set()
            release.wait(20)
            return real(path)

        monkeypatch.setattr(opening, "read_file", reading)
        answers = []
        redo = threading.Thread(target=lambda: answers.append(ask("/redo-automatic", "POST")))
        redo.start()
        assert started.wait(20)
        view = ask("/progress")
        assert view["estado"] == "lendo"
        assert (view["feitas"], view["total"], view["fracao"]) == (0, 8, 0.0)
        assert view["texto"] == "Lendo as fotos: 0 de 8"
        assert ask("/progress/cancel", "POST")["estado"] == "parando"
        release.set()
        redo.join(30)
        assert answers[0]["parado"] is True
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        thread.join(10)


def adapting(rev):
    ids, reference = selection_of(rev)
    return {
        "source_ids": ids,
        "controls": {"exposure_ev": 1.5},
        "mode": "adaptar",
        "reference_source_id": reference,
    }


def refused(call):
    with pytest.raises(session.ReviewRefused) as caught:
        call()
    return str(caught.value)


def test_a_second_long_work_is_refused_while_redo_runs(tmp_path, shoot, monkeypatch):
    rev = open_shoot(tmp_path, shoot)
    touch_edits(rev)
    asked = adapting(rev)
    token = rev.preview_selection_apply(**asked)["plano"]
    before = written(rev)
    real = opening.read_file
    said, views = [], []

    def reading(path):
        if not said:
            said.append(None)  # only the first file asks
            said.append(refused(rev.redo_automatic))
            said.append(refused(lambda: rev.preview_selection_apply(**asked)))
            said.append(refused(lambda: rev.apply_selection_controls(**asked, plan_token=token)))
            assert written(rev) == before
            views.append(rev.work_view())
        return real(path)

    monkeypatch.setattr(opening, "read_file", reading)
    assert rev.redo_automatic()["mudadas"] == 8
    redoing = "O programa está refazendo a edição automática deste ensaio. Espere terminar ou clique em Parar."
    assert said[1:] == [redoing] * 3
    assert views[0]["titulo"] == "Refazendo a edição automática"
    assert views[0]["total"] == 8, "the bar and the Stop are still the first one's"
    assert rev.work_view() is None
    assert token in rev._plans, "a refused apply does not spend the preview"
    rev.close()


def test_redo_is_refused_while_a_selection_is_adapted(tmp_path, shoot, monkeypatch):
    rev = open_shoot(tmp_path, shoot)
    real = rev._read_for_adapt
    said = []

    def reading(*args):
        if not said:
            said.append(None)
            said.append(refused(rev.redo_automatic))
        return real(*args)

    monkeypatch.setattr(rev, "_read_for_adapt", reading)
    assert "plano" in rev.preview_selection_apply(**adapting(rev))
    assert said[1].startswith("O programa está adaptando fotos deste ensaio.")
    rev.close()


def test_editing_goes_on_during_a_work_and_a_failed_work_frees_the_ensaio(
    tmp_path, shoot, monkeypatch
):
    rev = open_shoot(tmp_path, shoot)
    first = rev.get_state()["photos"][0]["id"]
    real = rev._redo_plan

    def failing(*args):
        rev.apply_individual_controls(first, {**tone.neutral(), "exposure_ev": -0.2})
        rev.set_approval(first, "approved")
        rev.undo()
        raise OSError("disco")

    monkeypatch.setattr(rev, "_redo_plan", failing)
    with pytest.raises(OSError):
        rev.redo_automatic()
    assert rev.work_view() is None
    monkeypatch.setattr(rev, "_redo_plan", real)
    assert "mudadas" in rev.redo_automatic()
    rev.close()


def test_stop_while_adapting_is_about_to_write_changes_nothing(tmp_path, shoot, monkeypatch):
    rev = open_shoot(tmp_path, shoot)
    asked = adapting(rev)
    token = rev.preview_selection_apply(**asked)["plano"]
    before = written(rev)
    real = rev._selection_alerts

    def stopping(plan):
        out = real(plan)
        rev.work_cancel()
        return out

    monkeypatch.setattr(rev, "_selection_alerts", stopping)
    assert rev.apply_selection_controls(**asked, plan_token=token)["parado"] is True
    assert written(rev) == before
    rev.close()


@pytest.mark.parametrize("work", ["redo", "adapt"])
def test_while_writing_the_bar_says_so_and_a_late_stop_promises_nothing(
    tmp_path, shoot, monkeypatch, work
):
    rev = open_shoot(tmp_path, shoot)
    touch_edits(rev)
    asked = adapting(rev)
    token = rev.preview_selection_apply(**asked)["plano"]
    real = rev._capture_snapshot
    views = []

    def capturing():
        views.append(rev.work_view())
        views.append(rev.work_cancel())
        return real()

    monkeypatch.setattr(rev, "_capture_snapshot", capturing)
    if work == "redo":
        result = rev.redo_automatic()
    else:
        result = rev.apply_selection_controls(**asked, plan_token=token)
    assert "parado" not in result and result["state"]
    for view in views:
        assert view["estado"] == "gravando"
        assert view["texto"] == "Gravando as mudanças…"
    rev.close()
