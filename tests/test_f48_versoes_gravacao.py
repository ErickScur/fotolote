"""F48: the NEF is recorded with the single development, under its own version."""

import hashlib

import numpy as np
import pytest
from test_archive import NoFaces, make_photo
from test_f48_revelacao_nef import developed, write_nef

from fotolote import color, develop, export, preview, session, web

OPTIONS = ("pen_drive", "srgb", None, None)


def opened(tmp_path):
    source = tmp_path / "ensaio"
    source.mkdir()
    write_nef(source / "A_01.NEF")
    make_photo(source / "B_01.jpg", "NIKON D7000", "2026:07:01 10:00:00", 3)
    return source, session.create_session(tmp_path / "db" / "s.sqlite", source, detector=NoFaces())


def files(folder):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir()}


def test_the_recording_develops_the_nef_like_the_preview(tmp_path, monkeypatch):
    path = write_nef(tmp_path / "a.nef")
    used = []
    real = color.nef_params

    def spy(half_size):
        used.append(half_size)
        return real(half_size)

    monkeypatch.setattr(color, "nef_params", spy)
    recorded = export.load_full_linear(path, "nef")
    assert used == [False]
    assert np.array_equal(recorded, develop.load_linear(path, "nef", 4096))
    shown = preview._load_proxy_linear(path, "nef", 4096)
    assert float(recorded.mean()) == pytest.approx(float(shown.mean()), abs=0.005)
    assert float(recorded.mean()) == pytest.approx(developed(path), abs=0.005)


@pytest.mark.parametrize("kind", ["jpeg", "nef"])
def test_the_recording_key_names_the_version_of_the_kind(kind):
    item = {"sha256": "ab" * 32, "recipe_revision_id": 7, "kind": kind}
    version = {"jpeg": "fotolote-export-2", "nef": "fotolote-nef-2"}[kind]
    assert export._key_for(item, *OPTIONS) == export.item_key("ab" * 32, 7, version, *OPTIONS)


def test_a_delivered_nef_is_recorded_again_beside_the_old_file(tmp_path, monkeypatch):
    _, rev = opened(tmp_path)
    out = tmp_path / "saida"
    with monkeypatch.context() as before:  # the keys a program before F48 wrote
        before.setattr(color, "NEF_VERSION", export.ENGINE_VERSION)
        assert export.run_export(rev, out)["summary"]["exported"] == 2
    old = files(out)

    summary = export.summarize(rev)
    assert (summary["exported"], summary["to_export"]) == (1, 1)
    assert export.estimate(rev, out)["photos"] == 1
    assert export.run_export(rev, out)["summary"]["exported"] == 2
    new = files(out)
    assert {name: new[name] for name in old} == old  # nothing overwritten
    revision = next(
        p["recipe_revision_id"] for p in rev.get_state()["photos"] if p["filename"] == "A_01.NEF"
    )
    assert set(new) - set(old) == {f"A_01_r{revision}.jpg"}  # one copy, named by the recipe
    export.run_export(rev, out)
    assert files(out) == new  # recording once more adds none
    assert [names for _, names in export.left_behind(rev)] == [["A_01.jpg"]]
    rev.close()


@pytest.mark.parametrize("name", ["A_01.NEF", "B_01.jpg"])
def test_the_screen_lists_the_failure_of_either_kind(tmp_path, name):
    source, rev = opened(tmp_path)
    with (source / name).open("ab") as stream:
        stream.write(b"changed")
    result = export.run_export(rev, tmp_path / "saida")
    job = rev.export_get_job(result["job_id"])
    failures = web.ExportManager()._failures(rev, job)
    assert [f["nome"] for f in failures] == [name.split(".")[0] + ".jpg"]
    rev.close()
