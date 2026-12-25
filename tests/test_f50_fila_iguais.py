"""F50: two identical photos keep one file each, and what cannot be kept is said as it is."""

import json
import shutil

import pytest
from test_archive import NoFaces, make_photo, new_session, wait_done

from fotolote import archive, export, session


def twins(tmp_path):
    """`a.jpg` and `copia.jpg` have the same content and different decisions."""
    source = tmp_path / "ensaio"
    make_photo(source / "a.jpg", "NIKON D750", "2026:07:01 10:00:00", 5)
    shutil.copy(source / "a.jpg", source / "copia.jpg")
    rev = new_session(tmp_path, source)
    for photo in rev.get_state()["photos"]:
        value = 0.4 if photo["filename"] == "a.jpg" else -0.4
        rev.apply_individual_controls(photo["id"], {"exposure_ev": value})
    return source, rev


def renamed(tmp_path, source, names, folder="novo"):
    new = tmp_path / folder
    new.mkdir()
    for name in names:
        shutil.copy(source / "a.jpg", new / name)
    return new


def exposures(rev):
    return sorted(p["controls"]["exposure_ev"] for p in rev.get_state()["photos"] if p["readable"])


def copy_of(rev, tmp_path):
    out = tmp_path / "copias"
    out.mkdir(exist_ok=True)
    return archive.export_archive(rev, out)


def restore(path, folder, tmp_path):
    created = []

    def create(chosen, **scope):
        db = tmp_path / "outro" / "revisao.sqlite"
        created.append(session.create_session(db, chosen, detector=NoFaces(), **scope))
        return created[-1]

    manager = archive.RestoreManager(create)
    manager.start(path, folder)
    done = wait_done(manager, None, wanted=("aplicada", "falhou"))
    manager.shutdown()
    return done, created


def test_relink_gives_each_identical_photo_its_own_file(tmp_path):
    source, rev = twins(tmp_path)
    new = renamed(tmp_path, source, ("x.jpg", "y.jpg"))
    plan = archive.plan_relink(rev, new)
    assert sorted(plan["mapa"].values()) == ["x.jpg", "y.jpg"]
    assert "mesmo arquivo" not in plan["texto"]
    archive.apply_relink(rev, new, plan)
    assert sorted(rev.source_scope()["membros"]) == ["x.jpg", "y.jpg"]
    done, created = restore(copy_of(rev, tmp_path), new, tmp_path)
    assert done["estado"] == "aplicada", done
    assert exposures(created[0]) == [-0.4, 0.4]
    rev.close()
    created[0].close()


def test_relink_does_not_take_the_file_another_photo_has_by_name(tmp_path):
    source, rev = twins(tmp_path)
    new = renamed(tmp_path, source, ("copia.jpg", "z.jpg"))
    rows = {r["id"]: r["rel_path"] for r in rev.relink_rows()[1]}
    mapping = archive.plan_relink(rev, new)["mapa"]
    assert {rows[k]: v for k, v in mapping.items()} == {"a.jpg": "z.jpg", "copia.jpg": "copia.jpg"}
    rev.close()


def test_one_file_for_two_photos_keeps_both_decisions_and_says_so(tmp_path):
    source, rev = twins(tmp_path)
    new = renamed(tmp_path, source, ("unica.jpg",))
    plan = archive.plan_relink(rev, new)
    assert plan["encontradas"] == 2 and set(plan["mapa"].values()) == {"unica.jpg"}
    assert "2 fotos iguais usam o mesmo arquivo" in plan["texto"]
    archive.apply_relink(rev, new, plan)
    assert exposures(rev) == [-0.4, 0.4]
    document = json.loads(copy_of(rev, tmp_path).read_text(encoding="utf8"))
    assert sorted(p["controles"]["exposure_ev"] for p in document["fotos"]) == [-0.4, 0.4]
    # two files again: the copy gives each photo its own, both decisions come back
    two = renamed(tmp_path, source, ("x.jpg", "y.jpg"), "dois")
    done, created = restore(copy_of(rev, tmp_path), two, tmp_path)
    assert done["estado"] == "aplicada", done
    assert exposures(created[0]) == [-0.4, 0.4] and done["resultado"]["exata"] is True
    rev.close()
    created[0].close()


def test_restore_with_one_file_tells_that_one_photo_has_no_file_of_its_own(tmp_path):
    source, rev = twins(tmp_path)
    one = renamed(tmp_path, source, ("unica.jpg",))
    done, created = restore(copy_of(rev, tmp_path), one, tmp_path)
    assert done["estado"] == "aplicada", done
    text = done["resultado"]["texto"]
    assert "não está aqui" not in text and "conteúdo diferente" not in text
    assert "1 foto é igual a outra e ficou sem os ajustes" in text
    assert done["resultado"]["exata"] is False and done["resultado"]["faltando"] == 0
    assert len(exposures(created[0])) == 1
    rev.close()
    created[0].close()


def test_restore_of_a_shared_file_copy_onto_that_one_file_is_truthful(tmp_path):
    source, rev = twins(tmp_path)
    new = renamed(tmp_path, source, ("unica.jpg",))
    archive.apply_relink(rev, new, archive.plan_relink(rev, new))
    done, created = restore(copy_of(rev, tmp_path), new, tmp_path)
    assert done["estado"] == "aplicada", done
    assert "1 foto é igual a outra" in done["resultado"]["texto"]
    assert "conteúdo diferente" not in done["resultado"]["texto"]
    rev.close()
    created[0].close()


def test_copy_after_a_shared_file_got_its_twin_back_can_be_restored(tmp_path):
    source, rev = twins(tmp_path)
    one = renamed(tmp_path, source, ("unica.jpg",))
    archive.apply_relink(rev, one, archive.plan_relink(rev, one))
    two = renamed(tmp_path, source, ("x.jpg", "y.jpg"), "dois")
    archive.apply_relink(rev, two, archive.plan_relink(rev, two))
    done, created = restore(copy_of(rev, tmp_path), two, tmp_path)
    assert done["estado"] == "aplicada", done
    assert exposures(created[0]) == [-0.4, 0.4]
    rev.close()
    created[0].close()


def three(tmp_path):
    """Three identical photos: `a` left out, `b` and `c` with their own adjustment."""
    source = tmp_path / "ensaio"
    make_photo(source / "a.jpg", "NIKON D750", "2026:07:01 10:00:00", 5)
    for name in ("b.jpg", "c.jpg"):
        shutil.copy(source / "a.jpg", source / name)
    rev = new_session(tmp_path, source)
    for photo in rev.get_state()["photos"]:
        if photo["filename"] == "a.jpg":
            rev.set_left_out(photo["id"], True)
        else:
            value = 0.4 if photo["filename"] == "b.jpg" else -0.4
            rev.apply_individual_controls(photo["id"], {"exposure_ev": value})
    return source, rev


@pytest.mark.parametrize("only", ["a.jpg", "c.jpg", "unica.jpg"])
def test_fewer_files_go_to_photos_she_kept_and_adjusted(tmp_path, only):
    source, rev = three(tmp_path)
    one = renamed(tmp_path, source, (only,))
    done, created = restore(copy_of(rev, tmp_path), one, tmp_path)
    assert done["estado"] == "aplicada", done
    kept = [p for p in created[0].get_state()["photos"] if p["readable"]]
    assert len(kept) == 1 and kept[0]["filename"] == only
    assert kept[0]["controls"]["exposure_ev"] == (-0.4 if only == "c.jpg" else 0.4)
    assert export.run_export(created[0], tmp_path / "saida")["summary"]["exported"] == 1
    text = done["resultado"]["texto"]
    assert "estão nesta pasta" not in text
    assert text.startswith("Esta pasta tem arquivo para 1 de 3 fotos.")
    lost = "a.jpg, b.jpg" if only == "c.jpg" else "a.jpg, c.jpg"
    assert f"2 fotos são iguais a outras e ficaram sem os ajustes: {lost}." in text
    rev.close()
    created[0].close()


def test_long_list_of_photos_without_adjustments_is_cut(tmp_path):
    source = tmp_path / "ensaio"
    make_photo(source / "f0.jpg", "NIKON D750", "2026:07:01 10:00:00", 5)
    for number in range(1, 8):
        shutil.copy(source / "f0.jpg", source / f"f{number}.jpg")
    rev = new_session(tmp_path, source)
    one = tmp_path / "novo"
    one.mkdir()
    shutil.copy(source / "f0.jpg", one / "f0.jpg")
    plan = archive.plan_restore(archive.read_document(copy_of(rev, tmp_path)), one)
    assert "f1.jpg, f2.jpg, f3.jpg, f4.jpg, f5.jpg e mais 2." in plan["texto"]
    rev.close()
