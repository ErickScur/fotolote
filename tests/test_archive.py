"""F20 core: relink by content, decision copy and restore (synthetic photos only)."""

import errno
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from fotolote import archive, color, export, preview, session


class NoFaces:
    available = True

    def detect(self, linear):
        return []


def make_photo(path, camera, capture, seed, size=(120, 100)):
    exif = Image.Exif()
    exif[271] = "NIKON CORPORATION"
    exif[272] = camera
    sub = exif.get_ifd(34665)
    sub.update(
        {
            36867: capture,
            34855: 400,
            33434: 0.01,
            33437: 4.0,
            37385: 0,
            40961: 1,
            42033: f"SN-{camera}",
        }
    )
    rng = np.random.default_rng(seed)
    base = 90 + (seed * 7) % 90
    pixels = np.clip(rng.normal(base, 12, (size[1], size[0], 3)), 0, 255).astype(np.uint8)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(pixels, "RGB").save(path, "JPEG", exif=exif, quality=94, subsampling=0)


def build_event(root, name="ensaio"):
    """Two cameras, both with files named IMG_0001..: same name, different content."""
    src = root / name
    for i in range(3):
        make_photo(src / "camA" / f"IMG_{i:04d}.jpg", "NIKON D750", f"2026:07:01 10:0{i}:00", i + 1)
        make_photo(
            src / "camB" / f"IMG_{i:04d}.jpg", "NIKON D7000", f"2026:07:01 10:0{i}:30", i + 50
        )
    return src


def tree(folder):
    out = {}
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder).as_posix()
        if path.is_symlink():
            out[rel] = ("link", os.readlink(path))
        elif path.is_file():
            out[rel] = ("file", hashlib.sha256(path.read_bytes()).hexdigest())
        else:
            out[rel] = ("dir", None)
    return out


def new_session(tmp_path, source, db="db/revisao.sqlite"):
    return session.create_session(tmp_path / db, source, detector=NoFaces())


def approve_all(rev):
    for photo in rev.get_state()["photos"]:
        if photo["readable"]:
            rev.set_approval(photo["id"], "approved", expected_revision=photo["recipe_revision_id"])


def portable_state(rev):
    """Serialised state without paths and without ids that depend on the session."""
    state = rev.get_state()
    names = {p["id"]: p["rel_path"] for p in state["photos"]}
    photos = sorted(
        (
            {
                "sha": rev._conn.execute(
                    "SELECT sha256 FROM sources WHERE id = ?", (p["id"],)
                ).fetchone()[0],
                "controls": p["controls"],
                "exception": p["is_exception"],
                "approval": p["approval"] and p["approval"]["status"],
                "revision": p["revision_number"],
                "reference": p["is_reference"],
                "group": p["group_id"],
            }
            for p in state["photos"]
        ),
        key=lambda d: (d["sha"], d["group"] or ""),
    )
    del names
    return state["summary"], photos


def wait_done(manager, rev, wanted=("pronta", "falhou", "cancelada", "aplicada"), timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = manager.status(rev)
        if status["estado"] in wanted:
            return status
        time.sleep(0.02)
    raise AssertionError("tempo esgotado")


# ------------------------------------------------------------------ source status


def test_source_status_present_renamed_emptied_and_missing_drive(tmp_path):
    source = build_event(tmp_path)
    rev = new_session(tmp_path, source)
    assert rev.source_status() == {"disponivel": True, "texto": None}
    assert rev.get_state()["origem"] == {"disponivel": True, "texto": None}

    moved = tmp_path / "outro_nome"
    source.rename(moved)
    status = rev.source_status()
    assert status["disponivel"] is False
    assert status["texto"] == (
        "Não foi possível encontrar a pasta das fotos deste ensaio. Ela pode ter mudado de lugar."
    )
    assert rev.get_state()["origem"] == status

    source.mkdir()  # same folder name back, but without the photos
    assert rev.source_status()["disponivel"] is False
    shutil.rmtree(source)
    moved.rename(source)
    assert rev.source_status()["disponivel"] is True
    rev.close()


def test_source_status_samples_at_most_twenty_files(tmp_path, monkeypatch):
    source = tmp_path / "grande"
    for i in range(30):
        make_photo(source / f"F_{i:03d}.jpg", "NIKON D750", f"2026:07:01 10:00:{i:02d}", i + 1)
    rev = new_session(tmp_path, source)
    calls = []
    real = os.path.isfile
    monkeypatch.setattr(os.path, "isfile", lambda p: calls.append(p) or real(p))
    assert rev.source_status()["disponivel"] is True
    assert 0 < len(calls) <= 20
    rev.close()


def test_source_status_unreachable_drive_is_unavailable_not_an_error(tmp_path):
    source = build_event(tmp_path)
    rev = new_session(tmp_path, source)
    rev._conn.execute("UPDATE sessions SET source_dir = ?", ("Z:\\unidade\\inexistente\\ensaio",))
    assert rev.source_status()["disponivel"] is False
    rev._conn.execute("UPDATE sessions SET source_dir = ?", ("x" * 5000,))
    assert rev.source_status()["disponivel"] is False
    rev.close()


# ------------------------------------------------------------------ cache clear


def reserved(index):
    return f"fotolote-{index:032x}.jpg"


def test_cache_clear_removes_only_reserved_files_at_top_level(tmp_path):
    cache_dir = tmp_path / "previas"
    outside = tmp_path / "fora.jpg"
    outside.write_bytes(b"alvo-do-link")
    (cache_dir / "entrega").mkdir(parents=True)
    (cache_dir / "entrega" / "foto.jpg").write_bytes(b"pronta")
    (cache_dir / "sub").mkdir()
    (cache_dir / "sub" / reserved(9)).write_bytes(b"dentro")
    (cache_dir / reserved(1)).write_bytes(b"a" * 100)
    (cache_dir / reserved(2)).write_bytes(b"b" * 50)
    (cache_dir / "alheia.jpg").write_bytes(b"alheia")
    (cache_dir / "fotolote-ABC.jpg").write_bytes(b"nome-curto")
    (cache_dir / "revisao.sqlite").write_bytes(b"banco")
    link = cache_dir / reserved(3)
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("links indisponíveis")
    cache = preview.ProxyCache(cache_dir)

    result = cache.clear()

    assert result["arquivos_removidos"] == 2  # F34: links are left alone
    assert result["bytes_liberados"] == 150
    assert not (cache_dir / reserved(1)).exists()
    assert not (cache_dir / reserved(2)).exists()
    assert os.path.lexists(link)
    assert outside.read_bytes() == b"alvo-do-link"
    assert (cache_dir / "sub" / reserved(9)).read_bytes() == b"dentro"
    assert (cache_dir / "entrega" / "foto.jpg").read_bytes() == b"pronta"
    assert (cache_dir / "alheia.jpg").exists()
    assert (cache_dir / "fotolote-ABC.jpg").exists()
    assert (cache_dir / "revisao.sqlite").read_bytes() == b"banco"
    assert cache.stats()["entries"] == 0


def test_cache_clear_tolerates_missing_folder_and_vanishing_files(tmp_path, monkeypatch):
    cache = preview.ProxyCache(tmp_path / "nao_existe")
    assert cache.clear() == {
        "arquivos_removidos": 0,
        "bytes_liberados": 0,
        "nao_removidos": 0,
        "bytes_nao_removidos": 0,
    }

    cache_dir = tmp_path / "previas"
    cache_dir.mkdir()
    (cache_dir / reserved(1)).write_bytes(b"x" * 10)
    (cache_dir / reserved(2)).write_bytes(b"y" * 10)
    cache = preview.ProxyCache(cache_dir)
    real = os.unlink

    def flaky(path, *args, **kwargs):
        real(path, *args, **kwargs)
        if str(path).endswith(reserved(1)):
            raise FileNotFoundError

    monkeypatch.setattr(os, "unlink", flaky)
    result = cache.clear()
    assert result["arquivos_removidos"] >= 1
    assert not list(cache_dir.iterdir())


def test_cache_is_rebuilt_after_clear(tmp_path):
    source = build_event(tmp_path)
    rev = new_session(tmp_path, source)
    cache = preview.ProxyCache(tmp_path / "previas")
    photo = next(p for p in rev.get_state()["photos"] if p["readable"])
    info = rev.get_source_for_preview(photo["id"])
    args = (info["source_dir"], info["rel_path"], info["kind"], info["sha256"])
    first = cache.get_preview(*args, controls=info["controls"])
    assert first.exists()
    assert cache.clear()["arquivos_removidos"] == 1
    assert not first.exists()
    again = cache.get_preview(*args, controls=info["controls"])
    assert again.exists() and again.read_bytes()
    rev.close()


# ------------------------------------------------------------------ scan and plan


def test_scan_folder_hashes_only_photo_types_without_following_links(tmp_path):
    folder = tmp_path / "pasta"
    make_photo(folder / "a.jpg", "NIKON D750", "2026:07:01 10:00:00", 1)
    make_photo(folder / "sub" / "b.JPG", "NIKON D750", "2026:07:01 10:00:01", 2)
    (folder / "nota.txt").write_text("texto")
    outside = tmp_path / "fora"
    make_photo(outside / "c.jpg", "NIKON D750", "2026:07:01 10:00:02", 3)
    try:
        (folder / "atalho").symlink_to(outside, target_is_directory=True)
        (folder / "d.jpg").symlink_to(outside / "c.jpg")
    except OSError:
        pytest.skip("links indisponíveis")
    (folder / "ilegivel.jpg").write_bytes(b"x")
    stats = {}
    seen = []
    found = archive.scan_folder(folder, on_progress=lambda a, b: seen.append((a, b)), stats=stats)
    paths = sorted(p for rels in found.values() for p in rels)
    assert paths == ["a.jpg", "ilegivel.jpg", "sub/b.JPG"]
    assert stats["ilegiveis"] == 0  # hashing needs no decoding: bytes are bytes
    assert seen and seen[-1] == (3, 3)
    assert hashlib.sha256((folder / "a.jpg").read_bytes()).hexdigest() in found


def test_scan_folder_counts_unreadable_files_and_stops_on_request(tmp_path, monkeypatch):
    folder = tmp_path / "pasta"
    for i in range(4):
        make_photo(folder / f"f{i}.jpg", "NIKON D750", f"2026:07:01 10:00:0{i}", i + 1)
    real = archive._file_digest

    def failing(path):
        if path.name == "f1.jpg":
            raise PermissionError
        return real(path)

    monkeypatch.setattr(archive, "_file_digest", failing)
    stats = {}
    found = archive.scan_folder(folder, stats=stats)
    assert stats["ilegiveis"] == 1
    assert sum(len(v) for v in found.values()) == 3
    monkeypatch.setattr(archive, "_file_digest", real)
    with pytest.raises(archive.Cancelled):
        archive.scan_folder(folder, should_stop=lambda: True)


def test_relink_whole_folder_moved_is_exact_and_reads_from_the_new_place(tmp_path):
    source = build_event(tmp_path)
    rev = new_session(tmp_path, source)
    new = tmp_path / "hd" / "ensaio_movido"
    new.parent.mkdir()
    shutil.move(str(source), str(new))
    assert rev.source_status()["disponivel"] is False

    plan = archive.plan_relink(rev, new)
    assert plan["encontradas"] == 6
    assert plan["faltando"] == 0 and plan["alteradas"] == 0 and plan["mudaram_de_lugar"] == 0
    assert plan["exata"] is True
    assert plan["texto"].startswith("As 6 fotos estão")
    archive.apply_relink(rev, new, plan)
    assert rev.source_status()["disponivel"] is True
    assert Path(rev._session_row()["source_dir"]) == new.resolve()
    rev.close()


def test_relink_reorganised_subfolders_counts_moved_and_keeps_each_camera_right(tmp_path):
    source = build_event(tmp_path)
    rev = new_session(tmp_path, source)
    before = {
        p["id"]: rev._conn.execute(
            "SELECT sha256 FROM sources WHERE id = ?", (p["id"],)
        ).fetchone()[0]
        for p in rev.get_state()["photos"]
    }
    new = tmp_path / "novo"
    # cameras swap folders: same file names, other content than before
    shutil.copytree(source / "camA", new / "x_B")
    shutil.copytree(source / "camB", new / "x_A")
    plan = archive.plan_relink(rev, new)
    assert plan["encontradas"] == 6
    assert plan["mudaram_de_lugar"] == 6
    assert plan["exata"] is True
    archive.apply_relink(rev, new, plan)
    for row in rev._conn.execute("SELECT id, rel_path, sha256 FROM sources").fetchall():
        assert before[row["id"]] == row["sha256"]
        assert hashlib.sha256((new / row["rel_path"]).read_bytes()).hexdigest() == row["sha256"]
    rev.close()


def test_relink_missing_and_modified_files_are_not_linked(tmp_path):
    source = build_event(tmp_path)
    rev = new_session(tmp_path, source)
    new = tmp_path / "novo"
    shutil.copytree(source, new)
    (new / "camA" / "IMG_0000.jpg").unlink()  # missing
    make_photo(new / "camA" / "IMG_0001.jpg", "NIKON D750", "2026:07:01 10:01:00", 999)  # edited
    plan = archive.plan_relink(rev, new)
    assert plan["encontradas"] == 4
    assert plan["faltando"] == 2
    assert plan["alteradas"] == 1
    assert plan["exata"] is False
    assert plan["texto"] == (
        "4 de 6 fotos estão nesta pasta. 2 fotos não estão aqui. "
        "1 foto com o mesmo nome tem conteúdo diferente e não foi usada."
    )
    row = rev._conn.execute(
        "SELECT id FROM sources WHERE rel_path = 'camA/IMG_0001.jpg'"
    ).fetchone()
    assert row["id"] not in plan["mapa"]
    archive.apply_relink(rev, new, plan)
    kept = rev._conn.execute("SELECT rel_path FROM sources WHERE id = ?", (row["id"],)).fetchone()
    assert kept["rel_path"] == "camA/IMG_0001.jpg"  # not repointed: export reports it as changed
    rev.close()


def test_relink_extra_files_and_links_in_the_new_folder_are_ignored(tmp_path):
    source = build_event(tmp_path)
    rev = new_session(tmp_path, source)
    new = tmp_path / "novo"
    shutil.copytree(source, new)
    make_photo(new / "extra" / "OUTRA.jpg", "NIKON D750", "2026:07:02 10:00:00", 321)
    elsewhere = tmp_path / "fora"
    shutil.copytree(source / "camA", elsewhere)
    try:
        (new / "atalho").symlink_to(elsewhere, target_is_directory=True)
    except OSError:
        pytest.skip("links indisponíveis")
    plan = archive.plan_relink(rev, new)
    assert plan["encontradas"] == 6 and plan["exata"] is True
    assert all(not rel.startswith("atalho") for rel in plan["mapa"].values())
    rev.close()


def test_relink_prefers_same_relative_path_then_same_name_then_alphabetical(tmp_path):
    source = tmp_path / "ensaio"
    make_photo(source / "a" / "foto.jpg", "NIKON D750", "2026:07:01 10:00:00", 5)
    rev = new_session(tmp_path, source)
    new = tmp_path / "novo"
    for rel in ("z/foto.jpg", "b/outro.jpg", "a/foto.jpg", "a/copia.jpg"):
        shutil.copy(source / "a" / "foto.jpg", _mk(new / rel))
    plan = archive.plan_relink(rev, new)
    assert list(plan["mapa"].values()) == ["a/foto.jpg"]
    shutil.rmtree(new)
    for rel in ("z/foto.jpg", "b/outro.jpg", "c/foto.jpg"):
        shutil.copy(source / "a" / "foto.jpg", _mk(new / rel))
    assert list(archive.plan_relink(rev, new)["mapa"].values()) == ["c/foto.jpg"]
    shutil.rmtree(new)
    for rel in ("z/x.jpg", "b/y.jpg"):
        shutil.copy(source / "a" / "foto.jpg", _mk(new / rel))
    assert list(archive.plan_relink(rev, new)["mapa"].values()) == ["b/y.jpg"]
    rev.close()


def _mk(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def test_relink_copies_in_the_session_may_share_one_file(tmp_path):
    source = tmp_path / "ensaio"
    make_photo(source / "a.jpg", "NIKON D750", "2026:07:01 10:00:00", 5)
    shutil.copy(source / "a.jpg", source / "copia.jpg")
    rev = new_session(tmp_path, source)
    new = tmp_path / "novo"
    shutil.copy(source / "a.jpg", _mk(new / "unica.jpg"))
    plan = archive.plan_relink(rev, new)
    assert plan["encontradas"] == 2 and len(set(plan["mapa"].values())) == 1
    rev.close()


def test_relink_apply_preserves_decisions_and_writes_nothing_in_either_folder(tmp_path):
    source = build_event(tmp_path)
    rev = new_session(tmp_path, source)
    first = next(p for p in rev.get_state()["photos"] if p["readable"])
    rev.apply_individual_controls(first["id"], {"exposure_ev": 0.4})
    approve_all(rev)
    other = rev.get_state()["groups"][0]["id"]
    rev.apply_group_controls(other, {"shadows": 0.2})
    approve_all(rev)
    before_state = portable_state(rev)
    before_full = rev.get_state()
    new = tmp_path / "hd" / "novo"
    new.parent.mkdir()
    shutil.copytree(source, new)
    old_tree, new_tree = tree(source), tree(new)

    plan = archive.plan_relink(rev, new)
    archive.apply_relink(rev, new, plan)

    assert tree(source) == old_tree and tree(new) == new_tree
    after = rev.get_state()
    assert portable_state(rev) == before_state
    for photo in after["photos"]:  # same ids, revisions, approvals; only the origin differs
        ref = next(p for p in before_full["photos"] if p["id"] == photo["id"])
        assert {k: v for k, v in photo.items() if k != "alerts"} == {
            k: v for k, v in ref.items() if k != "alerts"
        }
    assert after["groups"] == before_full["groups"]
    rev.close()


def test_apply_relink_validates_again_and_refuses_unsafe_folders(tmp_path):
    source = build_event(tmp_path)
    rev = new_session(tmp_path, source)
    new = tmp_path / "novo"
    shutil.copytree(source, new)
    plan = archive.plan_relink(rev, new)
    with pytest.raises(ValueError):
        archive.apply_relink(rev, tmp_path / "nao_existe", plan)
    with pytest.raises(ValueError):  # the folder would contain the database
        archive.apply_relink(rev, tmp_path, plan)
    with pytest.raises(ValueError):  # the folder would contain the previews
        archive.apply_relink(rev, tmp_path, plan, cache_dir=tmp_path / "previas")
    shutil.rmtree(new)
    with pytest.raises(ValueError):
        archive.apply_relink(rev, new, plan)
    assert Path(rev._session_row()["source_dir"]) == source.resolve()
    rev.close()


def test_relinked_session_previews_and_exports_identically(tmp_path):
    source = build_event(tmp_path)
    rev = new_session(tmp_path, source)
    approve_all(rev)
    out_before = tmp_path / "saida1"
    out_before.mkdir()
    export.run_export(rev, out_before)
    moved = tmp_path / "hd" / "ensaio"
    moved.parent.mkdir()
    shutil.move(str(source), str(moved))
    (moved / "camA").rename(moved / "camera_a")
    (moved / "camB").rename(moved / "camera_b")
    plan = archive.plan_relink(rev, moved)
    assert plan["encontradas"] == 6 and plan["mudaram_de_lugar"] == 6
    archive.apply_relink(rev, moved, plan)

    cache = preview.ProxyCache(tmp_path / "previas")
    photo = next(p for p in rev.get_state()["photos"] if p["readable"])
    info = rev.get_source_for_preview(photo["id"])
    assert info["source_dir"] == moved.resolve()
    assert cache.get_preview(
        info["source_dir"], info["rel_path"], info["kind"], info["sha256"], info["controls"]
    ).exists()

    out_after = tmp_path / "saida2"
    out_after.mkdir()
    export.run_export(rev, out_after)
    before = {p.name: p.read_bytes() for p in out_before.iterdir() if p.is_file()}
    after = {p.name: p.read_bytes() for p in out_after.iterdir() if p.is_file()}
    assert before == after and len(before) == 6
    rev.close()


def test_relink_back_to_the_original_folder(tmp_path):
    source = build_event(tmp_path)
    rev = new_session(tmp_path, source)
    new = tmp_path / "novo"
    shutil.copytree(source, new)
    archive.apply_relink(rev, new, archive.plan_relink(rev, new))
    archive.apply_relink(rev, source, archive.plan_relink(rev, source))
    assert Path(rev._session_row()["source_dir"]) == source.resolve()
    assert rev.source_status()["disponivel"] is True
    rev.close()


# ------------------------------------------------------------------ manager


def busy_none(rev):
    return None


def test_relink_manager_runs_in_background_and_applies_once(tmp_path):
    source = build_event(tmp_path)
    rev = new_session(tmp_path, source)
    new = tmp_path / "novo"
    shutil.copytree(source, new)
    manager = archive.RelinkManager(is_busy=busy_none, cache_dir=tmp_path / "previas")
    try:
        assert manager.status(rev)["estado"] == "nenhuma"
        started = manager.start(rev, new)
        assert started["estado"] in {"conferindo", "pronta"}
        assert started["total"] == 6
        done = wait_done(manager, rev)
        assert done["estado"] == "pronta" and done["conferidas"] == done["total"]
        assert done["resultado"]["encontradas"] == 6 and "mapa" not in done["resultado"]
        applied = manager.apply(rev)
        assert applied["texto"] == "Pronto. O ensaio agora usa a pasta nova."
        assert manager.status(rev)["estado"] == "aplicada"
        with pytest.raises(archive.RelinkRefused):
            manager.apply(rev)
        assert rev.source_status()["disponivel"] is True
    finally:
        manager.shutdown()
    rev.close()


def test_relink_manager_refusals(tmp_path, monkeypatch):
    source = build_event(tmp_path)
    rev = new_session(tmp_path, source)
    new = tmp_path / "novo"
    shutil.copytree(source, new)
    reason = {"value": None}
    manager = archive.RelinkManager(
        is_busy=lambda r: reason["value"], cache_dir=tmp_path / "previas"
    )
    release_plan = threading.Event()
    try:
        with pytest.raises(archive.RelinkRefused):
            manager.start(rev, tmp_path / "nao_existe")
        with pytest.raises(archive.RelinkRefused):  # contains the database
            manager.start(rev, tmp_path)
        with pytest.raises(archive.RelinkRefused):  # contains the previews
            archive.RelinkManager(is_busy=busy_none, cache_dir=new / "previas").start(rev, new)
        reason["value"] = "Há uma gravação em andamento neste ensaio."
        with pytest.raises(archive.RelinkRefused, match="gravação"):
            manager.start(rev, new)
        reason["value"] = None
        with pytest.raises(archive.RelinkRefused):  # nothing to apply yet
            manager.apply(rev)
        entered_plan = threading.Event()
        original_plan = archive.plan_relink

        def blocked_plan(*args, **kwargs):
            entered_plan.set()
            if not release_plan.wait(timeout=5):
                raise AssertionError("o teste não liberou a conferência")
            return original_plan(*args, **kwargs)

        monkeypatch.setattr(archive, "plan_relink", blocked_plan)
        manager.start(rev, new)
        assert entered_plan.wait(timeout=5)
        with pytest.raises(archive.RelinkRefused):  # second check while the first runs
            manager.start(rev, new)
        release_plan.set()
        wait_done(manager, rev)
        reason["value"] = "Há uma gravação em andamento neste ensaio."
        with pytest.raises(archive.RelinkRefused, match="gravação"):
            manager.apply(rev)  # a recording began after the check
        assert Path(rev._session_row()["source_dir"]) == source.resolve()
    finally:
        release_plan.set()
        manager.shutdown()
    rev.close()


def test_relink_manager_apply_needs_at_least_one_found_photo(tmp_path):
    source = build_event(tmp_path)
    rev = new_session(tmp_path, source)
    empty = tmp_path / "vazia"
    make_photo(empty / "estranha.jpg", "NIKON D750", "2026:07:01 10:00:00", 777)
    manager = archive.RelinkManager(is_busy=busy_none, cache_dir=tmp_path / "previas")
    try:
        manager.start(rev, empty)
        done = wait_done(manager, rev)
        assert done["estado"] == "pronta" and done["resultado"]["encontradas"] == 0
        with pytest.raises(archive.RelinkRefused):
            manager.apply(rev)
    finally:
        manager.shutdown()
    rev.close()


def test_relink_manager_cancel_changes_nothing(tmp_path, monkeypatch):
    source = build_event(tmp_path)
    rev = new_session(tmp_path, source)
    new = tmp_path / "novo"
    shutil.copytree(source, new)
    gate = threading.Event()
    real = archive._file_digest

    def slow(path):
        gate.wait(10)
        return real(path)

    monkeypatch.setattr(archive, "_file_digest", slow)
    manager = archive.RelinkManager(is_busy=busy_none, cache_dir=tmp_path / "previas")
    try:
        manager.start(rev, new)
        assert manager.status(rev)["estado"] == "conferindo"
        assert manager.cancel(rev)["estado"] == "cancelada"
        gate.set()
        time.sleep(0.2)
        assert manager.status(rev)["estado"] == "cancelada"
        assert Path(rev._session_row()["source_dir"]) == source.resolve()
        with pytest.raises(archive.RelinkRefused):
            manager.apply(rev)
        manager.start(rev, new)  # a new check may start after a cancel
        assert wait_done(manager, rev)["estado"] == "pronta"
    finally:
        gate.set()
        manager.shutdown()
    rev.close()


def test_relink_manager_failure_is_plain_text(tmp_path, monkeypatch):
    source = build_event(tmp_path)
    rev = new_session(tmp_path, source)
    new = tmp_path / "novo"
    shutil.copytree(source, new)
    monkeypatch.setattr(
        archive, "plan_relink", lambda *a, **k: (_ for _ in ()).throw(KeyError("x"))
    )
    manager = archive.RelinkManager(is_busy=busy_none, cache_dir=tmp_path / "previas")
    try:
        manager.start(rev, new)
        done = wait_done(manager, rev)
        assert done["estado"] == "falhou"
        assert str(tmp_path) not in json.dumps(done)
    finally:
        manager.shutdown()
    rev.close()


# ------------------------------------------------------------------ decision copy and restore


def decisions(rev):
    """Everything the user decided, free of paths and session-specific ids."""
    state = rev.get_state()
    sha = {
        r["id"]: r["sha256"] for r in rev._conn.execute("SELECT id, sha256 FROM sources").fetchall()
    }
    photos = sorted(
        (
            sha[p["id"]],
            json.dumps(p["controls"], sort_keys=True),
            p["is_exception"],
            p["left_out"],  # F26: approvals are not carried, only "left out of the export"
            p["revision_number"],
            p["is_reference"],
        )
        for p in state["photos"]
    )
    groups = sorted(
        (
            tuple(sorted(sha[i] for i in g["member_ids"])),
            sha[g["reference_source_id"]],
            g["camera_label"],
        )
        for g in state["groups"]
    )
    return photos, groups


def decided_session(tmp_path, name="ensaio"):
    source = build_event(tmp_path, name)
    rev = new_session(tmp_path, source)
    first = next(p for p in rev.get_state()["photos"] if p["readable"])
    rev.apply_individual_controls(first["id"], {"exposure_ev": 0.4, "temperature": 0.1})
    group = rev.get_state()["groups"][-1]["id"]
    rev.apply_group_controls(group, {"shadows": 0.25})
    approve_all(rev)
    other = [p for p in rev.get_state()["photos"] if p["readable"]][1]
    rev.apply_individual_controls(other["id"], {"highlights": -0.3})  # leaves it unapproved
    return source, rev


def test_export_archive_writes_a_private_exclusive_json_without_absolute_paths(tmp_path):
    source, rev = decided_session(tmp_path)
    dest = tmp_path / "copias"
    dest.mkdir()
    before = tree(source)
    path = archive.export_archive(rev, dest)
    again = archive.export_archive(rev, dest)
    assert path != again and path.exists() and again.exists()
    assert path.parent == dest
    assert path.name.startswith("fotolote-ajustes-ensaio-") and path.suffix == ".json"
    assert tree(source) == before
    text = path.read_text(encoding="utf8")
    doc = json.loads(text)
    assert doc["esquema"] == "fotolote-arquivo" and doc["versao"] == 2
    assert doc["motor"] == {
        "nome": "fotolote-export",
        "versao": export.ENGINE_VERSION,
        "versao_nef": color.NEF_VERSION,
    }
    assert len(doc["fotos"]) == 6 and len(doc["grupos"]) >= 2
    photo = doc["fotos"][0]
    for key in ("rel_path", "sha256", "tipo", "camera", "captura", "iso", "grupo", "controles"):
        assert key in photo
    for key in ("revisao", "excecao", "aprovacao"):
        assert key in photo
    assert all(p["aprovacao"] in (None, "review") for p in doc["fotos"])  # F26: no approvals
    assert str(tmp_path) not in text and str(Path.home()) not in text
    import getpass

    assert getpass.getuser() not in text.replace("fotolote", "")
    assert "SN-" not in text  # no camera serial: nothing beyond the model name
    rev.close()


def test_export_archive_refuses_unsafe_destinations(tmp_path):
    source, rev = decided_session(tmp_path)
    with pytest.raises(ValueError):
        archive.export_archive(rev, source)
    with pytest.raises(ValueError):
        archive.export_archive(rev, source / "camA")
    with pytest.raises(ValueError):
        archive.export_archive(rev, tmp_path / "nao_existe")
    with pytest.raises(ValueError):
        archive.export_archive(rev, Path("relativa"))
    assert not list(source.glob("*.json"))
    rev.close()


def test_export_archive_name_is_sanitised(tmp_path):
    # Windows cannot create a folder with these characters, so the hostile name goes straight in
    assert not set(':/?*"<>|\\') & set(archive._safe_name("Ensaio: Ana/Beto? *2026*"))
    source = build_event(tmp_path, "Ensaio Ana")
    rev = new_session(tmp_path, source)
    dest = tmp_path / "copias"
    dest.mkdir()
    path = archive.export_archive(rev, dest)
    assert not set(':/?*"<>|\\') & set(path.name)
    assert path.parent == dest
    rev.close()


def restore_with(tmp_path, document_path, folder, db="outro/banco.sqlite"):
    created = []

    def create(pasta, **scope):
        rev = session.create_session(tmp_path / db, pasta, detector=NoFaces(), **scope)
        created.append(rev)
        return rev

    manager = archive.RestoreManager(create)
    manager.start(document_path, folder)
    done = wait_done(manager, None, wanted=("aplicada", "falhou", "cancelada"))
    return manager, done, created


def test_restore_round_trip_in_the_same_database_and_export_is_byte_identical(tmp_path):
    source, rev = decided_session(tmp_path)
    dest = tmp_path / "copias"
    dest.mkdir()
    path = archive.export_archive(rev, dest)
    out1 = tmp_path / "saida1"
    out1.mkdir()
    export.run_export(rev, out1)

    created = []

    def create(folder, **scope):
        created.append(session.load_session(rev.db_path, rev.session_id, detector=NoFaces()))
        created.pop().close()
        new = session.create_session(rev.db_path, folder, detector=NoFaces(), **scope)
        created.append(new)
        return new

    manager = archive.RestoreManager(create)
    manager.start(path, source)
    done = wait_done(manager, None, wanted=("aplicada", "falhou"))
    assert done["estado"] == "aplicada", done
    assert done["resultado"]["encontradas"] == 6 and done["resultado"]["exata"] is True
    assert done["resultado"]["aviso_motor"] is None
    new = created[-1]
    assert done["sessao"] == new.session_id != rev.session_id
    assert decisions(new) == decisions(rev)
    out2 = tmp_path / "saida2"
    out2.mkdir()
    export.run_export(new, out2)
    assert {p.name: p.read_bytes() for p in out1.iterdir()} == {
        p.name: p.read_bytes() for p in out2.iterdir()
    }
    manager.shutdown()
    new.close()
    rev.close()


def test_restore_on_another_computer_with_an_empty_database(tmp_path):
    source, rev = decided_session(tmp_path)
    dest = tmp_path / "copias"
    dest.mkdir()
    path = archive.export_archive(rev, dest)
    other = tmp_path / "computador2" / "hd" / "ensaio_copiado"
    shutil.copytree(source, other)
    out1 = tmp_path / "saida1"
    out1.mkdir()
    export.run_export(rev, out1)

    manager, done, created = restore_with(tmp_path, path, other)
    assert done["estado"] == "aplicada", done
    new = created[0]
    assert decisions(new) == decisions(rev)
    assert Path(new._session_row()["source_dir"]) == other.resolve()
    assert new.source_status()["disponivel"] is True
    out2 = tmp_path / "saida2"
    out2.mkdir()
    export.run_export(new, out2)
    assert sorted(p.read_bytes() for p in out1.iterdir()) == sorted(
        p.read_bytes() for p in out2.iterdir()
    )
    cache = preview.ProxyCache(tmp_path / "previas")
    photo = next(p for p in new.get_state()["photos"] if p["readable"])
    info = new.get_source_for_preview(photo["id"])
    assert cache.get_preview(
        info["source_dir"], info["rel_path"], info["kind"], info["sha256"], info["controls"]
    ).exists()
    manager.shutdown()
    new.close()
    rev.close()


def test_restore_with_other_engine_keeps_controls_and_left_out_marks_and_warns(
    tmp_path, monkeypatch
):
    source, rev = decided_session(tmp_path)
    (tmp_path / "copias").mkdir()
    path = archive.export_archive(rev, tmp_path / "copias")
    monkeypatch.setattr(export, "ENGINE_VERSION", "fotolote-export-99")
    manager, done, created = restore_with(tmp_path, path, source)
    assert done["estado"] == "aplicada", done
    assert done["resultado"]["aviso_motor"] == (
        "Esta cópia dos ajustes foi feita por outra versão do programa. "
        "O resultado pode ficar um pouco diferente."
    )
    new = created[0]
    photos, _ = decisions(new)
    assert all(p[3] is False for p in photos)  # nothing was left out here
    assert [(p[0], p[1]) for p in photos] == [(p[0], p[1]) for p in decisions(rev)[0]]
    assert new.get_state()["summary"]["approved_photos"] == 0
    manager.shutdown()
    new.close()
    rev.close()


def test_restore_leaves_out_missing_and_changed_photos_and_counts_them(tmp_path):
    source, rev = decided_session(tmp_path)
    dest = tmp_path / "copias"
    dest.mkdir()
    path = archive.export_archive(rev, dest)
    other = tmp_path / "parcial"
    shutil.copytree(source, other)
    (other / "camA" / "IMG_0000.jpg").unlink()
    make_photo(other / "camB" / "IMG_0000.jpg", "NIKON D7000", "2026:07:01 10:00:30", 888)
    make_photo(other / "extra.jpg", "NIKON D750", "2026:07:03 10:00:30", 4242)

    manager, done, created = restore_with(tmp_path, path, other)
    assert done["estado"] == "aplicada", done
    result = done["resultado"]
    assert (result["encontradas"], result["faltando"], result["alteradas"]) == (4, 2, 1)
    assert result["exata"] is False
    assert "4 de 6" in result["texto"]
    new = created[0]
    state = new.get_state()
    assert state["summary"]["total_photos"] == 6  # absent and changed sources remain pending
    assert state["summary"]["read_failures"] == 2
    assert all(p["rel_path"] != "extra.jpg" for p in state["photos"])
    for group in state["groups"]:
        assert group["reference_source_id"] in group["member_ids"]
    manager.shutdown()
    new.close()
    rev.close()


def test_restore_with_no_matching_photo_creates_nothing(tmp_path):
    _source, rev = decided_session(tmp_path)
    dest = tmp_path / "copias"
    dest.mkdir()
    path = archive.export_archive(rev, dest)
    stranger = tmp_path / "outra"
    make_photo(stranger / "x.jpg", "NIKON D750", "2026:07:01 10:00:00", 31337)
    manager, done, created = restore_with(tmp_path, path, stranger)
    assert done["estado"] == "falhou" and created == [] and done["sessao"] is None
    assert not (tmp_path / "outro" / "banco.sqlite").exists()
    manager.shutdown()
    rev.close()


def valid_document(tmp_path):
    source, rev = decided_session(tmp_path)
    dest = tmp_path / "copias"
    dest.mkdir()
    path = archive.export_archive(rev, dest)
    rev.close()
    return source, path, json.loads(path.read_text(encoding="utf8"))


def write_doc(tmp_path, doc, name="alterado.json"):
    path = tmp_path / name
    path.write_text(json.dumps(doc), encoding="utf8")
    return path


def refused(tmp_path, source, path):
    manager = archive.RestoreManager(lambda folder: pytest.fail("must not create a session"))
    with pytest.raises(archive.RelinkRefused) as caught:
        manager.start(path, source)
    assert str(tmp_path) not in str(caught.value)
    return str(caught.value)


def test_restore_refuses_wrong_version_schema_and_garbage(tmp_path):
    source, _, doc = valid_document(tmp_path)
    assert "outra versão" in refused(tmp_path, source, write_doc(tmp_path, {**doc, "versao": 5}))
    refused(tmp_path, source, write_doc(tmp_path, {**doc, "versao": "1"}))
    refused(tmp_path, source, write_doc(tmp_path, {**doc, "esquema": "outro"}))
    refused(tmp_path, source, write_doc(tmp_path, [1, 2]))
    corrupt = tmp_path / "quebrado.json"
    corrupt.write_bytes(b"{nao e json")
    refused(tmp_path, source, corrupt)
    refused(tmp_path, source, tmp_path / "nao_existe.json")
    refused(tmp_path, source, tmp_path)
    binary = tmp_path / "binario.json"
    binary.write_bytes(b"\xff\xfe\x00")
    refused(tmp_path, source, binary)


def test_restore_refuses_a_file_bigger_than_32_mib_without_reading_it(tmp_path, monkeypatch):
    source, _, _ = valid_document(tmp_path)
    huge = tmp_path / "enorme.json"
    with huge.open("wb") as stream:
        stream.truncate(32 * 1024 * 1024 + 1)
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail("read a huge file"))
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: pytest.fail("read a huge file"))
    assert "grande" in refused(tmp_path, source, huge)


@pytest.mark.parametrize(
    "rel",
    ["../x.jpg", "/etc/x.jpg", "C:\\x.jpg", "a/../../b.jpg", "\\\\srv\\x.jpg", "", "a\x00b.jpg"],
)
def test_restore_refuses_hostile_relative_paths(tmp_path, rel):
    source, _, doc = valid_document(tmp_path)
    doc["fotos"][0]["rel_path"] = rel
    refused(tmp_path, source, write_doc(tmp_path, doc))


def test_restore_refuses_out_of_range_or_wrongly_typed_fields(tmp_path):
    source, _, doc = valid_document(tmp_path)

    def broken(mutate):
        copy = json.loads(json.dumps(doc))
        mutate(copy)
        refused(tmp_path, source, write_doc(tmp_path, copy))

    broken(lambda d: d["fotos"][0]["controles"].update(exposure_ev=99))
    broken(lambda d: d["fotos"][0]["controles"].update(shadows="muito"))
    broken(lambda d: d["fotos"][0]["controles"].update(exposure_ev=True))
    broken(lambda d: d["fotos"][0]["controles"].update(inventado=1))
    broken(lambda d: d["fotos"][0].update(sha256="xyz"))
    broken(lambda d: d["fotos"][0].update(tipo="exe"))
    broken(lambda d: d["fotos"][0].update(grupo=99))
    broken(lambda d: d["fotos"][0].update(aprovacao="talvez"))
    broken(lambda d: d["fotos"][0].update(revisao=0))
    broken(lambda d: d["grupos"][0].update(referencia=99))
    broken(lambda d: d.update(fotos="nada"))
    broken(lambda d: d.pop("grupos"))


def test_restore_tolerates_unknown_top_level_and_photo_fields(tmp_path):
    source, _path, doc = valid_document(tmp_path)
    doc["campo_novo"] = {"x": 1}
    doc["fotos"][0]["campo_novo"] = [1]
    created = []

    def create(folder, **scope):
        rev = session.create_session(
            tmp_path / "b2" / "banco.sqlite", folder, detector=NoFaces(), **scope
        )
        created.append(rev)
        return rev

    manager = archive.RestoreManager(create)
    manager.start(write_doc(tmp_path, doc), source)
    assert wait_done(manager, None, wanted=("aplicada", "falhou"))["estado"] == "aplicada"
    manager.shutdown()
    created[0].close()


def test_restore_manager_refuses_unsafe_folder_and_parallel_runs(tmp_path):
    _source, path, _ = valid_document(tmp_path)
    manager = archive.RestoreManager(lambda folder: pytest.fail("no session expected"))
    with pytest.raises(archive.RelinkRefused):
        manager.start(path, tmp_path / "nao_existe")
    assert manager.status(None)["estado"] == "nenhuma"
    manager.shutdown()


def test_restore_cancel_creates_no_session(tmp_path, monkeypatch):
    source, path, _ = valid_document(tmp_path)
    gate = threading.Event()
    real = archive._file_digest
    monkeypatch.setattr(archive, "_file_digest", lambda p: gate.wait(10) and real(p))
    manager = archive.RestoreManager(lambda folder: pytest.fail("no session expected"))
    manager.start(path, source)
    assert manager.status(None)["estado"] == "conferindo"
    with pytest.raises(archive.RelinkRefused):
        manager.start(path, source)
    assert manager.cancel()["estado"] == "cancelada"
    gate.set()
    manager.shutdown()
    assert manager.status(None)["sessao"] is None


def test_partial_relink_keeps_the_source_available(tmp_path):
    """Review finding: one missing photo among the sampled ones blocked the whole session."""
    source = build_event(tmp_path)
    rev = new_session(tmp_path, source)
    moved = tmp_path / "hd" / "ensaio"
    moved.parent.mkdir()
    shutil.move(str(source), str(moved))
    first = min(p for p in moved.rglob("*") if p.is_file())
    first.unlink()
    plan = archive.plan_relink(rev, moved)
    assert plan["faltando"] == 1 and plan["encontradas"] >= 1
    archive.apply_relink(rev, moved, plan)
    assert rev.source_status()["disponivel"] is True
    assert rev.get_state()["origem"]["disponivel"] is True
    rev.close()


def test_restore_cancel_is_honest_once_the_decisions_are_being_written(tmp_path, monkeypatch):
    """Review finding: cancel said nothing changed while the thread still wrote the session."""
    source, rev = decided_session(tmp_path)
    dest = tmp_path / "copias"
    dest.mkdir()
    path = archive.export_archive(rev, dest)
    entered, release = threading.Event(), threading.Event()
    created, real = [], archive.apply_restore

    def slow_apply(*args):
        entered.set()
        assert release.wait(20)
        return real(*args)

    def create(folder, **scope):
        created.append(session.create_session(rev.db_path, folder, detector=NoFaces(), **scope))
        return created[-1]

    monkeypatch.setattr(archive, "apply_restore", slow_apply)
    manager = archive.RestoreManager(create)
    manager.start(path, source)
    assert entered.wait(20)
    during = manager.cancel()
    assert during["estado"] == "conferindo" and during["texto"] == archive.COMMITTING_TEXT
    release.set()
    done = wait_done(manager, None, wanted=("aplicada", "falhou", "cancelada"))
    assert done["estado"] == "aplicada" and done["sessao"] == created[-1].session_id
    manager.shutdown()
    created[-1].close()
    rev.close()


def test_document_accepts_a_valid_geometry_and_refuses_a_bad_one(tmp_path):
    _, _, doc = valid_document(tmp_path)
    geo = {"rotate_deg": 1.5, "crop": [0.05, 0.05, 0.95, 0.95], "origem": "proposta"}
    doc["fotos"][0]["controles"] = {**doc["fotos"][0]["controles"], "geometry": geo}
    checked = archive.validate_document(doc)
    assert checked["fotos"][0]["controles"]["geometry"] == geo
    for bad in ({"rotate_deg": 99}, {"crop": [0, 0, 0.1, 0.1]}, "x", {"extra": 1}):
        doc["fotos"][0]["controles"] = {**doc["fotos"][0]["controles"], "geometry": bad}
        with pytest.raises(ValueError):
            archive.validate_document(doc)


# ------------------------------------------- L05 repair: dismissed alerts travel with the copy


def dismissed_session(tmp_path):
    """A decided session where one photo has an alert the photographer said is fine."""
    source, rev = decided_session(tmp_path)
    photo = [p for p in rev.get_state()["photos"] if p["readable"]][2]
    with rev._conn:
        rev._conn.execute(
            "UPDATE sources SET alerts_json = ? WHERE id = ?",
            (json.dumps(["Cor incerta", "Corte próximo"], ensure_ascii=False), photo["id"]),
        )
    rev.dismiss_alert(photo["id"], "Cor incerta")
    sha = rev._conn.execute("SELECT sha256 FROM sources WHERE id = ?", (photo["id"],)).fetchone()[0]
    return source, rev, sha


def stored_dismissals(rev):
    return sorted(
        (r[0], r[1])
        for r in rev._conn.execute(
            "SELECT s.sha256, d.alert FROM alert_dismissals d JOIN sources s "
            "ON s.id = d.source_id AND s.current_revision_id = d.revision_id"
        )
    )


def test_archive_keeps_the_dismissed_alerts_and_restore_brings_them_back(tmp_path):
    source, rev, sha = dismissed_session(tmp_path)
    document = archive.build_document(rev)
    by_sha = {p["sha256"]: p for p in document["fotos"]}
    assert by_sha[sha]["avisos_dispensados"] == ["Cor incerta"]
    assert all(p["avisos_dispensados"] == [] for s, p in by_sha.items() if s != sha)
    assert document["versao"] == archive.SCHEMA_VERSION == 2  # an added field, same format
    (tmp_path / "copias").mkdir()
    path = archive.export_archive(rev, tmp_path / "copias")
    manager, done, created = restore_with(tmp_path, path, source)
    assert done["estado"] == "aplicada", done
    new = created[0]
    assert stored_dismissals(new) == stored_dismissals(rev) == [(sha, "Cor incerta")]
    assert decisions(new) == decisions(rev)
    manager.shutdown()
    new.close()
    rev.close()


def test_archive_from_before_the_dismissals_still_opens(tmp_path):
    source, rev, _ = dismissed_session(tmp_path)
    document = archive.build_document(rev)
    for photo in document["fotos"]:
        del photo["avisos_dispensados"]
    assert all(p["dispensados"] == [] for p in archive.validate_document(document)["fotos"])
    manager, done, created = restore_with(tmp_path, write_doc(tmp_path, document), source)
    assert done["estado"] == "aplicada", done
    assert stored_dismissals(created[0]) == [] and decisions(created[0]) == decisions(rev)
    manager.shutdown()
    created[0].close()
    rev.close()


def test_restore_with_another_engine_drops_the_dismissals_like_the_approvals(tmp_path, monkeypatch):
    source, rev, _ = dismissed_session(tmp_path)
    (tmp_path / "copias").mkdir()
    path = archive.export_archive(rev, tmp_path / "copias")
    monkeypatch.setattr(export, "ENGINE_VERSION", "fotolote-export-99")
    manager, done, created = restore_with(tmp_path, path, source)
    assert done["estado"] == "aplicada" and done["resultado"]["aviso_motor"]
    assert stored_dismissals(created[0]) == []
    manager.shutdown()
    created[0].close()
    rev.close()


def test_document_checks_the_dismissed_alerts_field(tmp_path):
    _, _, doc = valid_document(tmp_path)
    doc["fotos"][0]["avisos_dispensados"] = [
        "Rosto escuro",
        "Rosto escuro",
        "Falha de leitura",  # can never be dismissed
        "Aviso de outra versão",  # unknown names are ignored, never trusted
    ]
    assert archive.validate_document(doc)["fotos"][0]["dispensados"] == ["Rosto escuro"]
    for bad in ("Rosto escuro", {"a": 1}, [1], [None], ["x"] * 65, 7):
        doc["fotos"][0]["avisos_dispensados"] = bad
        with pytest.raises(ValueError, match="não é uma cópia dos ajustes"):
            archive.validate_document(doc)


def test_f26_archive_carries_left_out_and_ignores_old_approvals(tmp_path):
    source, rev, _ = dismissed_session(tmp_path)
    ids = {p["rel_path"]: p["id"] for p in rev.get_state()["photos"] if p["readable"]}
    first, second = sorted(ids)[:2]
    rev.set_approval(ids[first], "approved")  # an old approval: must not travel
    rev.set_left_out(ids[second], True)
    document = archive.build_document(rev)
    marks = {p["rel_path"]: p["aprovacao"] for p in document["fotos"]}
    assert marks[first] is None and marks[second] == "review"
    # an old document that still says "approved" opens, and the approval is simply ignored
    old = json.loads(json.dumps(document))
    for photo in old["fotos"]:
        if photo["rel_path"] == first:
            photo["aprovacao"] = "approved"
    manager, done, created = restore_with(tmp_path, write_doc(tmp_path, old), source)
    assert done["estado"] == "aplicada", done
    restored = {p["rel_path"]: p for p in created[0].get_state()["photos"]}
    assert restored[second]["left_out"] is True and restored[first]["left_out"] is False
    assert restored[first]["approval"] is None
    manager.shutdown()
    created[0].close()
    rev.close()


# F34-BEGIN
def copy_setup(tmp_path):
    _source, rev = decided_session(tmp_path)
    dest = tmp_path / "copias"
    dest.mkdir()
    (dest / "carta.json").write_bytes(b"alheio")
    return rev, dest


def only_the_foreign_file(dest):
    assert [p.name for p in dest.iterdir()] == ["carta.json"]
    assert (dest / "carta.json").read_bytes() == b"alheio"


class FullDisk:
    def __init__(self, stream):
        self.stream = stream

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stream.close()

    def write(self, data):
        self.stream.write(data[:10])
        self.stream.flush()
        raise OSError(errno.ENOSPC, "cheio", "C:/segredo/caminho")

    def __getattr__(self, name):
        return getattr(self.stream, name)


def test_copy_disk_full_while_writing_leaves_nothing_of_ours(tmp_path, monkeypatch):
    rev, dest = copy_setup(tmp_path)
    real = os.fdopen
    monkeypatch.setattr(archive.os, "fdopen", lambda *a, **k: FullDisk(real(*a, **k)))
    with pytest.raises(ValueError, match="espaço") as refused:
        archive.export_archive(rev, dest)
    assert str(tmp_path) not in str(refused.value) and "segredo" not in str(refused.value)
    only_the_foreign_file(dest)
    rev.close()


@pytest.mark.parametrize("code, word", [(errno.ENOSPC, "espaço"), (errno.EIO, "não foi possível")])
def test_copy_failed_sync_is_not_success(tmp_path, monkeypatch, code, word):
    rev, dest = copy_setup(tmp_path)

    def fail(_descriptor):
        raise OSError(code, "falha")

    monkeypatch.setattr(archive.os, "fsync", fail)
    with pytest.raises(ValueError, match=f"(?i){word}"):
        archive.export_archive(rev, dest)
    only_the_foreign_file(dest)
    rev.close()


@pytest.mark.parametrize("damage", [b"", b"{}", b"lixo"])
def test_copy_is_read_back_before_success(tmp_path, monkeypatch, damage):
    rev, dest = copy_setup(tmp_path)
    real = os.fsync

    def corrupt(descriptor):
        real(descriptor)
        next(p for p in dest.iterdir() if p.name != "carta.json").write_bytes(damage)

    monkeypatch.setattr(archive.os, "fsync", corrupt)
    with pytest.raises(ValueError, match="conferência"):
        archive.export_archive(rev, dest)
    only_the_foreign_file(dest)
    rev.close()


def test_copy_name_collision_keeps_the_other_file_even_when_it_fails(tmp_path, monkeypatch):
    (tmp_path / "nome.json").write_bytes(b"alheio")
    assert archive._write_new(tmp_path, "nome", b"um").name == "nome-2.json"

    def fail(_descriptor):
        raise OSError(errno.EIO, "falha")

    monkeypatch.setattr(archive.os, "fsync", fail)
    with pytest.raises((OSError, ValueError)):
        archive._write_new(tmp_path, "nome", b"dois")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["nome-2.json", "nome.json"]
    assert (tmp_path / "nome.json").read_bytes() == b"alheio"


def test_copy_uses_the_words_of_the_screen(tmp_path):
    rev, dest = copy_setup(tmp_path)
    path = archive.export_archive(rev, dest)
    assert path.name.startswith("fotolote-ajustes-ensaio-")
    for text in (
        archive.SAVED_TEXT,
        archive.NOT_AN_ARCHIVE_TEXT,
        archive.OTHER_VERSION_TEXT,
        archive.TOO_BIG_TEXT,
        archive.ENGINE_WARNING,
        archive.COMMITTING_TEXT,
    ):
        assert "decisões" not in text.lower()
    rev.close()


def test_copy_never_says_nothing_was_created_when_a_file_stayed(tmp_path, monkeypatch):
    def fail(_descriptor):
        raise OSError(errno.EIO, "falha")

    def held(path, *args, **kwargs):
        raise PermissionError(13, "em uso")

    monkeypatch.setattr(archive.os, "fsync", fail)
    monkeypatch.setattr(Path, "unlink", held)
    monkeypatch.setattr(archive.os, "unlink", held)
    with pytest.raises(ValueError, match="Ficou um arquivo incompleto nessa pasta: .fotolote-"):
        archive._write_new(tmp_path, "nome", b"um")
    assert not (tmp_path / "nome.json").exists()


def test_relink_moved_folder_leaves_the_changed_namesake_pending(tmp_path):
    source = build_event(tmp_path)
    rev = new_session(tmp_path, source)
    moved = tmp_path / "hd" / "ensaio"
    moved.parent.mkdir()
    shutil.move(str(source), str(moved))
    make_photo(moved / "camA" / "IMG_0000.jpg", "NIKON D750", "2026:07:01 10:00:00", 99)
    plan = archive.plan_relink(rev, moved)
    assert plan["alteradas"] == 1 and plan["encontradas"] == 5
    archive.apply_relink(rev, moved, plan)
    photo = next(p for p in rev.get_state()["photos"] if p["rel_path"] == "camA/IMG_0000.jpg")
    assert photo["id"] not in plan["mapa"]
    with session.load_session(rev.db_path, rev.session_id, detector=NoFaces()) as again:
        marked = next(p for p in again.get_state()["photos"] if p["id"] == photo["id"])
        assert "Falha de leitura" in marked["alerts"]
    rev.close()


# F34-END


# F34-BEGIN: review repairs
class Slow(NoFaces):
    """Holds the creation of the session inside the editing of the photos."""

    def __init__(self, gate=None, pause=0.0, seen=None):
        self.gate, self.pause, self.seen = gate, pause, seen
        self.entered = threading.Event()

    def detect(self, linear):
        self.entered.set()
        if self.seen is not None:
            self.seen()
        if self.gate is not None:
            assert self.gate.wait(20)
        time.sleep(self.pause)
        return []


def creating(tmp_path, detector, after=None):
    source, path, _ = valid_document(tmp_path)
    db, made = tmp_path / "outro" / "r.sqlite", []

    def create(folder, **scope):
        made.append(session.create_session(db, folder, detector=detector, **scope))
        if after:
            after()
        return made[-1]

    manager = archive.RestoreManager(create)
    return manager, source, path, db, made


def test_restore_cancel_during_the_creation_of_the_session(tmp_path):
    gate = threading.Event()
    detector = Slow(gate)
    manager, source, path, db, made = creating(tmp_path, detector)
    manager.start(path, source)
    assert detector.entered.wait(20)
    during = manager.status()
    assert during["texto"].startswith("Preparando as fotos")
    assert during["conferidas"] < during["total"]
    assert manager.cancel()["estado"] == "cancelada"
    gate.set()
    manager.shutdown()
    done = manager.status()
    assert done["estado"] == "cancelada" and done["sessao"] is None
    assert not made and session.list_library(db) == []


def test_restore_progress_advances_while_the_session_is_created(tmp_path, monkeypatch):
    monkeypatch.setattr(archive.opening, "workers", lambda: 1)  # one photo at a time
    seen = []
    manager = None

    def look():
        status = manager.status()
        seen.append((status["conferidas"], status["total"], status["texto"]))

    manager, source, path, _db, made = creating(tmp_path, Slow(pause=0.15, seen=look))
    manager.start(path, source)
    assert wait_done(manager, None, wanted=("aplicada", "falhou"))["estado"] == "aplicada"
    counts = [done for done, _, _ in seen]
    assert counts[0] < 6 and counts == sorted(counts) and counts[-1] > counts[0], seen
    assert all(total == 6 and text.startswith("Preparando") for _, total, text in seen)
    manager.shutdown()
    made[-1].close()


def test_restore_shutdown_interrupts_the_creation(tmp_path):
    gate = threading.Event()
    detector = Slow(gate)
    manager, source, path, db, made = creating(tmp_path, detector)
    manager.start(path, source)
    assert detector.entered.wait(20)
    threading.Timer(0.2, gate.set).start()
    manager.shutdown(20)
    assert not made and session.list_library(db) == []
    assert manager.status()["sessao"] is None


def test_restore_cancel_right_after_the_creation_closes_the_hidden_session(tmp_path):
    holder = {}
    manager, source, path, db, made = creating(
        tmp_path, NoFaces(), after=lambda: holder["manager"].cancel()
    )
    holder["manager"] = manager
    manager.start(path, source)
    wait_done(manager, None, wanted=("cancelada",))
    manager.shutdown(20)
    assert manager.status()["estado"] == "cancelada" and manager.status()["sessao"] is None
    with pytest.raises(sqlite3.ProgrammingError):
        made[0].photo_count()
    assert session.list_library(db) == []


KILLED_COPY = """
import os, sys
from fotolote import archive, session

db, sid, dest = sys.argv[1:]
rev = session.load_session(db, sid)

def die(descriptor):
    os.ftruncate(descriptor, 100)
    os._exit(9)

archive.os.fsync = die
archive.create_copy(rev, dest)
"""


def test_copy_killed_while_writing_leaves_no_file_with_the_final_name(tmp_path):
    source = build_event(tmp_path)
    with new_session(tmp_path, source) as rev:
        db, sid = rev.db_path, rev.session_id
    dest = tmp_path / "copias"
    dest.mkdir()
    done = subprocess.run(
        [sys.executable, "-c", KILLED_COPY, str(db), sid, str(dest)],
        cwd=Path(__file__).resolve().parents[1],
        timeout=120,
        check=False,
    )
    assert done.returncode == 9
    assert [p.suffix for p in dest.iterdir()] == [".part"]
    assert next(dest.iterdir()).name.startswith(".fotolote-copia-")


def test_copy_name_taken_between_the_check_and_the_promotion(tmp_path):
    other = tmp_path / ".fotolote-copia-alheio.part"
    other.write_bytes(b"de outro pedido")

    def taken(_path, _data):
        (tmp_path / "nome.json").write_bytes(b"alheio")

    assert archive._write_new(tmp_path, "nome", b"meu", taken).name == "nome-2.json"
    assert (tmp_path / "nome.json").read_bytes() == b"alheio"
    assert (tmp_path / "nome-2.json").read_bytes() == b"meu"
    assert sorted(p.name for p in tmp_path.iterdir()) == [other.name, "nome-2.json", "nome.json"]


@pytest.mark.parametrize("method", ["renomeia", "reserva"])
def test_copy_failed_promotion_removes_only_what_it_created(tmp_path, monkeypatch, method):
    def fail(*_args):
        raise OSError(errno.EIO, "falha")

    if method == "reserva":
        monkeypatch.setattr(export, "_rename_exclusive", lambda tmp, final: False)
        monkeypatch.setattr(archive.os, "replace", fail)
    else:
        monkeypatch.setattr(export, "_rename_exclusive", fail)
    with pytest.raises(ValueError, match="Nenhum arquivo foi criado"):
        archive._write_new(tmp_path, "nome", b"meu")
    assert list(tmp_path.iterdir()) == []


def test_copy_accepts_the_folder_that_holds_the_photos(tmp_path):
    client = tmp_path / "cliente"
    source = build_event(client)
    with new_session(tmp_path, source) as rev:
        for folder in (client, tmp_path):
            path = archive.export_archive(rev, folder)
            assert path.parent == folder and path.exists()


def test_copy_refuses_the_photo_folder_by_any_way_of_writing_it(tmp_path):
    source = build_event(tmp_path)
    ways = [source, source / "camA", tmp_path / "ensaio" / "." / "camB"]
    if sys.platform == "win32":
        import _winapi

        ways.append(Path(str(source).upper()))
        _winapi.CreateJunction(str(source), str(tmp_path / "atalho"))
    else:
        (tmp_path / "atalho").symlink_to(source, target_is_directory=True)
    ways += [tmp_path / "atalho", tmp_path / "atalho" / "camA"]
    with new_session(tmp_path, source) as rev:
        for folder in ways:
            with pytest.raises(ValueError):
                archive.export_archive(rev, folder)
    assert not list(source.rglob("*.json"))


BROKEN = "\ud800Ana\x07"


def test_text_from_the_file_is_cleaned_and_restores(tmp_path):
    source, path, document = valid_document(tmp_path)
    bad = BROKEN
    document["ensaio"]["nome"] = bad
    document["grupos"][0]["rotulo"] = bad
    document["fotos"][0]["motivo_excecao"] = bad
    document["fotos"][0]["controles"]["wb"]["mode"] = bad
    path = tmp_path / "sujo.json"
    path.write_text(json.dumps(document), encoding="ascii")
    read = archive.read_document(path)
    assert read["nome"] == "Ana" and read["grupos"][0]["rotulo"] == "Ana"
    assert read["fotos"][0]["motivo"] == "Ana"
    assert read["fotos"][0]["controles"]["wb"]["mode"] == "Ana"
    json.dumps(archive.inspect_archive(path), ensure_ascii=False).encode("utf-8")
    manager, done, created = restore_with(tmp_path, path, source)
    assert done["estado"] == "aplicada", done
    json.dumps(created[-1].get_state(), ensure_ascii=False).encode("utf-8")
    manager.shutdown()
    created[-1].close()


@pytest.mark.parametrize(
    "where, value",
    [("tipo", ["jpeg"]), ("aprovacao", {"a": 1}), ("rel_path", "camA/\ud800.jpg")],
)
def test_broken_values_are_refused_with_the_plain_sentence(tmp_path, where, value):
    _source, _path, document = valid_document(tmp_path)
    if where == "rel_path":
        document["escopo"]["membros"].append(value)
    document["fotos"][0][where] = value
    path = tmp_path / "ruim.json"
    path.write_text(json.dumps(document), encoding="ascii")
    with pytest.raises(ValueError, match="não é uma cópia dos ajustes"):
        archive.inspect_archive(path)


# F34-END
