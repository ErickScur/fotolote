"""F32: explicit source scope, synthetic files only."""

from test_inventory import jpg

from fotolote import opening


def test_explicit_scope_excludes_neighbours(tmp_path):
    jpg(tmp_path / "one.jpg")
    jpg(tmp_path / "neighbour.jpg")
    manifest, _ = opening.gather(tmp_path, "s", members=["one.jpg"])
    assert [p["path"] for p in manifest["items"]] == ["one.jpg"]


def test_empty_scope_never_opens_folder(tmp_path):
    jpg(tmp_path / "one.jpg")
    manifest, _ = opening.gather(tmp_path, "s", members=[])
    assert manifest["items"] == []


def test_session_freezes_scope_and_empty_cancels(tmp_path):
    import pytest

    from fotolote import session

    source = tmp_path / "source"
    source.mkdir()
    jpg(source / "one.jpg")
    jpg(source / "two.jpg")
    rev = session.create_session(
        tmp_path / "db.sqlite", source, members=["one.jpg"], mode="arquivos"
    )
    assert rev.source_scope() == {"modo": "arquivos", "membros": ["one.jpg"]}
    rev.close()
    rev = session.load_session(tmp_path / "db.sqlite")
    assert rev.source_scope()["membros"] == ["one.jpg"]
    rev.close()
    with pytest.raises(session.OpenCancelled):
        session.create_session(tmp_path / "empty.sqlite", source, members=[])
    assert not (tmp_path / "empty.sqlite").exists()


def test_archive_carries_full_scope(tmp_path):
    from fotolote import archive, session

    source = tmp_path / "source"
    source.mkdir()
    jpg(source / "one.jpg")
    rev = session.create_session(tmp_path / "db.sqlite", source, members=["one.jpg"])
    document = archive.build_document(rev)
    assert document["versao"] == 2
    assert archive.validate_document(document)["escopo"] == rev.source_scope()
    del document["escopo"]
    import pytest

    with pytest.raises(ValueError):
        archive.validate_document(document)
    rev.close()


def test_selection_tokens_pages_and_cancellation(tmp_path):
    import pytest

    from fotolote.selection import SelectionManager

    jpg(tmp_path / "a.jpg")
    jpg(tmp_path / "b.jpg")
    manager = SelectionManager()
    view = manager.start(tmp_path)
    token = view["token"]
    page = manager.page(token, offset=0, limit=1)
    assert page["total"] == 2 and len(page["itens"]) == 1
    with pytest.raises(ValueError):
        manager.take(token, ["../a.jpg"])
    root, mode, names = manager.take(token, [page["itens"][0]["id"]])
    assert root == tmp_path and mode == "arquivos" and len(names) == 1
    with pytest.raises(ValueError):
        manager.page(token)
    view = manager.start(tmp_path)
    manager.cancel(view["token"])
    with pytest.raises(ValueError):
        manager.page(view["token"])


def test_members_refuse_windows_drives_and_links(tmp_path):
    import pytest

    from fotolote.selection import validate_members

    for name in ("C:/x.jpg", "C:x.jpg", "../x.jpg", "/x.jpg", "./x.jpg"):
        with pytest.raises(ValueError):
            validate_members(tmp_path, [name])
    jpg(tmp_path / "a.jpg")
    (tmp_path / "link.jpg").symlink_to(tmp_path / "a.jpg")
    with pytest.raises(ValueError):
        validate_members(tmp_path, ["link.jpg"])


def test_native_multiple_picker_injected(tmp_path):
    import json
    from types import SimpleNamespace

    from fotolote.folderpicker import pick_files

    jpg(tmp_path / "a.jpg")
    jpg(tmp_path / "b.jpg")
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(
            returncode=0, stdout=json.dumps([str(tmp_path / "a.jpg"), str(tmp_path / "b.jpg")])
        )

    assert pick_files(run=run, platform="darwin") == [tmp_path / "a.jpg", tmp_path / "b.jpg"]
    assert calls


def test_preview_reads_are_reused_and_invalidated(tmp_path, monkeypatch):
    from fotolote import selection

    jpg(tmp_path / "a.jpg")
    manager = selection.SelectionManager()
    page = manager.start(tmp_path)
    manager.thumbnail(page["token"], page["itens"][0]["id"])
    path = tmp_path / "a.jpg"
    old = path.read_bytes()
    monkeypatch.setattr(
        type(path), "read_bytes", lambda self: (_ for _ in ()).throw(AssertionError())
    )
    assert opening.read_file(path) == old


def test_reopen_changed_source_is_pending_without_new_neighbour(tmp_path):
    from test_web import make_photo

    from fotolote import alerts, session

    root = tmp_path / "photos"
    root.mkdir()
    make_photo(root / "a.jpg", "NIKON D750", "2026:07:01 10:00:00")
    rev = session.create_session(tmp_path / "db.sqlite", root, members=["a.jpg"])
    photo_id = rev.get_state()["photos"][0]["id"]
    rev.close()
    make_photo(root / "a.jpg", "NIKON D750", "2026:07:01 10:00:00", rgb=(1, 2, 3))
    make_photo(root / "b.jpg", "NIKON D750", "2026:07:01 10:00:00")
    rev = session.load_session(tmp_path / "db.sqlite")
    photo = rev.get_state()["photos"][0]
    assert photo["id"] == photo_id
    assert alerts.ALERT_READ_FAILURE in photo["alerts"]
    assert len(rev.get_state()["photos"]) == 1
    rev.close()


def test_restore_keeps_absent_members_as_pending(tmp_path):
    from test_archive import decided_session, restore_with, write_doc

    from fotolote import archive

    root, rev = decided_session(tmp_path)
    document = archive.build_document(rev)
    absent = document["fotos"][0]["rel_path"]
    (root / absent).unlink()
    manager, done, created = restore_with(tmp_path, write_doc(tmp_path, document), root)
    assert done["estado"] == "aplicada"
    pending = next(p for p in created[0].get_state()["photos"] if p["rel_path"] == absent)
    assert not pending["readable"]
    manager.shutdown()
    created[0].close()
    rev.close()


def test_cache_invalidates_changed_files_and_old_selection(tmp_path):
    from fotolote import selection

    jpg(tmp_path / "a.jpg")
    manager = selection.SelectionManager()
    first = manager.start(tmp_path)
    manager.thumbnail(first["token"], first["itens"][0]["id"])
    old = opening.read_file(tmp_path / "a.jpg")
    jpg(tmp_path / "a.jpg", 200)
    assert opening.read_file(tmp_path / "a.jpg") != old
    manager.start(tmp_path)
    import pytest

    with pytest.raises(ValueError):
        manager.thumbnail(first["token"], first["itens"][0]["id"])


def test_partial_folder_becomes_explicit_files_scope(tmp_path):
    from fotolote.selection import SelectionManager

    jpg(tmp_path / "a.jpg")
    jpg(tmp_path / "b.jpg")
    manager = SelectionManager()
    view = manager.start(tmp_path)
    _, mode, names = manager.take(view["token"], [view["itens"][0]["id"]])
    assert mode == "arquivos" and len(names) == 1


def test_restore_renamed_photo_uses_verified_mapping(tmp_path):
    from test_archive import decided_session, restore_with, write_doc

    from fotolote import archive

    root, rev = decided_session(tmp_path)
    document = archive.build_document(rev)
    original = document["fotos"][0]["rel_path"]
    (root / original).rename(root / "renamed.jpg")
    manager, done, created = restore_with(tmp_path, write_doc(tmp_path, document), root)
    assert done["estado"] == "aplicada"
    photo = next(p for p in created[0].get_state()["photos"] if p["rel_path"] == "renamed.jpg")
    assert photo["readable"]
    assert "renamed.jpg" in created[0].source_scope()["membros"]
    assert original not in created[0].source_scope()["membros"]
    manager.shutdown()
    created[0].close()
    rev.close()


def test_retry_refuses_parent_symlink(tmp_path):
    from test_web import make_photo

    from fotolote import session

    root = tmp_path / "root"
    root.mkdir()
    rev = session.create_session(tmp_path / "db.sqlite", root, members=["sub/a.jpg"])
    outside = tmp_path / "outside"
    outside.mkdir()
    make_photo(outside / "a.jpg", "NIKON D750", "2026:07:01 10:00:00")
    (root / "sub").symlink_to(outside, target_is_directory=True)
    rev.retry_read()
    assert not rev.get_state()["photos"][0]["readable"]
    rev.close()


def test_v9_migration_freezes_only_registered_sources(tmp_path):
    import sqlite3
    from contextlib import closing

    from test_web import make_photo

    from fotolote import session

    root = tmp_path / "photos"
    root.mkdir()
    make_photo(root / "a.jpg", "NIKON D750", "2026:07:01 10:00:00")
    db = tmp_path / "db.sqlite"
    rev = session.create_session(db, root)
    rev.close()
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("DROP TABLE session_members")
        conn.execute("ALTER TABLE sessions DROP COLUMN source_mode")
        conn.execute("PRAGMA user_version = 9")
    make_photo(root / "new.jpg", "NIKON D750", "2026:07:01 10:00:00")
    rev = session.load_session(db)
    assert rev.source_scope() == {"modo": "pasta", "membros": ["a.jpg"]}
    assert rev._conn.execute("PRAGMA user_version").fetchone()[0] == 13
    assert (tmp_path / "db.sqlite.v9.bak").exists()
    rev.close()


def test_relink_and_retry_preserve_explicit_scope(tmp_path):
    import shutil

    from test_web import make_photo

    from fotolote import archive, session

    root = tmp_path / "photos"
    root.mkdir()
    make_photo(root / "a.jpg", "NIKON D750", "2026:07:01 10:00:00")
    rev = session.create_session(
        tmp_path / "db.sqlite", root, members=["a.jpg", "missing.jpg"], mode="arquivos"
    )
    identity = rev.get_state()["photos"][0]["id"]
    other = tmp_path / "moved"
    shutil.copytree(root, other)
    make_photo(other / "new.jpg", "NIKON D750", "2026:07:01 10:00:00", rgb=(12, 34, 56))
    plan = archive.plan_relink(rev, other)
    archive.apply_relink(rev, other, plan)
    rev.retry_read()
    assert rev.source_scope() == {"modo": "arquivos", "membros": ["a.jpg", "missing.jpg"]}
    state = rev.get_state()
    assert {p["rel_path"] for p in state["photos"]} == {"a.jpg", "missing.jpg"}
    assert next(p for p in state["photos"] if p["rel_path"] == "a.jpg")["id"] == identity
    rev.close()


def test_restore_rechecks_content_before_overlay(tmp_path):
    from test_archive import NoFaces, decided_session, make_photo, wait_done, write_doc

    from fotolote import archive, session

    root, rev = decided_session(tmp_path)
    document = archive.build_document(rev)
    original = document["fotos"][0]["rel_path"]
    created = []

    def create(folder, **scope):
        make_photo(folder / original, "NIKON D750", "2026:07:01 10:00:00", 888)
        new = session.create_session(tmp_path / "new.sqlite", folder, detector=NoFaces(), **scope)
        created.append(new)
        return new

    manager = archive.RestoreManager(create)
    manager.start(write_doc(tmp_path, document), root)
    assert wait_done(manager, None, wanted=("aplicada", "falhou"))["estado"] == "aplicada"
    photo = next(p for p in created[0].get_state()["photos"] if p["rel_path"] == original)
    assert not photo["readable"]
    manager.shutdown()
    created[0].close()
    rev.close()


def test_selection_detects_changed_source_before_opening(tmp_path):
    import pytest

    from fotolote.selection import SelectionManager

    jpg(tmp_path / "a.jpg")
    manager = SelectionManager()
    view = manager.start(tmp_path)
    jpg(tmp_path / "a.jpg", 200)
    with pytest.raises(ValueError, match="mudaram"):
        manager.take(view["token"])


def test_restore_refuses_colliding_renamed_members_before_writing(tmp_path):
    from test_archive import decided_session, wait_done, write_doc

    from fotolote import archive

    root, rev = decided_session(tmp_path)
    document = archive.build_document(rev)
    first, second = [p["rel_path"] for p in document["fotos"][:2]]
    (root / second).unlink()
    (root / first).rename(root / second)
    created = []

    def create(folder, **scope):
        created.append(scope)
        raise AssertionError("ambiguous scope must never create a session")

    manager = archive.RestoreManager(create)
    manager.start(write_doc(tmp_path, document), root)
    done = wait_done(manager, None, wanted=("aplicada", "falhou"))
    assert done["estado"] == "falhou"
    assert "mesmo caminho" in done["texto"]
    assert not created
    assert len(rev.source_scope()["membros"]) == 6
    manager.shutdown()
    rev.close()
