"""F50: an empty name we reserved and no photo of this recording uses is taken back."""

import pytest
from test_export import NoFaces, _close_sessions, build, listing  # noqa: F401

from fotolote import export

PROFILES = ["pen_drive", "banlek", "prova"]


class Killed(BaseException):
    """The process ends: no handler of the program runs."""


@pytest.fixture(autouse=True)
def reserving(monkeypatch):
    """A volume with no exclusive rename: every profile reserves the name first."""
    monkeypatch.setattr(export, "_promote_exclusive", lambda tmp, final: False)


def brighten(rev, value, index=0):
    photo = rev.get_state()["photos"][index]
    rev.apply_individual_controls(photo["id"], {"exposure_ev": value})
    return photo["id"]


def die_after_reserving(rev, out, profile):
    """Record and die right after the name of `a` was reserved; returns that empty file."""
    real = export._promote

    def die(tmp, final):
        if final.name.startswith("a"):
            raise Killed
        real(tmp, final)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(export, "_promote", die)
        with pytest.raises(Killed):
            export.run_export(rev, out, profile=profile)
    (empty,) = [p for p in out.glob("a*.jpg") if p.stat().st_size == 0]
    return empty


def left_over(tmp_path, profile):
    rev, _source, out = build(tmp_path, names=("a.jpg", "b.jpg"))
    export.run_export(rev, out, profile=profile)
    brighten(rev, 0.3)
    return rev, out, die_after_reserving(rev, out, profile)


@pytest.mark.parametrize("what", ["receita", "de_fora"])
@pytest.mark.parametrize("profile", PROFILES)
def test_reservation_nobody_uses_anymore_leaves(tmp_path, profile, what):
    rev, out, empty = left_over(tmp_path, profile)
    if what == "receita":
        brighten(rev, 0.6)
    else:
        rev.set_left_out(rev.get_state()["photos"][0]["id"], True)
    result = export.run_export(rev, out, profile=profile)
    assert result["state"] == "concluida" and result["summary"]["failed"] == 0
    assert not empty.exists()
    assert all(p.stat().st_size for p in out.iterdir())
    states = [i["state"] for j in rev.export_all_jobs() for i in rev.export_items(j["id"])]
    assert set(states) == {"exportada"}


@pytest.mark.parametrize("swap", ["vazio_de_outro", "cheio_de_outro"])
def test_foreign_file_at_the_reserved_name_stays(tmp_path, swap):
    rev, out, empty = left_over(tmp_path, "banlek")
    other = tmp_path / "alheio"
    other.write_bytes(b"" if swap == "vazio_de_outro" else b"ALHEIO")
    empty.unlink()
    other.rename(empty)
    brighten(rev, 0.6)
    assert export.run_export(rev, out, profile="banlek")["state"] == "concluida"
    assert empty.read_bytes() == (b"" if swap == "vazio_de_outro" else b"ALHEIO")


def test_reservation_of_another_program_running_in_the_folder_stays(tmp_path):
    mine, out, empty = left_over(tmp_path / "um", "banlek")
    other, _source, _dest = build(tmp_path / "dois", names=("z.jpg",))
    brighten(mine, 0.6)
    real = export._promote
    seen = []

    def midway(tmp, final):  # the other program holds its empty name right now
        if final.name == "z.jpg" and not seen:
            seen.append(final.stat().st_size)
            assert export.run_export(mine, out, profile="banlek")["state"] == "concluida"
            seen.append(final.exists())
        real(tmp, final)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(export, "_promote", midway)
        result = export.run_export(other, out, profile="banlek")
    assert seen == [0, True]
    assert result["state"] == "concluida" and result["summary"]["exported"] == 1
    assert not empty.exists() and all(p.stat().st_size for p in out.iterdir())
    assert "z.jpg" in listing(out)
