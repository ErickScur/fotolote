"""F48: the copy of the adjustments says which NEF development it was made with."""

import json

import pytest
from test_archive import NoFaces, make_photo, restore_with
from test_f48_revelacao_nef import write_nef

from fotolote import archive, color, export, session


def copied(tmp_path, nef):
    source = tmp_path / "ensaio"
    make_photo(source / "B_01.jpg", "NIKON D7000", "2026:07:01 10:00:00", 3)
    if nef:
        write_nef(source / "A_01.NEF")
    rev = session.create_session(tmp_path / "db" / "s.sqlite", source, detector=NoFaces())
    (tmp_path / "copias").mkdir()
    path = archive.export_archive(rev, tmp_path / "copias")
    rev.close()
    return source, path, json.loads(path.read_text(encoding="utf8"))


def rewritten(path, document):
    path.write_text(json.dumps(document), encoding="utf8")
    return path


def restored(tmp_path, source, path):
    manager, done, created = restore_with(tmp_path, path, source)
    assert done["estado"] == "aplicada", done
    assert done["resultado"]["encontradas"] == len(created[0].get_state()["photos"])
    manager.shutdown()
    created[0].close()
    return done["resultado"]["aviso_motor"]


def test_the_copy_keeps_both_versions(tmp_path):
    _, _, document = copied(tmp_path, nef=True)
    assert document["motor"] == {
        "nome": "fotolote-export",
        "versao": export.ENGINE_VERSION,
        "versao_nef": color.NEF_VERSION,
    }


@pytest.mark.parametrize("nef", [False, True])
def test_a_new_copy_restores_without_warning(tmp_path, nef):
    source, path, _ = copied(tmp_path, nef)
    assert archive.inspect_archive(path)["aviso_motor"] is None
    assert restored(tmp_path, source, path) is None


@pytest.mark.parametrize("nef", [False, True])
def test_an_old_copy_warns_only_when_it_has_a_nef(tmp_path, nef):
    source, path, document = copied(tmp_path, nef)
    del document["motor"]["versao_nef"]
    rewritten(path, document)
    wanted = archive.ENGINE_WARNING if nef else None
    assert archive.inspect_archive(path)["aviso_motor"] == wanted
    assert restored(tmp_path, source, path) == wanted


@pytest.mark.parametrize("nef", [False, True])
def test_another_nef_version_matters_only_to_a_copy_with_a_nef(tmp_path, nef):
    _, path, document = copied(tmp_path, nef)
    document["motor"]["versao_nef"] = "fotolote-nef-99"
    wanted = archive.ENGINE_WARNING if nef else None
    assert archive.inspect_archive(rewritten(path, document))["aviso_motor"] == wanted


def test_another_jpeg_version_still_warns(tmp_path):
    _, path, document = copied(tmp_path, nef=False)
    document["motor"]["versao"] = "fotolote-export-99"
    found = archive.inspect_archive(rewritten(path, document))
    assert found["aviso_motor"] == archive.ENGINE_WARNING


def test_a_nef_version_that_is_not_text_is_refused(tmp_path):
    _, path, document = copied(tmp_path, nef=False)
    document["motor"]["versao_nef"] = 2
    with pytest.raises(ValueError, match="não é uma cópia"):
        archive.inspect_archive(rewritten(path, document))
