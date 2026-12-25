"""F48: an empty name we reserved is taken back even when the key of the photo changed."""

import os

import pytest
from test_f48_versoes_gravacao import opened

from fotolote import color, export

PROFILES = ["pen_drive", "banlek", "prova"]
NAMES = {"nef": "A_01.NEF", "jpeg": "B_01.jpg"}


class Killed(BaseException):
    """The process ends: no handler of the program runs."""


@pytest.fixture(autouse=True)
def reserving(monkeypatch):
    """A volume with no exclusive rename: every profile reserves the name first."""
    monkeypatch.setattr(export, "_promote_exclusive", lambda tmp, final: False)


def reserved_name(rev, out, profile, photo):
    """Record and die right after the name of `photo` was reserved; returns that empty file."""
    stem = NAMES[photo].split(".")[0]
    real = export._promote

    def die(tmp, final):
        if final.name.startswith(stem):
            raise Killed
        real(tmp, final)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(export, "_promote", die)
        with pytest.raises(Killed):
            export.run_export(rev, out, profile=profile)
    (empty,) = [p for p in out.glob(f"{stem}*.jpg") if p.stat().st_size == 0]
    return empty


def change(rev, monkeypatch, photo, what):
    if what == "version":
        monkeypatch.setattr(color, "NEF_VERSION", "fotolote-nef-99")
    else:
        found = next(p for p in rev.get_state()["photos"] if p["filename"] == NAMES[photo])
        rev.apply_individual_controls(found["id"], {"exposure_ev": 0.5})


def states(rev):
    return sorted(
        item["state"] for job in rev.export_all_jobs() for item in rev.export_items(job["id"])
    )


def assert_recorded(rev, out, result, empty):
    summary = result["summary"]
    assert (summary["exported"], summary["to_export"], summary["failed"]) == (2, 0, 0)
    assert states(rev) == ["exportada", "exportada"]  # nothing of the old item is left
    files = list(out.iterdir())
    assert len(files) == 2 and empty in files and all(p.stat().st_size for p in files)


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("photo,what", [("nef", "version"), ("nef", "recipe"), ("jpeg", "recipe")])
def test_our_reservation_is_taken_back(tmp_path, monkeypatch, profile, photo, what):
    _, rev = opened(tmp_path)
    out = tmp_path / "saida"
    empty = reserved_name(rev, out, profile, photo)
    change(rev, monkeypatch, photo, what)
    assert_recorded(rev, out, export.run_export(rev, out, profile=profile), empty)
    rev.close()


@pytest.mark.parametrize("profile", PROFILES)
def test_a_photo_already_refused_is_finished_on_the_next_run(tmp_path, monkeypatch, profile):
    _, rev = opened(tmp_path)
    out = tmp_path / "saida"
    empty = reserved_name(rev, out, profile, "jpeg")
    change(rev, monkeypatch, "jpeg", "recipe")
    with monkeypatch.context() as before:  # a run of the program without this repair
        before.setattr(rev, "export_reservations", lambda destinations: [], raising=False)
        assert export.run_export(rev, out, profile=profile)["summary"]["failed"] == 1
    assert_recorded(rev, out, export.run_export(rev, out, profile=profile), empty)
    rev.close()


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("photo,what", [("nef", "version"), ("jpeg", "recipe")])
def test_an_empty_file_of_someone_else_stays_and_is_reported(
    tmp_path, monkeypatch, profile, photo, what
):
    _, rev = opened(tmp_path)
    out = tmp_path / "saida"
    empty = reserved_name(rev, out, profile, photo)
    empty.unlink()
    empty.write_bytes(b"")
    os.utime(empty, ns=(10**18, 10**18))  # surely not the one we created
    change(rev, monkeypatch, photo, what)
    result = export.run_export(rev, out, profile=profile)
    assert (result["summary"]["exported"], result["summary"]["failed"]) == (1, 1)
    assert (empty.stat().st_size, empty.stat().st_mtime_ns) == (0, 10**18)
    reasons = [i["reason"] for i in export.list_items(rev, result["job_id"]) if i["reason"]]
    assert reasons == [export.REASON_EMPTY.format(empty.name)]
    rev.close()
